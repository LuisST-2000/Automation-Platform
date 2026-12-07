import json

from ....core.storage import write_json
from .sync import is_done, pending_source, publication, remote_index, target_key


def run_plan(run):
    run.summary["plan"] = build_plan(
        run.config, run.state, run.items, run.clients, run.retry_unconfirmed
    )
    write_json(run.run_directory / "sync_plan.json", run.summary["plan"])


def build_plan(config, catalog, items, clients, retry_unconfirmed=False):
    plan = []
    for target in config.targets:
        remote = remote_index(clients[target.id])
        key = target_key(target, config.inca_base_url)
        for item in items:
            if item["kind"] != "file":
                continue
            state = catalog.sync_state(config.profile, key, item["document_key"])
            ready = item["status"] == "present" and item["processing_status"] == "ready"
            desired = publication(item, target, config.area)[0] if ready else None
            missing_deletion = item["status"] == "missing" and target.delete_missing
            action = None
            pending = (
                pending_source(state, remote) if state["pending_version"] else None
            )
            active_id = state["active_remote_id"]
            retired = json.loads(state["retired_json"])
            if state["pending_version"]:
                action = "reconcile"
                if pending and str(pending.get("uploadStatus", "")).upper() in {
                    "ERROR",
                    "FAILED",
                }:
                    action = (
                        "retry_failed"
                        if retry_unconfirmed
                        or missing_deletion
                        or (ready and desired != state["pending_version"])
                        else "failed"
                    )
                if is_done(pending):
                    if (
                        active_id
                        and active_id != str(pending["id"])
                        and active_id not in retired
                    ):
                        retired.append(active_id)
                    active_id = str(pending["id"])
            elif item["status"] == "missing" and active_id:
                action = "delete" if target.delete_missing else "retain"
            elif ready:
                if not active_id or active_id not in remote:
                    action = "create"
                elif state["active_version"] != desired:
                    action = "update"
            base = {
                "target": target.id,
                "agent_id": target.agent_id,
                "document_key": item["document_key"],
            }
            if action:
                plan.append(
                    {**base, "action": action, "remote_id": state["active_remote_id"]}
                )
            cleanup_allowed = missing_deletion or is_done(remote.get(active_id))
            for retired_id in retired:
                if retired_id in remote and retired_id != active_id:
                    plan.append(
                        {
                            **base,
                            "action": "delete_superseded"
                            if cleanup_allowed
                            else "retain",
                            "remote_id": retired_id,
                        }
                    )
    return plan
