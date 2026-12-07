import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from zoneinfo import ZoneInfo

from ...connectors.inca import IncaClient
from ...connectors.microsoft_graph import GraphClient
from ...core.logging import RunLogger, save_run_summary, utc_now
from ...core.storage import digest, job_lock, write_json
from .config import STAGES
from .stage_results import configuration_signature, load_artifact, load_previous_result
from .stages import StageContext, download, inventory, plan, prepare, sync
from .state import StateStore


def run_pipeline(
    config,
    stage="prepare",
    graph_client=None,
    inca_clients=None,
    retry_unconfirmed=False,
):
    if stage not in STAGES:
        raise ValueError(f"stage must be one of: {', '.join(STAGES)}.")
    with job_lock(config.catalog_path.parent / "locks", digest(config.profile)[:16]):
        return _run_locked(
            config,
            stage,
            graph_client,
            inca_clients,
            retry_unconfirmed,
            STAGES[: STAGES.index(stage) + 1],
        )


def run_stage(
    config,
    stage,
    previous=None,
    graph_client=None,
    inca_clients=None,
    retry_unconfirmed=False,
):
    if stage not in STAGES:
        raise ValueError(f"stage must be one of: {', '.join(STAGES)}.")
    if stage == "inventory" and previous is not None:
        raise ValueError("Inventory must start a new workflow without a predecessor.")
    with job_lock(config.catalog_path.parent / "locks", digest(config.profile)[:16]):
        return _run_locked(
            config,
            stage,
            graph_client,
            inca_clients,
            retry_unconfirmed,
            (stage,),
            previous,
        )


def item_context(item):
    metadata = json.loads(item["metadata_json"])
    return {
        "document_key": item["document_key"],
        "source_id": item["source_id"],
        "file_name": metadata["name"],
        "remote_path": metadata["file_path"],
    }


def _summarize_inventory(run, event):
    run.document_contexts = {
        item["document_key"]: item_context(item) for item in run.items
    }
    run.present = [item for item in run.items if item["status"] == "present"]
    run.summary["files"] = sum(item["kind"] == "file" for item in run.present)
    run.summary["folders"] = sum(item["kind"] == "folder" for item in run.present)
    run.logger.event(event, files=run.summary["files"], folders=run.summary["folders"])


def _run_locked(
    config, stage, graph_client, inca_clients, retry_unconfirmed, steps, previous=None
):
    started = datetime.now(timezone.utc)
    clock = perf_counter()
    local = started.astimezone(ZoneInfo(config.timezone))
    run_id = uuid.uuid4().hex[:16]
    run_name = f"{local:%H%M%S}_chatbot_documents_{config.area}_{config.profile}_{stage}_{run_id[:8]}"
    run_directory = config.logs_directory / local.strftime("%Y-%m-%d") / run_name
    inventory_directory = (
        config.output_directory
        / "Inventory"
        / local.strftime("%Y-%m-%d")
        / f"{local:%H%M%S}_{stage}_{run_id[:8]}"
    )
    latest_path = config.logs_directory / "latest.json"
    run_directory.mkdir(parents=True, exist_ok=False)
    logger = RunLogger(
        run_directory,
        project="chatbot_documents",
        area=config.area,
        profile=config.profile,
        stage=stage,
        run_id=run_id,
        timezone=config.timezone,
        secrets=[
            config.client_secret,
            *(target.api_token for target in config.targets),
            *(source.folder_url for source in config.sources),
        ],
    )
    summary = {
        "project": "chatbot_documents",
        "profile": config.profile,
        "area": config.area,
        "run_id": run_id,
        "stage": stage,
        "status": "running",
        "timezone": config.timezone,
        "config_signature": configuration_signature(config),
        "completed_stages": [],
        "executed_stages": [],
        "started_at": started.isoformat(),
        "files": 0,
        "folders": 0,
        "prepared": 0,
        "unchanged": 0,
        "unsupported": 0,
        "downloaded": 0,
        "download_reused": 0,
        "skipped_media": 0,
        "run_directory": str(run_directory),
        "summary_path": str(run_directory / "summary.json"),
        "daily_index_path": str(run_directory.parent / "executions.json"),
        "latest_path": str(latest_path),
        "inventory_directory": str(inventory_directory),
        "manifest_path": str(inventory_directory / "inventory.json"),
        "catalog_path": str(config.catalog_path),
        "events_path": str(logger.events_path),
        "log_path": str(logger.text_path),
    }
    graph = graph_client
    state = None
    registered = False
    clients = dict(inca_clients or {})
    owned_clients = []
    run = None

    def remote_event(event, **details):
        document = (
            run.document_contexts.get(details.get("document_key"), {}) if run else {}
        )
        logger.event(event, **{**document, **details})

    def save_summary(status):
        if run is not None and run.downloads is not None and "download" in steps:
            download.write_download_metadata(config, state)
        summary.update(
            status=status,
            finished_at=utc_now(),
            duration_seconds=round(perf_counter() - clock, 3),
        )
        clean = logger.sanitize(summary)
        save_run_summary(run_directory, clean)
        write_json(latest_path, clean)
        if registered:
            state.finish_run(run_id, status, clean)
        return clean

    try:
        save_run_summary(run_directory, logger.sanitize(summary))
        write_json(latest_path, summary)
        logger.event("started")
        state = StateStore(config.catalog_path, event_callback=remote_event)
        state.start_run(run_id, config.profile, stage)
        registered = True
        run = StageContext(
            config=config,
            state=state,
            logger=logger,
            summary=summary,
            steps=tuple(steps),
            retry_unconfirmed=retry_unconfirmed,
            graph=graph,
            clients=clients,
        )
        if previous is not None or "inventory" not in steps:
            summary.update(load_previous_result(config, state, stage, previous))
            summary["previous_summary_path"] = previous["summary_path"]
            run.items = load_artifact(summary["items_path"], summary["items_sha256"])
            _summarize_inventory(run, "inventory_loaded")
        stage_functions = {
            "inventory": inventory.run_inventory,
            "download": download.run_download,
            "prepare": prepare.run_prepare,
            "plan": plan.run_plan,
            "sync": sync.run_sync,
        }
        for current_stage in steps:
            if current_stage in {"inventory", "download"}:
                graph = graph or GraphClient(
                    config.tenant_id, config.client_id, config.client_secret
                )
                run.graph = graph
            if current_stage in {"plan", "sync"}:
                if not config.targets:
                    raise ValueError(
                        "Configure at least one Inca target before planning or synchronizing."
                    )
                for target in config.targets:
                    run.error_context = {"target_id": target.id}
                    if target.id not in clients:
                        client = IncaClient(
                            target.api_token, target.agent_id, config.inca_base_url
                        )
                        clients[target.id] = client
                        owned_clients.append(client)
                run.error_context = {}
            stage_functions[current_stage](run)
            if current_stage == "inventory":
                _summarize_inventory(run, "inventory_recorded")
            summary["completed_stages"].append(current_stage)
            summary["executed_stages"].append(current_stage)
            run.error_context = {}
        status = (
            "failed"
            if summary.get("sync", {}).get("failed")
            else "pending"
            if summary.get("sync", {}).get("pending")
            else "success"
        )
        result = save_summary(status)
        logger.event(
            "finished",
            status=status,
            files=summary["files"],
            downloaded=summary["downloaded"],
            prepared=summary["prepared"],
            unchanged=summary["unchanged"],
            skipped_media=summary["skipped_media"],
            duration_seconds=result["duration_seconds"],
        )
        return result
    except Exception as error:
        context = run.error_context if run else {}
        summary.update(
            error_type=type(error).__name__,
            error_message=logger.sanitize(str(error)),
            error_context=logger.sanitize(context),
        )
        logger.event(
            "failed",
            **context,
            error_type=type(error).__name__,
            error_message=str(error),
        )
        if run is not None and run.downloads is not None and "download" in steps:
            write_json(Path(summary["download_manifest_path"]), run.downloads)
        save_summary("failed")
        raise
    finally:
        try:
            if graph_client is None and graph is not None:
                graph.close()
            for client in owned_clients:
                client.close()
        finally:
            logger.close()
