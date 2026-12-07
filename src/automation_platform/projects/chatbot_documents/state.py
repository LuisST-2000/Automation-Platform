import json
from contextlib import contextmanager
from pathlib import Path

from filelock import FileLock

from ...core.logging import utc_now
from ...core.storage import digest, write_json

TABLES = (
    "pipeline_runs",
    "source_scopes",
    "source_items",
    "item_observations",
    "document_versions",
    "original_downloads",
    "document_sync",
    "sync_events",
)


class StateStore:
    def __init__(self, path: Path, event_callback=None):
        self.path = Path(path)
        self.event_callback = event_callback
        if self.path.suffix != ".json":
            raise ValueError("The catalog must use a .json file.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = FileLock(self.path.with_suffix(".lock"), timeout=30)
        with self.lock:
            if self.path.exists():
                self._read()
            else:
                write_json(
                    self.path, {"schema_version": 1, **{table: [] for table in TABLES}}
                )

    def _read(self):
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if data.get("schema_version") != 1 or any(
            not isinstance(data.get(table), list) for table in TABLES
        ):
            raise ValueError(
                "Invalid JSON catalog; the existing state was not modified."
            )
        return data

    @contextmanager
    def _transaction(self):
        with self.lock:
            data = self._read()
            yield data
            write_json(self.path, data)

    def rows(self, table, **filters):
        if table not in TABLES:
            raise ValueError(f"Unknown catalog collection: {table}")
        with self.lock:
            return [
                row
                for row in self._read()[table]
                if all(row.get(key) == value for key, value in filters.items())
            ]

    def _upsert(self, table, row, keys):
        with self._transaction() as data:
            previous = next(
                (
                    entry
                    for entry in data[table]
                    if all(entry.get(key) == row[key] for key in keys)
                ),
                None,
            )
            if previous is None:
                data[table].append(dict(row))
            else:
                created = previous.get("created_at")
                previous.update(row)
                if created is not None:
                    previous["created_at"] = created

    def start_run(self, run_id, profile, stage):
        self._upsert(
            "pipeline_runs",
            {
                "run_id": run_id,
                "profile": profile,
                "stage": stage,
                "status": "running",
                "started_at": utc_now(),
                "finished_at": None,
                "result_json": None,
            },
            ("run_id",),
        )

    def finish_run(self, run_id, status, result):
        self._upsert(
            "pipeline_runs",
            {
                "run_id": run_id,
                "status": status,
                "finished_at": utc_now(),
                "result_json": json.dumps(result),
            },
            ("run_id",),
        )

    def record_inventory(self, run_id, profile, snapshots):
        now = utc_now()
        with self._transaction() as data:
            for source_id, signature, items in snapshots:
                scope = next(
                    (
                        row
                        for row in data["source_scopes"]
                        if row["profile"] == profile and row["source_id"] == source_id
                    ),
                    None,
                )
                if scope and scope["signature"] != signature:
                    raise ValueError(
                        f"Source scope changed for {source_id}. Use a new source ID for a different folder or recursion policy."
                    )
                if scope is None:
                    scope = {
                        "profile": profile,
                        "source_id": source_id,
                        "signature": signature,
                    }
                    data["source_scopes"].append(scope)
                scope["inventory_run_id"] = run_id
                scoped = {
                    row["document_key"]: row
                    for row in data["source_items"]
                    if row["profile"] == profile and row["source_id"] == source_id
                }
                for row in scoped.values():
                    row["status"] = "missing"
                seen = set()
                for metadata in items:
                    key = digest(
                        json.dumps(
                            [profile, source_id, metadata["drive_id"], metadata["id"]]
                        )
                    )
                    if key in seen:
                        raise ValueError("Duplicate source item in inventory.")
                    seen.add(key)
                    row = scoped.get(key)
                    if row is None:
                        row = {
                            "document_key": key,
                            "profile": profile,
                            "source_id": source_id,
                            "drive_id": metadata["drive_id"],
                            "item_id": metadata["id"],
                            "first_seen": now,
                            "latest_version": None,
                            "prepared_etag": None,
                            "prepared_name": None,
                            "processing_status": None,
                        }
                        data["source_items"].append(row)
                        scoped[key] = row
                    row.update(
                        kind=metadata["kind"],
                        metadata_json=json.dumps(
                            metadata, ensure_ascii=False, sort_keys=True
                        ),
                        status="present",
                        last_seen=now,
                    )
                for row in scoped.values():
                    data["item_observations"].append(
                        {
                            "run_id": run_id,
                            "document_key": row["document_key"],
                            "metadata_json": row["metadata_json"],
                            "status": row["status"],
                        }
                    )

    def items(self, profile, source_ids):
        return [
            row
            for row in self.rows("source_items", profile=profile)
            if row["source_id"] in source_ids
        ]

    def version(self, document_key, version_key):
        rows = self.rows(
            "document_versions", document_key=document_key, version_key=version_key
        )
        return rows[0] if rows else None

    def save_version(self, row):
        self._upsert("document_versions", row, ("document_key", "version_key"))

    def latest_download(self, document_key):
        return max(
            self.rows("original_downloads", document_key=document_key),
            key=lambda row: row["last_seen"],
            default=None,
        )

    def save_download(self, row):
        self._upsert("original_downloads", row, ("document_key", "download_key"))

    def download_records(self, profile):
        with self.lock:
            data = self._read()
        items = {
            row["document_key"]: row
            for row in data["source_items"]
            if row["profile"] == profile
        }
        return [
            {
                **row,
                **{
                    key: items[row["document_key"]][key]
                    for key in (
                        "source_id",
                        "drive_id",
                        "item_id",
                        "status",
                        "metadata_json",
                    )
                },
            }
            for row in data["original_downloads"]
            if row["document_key"] in items
        ]

    def mark_prepared(self, key, version_key, etag, name, status="ready"):
        self._upsert(
            "source_items",
            {
                "document_key": key,
                "latest_version": version_key,
                "prepared_etag": etag,
                "prepared_name": name,
                "processing_status": status,
            },
            ("document_key",),
        )

    def mark_processing(self, key, status):
        self._upsert(
            "source_items",
            {"document_key": key, "processing_status": status},
            ("document_key",),
        )

    def sync_state(self, profile, target_key, document_key):
        rows = self.rows(
            "document_sync",
            profile=profile,
            target_key=target_key,
            document_key=document_key,
        )
        return (
            rows[0]
            if rows
            else {
                "profile": profile,
                "target_key": target_key,
                "document_key": document_key,
                "active_version": None,
                "active_remote_id": None,
                "pending_version": None,
                "pending_remote_id": None,
                "pending_filename": None,
                "retired_json": "[]",
            }
        )

    def save_sync_state(self, state):
        self._upsert("document_sync", state, ("profile", "target_key", "document_key"))

    def sync_event(
        self,
        run_id,
        target_id,
        document_key,
        operation,
        remote_id=None,
        version_key=None,
    ):
        with self._transaction() as data:
            data["sync_events"].append(
                {
                    "event_id": len(data["sync_events"]) + 1,
                    "run_id": run_id,
                    "target_id": target_id,
                    "document_key": document_key,
                    "operation": operation,
                    "remote_id": remote_id,
                    "version_key": version_key,
                    "timestamp": utc_now(),
                }
            )
        if self.event_callback:
            self.event_callback(
                operation,
                document_key=document_key,
                target_id=target_id,
                remote_id=remote_id,
                version_key=version_key,
            )
