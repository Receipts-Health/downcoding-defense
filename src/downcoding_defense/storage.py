# SPDX-License-Identifier: AGPL-3.0-only

"""Object storage for raw 835s and generated packets.

The DEFAULT backend is the local filesystem, rooted at LOCAL_STORAGE_ROOT
(default: ./.downcoding-storage). This makes the engine fully self-hostable
with no cloud credentials.

Google Cloud Storage is OPT-IN: it is used only when STORAGE_BACKEND=gcs (or a
GCS bucket env var is explicitly set). The `google.cloud.storage` import is
lazy (inside `_client`), so a base install needs no GCS dependency. Install the
optional `gcs` extra to enable it.

The pipeline (`pipeline.analyze`) does no I/O and does not import this module;
it exists for hosted/worker deployments that want a shared object store.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

_PROJECT = os.getenv("GCP_PROJECT_ID", "")
_RAW_BUCKET = os.getenv("GCS_RAW_835_BUCKET", "receipts-raw-835")
_PACKETS_BUCKET = os.getenv("GCS_PACKETS_BUCKET", "receipts-packets")
# Private bucket holding the de-identified public Index snapshot. The web app
# reads it server-side at build/ISR; it never contains PHI by construction.
_PUBLISHED_BUCKET = os.getenv("GCS_PUBLISHED_BUCKET", "receipts-published")

# Local-filesystem storage root. This is the default backend.
LOCAL_STORAGE_ROOT = Path(os.getenv("LOCAL_STORAGE_ROOT", ".downcoding-storage"))


def _use_gcs() -> bool:
    """GCS is opt-in. Enabled only when STORAGE_BACKEND=gcs or a GCS bucket env
    var was explicitly set. MOCK_EXTERNAL always forces the local backend."""
    if os.getenv("MOCK_EXTERNAL") == "true":
        return False
    if os.getenv("STORAGE_BACKEND", "").lower() == "gcs":
        return True
    return any(
        os.getenv(v) is not None
        for v in ("GCS_RAW_835_BUCKET", "GCS_PACKETS_BUCKET", "GCS_PUBLISHED_BUCKET")
    )


def _local_path(bucket: str, object_path: str) -> Path:
    return LOCAL_STORAGE_ROOT / bucket / object_path


def _client() -> Any:
    from google.cloud import storage  # noqa: PLC0415

    return storage.Client(project=_PROJECT or None)


def fetch_raw(object_path: str) -> bytes:
    if not _use_gcs():
        path = _local_path(_RAW_BUCKET, object_path)
        if not path.exists():
            raise FileNotFoundError(f"local storage object not found: {path}")
        return path.read_bytes()
    blob = _client().bucket(_RAW_BUCKET).blob(object_path)
    data: bytes = blob.download_as_bytes()
    return data


def upload_packet(object_path: str, data: bytes, content_type: str) -> None:
    if not _use_gcs():
        path = _local_path(_PACKETS_BUCKET, object_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return
    blob = _client().bucket(_PACKETS_BUCKET).blob(object_path)
    blob.upload_from_string(data, content_type=content_type)


_signer_email_cache: str | None = None


def _runtime_sa_email() -> str | None:
    """The attached service account's email, from the GCP metadata server.

    Cloud Run runtime credentials are token-only, so V4 signing goes through the
    IAM signBlob API, which needs the signer's real email (compute creds report
    'default', which signBlob rejects). Cached after first lookup.
    """
    global _signer_email_cache
    if _signer_email_cache is not None:
        return _signer_email_cache
    import urllib.request  # noqa: PLC0415

    try:
        req = urllib.request.Request(
            "http://metadata.google.internal/computeMetadata/v1/instance/"
            "service-accounts/default/email",
            headers={"Metadata-Flavor": "Google"},
        )
        with urllib.request.urlopen(req, timeout=2) as resp:  # noqa: S310
            _signer_email_cache = resp.read().decode("utf-8").strip()
    except Exception:  # noqa: BLE001 — fall back to credential-reported email
        _signer_email_cache = ""
    return _signer_email_cache or None


def signed_download_url(object_path: str, expires_minutes: int = 60) -> str:
    if not _use_gcs():
        # Local backend: there is nothing to sign — return a file:// URL to the
        # packet on disk (expiry is meaningless locally and ignored).
        return _local_path(_PACKETS_BUCKET, object_path).resolve().as_uri()
    from datetime import timedelta  # noqa: PLC0415

    import google.auth  # noqa: PLC0415
    from google.auth.transport import requests as ga_requests  # noqa: PLC0415

    blob = _client().bucket(_PACKETS_BUCKET).blob(object_path)

    # On Cloud Run the credentials are token-only (no private key), so V4 signing
    # must use the IAM signBlob API. That call needs a cloud-platform-scoped
    # token (the storage client's token is storage-scoped → 403), plus the signer
    # SA email (the SA has tokenCreator on itself). NB the Python client uses
    # `method=` (HTTP verb), not `action=` (the Node client's API). This whole
    # path is mock-bypassed locally, so all of this only surfaces against real GCS.
    sign_creds, _ = google.auth.default(
        scopes=["https://www.googleapis.com/auth/cloud-platform"]
    )
    sign_creds.refresh(ga_requests.Request())
    signer_email = _runtime_sa_email() or getattr(sign_creds, "service_account_email", None)
    url: str = blob.generate_signed_url(
        version="v4",
        method="GET",
        expiration=timedelta(minutes=expires_minutes),
        service_account_email=signer_email,
        access_token=sign_creds.token,
    )
    return url


def delete_raw(object_path: str) -> None:
    if not _use_gcs():
        path = _local_path(_RAW_BUCKET, object_path)
        path.unlink(missing_ok=True)
        return
    blob = _client().bucket(_RAW_BUCKET).blob(object_path)
    blob.delete(if_generation_match=None)


def put_published(object_path: str, data: bytes, content_type: str = "application/json") -> None:
    """Write an object to the private published-snapshot bucket. Shared with the
    web app via MOCK_GCS_ROOT in mock mode so dev round-trips without GCS."""
    if not _use_gcs():
        path = _local_path(_PUBLISHED_BUCKET, object_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return
    blob = _client().bucket(_PUBLISHED_BUCKET).blob(object_path)
    # Short cache: the web app reads at ISR, and blue/green pointer swaps must
    # be picked up promptly. The object name is timestamped so it is immutable;
    # current.json is the only mutable object and must not be cached hard.
    blob.cache_control = "no-cache"
    blob.upload_from_string(data, content_type=content_type)


def read_published(object_path: str) -> bytes | None:
    """Read an object from the published bucket, or None if it does not exist."""
    if not _use_gcs():
        path = _local_path(_PUBLISHED_BUCKET, object_path)
        return path.read_bytes() if path.exists() else None
    blob = _client().bucket(_PUBLISHED_BUCKET).blob(object_path)
    if not blob.exists():
        return None
    data: bytes = blob.download_as_bytes()
    return data
