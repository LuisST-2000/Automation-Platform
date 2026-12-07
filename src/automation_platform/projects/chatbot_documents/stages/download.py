import json
import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from ....core.logging import utc_now
from ....core.storage import digest, file_digest, write_json

MEDIA_EXTENSIONS = {
    ".mp4",
    ".m4v",
    ".mov",
    ".avi",
    ".wmv",
    ".mkv",
    ".webm",
    ".flv",
    ".mpeg",
    ".mpg",
    ".mpe",
    ".mpv",
    ".3gp",
    ".3g2",
    ".mts",
    ".m2ts",
    ".mxf",
    ".vob",
    ".ogv",
    ".asf",
    ".f4v",
    ".rm",
    ".rmvb",
    ".divx",
    ".aac",
    ".ac3",
    ".aif",
    ".aiff",
    ".aifc",
    ".amr",
    ".ape",
    ".au",
    ".caf",
    ".dts",
    ".flac",
    ".m4a",
    ".m4b",
    ".m4p",
    ".mid",
    ".midi",
    ".mka",
    ".mp2",
    ".mp3",
    ".mpa",
    ".ogg",
    ".oga",
    ".opus",
    ".ra",
    ".ram",
    ".snd",
    ".spx",
    ".wav",
    ".wave",
    ".weba",
    ".wma",
    ".wv",
}


def run_download(run):
    run.summary["download_manifest_path"] = str(
        run.inventory_directory / "downloads.json"
    )
    run.summary["download_directory"] = str(download_directory(run.config))
    run.summary["download_metadata_path"] = str(
        download_directory(run.config) / "metadata.json"
    )
    run.downloads = []
    write_json(Path(run.summary["download_manifest_path"]), run.downloads)
    for item in run.present:
        if item["kind"] != "file":
            continue
        run.error_context = run.document_contexts[item["document_key"]]
        downloaded = download_item(run.config, run.state, item, run.graph)
        run.downloads.append(downloaded)
        download_status = downloaded["status"]
        counter = (
            "download_reused"
            if download_status == "unchanged" and run.stage != "download"
            else download_status
        )
        run.summary[counter] += 1
        run.logger.event(
            download_status,
            **run.error_context,
            local_path=downloaded["local_path"],
            operation="download",
        )
    run.error_context = {}
    write_json(Path(run.summary["download_manifest_path"]), run.downloads)
    run.summary["downloads_sha256"] = file_digest(
        Path(run.summary["download_manifest_path"])
    )


def is_media(metadata):
    mime = (metadata.get("mime_type") or "").strip().lower()
    return (
        mime.startswith(("audio/", "video/"))
        or Path(metadata["name"]).suffix.lower() in MEDIA_EXTENSIONS
    )


def download_directory(config):
    return config.storage_directory / f"{config.area}_documents"


def download_destination(directory, catalog, document_key, name):
    if (
        not name
        or name in {".", ".."}
        or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
        or name.endswith((" ", "."))
        or re.fullmatch(
            r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", name, re.IGNORECASE
        )
    ):
        raise ValueError(f"The original filename cannot be stored unchanged: {name!r}")
    if name.casefold() == "metadata.json":
        raise ValueError(
            "The filename metadata.json is reserved for the general document index."
        )
    candidate = directory / name
    owners = [
        row
        for row in catalog.rows("original_downloads")
        if row["original_path"].casefold() == str(candidate).casefold()
    ]
    if any(row["document_key"] != document_key for row in owners):
        raise ValueError(
            f"Different documents have the same name: {name}. No file was overwritten."
        )
    if candidate.exists() and not owners:
        raise FileExistsError(
            f"Download destination contains an untracked file: {name}"
        )
    return candidate


def write_download_metadata(config, catalog):
    directory = download_directory(config)
    rows = catalog.download_records(config.profile)
    documents = []
    latest = {}
    for row in rows:
        previous = latest.get(row["document_key"])
        if previous is None or row["last_seen"] > previous["last_seen"]:
            latest[row["document_key"]] = row
    for row in rows:
        if Path(row["original_path"]).parent != directory:
            continue
        source = json.loads(row.pop("metadata_json"))
        row["is_current"] = (
            row["download_key"] == latest[row["document_key"]]["download_key"]
        )
        path = row.pop("original_path")
        row["local_path"] = path if row["is_current"] else None
        row["sha256"] = row.pop("original_sha256")
        documents.append({**row, "file_path": source["file_path"], "source": source})
    path = directory / "metadata.json"
    write_json(
        path,
        {
            "area": config.area,
            "profile": config.profile,
            "updated_at": utc_now(),
            "documents": documents,
        },
    )
    return path


def download_original(config, catalog, item, graph):
    metadata = json.loads(item["metadata_json"])
    if metadata.get("size") is not None and metadata["size"] > config.max_bytes:
        raise ValueError("Source exceeds configured max_bytes.")
    cached = catalog.latest_download(item["document_key"])
    reusable = False
    if (
        cached
        and metadata.get("etag")
        and cached["source_etag"] == metadata["etag"]
        and cached["name"] == metadata["name"]
    ):
        path = Path(cached["original_path"])
        if (
            path.is_file()
            and path.stat().st_size <= config.max_bytes
            and file_digest(path) == cached["original_sha256"]
        ):
            reusable = True
    directory = download_directory(config)
    destination = download_destination(
        directory, catalog, item["document_key"], metadata["name"]
    )
    directory.mkdir(parents=True, exist_ok=True)
    if reusable and Path(cached["original_path"]) == destination:
        cached["last_seen"] = utc_now()
        catalog.save_download(cached)
        return cached, "unchanged"
    staging = config.storage_directory / "staging"
    staging.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=staging) as temporary:
        suffix = Path(metadata["name"]).suffix.lower()
        original = Path(temporary) / f"original{suffix}"
        if reusable:
            shutil.copyfile(cached["original_path"], original)
        else:
            graph.download_item(
                item["drive_id"],
                item["item_id"],
                original,
                expected_etag=metadata.get("etag"),
                max_bytes=config.max_bytes,
            )
        if original.stat().st_size > config.max_bytes:
            raise ValueError("Downloaded source exceeds max_bytes.")
        checksum = file_digest(original)
        download_key = digest(json.dumps([checksum, metadata["name"]]))
        original.replace(destination)
        now = utc_now()
        row = {
            "document_key": item["document_key"],
            "download_key": download_key,
            "original_sha256": checksum,
            "name": metadata["name"],
            "source_etag": metadata.get("etag"),
            "original_path": str(destination),
            "created_at": cached["created_at"] if reusable else now,
            "last_seen": now,
        }
        catalog.save_download(row)
        return row, "unchanged" if reusable else "downloaded"


def download_item(config, catalog, item, graph):
    metadata = json.loads(item["metadata_json"])
    result = {
        "document_key": item["document_key"],
        "source_id": item["source_id"],
        "name": metadata["name"],
        "file_path": metadata["file_path"],
        "local_path": None,
        "sha256": None,
    }
    if is_media(metadata):
        return {**result, "status": "skipped_media"}
    row, status = download_original(config, catalog, item, graph)
    return {
        **result,
        "status": status,
        "local_path": row["original_path"],
        "sha256": row["original_sha256"],
    }
