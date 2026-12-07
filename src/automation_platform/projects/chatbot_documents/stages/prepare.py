import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from ....core.logging import utc_now
from ....core.storage import artifact_directory, digest, file_digest, write_json
from ....documents.extractors import SUPPORTED_EXTENSIONS
from ....documents.transformers import TRANSFORMER_VERSION, transform_document
from ..stage_results import load_artifact


def run_prepare(run):
    if run.downloads is None:
        run.downloads = load_artifact(
            run.summary["download_manifest_path"], run.summary["downloads_sha256"]
        )
    by_key = {entry["document_key"]: entry for entry in run.downloads}
    for item in run.present:
        if item["kind"] != "file":
            continue
        run.error_context = run.document_contexts[item["document_key"]]
        try:
            downloaded = by_key[item["document_key"]]
            if downloaded["status"] == "skipped_media":
                run.state.mark_processing(item["document_key"], "unsupported")
                item["processing_status"] = "unsupported"
                if "download" not in run.steps:
                    run.summary["skipped_media"] += 1
                continue
            original = Path(downloaded["local_path"])
            if not original.is_file() or file_digest(original) != downloaded["sha256"]:
                raise ValueError(
                    "Downloaded file checksum changed. Rerun download before preparing."
                )
            outcome = prepare_item(run.config, run.state, item, downloaded)
            run.summary[outcome] += 1
            current = run.state.rows("source_items", document_key=item["document_key"])[
                0
            ]
            item.update(current)
            version = (
                run.state.version(item["document_key"], item["latest_version"])
                if outcome in {"prepared", "unchanged"}
                else None
            )
            run.logger.event(
                outcome,
                **run.error_context,
                local_path=version["docx_path"]
                if version
                else downloaded["local_path"],
                operation="prepare",
            )
        except Exception:
            run.state.mark_processing(item["document_key"], "error")
            raise
    run.error_context = {}
    run.summary["items_path"] = str(run.inventory_directory / "items.json")
    write_json(Path(run.summary["items_path"]), run.items)
    run.summary["items_sha256"] = file_digest(Path(run.summary["items_path"]))


def artifacts_valid(version):
    if not version:
        return False
    for path_key, hash_key in (
        ("original_path", "original_sha256"),
        ("markdown_path", "markdown_sha256"),
        ("docx_path", "docx_sha256"),
    ):
        path = Path(version[path_key])
        if not path.is_file() or file_digest(path) != version[hash_key]:
            return False
    return True


def prepare_item(config, catalog, item, downloaded):
    metadata = json.loads(item["metadata_json"])
    suffix = Path(metadata["name"]).suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        catalog.mark_processing(item["document_key"], "unsupported")
        return "unsupported"
    latest = (
        catalog.version(item["document_key"], item["latest_version"])
        if item["latest_version"]
        else None
    )
    if (
        metadata.get("etag")
        and metadata["etag"] == item["prepared_etag"]
        and metadata["name"] == item["prepared_name"]
        and artifacts_valid(latest)
        and latest["transformer_version"] == TRANSFORMER_VERSION
    ):
        catalog.mark_processing(item["document_key"], "ready")
        return "unchanged"
    staging = config.storage_directory / "staging"
    staging.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=staging) as temporary:
        temporary = Path(temporary)
        original = Path(downloaded["local_path"])
        if not 0 < original.stat().st_size <= config.max_bytes:
            raise ValueError("The source is empty or exceeds max_bytes.")
        original_hash = downloaded["sha256"]
        version_key = digest(
            json.dumps([original_hash, TRANSFORMER_VERSION, metadata["name"]])
        )
        previous = catalog.version(item["document_key"], version_key)
        if artifacts_valid(previous):
            catalog.mark_prepared(
                item["document_key"],
                version_key,
                metadata.get("etag"),
                metadata["name"],
            )
            return "unchanged"
        markdown, docx = transform_document(
            original, Path(metadata["name"]).stem, temporary
        )
        directory = artifact_directory(
            config.storage_directory,
            item["document_key"],
            metadata["name"],
            version_key,
            "processed",
        )
        directory.mkdir(parents=True, exist_ok=True)
        source = directory / "source" / original.name
        source.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original, source)
        for artifact in (markdown, docx):
            shutil.copyfile(artifact, directory / artifact.name)
        row = {
            "document_key": item["document_key"],
            "version_key": version_key,
            "original_sha256": original_hash,
            "transformer_version": TRANSFORMER_VERSION,
            "original_path": str(source),
            "markdown_path": str(directory / markdown.name),
            "docx_path": str(directory / docx.name),
            "markdown_sha256": file_digest(markdown),
            "docx_sha256": file_digest(docx),
            "created_at": utc_now(),
        }
        write_json(directory / "metadata.json", {**row, "source": metadata})
        catalog.save_version(row)
        catalog.mark_prepared(
            item["document_key"], version_key, metadata.get("etag"), metadata["name"]
        )
        return "prepared"
