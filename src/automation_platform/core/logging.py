import base64
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from filelock import FileLock

from .storage import write_json

MESSAGES = {
    "started": "Inicio de ejecución",
    "source_scanned": "Carpeta revisada",
    "inventory_recorded": "Inventario guardado",
    "inventory_loaded": "Inventario reutilizado",
    "downloaded": "Archivo descargado",
    "prepared": "Documento preparado",
    "unchanged": "Archivo sin cambios",
    "skipped_media": "Audio/video omitido",
    "unsupported": "Formato sin conversor",
    "upload_requested": "Carga solicitada a Inca",
    "upload_accepted": "Carga aceptada por Inca",
    "activated": "Documento confirmado en Inca",
    "delete_requested": "Baja solicitada a Inca",
    "deleted": "Baja confirmada en Inca",
    "processing_failed": "Inca no pudo procesar el documento",
    "sync_started": "Inicio de sincronización",
    "sync_finished": "Sincronización revisada",
    "finished": "Ejecución finalizada",
    "failed": "Ejecución fallida",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def save_run_summary(directory: Path, summary):
    write_json(directory / "summary.json", summary)
    day = directory.parent
    fields = (
        "run_id",
        "project",
        "area",
        "profile",
        "stage",
        "status",
        "started_at",
        "finished_at",
        "duration_seconds",
        "files",
        "downloaded",
        "download_reused",
        "prepared",
        "unchanged",
        "unsupported",
        "skipped_media",
        "summary_path",
        "log_path",
        "events_path",
        "manifest_path",
    )
    entry = {key: summary[key] for key in fields if key in summary}
    path = day / "executions.json"
    with FileLock(day / ".executions.lock", timeout=30):
        data = (
            json.loads(path.read_text(encoding="utf-8"))
            if path.exists()
            else {"schema_version": 1, "executions": []}
        )
        entries = {row["run_id"]: row for row in data["executions"]}
        entries[entry["run_id"]] = entry
        data["executions"] = sorted(
            entries.values(), key=lambda row: (row["started_at"], row["run_id"])
        )
        write_json(path, data)


class JsonFormatter(logging.Formatter):
    def format(self, record):
        return json.dumps(
            {
                "schema_version": 2,
                "timestamp": datetime.fromtimestamp(
                    record.created, timezone.utc
                ).isoformat(timespec="milliseconds"),
                "level": record.levelname,
                "event": record.event,
                "message": record.getMessage(),
                "context": record.context,
                "details": record.details,
            },
            ensure_ascii=False,
        )


class TextFormatter(logging.Formatter):
    def __init__(self, zone):
        super().__init__()
        self.zone = ZoneInfo(zone)

    def format(self, record):
        timestamp = datetime.fromtimestamp(record.created, self.zone).isoformat(
            timespec="seconds"
        )
        fields = " | ".join(
            f"{key}={value}"
            for key, value in record.details.items()
            if value is not None and key != "document_key"
        )
        text = (
            f"{timestamp} | {record.levelname} | "
            f"{record.context['project']}/{record.context['area']}/{record.context['profile']} | "
            f"{record.context['stage']} | run={record.context['run_id']} | "
            f"{record.getMessage()}" + (f" | {fields}" if fields else "")
        )
        return text.replace("\r", "\\r").replace("\n", "\\n")


class TaskLogHandler(logging.Handler):
    def emit(self, record):
        target = logging.getLogger("automation_platform.events")
        if target.hasHandlers():
            target.log(record.levelno, "%s", self.format(record))


class RunLogger:
    def __init__(
        self,
        directory: Path,
        *,
        project,
        area,
        profile,
        stage,
        run_id,
        timezone="America/Lima",
        secrets=(),
    ):
        directory.mkdir(parents=True, exist_ok=True)
        self.events_path = directory / "events.jsonl"
        self.text_path = directory / "execution.log"
        self.context = {
            "project": project,
            "area": area,
            "profile": profile,
            "stage": stage,
            "run_id": run_id,
        }
        values = {value for value in secrets if value}
        values.update(
            "u!" + base64.urlsafe_b64encode(value.encode()).decode().rstrip("=")
            for value in tuple(values)
            if value.startswith("https://")
        )
        self.secrets = sorted(values, key=len, reverse=True)
        self.context = self.sanitize(self.context)
        self.logger = logging.Logger(
            f"automation_platform.{run_id}", level=logging.INFO
        )
        self.logger.propagate = False
        try:
            for path, formatter in (
                (self.events_path, JsonFormatter()),
                (self.text_path, TextFormatter(timezone)),
            ):
                handler = logging.FileHandler(path, encoding="utf-8")
                handler.setFormatter(formatter)
                self.logger.addHandler(handler)
            handler = TaskLogHandler()
            handler.setFormatter(TextFormatter(timezone))
            self.logger.addHandler(handler)
        except Exception:
            self.close()
            raise

    def sanitize(self, value):
        if isinstance(value, dict):
            return {key: self.sanitize(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.sanitize(item) for item in value]
        if value is None or isinstance(value, (int, float, bool)):
            return value
        value = str(value)
        for secret in self.secrets:
            if len(secret) < 8:
                value = re.sub(
                    r"(?<!\w)" + re.escape(secret) + r"(?!\w)", "[REDACTED]", value
                )
            else:
                value = value.replace(secret, "[REDACTED]")
        return value

    def event(self, event, **details):
        failed = (
            event in {"failed", "processing_failed"}
            or details.get("status") == "failed"
        )
        level = (
            logging.ERROR
            if failed
            else logging.WARNING
            if event == "unsupported"
            else logging.INFO
        )
        self.logger.log(
            level,
            MESSAGES.get(event, event.replace("_", " ")),
            extra={
                "event": event,
                "context": self.context,
                "details": self.sanitize(details),
            },
        )

    def close(self):
        for handler in self.logger.handlers[:]:
            handler.close()
            self.logger.removeHandler(handler)
