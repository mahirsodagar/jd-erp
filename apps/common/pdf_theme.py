"""Shared furniture for the printed student documents (fpdf2).

The fee receipt and the fee undertaking are two halves of the same
stationery set: same institute letterhead off `master.Institute`, same
program-policy page on the back, same Latin-1 constraint from fpdf2's
built-in Helvetica. This module owns those pieces so the two renderers
cannot drift apart.

Page geometry is A4 portrait with 15mm side margins throughout.
"""

from __future__ import annotations

from pathlib import Path

from fpdf import FPDF

from .program_policies import SIGNATORIES

#: The policy page and document titles are set in a serif face, the body
#: in sans — the browser defaults the printed stationery was rendered
#: with. Times is built into fpdf2, so this costs no embedded font.
SERIF = "Times"
SANS = "Helvetica"

MARGIN = 15.0
PAGE_W = 210.0
BODY_W = PAGE_W - 2 * MARGIN  # 180mm

#: The magenta used for the UNDERTAKING banner, sampled from the printed
#: stationery.
BRAND_MAGENTA = (194, 24, 91)

_UNICODE_FALLBACKS = {
    "–": "-",   # en dash
    "—": "-",   # em dash
    "‘": "'",   # left single quote
    "’": "'",   # right single quote
    "“": '"',   # left double quote
    "”": '"',   # right double quote
    "…": "...", # ellipsis
    "•": "-",   # bullet
    "₹": "INR ",  # rupee sign — fpdf2 built-in fonts are Latin-1
}


def safe(text) -> str:
    """Coerce arbitrary user-supplied strings to Latin-1 by replacing
    common Unicode punctuation. fpdf2's built-in Helvetica is Latin-1
    only; for full Unicode we'd need to ship a TTF."""
    if text is None:
        return ""
    s = str(text)
    for k, v in _UNICODE_FALLBACKS.items():
        s = s.replace(k, v)
    return s.encode("latin-1", "replace").decode("latin-1")


def fit(pdf: FPDF, text: str, width: float) -> str:
    """Trim `text` (adding an ellipsis) until it fits `width`. Table
    cells are single-line by design — a 40-character bank name must not
    push the row into the next column."""
    text = safe(text)
    usable = width - 2
    if pdf.get_string_width(text) <= usable:
        return text
    while text and pdf.get_string_width(text + "...") > usable:
        text = text[:-1]
    return text + "..." if text else ""


def rule(pdf: FPDF, gap_before: float = 2.0, gap_after: float = 2.0) -> None:
    pdf.ln(gap_before)
    pdf.set_draw_color(190, 190, 190)
    y = pdf.get_y()
    pdf.line(MARGIN, y, PAGE_W - MARGIN, y)
    pdf.set_draw_color(0, 0, 0)
    pdf.ln(gap_after)


# --- Letterhead --------------------------------------------------------

def image_path(field) -> str | None:
    """A FileField's local path, or None when unset/missing.

    Guarded because the file can be absent on a fresh environment (media
    isn't in the repo) and a storage backend need not expose `.path` at
    all — a document must still render without its artwork.
    """
    if not field:
        return None
    try:
        path = Path(field.path)
    except (NotImplementedError, ValueError):
        return None
    return str(path) if path.is_file() else None


def logo_path(institute) -> str | None:
    return image_path(getattr(institute, "logo", None))


def signature_path(institute) -> str | None:
    return image_path(getattr(institute, "signature", None))


def prints_right(institute) -> bool:
    """True for the stationery variant that sets the address opposite the
    logo. It also drives the right-aligned name rows on the receipt —
    the two travel together on the printed JD School of Design forms."""
    from apps.master.models import Institute

    return (
        getattr(institute, "letterhead_placement", "")
        == Institute.LetterheadPlacement.RIGHT
    )


def _address_lines(obj) -> list[str]:
    return [
        ln.strip()
        for ln in (getattr(obj, "address", "") or "").splitlines()
        if ln.strip()
    ]


def letterhead_lines(institute, campus=None) -> list[str]:
    """Address block as printed: title, address lines, phone, email,
    GSTIN. Every part is optional — a blank institute yields [].

    With a `campus` that has an address on file (client 2026-12-02:
    receipts and the Fee Payment Schedule carry the student's centre
    address), the centre's address, phone and GSTIN replace the
    institute's corporate ones; the institute's e-mail stays, and the
    "Corporate Center" title is dropped since the block is no longer
    the corporate one. A campus without an address falls back to the
    institute block unchanged, so the legacy stationery keeps printing
    until each centre's address is filled in."""
    campus_lines = _address_lines(campus) if campus is not None else []
    lines: list[str] = []
    if campus_lines:
        lines += campus_lines
        phone = (getattr(campus, "phone", "") or "").strip() \
            or (getattr(institute, "phone", "") or "")
        gstin = (getattr(campus, "gstin", "") or "").strip() \
            or (getattr(institute, "gstin", "") or "")
    else:
        if getattr(institute, "letterhead_title", ""):
            lines.append(institute.letterhead_title)
        lines += _address_lines(institute)
        phone = getattr(institute, "phone", "") or ""
        gstin = getattr(institute, "gstin", "") or ""
    if phone:
        lines.append(f"M: {phone}")
    if getattr(institute, "email", ""):
        lines.append(f"E: {institute.email}")
    if gstin:
        lines.append(f"GSTIN: {gstin}")
    return lines


def draw_letterhead_block(pdf: FPDF, institute, *, x: float, y: float,
                          width: float = 90.0, align: str = "R",
                          size: float = 8.5, line_h: float | None = None,
                          color: tuple[int, int, int] = (60, 60, 60),
                          campus=None) -> float:
    """Draw the address block at (x, y). Returns the y below it.
    `campus` swaps in the centre's address (see `letterhead_lines`)."""
    pdf.set_font("Helvetica", "", size)
    pdf.set_text_color(*color)
    if line_h is None:
        line_h = size * 0.53
    for line in letterhead_lines(institute, campus):
        pdf.set_xy(x, y)
        pdf.cell(width, line_h, safe(line), align=align)
        y += line_h
    pdf.set_text_color(0, 0, 0)
    return y


def draw_logo(pdf: FPDF, institute, *, x: float, y: float,
              height: float = 16.0, fallback_width: float = 90.0) -> float:
    """Logo at (x, y), falling back to the institute name in bold when
    no usable image is on file. Returns the y below whatever was drawn.
    """
    if path := logo_path(institute):
        try:
            pdf.image(path, x=x, y=y, h=height)
            return y + height
        except Exception:  # noqa: BLE001 — a corrupt logo must not 500 the document
            pass
    pdf.set_xy(x, y)
    pdf.set_font("Helvetica", "B", 13)
    pdf.multi_cell(fallback_width, 6, safe(getattr(institute, "name", "")))
    return pdf.get_y()


# --- Policy page (page 2 of both documents) ----------------------------

def bullet(pdf: FPDF, x: float, line_h: float, size: float = 1.2) -> None:
    """A filled dot at `x` on the current line. Drawn, not typed:
    Helvetica's built-in encoding is Latin-1 and has no U+2022."""
    pdf.set_fill_color(0, 0, 0)
    pdf.ellipse(x, pdf.get_y() + line_h / 2 - size / 2, size, size, style="F")


#: Policy page type: body size, line height, and the bullet indents
#: (first and second level) in from the margin.
_POLICY_SIZE = 8.2
_POLICY_LINE_H = 4.6
_POLICY_INDENT = 8.0
_POLICY_INDENT2 = 22.0


def _policy_bullet(pdf: FPDF, lead: str, rest: str, *, indent: float) -> None:
    """`-  Lead: rest` as one plain run of text, indented `indent` mm in
    from the margin and wrapping to the right margin."""
    text = f"{lead} {rest}".strip() if lead else rest
    pdf.set_x(MARGIN + indent)
    pdf.set_font("Helvetica", "", _POLICY_SIZE)
    pdf.multi_cell(BODY_W - indent, _POLICY_LINE_H, "-  " + safe(text),
                   new_x="LMARGIN", new_y="NEXT")


def bullet_dot(pdf: FPDF, cx: float, cy: float, radius: float = 0.51) -> None:
    """A filled dot centred on (cx, cy) — the bullet glyph of the JD
    School of Design stationery, drawn because Helvetica has no U+2022."""
    pdf.set_fill_color(0, 0, 0)
    pdf.ellipse(cx - radius, cy - radius, radius * 2, radius * 2, style="F")


def draw_rich_line(pdf: FPDF, segments: list[tuple[str, str]], *,
                   x: float, y: float, max_w: float, size: float,
                   line_h: float, family: str = SANS) -> float:
    """Inline-styled text — `[(text, style), ...]` with style "" or "B" —
    word-wrapped inside `max_w` from (x, y). Returns the y below the last
    line. Built-in fonts only, so the text goes through `safe()`."""
    pdf.set_text_color(0, 0, 0)
    words: list[tuple[str, str, float]] = []
    for text, style in segments:
        pdf.set_font(family, style, size)
        for word in safe(text).split():
            words.append((word, style, pdf.get_string_width(word)))
    pdf.set_font(family, "", size)
    space_w = pdf.get_string_width(" ")
    cell_h = size * 0.441  # 1.25 em in mm

    lines: list[list[tuple[str, str, float]]] = [[]]
    cur_w = 0.0
    for word in words:
        needed = word[2] if not lines[-1] else space_w + word[2]
        if lines[-1] and cur_w + needed > max_w:
            lines.append([word])
            cur_w = word[2]
        else:
            lines[-1].append(word)
            cur_w += needed

    for line in lines:
        cur_x = x
        for i, (text, style, w) in enumerate(line):
            if i:
                cur_x += space_w
            pdf.set_font(family, style, size)
            pdf.set_xy(cur_x, y)
            pdf.cell(w, cell_h, text)
            cur_x += w
        y += line_h
    return y


#: JD School of Design policy page: left margin, bullet / text x for the
#: two levels, right text limit and line step — all measured off the
#: client's 2026 receipt (converted from points).
_SD_P2_LEFT = 13.25
_SD_P2_BULLET = 21.17
_SD_P2_TEXT = 23.81
_SD_P2_SUB_BULLET = 31.75
_SD_P2_SUB_TEXT = 34.40
_SD_P2_RIGHT = 196.77
_SD_P2_BOX_W = 183.55
_SD_P2_STEP = 4.38
_SD_P2_TITLE_Y = 19.77


def _draw_policy_blocks_sd(pdf: FPDF, blocks: list[tuple]) -> float:
    """The policy page as the JD School of Design prints it: Times
    headings, dot bullets with the lead-in in bold, a shaded Note strip.
    Returns the y below the last block."""
    y = _SD_P2_TITLE_Y
    prev = ""
    for block in blocks:
        kind, args = block[0], block[1:]
        if kind == "h1":
            pdf.set_font(SERIF, "B", 10.56)
            pdf.set_xy(0, y)
            pdf.cell(PAGE_W, 4.6, safe(args[0]), align="C")
            y += 11.55
        elif kind == "sub":
            y -= 6.0
            pdf.set_font(SANS, "", 7.56)
            pdf.set_text_color(84, 84, 84)
            pdf.set_xy(0, y)
            pdf.cell(PAGE_W, 3.5, safe(args[0]), align="C")
            pdf.set_text_color(0, 0, 0)
            y += 6.0
        elif kind == "h2":
            if prev in ("li", "li2"):
                y += 2.33
            elif prev == "note":
                y += 3.17
            pdf.set_font(SERIF, "B", 9)
            pdf.set_xy(_SD_P2_LEFT, y)
            pdf.cell(_SD_P2_RIGHT - _SD_P2_LEFT, 3.9, safe(args[0]))
            y += 5.37
        elif kind == "h3":
            if prev in ("li", "li2"):
                y += 0.78
            pdf.set_font(SERIF, "B", 8.04)
            pdf.set_xy(_SD_P2_LEFT, y)
            pdf.cell(_SD_P2_RIGHT - _SD_P2_LEFT, 3.7, safe(args[0]))
            y += 5.32
        elif kind == "p":
            pdf.set_font(SANS, "", 9)
            pdf.set_xy(_SD_P2_LEFT, y)
            pdf.cell(_SD_P2_RIGHT - _SD_P2_LEFT, 3.9, safe(args[0]))
            y += 5.77
        elif kind == "note":
            lead, rest = args
            y += 0.53
            box_h = 5.62
            pdf.set_fill_color(248, 248, 248)
            pdf.rect(_SD_P2_LEFT, y, _SD_P2_BOX_W, box_h, style="F")
            pdf.set_fill_color(204, 204, 204)
            pdf.rect(_SD_P2_LEFT, y, 0.53, box_h, style="F")
            draw_rich_line(
                pdf, [(lead + " ", "B"), (rest, "")],
                x=_SD_P2_LEFT + 2.14, y=y + 1.27,
                max_w=_SD_P2_BOX_W - 4.3, size=7.56, line_h=3.5,
            )
            y += box_h
        elif kind in ("li", "li2"):
            if kind == "li":
                lead, rest = args
                bx, tx = _SD_P2_BULLET, _SD_P2_TEXT
            else:
                lead, rest = "", args[0]
                bx, tx = _SD_P2_SUB_BULLET, _SD_P2_SUB_TEXT
                if prev == "li":
                    y += 0.49
            segments = ([(lead + " ", "B")] if lead else []) + [(rest, "")]
            bullet_dot(pdf, bx, y + 1.75)
            y = draw_rich_line(pdf, segments, x=tx, y=y,
                               max_w=_SD_P2_RIGHT - tx, size=8.04,
                               line_h=_SD_P2_STEP)
        prev = kind
    return y


def draw_policy_page(pdf: FPDF, blocks: list[tuple], *,
                     signature: str | None = None,
                     signatures: bool = True,
                     styled: bool = False) -> None:
    """Render a `program_policies` document on a fresh page, followed by
    the three signature boxes.

    `signature` is a path to the authorised signatory's image, drawn in
    the first box. The student and parent boxes are always left empty to
    be signed by hand.

    `signatures=False` omits the boxes altogether and closes the page
    with a rule instead — the fee receipt, which is issued, not signed.

    `styled=True` draws the JD School of Design typography (dot bullets,
    bold lead-ins, shaded note) at the measured positions of the client's
    receipt; the wording is the same `blocks` either way.

    Block kinds are documented in `apps.common.program_policies`.
    """
    pdf.add_page()
    if styled:
        y = _draw_policy_blocks_sd(pdf, blocks) + 0.7
        pdf.set_fill_color(204, 204, 204)
        pdf.rect(_SD_P2_LEFT, y, _SD_P2_RIGHT - _SD_P2_LEFT, 0.26, style="F")
        pdf.set_y(y + 3)
        if not signatures:
            return
        pdf.ln(4)
        _draw_signature_boxes(pdf, signature)
        return
    for block in blocks:
        kind, args = block[0], block[1:]
        if kind == "h1":
            pdf.set_font(SERIF, "B", 12)
            pdf.cell(0, 8, safe(args[0]), align="C", new_x="LMARGIN", new_y="NEXT")
        elif kind == "sub":
            pdf.set_font(SERIF, "B", 9)
            pdf.cell(0, 6, safe(args[0]), align="C", new_x="LMARGIN", new_y="NEXT")
        elif kind == "h2":
            pdf.ln(2)
            pdf.set_x(MARGIN)
            pdf.set_font(SERIF, "B", 9.5)
            pdf.multi_cell(0, 5, safe(args[0]), new_x="LMARGIN", new_y="NEXT")
        elif kind == "h3":
            pdf.set_x(MARGIN)
            pdf.set_font(SERIF, "B", 8.5)
            pdf.multi_cell(0, 5, safe(args[0]), new_x="LMARGIN", new_y="NEXT")
        elif kind == "p":
            pdf.set_x(MARGIN)
            pdf.set_font("Helvetica", "", _POLICY_SIZE)
            pdf.multi_cell(BODY_W, _POLICY_LINE_H, safe(args[0]),
                           new_x="LMARGIN", new_y="NEXT")
        elif kind == "note":
            # `Note:` bold, the rest regular on the same line.
            lead, rest = args
            pdf.set_x(MARGIN)
            pdf.set_font("Helvetica", "B", _POLICY_SIZE)
            lead_w = pdf.get_string_width(safe(lead)) + 1.5
            pdf.cell(lead_w, 5, safe(lead))
            pdf.set_font("Helvetica", "", _POLICY_SIZE)
            pdf.multi_cell(BODY_W - lead_w, 5, safe(rest),
                           new_x="LMARGIN", new_y="NEXT")
        elif kind == "li":
            lead, rest = args
            _policy_bullet(pdf, lead, rest, indent=_POLICY_INDENT)
        elif kind == "li2":
            _policy_bullet(pdf, "", args[0], indent=_POLICY_INDENT2)

    if not signatures:
        rule(pdf, gap_before=3.0)
        return

    pdf.ln(4)
    _draw_signature_boxes(pdf, signature)


def _draw_signature_boxes(pdf: FPDF, signature: str | None) -> None:
    w = BODY_W / len(SIGNATORIES)
    pdf.set_font("Helvetica", "B", 8.5)
    for name in SIGNATORIES:
        pdf.cell(w, 8, safe(name), border=1, align="C")
    pdf.ln(8)
    box_h = 16.0
    box_top = pdf.get_y()
    for _ in SIGNATORIES:
        pdf.cell(w, box_h, "", border=1)
    pdf.ln(box_h)

    if signature:
        try:
            # Inset so the ink never touches the box rule, and capped by
            # width as well as height so a wide scan cannot bleed out.
            pdf.image(signature, x=MARGIN + 4, y=box_top + 2,
                      w=min(w - 8, 40), h=box_h - 4, keep_aspect_ratio=True)
        except Exception:  # noqa: BLE001 — a bad signature file must not 500 the document
            pass
