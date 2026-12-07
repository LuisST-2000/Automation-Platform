import os
from dataclasses import dataclass, field
from pathlib import Path

from ...core.config import identifier, load_environment, read_json

DEFAULT_ROOT = Path(
    os.environ.get("AUTOMATION_ROOT", Path(__file__).resolve().parents[4])
)
DEFAULT_GENERAL = DEFAULT_ROOT / "config/general.json"
STAGES = ("inventory", "download", "prepare", "plan", "sync")


def list_profiles(config_path: Path = DEFAULT_GENERAL) -> dict:
    projects = read_json(Path(config_path).parent / "projects.json")
    profiles = projects["chatbot_documents"]["profiles"]
    if not isinstance(profiles, dict) or any(
        not isinstance(value, dict) for value in profiles.values()
    ):
        raise ValueError("Profiles must be JSON objects in projects.json.")
    return profiles


@dataclass(frozen=True)
class SourceConfig:
    id: str
    folder_url: str = field(default="", repr=False)
    drive_id: str = ""
    folder_path: str = ""
    recursive: bool = True


@dataclass(frozen=True)
class TargetConfig:
    id: str
    agent_id: str
    api_token: str = field(repr=False)
    delete_missing: bool = False
    metadata: dict = field(default_factory=dict)


@dataclass(frozen=True)
class JobConfig:
    profile: str
    area: str
    tenant_id: str
    client_id: str
    client_secret: str = field(repr=False)
    sources: tuple[SourceConfig, ...]
    targets: tuple[TargetConfig, ...]
    storage_directory: Path
    catalog_path: Path
    output_directory: Path
    logs_directory: Path
    schedule: str | None = None
    timezone: str = "America/Lima"
    max_bytes: int = 100 * 1024 * 1024
    inca_base_url: str = "https://api.inside.com.pe/api/hubai-management"


def load_project_config(
    profile: str, config_path: Path = DEFAULT_GENERAL, env_path: Path | None = None
) -> JobConfig:
    profile = identifier(profile, "profile")
    config_path = Path(config_path).resolve()
    root = config_path.parent.parent
    general = read_json(config_path)
    registry = list_profiles(config_path)
    if profile not in registry:
        raise ValueError(f"Unknown profile. Available: {', '.join(registry)}")
    data = registry[profile]
    environment = load_environment(env_path or root / ".env")
    credentials = {}
    for key in ("TENANT_ID", "CLIENT_ID", "CLIENT_SECRET"):
        value = environment.get(f"GRAPH_{key}", "").strip()
        if not value:
            raise ValueError(f"Configure GRAPH_{key} in .env or the environment.")
        credentials[key.lower()] = value
    area = identifier(data.get("area"), "area")
    sources = []
    for item in data.get("sources", []):
        source_id = identifier(item.get("id"), "source id")
        folder_url = environment.get(item.get("folder_url_env", ""), "") or item.get(
            "folder_url", ""
        )
        if not folder_url and not item.get("drive_id"):
            raise ValueError(
                f"Configure {item.get('folder_url_env', 'folder_url')} or drive_id for source {source_id}."
            )
        recursive = item.get("recursive", True)
        if not isinstance(recursive, bool):
            raise ValueError("recursive must be true or false.")
        sources.append(
            SourceConfig(
                source_id,
                folder_url.strip(),
                item.get("drive_id", ""),
                item.get("folder_path", "").strip("/"),
                recursive,
            )
        )
    if not sources or len({item.id for item in sources}) != len(sources):
        raise ValueError("Configure at least one source with unique source IDs.")
    targets = []
    for item in data.get("targets", []):
        if item.get("enabled", True) is False:
            continue
        target_id = identifier(item.get("id"), "target id")
        agent_id = item.get("agent_id") or environment.get(
            item.get("agent_id_env", ""), ""
        )
        if not isinstance(agent_id, str) or not agent_id.strip():
            raise ValueError(f"Configure agent_id for target {target_id}.")
        delete_missing = item.get("delete_missing", False)
        if not isinstance(delete_missing, bool):
            raise ValueError("delete_missing must be true or false.")
        targets.append(
            TargetConfig(
                target_id,
                agent_id.strip(),
                environment.get(item.get("token_env", "HUBAI_SOURCES_TOKEN"), ""),
                delete_missing,
                item.get("metadata", {}),
            )
        )
    if len({item.id for item in targets}) != len(targets):
        raise ValueError("Target IDs must be unique.")
    storage = general.get("storage", {})

    def location(key, default):
        path = Path(storage.get(key, default))
        return path if path.is_absolute() else root / path

    max_bytes = data.get("max_bytes", 100 * 1024 * 1024)
    if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes <= 0:
        raise ValueError("max_bytes must be a positive integer.")
    return JobConfig(
        profile,
        area,
        **credentials,
        sources=tuple(sources),
        targets=tuple(targets),
        storage_directory=location("root", "data")
        / "chatbot_documents"
        / area
        / profile,
        catalog_path=location("root", "data")
        / "chatbot_documents"
        / "state"
        / "catalog.json",
        output_directory=location("output", "output")
        / "chatbot_documents"
        / area
        / profile,
        schedule=data.get("schedule"),
        logs_directory=location("output", "output") / "Logs",
        timezone=data.get("timezone", "America/Lima"),
        max_bytes=max_bytes,
        inca_base_url=environment.get(
            "HUBAI_BASE_URL", "https://api.inside.com.pe/api/hubai-management"
        ),
    )
