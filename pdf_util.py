"""Clean executive pure-Python PDF 1.4 generator for Quotations & Payment Receipts."""
import io
import math
import struct
import zlib
from typing import Iterable


def _pdf_escape(text: str) -> str:
    safe = (text or "").replace("\r", " ").replace("\n", " ")
    safe = (
        safe.replace("₹", "INR ")
        .replace("•", "-")
        .replace("·", " | ")
        .replace("—", "-")
        .replace("–", "-")
        .replace("“", '"')
        .replace("”", '"')
        .replace("’", "'")
    )
    safe = safe.encode("ascii", errors="replace").decode("ascii")
    safe = "".join(ch if 32 <= ord(ch) < 127 else " " for ch in safe)
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _wrap_text(text: str, max_chars: int = 86) -> list[str]:
    words = (text or "").split()
    if not words:
        return []
    lines: list[str] = []
    cur = words[0]
    for w in words[1:]:
        if len(cur) + 1 + len(w) <= max_chars:
            cur += " " + w
        else:
            lines.append(cur)
            cur = w
    lines.append(cur)
    return lines


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _parse_jpeg_for_pdf(data: bytes) -> dict | None:
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return None
    pos = 2
    n = len(data)
    sof_markers = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
    while pos + 1 < n:
        if data[pos] != 0xFF:
            pos += 1
            continue
        while pos < n and data[pos] == 0xFF:
            pos += 1
        if pos >= n:
            break
        marker = data[pos]
        pos += 1
        if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
            continue
        if marker == 0xDA:  # Start of scan
            break
        if pos + 2 > n:
            break
        seg_len = struct.unpack(">H", data[pos : pos + 2])[0]
        if seg_len < 2 or pos + seg_len > n:
            break
        if marker in sof_markers and seg_len >= 8:
            bits = data[pos + 2]
            height, width = struct.unpack(">HH", data[pos + 3 : pos + 7])
            components = data[pos + 7]
            if width <= 0 or height <= 0 or bits != 8:
                return None
            if components == 1:
                cs = "/DeviceGray"
            elif components == 3:
                cs = "/DeviceRGB"
            else:
                return None
            return {
                "width": width,
                "height": height,
                "color_space": cs,
                "bits": 8,
                "filter": "/DCTDecode",
                "data": data,
            }
        pos += seg_len
    return None


def _parse_png_for_pdf(data: bytes) -> dict | None:
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos = 8
    n = len(data)
    ihdr = None
    plte = b""
    trns = b""
    idat_parts: list[bytes] = []
    while pos + 8 <= n:
        length, ctype = struct.unpack(">I4s", data[pos : pos + 8])
        pos += 8
        if pos + length + 4 > n:
            return None
        chunk = data[pos : pos + length]
        pos += length + 4  # skip CRC
        if ctype == b"IHDR":
            ihdr = chunk
        elif ctype == b"PLTE":
            plte = chunk
        elif ctype == b"tRNS":
            trns = chunk
        elif ctype == b"IDAT":
            idat_parts.append(chunk)
        elif ctype == b"IEND":
            break
    if not ihdr or len(ihdr) != 13 or not idat_parts:
        return None
    width, height, bit_depth, color_type, compression, filter_method, interlace = struct.unpack(
        ">IIBBBBB", ihdr
    )
    if (
        width <= 0
        or height <= 0
        or width * height > 12_000_000
        or bit_depth != 8
        or compression != 0
        or filter_method != 0
        or interlace != 0
    ):
        return None
    channels_map = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    bpp = channels_map.get(color_type)
    if not bpp:
        return None
    stride = width * bpp
    expected_len = height * (1 + stride)
    try:
        decomp = zlib.decompressobj()
        raw = decomp.decompress(b"".join(idat_parts), expected_len + 1)
    except zlib.error:
        return None
    if len(raw) != expected_len:
        return None

    # Reconstruct scanlines (reverse PNG filters 0..4)
    prev = bytearray(stride)
    rgb = bytearray(width * height * 3)
    out_pos = 0
    in_pos = 0
    for _ in range(height):
        ftype = raw[in_pos]
        in_pos += 1
        row = bytearray(raw[in_pos : in_pos + stride])
        in_pos += stride
        if ftype == 1:  # Sub
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif ftype == 2:  # Up
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 0xFF
        elif ftype == 3:  # Average
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                up = prev[i]
                row[i] = (row[i] + ((left + up) >> 1)) & 0xFF
        elif ftype == 4:  # Paeth
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                up = prev[i]
                ul = prev[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + _paeth(left, up, ul)) & 0xFF
        elif ftype != 0:
            return None

        # Composite onto white background so transparent logos render cleanly
        if color_type == 2:  # RGB
            rgb[out_pos : out_pos + stride] = row
            out_pos += stride
        elif color_type == 6:  # RGBA
            for x in range(0, stride, 4):
                r, g, b, a = row[x], row[x + 1], row[x + 2], row[x + 3]
                inv = 255 - a
                rgb[out_pos] = (r * a + 255 * inv) // 255
                rgb[out_pos + 1] = (g * a + 255 * inv) // 255
                rgb[out_pos + 2] = (b * a + 255 * inv) // 255
                out_pos += 3
        elif color_type == 0:  # Grayscale
            for x in range(stride):
                v = row[x]
                rgb[out_pos] = v
                rgb[out_pos + 1] = v
                rgb[out_pos + 2] = v
                out_pos += 3
        elif color_type == 4:  # Grayscale + Alpha
            for x in range(0, stride, 2):
                v, a = row[x], row[x + 1]
                c = (v * a + 255 * (255 - a)) // 255
                rgb[out_pos] = c
                rgb[out_pos + 1] = c
                rgb[out_pos + 2] = c
                out_pos += 3
        elif color_type == 3:  # Indexed palette
            p_count = len(plte) // 3
            if p_count == 0:
                return None
            for x in range(stride):
                idx = row[x]
                if idx >= p_count:
                    idx = 0
                r = plte[idx * 3]
                g = plte[idx * 3 + 1]
                b = plte[idx * 3 + 2]
                a = trns[idx] if idx < len(trns) else 255
                if a == 255:
                    rgb[out_pos] = r
                    rgb[out_pos + 1] = g
                    rgb[out_pos + 2] = b
                else:
                    inv = 255 - a
                    rgb[out_pos] = (r * a + 255 * inv) // 255
                    rgb[out_pos + 1] = (g * a + 255 * inv) // 255
                    rgb[out_pos + 2] = (b * a + 255 * inv) // 255
                out_pos += 3
        prev = row

    compressed = zlib.compress(bytes(rgb), level=6)
    return {
        "width": width,
        "height": height,
        "color_space": "/DeviceRGB",
        "bits": 8,
        "filter": "/FlateDecode",
        "data": compressed,
    }


def _prepare_logo_for_pdf(logo_bytes: bytes | None) -> dict | None:
    if not logo_bytes:
        return None
    try:
        parsed = _parse_jpeg_for_pdf(logo_bytes) or _parse_png_for_pdf(logo_bytes)
        if parsed:
            return parsed
        # Optional Pillow fallback for WebP or interlaced PNG if installed
        try:
            from PIL import Image  # type: ignore

            with Image.open(io.BytesIO(logo_bytes)) as img:
                if img.width <= 0 or img.height <= 0 or img.width * img.height > 12_000_000:
                    return None
                if img.mode in ("RGBA", "LA", "P"):
                    rgba = img.convert("RGBA")
                    bg = Image.new("RGB", rgba.size, (255, 255, 255))
                    bg.paste(rgba, mask=rgba.split()[3])
                    rgb_img = bg
                else:
                    rgb_img = img.convert("RGB")
                buf = io.BytesIO()
                rgb_img.save(buf, format="JPEG", quality=92)
                return _parse_jpeg_for_pdf(buf.getvalue())
        except Exception:
            return None
    except Exception:
        return None


def build_quotation_pdf(
    brand_name: str,
    currency: str,
    booking: dict,
    contact_email: str = "",
    doc_title: str = "QUOTATION",
    logo_bytes: bytes | None = None,
) -> bytes:
    """Generates a refined, print-ready A4-proportioned single-page PDF."""
    cur_label = "INR " if currency == "₹" else (currency + " ")
    logo_img = _prepare_logo_for_pdf(logo_bytes)

    def fmt(val: float) -> str:
        try:
            num = float(val or 0)
            if not math.isfinite(num):
                num = 0.0
        except (TypeError, ValueError):
            num = 0.0
        return f"{cur_label}{num:,.2f}"

    ops: list[str] = []

    def rect(x: float, y: float, w: float, h: float, r: float, g: float, b: float) -> None:
        ops.append(f"{r:.3f} {g:.3f} {b:.3f} rg {x:.1f} {y:.1f} {w:.1f} {h:.1f} re f")

    def stroke_rect(x: float, y: float, w: float, h: float, r: float = 0.84, g: float = 0.80, b: float = 0.74, lw: float = 0.7) -> None:
        ops.append(f"{lw:.2f} w {r:.3f} {g:.3f} {b:.3f} RG {x:.1f} {y:.1f} {w:.1f} {h:.1f} re S")

    def line(x1: float, y1: float, x2: float, y2: float, r: float = 0.84, g: float = 0.80, b: float = 0.74, lw: float = 0.6) -> None:
        ops.append(f"{lw:.2f} w {r:.3f} {g:.3f} {b:.3f} RG {x1:.1f} {y1:.1f} m {x2:.1f} {y2:.1f} l S")

    def text_at(x: float, y: float, txt: str, size: int = 10, bold: bool = False, color: tuple = (0.12, 0.10, 0.08)) -> None:
        font = "/F2" if bold else "/F1"
        r, g, b = color
        ops.append(f"BT {font} {size} Tf {r:.3f} {g:.3f} {b:.3f} rg 1 0 0 1 {x:.1f} {y:.1f} Tm ({_pdf_escape(txt)}) Tj ET")

    # Subtle outer page frame & top accent stripe
    stroke_rect(26, 26, 560, 790, 0.87, 0.83, 0.77, 0.8)
    rect(26, 808, 560, 8, 0.60, 0.43, 0.27)  # Antique gold accent bar

    # Clean white header block: replace brand title text with logo when available
    if logo_img:
        max_logo_w = 220.0
        max_logo_h = 46.0
        scale = min(max_logo_w / logo_img["width"], max_logo_h / logo_img["height"])
        draw_w = max(14.0, logo_img["width"] * scale)
        draw_h = max(14.0, logo_img["height"] * scale)
        img_x = 48.0
        has_email = bool(contact_email and contact_email != "OWNER_EMAIL")
        # Vertically place logo cleanly above compact tagline/email line (above y=728 rule)
        img_y = 750.0 + ((46.0 - draw_h) / 2.0)
        ops.append(f"q {draw_w:.2f} 0 0 {draw_h:.2f} {img_x:.2f} {img_y:.2f} cm /Im1 Do Q")
        sub_line = "We create, you celebrate"
        if has_email:
            sub_line = f"{sub_line}  |  Email: {contact_email}"
        text_at(48, 736, sub_line, size=8, bold=False, color=(0.45, 0.38, 0.32))
    else:
        text_at(48, 774, brand_name.upper(), size=19, bold=True, color=(0.10, 0.08, 0.07))
        text_at(48, 756, "We create, you celebrate", size=9, bold=False, color=(0.45, 0.38, 0.32))
        if contact_email and contact_email != "OWNER_EMAIL":
            text_at(48, 742, f"Email: {contact_email}", size=8, color=(0.45, 0.40, 0.36))

    # Right document badge
    rect(404, 742, 160, 50, 0.96, 0.94, 0.91)
    stroke_rect(404, 742, 160, 50, 0.82, 0.76, 0.68, 0.7)
    text_at(416, 772, doc_title, size=11, bold=True, color=(0.60, 0.43, 0.27))
    text_at(416, 755, f"Ref: {booking.get('reference_code', '')}", size=9, bold=True, color=(0.10, 0.08, 0.07))

    line(48, 728, 564, 728, 0.60, 0.43, 0.27, 1.0)

    # Two-column boxed summary: Bill To | Event Details
    rect(48, 608, 250, 104, 0.985, 0.98, 0.97)
    stroke_rect(48, 608, 250, 104)
    text_at(60, 694, "BILL TO", size=8, bold=True, color=(0.60, 0.43, 0.27))
    line(60, 686, 286, 686)
    text_at(60, 669, str(booking.get("client_name", ""))[:36], size=11, bold=True)
    text_at(60, 652, f"Mobile: {booking.get('client_phone', '') or '-'}", size=9)
    text_at(60, 637, f"Email: {booking.get('client_email', '') or '-'}", size=9)
    text_at(60, 622, f"City: {booking.get('city', '') or '-'}", size=9)

    rect(314, 608, 250, 104, 0.985, 0.98, 0.97)
    stroke_rect(314, 608, 250, 104)
    text_at(326, 694, "EVENT DETAILS", size=8, bold=True, color=(0.60, 0.43, 0.27))
    line(326, 686, 552, 686)
    text_at(326, 669, str(booking.get("event_type", ""))[:34], size=11, bold=True)
    text_at(326, 652, f"Date: {booking.get('event_date', '')}  |  Status: {str(booking.get('status', 'pending')).upper()}", size=8)
    text_at(326, 637, f"Extra Dates: {booking.get('extra_dates', '') or '-'}", size=9)
    text_at(326, 622, f"Venue: {str(booking.get('venue', ''))[:32]}", size=9)

    # Optional Itemized Quotation Rows + Financial Breakdown Table
    total = float(booking.get("total_amount") or 0)
    paid = float(booking.get("paid_amount") or 0)
    balance = float(booking.get("balance_due") or 0)
    adv_status = "Received" if paid > 0 else "Pending"
    full_status = "Full Payment Received" if (total > 0 and balance <= 0) else ("Partially Paid" if paid > 0 else "Unpaid")
    q_items: list[dict] = list(booking.get("quotation_items") or [])

    ty = 582
    text_at(48, ty, "FINANCIAL SUMMARY & QUOTATION ITEMS", size=9, bold=True, color=(0.60, 0.43, 0.27))
    ty -= 12
    rect(48, ty - 22, 516, 22, 0.14, 0.11, 0.09)
    text_at(60, ty - 15, "DESCRIPTION", size=8, bold=True, color=(0.98, 0.97, 0.95))
    text_at(320, ty - 15, "QTY / STATUS", size=8, bold=True, color=(0.98, 0.97, 0.95))
    text_at(452, ty - 15, "AMOUNT", size=8, bold=True, color=(0.98, 0.97, 0.95))

    ry = ty - 22
    for qi in q_items[:6]:
        ry -= 21
        rect(48, ry, 516, 21, 0.99, 0.99, 0.98)
        stroke_rect(48, ry, 516, 21, 0.90, 0.87, 0.83, 0.4)
        text_at(60, ry + 7, str(qi.get("description", ""))[:40], size=8)
        try:
            q_num = float(qi.get("qty", 1) or 0)
            if not math.isfinite(q_num):
                q_num = 0.0
        except (TypeError, ValueError):
            q_num = 0.0
        text_at(320, ry + 7, f"{q_num:g} x {fmt(qi.get('rate') or 0)}", size=8, color=(0.35, 0.30, 0.26))
        text_at(452, ry + 7, fmt(qi.get("amount") or 0), size=8, bold=True)

    rows = [
        ("Total Event Quotation", str(booking.get("status", "pending")).title(), fmt(total), (0.99, 0.99, 0.98)),
        ("Total Amount Received (Advance / Paid)", adv_status, fmt(paid), (0.94, 0.97, 0.95)),
        ("Remaining Balance Due", full_status, fmt(balance), (0.99, 0.96, 0.92)),
    ]
    for label, status_txt, amt_txt, bg in rows:
        ry -= 26
        rect(48, ry, 516, 26, bg[0], bg[1], bg[2])
        stroke_rect(48, ry, 516, 26, 0.88, 0.84, 0.79, 0.5)
        text_at(60, ry + 9, label, size=9, bold=(label.startswith("Remaining")))
        text_at(320, ry + 9, status_txt[:22], size=8, color=(0.35, 0.30, 0.26))
        text_at(452, ry + 9, amt_txt, size=9, bold=True)

    # Payment History Table
    py = ry - 30
    payments: Iterable[dict] = booking.get("payments") or []
    pay_list = list(payments)
    text_at(48, py, "PAYMENT HISTORY", size=9, bold=True, color=(0.60, 0.43, 0.27))
    py -= 10
    rect(48, py - 20, 516, 20, 0.94, 0.92, 0.88)
    stroke_rect(48, py - 20, 516, 20, 0.84, 0.80, 0.74, 0.6)
    text_at(60, py - 13, "DATE", size=7, bold=True)
    text_at(142, py - 13, "METHOD", size=7, bold=True)
    text_at(246, py - 13, "REFERENCE / NOTE", size=7, bold=True)
    text_at(452, py - 13, "AMOUNT", size=7, bold=True)
    py -= 20

    if not pay_list:
        py -= 24
        stroke_rect(48, py, 516, 24, 0.90, 0.87, 0.83, 0.5)
        text_at(60, py + 8, "No payments recorded yet.", size=8, color=(0.45, 0.40, 0.36))
    else:
        for idx, p in enumerate(pay_list[:8]):
            py -= 22
            if py < 200:
                break
            if idx % 2 == 1:
                rect(48, py, 516, 22, 0.985, 0.98, 0.97)
            stroke_rect(48, py, 516, 22, 0.90, 0.87, 0.83, 0.4)
            text_at(60, py + 7, str(p.get("payment_date", "")), size=8)
            text_at(142, py + 7, str(p.get("method", "")), size=8)
            note_ref = " | ".join([s for s in (str(p.get("reference", "")), str(p.get("note", ""))) if s])[:34]
            text_at(246, py + 7, note_ref or "-", size=8)
            text_at(452, py + 7, fmt(float(p.get("amount") or 0)), size=8, bold=True)

    # Notes
    notes = str(booking.get("notes", "")).strip()
    if notes and py > 224:
        ny = py - 24
        text_at(48, ny, "CLIENT NOTES", size=8, bold=True, color=(0.60, 0.43, 0.27))
        ny -= 14
        for ln in _wrap_text(notes, 88)[:3]:
            if ny < 198:
                break
            text_at(48, ny, ln, size=8, color=(0.30, 0.26, 0.22))
            ny -= 12

    # Key Terms & Conditions (5 short, important lines)
    rect(48, 108, 516, 80, 0.985, 0.98, 0.97)
    stroke_rect(48, 108, 516, 80, 0.86, 0.82, 0.76, 0.6)
    text_at(58, 174, "TERMS & CONDITIONS", size=8, bold=True, color=(0.60, 0.43, 0.27))
    tc_lines = [
        "1. Booking is confirmed only after written approval and advance payment.",
        "2. The advance retainer is non-refundable once the event date is locked.",
        "3. Final pricing depends on venue, guest count, scope, and applicable taxes.",
        "4. Changes within 30 days of the event depend on availability and extra cost.",
        "5. Cancellations or force majeure follow studio policy; dates may be rescheduled.",
    ]
    tcy = 160
    for tc in tc_lines:
        text_at(58, tcy, tc, size=7.5, color=(0.28, 0.24, 0.20))
        tcy -= 11.5

    # Signature & Footer
    line(48, 86, 200, 86, 0.60, 0.55, 0.50, 0.6)
    text_at(48, 72, "Client Signature", size=8, color=(0.45, 0.40, 0.36))
    line(404, 86, 564, 86, 0.60, 0.55, 0.50, 0.6)
    text_at(404, 72, f"For {brand_name}", size=8, color=(0.45, 0.40, 0.36))

    line(48, 54, 564, 54, 0.84, 0.80, 0.74, 0.6)
    text_at(
        48,
        40,
        f"Thank you for choosing {brand_name}. Dates are reserved upon written confirmation and advance receipt.",
        size=7,
        color=(0.45, 0.40, 0.36),
    )

    stream = "\n".join(ops).encode("latin-1", errors="replace")

    if logo_img:
        resources = b"<< /Font << /F1 4 0 R /F2 5 0 R >> /XObject << /Im1 7 0 R >> >>"
    else:
        resources = b"<< /Font << /F1 4 0 R /F2 5 0 R >> >>"

    objects = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Resources "
        + resources
        + b" /Contents 6 0 R >> endobj\n",
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >> endobj\n",
        f"6 0 obj << /Length {len(stream)} >> stream\n".encode("ascii") + stream + b"\nendstream endobj\n",
    ]
    if logo_img:
        img_bytes = logo_img["data"]
        img_header = (
            f"7 0 obj << /Type /XObject /Subtype /Image "
            f"/Width {logo_img['width']} /Height {logo_img['height']} "
            f"/ColorSpace {logo_img['color_space']} /BitsPerComponent {logo_img['bits']} "
            f"/Filter {logo_img['filter']} /Length {len(img_bytes)} >> stream\n"
        ).encode("ascii")
        objects.append(img_header + img_bytes + b"\nendstream endobj\n")

    buf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(buf))
        buf.extend(obj)

    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))

    buf.extend(
        f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(buf)


def build_payment_receipt_pdf(
    brand_name: str,
    currency: str,
    booking: dict,
    contact_email: str = "",
    logo_bytes: bytes | None = None,
) -> bytes:
    """Generates a clean branded Payment Receipt PDF for a booking."""
    return build_quotation_pdf(
        brand_name=brand_name,
        currency=currency,
        booking=booking,
        contact_email=contact_email,
        doc_title="PAYMENT RECEIPT",
        logo_bytes=logo_bytes,
    )
