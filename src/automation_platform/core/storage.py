import hashlib
import json
import os
import re
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile

from filelock import FileLock


def safe_filename(value: str, max_length: int = 48) -> str:
    value = unicodedata.normalize("NFKC", value)
    value = (
        re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value).strip().rstrip(" .") or "document"
    )
    reserved = {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
    if value.split(".", 1)[0].upper() in reserved:
        value = "_" + value
    suffix = Path(value).suffix
    suffix = suffix if len(suffix) <= 12 else ""
    if len(value) > max_length:
        value = value[: max_length - len(suffix)].rstrip(" .") + suffix
    return value


def artifact_directory(
    base: Path, document_key: str, name: str, version_key: str, kind: str
) -> Path:
    document = f"{safe_filename(Path(name).stem, 24)}__{document_key[:16]}"
    return base / kind / document / f"v_{version_key[:16]}"


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def file_digest(path: Path) -> str:
    with Path(path).open("rb") as stream:
        result = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def write_json(path: Path, value) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as output:
            temporary = Path(output.name)
            json.dump(value, output, indent=2, ensure_ascii=False)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


@contextmanager
def job_lock(directory: Path, profile: str):
    directory.mkdir(parents=True, exist_ok=True)
    with FileLock(directory / f"{profile}.lock", timeout=0):
        yield
