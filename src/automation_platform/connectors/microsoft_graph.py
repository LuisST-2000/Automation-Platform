import base64
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic
from urllib.parse import quote, urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

GRAPH_URL = "https://graph.microsoft.com/v1.0"


def validate_page(page):
    if not isinstance(page, dict) or not isinstance(page.get("value"), list):
        raise ValueError("Invalid Graph listing; inventory is incomplete.")
    next_url = page.get("@odata.nextLink")
    if next_url is not None:
        if not isinstance(next_url, str):
            raise ValueError("Invalid Graph pagination link.")
        parsed = urlsplit(next_url)
        if (
            parsed.scheme != "https"
            or parsed.netloc != "graph.microsoft.com"
            or not parsed.path.startswith("/v1.0/")
        ):
            raise ValueError("Invalid Graph pagination origin.")
    return page["value"], next_url


class GraphClient:
    def __init__(self, tenant_id: str, client_id: str, client_secret: str):
        self.tenant_id = tenant_id
        self.client_id = client_id
        self.client_secret = client_secret
        self.session = requests.Session()
        self.session.mount(
            "https://",
            HTTPAdapter(
                max_retries=Retry(
                    total=5,
                    backoff_factor=1,
                    status_forcelist=(429, 500, 502, 503, 504),
                    allowed_methods=("GET",),
                    respect_retry_after_header=True,
                )
            ),
        )
        self._token = ""
        self._expires_at = 0.0

    def close(self) -> None:
        self.session.close()

    def _headers(self) -> dict:
        if monotonic() >= self._expires_at:
            with self.session.post(
                f"https://login.microsoftonline.com/{self.tenant_id}/oauth2/v2.0/token",
                data={
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "scope": "https://graph.microsoft.com/.default",
                    "grant_type": "client_credentials",
                },
                timeout=(10, 60),
            ) as response:
                response.raise_for_status()
                token = response.json()
            self._token = token["access_token"]
            self._expires_at = monotonic() + token["expires_in"] - 60
        return {"Authorization": f"Bearer {self._token}"}

    def get_json(self, url: str) -> dict:
        response = None
        try:
            with self.session.get(
                url, headers=self._headers(), timeout=(10, 60)
            ) as response:
                response.raise_for_status()
                return response.json()
        except requests.HTTPError as error:
            failed = response if response is not None else error.response
            status = getattr(failed, "status_code", "unknown")
            status = status if isinstance(status, int) else "unknown"
            raise requests.HTTPError(
                f"Microsoft Graph returned HTTP {status}."
            ) from None
        except requests.RequestException:
            raise requests.ConnectionError(
                "Microsoft Graph request could not be completed."
            ) from None

    def resolve_folder_url(self, folder_url: str) -> dict:
        folder_url = folder_url.strip()
        parsed = urlsplit(folder_url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError(
                "FOLDER_URL debe ser un enlace HTTPS de una carpeta compartida."
            )
        if "/_layouts/" in parsed.path.lower():
            raise ValueError(
                "Usa el enlace de 'Copiar vínculo', no la URL de la vista del navegador."
            )
        encoded = (
            base64.urlsafe_b64encode(folder_url.encode("utf-8"))
            .decode("ascii")
            .rstrip("=")
        )
        item = self.get_json(f"{GRAPH_URL}/shares/u!{encoded}/driveItem")
        item = item.get("remoteItem", item)
        if "folder" not in item:
            raise ValueError("El enlace debe identificar una carpeta, no un archivo.")
        drive_id = item["parentReference"]["driveId"]
        folder_id = item["id"]
        names = []
        visited = set()
        while "root" not in item:
            if item["id"] in visited:
                raise ValueError("Graph devolvió una jerarquía circular.")
            visited.add(item["id"])
            names.append(item["name"])
            parent_id = item.get("parentReference", {}).get("id")
            if not parent_id:
                raise ValueError(
                    "No se pudo obtener la ruta completa hasta la raíz de la unidad."
                )
            item = self.get_json(
                f"{GRAPH_URL}/drives/{quote(drive_id, safe='')}/items/{quote(parent_id, safe='')}"
            )
        return {
            "drive_id": drive_id,
            "folder_id": folder_id,
            "folder_path": "/".join(reversed(names)),
        }

    def resolve_folder(self, drive_id: str, folder_path: str) -> dict:
        root = f"{GRAPH_URL}/drives/{quote(drive_id, safe='')}/root"
        path = folder_path.strip("/")
        item = self.get_json(f"{root}:/{quote(path, safe='/')}" if path else root)
        if "folder" not in item:
            raise ValueError("The source must identify a folder.")
        return {"drive_id": drive_id, "folder_id": item["id"], "folder_path": path}

    def iter_items(
        self,
        drive_id: str,
        folder_path: str,
        recursive: bool = True,
        folder_id: str | None = None,
    ):
        if folder_id is None:
            folder_id = self.resolve_folder(drive_id, folder_path)["folder_id"]
        base = f"{GRAPH_URL}/drives/{quote(drive_id, safe='')}/items"
        root = self.get_json(f"{base}/{quote(folder_id, safe='')}")

        def record(item, parent, path):
            return {
                "drive_id": drive_id,
                "id": item["id"],
                "name": item["name"],
                "kind": "folder" if "folder" in item else "file",
                "folder_path": parent,
                "file_path": path,
                "file_url": item.get("webUrl"),
                "etag": item.get("eTag"),
                "size": item.get("size"),
                "created_at": item.get("createdDateTime"),
                "modified_at": item.get("lastModifiedDateTime"),
                "parent_id": item.get("parentReference", {}).get("id"),
                "mime_type": item.get("file", {}).get("mimeType"),
            }

        if "folder" not in root:
            raise ValueError("The source is no longer a folder.")
        yield record(root, folder_path.rpartition("/")[0], folder_path)
        pending = [(folder_id, folder_path)]
        while pending:
            current_id, current_path = pending.pop()
            url = (
                f"{base}/{quote(current_id, safe='')}/children?$top=200"
                "&$select=id,name,webUrl,file,folder,eTag,size,createdDateTime,lastModifiedDateTime,parentReference"
            )
            while url:
                page = self.get_json(url)
                entries, next_url = validate_page(page)
                for item in entries:
                    if "file" not in item and "folder" not in item:
                        raise ValueError(
                            "Unsupported Graph item type; inventory is incomplete."
                        )
                    path = "/".join(
                        part for part in (current_path, item["name"]) if part
                    )
                    yield record(item, current_path, path)
                    if "folder" in item and recursive:
                        pending.append((item["id"], path))
                url = next_url

    def download_item(
        self,
        drive_id,
        item_id,
        destination,
        expected_etag=None,
        max_bytes=100 * 1024 * 1024,
    ):
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        base = f"{GRAPH_URL}/drives/{quote(drive_id, safe='')}/items/{quote(item_id, safe='')}"
        temporary = None
        try:
            response = self.session.get(
                f"{base}/content",
                headers=self._headers(),
                stream=True,
                allow_redirects=False,
                timeout=(10, 120),
            )
            if response.status_code == 302:
                location = response.headers.get("Location", "")
                response.close()
                if urlsplit(location).scheme != "https":
                    raise ValueError("Invalid Graph download redirect.")
                response = self.session.get(location, stream=True, timeout=(10, 120))
            with response:
                response.raise_for_status()
                if response.status_code != 200:
                    raise ValueError("Unexpected Graph download response.")
                count = 0
                with NamedTemporaryFile(
                    dir=destination.parent, suffix=".part", delete=False
                ) as stream:
                    temporary = Path(stream.name)
                    for chunk in response.iter_content(chunk_size=1024 * 1024):
                        count += len(chunk)
                        if count > max_bytes:
                            raise ValueError("Source exceeds max_bytes.")
                        stream.write(chunk)
            current = self.get_json(f"{base}?$select=id,eTag,size")
            if expected_etag and current.get("eTag") != expected_etag:
                raise ValueError("Source changed during download; retry the inventory.")
            if current.get("size") is not None and current["size"] != count:
                raise ValueError("Downloaded size does not match Graph metadata.")
            temporary.replace(destination)
            return destination
        except requests.RequestException:
            raise RuntimeError(
                "Graph download failed; the destination was not replaced."
            ) from None
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
