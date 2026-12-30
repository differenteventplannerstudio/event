import io
import json
import math
import re
import secrets
import urllib.request
import zipfile
from datetime import date, datetime, timedelta, timezone
from functools import wraps
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from flask import (
    Flask,
    Response,
    jsonify,
    make_response,
    render_template,
    request,
    send_file,
)

import config
from db import USING_POSTGRES, ensure_initialized, get_db, slugify, utc_now_iso
from security import (
    EMAIL_RE,
    OWNER_ID_RE,
    check_rate_limit,
    clean_text,
    constant_time_eq,
    create_admin_session,
    create_password_reset_token,
    delete_session,
    detect_and_validate_media,
    generate_recovery_codes,
    get_client_ip,
    get_valid_session,
    hash_password,
    hash_token,
    is_safe_url,
    is_same_origin,
    log_audit,
    normalize_https_url,
    record_rate_attempt,
    reset_rate_limit,
    resolve_safe_base_url,
    revoke_all_sessions,
    safe_embed_video_url,
    send_booking_alert_email,
    send_booking_confirmed_email,
    send_client_whatsapp_confirmed_api,
    send_reset_email,
    send_whatsapp_alert_api,
    validate_booking_payload,
    validate_password_strength,
    verify_and_consume_recovery_code,
    verify_csrf,
    verify_password,
)
from storage import resolve_local_media_path, save_uploaded_media
from pdf_util import build_payment_receipt_pdf, build_quotation_pdf

app = Flask(__name__)
app.config["SECRET_KEY"] = config.SECRET_KEY
app.config["MAX_CONTENT_LENGTH"] = config.MAX_CONTENT_LENGTH
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = config.COOKIE_SECURE
app.jinja_env.autoescape = True

MEDIA_MIME_BY_EXT = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
}
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SAFE_DOWNLOAD_NAME_RE = re.compile(r"[^A-Za-z0-9._\-]")
_MAX_MONEY_VALUE = 1_000_000_000.0
_MAX_QTY_VALUE = 1_000_000.0


def _parse_finite_float(raw: object, min_val: float = 0.0, max_val: float = _MAX_MONEY_VALUE) -> float:
    val = float(raw)
    if not math.isfinite(val) or val < min_val or val > max_val:
        raise ValueError(f"Value must be a finite number between {min_val:g} and {max_val:,.0f}.")
    return round(val, 2)


def _is_valid_iso_date(value: str) -> bool:
    if not value or not _ISO_DATE_RE.match(value):
        return False
    try:
        date.fromisoformat(value)
        return True
    except ValueError:
        return False


def _safe_download_filename(name: str, fallback: str = "download") -> str:
    cleaned = _SAFE_DOWNLOAD_NAME_RE.sub("", name or "")
    return cleaned[:100] or fallback


def _is_admin_page_path(path: str) -> bool:
    return path == config.ADMIN_PATH or path.startswith(config.ADMIN_PATH + "/")


def _is_admin_api_path(path: str) -> bool:
    return path == "/api/admin" or path.startswith("/api/admin/")


def _safe_url_or_empty(raw: str) -> str:
    s = (raw or "").strip()
    return s if (s and is_safe_url(s)) else ""

PUBLIC_SETTING_KEYS = {
    "brand_name",
    "brand_monogram",
    "brand_tagline",
    "logo_url",
    "hero_eyebrow",
    "hero_title",
    "hero_subtitle",
    "hero_image_url",
    "hero_cta_label",
    "about_eyebrow",
    "about_title",
    "about_body",
    "currency_symbol",
    "stat_one_value",
    "stat_one_label",
    "stat_two_value",
    "stat_two_label",
    "stat_three_value",
    "stat_three_label",
    "google_review_url",
    "google_reviews_heading",
    "google_reviews_note",
    "contact_phone",
    "contact_email",
    "contact_whatsapp",
    "contact_address",
    "contact_hours",
    "contact_instagram",
    "facebook_url",
    "snapchat_url",
    "linkedin_url",
    "about_page_title",
    "about_page_body",
    "footer_tagline",
    "terms_content",
    "cancellation_content",
}

EDITABLE_URL_KEYS = {
    "logo_url",
    "hero_image_url",
    "google_review_url",
    "contact_whatsapp",
    "contact_instagram",
    "facebook_url",
    "snapchat_url",
    "linkedin_url",
}

SETTING_MAX_LENGTHS = {
    "terms_content": 8000,
    "cancellation_content": 8000,
    "about_page_body": 8000,
    "currency_symbol": 8,
    "brand_monogram": 4,
}

VALID_BOOKING_STATUSES = {"pending", "confirmed", "cancelled"}
VALID_PAYMENT_METHODS = {"UPI", "Bank Transfer", "Card", "Cash", "Cheque", "Other"}
VALID_MEDIA_TYPES = {"image", "video", "embed"}


def _load_settings(db) -> dict[str, str]:
    rows = db.fetchall("SELECT key, value FROM site_settings")
    out = {}
    for r in rows:
        key = r["key"]
        if key in PUBLIC_SETTING_KEYS:
            val = r["value"]
            if key in EDITABLE_URL_KEYS and val and not is_safe_url(val):
                val = ""
            out[key] = val
    return out


def _parse_event_photos(row: dict) -> list[str]:
    photos: list[str] = []
    raw_json = row.get("photos_json") or "[]"
    try:
        parsed = json.loads(raw_json)
        if isinstance(parsed, list):
            for u in parsed:
                if isinstance(u, str) and u.strip() and is_safe_url(u.strip()):
                    photos.append(u.strip())
    except json.JSONDecodeError:
        pass
    cover = (row.get("cover_url") or "").strip()
    if cover and is_safe_url(cover) and cover not in photos:
        photos.insert(0, cover)
    return photos[: config.MAX_EVENT_PHOTOS]


def _serialize_event(row: dict) -> dict:
    deliverables = [d.strip() for d in (row.get("deliverables") or "").split("|") if d.strip()]
    photos = _parse_event_photos(row)
    cover = photos[0] if photos else _safe_url_or_empty(row.get("cover_url") or "")
    raw_video = row.get("video_url") or ""
    safe_video = _safe_url_or_empty(raw_video)
    return {
        "id": row["id"],
        "slug": row["slug"],
        "title": row["title"],
        "category": row["category"],
        "short_summary": row["short_summary"],
        "description": row["description"],
        "starting_price": float(row.get("starting_price") or 0),
        "capacity": row.get("capacity") or "",
        "deliverables": deliverables,
        "deliverables_raw": row.get("deliverables") or "",
        "cover_url": cover,
        "photos": photos,
        "video_url": safe_video,
        "embed_video_url": safe_embed_video_url(safe_video) or "",
        "is_owner_event": bool(row.get("is_owner_event", 1)),
        "is_featured": bool(row.get("is_featured")),
        "is_published": bool(row.get("is_published", 1)),
        "sort_order": int(row.get("sort_order") or 0),
    }


def _serialize_gallery_item(row: dict) -> dict:
    media_type = row.get("media_type") or "image"
    media_url = _safe_url_or_empty(row.get("media_url") or "")
    embed_url = safe_embed_video_url(media_url) if media_type in ("embed", "video") else None
    return {
        "id": row["id"],
        "title": row["title"],
        "category": row["category"],
        "media_type": "embed" if embed_url else media_type,
        "media_url": media_url,
        "embed_url": embed_url or "",
        "thumbnail_url": _safe_url_or_empty(row.get("thumbnail_url") or ""),
        "caption": row.get("caption") or "",
        "event_tag": row.get("event_tag") or "",
        "is_featured": bool(row.get("is_featured")),
        "sort_order": int(row.get("sort_order") or 0),
    }


def _serialize_review(row: dict) -> dict:
    return {
        "id": row["id"],
        "author_name": row["author_name"],
        "event_type": row.get("event_type") or "",
        "event_location": row.get("event_location") or "",
        "rating": max(1, min(5, int(row.get("rating") or 5))),
        "quote": row["quote"],
        "source": row.get("source") or "Client Note",
        "review_date": row.get("review_date") or "",
        "is_published": bool(row.get("is_published", 1)),
        "sort_order": int(row.get("sort_order") or 0),
    }


def _compute_payment_status(booking_status: str, total_amount: float, paid_amount: float) -> str:
    if booking_status == "cancelled" and paid_amount <= 0:
        return "cancelled"
    if total_amount <= 0:
        return "paid" if paid_amount > 0 else "unquoted"
    if paid_amount <= 0:
        return "unpaid"
    if paid_amount + 0.01 >= total_amount:
        return "paid"
    if paid_amount / total_amount <= 0.45:
        return "deposit_paid"
    return "partial"


def _parse_quotation_items(raw_json: object) -> list[dict]:
    if isinstance(raw_json, list):
        source = raw_json
    else:
        try:
            source = json.loads(str(raw_json or "[]"))
        except json.JSONDecodeError:
            source = []
    if not isinstance(source, list):
        return []
    out = []
    for item in source[:30]:
        if not isinstance(item, dict):
            continue
        desc = clean_text(item.get("description"), 140)
        try:
            qty = _parse_finite_float(item.get("qty", 1), min_val=0.0, max_val=_MAX_QTY_VALUE)
        except (TypeError, ValueError):
            qty = 1.0
        try:
            rate = _parse_finite_float(item.get("rate", 0), min_val=0.0, max_val=_MAX_MONEY_VALUE)
        except (TypeError, ValueError):
            rate = 0.0
        if desc:
            amt = round(qty * rate, 2)
            if not math.isfinite(amt) or amt > _MAX_MONEY_VALUE:
                amt = _MAX_MONEY_VALUE
            out.append({"description": desc, "qty": qty, "rate": rate, "amount": amt})
    return out


def _attach_payments_to_bookings(db, bookings: list[dict]) -> list[dict]:
    if not bookings:
        return []
    booking_ids = [int(b["id"]) for b in bookings]
    placeholders = ",".join("?" for _ in booking_ids)
    payments_rows = db.fetchall(
        f"SELECT id, booking_id, amount, payment_date, method, reference, note, created_at "
        f"FROM booking_payments WHERE booking_id IN ({placeholders}) ORDER BY payment_date DESC, id DESC",
        tuple(booking_ids),
    )
    by_booking: dict[int, list[dict]] = {}
    for p in payments_rows:
        bid = int(p["booking_id"])
        by_booking.setdefault(bid, []).append(
            {
                "id": p["id"],
                "booking_id": bid,
                "amount": float(p["amount"] or 0),
                "payment_date": p["payment_date"],
                "method": p["method"],
                "reference": p.get("reference") or "",
                "note": p.get("note") or "",
                "created_at": p["created_at"],
            }
        )
    enriched = []
    for b in bookings:
        bid = int(b["id"])
        plist = by_booking.get(bid, [])
        paid_total = round(sum(item["amount"] for item in plist), 2)
        total_amount = round(float(b.get("total_amount") or 0), 2)
        balance_due = round(max(0.0, total_amount - paid_total), 2)
        enriched.append(
            {
                "id": bid,
                "reference_code": b["reference_code"],
                "client_name": b["client_name"],
                "client_email": b.get("client_email") or "",
                "email_verified": bool(b.get("email_verified")),
                "client_phone": b.get("client_phone") or "",
                "city": b.get("city") or "",
                "event_type": b["event_type"],
                "event_date": b["event_date"],
                "extra_dates": b.get("extra_dates") or "",
                "venue": b["venue"],
                "budget": b.get("budget") or "",
                "notes": b.get("notes") or "",
                "reference_photo_url": _safe_url_or_empty(b.get("reference_photo_url") or ""),
                "status": b["status"],
                "total_amount": total_amount,
                "quotation_items": _parse_quotation_items(b.get("quotation_items_json")),
                "paid_amount": paid_total,
                "balance_due": balance_due,
                "payment_status": _compute_payment_status(b["status"], total_amount, paid_total),
                "internal_notes": b.get("internal_notes") or "",
                "payments": plist,
                "created_at": b["created_at"],
                "updated_at": b["updated_at"],
            }
        )
    return enriched


def _set_session_cookies(resp: Response, raw_session: str, csrf_token: str) -> Response:
    max_age = config.SESSION_TTL_HOURS * 3600
    resp.set_cookie(
        config.SESSION_COOKIE_NAME,
        raw_session,
        httponly=True,
        secure=config.COOKIE_SECURE,
        samesite="Lax",
        max_age=max_age,
        path="/",
    )
    resp.set_cookie(
        config.CSRF_COOKIE_NAME,
        csrf_token,
        httponly=False,
        secure=config.COOKIE_SECURE,
        samesite="Lax",
        max_age=max_age,
        path="/",
    )
    return resp


def _clear_session_cookies(resp: Response) -> Response:
    resp.delete_cookie(config.SESSION_COOKIE_NAME, path="/")
    resp.delete_cookie(config.CSRF_COOKIE_NAME, path="/")
    return resp


def require_admin(require_csrf: bool = True) -> Callable:
    def decorator(fn: Callable) -> Callable:
        @wraps(fn)
        def wrapper(*args, **kwargs):
            raw_token = request.cookies.get(config.SESSION_COOKIE_NAME, "")
            with get_db() as db:
                session_row = get_valid_session(db, raw_token)
            if not session_row:
                return jsonify({"error": "Authentication required."}), 401
            if require_csrf and request.method in ("POST", "PUT", "PATCH", "DELETE"):
                if not is_same_origin(request):
                    return jsonify({"error": "Invalid request origin."}), 403
                header_token = request.headers.get("X-CSRF-Token", "")
                if not verify_csrf(session_row, header_token):
                    return jsonify({"error": "Invalid or missing CSRF token."}), 403
            return fn(session_row, *args, **kwargs)

        return wrapper

    return decorator


def _get_json_body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


# ---------------------------------------------------------------------------
# Security Headers & Error Handlers
# ---------------------------------------------------------------------------

@app.after_request
def apply_security_headers(resp: Response) -> Response:
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    resp.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    resp.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    if config.COOKIE_SECURE:
        resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

    if request.path.startswith("/media/"):
        resp.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
        return resp

    csp = (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com data:; "
        "img-src 'self' https: data: blob:; "
        "media-src 'self' https: blob:; "
        "frame-src https://www.youtube-nocookie.com https://player.vimeo.com https://www.instagram.com; "
        "connect-src 'self'; "
        "object-src 'none'; "
        "base-uri 'self'; "
        "form-action 'self'; "
        "frame-ancestors 'none'"
    )
    resp.headers["Content-Security-Policy"] = csp

    if _is_admin_api_path(request.path) or _is_admin_page_path(request.path):
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        resp.headers["Pragma"] = "no-cache"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    elif request.path in ("/", "/events", "/about", "/site", "/terms", "/cancellation", "/api/public/site"):
        resp.headers["Cache-Control"] = "no-cache, must-revalidate"
    return resp


@app.errorhandler(404)
def handle_404(_err):
    if request.path.startswith("/api/"):
        return jsonify({"error": "Not found."}), 404
    return render_template("error.html", code=404, title="Page Not Found", message="The page you requested could not be found."), 404


@app.errorhandler(413)
def handle_413(_err):
    return jsonify({"error": "Uploaded file exceeds the allowed size limit (max 5 MB for theme photo, 4 MB for media)."}), 413


@app.errorhandler(500)
def handle_500(_err):
    if request.path.startswith("/api/"):
        return jsonify({"error": "An unexpected server error occurred."}), 500
    return render_template("error.html", code=500, title="Something Went Wrong", message="Please refresh and try again shortly."), 500


# ---------------------------------------------------------------------------
# Client Public Pages (NO links, routes, or hints to /admin anywhere!)
# ---------------------------------------------------------------------------

@app.route("/robots.txt")
def robots_txt():
    body = "User-agent: *\nDisallow: /api/\n"
    return Response(body, mimetype="text/plain")


@app.route("/favicon.ico")
def favicon():
    return Response(status=204)


@app.route("/")
def client_home():
    ensure_initialized()
    with get_db() as db:
        settings = _load_settings(db)
        events = [
            _serialize_event(r)
            for r in db.fetchall("SELECT * FROM events WHERE is_published = 1 ORDER BY sort_order ASC, id ASC")
        ]
        gallery = [
            _serialize_gallery_item(r)
            for r in db.fetchall("SELECT * FROM gallery_items ORDER BY sort_order ASC, id DESC")
        ]
        reviews = [
            _serialize_review(r)
            for r in db.fetchall("SELECT * FROM reviews WHERE is_published = 1 ORDER BY sort_order ASC, id DESC")
        ]
    return render_template(
        "client.html",
        settings=settings,
        events=events,
        gallery=gallery,
        reviews=reviews,
    )


@app.route("/events")
def events_page():
    ensure_initialized()
    with get_db() as db:
        settings = _load_settings(db)
        events = [
            _serialize_event(r)
            for r in db.fetchall("SELECT * FROM events WHERE is_published = 1 ORDER BY sort_order ASC, id ASC")
        ]
    return render_template("events.html", settings=settings, events=events)


@app.route("/about")
def about_page():
    ensure_initialized()
    with get_db() as db:
        settings = _load_settings(db)
    paragraphs = [p.strip() for p in settings.get("about_page_body", "").split("\n\n") if p.strip()]
    return render_template("about.html", settings=settings, paragraphs=paragraphs)


@app.route("/terms")
def terms_page():
    ensure_initialized()
    with get_db() as db:
        settings = _load_settings(db)
    paragraphs = [p.strip() for p in settings.get("terms_content", "").split("\n\n") if p.strip()]
    return render_template(
        "policy.html",
        settings=settings,
        page_title="Terms & Conditions",
        page_eyebrow="Legal & Commission Terms",
        paragraphs=paragraphs,
        active_policy="terms",
    )


@app.route("/cancellation")
def cancellation_page():
    ensure_initialized()
    with get_db() as db:
        settings = _load_settings(db)
    paragraphs = [p.strip() for p in settings.get("cancellation_content", "").split("\n\n") if p.strip()]
    return render_template(
        "policy.html",
        settings=settings,
        page_title="Cancellation Policy",
        page_eyebrow="Scheduling & Refund Guidelines",
        paragraphs=paragraphs,
        active_policy="cancellation",
    )


@app.route("/media/<filename>")
def serve_uploaded_media(filename: str):
    path = resolve_local_media_path(filename)
    if not path:
        return ("Not found", 404)
    mime = MEDIA_MIME_BY_EXT.get(path.suffix.lower(), "application/octet-stream")
    resp = send_file(str(path), mimetype=mime, as_attachment=False)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


# ---------------------------------------------------------------------------
# Public APIs
# ---------------------------------------------------------------------------

@app.route("/site", methods=["GET"])
@app.route("/api/public/site", methods=["GET"])
def api_public_site():
    with get_db() as db:
        settings = _load_settings(db)
        events = [
            _serialize_event(r)
            for r in db.fetchall("SELECT * FROM events WHERE is_published = 1 ORDER BY sort_order ASC, id ASC")
        ]
        gallery = [
            _serialize_gallery_item(r)
            for r in db.fetchall("SELECT * FROM gallery_items ORDER BY sort_order ASC, id DESC")
        ]
        reviews = [
            _serialize_review(r)
            for r in db.fetchall("SELECT * FROM reviews WHERE is_published = 1 ORDER BY sort_order ASC, id DESC")
        ]
    return jsonify({"settings": settings, "events": events, "gallery": gallery, "reviews": reviews})


@app.route("/api/reviews", methods=["POST"])
def api_submit_client_review():
    """Public client review submission. Saved as pending (is_published=0) until owner approves."""
    if not is_same_origin(request):
        return jsonify({"error": "Invalid request origin."}), 403

    data = _get_json_body()
    if clean_text(data.get("website"), 200):
        return jsonify({"ok": True, "message": "Thank you for your review."}), 201

    ip = get_client_ip(request)
    bucket = f"review:{ip}"
    with get_db() as db:
        allowed, retry_after = check_rate_limit(db, bucket)
        if not allowed:
            resp = jsonify({"error": "Too many reviews submitted recently. Please try again later."})
            resp.status_code = 429
            resp.headers["Retry-After"] = str(retry_after)
            return resp

        author = clean_text(data.get("author_name"), 120)
        event_type = clean_text(data.get("event_type"), 80)
        location = clean_text(data.get("event_location"), 80)
        quote = clean_text(data.get("quote"), 800)
        try:
            rating = max(1, min(5, int(data.get("rating") or 5)))
        except (TypeError, ValueError):
            rating = 5

        if len(author) < 2 or len(quote) < 6:
            return jsonify({"error": "Please enter your name and review (at least 6 characters)."}), 400

        record_rate_attempt(db, bucket, 5, 30, 30)
        now = utc_now_iso()
        db.execute(
            """
            INSERT INTO reviews (
                author_name, event_type, event_location, rating, quote,
                source, review_date, is_published, sort_order, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'Client Submission', ?, 0, 0, ?, ?)
            """,
            (author, event_type, location, rating, quote, datetime.now(timezone.utc).strftime("%Y-%m"), now, now),
        )
        log_audit(db, "client", "review_submitted", f"{author} ({rating} stars) - pending approval", ip)

    return jsonify({"ok": True, "message": "Thank you! Your review has been sent to our studio for approval."}), 201


@app.route("/api/bookings", methods=["POST"])
def api_create_booking():
    if not is_same_origin(request):
        return jsonify({"error": "Invalid request origin."}), 403

    is_multipart = bool(request.content_type and "multipart/form-data" in request.content_type.lower())
    if is_multipart:
        data = {k: request.form.get(k, "") for k in request.form.keys()}
        ref_file = request.files.get("theme_photo")
    else:
        data = _get_json_body()
        ref_file = None

    # Honeypot anti-spam trap (hidden field named "website")
    if clean_text(data.get("website"), 200) or clean_text(data.get("website_url"), 200):
        return jsonify({"ok": True, "reference_code": "DEP-RECEIVED", "message": "Thank you. Your inquiry has been received."}), 201

    ip = get_client_ip(request)
    bucket = f"booking:{ip}"

    with get_db() as db:
        allowed, retry_after = check_rate_limit(db, bucket)
        if not allowed:
            resp = jsonify({"error": f"Too many inquiries submitted recently. Please try again in {max(1, retry_after // 60)} minutes."})
            resp.status_code = 429
            resp.headers["Retry-After"] = str(retry_after)
            return resp

        cleaned, errors = validate_booking_payload(data)
        if errors or not cleaned:
            return jsonify({"error": "Please review the highlighted fields.", "fields": errors}), 400

        reference_photo_url = ""
        saved_local_filename = ""
        if ref_file and ref_file.filename:
            raw_bytes = ref_file.read(config.MAX_REF_IMAGE_BYTES + 1)
            try:
                ext, content_type = detect_and_validate_media(ref_file.filename, raw_bytes, kind="ref_image")
            except ValueError as exc:
                return jsonify({"error": str(exc), "fields": {"theme_photo": str(exc)}}), 400
            # Record rate attempt BEFORE persisting uploaded file to prevent storage abuse on errors
            record_rate_attempt(
                db,
                bucket,
                max_attempts=config.BOOKING_MAX_PER_WINDOW,
                window_minutes=config.BOOKING_WINDOW_MINUTES,
                lockout_minutes=config.BOOKING_WINDOW_MINUTES,
            )
            try:
                reference_photo_url, backend = save_uploaded_media(raw_bytes, ext, content_type, folder="theme_refs")
                if backend == "local" and reference_photo_url.startswith("/media/"):
                    saved_local_filename = reference_photo_url.split("/media/", 1)[1]
            except Exception:
                return jsonify({"error": "Could not store theme reference photo. Please try again."}), 502
        else:
            record_rate_attempt(
                db,
                bucket,
                max_attempts=config.BOOKING_MAX_PER_WINDOW,
                window_minutes=config.BOOKING_WINDOW_MINUTES,
                lockout_minutes=config.BOOKING_WINDOW_MINUTES,
            )

        ref_code = f"DEP-{datetime.now(timezone.utc).year}-{secrets.token_hex(4).upper()}"
        now = utc_now_iso()

        try:
            db.execute(
                """
                INSERT INTO bookings (
                    reference_code, client_name, client_email, email_verified, client_phone, city,
                    event_type, event_date, extra_dates, venue, budget, notes,
                    reference_photo_url, status, total_amount, internal_notes,
                    ip_address, created_at, updated_at
                ) VALUES (?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', 0, '', ?, ?, ?)
                """,
                (
                    ref_code,
                    cleaned["client_name"],
                    cleaned["client_email"],
                    cleaned["client_phone"],
                    cleaned["city"],
                    cleaned["event_type"],
                    cleaned["event_date"],
                    cleaned["extra_dates"],
                    cleaned["venue"],
                    cleaned["budget"],
                    cleaned["notes"],
                    reference_photo_url,
                    ip,
                    now,
                    now,
                ),
            )
        except Exception:
            if saved_local_filename:
                orphan = resolve_local_media_path(saved_local_filename)
                if orphan:
                    try:
                        orphan.unlink()
                    except OSError:
                        pass
            raise
        settings = _load_settings(db)
        owner_row = db.fetchone("SELECT email FROM owner_account LIMIT 1")
        alert_email = config.OWNER_EMAIL_ENV or (owner_row["email"] if owner_row else "") or settings.get("contact_email", "")
        alert_payload = dict(cleaned, reference_code=ref_code)
        email_alert_sent = send_booking_alert_email(alert_email, alert_payload, settings.get("brand_name", "Different Event Planner"))
        wa_api_sent = send_whatsapp_alert_api(settings.get("contact_phone", "919157193357"), alert_payload, settings.get("brand_name", "Different Event Planner"))
        log_audit(db, "client", "booking_created", f"{ref_code} · {cleaned['event_type']} · {cleaned['event_date']} (mail={email_alert_sent}, wa_api={wa_api_sent})", ip)

        from urllib.parse import quote
        wa_digits = "".join(ch for ch in settings.get("contact_phone", "919157193357") if ch.isdigit())
        if len(wa_digits) == 10:
            wa_digits = "91" + wa_digits
        wa_text = (
            f"New Booking Inquiry ({ref_code})\n"
            f"Name: {cleaned['client_name']}\n"
            f"Phone: {cleaned['client_phone']}\n"
            f"Event: {cleaned['event_type']}\n"
            f"Date: {cleaned['event_date']}\n"
            f"Venue: {cleaned['venue']}"
        )
        whatsapp_order_url = f"https://wa.me/{wa_digits}?text={quote(wa_text)}"

    return jsonify(
        {
            "ok": True,
            "reference_code": ref_code,
            "message": "Your booking inquiry has been received. Our team will reach out shortly.",
            "whatsapp_order_url": whatsapp_order_url,
            "summary": {
                "name": cleaned["client_name"],
                "event_type": cleaned["event_type"],
                "event_date": cleaned["event_date"],
                "venue": cleaned["venue"],
                "city": cleaned["city"],
            },
        }
    ), 201


# ---------------------------------------------------------------------------
# Owner Admin Panel (Separate route, NO links from client side)
# ---------------------------------------------------------------------------

@app.route(config.ADMIN_PATH)
@app.route(f"{config.ADMIN_PATH}/")
def admin_page():
    ensure_initialized()
    with get_db() as db:
        settings = _load_settings(db)
        owner = db.fetchone("SELECT id FROM owner_account LIMIT 1")
    return render_template(
        "admin.html",
        brand_name=settings.get("brand_name", "Different Event Planner"),
        brand_monogram=settings.get("brand_monogram", "DE"),
        logo_url=settings.get("logo_url", ""),
        needs_setup=(owner is None),
        setup_requires_token=bool(config.IS_PRODUCTION),
    )


@app.route("/api/admin/status", methods=["GET"])
def api_admin_status():
    raw_token = request.cookies.get(config.SESSION_COOKIE_NAME, "")
    with get_db() as db:
        owner = db.fetchone("SELECT id, owner_id, email FROM owner_account LIMIT 1")
        session_row = get_valid_session(db, raw_token) if raw_token else None
        email_enabled = bool(config.RESEND_API_KEY and config.RESET_EMAIL_FROM)
        env_recovery_enabled = bool(config.OWNER_RECOVERY_CODE_ENV and len(config.OWNER_RECOVERY_CODE_ENV) >= 8)

    if session_row and owner:
        persistence_info = {
            "database": "postgres" if USING_POSTGRES else "sqlite-local",
            "media_storage": "vercel-blob" if config.BLOB_READ_WRITE_TOKEN else "local-disk",
            "is_vercel": config.IS_VERCEL,
            "ephemeral_warning": bool(config.IS_VERCEL and (not USING_POSTGRES or not config.BLOB_READ_WRITE_TOKEN)),
        }
        return jsonify(
            {
                "needs_setup": False,
                "authenticated": True,
                "owner_id": session_row["owner_id"],
                "owner_email": owner["email"],
                "csrf_token": session_row["csrf_token"],
                "email_reset_enabled": email_enabled,
                "env_recovery_enabled": env_recovery_enabled,
                "persistence": persistence_info,
            }
        )
    return jsonify(
        {
            "needs_setup": owner is None,
            "setup_requires_token": bool(config.IS_PRODUCTION),
            "setup_locked": bool(owner is None and config.IS_PRODUCTION and not config.SETUP_TOKEN),
            "authenticated": False,
        }
    )


@app.route("/api/admin/setup", methods=["POST"])
def api_admin_setup():
    if not is_same_origin(request):
        return jsonify({"error": "Invalid request origin."}), 403

    data = _get_json_body()
    ip = get_client_ip(request)
    setup_bucket = f"setup:{ip}"

    with get_db() as db:
        existing = db.fetchone("SELECT id FROM owner_account LIMIT 1")
        if existing:
            return jsonify({"error": "Owner account is already configured."}), 409

        # In production/Vercel, protect first-time setup with SETUP_TOKEN env var
        if config.IS_PRODUCTION:
            allowed_setup, wait_setup = check_rate_limit(db, setup_bucket)
            if not allowed_setup:
                resp = jsonify({"error": "Too many failed setup attempts. Please try again later."})
                resp.status_code = 429
                resp.headers["Retry-After"] = str(wait_setup)
                return resp
            if not config.SETUP_TOKEN:
                return jsonify(
                    {
                        "error": "Initial setup is locked until server setup credentials are configured."
                    }
                ), 403
            provided_setup = clean_text(data.get("setup_token"), 200)
            if not provided_setup or not constant_time_eq(provided_setup, config.SETUP_TOKEN):
                locked, _rem, wait = record_rate_attempt(db, setup_bucket, 5, 15, 15)
                log_audit(db, "anonymous", "setup_failed", "Invalid setup token", ip)
                if locked:
                    resp = jsonify({"error": "Too many failed setup attempts. Temporarily locked."})
                    resp.status_code = 429
                    resp.headers["Retry-After"] = str(wait)
                    return resp
                return jsonify({"error": "Invalid setup token."}), 403

        owner_id = clean_text(data.get("owner_id"), 48)
        email = clean_text(data.get("email"), 160).lower()
        password = str(data.get("password") or "")

        if not OWNER_ID_RE.match(owner_id):
            return jsonify({"error": "Owner ID must be 3–48 characters (letters, numbers, dot, underscore, hyphen)."}), 400
        if not EMAIL_RE.match(email):
            return jsonify({"error": "Please enter a valid owner email address."}), 400
        pw_err = validate_password_strength(password)
        if pw_err:
            return jsonify({"error": pw_err}), 400

        plain_codes, hashed_codes = generate_recovery_codes(6)
        now = utc_now_iso()
        # Re-check singleton right before inserting to minimize race window
        if db.fetchone("SELECT id FROM owner_account LIMIT 1"):
            return jsonify({"error": "Owner account is already configured."}), 409
        try:
            db.execute(
                """
                INSERT INTO owner_account (owner_id, email, password_hash, recovery_codes_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (owner_id, email, hash_password(password), json.dumps(hashed_codes), now, now),
            )
        except Exception:
            db.rollback()
            return jsonify({"error": "Owner account is already configured."}), 409
        reset_rate_limit(db, setup_bucket)
        raw_session, csrf_token = create_admin_session(db, owner_id, ip, request.headers.get("User-Agent", ""))
        log_audit(db, owner_id, "owner_setup_completed", "Initial owner account configured", ip)

    resp = make_response(
        jsonify(
            {
                "ok": True,
                "owner_id": owner_id,
                "csrf_token": csrf_token,
                "recovery_codes": plain_codes,
            }
        ),
        201,
    )
    return _set_session_cookies(resp, raw_session, csrf_token)


@app.route("/api/admin/login", methods=["POST"])
def api_admin_login():
    if not is_same_origin(request):
        return jsonify({"error": "Invalid request origin."}), 403

    data = _get_json_body()
    owner_id = clean_text(data.get("owner_id"), 48)
    password = str(data.get("password") or "")
    ip = get_client_ip(request)
    old_session_token = request.cookies.get(config.SESSION_COOKIE_NAME, "")

    ip_bucket = f"login_ip:{ip}"
    id_bucket = f"login_id:{owner_id.lower() or 'blank'}"

    with get_db() as db:
        owner = db.fetchone("SELECT * FROM owner_account LIMIT 1")
        if not owner:
            return jsonify({"error": "Owner account is not set up yet."}), 400

        allowed_ip, wait_ip = check_rate_limit(db, ip_bucket)
        allowed_id, wait_id = check_rate_limit(db, id_bucket)
        if not allowed_ip or not allowed_id:
            wait = max(wait_ip, wait_id)
            log_audit(db, owner_id or "unknown", "login_blocked", "Rate limit lockout active", ip)
            resp = jsonify(
                {
                    "error": f"Too many failed attempts. Login locked for {max(1, (wait + 59) // 60)} minute(s).",
                    "retry_after": wait,
                }
            )
            resp.status_code = 429
            resp.headers["Retry-After"] = str(wait)
            return resp

        id_matches = constant_time_eq(owner["owner_id"].lower(), owner_id.lower())
        pw_matches = verify_password(owner["password_hash"], password)

        if not (id_matches and pw_matches):
            locked_ip, rem_ip, wait1 = record_rate_attempt(
                db, ip_bucket, config.LOGIN_MAX_ATTEMPTS, config.LOGIN_WINDOW_MINUTES, config.LOGIN_LOCKOUT_MINUTES
            )
            locked_id, rem_id, wait2 = record_rate_attempt(
                db, id_bucket, config.LOGIN_MAX_ATTEMPTS, config.LOGIN_WINDOW_MINUTES, config.LOGIN_LOCKOUT_MINUTES
            )
            log_audit(db, owner_id or "unknown", "login_failed", "Invalid credentials", ip)
            if locked_ip or locked_id:
                wait = max(wait1, wait2)
                resp = jsonify(
                    {
                        "error": f"Too many failed attempts. Account login is locked for {config.LOGIN_LOCKOUT_MINUTES} minutes.",
                        "retry_after": wait,
                    }
                )
                resp.status_code = 429
                resp.headers["Retry-After"] = str(wait)
                return resp
            remaining = min(rem_ip, rem_id)
            return jsonify({"error": f"Invalid Owner ID or password. ({remaining} attempt(s) left before lockout.)"}), 401

        reset_rate_limit(db, ip_bucket)
        reset_rate_limit(db, id_bucket)
        if old_session_token:
            delete_session(db, old_session_token)
        raw_session, csrf_token = create_admin_session(db, owner["owner_id"], ip, request.headers.get("User-Agent", ""))
        log_audit(db, owner["owner_id"], "login_success", "Owner signed in", ip)

    resp = make_response(
        jsonify(
            {
                "ok": True,
                "owner_id": owner["owner_id"],
                "owner_email": owner["email"],
                "csrf_token": csrf_token,
            }
        )
    )
    return _set_session_cookies(resp, raw_session, csrf_token)


@app.route("/api/admin/logout", methods=["POST"])
@require_admin(require_csrf=True)
def api_admin_logout(session_row):
    raw_token = request.cookies.get(config.SESSION_COOKIE_NAME, "")
    ip = get_client_ip(request)
    with get_db() as db:
        delete_session(db, raw_token)
        log_audit(db, session_row["owner_id"], "logout", "Owner signed out", ip)
    resp = make_response(jsonify({"ok": True}))
    return _clear_session_cookies(resp)


@app.route("/api/admin/forgot-password", methods=["POST"])
def api_admin_forgot_password():
    """Always returns a generic neutral message to prevent account enumeration."""
    if not is_same_origin(request):
        return jsonify({"error": "Invalid request origin."}), 403

    data = _get_json_body()
    identifier = clean_text(data.get("identifier"), 160).lower()
    ip = get_client_ip(request)
    bucket = f"forgot:{ip}"

    with get_db() as db:
        allowed, wait = check_rate_limit(db, bucket)
        if not allowed:
            resp = jsonify({"error": f"Too many reset requests. Try again in {max(1, (wait + 59) // 60)} minute(s)."})
            resp.status_code = 429
            resp.headers["Retry-After"] = str(wait)
            return resp

        record_rate_attempt(db, bucket, config.RESET_MAX_ATTEMPTS, config.RESET_WINDOW_MINUTES, config.RESET_WINDOW_MINUTES)

        owner = db.fetchone("SELECT * FROM owner_account LIMIT 1")
        if owner and identifier:
            matches = (
                constant_time_eq(owner["owner_id"].lower(), identifier)
                or constant_time_eq(owner["email"].lower(), identifier)
            )
            if matches and config.RESEND_API_KEY and config.RESET_EMAIL_FROM:
                base_url = resolve_safe_base_url(request)
                if base_url:
                    token = create_password_reset_token(db, owner["owner_id"])
                    reset_url = f"{base_url}{config.ADMIN_PATH}?reset_token={token}"
                    settings = _load_settings(db)
                    sent = send_reset_email(owner["email"], reset_url, settings.get("brand_name", "Different Event Planner"))
                    log_audit(db, owner["owner_id"], "password_reset_email", f"Email sent={sent}", ip)
                else:
                    log_audit(db, owner["owner_id"], "password_reset_blocked", "PUBLIC_SITE_URL/ALLOWED_HOSTS not configured", ip)
            elif matches:
                log_audit(db, owner["owner_id"], "password_reset_requested", "Email provider not configured", ip)

    return jsonify(
        {
            "ok": True,
            "email_configured": bool(config.RESEND_API_KEY and config.RESET_EMAIL_FROM),
            "message": (
                "If that Owner ID or email matches our records and email delivery is configured, "
                "a single-use reset link valid for 30 minutes has been sent. You can also reset using a saved Recovery Code."
            ),
        }
    )


@app.route("/api/admin/reset-password", methods=["POST"])
def api_admin_reset_password():
    """Supports resetting password via single-use email token OR recovery code."""
    if not is_same_origin(request):
        return jsonify({"error": "Invalid request origin."}), 403

    data = _get_json_body()
    ip = get_client_ip(request)
    ip_bucket = f"reset:{ip}"

    reset_token = clean_text(data.get("reset_token"), 200)
    owner_id = clean_text(data.get("owner_id"), 48)
    recovery_code = clean_text(data.get("recovery_code"), 64)
    new_password = str(data.get("new_password") or "")

    pw_err = validate_password_strength(new_password)
    if pw_err:
        return jsonify({"error": pw_err}), 400

    with get_db() as db:
        owner = db.fetchone("SELECT * FROM owner_account LIMIT 1")
        if not owner:
            return jsonify({"error": "Owner account is not configured."}), 400

        acct_bucket = f"reset_acct:{owner['owner_id'].lower()}"
        allowed_ip, wait_ip = check_rate_limit(db, ip_bucket)
        allowed_acct, wait_acct = check_rate_limit(db, acct_bucket)
        if not allowed_ip or not allowed_acct:
            wait = max(wait_ip, wait_acct)
            resp = jsonify({"error": f"Too many failed reset attempts. Locked for {max(1, (wait + 59) // 60)} minute(s)."})
            resp.status_code = 429
            resp.headers["Retry-After"] = str(wait)
            return resp

        verified = False
        method_used = ""

        if reset_token:
            token_row = db.fetchone(
                "SELECT * FROM password_reset_tokens WHERE token_hash = ? AND used_at IS NULL",
                (hash_token(reset_token),),
            )
            if token_row:
                exp = datetime.fromisoformat(token_row["expires_at"])
                if exp.tzinfo is None:
                    exp = exp.replace(tzinfo=timezone.utc)
                if exp > datetime.now(timezone.utc) and token_row["owner_id"] == owner["owner_id"]:
                    db.execute(
                        "UPDATE password_reset_tokens SET used_at = ? WHERE id = ?",
                        (utc_now_iso(), token_row["id"]),
                    )
                    verified = True
                    method_used = "email_token"
        elif recovery_code and owner_id:
            if constant_time_eq(owner["owner_id"].lower(), owner_id.lower()):
                if verify_and_consume_recovery_code(db, owner, recovery_code):
                    verified = True
                    method_used = "recovery_code"

        if not verified:
            locked_ip, rem_ip, wait1 = record_rate_attempt(
                db, ip_bucket, config.RESET_MAX_ATTEMPTS, config.RESET_WINDOW_MINUTES, config.LOGIN_LOCKOUT_MINUTES
            )
            locked_acct, rem_acct, wait2 = record_rate_attempt(
                db, acct_bucket, config.RESET_MAX_ATTEMPTS * 2, config.RESET_WINDOW_MINUTES, config.LOGIN_LOCKOUT_MINUTES
            )
            log_audit(db, owner_id or "unknown", "password_reset_failed", "Invalid token or recovery code", ip)
            if locked_ip or locked_acct:
                wait = max(wait1, wait2)
                resp = jsonify({"error": "Too many failed reset attempts. Temporarily locked."})
                resp.status_code = 429
                resp.headers["Retry-After"] = str(wait)
                return resp
            rem = min(rem_ip, rem_acct)
            return jsonify({"error": f"Invalid or expired reset token / recovery code. ({rem} attempt(s) left.)"}), 401

        reset_rate_limit(db, ip_bucket)
        reset_rate_limit(db, acct_bucket)
        reset_rate_limit(db, f"login_ip:{ip}")
        reset_rate_limit(db, f"login_id:{owner['owner_id'].lower()}")
        db.execute(
            "UPDATE owner_account SET password_hash = ?, updated_at = ? WHERE id = ?",
            (hash_password(new_password), utc_now_iso(), owner["id"]),
        )
        db.execute("DELETE FROM password_reset_tokens WHERE owner_id = ?", (owner["owner_id"],))
        revoke_all_sessions(db, owner["owner_id"])
        log_audit(db, owner["owner_id"], "password_reset_success", f"Method: {method_used}", ip)

    return jsonify({"ok": True, "message": "Password updated successfully. You can now sign in with your new password."})


# ---------------------------------------------------------------------------
# Authenticated Owner Dashboard APIs
# ---------------------------------------------------------------------------

@app.route("/api/admin/reports", methods=["GET"])
@require_admin(require_csrf=False)
def api_admin_reports(session_row):
    """Returns Weekly, Monthly, or Yearly booking & revenue reports."""
    period = clean_text(request.args.get("period"), 20).lower() or "monthly"
    if period not in ("weekly", "monthly", "yearly"):
        period = "monthly"

    today = date.today()
    if period == "weekly":
        start_date = today - timedelta(days=6)
        label = f"Weekly Report ({start_date.isoformat()} to {today.isoformat()})"
    elif period == "yearly":
        start_date = date(today.year, 1, 1)
        label = f"Yearly Report ({today.year})"
    else:
        start_date = date(today.year, today.month, 1)
        label = f"Monthly Report ({today.strftime('%B %Y')})"

    start_iso = start_date.isoformat()

    with get_db() as db:
        raw_bookings = db.fetchall("SELECT * FROM bookings ORDER BY created_at DESC, id DESC")
        bookings = _attach_payments_to_bookings(db, raw_bookings)

    period_bookings = [
        b for b in bookings
        if (b.get("created_at") or "")[:10] >= start_iso or (b.get("event_date") or "") >= start_iso
    ]
    # Exact payments received inside the selected period
    payments_in_period = []
    for b in bookings:
        for p in b.get("payments", []):
            if (p.get("payment_date") or "") >= start_iso:
                payments_in_period.append(
                    {
                        "booking_ref": b["reference_code"],
                        "client_name": b["client_name"],
                        "event_type": b["event_type"],
                        "amount": float(p.get("amount") or 0),
                        "payment_date": p.get("payment_date") or "",
                        "method": p.get("method") or "",
                    }
                )

    active = [b for b in period_bookings if b["status"] != "cancelled"]
    by_event: dict[str, int] = {}
    for b in period_bookings:
        key = b.get("event_type") or "Other"
        by_event[key] = by_event.get(key, 0) + 1
    top_events = sorted(
        [{"event_type": k, "count": v} for k, v in by_event.items()],
        key=lambda x: x["count"],
        reverse=True,
    )[:8]

    summary = {
        "period": period,
        "label": label,
        "start_date": start_iso,
        "end_date": today.isoformat(),
        "total_bookings": len(period_bookings),
        "confirmed_count": sum(1 for b in period_bookings if b["status"] == "confirmed"),
        "pending_count": sum(1 for b in period_bookings if b["status"] == "pending"),
        "cancelled_count": sum(1 for b in period_bookings if b["status"] == "cancelled"),
        "total_quoted": round(sum(b["total_amount"] for b in active), 2),
        "total_collected": round(sum(p["amount"] for p in payments_in_period), 2),
        "remaining_balance": round(sum(b["balance_due"] for b in active), 2),
        "top_events": top_events,
        "payments": payments_in_period,
        "bookings": period_bookings,
    }
    return jsonify(summary)


@app.route("/api/admin/overview", methods=["GET"])
@require_admin(require_csrf=False)
def api_admin_overview(session_row):
    with get_db() as db:
        raw_bookings = db.fetchall("SELECT * FROM bookings ORDER BY created_at DESC, id DESC")
        bookings = _attach_payments_to_bookings(db, raw_bookings)
        events = [_serialize_event(r) for r in db.fetchall("SELECT * FROM events ORDER BY sort_order ASC, id ASC")]
        gallery = [_serialize_gallery_item(r) for r in db.fetchall("SELECT * FROM gallery_items ORDER BY sort_order ASC, id DESC")]
        reviews = [_serialize_review(r) for r in db.fetchall("SELECT * FROM reviews ORDER BY sort_order ASC, id DESC")]
        settings = _load_settings(db)
        audits = db.fetchall("SELECT id, actor, action, detail, ip_address, created_at FROM audit_logs ORDER BY id DESC LIMIT 40")
        owner = db.fetchone("SELECT owner_id, email, recovery_codes_json FROM owner_account LIMIT 1")

    active_bookings = [b for b in bookings if b["status"] != "cancelled"]
    kpis = {
        "total_bookings": len(bookings),
        "pending_count": sum(1 for b in bookings if b["status"] == "pending"),
        "confirmed_count": sum(1 for b in bookings if b["status"] == "confirmed"),
        "cancelled_count": sum(1 for b in bookings if b["status"] == "cancelled"),
        "contract_total": round(sum(b["total_amount"] for b in active_bookings), 2),
        "collected_total": round(sum(b["paid_amount"] for b in bookings), 2),
        "balance_due": round(sum(b["balance_due"] for b in active_bookings), 2),
        "media_count": len(gallery),
        "events_count": len(events),
    }

    unused_codes = 0
    if owner:
        try:
            entries = json.loads(owner.get("recovery_codes_json") or "[]")
            unused_codes = sum(1 for e in entries if not e.get("used"))
        except json.JSONDecodeError:
            unused_codes = 0

    today = date.today()
    reminders = []
    for b in active_bookings:
        try:
            ev_dt = date.fromisoformat(b["event_date"])
            diff = (ev_dt - today).days
            if 0 <= diff <= 14:
                reminders.append(
                    {
                        "id": b["id"],
                        "reference_code": b["reference_code"],
                        "client_name": b["client_name"],
                        "client_phone": b["client_phone"],
                        "event_type": b["event_type"],
                        "event_date": b["event_date"],
                        "venue": b["venue"],
                        "status": b["status"],
                        "balance_due": b["balance_due"],
                        "days_until": diff,
                    }
                )
        except ValueError:
            pass
    reminders.sort(key=lambda r: r["days_until"])

    return jsonify(
        {
            "kpis": kpis,
            "reminders": reminders,
            "bookings": bookings,
            "events": events,
            "gallery": gallery,
            "reviews": reviews,
            "settings": settings,
            "audit_logs": audits,
            "account": {
                "owner_id": owner["owner_id"] if owner else "",
                "email": owner["email"] if owner else "",
                "unused_recovery_codes": unused_codes,
            },
        }
    )


@app.route("/api/admin/bookings/<int:booking_id>", methods=["PATCH"])
@require_admin(require_csrf=True)
def api_admin_update_booking(session_row, booking_id: int):
    data = _get_json_body()
    ip = get_client_ip(request)

    with get_db() as db:
        existing = db.fetchone("SELECT * FROM bookings WHERE id = ?", (booking_id,))
        if not existing:
            return jsonify({"error": "Booking not found."}), 404

        new_status = existing["status"]
        if "status" in data:
            candidate = clean_text(data.get("status"), 20).lower()
            if candidate not in VALID_BOOKING_STATUSES:
                return jsonify({"error": "Invalid booking status."}), 400
            new_status = candidate

        new_total = float(existing.get("total_amount") or 0)
        if "total_amount" in data:
            try:
                new_total = _parse_finite_float(data.get("total_amount"), min_val=0.0, max_val=_MAX_MONEY_VALUE)
            except (TypeError, ValueError):
                return jsonify({"error": "Contract amount must be a finite number between 0 and 1,000,000,000."}), 400

        new_internal = existing.get("internal_notes") or ""
        if "internal_notes" in data:
            new_internal = clean_text(data.get("internal_notes"), 2000)

        new_items_json = existing.get("quotation_items_json") or "[]"
        if "quotation_items" in data and isinstance(data.get("quotation_items"), list):
            parsed_items = _parse_quotation_items(data.get("quotation_items"))
            new_items_json = json.dumps(parsed_items)
            if parsed_items and "total_amount" not in data:
                new_total = round(min(_MAX_MONEY_VALUE, sum(x["amount"] for x in parsed_items)), 2)

        db.execute(
            """
            UPDATE bookings
            SET status = ?, total_amount = ?, quotation_items_json = ?, internal_notes = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_status, new_total, new_items_json, new_internal, utc_now_iso(), booking_id),
        )
        log_audit(
            db,
            session_row["owner_id"],
            "booking_updated",
            f"{existing['reference_code']} -> status={new_status}, total={new_total}",
            ip,
        )
        updated = db.fetchone("SELECT * FROM bookings WHERE id = ?", (booking_id,))
        enriched = _attach_payments_to_bookings(db, [updated])[0]
        settings = _load_settings(db)

        notifications = {
            "client_email_sent": False,
            "client_whatsapp_sent": False,
            "client_whatsapp_url": "",
        }
        if existing["status"] != "confirmed" and new_status == "confirmed":
            brand = settings.get("brand_name", "Different Event Planner")
            if updated.get("client_email"):
                notifications["client_email_sent"] = send_booking_confirmed_email(
                    updated["client_email"], enriched, brand, settings.get("contact_phone", "")
                )
            if updated.get("client_phone"):
                notifications["client_whatsapp_sent"] = send_client_whatsapp_confirmed_api(
                    updated["client_phone"], enriched, brand
                )
                from urllib.parse import quote
                c_digits = "".join(ch for ch in str(updated["client_phone"]) if ch.isdigit())
                if len(c_digits) == 10:
                    c_digits = "91" + c_digits
                if len(c_digits) >= 10:
                    c_msg = (
                        f"Hello {updated['client_name']}, your booking with {brand} is CONFIRMED.\n"
                        f"Ref: {updated['reference_code']}\n"
                        f"Event: {updated['event_type']}\n"
                        f"Date: {updated['event_date']}\n"
                        f"Venue: {updated['venue']}"
                    )
                    notifications["client_whatsapp_url"] = f"https://wa.me/{c_digits}?text={quote(c_msg)}"
            log_audit(
                db,
                session_row["owner_id"],
                "client_confirm_notify",
                f"{updated['reference_code']} (mail={notifications['client_email_sent']}, wa_api={notifications['client_whatsapp_sent']})",
                ip,
            )

    return jsonify({"ok": True, "booking": enriched, "notifications": notifications})


@app.route("/api/admin/bookings/<int:booking_id>/payments", methods=["POST"])
@require_admin(require_csrf=True)
def api_admin_add_payment(session_row, booking_id: int):
    data = _get_json_body()
    ip = get_client_ip(request)

    try:
        amount = _parse_finite_float(data.get("amount"), min_val=0.01, max_val=_MAX_MONEY_VALUE)
    except (TypeError, ValueError):
        return jsonify({"error": "Please enter a valid finite payment amount greater than 0."}), 400

    method = clean_text(data.get("method"), 40)
    if method not in VALID_PAYMENT_METHODS:
        method = "Other"

    payment_date = clean_text(data.get("payment_date"), 20) or datetime.now(timezone.utc).date().isoformat()
    reference = clean_text(data.get("reference"), 100)
    note = clean_text(data.get("note"), 300)

    if not _is_valid_iso_date(payment_date):
        return jsonify({"error": "Invalid payment date (use YYYY-MM-DD)."}), 400

    with get_db() as db:
        booking = db.fetchone("SELECT * FROM bookings WHERE id = ?", (booking_id,))
        if not booking:
            return jsonify({"error": "Booking not found."}), 404

        db.execute(
            """
            INSERT INTO booking_payments (booking_id, amount, payment_date, method, reference, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (booking_id, amount, payment_date, method, reference, note, utc_now_iso()),
        )
        log_audit(
            db,
            session_row["owner_id"],
            "payment_recorded",
            f"{booking['reference_code']} · +{amount} via {method}",
            ip,
        )
        enriched = _attach_payments_to_bookings(db, [booking])[0]

    return jsonify({"ok": True, "booking": enriched}), 201


@app.route("/api/admin/bookings/<int:booking_id>/payments/<int:payment_id>", methods=["DELETE"])
@require_admin(require_csrf=True)
def api_admin_delete_payment(session_row, booking_id: int, payment_id: int):
    ip = get_client_ip(request)
    with get_db() as db:
        booking = db.fetchone("SELECT * FROM bookings WHERE id = ?", (booking_id,))
        if not booking:
            return jsonify({"error": "Booking not found."}), 404
        pay = db.fetchone("SELECT * FROM booking_payments WHERE id = ? AND booking_id = ?", (payment_id, booking_id))
        if not pay:
            return jsonify({"error": "Payment record not found."}), 404
        db.execute("DELETE FROM booking_payments WHERE id = ?", (payment_id,))
        log_audit(
            db,
            session_row["owner_id"],
            "payment_deleted",
            f"{booking['reference_code']} · removed {pay['amount']}",
            ip,
        )
        enriched = _attach_payments_to_bookings(db, [booking])[0]
    return jsonify({"ok": True, "booking": enriched})


@app.route("/api/admin/bookings/<int:booking_id>", methods=["DELETE"])
@require_admin(require_csrf=True)
def api_admin_delete_booking(session_row, booking_id: int):
    ip = get_client_ip(request)
    with get_db() as db:
        existing = db.fetchone("SELECT reference_code FROM bookings WHERE id = ?", (booking_id,))
        if not existing:
            return jsonify({"error": "Booking not found."}), 404
        db.execute("DELETE FROM booking_payments WHERE booking_id = ?", (booking_id,))
        db.execute("DELETE FROM bookings WHERE id = ?", (booking_id,))
        log_audit(db, session_row["owner_id"], "booking_deleted", existing["reference_code"], ip)
    return jsonify({"ok": True})


@app.route("/api/admin/bookings/<int:booking_id>", methods=["PUT"])
@require_admin(require_csrf=True)
def api_admin_edit_booking(session_row, booking_id: int):
    """Full owner edit of a booking record."""
    data = _get_json_body()
    ip = get_client_ip(request)
    with get_db() as db:
        existing = db.fetchone("SELECT * FROM bookings WHERE id = ?", (booking_id,))
        if not existing:
            return jsonify({"error": "Booking not found."}), 404

        client_name = clean_text(data.get("client_name", existing["client_name"]), 120)
        client_email = clean_text(data.get("client_email", existing.get("client_email", "")), 160).lower()
        client_phone = clean_text(data.get("client_phone", existing.get("client_phone", "")), 32)
        city = clean_text(data.get("city", existing.get("city", "")), 100)
        event_type = clean_text(data.get("event_type", existing["event_type"]), 120)
        event_date = clean_text(data.get("event_date", existing["event_date"]), 20)
        extra_dates = clean_text(data.get("extra_dates", existing.get("extra_dates", "")), 200)
        venue = clean_text(data.get("venue", existing["venue"]), 200)
        budget = clean_text(data.get("budget", existing.get("budget", "")), 100)
        notes = clean_text(data.get("notes", existing.get("notes", "")), 800)
        internal_notes = clean_text(data.get("internal_notes", existing.get("internal_notes", "")), 2000)

        if len(client_name) < 2 or len(event_type) < 2 or len(venue) < 2:
            return jsonify({"error": "Name, event type, and venue are required."}), 400
        if not _is_valid_iso_date(event_date):
            return jsonify({"error": "Invalid event date (use YYYY-MM-DD)."}), 400

        status = clean_text(data.get("status", existing["status"]), 20).lower()
        if status not in VALID_BOOKING_STATUSES:
            return jsonify({"error": "Invalid booking status."}), 400

        q_items = _parse_quotation_items(data.get("quotation_items", existing.get("quotation_items_json")))
        try:
            total_amount = _parse_finite_float(
                data.get("total_amount", existing.get("total_amount") or 0),
                min_val=0.0,
                max_val=_MAX_MONEY_VALUE,
            )
        except (TypeError, ValueError):
            return jsonify({"error": "Total amount must be a finite number between 0 and 1,000,000,000."}), 400

        db.execute(
            """
            UPDATE bookings
            SET client_name = ?, client_email = ?, client_phone = ?, city = ?,
                event_type = ?, event_date = ?, extra_dates = ?, venue = ?, budget = ?,
                notes = ?, internal_notes = ?, status = ?, total_amount = ?, quotation_items_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                client_name, client_email, client_phone, city,
                event_type, event_date, extra_dates, venue, budget,
                notes, internal_notes, status, total_amount, json.dumps(q_items), utc_now_iso(), booking_id,
            ),
        )
        log_audit(db, session_row["owner_id"], "booking_edited", f"{existing['reference_code']} · {client_name}", ip)
        updated = db.fetchone("SELECT * FROM bookings WHERE id = ?", (booking_id,))
        enriched = _attach_payments_to_bookings(db, [updated])[0]
    return jsonify({"ok": True, "booking": enriched})


def _load_logo_bytes(logo_url: str) -> bytes | None:
    """Safely loads configured studio logo bytes from local storage, static assets, or Vercel Blob."""
    url = (logo_url or "").strip()
    if not url:
        return None
    max_bytes = config.MAX_LOGO_BYTES
    try:
        if url.startswith("/media/"):
            filename = url[len("/media/") :].split("?", 1)[0]
            path = resolve_local_media_path(filename)
            if path and path.stat().st_size <= max_bytes:
                return path.read_bytes()
            return None
        if url.startswith("/static/images/"):
            rel = url[len("/static/images/") :].split("?", 1)[0]
            base = (Path(__file__).resolve().parent / "static" / "images").resolve()
            target = (base / rel).resolve()
            if target.parent == base and target.is_file() and target.stat().st_size <= max_bytes:
                return target.read_bytes()
            return None
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme == "https" and host.endswith(".blob.vercel-storage.com"):
            req = urllib.request.Request(url, headers={"User-Agent": "DifferentEventPlanner/1.0"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = resp.read(max_bytes + 1)
                if len(data) <= max_bytes:
                    return data
    except Exception:
        return None
    return None


@app.route("/api/admin/bookings/<int:booking_id>/quotation.pdf", methods=["GET"])
@require_admin(require_csrf=False)
def api_admin_booking_quotation_pdf(session_row, booking_id: int):
    with get_db() as db:
        row = db.fetchone("SELECT * FROM bookings WHERE id = ?", (booking_id,))
        if not row:
            return jsonify({"error": "Booking not found."}), 404
        booking = _attach_payments_to_bookings(db, [row])[0]
        settings = _load_settings(db)

    pdf_bytes = build_quotation_pdf(
        brand_name=settings.get("brand_name", "Different Event Planner"),
        currency=settings.get("currency_symbol", "₹"),
        booking=booking,
        contact_email=settings.get("contact_email", ""),
        logo_bytes=_load_logo_bytes(settings.get("logo_url", "")),
    )
    filename = _safe_download_filename(f"quotation-{booking['reference_code']}.pdf", "quotation.pdf")
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.route("/api/admin/bookings/<int:booking_id>/event.ics", methods=["GET"])
@require_admin(require_csrf=False)
def api_admin_booking_ics(session_row, booking_id: int):
    """Exports an .ics calendar file with a 1-day-before VALARM reminder."""
    with get_db() as db:
        b = db.fetchone("SELECT * FROM bookings WHERE id = ?", (booking_id,))
        if not b:
            return jsonify({"error": "Booking not found."}), 404
        settings = _load_settings(db)

    try:
        ev_date = date.fromisoformat(b["event_date"])
    except ValueError:
        ev_date = date.today()
    dt_start = ev_date.strftime("%Y%m%d")
    dt_end = (ev_date + timedelta(days=1)).strftime("%Y%m%d")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    def ics_esc(val: str) -> str:
        s = (val or "").replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
        return s.replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;").replace("\n", "\\n")

    def ics_id_esc(val: str) -> str:
        return re.sub(r"[^A-Za-z0-9.\-_ ]", "", val or "")[:80] or "DEP"

    summary = f"{b['event_type']} - {b['client_name']} ({b['reference_code']})"
    desc_raw = (
        f"Client: {b['client_name']}\n"
        f"Mobile: {b.get('client_phone', '')}\n"
        f"Venue: {b['venue']}\n"
        f"City: {b.get('city', '')}\n"
        f"Notes: {b.get('notes', '')}"
    )
    ics = (
        "BEGIN:VCALENDAR\r\n"
        "VERSION:2.0\r\n"
        f"PRODID:-//{ics_id_esc(settings.get('brand_name', 'Different Event Planner'))}//EN\r\n"
        "BEGIN:VEVENT\r\n"
        f"UID:{ics_id_esc(b['reference_code'])}@differenteventplanner\r\n"
        f"DTSTAMP:{stamp}\r\n"
        f"DTSTART;VALUE=DATE:{dt_start}\r\n"
        f"DTEND;VALUE=DATE:{dt_end}\r\n"
        f"SUMMARY:{ics_esc(summary)}\r\n"
        f"LOCATION:{ics_esc(b['venue'])}\r\n"
        f"DESCRIPTION:{ics_esc(desc_raw)}\r\n"
        "BEGIN:VALARM\r\n"
        "TRIGGER:-P1D\r\n"
        "ACTION:DISPLAY\r\n"
        f"DESCRIPTION:Reminder: {ics_esc(summary)} is tomorrow!\r\n"
        "END:VALARM\r\n"
        "END:VEVENT\r\n"
        "END:VCALENDAR\r\n"
    )
    filename = _safe_download_filename(f"{b['reference_code']}.ics", "event.ics")
    return Response(
        ics.encode("utf-8"),
        mimetype="text/calendar",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.route("/api/admin/bookings/<int:booking_id>/receipt.pdf", methods=["GET"])
@require_admin(require_csrf=False)
def api_admin_booking_receipt_pdf(session_row, booking_id: int):
    with get_db() as db:
        row = db.fetchone("SELECT * FROM bookings WHERE id = ?", (booking_id,))
        if not row:
            return jsonify({"error": "Booking not found."}), 404
        booking = _attach_payments_to_bookings(db, [row])[0]
        settings = _load_settings(db)

    pdf_bytes = build_payment_receipt_pdf(
        brand_name=settings.get("brand_name", "Different Event Planner"),
        currency=settings.get("currency_symbol", "₹"),
        booking=booking,
        contact_email=settings.get("contact_email", ""),
        logo_bytes=_load_logo_bytes(settings.get("logo_url", "")),
    )
    filename = _safe_download_filename(f"payment-receipt-{booking['reference_code']}.pdf", "payment-receipt.pdf")
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.route("/api/admin/backup", methods=["GET"])
@require_admin(require_csrf=False)
def api_admin_backup(session_row):
    """Exports a full ZIP backup: bookings JSON, site content JSON, photos, videos, documents."""
    with get_db() as db:
        raw_bookings = db.fetchall("SELECT * FROM bookings ORDER BY id ASC")
        bookings = _attach_payments_to_bookings(db, raw_bookings)
        events = [_serialize_event(r) for r in db.fetchall("SELECT * FROM events ORDER BY sort_order ASC, id ASC")]
        gallery = [_serialize_gallery_item(r) for r in db.fetchall("SELECT * FROM gallery_items ORDER BY sort_order ASC, id DESC")]
        reviews = [_serialize_review(r) for r in db.fetchall("SELECT * FROM reviews ORDER BY sort_order ASC, id DESC")]
        settings = _load_settings(db)
        log_audit(db, session_row["owner_id"], "backup_exported", f"{len(bookings)} bookings zipped", get_client_ip(request))

    buf = io.BytesIO()
    photo_exts = (".jpg", ".jpeg", ".png", ".webp", ".gif")
    video_exts = (".mp4", ".webm", ".mov")
    included_photos: list[str] = []
    included_videos: list[str] = []

    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("bookings.json", json.dumps(bookings, indent=2, ensure_ascii=False))
        zf.writestr(
            "site_content.json",
            json.dumps({"settings": settings, "events": events, "gallery": gallery, "reviews": reviews}, indent=2, ensure_ascii=False),
        )
        zf.writestr("documents/terms_and_conditions.txt", settings.get("terms_content", ""))
        zf.writestr("documents/cancellation_policy.txt", settings.get("cancellation_content", ""))

        # Include local uploaded photos & videos (guard against symlinks escaping UPLOAD_DIR)
        if config.UPLOAD_DIR.is_dir():
            upload_root = config.UPLOAD_DIR.resolve()
            for fp in sorted(config.UPLOAD_DIR.iterdir()):
                if fp.is_symlink() or not fp.is_file():
                    continue
                if fp.resolve().parent != upload_root:
                    continue
                lower = fp.name.lower()
                if lower.endswith(photo_exts):
                    arc = f"photos/{fp.name}"
                    zf.write(fp, arcname=arc)
                    included_photos.append(arc)
                elif lower.endswith(video_exts):
                    arc = f"videos/{fp.name}"
                    zf.write(fp, arcname=arc)
                    included_videos.append(arc)

        # Also include static images referenced by events/gallery
        static_img_dir = config.BASE_DIR / "static" / "images"
        if static_img_dir.is_dir():
            static_root = static_img_dir.resolve()
            for fp in sorted(static_img_dir.iterdir()):
                if fp.is_symlink() or not fp.is_file():
                    continue
                if fp.resolve().parent != static_root:
                    continue
                if fp.name.lower().endswith(photo_exts):
                    arc = f"photos/default_{fp.name}"
                    zf.write(fp, arcname=arc)
                    included_photos.append(arc)

        manifest = {
            "exported_at": utc_now_iso(),
            "brand": settings.get("brand_name", "Different Event Planner"),
            "bookings_count": len(bookings),
            "events_count": len(events),
            "gallery_count": len(gallery),
            "reviews_count": len(reviews),
            "photos_included": len(included_photos),
            "videos_included": len(included_videos),
            "documents_included": ["documents/terms_and_conditions.txt", "documents/cancellation_policy.txt"],
        }
        zf.writestr("documents/manifest.json", json.dumps(manifest, indent=2))

    buf.seek(0)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    return Response(
        buf.getvalue(),
        mimetype="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="different-event-planner-backup-{stamp}.zip"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.route("/api/admin/upload", methods=["POST"])
@require_admin(require_csrf=True)
def api_admin_upload(session_row):
    """Secure file upload endpoint with magic-byte, extension, and size validation."""
    kind = clean_text(request.form.get("kind"), 20).lower() or "image"
    if kind not in ("logo", "image", "video", "any"):
        kind = "image"

    if "file" not in request.files:
        return jsonify({"error": "No file attached."}), 400
    uploaded = request.files["file"]
    if not uploaded or not uploaded.filename:
        return jsonify({"error": "Please select a file to upload."}), 400

    max_read = config.MAX_LOGO_BYTES if kind == "logo" else max(config.MAX_IMAGE_BYTES, config.MAX_VIDEO_BYTES)
    raw_bytes = uploaded.read(max_read + 1)
    try:
        ext, content_type = detect_and_validate_media(uploaded.filename, raw_bytes, kind=kind)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    folder = "logo" if kind == "logo" else ("events" if request.form.get("folder") == "events" else "gallery")
    try:
        public_url, backend = save_uploaded_media(raw_bytes, ext, content_type, folder=folder)
    except Exception:
        return jsonify({"error": "Could not store uploaded media. Please try again."}), 502

    media_type = "video" if ext in config.ALLOWED_VIDEO_EXTS else "image"
    with get_db() as db:
        log_audit(
            db,
            session_row["owner_id"],
            "media_uploaded",
            f"{kind} ({len(raw_bytes)} bytes) -> {backend}",
            get_client_ip(request),
        )
    return jsonify(
        {
            "ok": True,
            "url": public_url,
            "media_type": media_type,
            "size_bytes": len(raw_bytes),
            "storage": backend,
        }
    ), 201


def _extract_event_photos_input(data: dict, fallback_cover: str = "") -> tuple[list[str], str]:
    raw_photos = data.get("photos")
    photos: list[str] = []
    if isinstance(raw_photos, list):
        if len(raw_photos) > config.MAX_EVENT_PHOTOS:
            raise ValueError(f"Maximum {config.MAX_EVENT_PHOTOS} photos allowed per event.")
        for p in raw_photos:
            u = clean_text(p, 500)
            if u and not is_safe_url(u):
                raise ValueError("All photo URLs must start with https://, http://, /static/, or /media/.")
            if u and u not in photos:
                photos.append(u)
    elif fallback_cover:
        photos.append(fallback_cover)

    if len(photos) > config.MAX_EVENT_PHOTOS:
        raise ValueError(f"Maximum {config.MAX_EVENT_PHOTOS} photos allowed per event.")
    cover = photos[0] if photos else fallback_cover
    return photos, cover


@app.route("/api/admin/events", methods=["POST"])
@require_admin(require_csrf=True)
def api_admin_create_event(session_row):
    data = _get_json_body()
    title = clean_text(data.get("title"), 120)
    category = clean_text(data.get("category"), 60) or "Signature"
    short_summary = clean_text(data.get("short_summary"), 240)
    description = clean_text(data.get("description"), 2000)
    capacity = clean_text(data.get("capacity"), 80)
    deliverables = clean_text(data.get("deliverables"), 600)
    cover_url = clean_text(data.get("cover_url"), 500)
    video_url = clean_text(data.get("video_url"), 500)
    is_owner_event = 0 if data.get("is_owner_event") is False else 1
    is_featured = 1 if data.get("is_featured") else 0
    is_published = 0 if data.get("is_published") is False else 1

    if len(title) < 2:
        return jsonify({"error": "Event title is required."}), 400
    if not is_safe_url(cover_url) or not is_safe_url(video_url):
        return jsonify({"error": "Media URLs must start with https://, http://, /static/, or /media/."}), 400
    try:
        photos, final_cover = _extract_event_photos_input(data, cover_url)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    try:
        starting_price = _parse_finite_float(data.get("starting_price") or 0, min_val=0.0, max_val=_MAX_MONEY_VALUE)
    except (TypeError, ValueError):
        return jsonify({"error": "Starting price must be a valid finite number."}), 400
    try:
        sort_order = int(data.get("sort_order") or 0)
    except (TypeError, ValueError):
        sort_order = 0

    now = utc_now_iso()
    with get_db() as db:
        new_id = db.insert_returning_id(
            """
            INSERT INTO events (
                slug, title, category, short_summary, description,
                starting_price, capacity, deliverables, cover_url, photos_json, video_url,
                is_owner_event, is_featured, is_published, sort_order, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                slugify(title), title, category, short_summary, description,
                starting_price, capacity, deliverables, final_cover, json.dumps(photos), video_url,
                is_owner_event, is_featured, is_published, sort_order, now, now,
            ),
        )
        log_audit(db, session_row["owner_id"], "event_created", title, get_client_ip(request))
        row = db.fetchone("SELECT * FROM events WHERE id = ?", (new_id,))
    return jsonify({"ok": True, "event": _serialize_event(row)}), 201


@app.route("/api/admin/events/<int:event_id>", methods=["PUT"])
@require_admin(require_csrf=True)
def api_admin_update_event(session_row, event_id: int):
    data = _get_json_body()
    title = clean_text(data.get("title"), 120)
    category = clean_text(data.get("category"), 60) or "Signature"
    short_summary = clean_text(data.get("short_summary"), 240)
    description = clean_text(data.get("description"), 2000)
    capacity = clean_text(data.get("capacity"), 80)
    deliverables = clean_text(data.get("deliverables"), 600)
    cover_url = clean_text(data.get("cover_url"), 500)
    video_url = clean_text(data.get("video_url"), 500)
    is_owner_event = 0 if data.get("is_owner_event") is False else 1
    is_featured = 1 if data.get("is_featured") else 0
    is_published = 0 if data.get("is_published") is False else 1

    if len(title) < 2:
        return jsonify({"error": "Event title is required."}), 400
    if not is_safe_url(cover_url) or not is_safe_url(video_url):
        return jsonify({"error": "Invalid media URL protocol."}), 400
    try:
        photos, final_cover = _extract_event_photos_input(data, cover_url)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    try:
        starting_price = _parse_finite_float(data.get("starting_price") or 0, min_val=0.0, max_val=_MAX_MONEY_VALUE)
    except (TypeError, ValueError):
        return jsonify({"error": "Starting price must be a valid finite number."}), 400
    try:
        sort_order = int(data.get("sort_order") or 0)
    except (TypeError, ValueError):
        sort_order = 0

    with get_db() as db:
        existing = db.fetchone("SELECT id FROM events WHERE id = ?", (event_id,))
        if not existing:
            return jsonify({"error": "Event not found."}), 404
        db.execute(
            """
            UPDATE events
            SET slug = ?, title = ?, category = ?, short_summary = ?, description = ?,
                starting_price = ?, capacity = ?, deliverables = ?, cover_url = ?, photos_json = ?, video_url = ?,
                is_owner_event = ?, is_featured = ?, is_published = ?, sort_order = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                slugify(title), title, category, short_summary, description,
                starting_price, capacity, deliverables, final_cover, json.dumps(photos), video_url,
                is_owner_event, is_featured, is_published, sort_order, utc_now_iso(), event_id,
            ),
        )
        log_audit(db, session_row["owner_id"], "event_updated", title, get_client_ip(request))
        row = db.fetchone("SELECT * FROM events WHERE id = ?", (event_id,))
    return jsonify({"ok": True, "event": _serialize_event(row)})


@app.route("/api/admin/events/<int:event_id>", methods=["DELETE"])
@require_admin(require_csrf=True)
def api_admin_delete_event(session_row, event_id: int):
    with get_db() as db:
        existing = db.fetchone("SELECT title FROM events WHERE id = ?", (event_id,))
        if not existing:
            return jsonify({"error": "Event not found."}), 404
        db.execute("DELETE FROM events WHERE id = ?", (event_id,))
        log_audit(db, session_row["owner_id"], "event_deleted", existing["title"], get_client_ip(request))
    return jsonify({"ok": True})


@app.route("/api/admin/gallery", methods=["POST"])
@require_admin(require_csrf=True)
def api_admin_create_gallery(session_row):
    data = _get_json_body()
    title = clean_text(data.get("title"), 120)
    category = clean_text(data.get("category"), 60) or "Weddings"
    media_type = clean_text(data.get("media_type"), 20).lower() or "image"
    media_url = clean_text(data.get("media_url"), 500)
    thumbnail_url = clean_text(data.get("thumbnail_url"), 500)
    caption = clean_text(data.get("caption"), 400)
    event_tag = clean_text(data.get("event_tag"), 80)
    is_featured = 1 if data.get("is_featured") else 0

    if len(title) < 2:
        return jsonify({"error": "Title is required."}), 400
    if media_type not in VALID_MEDIA_TYPES:
        media_type = "image"
    if not media_url or not is_safe_url(media_url):
        return jsonify({"error": "A valid media URL (https://, http://, /static/, or /media/) is required."}), 400
    if thumbnail_url and not is_safe_url(thumbnail_url):
        return jsonify({"error": "Invalid thumbnail URL."}), 400

    embed_url = safe_embed_video_url(media_url)
    if embed_url:
        media_type = "embed"

    try:
        sort_order = int(data.get("sort_order") or 0)
    except (TypeError, ValueError):
        sort_order = 0

    now = utc_now_iso()
    with get_db() as db:
        new_id = db.insert_returning_id(
            """
            INSERT INTO gallery_items (
                title, category, media_type, media_url, thumbnail_url,
                caption, event_tag, is_featured, sort_order, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                title, category, media_type, media_url, thumbnail_url or (media_url if media_type == "image" else ""),
                caption, event_tag, is_featured, sort_order, now, now,
            ),
        )
        log_audit(db, session_row["owner_id"], "gallery_added", f"{media_type}: {title}", get_client_ip(request))
        row = db.fetchone("SELECT * FROM gallery_items WHERE id = ?", (new_id,))
    return jsonify({"ok": True, "item": _serialize_gallery_item(row)}), 201


@app.route("/api/admin/gallery/<int:item_id>", methods=["PUT"])
@require_admin(require_csrf=True)
def api_admin_update_gallery(session_row, item_id: int):
    data = _get_json_body()
    title = clean_text(data.get("title"), 120)
    category = clean_text(data.get("category"), 60) or "Weddings"
    media_type = clean_text(data.get("media_type"), 20).lower() or "image"
    media_url = clean_text(data.get("media_url"), 500)
    thumbnail_url = clean_text(data.get("thumbnail_url"), 500)
    caption = clean_text(data.get("caption"), 400)
    event_tag = clean_text(data.get("event_tag"), 80)
    is_featured = 1 if data.get("is_featured") else 0

    if len(title) < 2:
        return jsonify({"error": "Title is required."}), 400
    if not media_url or not is_safe_url(media_url) or (thumbnail_url and not is_safe_url(thumbnail_url)):
        return jsonify({"error": "Invalid media URL."}), 400
    if safe_embed_video_url(media_url):
        media_type = "embed"
    elif media_type not in VALID_MEDIA_TYPES:
        media_type = "image"

    try:
        sort_order = int(data.get("sort_order") or 0)
    except (TypeError, ValueError):
        sort_order = 0

    with get_db() as db:
        if not db.fetchone("SELECT id FROM gallery_items WHERE id = ?", (item_id,)):
            return jsonify({"error": "Gallery item not found."}), 404
        db.execute(
            """
            UPDATE gallery_items
            SET title = ?, category = ?, media_type = ?, media_url = ?, thumbnail_url = ?,
                caption = ?, event_tag = ?, is_featured = ?, sort_order = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                title, category, media_type, media_url, thumbnail_url,
                caption, event_tag, is_featured, sort_order, utc_now_iso(), item_id,
            ),
        )
        log_audit(db, session_row["owner_id"], "gallery_updated", title, get_client_ip(request))
        row = db.fetchone("SELECT * FROM gallery_items WHERE id = ?", (item_id,))
    return jsonify({"ok": True, "item": _serialize_gallery_item(row)})


@app.route("/api/admin/gallery/<int:item_id>", methods=["DELETE"])
@require_admin(require_csrf=True)
def api_admin_delete_gallery(session_row, item_id: int):
    with get_db() as db:
        existing = db.fetchone("SELECT title FROM gallery_items WHERE id = ?", (item_id,))
        if not existing:
            return jsonify({"error": "Gallery item not found."}), 404
        db.execute("DELETE FROM gallery_items WHERE id = ?", (item_id,))
        log_audit(db, session_row["owner_id"], "gallery_deleted", existing["title"], get_client_ip(request))
    return jsonify({"ok": True})


@app.route("/api/admin/reviews", methods=["POST"])
@require_admin(require_csrf=True)
def api_admin_create_review(session_row):
    data = _get_json_body()
    author = clean_text(data.get("author_name"), 120)
    event_type = clean_text(data.get("event_type"), 80)
    location = clean_text(data.get("event_location"), 80)
    quote = clean_text(data.get("quote"), 1000)
    source = clean_text(data.get("source"), 80) or "Google Review"
    review_date = clean_text(data.get("review_date"), 24)
    is_published = 0 if data.get("is_published") is False else 1
    try:
        rating = max(1, min(5, int(data.get("rating") or 5)))
    except (TypeError, ValueError):
        rating = 5

    if len(author) < 2 or len(quote) < 6:
        return jsonify({"error": "Author name and review quote are required."}), 400

    now = utc_now_iso()
    with get_db() as db:
        new_id = db.insert_returning_id(
            """
            INSERT INTO reviews (
                author_name, event_type, event_location, rating, quote,
                source, review_date, is_published, sort_order, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
            """,
            (author, event_type, location, rating, quote, source, review_date, is_published, now, now),
        )
        log_audit(db, session_row["owner_id"], "review_added", author, get_client_ip(request))
        row = db.fetchone("SELECT * FROM reviews WHERE id = ?", (new_id,))
    return jsonify({"ok": True, "review": _serialize_review(row)}), 201


@app.route("/api/admin/reviews/<int:review_id>", methods=["PUT"])
@require_admin(require_csrf=True)
def api_admin_update_review(session_row, review_id: int):
    data = _get_json_body()
    author = clean_text(data.get("author_name"), 120)
    event_type = clean_text(data.get("event_type"), 80)
    location = clean_text(data.get("event_location"), 80)
    quote = clean_text(data.get("quote"), 1000)
    source = clean_text(data.get("source"), 80) or "Google Review"
    review_date = clean_text(data.get("review_date"), 24)
    is_published = 0 if data.get("is_published") is False else 1
    try:
        rating = max(1, min(5, int(data.get("rating") or 5)))
    except (TypeError, ValueError):
        rating = 5

    if len(author) < 2 or len(quote) < 6:
        return jsonify({"error": "Author name and review quote are required."}), 400

    with get_db() as db:
        if not db.fetchone("SELECT id FROM reviews WHERE id = ?", (review_id,)):
            return jsonify({"error": "Review not found."}), 404
        db.execute(
            """
            UPDATE reviews
            SET author_name = ?, event_type = ?, event_location = ?, rating = ?, quote = ?,
                source = ?, review_date = ?, is_published = ?, updated_at = ?
            WHERE id = ?
            """,
            (author, event_type, location, rating, quote, source, review_date, is_published, utc_now_iso(), review_id),
        )
        log_audit(db, session_row["owner_id"], "review_updated", author, get_client_ip(request))
        row = db.fetchone("SELECT * FROM reviews WHERE id = ?", (review_id,))
    return jsonify({"ok": True, "review": _serialize_review(row)})


@app.route("/api/admin/reviews/<int:review_id>", methods=["DELETE"])
@require_admin(require_csrf=True)
def api_admin_delete_review(session_row, review_id: int):
    with get_db() as db:
        existing = db.fetchone("SELECT author_name FROM reviews WHERE id = ?", (review_id,))
        if not existing:
            return jsonify({"error": "Review not found."}), 404
        db.execute("DELETE FROM reviews WHERE id = ?", (review_id,))
        log_audit(db, session_row["owner_id"], "review_deleted", existing["author_name"], get_client_ip(request))
    return jsonify({"ok": True})


@app.route("/api/admin/settings", methods=["PUT"])
@require_admin(require_csrf=True)
def api_admin_update_settings(session_row):
    data = _get_json_body()
    now = utc_now_iso()
    updated_keys = []

    with get_db() as db:
        for key, raw_val in data.items():
            if key not in PUBLIC_SETTING_KEYS:
                continue
            max_len = SETTING_MAX_LENGTHS.get(key, 1000)
            val = clean_text(raw_val, max_len)
            if key in ("facebook_url", "snapchat_url", "linkedin_url") and val:
                try:
                    val = normalize_https_url(val)
                except ValueError as exc:
                    return jsonify({"error": str(exc)}), 400
            elif key in EDITABLE_URL_KEYS and val and not is_safe_url(val):
                return jsonify({"error": f"Invalid URL provided for {key.replace('_', ' ')}."}), 400
            existing = db.fetchone("SELECT key FROM site_settings WHERE key = ?", (key,))
            if existing:
                db.execute("UPDATE site_settings SET value = ?, updated_at = ? WHERE key = ?", (val, now, key))
            else:
                db.execute("INSERT INTO site_settings (key, value, updated_at) VALUES (?, ?, ?)", (key, val, now))
            updated_keys.append(key)
        if updated_keys:
            log_audit(db, session_row["owner_id"], "settings_updated", f"Keys: {', '.join(updated_keys[:12])}", get_client_ip(request))
        settings = _load_settings(db)
    return jsonify({"ok": True, "settings": settings})


@app.route("/api/admin/account", methods=["PUT"])
@require_admin(require_csrf=True)
def api_admin_update_account(session_row):
    data = _get_json_body()
    current_pw = str(data.get("current_password") or "")
    new_owner_id = clean_text(data.get("owner_id"), 48)
    new_email = clean_text(data.get("email"), 160).lower()
    new_pw = str(data.get("new_password") or "")
    ip = get_client_ip(request)
    pw_bucket = f"pw_confirm:{session_row['owner_id'].lower()}"

    with get_db() as db:
        allowed, wait = check_rate_limit(db, pw_bucket)
        if not allowed:
            resp = jsonify({"error": f"Too many failed password checks. Try again in {max(1, (wait + 59) // 60)} minute(s)."})
            resp.status_code = 429
            resp.headers["Retry-After"] = str(wait)
            return resp

        owner = db.fetchone("SELECT * FROM owner_account LIMIT 1")
        if not owner or not verify_password(owner["password_hash"], current_pw):
            record_rate_attempt(db, pw_bucket, config.LOGIN_MAX_ATTEMPTS, config.LOGIN_WINDOW_MINUTES, config.LOGIN_LOCKOUT_MINUTES)
            log_audit(db, session_row["owner_id"], "account_update_failed", "Incorrect current password", ip)
            return jsonify({"error": "Current password is incorrect."}), 401

        target_id = new_owner_id or owner["owner_id"]
        target_email = new_email or owner["email"]
        if not OWNER_ID_RE.match(target_id):
            return jsonify({"error": "Invalid Owner ID format."}), 400
        if not EMAIL_RE.match(target_email):
            return jsonify({"error": "Invalid email format."}), 400

        pw_hash = owner["password_hash"]
        if new_pw:
            pw_err = validate_password_strength(new_pw)
            if pw_err:
                return jsonify({"error": pw_err}), 400
            pw_hash = hash_password(new_pw)

        reset_rate_limit(db, pw_bucket)
        db.execute(
            "UPDATE owner_account SET owner_id = ?, email = ?, password_hash = ?, updated_at = ? WHERE id = ?",
            (target_id, target_email, pw_hash, utc_now_iso(), owner["id"]),
        )
        # Invalidate outstanding password reset tokens & rotate sessions on security change
        db.execute("DELETE FROM password_reset_tokens WHERE owner_id IN (?, ?)", (owner["owner_id"], target_id))
        revoke_all_sessions(db, owner["owner_id"])
        raw_session, csrf_token = create_admin_session(db, target_id, ip, request.headers.get("User-Agent", ""))
        log_audit(db, target_id, "account_updated", "Owner profile/credentials updated", ip)

    resp = make_response(
        jsonify({"ok": True, "owner_id": target_id, "email": target_email, "csrf_token": csrf_token})
    )
    return _set_session_cookies(resp, raw_session, csrf_token)


@app.route("/api/admin/recovery-codes/regenerate", methods=["POST"])
@require_admin(require_csrf=True)
def api_admin_regenerate_codes(session_row):
    data = _get_json_body()
    current_pw = str(data.get("current_password") or "")
    ip = get_client_ip(request)
    pw_bucket = f"pw_confirm:{session_row['owner_id'].lower()}"
    with get_db() as db:
        allowed, wait = check_rate_limit(db, pw_bucket)
        if not allowed:
            resp = jsonify({"error": f"Too many failed password checks. Try again in {max(1, (wait + 59) // 60)} minute(s)."})
            resp.status_code = 429
            resp.headers["Retry-After"] = str(wait)
            return resp

        owner = db.fetchone("SELECT * FROM owner_account LIMIT 1")
        if not owner or not verify_password(owner["password_hash"], current_pw):
            record_rate_attempt(db, pw_bucket, config.LOGIN_MAX_ATTEMPTS, config.LOGIN_WINDOW_MINUTES, config.LOGIN_LOCKOUT_MINUTES)
            log_audit(db, session_row["owner_id"], "recovery_regen_failed", "Incorrect current password", ip)
            return jsonify({"error": "Current password is required to regenerate recovery codes."}), 401
        reset_rate_limit(db, pw_bucket)
        plain_codes, hashed_codes = generate_recovery_codes(6)
        db.execute(
            "UPDATE owner_account SET recovery_codes_json = ?, updated_at = ? WHERE id = ?",
            (json.dumps(hashed_codes), utc_now_iso(), owner["id"]),
        )
        log_audit(db, owner["owner_id"], "recovery_codes_regenerated", "6 new one-time codes issued", ip)
    return jsonify({"ok": True, "recovery_codes": plain_codes})


# Database initialization runs lazily via get_db() / page handlers so a transient
# DB error never crashes module import (FUNCTION_INVOCATION_FAILED) for static routes.


if __name__ == "__main__":
    import os

    debug_mode = (not config.IS_PRODUCTION) and (os.environ.get("FLASK_DEBUG", "0") == "1")
    app.run(host="127.0.0.1", port=5000, debug=debug_mode)
