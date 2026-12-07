import json
from dataclasses import asdict
from pathlib import Path

from ...core.config import read_json
from ...core.storage import digest, file_digest
from ...documents.transformers import TRANSFORMER_VERSION
from .config import STAGES


def configuration_signature(config):
    return digest(
        json.dumps(
            {
                "profile": config.profile,
                "area": config.area,
                "tenant_id": config.tenant_id,
                "client_id": config.client_id,
                "sources": [asdict(source) for source in config.sources],
                "targets": [
                    {
                        "id": target.id,
                        "agent_id": target.agent_id,
                        "delete_missing": target.delete_missing,
                        "metadata": target.metadata,
                    }
                    for target in config.targets
                ],
                "storage_directory": str(config.storage_directory),
                "catalog_path": str(config.catalog_path),
                "max_bytes": config.max_bytes,
                "inca_base_url": config.inca_base_url,
                "transformer_version": TRANSFORMER_VERSION,
            },
            sort_keys=True,
        )
    )


def load_artifact(path, checksum):
    path = Path(path)
    if file_digest(path) != checksum:
        raise ValueError(
            f"Artifact checksum changed: {path.name}. Rerun its producing stage."
        )
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"Expected an artifact list in {path.name}.")
    return data


def load_previous_result(config, catalog, stage, previous):
    if not previous or "summary_path" not in previous:
        raise ValueError("A predecessor result is required for this stage.")
    summary = read_json(Path(previous["summary_path"]))
    expected = STAGES[STAGES.index(stage) - 1]
    if summary.get("stage") != expected or summary.get("status") != "success":
        raise ValueError(f"The predecessor must be a successful {expected} stage.")
    if summary.get("project") != "chatbot_documents" or summary.get(
        "config_signature"
    ) != configuration_signature(config):
        raise ValueError(
            "The predecessor configuration does not match this project/profile. Rerun inventory."
        )
    scopes = {
        row["source_id"]: row
        for row in catalog.rows("source_scopes", profile=config.profile)
    }
    if any(
        scopes.get(source.id, {}).get("inventory_run_id")
        != summary.get("inventory_run_id")
        for source in config.sources
    ):
        raise ValueError(
            "The inventory result is stale. Resume from the latest inventory."
        )
    fields = (
        "inventory_run_id",
        "config_signature",
        "completed_stages",
        "manifest_path",
        "items_path",
        "items_sha256",
        "download_manifest_path",
        "downloads_sha256",
        "download_directory",
        "download_metadata_path",
    )
    return {key: summary[key] for key in fields if key in summary}
