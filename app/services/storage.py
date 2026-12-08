"""Private photo and chart storage in Supabase Storage, through small httpx calls (D-013).

Photos are health data: the bucket is private, and a photo is only ever shown
through a signed URL that expires. Endpoints (storage-api, verified Dec 2026):
  POST /storage/v1/bucket                    create a bucket
  POST /storage/v1/object/{bucket}/{path}    upload (multipart, field "file")
  POST /storage/v1/object/sign/{bucket}/{path}  {"expiresIn": s}
      -> {"signedURL": "/object/sign/..."} (relative to /storage/v1)

Auth: the new `sb_secret_...` keys go only in the `apikey` header (they are not
JWTs); a legacy service_role JWT also goes in `Authorization: Bearer`.
If storage isn't configured, `NoStorage` keeps things working without photos saved.
"""

from typing import Protocol

import httpx

from app.errors import ExternalServiceError
from app.log import get_logger

log = get_logger(__name__)

PHOTO_BUCKET = "photos"
CHART_BUCKET = "charts"


class Storage(Protocol):
    async def upload(self, bucket: str, path: str, data: bytes, content_type: str) -> str | None:
        """Store the bytes; return the stored path, or None if storage is off."""
        ...

    async def signed_url(self, bucket: str, path: str, expires_in_seconds: int) -> str | None: ...


class NoStorage:
    """Used when SUPABASE_URL / SUPABASE_SERVICE_KEY aren't set."""

    async def upload(self, bucket: str, path: str, data: bytes, content_type: str) -> str | None:
        return None

    async def signed_url(self, bucket: str, path: str, expires_in_seconds: int) -> str | None:
        return None


class SupabaseStorage:
    def __init__(self, project_url: str, service_key: str, http: httpx.AsyncClient) -> None:
        self._base = project_url.rstrip("/") + "/storage/v1"
        self._headers = {"apikey": service_key}
        if not service_key.startswith("sb_"):  # a legacy JWT key
            self._headers["Authorization"] = f"Bearer {service_key}"
        self._http = http
        self._ready_buckets: set[str] = set()

    async def _ensure_bucket(self, bucket: str) -> None:
        if bucket in self._ready_buckets:
            return
        response = await self._http.post(
            f"{self._base}/bucket",
            headers=self._headers,
            json={"id": bucket, "name": bucket, "public": False},
        )
        # 400/409 = it already exists, which is fine.
        if response.status_code not in (200, 201, 400, 409):
            raise ExternalServiceError(f"storage bucket status {response.status_code}")
        self._ready_buckets.add(bucket)

    async def upload(self, bucket: str, path: str, data: bytes, content_type: str) -> str | None:
        try:
            await self._ensure_bucket(bucket)
            response = await self._http.post(
                f"{self._base}/object/{bucket}/{path}",
                headers={**self._headers, "x-upsert": "true"},
                files={"file": (path.rsplit("/", 1)[-1], data, content_type)},
                timeout=30.0,
            )
        except httpx.HTTPError as error:
            raise ExternalServiceError("storage upload failed") from error
        if response.status_code not in (200, 201):
            raise ExternalServiceError(f"storage upload status {response.status_code}")
        return path

    async def signed_url(self, bucket: str, path: str, expires_in_seconds: int) -> str | None:
        try:
            response = await self._http.post(
                f"{self._base}/object/sign/{bucket}/{path}",
                headers=self._headers,
                json={"expiresIn": expires_in_seconds},
            )
            response.raise_for_status()
            relative: object = response.json().get("signedURL")
        except (httpx.HTTPError, ValueError) as error:
            raise ExternalServiceError("storage sign failed") from error
        if not isinstance(relative, str):
            raise ExternalServiceError("storage sign returned no URL")
        return self._base + relative
