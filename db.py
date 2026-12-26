import json
import re
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urlparse

import config

_init_lock = threading.Lock()
_initialized = False

USING_POSTGRES = bool(config.DATABASE_URL and config.DATABASE_URL.startswith(("postgres://", "postgresql://")))


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_pg_url(url: str) -> str:
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if "sslmode=" not in url and host not in ("localhost", "127.0.0.1", "::1"):
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}sslmode=require"
    return url


def _convert_placeholders(sql: str) -> str:
    if USING_POSTGRES:
        return sql.replace("?", "%s")
    return sql


class DBConn:
    """Thin dual-backend wrapper around sqlite3 and psycopg2."""

    def __init__(self) -> None:
        self.is_pg = USING_POSTGRES
        if self.is_pg:
            import psycopg2  # Lazy import so local SQLite needs zero extra deps
            import psycopg2.extras

            self._pg_extras = psycopg2.extras
            self.raw = psycopg2.connect(_normalize_pg_url(config.DATABASE_URL), connect_timeout=10)
            self.raw.autocommit = False
        else:
            config.DATA_DIR.mkdir(parents=True, exist_ok=True)
            self.raw = sqlite3.connect(str(config.SQLITE_PATH), timeout=15)
            self.raw.row_factory = sqlite3.Row
            self.raw.execute("PRAGMA foreign_keys = ON")
            self.raw.execute("PRAGMA journal_mode = WAL")

    def execute(self, sql: str, params: tuple = ()) -> Any:
        q = _convert_placeholders(sql)
        cur = self.raw.cursor(cursor_factory=self._pg_extras.RealDictCursor) if self.is_pg else self.raw.cursor()
        if params:
           cur.execute(q, params)
        else:
           cur.execute(q)
        return cur

    def fetchone(self, sql: str, params: tuple = ()) -> Optional[dict]:
        cur = self.execute(sql, params)
        row = cur.fetchone()
        cur.close()
        return dict(row) if row is not None else None

    def fetchall(self, sql: str, params: tuple = ()) -> list[dict]:
        cur = self.execute(sql, params)
        rows = cur.fetchall()
        cur.close()
        return [dict(r) for r in rows]

    def insert_returning_id(self, sql: str, params: tuple = ()) -> int:
        if self.is_pg:
            q = _convert_placeholders(sql.rstrip().rstrip(";")) + " RETURNING id"
            cur = self.raw.cursor()
            cur.execute(q, params)
            new_id = cur.fetchone()[0]
            cur.close()
            return int(new_id)
        cur = self.raw.cursor()
        cur.execute(sql, params)
        new_id = cur.lastrowid
        cur.close()
        return int(new_id)

    def commit(self) -> None:
        self.raw.commit()

    def rollback(self) -> None:
        self.raw.rollback()

    def close(self) -> None:
        try:
            self.raw.close()
        except Exception:
            pass

    def __enter__(self) -> "DBConn":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if exc_type is not None:
            self.rollback()
        else:
            self.commit()
        self.close()


def get_db() -> DBConn:
    ensure_initialized()
    return DBConn()


def _schema_statements(is_pg: bool) -> list[str]:
    pk = "SERIAL PRIMARY KEY" if is_pg else "INTEGER PRIMARY KEY AUTOINCREMENT"
    return [
        f"""
        CREATE TABLE IF NOT EXISTS owner_account (
            id {pk},
            owner_id TEXT UNIQUE NOT NULL,
            email TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            recovery_codes_json TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS admin_sessions (
            id {pk},
            token_hash TEXT UNIQUE NOT NULL,
            owner_id TEXT NOT NULL,
            csrf_token TEXT NOT NULL,
            ip_address TEXT,
            user_agent TEXT,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS password_reset_tokens (
            id {pk},
            token_hash TEXT UNIQUE NOT NULL,
            owner_id TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            used_at TEXT,
            created_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS rate_limits (
            id {pk},
            bucket_key TEXT UNIQUE NOT NULL,
            attempt_count INTEGER NOT NULL DEFAULT 0,
            window_start TEXT NOT NULL,
            locked_until TEXT
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS audit_logs (
            id {pk},
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            detail TEXT,
            ip_address TEXT,
            created_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS site_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS events (
            id {pk},
            slug TEXT NOT NULL,
            title TEXT NOT NULL,
            category TEXT NOT NULL,
            short_summary TEXT NOT NULL,
            description TEXT NOT NULL,
            starting_price REAL NOT NULL DEFAULT 0,
            capacity TEXT NOT NULL DEFAULT '',
            deliverables TEXT NOT NULL DEFAULT '',
            cover_url TEXT NOT NULL DEFAULT '',
            photos_json TEXT NOT NULL DEFAULT '[]',
            video_url TEXT NOT NULL DEFAULT '',
            is_owner_event INTEGER NOT NULL DEFAULT 1,
            is_featured INTEGER NOT NULL DEFAULT 0,
            is_published INTEGER NOT NULL DEFAULT 1,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS gallery_items (
            id {pk},
            title TEXT NOT NULL,
            category TEXT NOT NULL,
            media_type TEXT NOT NULL DEFAULT 'image',
            media_url TEXT NOT NULL,
            thumbnail_url TEXT NOT NULL DEFAULT '',
            caption TEXT NOT NULL DEFAULT '',
            event_tag TEXT NOT NULL DEFAULT '',
            is_featured INTEGER NOT NULL DEFAULT 0,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS reviews (
            id {pk},
            author_name TEXT NOT NULL,
            event_type TEXT NOT NULL DEFAULT '',
            event_location TEXT NOT NULL DEFAULT '',
            rating INTEGER NOT NULL DEFAULT 5,
            quote TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'Client Note',
            review_date TEXT NOT NULL DEFAULT '',
            is_published INTEGER NOT NULL DEFAULT 1,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS bookings (
            id {pk},
            reference_code TEXT UNIQUE NOT NULL,
            client_name TEXT NOT NULL,
            client_email TEXT NOT NULL DEFAULT '',
            client_phone TEXT NOT NULL DEFAULT '',
            phone_verified INTEGER NOT NULL DEFAULT 0,
            email_verified INTEGER NOT NULL DEFAULT 0,
            city TEXT NOT NULL DEFAULT '',
            event_type TEXT NOT NULL,
            event_date TEXT NOT NULL,
            extra_dates TEXT NOT NULL DEFAULT '',
            venue TEXT NOT NULL,
            budget TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            reference_photo_url TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            total_amount REAL NOT NULL DEFAULT 0,
            quotation_items_json TEXT NOT NULL DEFAULT '[]',
            internal_notes TEXT NOT NULL DEFAULT '',
            ip_address TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS email_otps (
            id {pk},
            email TEXT NOT NULL,
            otp_hash TEXT NOT NULL,
            verification_token_hash TEXT,
            verified INTEGER NOT NULL DEFAULT 0,
            attempts INTEGER NOT NULL DEFAULT 0,
            expires_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS booking_payments (
            id {pk},
            booking_id INTEGER NOT NULL,
            amount REAL NOT NULL,
            payment_date TEXT NOT NULL,
            method TEXT NOT NULL,
            reference TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (booking_id) REFERENCES bookings(id) ON DELETE CASCADE
        )
        """,
    ]


DEFAULT_SETTINGS = {
    "brand_name": "Different Event Planner",
    "brand_monogram": "DE",
    "brand_tagline": "We create, you celebrate",
    "logo_url": "",
    "hero_eyebrow": "Est. 2018 · Destination & Private Commissions",
    "hero_title": "Celebrations composed like living architecture.",
    "hero_subtitle": (
        "We design, produce, and direct intimate destination weddings, black-tie galas, "
        "and heritage soirées with quiet luxury, sculptural florals, and effortless precision."
    ),
    "hero_image_url": "/static/images/hero-gala.jpg",
    "hero_cta_label": "Reserve Your Date",
    "about_eyebrow": "The Atelier Philosophy",
    "about_title": "Fewer events each season. Deeper craft in every frame.",
    "about_body": (
        "We accept only twelve signature commissions each year so every celebration receives "
        "our founders' direct creative direction — from spatial lighting blueprints and custom "
        "linen palettes to seamless hospitality choreography for guests travelling from across the world."
    ),
    "currency_symbol": "₹",
    "stat_one_value": "12",
    "stat_one_label": "Commissions accepted per year",
    "stat_two_value": "90+",
    "stat_two_label": "Curated celebrations delivered",
    "stat_three_value": "14",
    "stat_three_label": "Heritage & coastal destinations",
    "google_review_url": "https://g.page/r/replace-with-your-google-review-link/review",
    "google_reviews_heading": "Words shared on Google",
    "google_reviews_note": (
        "Hosted a celebration with us? Your honest perspective helps future families "
        "and brands discover our studio directly on Google."
    ),
    # Owner business phone stored internally (NOT shown in client footer)
    "contact_phone": "+91 91571 93357",
    "contact_email": "OWNER_EMAIL",
    "contact_whatsapp": "https://wa.me/919157193357",
    "contact_address": "By Private Appointment",
    "contact_hours": "By Private Appointment · Tue – Sun, 11:00 – 19:00 IST",
    "contact_instagram": "https://instagram.com/different__event",
    "facebook_url": "",
    "snapchat_url": "",
    "linkedin_url": "",
    "google_meet_url": "https://calendar.google.com/",
    "about_page_title": "Crafting Spaces That Feel Effortless",
    "about_page_body": (
        "Different Event Planner was founded with one simple belief: every celebration deserves "
        "thoughtful architecture, calm execution, and deeply personal details.\n\n"
        "From intimate surprise room transformations and sacred wedding choris to large-scale corporate galas, "
        "our team handles concept design, floral styling, lighting, and seamless hospitality end-to-end.\n\n"
        "We create, you celebrate — leaving you and your family free to enjoy every moment."
    ),
    "footer_tagline": "We create, you celebrate.",
    "terms_content": (
        "1. Scope of Commission\n"
        "Different Event Planner provides bespoke event planning, creative direction, spatial design, "
        "vendor curation, and on-site production management as specified in each individual commission proposal.\n\n"
        "2. Booking Confirmation & Retainer\n"
        "Dates are reserved exclusively upon written confirmation from our studio and receipt of the agreed "
        "retainer deposit. An inquiry submitted through this website does not automatically block a date.\n\n"
        "3. Pricing & Third-Party Vendors\n"
        "Estimated investments listed on this site serve as starting guides. Final quotations reflect guest count, "
        "venue logistics, seasonal floral sourcing, production engineering, and applicable taxes.\n\n"
        "4. Creative Changes & Approvals\n"
        "Design mood boards, floor plans, and vendor contracts are reviewed jointly with the client. "
        "Material changes requested within 30 days of the event date are subject to vendor availability and revised pricing.\n\n"
        "5. Media & Portfolio Rights\n"
        "Unless requested otherwise in writing prior to the event, we reserve the right to showcase non-confidential "
        "design photography and floral/scenography details in our editorial portfolio.\n\n"
        "6. Force Majeure\n"
        "Neither party shall be held liable for delays or inability to perform caused by events beyond reasonable control, "
        "including severe weather alerts, government restrictions, or natural disasters. We work closely with clients to "
        "reschedule dates subject to venue and vendor availability."
    ),
    "cancellation_content": (
        "1. Client-Requested Cancellation\n"
        "All cancellation or postponement requests must be submitted in writing using the studio contact details listed in our footer.\n\n"
        "2. Retainer & Refund Schedule\n"
        "• 90+ days prior to event date: The booking retainer is non-refundable, as dates are held exclusively; however, up to 50% may be credited toward a rescheduled date within 12 months.\n"
        "• 45 to 89 days prior to event date: 50% of the total contracted studio fee remains payable; committed third-party vendor deposits follow individual vendor policies.\n"
        "• Less than 45 days prior to event date: 100% of contracted production and studio fees apply due to locked vendor allocations and crew schedules.\n\n"
        "3. Date Postponement\n"
        "One complimentary date transfer is offered when requested at least 90 days in advance, subject to studio availability. "
        "Additional transfers or peak-season shifts may incur revised pricing.\n\n"
        "4. Vendor-Specific Terms\n"
        "Venues, hospitality blocks, entertainment artists, and custom fabrication studios maintain independent cancellation terms "
        "that are passed through transparently during contracting.\n\n"
        "5. Studio Cancellation\n"
        "In the rare event that Different Event Planner must cancel due to unforeseen emergency, all studio fees paid to date will be refunded "
        "in full and we will assist in transitioning plans to a vetted partner producer."
    ),
}

DEFAULT_EVENTS = [
    # --- 12 Owner Signature Events ---
    {
        "slug": "surprise-room-decor",
        "title": "Surprise Room Decor",
        "category": "Private",
        "short_summary": "Intimate candlelit room transformations for proposals, birthdays, and anniversaries.",
        "description": "Private suite styling layered with fresh ivory blooms, warm fairy drapes, beeswax candles, balloons, and custom memory keepsakes crafted before your big reveal.",
        "starting_price": 25000,
        "capacity": "2 – 12 Guests",
        "deliverables": "Room Styling|Floral Accents|Ambient Lighting|Candle Setup|Memory Wall",
        "cover_url": "/static/images/gallery-detail.jpg",
        "video_url": "",
        "is_owner_event": 1,
        "is_featured": 1,
        "sort_order": 1,
    },
    {
        "slug": "opening-ceremony",
        "title": "Opening Ceremony",
        "category": "Corporate",
        "short_summary": "Grand showroom, boutique, and office inaugural decor with ribbon-cutting stage.",
        "description": "Architectural floral arches, branded welcome walkways, brass lamp lighting zones, and crisp guest reception setups designed for prestigious launches.",
        "starting_price": 55000,
        "capacity": "30 – 300 Guests",
        "deliverables": "Entrance Arch|Ribbon Cutting|Welcome Desk|Floral Styling|Sound Setup",
        "cover_url": "/static/images/hero-gala.jpg",
        "video_url": "",
        "is_owner_event": 1,
        "is_featured": 1,
        "sort_order": 2,
    },
    {
        "slug": "wedding-chori",
        "title": "Wedding Chori",
        "category": "Wedding",
        "short_summary": "Sacred mandap and chori architecture draped in silk, brass, and fresh blooms.",
        "description": "Bespoke traditional and contemporary wedding chori structures featuring carved pillars, heirloom drapes, jasmine garlands, and warm golden lighting.",
        "starting_price": 180000,
        "capacity": "100 – 600 Guests",
        "deliverables": "Chori Architecture|Floral Canopy|Seating Arrangement|Aisle Styling|Lighting",
        "cover_url": "/static/images/event-wedding.jpg",
        "video_url": "",
        "is_owner_event": 1,
        "is_featured": 1,
        "sort_order": 3,
    },
    {
        "slug": "reception-stage-decor",
        "title": "Reception Stage Decor",
        "category": "Wedding",
        "short_summary": "Sculptural evening reception stages framed by chandeliers and lush florals.",
        "description": "Statement stage backdrops crafted with layered silk textures, monogram lighting, sculptural florals, lounge seating, and editorial photography angles.",
        "starting_price": 150000,
        "capacity": "150 – 800 Guests",
        "deliverables": "Stage Backdrop|Couple Seating|Chandelier Rig|Ambient Uplights|Carpet Walk",
        "cover_url": "/static/images/hero-gala.jpg",
        "video_url": "",
        "is_owner_event": 1,
        "is_featured": 1,
        "sort_order": 4,
    },
    {
        "slug": "bridal-dolly",
        "title": "Bridal Dolly",
        "category": "Wedding",
        "short_summary": "Bespoke floral bridal doli and palanquin styling for timeless ceremonial entries.",
        "description": "Hand-crafted bridal dolly dressed in fresh roses, delicate mogra strings, sheer ivory organza, and soft gold accents for unforgettable bridal arrivals.",
        "starting_price": 32000,
        "capacity": "Ceremonial",
        "deliverables": "Custom Doli Frame|Fresh Floral Veil|Brass Accents|Coordination",
        "cover_url": "/static/images/event-sangeet.jpg",
        "video_url": "",
        "is_owner_event": 1,
        "is_featured": 1,
        "sort_order": 5,
    },
    {
        "slug": "baby-welcome",
        "title": "Baby Welcome",
        "category": "Celebrations",
        "short_summary": "Soft, joyful home and nursery welcome decor celebrating your newest arrival.",
        "description": "Warm pastel arches, customized name signage, fresh botanical accents, photo corners, and gentle lighting designed to welcome baby home in comfort.",
        "starting_price": 22000,
        "capacity": "10 – 60 Guests",
        "deliverables": "Welcome Arch|Name Backdrop|Balloon Styling|Floral Accents|Photo Corner",
        "cover_url": "/static/images/gallery-detail.jpg",
        "video_url": "",
        "is_owner_event": 1,
        "is_featured": 0,
        "sort_order": 6,
    },
    {
        "slug": "wedding-welcome",
        "title": "Wedding Welcome",
        "category": "Wedding",
        "short_summary": "Grand guest arrival pathways, signage boards, and brass-lit entrance pavilions.",
        "description": "First impressions composed with lush floral tunnels, heirloom brass lamps, monogram welcome mirrors, and hospitality seating lounges.",
        "starting_price": 65000,
        "capacity": "100 – 700 Guests",
        "deliverables": "Entrance Tunnel|Welcome Signage|Lamp Lighting|Hospitality Lounge",
        "cover_url": "/static/images/event-wedding.jpg",
        "video_url": "",
        "is_owner_event": 1,
        "is_featured": 0,
        "sort_order": 7,
    },
    {
        "slug": "temple-decor",
        "title": "Temple Decor",
        "category": "Celebrations",
        "short_summary": "Devotional marigold, jasmine, and brass temple styling for auspicious occasions.",
        "description": "Graceful floral torans, banana-leaf and jasmine pillars, deep-lamp arrangements, and serene sanctum decoration crafted with reverence and precision.",
        "starting_price": 45000,
        "capacity": "20 – 500 Guests",
        "deliverables": "Sanctum Florals|Garland Torans|Brass Diya Setup|Entrance Decor",
        "cover_url": "/static/images/event-sangeet.jpg",
        "video_url": "",
        "is_owner_event": 1,
        "is_featured": 0,
        "sort_order": 8,
    },
    {
        "slug": "varmala-setup",
        "title": "Varmala Setup",
        "category": "Wedding",
        "short_summary": "Elevated floral jaimala stages with hydraulic or courtyard staging and lighting.",
        "description": "Dramatic varmala platforms framed by ivory roses, chandelier drops, cold-spark choreography, and balanced spotlights for iconic garland exchanges.",
        "starting_price": 85000,
        "capacity": "100 – 700 Guests",
        "deliverables": "Jaimala Stage|Floral Arch|Lighting Cue|FX Coordination|Entry Carpet",
        "cover_url": "/static/images/event-wedding.jpg",
        "video_url": "",
        "is_owner_event": 1,
        "is_featured": 0,
        "sort_order": 9,
    },
    {
        "slug": "sangeet-entry",
        "title": "Sangeet Entry",
        "category": "Wedding",
        "short_summary": "High-energy illuminated entrance corridors and dramatic stage reveal styling.",
        "description": "Coordinated lighting tunnels, floral mirror walkways, lantern canopies, and live music cues designed to kick off your sangeet night in style.",
        "starting_price": 75000,
        "capacity": "100 – 600 Guests",
        "deliverables": "Entry Walkway|Lantern Rig|Light Choreography|Stage Framing",
        "cover_url": "/static/images/event-sangeet.jpg",
        "video_url": "",
        "is_owner_event": 1,
        "is_featured": 0,
        "sort_order": 10,
    },
    {
        "slug": "bridal-entry",
        "title": "Bridal Entry",
        "category": "Wedding",
        "short_summary": "Graceful phoolon ki chadar, floral veil walkways, and soft spotlight choreography.",
        "description": "Intimate, emotional bridal arrival styling featuring bespoke flower canopies, sheer silk drapes, lantern bearers, and timed musical cues.",
        "starting_price": 42000,
        "capacity": "Ceremonial",
        "deliverables": "Phoolon Ki Chadar|Aisle Petals|Lighting Cue|Entry Props",
        "cover_url": "/static/images/event-wedding.jpg",
        "video_url": "",
        "is_owner_event": 1,
        "is_featured": 0,
        "sort_order": 11,
    },
    {
        "slug": "couple-entry",
        "title": "Couple Entry",
        "category": "Wedding",
        "short_summary": "Cinematic reception and sangeet couple entrances with lighting and floral drama.",
        "description": "Tailored entrance staging using warm sparkler lanes, chandelier arches, floral walls, and synchronized sound/lighting cues.",
        "starting_price": 52000,
        "capacity": "100 – 700 Guests",
        "deliverables": "Grand Walkway|Custom Signage|Ambient Lighting|FX & Cue Sheet",
        "cover_url": "/static/images/hero-gala.jpg",
        "video_url": "",
        "is_owner_event": 1,
        "is_featured": 0,
        "sort_order": 12,
    },
    # --- 7 Generic Events ---
    {
        "slug": "wedding",
        "title": "Wedding",
        "category": "Celebrations",
        "short_summary": "Full-scale wedding planning, design direction, and multi-day venue production.",
        "description": "End-to-end celebration direction from heritage venues and floral architecture to vendor curation, guest hospitality, and seamless timeline execution.",
        "starting_price": 450000,
        "capacity": "100 – 800 Guests",
        "deliverables": "Full Planning|Decor & Florals|Vendor Curation|Hospitality|On-Site Team",
        "cover_url": "/static/images/event-wedding.jpg",
        "video_url": "",
        "is_owner_event": 0,
        "is_featured": 0,
        "sort_order": 13,
    },
    {
        "slug": "engagement",
        "title": "Engagement",
        "category": "Celebrations",
        "short_summary": "Elegant ring ceremony stages, floral backdrops, and intimate cocktail styling.",
        "description": "Refined engagement styling with soft neutral palettes, sculptural floral rings, candlelit guest tables, and tailored photo corners.",
        "starting_price": 120000,
        "capacity": "50 – 400 Guests",
        "deliverables": "Ring Stage|Table Styling|Lighting|Backdrop|Photo Booth",
        "cover_url": "/static/images/hero-gala.jpg",
        "video_url": "",
        "is_owner_event": 0,
        "is_featured": 0,
        "sort_order": 14,
    },
    {
        "slug": "haldi-mehendi",
        "title": "Haldi / Mehendi",
        "category": "Celebrations",
        "short_summary": "Vibrant daytime courtyard setups with marigolds, textiles, and relaxed seating.",
        "description": "Sunlit garden pavilions dressed in ivory, warm saffron, and botanical greens with floral swings, low diwan lounges, and artisan canopies.",
        "starting_price": 95000,
        "capacity": "60 – 350 Guests",
        "deliverables": "Canopy Styling|Marigold Florals|Lounge Seating|Props & Swing",
        "cover_url": "/static/images/event-sangeet.jpg",
        "video_url": "",
        "is_owner_event": 0,
        "is_featured": 0,
        "sort_order": 15,
    },
    {
        "slug": "birthday-party",
        "title": "Birthday Party",
        "category": "Private",
        "short_summary": "Curated milestone birthdays, kids' themes, and intimate rooftop dinner soirées.",
        "description": "Bespoke theme styling, custom cake table architecture, ambient lighting, balloon installations, and curated tabletops for every age.",
        "starting_price": 38000,
        "capacity": "20 – 250 Guests",
        "deliverables": "Theme Backdrop|Cake Display|Table Decor|Lighting|Balloon Art",
        "cover_url": "/static/images/gallery-detail.jpg",
        "video_url": "",
        "is_owner_event": 0,
        "is_featured": 0,
        "sort_order": 16,
    },
    {
        "slug": "baby-shower",
        "title": "Baby Shower",
        "category": "Private",
        "short_summary": "Delicate botanical baby shower lounges, welcome easels, and dessert styling.",
        "description": "Airy pastel palettes, floral hoops, comfortable mother-to-be lounge seating, and thoughtfully composed photo corners.",
        "starting_price": 42000,
        "capacity": "25 – 180 Guests",
        "deliverables": "Lounge Setup|Floral Hoop|Welcome Board|Dessert Table",
        "cover_url": "/static/images/gallery-detail.jpg",
        "video_url": "",
        "is_owner_event": 0,
        "is_featured": 0,
        "sort_order": 17,
    },
    {
        "slug": "anniversary",
        "title": "Anniversary",
        "category": "Private",
        "short_summary": "Timeless candlelit dinners and milestone anniversary celebrations for family.",
        "description": "Warm ivory linens, tapered candles, live acoustic moods, memory galleries, and elevated banquet styling honoring every year together.",
        "starting_price": 48000,
        "capacity": "10 – 250 Guests",
        "deliverables": "Table Scenography|Candle Design|Memory Display|Floral Styling",
        "cover_url": "/static/images/hero-gala.jpg",
        "video_url": "",
        "is_owner_event": 0,
        "is_featured": 0,
        "sort_order": 18,
    },
    {
        "slug": "corporate-event",
        "title": "Corporate Event",
        "category": "Corporate",
        "short_summary": "Executive galas, conferences, annual dinners, and refined brand launches.",
        "description": "Architectural stage branding, precision AV coordination, VIP protocol, minimalist floral sculpture, and seamless guest flow for professional teams.",
        "starting_price": 125000,
        "capacity": "40 – 600 Guests",
        "deliverables": "Stage Branding|AV Coordination|Lighting|Reception Desk|Hospitality",
        "cover_url": "/static/images/hero-gala.jpg",
        "video_url": "",
        "is_owner_event": 0,
        "is_featured": 0,
        "sort_order": 19,
    },
]

DEFAULT_GALLERY = [
    {
        "title": "Twilight Villa Banquet",
        "category": "Weddings",
        "media_type": "image",
        "media_url": "/static/images/hero-gala.jpg",
        "thumbnail_url": "/static/images/hero-gala.jpg",
        "caption": "Long linen dining under warm canopy lights with beeswax tapers and garden roses.",
        "event_tag": "Destination Wedding",
        "is_featured": 1,
        "sort_order": 1,
    },
    {
        "title": "Sandstone Courtyard Vows",
        "category": "Weddings",
        "media_type": "image",
        "media_url": "/static/images/event-wedding.jpg",
        "thumbnail_url": "/static/images/event-wedding.jpg",
        "caption": "Ivory floral arch draped in sheer chiffon for a sunlit golden-hour ceremony.",
        "event_tag": "Palace Wedding",
        "is_featured": 1,
        "sort_order": 2,
    },
    {
        "title": "Brass Lantern Sangeet",
        "category": "Celebrations",
        "media_type": "image",
        "media_url": "/static/images/event-sangeet.jpg",
        "thumbnail_url": "/static/images/event-sangeet.jpg",
        "caption": "Champagne silk canopies and jasmine garlands illuminated at dusk.",
        "event_tag": "Mehendi & Sangeet",
        "is_featured": 1,
        "sort_order": 3,
    },
    {
        "title": "Architectural Black-Tie Hall",
        "category": "Corporate",
        "media_type": "image",
        "media_url": "/static/images/hero-gala.jpg",
        "thumbnail_url": "/static/images/hero-gala.jpg",
        "caption": "Amber uplighting, dark linen rounds, and sculptural white orchid towers.",
        "event_tag": "Leadership Gala",
        "is_featured": 1,
        "sort_order": 4,
    },
    {
        "title": "Candlelit Tablescape Study",
        "category": "Private",
        "media_type": "image",
        "media_url": "/static/images/gallery-detail.jpg",
        "thumbnail_url": "/static/images/gallery-detail.jpg",
        "caption": "Rooftop twilight bar crafted in honed marble and espresso velvet.",
        "event_tag": "Milestone Soirée",
        "is_featured": 1,
        "sort_order": 5,
    },
    {
        "title": "Handmade Linen & Gold Study",
        "category": "Details",
        "media_type": "image",
        "media_url": "/static/images/gallery-detail.jpg",
        "thumbnail_url": "/static/images/gallery-detail.jpg",
        "caption": "Deckle-edge cotton stationery, brushed brass cutlery, and olive sprigs.",
        "event_tag": "Table Scenography",
        "is_featured": 1,
        "sort_order": 6,
    },
]

DEFAULT_REVIEWS = [
    {
        "author_name": "Ananya & Kabir M.",
        "event_type": "Destination Wedding",
        "event_location": "Udaipur",
        "rating": 5,
        "quote": (
            "Every single transition felt like stepping inside a calm, luminous film. Our families never "
            "once had to worry about schedules — we simply soaked in every moment."
        ),
        "source": "Sample Highlight (Edit in Admin)",
        "review_date": "2026-02",
        "sort_order": 1,
    },
    {
        "author_name": "Rohan Deshmukh",
        "event_type": "Executive Gala",
        "event_location": "Mumbai",
        "rating": 5,
        "quote": (
            "From architectural floor plans to backstage show calling, their team delivered our flagship "
            "annual dinner with a quiet precision rarely seen in event production."
        ),
        "source": "Sample Highlight (Edit in Admin)",
        "review_date": "2026-05",
        "sort_order": 2,
    },
    {
        "author_name": "Meera & Siddharth K.",
        "event_type": "Private Soirée",
        "event_location": "Jaipur",
        "rating": 5,
        "quote": (
            "The candlelight table styling, live quartet, and champagne tower brought our vision to life "
            "with far more warmth and restraint than we ever imagined possible."
        ),
        "source": "Sample Highlight (Edit in Admin)",
        "review_date": "2026-08",
        "sort_order": 3,
    },
]


def _bootstrap_owner_from_env(db: DBConn) -> None:
    """Auto-seed owner account from environment variables if none exists yet."""
    existing = db.fetchone("SELECT id FROM owner_account LIMIT 1")
    if existing:
        return
    owner_id = (config.OWNER_ID_ENV or "").strip()
    owner_email = (config.OWNER_EMAIL_ENV or "owner@example.com").strip().lower()
    pw_hash = (config.OWNER_PASSWORD_HASH_ENV or "").strip()
    pw_plain = (config.OWNER_PASSWORD_ENV or "").strip()

    if not owner_id:
        return
    if not pw_hash and pw_plain and not pw_plain.startswith("replace-with-"):
        from werkzeug.security import generate_password_hash

        pw_hash = generate_password_hash(pw_plain, method="pbkdf2:sha256:260000")
    if not pw_hash:
        return

    now = utc_now_iso()
    db.execute(
        """
        INSERT INTO owner_account (owner_id, email, password_hash, recovery_codes_json, created_at, updated_at)
        VALUES (?, ?, ?, '[]', ?, ?)
        """,
        (owner_id, owner_email, pw_hash, now, now),
    )


def _safe_add_columns(db: DBConn) -> None:
    """Adds newly introduced columns gracefully on existing databases."""
    migrations = [
        ("events", "photos_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("events", "is_owner_event", "INTEGER NOT NULL DEFAULT 1"),
        ("bookings", "city", "TEXT NOT NULL DEFAULT ''"),
        ("bookings", "extra_dates", "TEXT NOT NULL DEFAULT ''"),
        ("bookings", "budget", "TEXT NOT NULL DEFAULT ''"),
        ("bookings", "reference_photo_url", "TEXT NOT NULL DEFAULT ''"),
        ("bookings", "phone_verified", "INTEGER NOT NULL DEFAULT 0"),
        ("bookings", "email_verified", "INTEGER NOT NULL DEFAULT 0"),
        ("bookings", "quotation_items_json", "TEXT NOT NULL DEFAULT '[]'"),
    ]
    for table, col, definition in migrations:
        try:
            if db.is_pg:
                exists = db.fetchone(
                    "SELECT 1 FROM information_schema.columns "
                    "WHERE table_schema = current_schema() AND table_name = ? AND column_name = ?",
                    (table, col),
                )
                if not exists:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col} {definition}")
                    db.commit()
            else:
                cols = [r["name"] for r in db.fetchall(f"PRAGMA table_info({table})")]
                if col not in cols:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {definition}")
        except Exception:
            if db.is_pg:
                db.rollback()


def ensure_initialized() -> None:
    global _initialized
    if _initialized:
        return
    with _init_lock:
        if _initialized:
            return
        db = None
        try:
            db = DBConn()
            for stmt in _schema_statements(db.is_pg):
                db.execute(stmt)
            # Commit CREATE TABLE statements before ALTER migrations so a migration
            # rollback on Postgres cannot undo newly created tables.
            db.commit()
            _safe_add_columns(db)
            now = utc_now_iso()

            for key, value in DEFAULT_SETTINGS.items():
                if db.is_pg:
                    db.execute(
                        "INSERT INTO site_settings (key, value, updated_at) VALUES (?, ?, ?) "
                        "ON CONFLICT (key) DO NOTHING",
                        (key, value, now),
                    )
                else:
                    db.execute(
                        "INSERT OR IGNORE INTO site_settings (key, value, updated_at) VALUES (?, ?, ?)",
                        (key, value, now),
                    )

            # Migrate any legacy 'Signature' category out cleanly
            db.execute("UPDATE events SET category = 'Wedding' WHERE category = 'Signature' AND slug LIKE ?", ("%wedding%",))
            db.execute("UPDATE events SET category = 'Wedding' WHERE category = 'Signature' AND slug IN ('reception-stage-decor','bridal-dolly','varmala-setup','sangeet-entry','bridal-entry','couple-entry')")
            db.execute("UPDATE events SET category = 'Corporate' WHERE category = 'Signature' AND slug = 'opening-ceremony'")
            db.execute("UPDATE events SET category = 'Private' WHERE category = 'Signature' AND slug = 'surprise-room-decor'")
            db.execute("UPDATE events SET category = 'Celebrations' WHERE category = 'Signature'")

            existing_events = db.fetchall("SELECT id, slug FROM events")
            old_seed_slugs = {
                "destination-wedding-couture",
                "royal-mehendi-sangeet",
                "executive-corporate-galas",
                "private-rooftop-soirees",
            }
            existing_slugs = {r["slug"] for r in existing_events}
            if not existing_events or existing_slugs == old_seed_slugs:
                if existing_slugs == old_seed_slugs:
                    db.execute("DELETE FROM events")
                for evt in DEFAULT_EVENTS:
                    photos_json = json.dumps([evt["cover_url"]]) if evt.get("cover_url") else "[]"
                    db.execute(
                        """
                        INSERT INTO events (
                            slug, title, category, short_summary, description,
                            starting_price, capacity, deliverables, cover_url, photos_json, video_url,
                            is_owner_event, is_featured, is_published, sort_order, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                        """,
                        (
                            evt["slug"], evt["title"], evt["category"], evt["short_summary"],
                            evt["description"], evt["starting_price"], evt["capacity"],
                            evt["deliverables"], evt["cover_url"], photos_json, evt["video_url"],
                            evt.get("is_owner_event", 1), evt["is_featured"], evt["sort_order"], now, now,
                        ),
                    )

            gal_count = db.fetchone("SELECT COUNT(*) AS cnt FROM gallery_items")
            if not gal_count or int(gal_count["cnt"]) == 0:
                for item in DEFAULT_GALLERY:
                    db.execute(
                        """
                        INSERT INTO gallery_items (
                            title, category, media_type, media_url, thumbnail_url,
                            caption, event_tag, is_featured, sort_order, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            item["title"], item["category"], item["media_type"],
                            item["media_url"], item["thumbnail_url"], item["caption"],
                            item["event_tag"], item["is_featured"], item["sort_order"],
                            now, now,
                        ),
                    )

            rev_count = db.fetchone("SELECT COUNT(*) AS cnt FROM reviews")
            if not rev_count or int(rev_count["cnt"]) == 0:
                for rev in DEFAULT_REVIEWS:
                    db.execute(
                        """
                        INSERT INTO reviews (
                            author_name, event_type, event_location, rating, quote,
                            source, review_date, is_published, sort_order, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                        """,
                        (
                            rev["author_name"], rev["event_type"], rev["event_location"],
                            rev["rating"], rev["quote"], rev["source"], rev["review_date"],
                            rev["sort_order"], now, now,
                        ),
                    )

            _bootstrap_owner_from_env(db)
            db.commit()
            _initialized = True
        except Exception as exc:
            print(f"[DB INIT ERROR] {type(exc).__name__}: {exc}", flush=True)
            if db is not None:
                try:
                    db.rollback()
                except Exception:
                    pass
            raise
        finally:
            if db is not None:
                db.close()


def slugify(text: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", text.lower()).strip("-")
    return cleaned[:64] or "event"
