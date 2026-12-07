import json
import mimetypes
from pathlib import Path
from urllib.parse import quote, urlsplit

import requests


METADATA_KEYS = {
    "sourceType",
    "displayName",
    "folderName",
    "ownerEmail",
    "embeddedColumn",
    "sheetName",
    "columnName",
}


class IncaAPIError(RuntimeError):
    pass


def canonical_base_url(value):
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(
            "Inca base URL must be HTTPS without credentials, query or fragment."
        )
    return f"https://{parsed.netloc.lower()}{parsed.path.rstrip('/')}"


class IncaClient:
    def __init__(
        self,
        token: str,
        agent_id: str,
        base_url: str = "https://api.inside.com.pe/api/hubai-management",
        timeout: int = 120,
    ):
        if not token or any(character in token for character in "\r\n"):
            raise ValueError("Configure a valid HUBAI_SOURCES_TOKEN.")
        base_url = canonical_base_url(base_url)
        self.token = token
        self.url = f"{base_url.rstrip('/')}/sources-api/agents/{quote(agent_id, safe='')}/sources"
        self.timeout = timeout
        self.session = requests.Session()

    def close(self):
        self.session.close()

    def _request(self, method, path="", **kwargs):
        try:
            response = self.session.request(
                method,
                self.url + path,
                headers={
                    "x-sources-api-token": self.token,
                    "Accept": "application/json",
                },
                timeout=(10, self.timeout),
                allow_redirects=False,
                **kwargs,
            )
        except requests.RequestException:
            raise IncaAPIError(
                "Connection failed. Reconcile the source listing before retrying a mutation."
            ) from None
        try:
            if not 200 <= response.status_code < 300:
                raise IncaAPIError(
                    f"Inca returned HTTP {response.status_code}; operation not confirmed."
                )
            if not response.content:
                return None
            try:
                return response.json()
            except ValueError:
                raise IncaAPIError(
                    "Inca returned invalid JSON; operation not confirmed."
                ) from None
        finally:
            response.close()

    def list_sources(self):
        sources = []
        seen = set()
        page = 1
        while page <= 10000:
            result = self._request("GET", params={"page": page, "pageSize": 50})
            if not isinstance(result, dict) or not isinstance(result.get("data"), list):
                raise IncaAPIError("Unexpected Inca listing format.")
            pages = (result.get("meta") or {}).get("totalPages")
            if not isinstance(pages, int) or isinstance(pages, bool) or pages < 0:
                raise IncaAPIError(
                    "Missing or invalid totalPages; listing may be incomplete."
                )
            for item in result["data"]:
                if (
                    not isinstance(item, dict)
                    or not item.get("id")
                    or str(item["id"]) in seen
                ):
                    raise IncaAPIError(
                        "Invalid or repeated source ID; listing may be incomplete."
                    )
                seen.add(str(item["id"]))
                sources.append(item)
            if page >= pages:
                return sources
            page += 1
        raise IncaAPIError("Inca pagination exceeded the supported limit.")

    def upload_source(self, file_path, metadata):
        path = Path(file_path)
        if path.suffix.lower() not in {
            ".pdf",
            ".docx",
            ".pptx",
            ".xlsx",
            ".txt",
            ".md",
        }:
            raise ValueError("Unsupported upload format.")
        if not 0 < path.stat().st_size <= 100 * 1024 * 1024:
            raise ValueError("Upload must contain data and be at most 100 MB.")
        if set(metadata) - METADATA_KEYS:
            raise ValueError("Unsupported Inca metadata keys.")
        if path.suffix.lower() == ".xlsx" and not metadata.get("embeddedColumn"):
            raise ValueError("Excel uploads require embeddedColumn.")
        with path.open("rb") as stream:
            result = self._request(
                "POST",
                files={
                    "file": (
                        path.name,
                        stream,
                        mimetypes.guess_type(path.name)[0]
                        or "application/octet-stream",
                    )
                },
                data={"data": json.dumps(metadata, ensure_ascii=False)},
            )
        if not isinstance(result, dict) or not result.get("id"):
            raise IncaAPIError(
                "Upload response has no ID. Reconcile the listing before retrying."
            )
        return result

    def delete_source(self, source_id):
        return self._request("DELETE", "/" + quote(str(source_id), safe=""))
