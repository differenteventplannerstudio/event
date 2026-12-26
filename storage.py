import json
import os
import re
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Tuple
from urllib.parse import urlparse

import config

SAFE_FILENAME_RE = re.compile(r"^[a-f0-9]{32}\.(jpg|jpeg|png|webp|gif|mp4|webm|mov)$")
_ALLOWED_BLOB_SUFFIXES = (".blob.vercel-storage.com",)


def save_uploaded_media(data: bytes, ext: str, content_type: str, folder: str = "gallery") -> Tuple[str, str]:
    """
    Stores validated media bytes.
    Returns (public_url, storage_backend).
    Uses Vercel Blob when BLOB_READ_WRITE_TOKEN is configured, else safe local disk.
    """
    safe_ext = ext.lower()
    if safe_ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".mp4", ".webm", ".mov"):
        raise ValueError("Unsupported file extension.")

    allowed_folders = {"logo", "events", "gallery", "theme_refs"}
    safe_folder = folder if folder in allowed_folders else "gallery"
    unique_name = f"{uuid.uuid4().hex}{safe_ext}"

    if config.BLOB_READ_WRITE_TOKEN:
        pathname = f"different-event-planner/{safe_folder}/{unique_name}"
        url = f"https://blob.vercel-storage.com/{pathname}"
        req = urllib.request.Request(
            url,
            data=data,
            method="PUT",
            headers={
                "Authorization": f"Bearer {config.BLOB_READ_WRITE_TOKEN}",
                "Content-Type": content_type,
                "x-api-version": "7",
                "x-add-random-suffix": "0",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                body = resp.read().decode("utf-8", errors="replace")
                parsed = json.loads(body) if body else {}
                blob_url = str(parsed.get("url", "")).strip()
                parsed_blob = urlparse(blob_url)
                host = (parsed_blob.hostname or "").lower()
                if parsed_blob.scheme != "https" or not host.endswith(_ALLOWED_BLOB_SUFFIXES):
                    raise RuntimeError("Blob upload did not return a valid Vercel Blob HTTPS URL.")
                return blob_url, "vercel-blob"
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"Cloud media upload failed (HTTP {exc.code}).") from exc
        except Exception as exc:
            raise RuntimeError("Cloud media upload failed.") from exc

    config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    target = (config.UPLOAD_DIR / unique_name).resolve()
    if target.parent != config.UPLOAD_DIR.resolve():
        raise ValueError("Invalid target path.")
    target.write_bytes(data)
    try:
        os.chmod(target, 0o644)
    except OSError:
        pass
    return f"/media/{unique_name}", "local"


def resolve_local_media_path(filename: str) -> Path | None:
    if not filename or not SAFE_FILENAME_RE.match(filename):
        return None
    target = (config.UPLOAD_DIR / filename).resolve()
    try:
        if target.parent != config.UPLOAD_DIR.resolve():
            return None
    except OSError:
        return None
    if not target.is_file():
        return None
    return target
