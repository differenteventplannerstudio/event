import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Optional, Tuple
from urllib.parse import urlparse, parse_qs

from flask import Request
from werkzeug.security import check_password_hash, generate_password_hash

import config
from db import DBConn, utc_now_iso

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,24}$")
PHONE_RE = re.compile(r"^\+?[0-9\s\-().]{7,20}$")
OWNER_ID_RE = re.compile(r"^[A-Za-z0-9._\-]{3,48}$")
YOUTUBE_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{11}$")
VIMEO_ID_RE = re.compile(r"^[0-9]{6,12}$")
INSTAGRAM_CODE_RE = re.compile(r"^[A-Za-z0-9_\-]{5,40}$")

TEXT_CONTENT_MARKERS = (b"<svg", b"<script", b"<html", b"<!doctype", b"<?php", b"javascript:")


def constant_time_eq(a: str, b: str) -> bool:
    """UTF-8 safe constant-time string comparison (avoids TypeError on non-ASCII inputs)."""
    return hmac.compare_digest((a or "").encode("utf-8"), (b or "").encode("utf-8"))


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def hash_password(password: str) -> str:
    return generate_password_hash(password, method="pbkdf2:sha256:260000")


def verify_password(password_hash: str, password: str) -> bool:
    if not password_hash or not password:
        return False
    return check_password_hash(password_hash, password)


def validate_password_strength(password: str) -> Optional[str]:
    if not password or len(password) < 10:
        return "Password must be at least 10 characters long."
    if len(password) > 128:
        return "Password is too long (max 128 characters)."
    has_upper = any(c.isupper() for c in password)
    has_lower = any(c.islower() for c in password)
    has_digit = any(c.isdigit() for c in password)
    if not (has_upper and has_lower and has_digit):
        return "Password must include uppercase, lowercase, and at least one number."
    return None


def _normalize_ip(raw: str) -> Optional[str]:
    candidate = (raw or "").strip()
    if not candidate:
        return None
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return None


def get_client_ip(req: Request) -> str:
    if config.TRUST_PROXY_HEADERS:
        # On Vercel, edge headers carry the true client IP (avoid spoofing leftmost XFF).
        for header_name in ("X-Vercel-Forwarded-For", "X-Real-IP"):
            val = req.headers.get(header_name, "").split(",")[0].strip()
            normalized = _normalize_ip(val)
            if normalized:
                return normalized[:64]
        xff = req.headers.get("X-Forwarded-For", "").strip()
        if xff:
            parts = [p.strip() for p in xff.split(",") if p.strip()]
            # Prefer the rightmost hop appended by the trusted reverse proxy.
            for part in reversed(parts):
                normalized = _normalize_ip(part)
                if normalized:
                    return normalized[:64]
    remote = _normalize_ip(req.remote_addr or "")
    return (remote or (req.remote_addr or "unknown"))[:64]


def _parse_iso(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


# ---------------------------------------------------------------------------
# Database-backed Rate Limiting & Brute-Force Protection
# ---------------------------------------------------------------------------

def check_rate_limit(db: DBConn, bucket_key: str) -> Tuple[bool, int]:
    """
    Returns (allowed, retry_after_seconds).
    """
    row = db.fetchone(
        "SELECT attempt_count, window_start, locked_until FROM rate_limits WHERE bucket_key = ?",
        (bucket_key,),
    )
    if not row:
        return True, 0
    now = datetime.now(timezone.utc)
    locked_until = row.get("locked_until")
    if locked_until:
        lock_dt = _parse_iso(locked_until)
        if lock_dt > now:
            return False, max(1, int((lock_dt - now).total_seconds()))
    return True, 0


def record_rate_attempt(
    db: DBConn,
    bucket_key: str,
    max_attempts: int,
    window_minutes: int,
    lockout_minutes: int,
) -> Tuple[bool, int, int]:
    """
    Increments attempt counter inside window. Locks bucket when limit reached.
    Returns (is_locked, remaining_attempts, retry_after_seconds).
    """
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    row = db.fetchone(
        "SELECT id, attempt_count, window_start, locked_until FROM rate_limits WHERE bucket_key = ?",
        (bucket_key,),
    )
    if not row:
        count = 1
        locked_until = (now + timedelta(minutes=lockout_minutes)).isoformat() if count >= max_attempts else None
        db.execute(
            """
            INSERT INTO rate_limits (bucket_key, attempt_count, window_start, locked_until)
            VALUES (?, ?, ?, ?)
            """,
            (bucket_key, count, now_iso, locked_until),
        )
        return bool(locked_until), max(0, max_attempts - count), (lockout_minutes * 60 if locked_until else 0)

    win_start = _parse_iso(row["window_start"])
    if now - win_start > timedelta(minutes=window_minutes):
        count = 1
        locked_until = (now + timedelta(minutes=lockout_minutes)).isoformat() if count >= max_attempts else None
        db.execute(
            "UPDATE rate_limits SET attempt_count = ?, window_start = ?, locked_until = ? WHERE bucket_key = ?",
            (count, now_iso, locked_until, bucket_key),
        )
        return bool(locked_until), max(0, max_attempts - count), (lockout_minutes * 60 if locked_until else 0)

    count = int(row["attempt_count"]) + 1
    locked_until = row.get("locked_until")
    retry_after = 0
    if count >= max_attempts:
        lock_dt = now + timedelta(minutes=lockout_minutes)
        locked_until = lock_dt.isoformat()
        retry_after = int(lockout_minutes * 60)

    db.execute(
        "UPDATE rate_limits SET attempt_count = ?, locked_until = ? WHERE bucket_key = ?",
        (count, locked_until, bucket_key),
    )
    return bool(count >= max_attempts), max(0, max_attempts - count), retry_after


def reset_rate_limit(db: DBConn, bucket_key: str) -> None:
    db.execute("DELETE FROM rate_limits WHERE bucket_key = ?", (bucket_key,))


# ---------------------------------------------------------------------------
# Audit Logging
# ---------------------------------------------------------------------------

def log_audit(db: DBConn, actor: str, action: str, detail: str = "", ip_address: str = "") -> None:
    db.execute(
        """
        INSERT INTO audit_logs (actor, action, detail, ip_address, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (actor[:64], action[:64], detail[:400], ip_address[:64], utc_now_iso()),
    )


# ---------------------------------------------------------------------------
# Session & CSRF Management (Opaque DB-backed tokens)
# ---------------------------------------------------------------------------

def prune_expired_auth_records(db: DBConn) -> None:
    """Opportunistic cleanup so auth/rate-limit tables do not grow unbounded."""
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    db.execute("DELETE FROM admin_sessions WHERE expires_at <= ?", (now_iso,))
    db.execute("DELETE FROM password_reset_tokens WHERE expires_at <= ? OR used_at IS NOT NULL", (now_iso,))
    stale_cutoff = (now - timedelta(hours=24)).isoformat()
    db.execute(
        "DELETE FROM rate_limits WHERE window_start <= ? AND (locked_until IS NULL OR locked_until <= ?)",
        (stale_cutoff, now_iso),
    )


def create_admin_session(db: DBConn, owner_id: str, ip_address: str, user_agent: str) -> Tuple[str, str]:
    prune_expired_auth_records(db)
    raw_token = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    expires = now + timedelta(hours=config.SESSION_TTL_HOURS)
    db.execute(
        """
        INSERT INTO admin_sessions (token_hash, owner_id, csrf_token, ip_address, user_agent, created_at, expires_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (hash_token(raw_token), owner_id, csrf_token, ip_address[:64], (user_agent or "")[:240], now.isoformat(), expires.isoformat()),
    )
    return raw_token, csrf_token


def get_valid_session(db: DBConn, raw_token: str) -> Optional[dict]:
    if not raw_token or len(raw_token) < 20:
        return None
    row = db.fetchone(
        "SELECT id, owner_id, csrf_token, expires_at FROM admin_sessions WHERE token_hash = ?",
        (hash_token(raw_token),),
    )
    if not row:
        return None
    if _parse_iso(row["expires_at"]) <= datetime.now(timezone.utc):
        db.execute("DELETE FROM admin_sessions WHERE id = ?", (row["id"],))
        return None
    return row


def delete_session(db: DBConn, raw_token: str) -> None:
    if not raw_token:
        return
    db.execute("DELETE FROM admin_sessions WHERE token_hash = ?", (hash_token(raw_token),))


def revoke_all_sessions(db: DBConn, owner_id: str) -> None:
    db.execute("DELETE FROM admin_sessions WHERE owner_id = ?", (owner_id,))


def verify_csrf(session_row: dict, header_token: str) -> bool:
    expected = session_row.get("csrf_token", "")
    if not expected or not header_token:
        return False
    return constant_time_eq(expected, header_token)


def _trusted_request_host(req: Request) -> str:
    if config.TRUST_PROXY_HEADERS:
        fwd_host = req.headers.get("X-Forwarded-Host", "").split(",")[0].strip()
        if fwd_host:
            return fwd_host.lower()
    return (req.host or "").strip().lower()


def is_same_origin(req: Request) -> bool:
    """Defense-in-depth Sec-Fetch-Site / Origin / Referer check for state-changing requests."""
    sec_fetch_site = req.headers.get("Sec-Fetch-Site", "").strip().lower()
    if sec_fetch_site == "cross-site":
        return False

    expected_host = _trusted_request_host(req)
    origin = req.headers.get("Origin", "").strip()
    if origin:
        if not expected_host:
            return False
        parsed_origin = urlparse(origin)
        if parsed_origin.scheme not in ("http", "https"):
            return False
        if config.COOKIE_SECURE and parsed_origin.scheme != "https":
            return False
        return parsed_origin.netloc.lower() == expected_host

    referer = req.headers.get("Referer", "").strip()
    if referer:
        if not expected_host:
            return False
        parsed_ref = urlparse(referer)
        if parsed_ref.scheme not in ("http", "https"):
            return False
        return parsed_ref.netloc.lower() == expected_host

    return True


def resolve_safe_base_url(req: Request) -> Optional[str]:
    """Returns a safe base URL for password reset links without trusting arbitrary Host headers."""
    if config.PUBLIC_SITE_URL:
        parsed = urlparse(config.PUBLIC_SITE_URL)
        if parsed.scheme in ("http", "https") and parsed.netloc:
            return config.PUBLIC_SITE_URL.rstrip("/")
    host = _trusted_request_host(req)
    if not host:
        return None
    if config.ALLOWED_HOSTS:
        hostname_only = host.split(":", 1)[0]
        if host not in config.ALLOWED_HOSTS and hostname_only not in config.ALLOWED_HOSTS:
            return None
        scheme = "https" if config.COOKIE_SECURE else "http"
        return f"{scheme}://{host}"
    if not config.IS_PRODUCTION:
        return req.host_url.rstrip("/")
    # In production without PUBLIC_SITE_URL or ALLOWED_HOSTS, refuse to build links from untrusted Host.
    return None


# ---------------------------------------------------------------------------
# Recovery Codes & Password Reset Tokens
# ---------------------------------------------------------------------------

def generate_recovery_codes(count: int = 6) -> Tuple[list[str], list[dict]]:
    """Returns (plaintext_codes_shown_once, hashed_entries_for_db) with 64-bit entropy each."""
    plain_codes = []
    hashed_entries = []
    for _ in range(count):
        parts = [secrets.token_hex(2).upper() for _ in range(4)]
        code = "-".join(parts)
        salt = secrets.token_hex(16)
        digest = hashlib.sha256(f"{salt}:{code}".encode("utf-8")).hexdigest()
        plain_codes.append(code)
        hashed_entries.append({"salt": salt, "hash": digest, "used": False})
    return plain_codes, hashed_entries


def verify_and_consume_recovery_code(db: DBConn, owner_row: dict, candidate: str) -> bool:
    normalized = (candidate or "").strip().upper()
    if not normalized:
        return False

    # Check optional environment-level recovery code first
    env_code = config.OWNER_RECOVERY_CODE_ENV
    if env_code and len(env_code) >= 8 and constant_time_eq(normalized, env_code.strip().upper()):
        return True

    try:
        entries = json.loads(owner_row.get("recovery_codes_json") or "[]")
    except json.JSONDecodeError:
        entries = []

    matched_idx = None
    for idx, entry in enumerate(entries):
        if entry.get("used"):
            continue
        salt = entry.get("salt", "")
        expected = entry.get("hash", "")
        digest = hashlib.sha256(f"{salt}:{normalized}".encode("utf-8")).hexdigest()
        if expected and constant_time_eq(digest, expected):
            matched_idx = idx
            break

    if matched_idx is None:
        return False

    entries[matched_idx]["used"] = True
    entries[matched_idx]["used_at"] = utc_now_iso()
    db.execute(
        "UPDATE owner_account SET recovery_codes_json = ?, updated_at = ? WHERE id = ?",
        (json.dumps(entries), utc_now_iso(), owner_row["id"]),
    )
    return True


def create_password_reset_token(db: DBConn, owner_id: str) -> str:
    prune_expired_auth_records(db)
    raw = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    expires = now + timedelta(minutes=30)
    db.execute("DELETE FROM password_reset_tokens WHERE owner_id = ? AND used_at IS NULL", (owner_id,))
    db.execute(
        """
        INSERT INTO password_reset_tokens (token_hash, owner_id, expires_at, created_at)
        VALUES (?, ?, ?, ?)
        """,
        (hash_token(raw), owner_id, expires.isoformat(), now.isoformat()),
    )
    return raw


def _clean_header_line(value: str, max_len: int = 180) -> str:
    return (value or "").replace("\r", " ").replace("\n", " ").replace("\x00", "").strip()[:max_len]


def send_reset_email(to_email: str, reset_url: str, brand_name: str) -> bool:
    """Sends a password reset email through Resend REST API if configured."""
    if not config.RESEND_API_KEY or not config.RESET_EMAIL_FROM or not to_email:
        return False
    payload = {
        "from": config.RESET_EMAIL_FROM,
        "to": [to_email],
        "subject": _clean_header_line(f"{brand_name} — Owner Password Reset"),
        "text": (
            f"A password reset was requested for your {brand_name} owner dashboard.\n\n"
            f"Use this single-use link within 30 minutes:\n{reset_url}\n\n"
            "If you did not request this reset, you can safely ignore this email."
        ),
    }
    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {config.RESEND_API_KEY}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


def clean_text(value: object, max_len: int = 500) -> str:
    if value is None:
        return ""
    s = str(value).replace("\x00", "").strip()
    return s[:max_len]


def _has_control_chars(s: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in s)


def is_safe_url(url: str, allow_relative: bool = True) -> bool:
    if not url:
        return True
    s = url.strip()
    if _has_control_chars(s) or "\\" in s:
        return False
    if allow_relative and (s.startswith("/static/") or s.startswith("/media/")):
        lower = s.lower()
        return not s.startswith("//") and ".." not in s and "%2e" not in lower and "%5c" not in lower
    parsed = urlparse(s)
    return parsed.scheme in ("http", "https") and bool(parsed.hostname) and "@" not in parsed.netloc


def safe_embed_video_url(raw_url: str) -> Optional[str]:
    """
    If URL is a YouTube, Vimeo, or Instagram link, returns a hardened embed URL.
    Returns None if not an embeddable link.
    """
    if not raw_url:
        return None
    s = raw_url.strip()
    if _has_control_chars(s) or "\\" in s:
        return None
    parsed = urlparse(s)
    if parsed.scheme not in ("http", "https"):
        return None
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]

    if host in ("youtube.com", "m.youtube.com"):
        if parsed.path == "/watch":
            vid = parse_qs(parsed.query).get("v", [""])[0]
            if YOUTUBE_ID_RE.match(vid):
                return f"https://www.youtube-nocookie.com/embed/{vid}"
        elif parsed.path.startswith("/shorts/") or parsed.path.startswith("/embed/"):
            vid = parsed.path.split("/")[2] if len(parsed.path.split("/")) > 2 else ""
            if YOUTUBE_ID_RE.match(vid):
                return f"https://www.youtube-nocookie.com/embed/{vid}"
    elif host == "youtu.be":
        vid = parsed.path.strip("/")
        if YOUTUBE_ID_RE.match(vid):
            return f"https://www.youtube-nocookie.com/embed/{vid}"
    elif host in ("vimeo.com", "player.vimeo.com"):
        parts = [p for p in parsed.path.split("/") if p]
        vid = parts[-1] if parts else ""
        if VIMEO_ID_RE.match(vid):
            return f"https://player.vimeo.com/video/{vid}"
    elif host in ("instagram.com", "instagr.am"):
        parts = [p for p in parsed.path.split("/") if p]
        # Supports /reel/<code>/, /p/<code>/, /tv/<code>/, or /reels/<code>/
        if len(parts) >= 2 and parts[0] in ("reel", "reels", "p", "tv") and INSTAGRAM_CODE_RE.match(parts[1]):
            kind = "reel" if parts[0] == "reels" else parts[0]
            return f"https://www.instagram.com/{kind}/{parts[1]}/embed"
    return None


def normalize_https_url(raw_url: str) -> str:
    """
    Normalizes URLs like 'facebook.com/mypage' or 'http://facebook.com/mypage'
    to 'https://...'. Returns empty string for blank input.
    Raises ValueError for unsafe schemes (javascript:, data:, etc.).
    """
    s = (raw_url or "").strip()
    if not s:
        return ""
    if _has_control_chars(s) or "\\" in s:
        raise ValueError("Invalid URL characters.")
    lower = s.lower()
    if lower.startswith(("javascript:", "data:", "vbscript:", "file:", "ftp:", "mailto:", "tel:")):
        raise ValueError("Unsafe URL scheme is not allowed.")
    if "://" in s and not lower.startswith(("http://", "https://")):
        raise ValueError("Only http:// and https:// URLs are allowed.")
    if lower.startswith("http://"):
        s = "https://" + s[7:]
    elif not lower.startswith("https://"):
        s = "https://" + s.lstrip("/")
    parsed = urlparse(s)
    host = parsed.hostname or ""
    if parsed.scheme != "https" or not host or "." not in host or "@" in parsed.netloc:
        raise ValueError("Please enter a valid web address (e.g. https://facebook.com/yourpage).")
    return s


def send_email_otp(to_email: str, code: str, brand_name: str) -> tuple[bool, str]:
    """
    Sends a 6-digit Email OTP through Resend REST API (free tier: 3,000 emails/month).
    Returns (sent_ok, provider_name).
    """
    if not config.RESEND_API_KEY or not config.RESET_EMAIL_FROM or not to_email:
        return False, "unconfigured"
    payload = {
        "from": config.RESET_EMAIL_FROM,
        "to": [to_email],
        "subject": _clean_header_line(f"{brand_name} - Your Verification Code"),
        "text": (
            f"Your {brand_name} booking verification OTP is: {code}\n\n"
            "This code is valid for 5 minutes. If you did not request this code, you can safely ignore this email."
        ),
    }
    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {config.RESEND_API_KEY}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return 200 <= resp.status < 300, "resend"
    except Exception:
        return False, "resend"


def send_booking_alert_email(to_email: str, booking: dict, brand_name: str) -> bool:
    """Sends a new booking order alert email to the owner via Resend if configured (zero emojis)."""
    if not config.RESEND_API_KEY or not config.RESET_EMAIL_FROM or not to_email or to_email == "OWNER_EMAIL":
        return False
    body = (
        f"New Booking Inquiry - {brand_name}\n\n"
        f"Reference: {booking.get('reference_code', '')}\n"
        f"Client: {booking.get('client_name', '')}\n"
        f"Phone: {booking.get('client_phone', '')}\n"
        f"Email: {booking.get('client_email', '') or '-'}\n"
        f"City: {booking.get('city', '') or '-'}\n"
        f"Event: {booking.get('event_type', '')}\n"
        f"Date: {booking.get('event_date', '')}\n"
        f"Extra Dates: {booking.get('extra_dates', '') or '-'}\n"
        f"Venue: {booking.get('venue', '')}\n"
        f"Budget: {booking.get('budget', '') or '-'}\n"
        f"Notes: {booking.get('notes', '') or '-'}\n"
    )
    payload = {
        "from": config.RESET_EMAIL_FROM,
        "to": [to_email],
        "subject": _clean_header_line(f"New Booking Order {booking.get('reference_code', '')} - {booking.get('event_type', '')}"),
        "text": body,
    }
    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {config.RESEND_API_KEY}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


def send_whatsapp_alert_api(to_phone_digits: str, booking: dict, brand_name: str) -> bool:
    """
    Sends an automated WhatsApp order alert via Meta WhatsApp Cloud API if configured:
    requires WHATSAPP_ACCESS_TOKEN and WHATSAPP_PHONE_NUMBER_ID env vars.
    """
    import os

    token = os.environ.get("WHATSAPP_ACCESS_TOKEN", "").strip()
    phone_id = os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "").strip()
    if not token or not phone_id or not phone_id.isdigit() or not to_phone_digits:
        return False
    digits = "".join(ch for ch in to_phone_digits if ch.isdigit())
    if len(digits) == 10:
        digits = "91" + digits
    msg = (
        f"New Booking Order - {brand_name}\n"
        f"Ref: {booking.get('reference_code', '')}\n"
        f"Client: {booking.get('client_name', '')}\n"
        f"Mobile: {booking.get('client_phone', '')}\n"
        f"Event: {booking.get('event_type', '')}\n"
        f"Date: {booking.get('event_date', '')}\n"
        f"Venue: {booking.get('venue', '')}"
    )
    payload = json.dumps({
        "messaging_product": "whatsapp",
        "to": digits,
        "type": "text",
        "text": {"body": msg},
    }).encode("utf-8")
    req = urllib.request.Request(
        f"https://graph.facebook.com/v20.0/{phone_id}/messages",
        data=payload,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


def send_booking_confirmed_email(to_email: str, booking: dict, brand_name: str, contact_phone: str = "") -> bool:
    """Sends a booking confirmation email to the client via Resend if configured (zero emojis)."""
    if not config.RESEND_API_KEY or not config.RESET_EMAIL_FROM or not to_email:
        return False
    phone_line = f"\nFor any questions, call or WhatsApp: {contact_phone}\n" if contact_phone else ""
    body = (
        f"Hello {booking.get('client_name', 'Client')},\n\n"
        f"Your booking with {brand_name} has been CONFIRMED.\n\n"
        f"Reference: {booking.get('reference_code', '')}\n"
        f"Event: {booking.get('event_type', '')}\n"
        f"Date: {booking.get('event_date', '')}\n"
        f"Venue: {booking.get('venue', '')}\n"
        f"Total Quotation: {booking.get('total_amount', 0)}\n"
        f"{phone_line}\n"
        f"Thank you for choosing {brand_name}.\n"
    )
    payload = {
        "from": config.RESET_EMAIL_FROM,
        "to": [to_email],
        "subject": _clean_header_line(f"Booking Confirmed: {booking.get('reference_code', '')} - {brand_name}"),
        "text": body,
    }
    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {config.RESEND_API_KEY}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


def send_client_whatsapp_confirmed_api(to_phone_digits: str, booking: dict, brand_name: str) -> bool:
    """Sends an automated WhatsApp confirmation to the client via Meta Cloud API if configured."""
    import os

    token = os.environ.get("WHATSAPP_ACCESS_TOKEN", "").strip()
    phone_id = os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "").strip()
    if not token or not phone_id or not phone_id.isdigit() or not to_phone_digits:
        return False
    digits = "".join(ch for ch in to_phone_digits if ch.isdigit())
    if len(digits) == 10:
        digits = "91" + digits
    msg = (
        f"Hello {booking.get('client_name', '')}, your booking with {brand_name} is CONFIRMED.\n"
        f"Ref: {booking.get('reference_code', '')}\n"
        f"Event: {booking.get('event_type', '')}\n"
        f"Date: {booking.get('event_date', '')}\n"
        f"Venue: {booking.get('venue', '')}"
    )
    payload = json.dumps({
        "messaging_product": "whatsapp",
        "to": digits,
        "type": "text",
        "text": {"body": msg},
    }).encode("utf-8")
    req = urllib.request.Request(
        f"https://graph.facebook.com/v20.0/{phone_id}/messages",
        data=payload,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


ALLOWED_BUDGET_RANGES = {
    "0 - 25,000",
    "26,000 - 50,000",
    "51,000 - 1,00,000",
    "1,00,001 - 2,00,000",
    "Above 2,00,000",
}


def validate_booking_payload(data: dict) -> Tuple[Optional[dict], dict]:
    """
    Strict server-side validation for client booking requests.
    - Name: alphabets and spaces only (min 2 chars)
    - Mobile: exactly 10 digits (REQUIRED)
    - Email: optional, strict email format if provided
    - City: optional, alphabets and spaces only
    - Event date: real calendar YYYY-MM-DD
    - Budget: optional, must match one of the 5 allowed ranges
    - Venue & Notes: alphanumeric and spaces only (no special characters)
    """
    errors: dict[str, str] = {}
    name = clean_text(data.get("name"), 120)
    email = clean_text(data.get("email"), 160).lower()
    phone = clean_text(data.get("phone"), 32)
    city = clean_text(data.get("city"), 100)
    event_type = clean_text(data.get("event_type"), 120)
    event_date = clean_text(data.get("event_date"), 20)
    extra_dates = clean_text(data.get("extra_dates"), 200)
    venue = clean_text(data.get("venue"), 200)
    budget = clean_text(data.get("budget"), 100)
    notes = clean_text(data.get("notes"), 100)

    if len(name) < 2 or not re.match(r"^[A-Za-z ]+$", name):
        errors["name"] = "Please enter your full name using alphabets and spaces only."

    phone_digits = phone.strip()
    if not re.match(r"^\d{10}$", phone_digits):
        errors["phone"] = "Please enter a valid 10-digit mobile number (digits only)."

    if email and ("@" not in email or not EMAIL_RE.match(email)):
        errors["email"] = "Please enter a valid email address (e.g. name@domain.com)."

    if city and not re.match(r"^[A-Za-z ]+$", city):
        errors["city"] = "City must contain alphabets and spaces only."

    if len(event_type) < 2:
        errors["event_type"] = "Please select an event type."

    if not event_date or not re.match(r"^\d{4}-\d{2}-\d{2}$", event_date):
        errors["event_date"] = "Please enter a valid date in YYYY-MM-DD format."
    else:
        try:
            parsed_date = date.fromisoformat(event_date)
            if parsed_date < date.today():
                errors["event_date"] = "Event date cannot be in the past."
            elif parsed_date > date.today() + timedelta(days=365 * 4):
                errors["event_date"] = "Please pick a date within the next 4 years."
        except ValueError:
            errors["event_date"] = "Please enter a real calendar date (YYYY-MM-DD)."

    if extra_dates:
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", extra_dates):
            errors["extra_dates"] = "Please select a valid extra date (YYYY-MM-DD)."
        else:
            try:
                date.fromisoformat(extra_dates)
            except ValueError:
                errors["extra_dates"] = "Please select a real calendar extra date."

    if len(venue) < 2 or not re.match(r"^[A-Za-z0-9 ]+$", venue):
        errors["venue"] = "Please enter the venue using letters, numbers, and spaces only."

    if budget and budget not in ALLOWED_BUDGET_RANGES:
        errors["budget"] = "Please select a valid budget range."

    if notes and not re.match(r"^[A-Za-z0-9 ]+$", notes):
        errors["notes"] = "Notes must contain letters, numbers, and spaces only (no special characters)."

    if len(str(data.get("notes") or "")) > 100:
        errors["notes"] = "Notes must be 100 characters or fewer."

    if errors:
        return None, errors

    return {
        "client_name": name,
        "client_email": email,
        "client_phone": phone_digits,
        "city": city,
        "event_type": event_type,
        "event_date": event_date,
        "extra_dates": extra_dates,
        "venue": venue,
        "budget": budget,
        "notes": notes,
    }, {}


# ---------------------------------------------------------------------------
# Magic-Byte File Upload Validation
# ---------------------------------------------------------------------------

def detect_and_validate_media(
    filename: str,
    raw_bytes: bytes,
    kind: str = "image",
) -> Tuple[str, str]:
    """
    Validates file size, extension, anti-polyglot markers, and binary magic bytes.
    kind: 'logo' | 'image' | 'video' | 'any'
    Returns (normalized_ext, safe_content_type). Raises ValueError on invalid files.
    """
    if not filename or "." not in filename or _has_control_chars(filename):
        raise ValueError("File must have a valid extension.")

    ext = "." + filename.rsplit(".", 1)[1].lower().strip()

    if kind == "logo":
        allowed = config.ALLOWED_LOGO_EXTS
        max_bytes = config.MAX_LOGO_BYTES
    elif kind == "ref_image":
        allowed = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
        max_bytes = config.MAX_REF_IMAGE_BYTES
    elif kind == "video":
        allowed = config.ALLOWED_VIDEO_EXTS
        max_bytes = config.MAX_VIDEO_BYTES
    elif kind == "any":
        allowed = config.ALLOWED_IMAGE_EXTS | config.ALLOWED_VIDEO_EXTS
        max_bytes = config.MAX_VIDEO_BYTES
    else:
        allowed = config.ALLOWED_IMAGE_EXTS
        max_bytes = config.MAX_IMAGE_BYTES

    if ext not in allowed:
        allowed_list = ", ".join(sorted(e.lstrip(".").upper() for e in allowed))
        raise ValueError(f"Unsupported file type. Allowed formats: {allowed_list}.")

    size = len(raw_bytes)
    if size == 0:
        raise ValueError("Uploaded file is empty.")
    if size > max_bytes:
        mb = max_bytes / (1024 * 1024)
        raise ValueError(f"File is too large. Maximum allowed size is {mb:.0f} MB.")

    head = raw_bytes[:512].lower()
    for marker in TEXT_CONTENT_MARKERS:
        if marker in head:
            raise ValueError("File rejected: unsafe active content detected.")

    # Verify magic bytes match claimed extension
    if ext in (".jpg", ".jpeg"):
        if not raw_bytes.startswith(b"\xff\xd8\xff"):
            raise ValueError("File content does not match a valid JPEG image.")
        return ".jpg", "image/jpeg"

    if ext == ".png":
        if not raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("File content does not match a valid PNG image.")
        return ".png", "image/png"

    if ext == ".gif":
        if not (raw_bytes.startswith(b"GIF87a") or raw_bytes.startswith(b"GIF89a")):
            raise ValueError("File content does not match a valid GIF image.")
        return ".gif", "image/gif"

    if ext == ".webp":
        if not (len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP"):
            raise ValueError("File content does not match a valid WebP image.")
        return ".webp", "image/webp"

    if ext in (".mp4", ".mov"):
        if not (len(raw_bytes) >= 12 and raw_bytes[4:8] == b"ftyp"):
            raise ValueError("File content does not match a valid MP4/MOV video.")
        return ext, ("video/mp4" if ext == ".mp4" else "video/quicktime")

    if ext == ".webm":
        if not raw_bytes.startswith(b"\x1a\x45\xdf\xa3"):
            raise ValueError("File content does not match a valid WebM video.")
        return ".webm", "video/webm"

    raise ValueError("Unsupported file type.")
