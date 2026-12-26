import os
import re
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _load_dotenv(env_path: Path) -> None:
    """Minimal zero-dependency .env loader (does not overwrite existing env vars)."""
    if not env_path.is_file():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            if key and key not in os.environ:
                os.environ[key] = val
    except OSError:
        pass


_load_dotenv(BASE_DIR / ".env")

IS_VERCEL = bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))
IS_PRODUCTION = (
    IS_VERCEL
    or os.environ.get("FLASK_ENV") == "production"
    or os.environ.get("ENVIRONMENT") == "production"
)
TRUST_PROXY_HEADERS = IS_VERCEL or os.environ.get("TRUST_PROXY_HEADERS", "0") == "1"
ALLOWED_HOSTS = {
    h.strip().lower()
    for h in os.environ.get("ALLOWED_HOSTS", "").split(",")
    if h.strip()
}

# Secret key for session integrity / signed helpers.
# On local dev, persist a generated secret in data/.secret_key so restarts don't drop sessions.
DATA_DIR = Path("/tmp/event_planner_data") if IS_VERCEL else (BASE_DIR / "data")
UPLOAD_DIR = DATA_DIR / "uploads"


def _resolve_secret_key() -> str:
    env_key = os.environ.get("SECRET_KEY", "").strip()
    if env_key and not env_key.startswith("replace-with-"):
        return env_key
    if IS_VERCEL:
        # Derive ephemeral fallback secret per cold start; deployments should set SECRET_KEY.
        return secrets.token_hex(32)
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        key_file = DATA_DIR / ".secret_key"
        if key_file.is_file():
            existing = key_file.read_text(encoding="utf-8").strip()
            if len(existing) >= 32:
                try:
                    os.chmod(key_file, 0o600)
                except OSError:
                    pass
                return existing
        generated = secrets.token_hex(32)
        fd = os.open(str(key_file), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(generated)
        return generated
    except OSError:
        return secrets.token_hex(32)


SECRET_KEY = _resolve_secret_key()
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip() or os.environ.get("POSTGRES_URL", "").strip()
SQLITE_PATH = DATA_DIR / "event_planner.db"
BLOB_READ_WRITE_TOKEN = os.environ.get("BLOB_READ_WRITE_TOKEN", "").strip()

RESEND_API_KEY = os.environ.get("RESEND_API_KEY", "").strip()
RESET_EMAIL_FROM = os.environ.get("RESET_EMAIL_FROM", "").strip()
PUBLIC_SITE_URL = os.environ.get("PUBLIC_SITE_URL", "").strip().rstrip("/")

_SAFE_ADMIN_PATH_RE = re.compile(r"^/[A-Za-z0-9][A-Za-z0-9_\-/]*$")
_RESERVED_ADMIN_PATHS = {
    "/",
    "/static",
    "/api",
    "/media",
    "/events",
    "/about",
    "/terms",
    "/cancellation",
    "/site",
    "/robots.txt",
}


def _normalize_admin_path() -> str:
    raw = os.environ.get("ADMIN_PATH", "").strip()
    if not raw:
        return "/admin"
    if not raw.startswith("/"):
        raw = "/" + raw
    raw = raw.rstrip("/")
    # Safety: restrict characters and never allow reserved public routes as admin path
    if (
        not raw
        or ".." in raw
        or "//" in raw
        or raw in _RESERVED_ADMIN_PATHS
        or not _SAFE_ADMIN_PATH_RE.match(raw)
    ):
        return "/admin"
    return raw


ADMIN_PATH = _normalize_admin_path()

SETUP_TOKEN = os.environ.get("SETUP_TOKEN", "").strip()
OWNER_ID_ENV = os.environ.get("OWNER_ID", "").strip()
OWNER_EMAIL_ENV = os.environ.get("OWNER_EMAIL", "").strip()
OWNER_PASSWORD_ENV = os.environ.get("OWNER_PASSWORD", "").strip()
OWNER_PASSWORD_HASH_ENV = os.environ.get("OWNER_PASSWORD_HASH", "").strip()
OWNER_RECOVERY_CODE_ENV = os.environ.get("OWNER_RECOVERY_CODE", "").strip()

if "COOKIE_SECURE" in os.environ:
    COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "1") == "1"
else:
    COOKIE_SECURE = IS_PRODUCTION
SESSION_TTL_HOURS = 8
SESSION_COOKIE_NAME = "aa_owner_session"
CSRF_COOKIE_NAME = "aa_csrf"

# Upload guardrails
MAX_LOGO_BYTES = 2 * 1024 * 1024       # 2 MB
MAX_IMAGE_BYTES = 4 * 1024 * 1024      # 4 MB
MAX_REF_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB (booking theme reference photo)
MAX_VIDEO_BYTES = 4 * 1024 * 1024      # 4 MB (larger videos should use external HTTPS URL / Blob client upload)
MAX_CONTENT_LENGTH = 6 * 1024 * 1024   # Room for 5 MB multipart reference photo upload
MAX_EVENT_PHOTOS = 5
MAX_EVENT_VIDEOS = 1

# Brute-force & rate-limit settings
LOGIN_MAX_ATTEMPTS = 5
LOGIN_WINDOW_MINUTES = 15
LOGIN_LOCKOUT_MINUTES = 15

RESET_MAX_ATTEMPTS = 5
RESET_WINDOW_MINUTES = 15

BOOKING_MAX_PER_WINDOW = 8
BOOKING_WINDOW_MINUTES = 15

ALLOWED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
ALLOWED_LOGO_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
ALLOWED_VIDEO_EXTS = {".mp4", ".webm", ".mov"}
