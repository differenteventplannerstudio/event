"""Zero-dependency pure-Python PDF 1.4 quotation generator."""
from typing import Iterable


def _pdf_escape(text: str) -> str:
    safe = (text or "").replace("\r", " ").replace("\n", " ")
    # Map common symbols to Latin-1 / ASCII friendly text for standard Type1 Helvetica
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
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _wrap_text(text: str, max_chars: int = 78) -> list[str]:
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
) -> bytes:
    """Generates a clean, branded single-page Quotation PDF bytes object."""
    cur_label = "INR " if currency == "₹" else (currency + " ")

    def fmt(val: float) -> str:
        return f"{cur_label}{float(val or 0):,.2f}"

    ops: list[str] = []

    def rect(x: float, y: float, w: float, h: float, r: float, g: float, b: float) -> None:
        ops.append(f"{r:.3f} {g:.3f} {b:.3f} rg {x:.1f} {y:.1f} {w:.1f} {h:.1f} re f")

    def line(x1: float, y1: float, x2: float, y2: float, r: float = 0.85, g: float = 0.82, b: float = 0.77) -> None:
        ops.append(f"0.6 w {r:.3f} {g:.3f} {b:.3f} RG {x1:.1f} {y1:.1f} m {x2:.1f} {y2:.1f} l S")

    def text_at(x: float, y: float, txt: str, size: int = 10, bold: bool = False, color: tuple = (0.10, 0.08, 0.07)) -> None:
        font = "/F2" if bold else "/F1"
        r, g, b = color
        ops.append(f"BT {font} {size} Tf {r:.3f} {g:.3f} {b:.3f} rg 1 0 0 1 {x:.1f} {y:.1f} Tm ({_pdf_escape(txt)}) Tj ET")

    # Header band (Deep Espresso)
    rect(0, 742, 612, 100, 0.102, 0.082, 0.071)
    text_at(44, 796, brand_name.upper(), size=18, bold=True, color=(0.98, 0.97, 0.95))
    text_at(44, 774, "EVENT QUOTATION & PAYMENT SUMMARY", size=9, bold=False, color=(0.79, 0.65, 0.49))
    text_at(44, 756, f"Ref: {booking.get('reference_code', '')}", size=10, bold=True, color=(0.98, 0.97, 0.95))
    text_at(420, 774, f"Status: {str(booking.get('status', 'pending')).upper()}", size=10, bold=True, color=(0.79, 0.65, 0.49))
    if contact_email:
        text_at(420, 756, contact_email[:32], size=8, color=(0.86, 0.83, 0.79))

    y = 708
    # Client & Event details card
    rect(44, 540, 524, 178, 0.975, 0.965, 0.945)
    text_at(58, y - 10, "CLIENT & CELEBRATION DETAILS", size=8, bold=True, color=(0.60, 0.43, 0.27))
    line(58, y - 18, 554, y - 18)

    details: list[tuple[str, str]] = [
        ("Client Name", str(booking.get("client_name", ""))),
        ("Email", str(booking.get("client_email", "") or "-")),
        ("Phone", str(booking.get("client_phone", "") or "-")),
        ("City", str(booking.get("city", "") or "-")),
        ("Event Type", str(booking.get("event_type", ""))),
        ("Event Date", str(booking.get("event_date", ""))),
        ("Extra Dates", str(booking.get("extra_dates", "") or "-")),
        ("Venue", str(booking.get("venue", ""))),
        ("Client Budget", str(booking.get("budget", "") or "-")),
    ]
    row_y = y - 38
    for idx, (label, val) in enumerate(details):
        col_x = 58 if idx % 2 == 0 else 318
        if idx > 0 and idx % 2 == 0:
            row_y -= 28
        text_at(col_x, row_y, label.upper(), size=7, bold=True, color=(0.45, 0.40, 0.35))
        text_at(col_x, row_y - 12, val[:42], size=10, color=(0.10, 0.08, 0.07))

    # Notes
    notes = str(booking.get("notes", "")).strip()
    ny = 515
    if notes:
        text_at(44, ny, "CLIENT NOTES", size=8, bold=True, color=(0.60, 0.43, 0.27))
        ny -= 16
        for ln in _wrap_text(notes, 90)[:4]:
            text_at(44, ny, ln, size=9, color=(0.25, 0.21, 0.18))
            ny -= 13
        ny -= 10

    # Payment Summary Box
    line(44, ny, 568, ny)
    ny -= 22
    text_at(44, ny, "FINANCIAL SUMMARY", size=9, bold=True, color=(0.60, 0.43, 0.27))
    ny -= 24

    total = float(booking.get("total_amount") or 0)
    paid = float(booking.get("paid_amount") or 0)
    balance = float(booking.get("balance_due") or 0)

    rect(44, ny - 54, 166, 62, 0.96, 0.94, 0.91)
    text_at(56, ny - 10, "TOTAL QUOTE", size=7, bold=True, color=(0.45, 0.40, 0.35))
    text_at(56, ny - 32, fmt(total), size=13, bold=True)

    rect(223, ny - 54, 166, 62, 0.92, 0.96, 0.93)
    text_at(235, ny - 10, "ADVANCE / PAID", size=7, bold=True, color=(0.13, 0.33, 0.22))
    text_at(235, ny - 32, fmt(paid), size=13, bold=True, color=(0.13, 0.33, 0.22))

    rect(402, ny - 54, 166, 62, 0.98, 0.95, 0.90)
    text_at(414, ny - 10, "BALANCE DUE", size=7, bold=True, color=(0.49, 0.33, 0.07))
    text_at(414, ny - 32, fmt(balance), size=13, bold=True, color=(0.49, 0.33, 0.07))

    ny -= 82
    payments: Iterable[dict] = booking.get("payments") or []
    pay_list = list(payments)
    if pay_list:
        text_at(44, ny, "RECORDED PAYMENTS", size=8, bold=True, color=(0.60, 0.43, 0.27))
        ny -= 16
        text_at(44, ny, "DATE", size=7, bold=True, color=(0.45, 0.40, 0.35))
        text_at(140, ny, "METHOD", size=7, bold=True, color=(0.45, 0.40, 0.35))
        text_at(260, ny, "REFERENCE / NOTE", size=7, bold=True, color=(0.45, 0.40, 0.35))
        text_at(468, ny, "AMOUNT", size=7, bold=True, color=(0.45, 0.40, 0.35))
        line(44, ny - 5, 568, ny - 5)
        ny -= 19
        for p in pay_list[:10]:
            if ny < 70:
                break
            text_at(44, ny, str(p.get("payment_date", "")), size=9)
            text_at(140, ny, str(p.get("method", "")), size=9)
            note_ref = " | ".join([s for s in (str(p.get("reference", "")), str(p.get("note", ""))) if s])[:36]
            text_at(260, ny, note_ref or "-", size=9)
            text_at(468, ny, fmt(float(p.get("amount") or 0)), size=9, bold=True)
            ny -= 16

    # Footer
    line(44, 52, 568, 52)
    text_at(
        44,
        36,
        f"Thank you for considering {brand_name}. Dates are reserved upon written confirmation and retainer receipt.",
        size=8,
        color=(0.45, 0.40, 0.35),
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
