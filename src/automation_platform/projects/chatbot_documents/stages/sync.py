import json
import shutil

from ....connectors.inca import canonical_base_url
from ....core.storage import digest
from .prepare import artifacts_valid


def run_sync(run):
    for item in run.present:
        if (
            item["kind"] == "file"
            and item["processing_status"] == "ready"
            and not artifacts_valid(
                run.state.version(item["document_key"], item["latest_version"])
            )
        ):
            run.error_context = run.document_contexts[item["document_key"]]
            raise ValueError(
                "Prepared artifacts changed. Rerun prepare before synchronization."
            )
    run.logger.event("sync_started")
    run.summary["sync"] = synchronize(
        run.config, run.state, run.items, run.clients, run.retry_unconfirmed, run.run_id
    )
    run.logger.event("sync_finished", **run.summary["sync"])


def target_key(target, base_url):
    return digest(
        json.dumps([canonical_base_url(base_url), target.id, target.agent_id])
    )


def publication(item, target, area):
    metadata = json.loads(item["metadata_json"])
    attributes = {
        "displayName": metadata["name"],
        "folderName": area,
        **target.metadata,
    }
    version = digest(
        json.dumps(
            [item["latest_version"], attributes], sort_keys=True, ensure_ascii=False
        )
    )
    return version, attributes


def remote_index(client):
    sources = client.list_sources()
    index = {str(item["id"]): item for item in sources}
    if len(index) != len(sources):
        raise ValueError("Duplicate remote source IDs; synchronization stopped.")
    return index


def is_done(source):
    return source is not None and str(source.get("uploadStatus", "")).upper() == "DONE"


def pending_source(state, remote):
    source = remote.get(state["pending_remote_id"])
    if source is not None:
        return source
    matches = [
        item
        for item in remote.values()
        if item.get("sourceName") == state["pending_filename"]
    ]
    if len(matches) > 1:
        raise ValueError("More than one source matches an unconfirmed upload.")
    return matches[0] if matches else None


def clear_pending(state):
    state.update(pending_version=None, pending_remote_id=None, pending_filename=None)


def delete_confirmed(client, catalog, run_id, target_id, document_key, remote_id):
    catalog.sync_event(run_id, target_id, document_key, "delete_requested", remote_id)
    client.delete_source(remote_id)
    remote = remote_index(client)
    if remote_id not in remote:
        catalog.sync_event(run_id, target_id, document_key, "deleted", remote_id)
        return remote, True
    return remote, False


def synchronize(config, catalog, items, clients, retry_unconfirmed=False, run_id=None):
    counts = {
        "uploaded": 0,
        "activated": 0,
        "deleted": 0,
        "pending": 0,
        "unchanged": 0,
        "failed": 0,
    }
    for target in config.targets:
        client = clients[target.id]
        remote = remote_index(client)
        key = target_key(target, config.inca_base_url)
        for item in items:
            if item["kind"] != "file":
                continue
            state = catalog.sync_state(config.profile, key, item["document_key"])
            ready = item["status"] == "present" and item["processing_status"] == "ready"
            desired, metadata = (
                publication(item, target, config.area) if ready else (None, None)
            )
            missing_deletion = item["status"] == "missing" and target.delete_missing
            if state["pending_version"]:
                pending = pending_source(state, remote)
                if pending is None:
                    if not retry_unconfirmed:
                        raise ValueError(
                            "Unconfirmed upload is absent from the listing. Inspect Inca, then use --retry-unconfirmed if it was not created."
                        )
                    clear_pending(state)
                    catalog.save_sync_state(state)
                elif str(pending.get("uploadStatus", "")).upper() in {
                    "FAILED",
                    "ERROR",
                }:
                    retry = (
                        retry_unconfirmed
                        or missing_deletion
                        or (ready and desired != state["pending_version"])
                    )
                    if not retry or str(pending["id"]) == state["active_remote_id"]:
                        counts["failed"] += 1
                        catalog.sync_event(
                            run_id,
                            target.id,
                            item["document_key"],
                            "processing_failed",
                            str(pending["id"]),
                        )
                        continue
                    remote, deleted = delete_confirmed(
                        client,
                        catalog,
                        run_id,
                        target.id,
                        item["document_key"],
                        str(pending["id"]),
                    )
                    if not deleted:
                        counts["pending"] += 1
                        continue
                    counts["deleted"] += 1
                    clear_pending(state)
                    catalog.save_sync_state(state)
                elif is_done(pending):
                    retired = json.loads(state["retired_json"])
                    previous_id = state["active_remote_id"]
                    if (
                        previous_id
                        and previous_id != str(pending["id"])
                        and previous_id not in retired
                    ):
                        retired.append(previous_id)
                    state.update(
                        active_version=state["pending_version"],
                        active_remote_id=str(pending["id"]),
                        retired_json=json.dumps(retired),
                    )
                    clear_pending(state)
                    catalog.save_sync_state(state)
                    counts["activated"] += 1
                    catalog.sync_event(
                        run_id,
                        target.id,
                        item["document_key"],
                        "activated",
                        state["active_remote_id"],
                        state["active_version"],
                    )
                else:
                    state["pending_remote_id"] = str(pending["id"])
                    catalog.save_sync_state(state)
                    counts["pending"] += 1
                    continue
            retired = json.loads(state["retired_json"])
            cleanup_allowed = missing_deletion or is_done(
                remote.get(state["active_remote_id"])
            )
            for remote_id in list(retired):
                if remote_id in remote:
                    if not cleanup_allowed or remote_id == state["active_remote_id"]:
                        counts["pending"] += 1
                        continue
                    remote, deleted = delete_confirmed(
                        client,
                        catalog,
                        run_id,
                        target.id,
                        item["document_key"],
                        remote_id,
                    )
                    if not deleted:
                        counts["pending"] += 1
                        continue
                    counts["deleted"] += 1
                retired.remove(remote_id)
                state["retired_json"] = json.dumps(retired)
                catalog.save_sync_state(state)
            active_id = state["active_remote_id"]
            if missing_deletion and active_id:
                if active_id in remote:
                    remote, deleted = delete_confirmed(
                        client,
                        catalog,
                        run_id,
                        target.id,
                        item["document_key"],
                        active_id,
                    )
                    if not deleted:
                        counts["pending"] += 1
                        continue
                    counts["deleted"] += 1
                state.update(active_remote_id=None, active_version=None)
                catalog.save_sync_state(state)
            if not ready:
                continue
            if (
                state["active_version"] == desired
                and state["active_remote_id"] in remote
            ):
                counts["unchanged"] += 1
                continue
            filename = f"ap_{digest(config.profile)[:8]}_{key[:8]}_{item['document_key'][:16]}_{desired[:16]}.docx"
            if any(source.get("sourceName") == filename for source in remote.values()):
                raise ValueError(
                    "A remote filename exists without a matching synchronization record."
                )
            version = catalog.version(item["document_key"], item["latest_version"])
            outbox = config.storage_directory / "outbox"
            outbox.mkdir(parents=True, exist_ok=True)
            upload = outbox / filename
            shutil.copyfile(version["docx_path"], upload)
            if not 0 < upload.stat().st_size <= 100 * 1024 * 1024:
                raise ValueError("Prepared upload is empty or exceeds the Inca limit.")
            state.update(
                pending_version=desired,
                pending_filename=filename,
                pending_remote_id=None,
            )
            catalog.save_sync_state(state)
            catalog.sync_event(
                run_id,
                target.id,
                item["document_key"],
                "upload_requested",
                version_key=desired,
            )
            accepted = client.upload_source(upload, metadata)
            if not isinstance(accepted, dict) or not accepted.get("id"):
                raise ValueError(
                    "Upload response is unconfirmed; reconcile before retrying."
                )
            state["pending_remote_id"] = str(accepted["id"])
            catalog.save_sync_state(state)
            catalog.sync_event(
                run_id,
                target.id,
                item["document_key"],
                "upload_accepted",
                state["pending_remote_id"],
                desired,
            )
            counts["uploaded"] += 1
            counts["pending"] += 1
    return counts
