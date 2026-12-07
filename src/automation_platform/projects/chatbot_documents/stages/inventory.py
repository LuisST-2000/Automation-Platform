import json
from pathlib import Path

from ....core.storage import digest, file_digest, write_json


def run_inventory(run):
    snapshots = []
    manifest = []
    for source in run.config.sources:
        run.error_context = {"source_id": source.id}
        resolved = (
            run.graph.resolve_folder_url(source.folder_url)
            if source.folder_url
            else run.graph.resolve_folder(source.drive_id, source.folder_path)
        )
        signature = digest(
            json.dumps([resolved["drive_id"], resolved["folder_id"], source.recursive])
        )
        source_items = list(
            run.graph.iter_items(**resolved, recursive=source.recursive)
        )
        snapshots.append((source.id, signature, source_items))
        manifest.extend({"source_id": source.id, **item} for item in source_items)
        run.logger.event(
            "source_scanned",
            source_id=source.id,
            remote_path=resolved["folder_path"],
            count=len(source_items),
        )
    run.error_context = {}
    run.state.record_inventory(run.run_id, run.config.profile, snapshots)
    write_json(run.inventory_directory / "inventory.json", manifest)
    run.items = run.state.items(
        run.config.profile, [source.id for source in run.config.sources]
    )
    run.summary["inventory_run_id"] = run.run_id
    run.summary["items_path"] = str(run.inventory_directory / "items.json")
    write_json(Path(run.summary["items_path"]), run.items)
    run.summary["items_sha256"] = file_digest(Path(run.summary["items_path"]))
