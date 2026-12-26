"""Clean executive pure-Python PDF 1.4 generator for Quotations & Payment Receipts."""
import math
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


def build_quotation_pdf(
    brand_name: str,
    currency: str,
    booking: dict,
    contact_email: str = "",
    doc_title: str = "QUOTATION",
) -> bytes:
    """Generates a refined, print-ready A4-proportioned single-page PDF."""
    cur_label = "INR " if currency == "₹" else (currency + " ")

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

    # Clean white header block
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
            if py < 120:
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
    if notes and py > 135:
        ny = py - 24
        text_at(48, ny, "CLIENT NOTES", size=8, bold=True, color=(0.60, 0.43, 0.27))
        ny -= 14
        for ln in _wrap_text(notes, 88)[:3]:
            text_at(48, ny, ln, size=8, color=(0.30, 0.26, 0.22))
            ny -= 12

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

    objects = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Resources << /Font << /F1 4 0 R /F2 5 0 R >> >> /Contents 6 0 R >> endobj\n",
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >> endobj\n",
        f"6 0 obj << /Length {len(stream)} >> stream\n".encode("ascii") + stream + b"\nendstream endobj\n",
    ]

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
) -> bytes:
    """Generates a clean branded Payment Receipt PDF for a booking."""
    return build_quotation_pdf(
        brand_name=brand_name,
        currency=currency,
        booking=booking,
        contact_email=contact_email,
        doc_title="PAYMENT RECEIPT",
    )
