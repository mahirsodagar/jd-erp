"""Academic Transcript + Statement of Marks PDFs (fpdf2).

Ports of the two printed documents the legacy PHP ERP produced from
`academics/aget.php`, re-laid out on the client's 2026-12-01 artwork
("transcript.html" / "Statement of Marks.html"):

- **Academic Transcript** — ONE sheet (216 x 303 mm trim) carrying
  EVERY semester of the program as a stack of Code / Course / Grade
  boxes sized to the program's semester count (six on the template;
  more than six flow to a second sheet), the candidate's name /
  registration number / centre / year span, the eight-band O..F grade
  system and the scrutiny / principal signature block.
- **Statement of Marks** (the marks card) — ONE SHEET PER YEAR OF
  STUDY (semesters 1+2 = Year I, 3+4 = Year II, ...) on the 234 x 321
  mm framed template: program + year, the candidate block, two fixed
  semester boxes, the same grade system and signature block.

Both print on the client's artwork, bundled in `transcript_assets/` as
RGBA overlays: the frame, logo lockup, "Since 1988" art, rules, the
principal's signature and the footer band are opaque; paper and the
watermark are transparent so the generator draws the watermark (and,
on the transcript, the semester boxes) itself. The principal's
signature is therefore part of the artwork — `Institute.signature` is
not used here.

Both score a subject on its marks alone (client rule 2026-11-24)::

    score = round((ia + ea) / (ia_max + ea_max) * 100)

Attendance is NOT part of the score — the legacy PHP folded present /
total into a 40 / 40 / 20 composite, which the client dropped. From
2026-11-24 to 2026-11-25 each row also printed an attendance %, and
the client then asked for that column to go too: neither document
mentions attendance any more. A subject with no IA or no EA on file
grades "NA". Both documents share the one grade scale below.

Only PUBLISHED marks appear. These are official documents handed to
the student, so a draft sheet never prints.
"""

from __future__ import annotations

import math
from pathlib import Path

from fpdf import FPDF

from apps.common.pdf_theme import safe

from .models import MarksEntry

_ASSETS = Path(__file__).resolve().parent / "transcript_assets"
#: Client artwork flattened to RGBA overlays (see the module docstring).
_TRANSCRIPT_OVERLAY = _ASSETS / "transcript-overlay.png"
_MARKS_CARD_OVERLAY = _ASSETS / "marks-card-overlay.png"

#: (lower bound, grade, grade points, printed range) — the grade system
#: printed on both documents (client template, 2026-11-27 / 2026-12-01):
#: eight bands, O at the top, P = exactly 40 %.
GRADE_SCALE = (
    (90, "O", "10", "90% and Above"),
    (80, "A+", "9", "80% to 89.99%"),
    (70, "A", "8", "70% to 79.99%"),
    (60, "B+", "7", "60% to 69.99%"),
    (50, "B", "6", "50% to 59.99%"),
    (41, "C", "5", "41% to 49.99%"),
    (40, "P", "4", "40%"),
    (0, "F", "0", "Below 40%"),
)
#: Older names; both documents grade on the one scale since 2026-12-01.
TRANSCRIPT_SCALE = MARKS_CARD_SCALE = GRADE_SCALE

#: Names in the signature block (from the client's templates); change
#: here when the scrutineer or principal changes.
SCRUTINISED_BY = "Suma M"
PRINCIPAL = "Babu Rajendra Prasadh R"
TRANSCRIPT_SCRUTINISED_BY = SCRUTINISED_BY
TRANSCRIPT_PRINCIPAL = PRINCIPAL
#: Footer fallbacks when `Institute.address` / phone / email are blank.
CAMPUS_ADDRESS = "#18, Edward House, Brigade Road, Bangalore - 560001, India."
CAMPUS_PHONE = "+91 80 22279927, +91 9901999903"
CAMPUS_EMAIL = "jdfashion@jdindia.com"

#: Artwork colours, sampled off the templates.
NAVY = (42, 86, 173)          # strips, box rules, footer band
GRADE_BLUE = (43, 77, 164)    # grade-system / signature-block text
LABEL_BLUE = (22, 81, 159)
PINK = (224, 18, 147)
TEXT = (35, 31, 32)
WATERMARK = (227, 237, 240)

#: Watermark: diagonal lines of the institute name under everything,
#: measured off the artwork. The lines butt against each other (no
#: blank bands between them — client, 2026-12-02): the vertical pitch
#: is just over one line of text divided by cos(angle).
_WM_ANGLE = 21.0      # degrees, rising to the right
_WM_PITCH = 3.9       # mm between lines, measured vertically
_WM_SIZE = 9.0        # pt (client 2026-12-03: smaller than the 12 pt first cut)
_WM_STAGGER = 13.7    # mm each line starts earlier than the last


# --- Scoring ------------------------------------------------------------

def marks_score(entry: MarksEntry) -> int | None:
    """IA + EA as a percentage of IA max + EA max, rounded half up; None
    when either mark is missing or the maxima are zero. Attendance plays
    no part — see the module docstring."""
    if entry.ia_marks is None or entry.ea_marks is None:
        return None
    max_total = float(entry.ia_max or 0) + float(entry.ea_max or 0)
    if not max_total:
        return None
    score = (float(entry.ia_marks) + float(entry.ea_marks)) / max_total * 100
    return int(score + 0.5) if score >= 0 else -int(-score + 0.5)


def grade_for(score: int | None, scale=GRADE_SCALE) -> str:
    if score is None or score < 0 or score > 100:
        return "NA"
    for lower, grade, *_ in scale:
        if score >= lower:
            return grade
    return "NA"


def _graded_entries(student, *, only_published: bool):
    qs = (MarksEntry.objects
          .filter(student=student)
          .select_related("subject", "semester")
          .order_by("semester__number", "subject__code"))
    if only_published:
        qs = qs.filter(published=True)
    return [(m, marks_score(m)) for m in qs]


def _row(m: MarksEntry, score: int | None) -> dict:
    return {
        "subject_code": m.subject.code,
        "subject_name": m.subject.name,
        "score": score,
        "grade": grade_for(score),
    }


# --- Document data ------------------------------------------------------

def _year_label(year) -> str:
    """'2024 - 2025' from an AcademicYear (its code when undated)."""
    if year is None:
        return ""
    if getattr(year, "start_date", None) and getattr(year, "end_date", None):
        return f"{year.start_date.year} - {year.end_date.year}"
    return year.code


def _program_span(start_year, program) -> str:
    """'2021 - 2024': intake year to the program's end, from
    `Program.duration_months` (six months a semester when unset)."""
    if start_year is None:
        return ""
    months = getattr(program, "duration_months", None) if program else None
    if not months and program is not None:
        months = 6 * program.semesters.count()
    if not months or not getattr(start_year, "start_date", None):
        return _year_label(start_year)
    first = start_year.start_date.year
    return f"{first} - {first + max(1, math.ceil(months / 12))}"


def _context(student) -> dict:
    """Program / campus / batch / year the document prints, from the
    live enrollment (or the newest one) with the application as the
    fallback, as the ID card does."""
    from apps.admissions.services import current_enrollment

    enrollment = current_enrollment(student)
    program = (enrollment.program if enrollment else None) or student.program
    institute = (program.institute if program else None) or student.institute
    campus = (enrollment.campus if enrollment else None) or student.campus
    batch = enrollment.batch if enrollment else None
    year = (
        (enrollment.academic_year if enrollment else None)
        or student.academic_year
    )
    intake = (batch.academic_year if batch else None) or year
    return {
        "institute": institute,
        "institute_name": institute.name if institute else "",
        "program": program,
        "program_name": program.name if program else "",
        "campus_name": (campus.city or campus.name) if campus else "",
        "batch_name": (batch.short_name or batch.name) if batch else "",
        "academic_year": year.code if year else "",
        "year_label": _year_label(year),
        "program_span": _program_span(intake, program),
        "registration_no": (student.registration_number
                            or student.application_form_id or ""),
        "student_name": (student.student_name or "").strip(),
    }


def year_of_semester(number: int) -> int:
    """Year of study a semester belongs to: two semesters per year."""
    return (int(number) + 1) // 2


def roman(n: int) -> str:
    out = ""
    for value, sym in ((10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        while n >= value:
            out += sym
            n -= value
    return out


def _empty_semester(n: int) -> dict:
    return {"semester_id": None, "semester_number": n,
            "semester_name": f"Semester {n}", "rows": []}


def transcript_document(student, *, only_published: bool = True) -> dict:
    """Graded semesters plus what each document prints:

    - `semesters`: the flat list of semesters with graded rows;
    - `boxes`: every semester the program defines (plus any graded
      one), in order — the transcript prints a box for each;
    - `years`: semesters grouped by year of study for the Statement of
      Marks, one entry per year that has at least one graded row (a
      defined semester with nothing published yet still gets its box).
    """
    ctx = _context(student)
    program = ctx.pop("program")
    by_num: dict[int, dict] = {}
    for m, score in _graded_entries(student, only_published=only_published):
        sem = m.semester
        bucket = by_num.setdefault(sem.number, {
            "semester_id": sem.id,
            "semester_number": sem.number,
            "semester_name": sem.name,
            "rows": [],
        })
        bucket["rows"].append(_row(m, score))
    ctx["semesters"] = [by_num[n] for n in sorted(by_num)]

    defined = set(by_num)
    if program is not None:
        defined |= set(program.semesters.values_list("number", flat=True))
    ctx["boxes"] = [by_num.get(n) or _empty_semester(n) for n in sorted(defined)]

    years: dict[int, dict] = {}
    for n in sorted(defined):
        y = year_of_semester(n)
        years.setdefault(y, {"year": y, "label": f"Year {roman(y)}",
                             "semesters": []})
        years[y]["semesters"].append(by_num.get(n) or _empty_semester(n))
    ctx["years"] = [
        y for y in years.values()
        if any(s["rows"] for s in y["semesters"])
    ]
    return ctx


def marks_card_document(student, *, only_published: bool = True) -> dict:
    """The Statement of Marks prints the same data, a year per sheet."""
    return transcript_document(student, only_published=only_published)


# --- Drawing helpers ----------------------------------------------------

def _tx(pdf: FPDF, baseline: float, text: str, *, x: float | None = None,
        center: float | None = None, right: float | None = None) -> None:
    """Put `text` with its baseline at `baseline`, left at `x`, centred
    on `center`, or ending at `right`."""
    text = safe(text)
    if center is not None:
        x = center - pdf.get_string_width(text) / 2
    elif right is not None:
        x = right - pdf.get_string_width(text)
    pdf.text(x or 0, baseline, text)


def _fit(pdf: FPDF, text: str, width: float) -> str:
    """Trim `text` with an ellipsis so it fits `width` in the current font."""
    text = safe(text)
    if pdf.get_string_width(text) <= width:
        return text
    while text and pdf.get_string_width(text + "...") > width:
        text = text[:-1]
    return text + "..."


def _font(pdf: FPDF, size: float, *, bold: bool = False,
          color: tuple[int, int, int] = TEXT) -> None:
    pdf.set_font("Helvetica", "B" if bold else "", size)
    pdf.set_text_color(*color)


def _page(pdf: FPDF, overlay: Path, watermark: str,
          clip: tuple[float, float, float, float]) -> None:
    """New sheet: watermark lines across `clip` (x, y, w, h — the paper
    inside the frame), then the client's artwork over them."""
    pdf.add_page()
    _font(pdf, _WM_SIZE, color=WATERMARK)
    unit = watermark + "   "
    unit_w = max(pdf.get_string_width(unit), 1.0)
    x0, y0, w, h = clip
    # Long enough to cross the sheet from an anchor left of the page;
    # each line starts a little earlier so the words do not stack in
    # columns.
    line = unit * (int((w + 60.0) / unit_w) + 3)
    rad = math.radians(_WM_ANGLE)
    rise = math.tan(rad) * (w + 60.0)
    # Every line passes through (left, y) at the same slope; the
    # stagger slides the text back ALONG the line (not horizontally —
    # a horizontal shift of a rotated anchor moves the line sideways
    # too, which left blank bands wherever the stagger wrapped).
    # DO NOT revert to a horizontal anchor shift: that is the bug the
    # client reported on 2026-12-02 (restored after commit 2843c58
    # undid this).
    left = x0 - 25.0
    y, i = y0, 0
    with pdf.rect_clip(x0, y0, w, h):
        while y < y0 + h + rise:
            back = (i * _WM_STAGGER) % unit_w
            ax, ay = left - back * math.cos(rad), y + back * math.sin(rad)
            with pdf.rotation(_WM_ANGLE, ax, ay):
                pdf.text(ax, ay, line)
            y += _WM_PITCH
            i += 1
    if overlay.is_file():
        pdf.image(str(overlay), x=0, y=0, w=pdf.w, h=pdf.h)


def _footer_text(institute) -> tuple[str, str, str]:
    address = " ".join(
        line.strip() for line in (getattr(institute, "address", "") or "").splitlines()
        if line.strip()
    ) or CAMPUS_ADDRESS
    phone = getattr(institute, "phone", "") or CAMPUS_PHONE
    email = getattr(institute, "email", "") or CAMPUS_EMAIL
    return address, phone, email


def _rows_layout(count: int, avail: float, pitch: float, size: float):
    """Row pitch and font size for `count` rows in `avail` mm: the
    template pitch, shrinking (then the font) when a semester carries
    more subjects than the template spacing fits."""
    if not count:
        return pitch, size
    p = min(pitch, avail / count)
    s = size if p >= pitch * 0.85 else max(5.0, size * p / (pitch * 0.85))
    return p, s


# =======================================================================
# Academic Transcript — 216 x 303 mm, every semester on one sheet
# =======================================================================

TR_W, TR_H = 216.0, 303.0
#: Box columns: code | course | grade; the stack's top and bottom.
_R_X0, _R_X1, _R_X2, _R_X3 = 14.6, 48.5, 182.7, 204.2
_R_TOP, _R_BOTTOM = 72.3, 255.0
_R_STRIP_H = 6.2
_R_ROW_PITCH = 4.6
_R_ROW_SIZE = 8.5
_R_PER_SHEET = 6
#: Grade-system rows: the artwork's rule under each row (text sits on it).
_R_GRADE_RULES = (268.4, 270.9, 273.2, 275.7, 278.0, 280.4, 283.1, 285.4)


def _r_header(pdf: FPDF, doc: dict) -> None:
    _font(pdf, 13, bold=True, color=NAVY)
    _tx(pdf, 40.6, _fit(pdf, doc["program_name"].upper(), 180), center=TR_W / 2)
    _font(pdf, 13, bold=True, color=PINK)
    _tx(pdf, 50.4, "ACADEMIC TRANSCRIPT", center=TR_W / 2)

    _font(pdf, 9, bold=True, color=NAVY)
    _tx(pdf, 61.85, "Name of the Candidate:", x=15.15)
    _font(pdf, 8.5, bold=True, color=TEXT)
    _tx(pdf, 61.85, _fit(pdf, doc["student_name"].upper(), 138), x=63.8)

    _font(pdf, 9, bold=True, color=NAVY)
    _tx(pdf, 67.9, "Registration No.", x=14.8)
    _tx(pdf, 67.9, ":", x=47.5)
    _tx(pdf, 67.9, "Centre", x=103.7)
    _tx(pdf, 67.9, ":", x=116.3)
    _tx(pdf, 67.9, "Year:", x=167.0)
    _font(pdf, 8.5, bold=True, color=TEXT)
    _tx(pdf, 67.9, _fit(pdf, doc["registration_no"], 50), x=51.1)
    _tx(pdf, 67.9, _fit(pdf, doc["campus_name"], 44), x=120.5)
    _tx(pdf, 67.9, _fit(pdf, doc["program_span"], 24), x=179.6)


def _r_box(pdf: FPDF, sem: dict, top: float, bottom: float) -> None:
    """One navy-headed box; the column headings sit in the strip."""
    pdf.set_draw_color(*NAVY)
    pdf.set_line_width(0.25)
    pdf.set_fill_color(*NAVY)
    pdf.rect(_R_X0, top, _R_X3 - _R_X0, _R_STRIP_H, style="F")
    pdf.rect(_R_X0, top, _R_X3 - _R_X0, bottom - top)
    strip_bottom = top + _R_STRIP_H
    pdf.line(_R_X1, strip_bottom, _R_X1, bottom)
    pdf.line(_R_X2, strip_bottom, _R_X2, bottom)

    base = strip_bottom - 1.9
    _font(pdf, 8.5, bold=True, color=(255, 255, 255))
    _tx(pdf, base, "Subject code", x=_R_X0 + 2.3)
    _tx(pdf, base, "Course", x=_R_X1 + 2.5)
    _tx(pdf, base, "Grade", center=(_R_X2 + _R_X3) / 2)
    _font(pdf, 10, bold=True, color=(255, 255, 255))
    _tx(pdf, base, f"SEMESTER {sem['semester_number']}", center=(_R_X1 + _R_X2) / 2)

    rows = sem["rows"]
    if not rows:
        return
    pitch, size = _rows_layout(len(rows), bottom - strip_bottom - 1.2,
                               _R_ROW_PITCH, _R_ROW_SIZE)
    baseline = strip_bottom + 4.3 - (_R_ROW_PITCH - pitch) * 0.5
    for r in rows:
        _font(pdf, size, color=TEXT)
        _tx(pdf, baseline, _fit(pdf, r["subject_code"], _R_X1 - _R_X0 - 5.0),
            x=_R_X0 + 3.8)
        _tx(pdf, baseline, _fit(pdf, r["subject_name"], _R_X2 - _R_X1 - 7.0),
            x=_R_X1 + 5.2)
        _tx(pdf, baseline, r["grade"], center=(_R_X2 + _R_X3) / 2)
        baseline += pitch


def _r_bottom(pdf: FPDF, institute) -> None:
    """Grade system (left), principal (centre), scrutineer (right) and
    the footer line — the rules, signature and band are artwork."""
    _font(pdf, 5, bold=True, color=GRADE_BLUE)
    _tx(pdf, 262.1, "GRADE SYSTEM", x=23.2)
    _font(pdf, 3.2, bold=True, color=(255, 255, 255))
    _tx(pdf, 265.0, "Grade", center=18.6)
    _tx(pdf, 265.0, "Range", x=23.9)
    _tx(pdf, 265.0, "Grade Points", x=38.6)
    _font(pdf, 3.2, color=GRADE_BLUE)
    for rule, (_lower, grade, points, label) in zip(_R_GRADE_RULES, GRADE_SCALE):
        _tx(pdf, rule - 0.7, grade, center=18.6)
        _tx(pdf, rule - 0.7, label, x=23.9)
        _tx(pdf, rule - 0.7, points, center=43.0)

    _font(pdf, 5.8, bold=True, color=GRADE_BLUE)
    _tx(pdf, 268.0, "Scrutinised by", x=144.6)
    _font(pdf, 5.8, color=GRADE_BLUE)
    _tx(pdf, 273.5, "Signature  :", x=144.6)
    _tx(pdf, 281.2, "Name :", x=144.6)
    _font(pdf, 7.3, bold=True, color=LABEL_BLUE)
    _tx(pdf, 281.3, SCRUTINISED_BY, x=162.8)

    _font(pdf, 6.8, bold=True, color=GRADE_BLUE)
    _tx(pdf, 277.1, PRINCIPAL, center=93.2)
    _font(pdf, 6.8, color=GRADE_BLUE)
    _tx(pdf, 282.0, "Principal", center=93.2)

    address, phone, email = _footer_text(institute)
    _font(pdf, 6.4, color=(255, 255, 255))
    text = f"Corporate Office :  {address}         Tel:  {phone}.        e-mail : {email}"
    _tx(pdf, 293.4, _fit(pdf, text, TR_W - 24), center=TR_W / 2)


def _r_sheet(pdf: FPDF, doc: dict, boxes: list[dict], watermark: str,
             *, note: str = "") -> None:
    _page(pdf, _TRANSCRIPT_OVERLAY, watermark, (6.5, 6.5, TR_W - 13.0, TR_H - 13.0))
    _r_header(pdf, doc)
    # The stack always fills the template's area. Boxes share it by
    # row count (five rows, the template's capacity, at the least), so
    # a crowded semester grows instead of shrinking its rows while the
    # others keep the template pitch.
    weights = [max(len(sem["rows"]), 5) for sem in boxes]
    body = _R_BOTTOM - _R_TOP - _R_STRIP_H * len(boxes)
    top = _R_TOP
    for sem, weight in zip(boxes, weights):
        bottom = top + _R_STRIP_H + body * weight / sum(weights)
        _r_box(pdf, sem, top, bottom)
        top = bottom
    if note:
        pdf.set_font("Helvetica", "I", 8)
        pdf.set_text_color(90, 90, 90)
        _tx(pdf, _R_TOP + _R_STRIP_H + 12.0, note, center=(_R_X1 + _R_X2) / 2)
    _r_bottom(pdf, doc["institute"])


def render_transcript_pdf(student, *, only_published: bool = True) -> bytes:
    """Every semester the program defines, boxed on one sheet (two
    sheets of equal count when there are more than six)."""
    doc = transcript_document(student, only_published=only_published)
    watermark = safe(doc["institute_name"]).upper() or "JD INSTITUTE"
    boxes = doc["boxes"] or [_empty_semester(1), _empty_semester(2)]

    pdf = FPDF(orientation="P", unit="mm", format=(TR_W, TR_H))
    pdf.set_margins(0, 0, 0)
    pdf.set_auto_page_break(False)
    pdf.set_title("Academic Transcript")

    sheets = math.ceil(len(boxes) / _R_PER_SHEET)
    per = math.ceil(len(boxes) / sheets)
    note = "" if doc["semesters"] else "No published marks on record."
    for i in range(sheets):
        _r_sheet(pdf, doc, boxes[i * per:(i + 1) * per], watermark,
                 note=note if i == 0 else "")
    return bytes(pdf.output())


# =======================================================================
# Statement of Marks — 234 x 321 mm, one sheet per year of study
# =======================================================================

T_PAGE_W, T_PAGE_H = 234.0, 321.0
#: Box columns: code | course | grade.
_T_X0, _T_X1, _T_X2, _T_X3 = 22.6, 56.4, 190.6, 212.1
_T_STRIP_H = 6.7      # navy "SEMESTER n" strip
_T_HEAD_H = 6.5       # Subject code / Course / Grade header band
_T_ROW_PITCH = 5.45   # row baseline pitch at the template's five rows
_T_ROW_SIZE = 7.6
#: (top, bottom) of the two semester boxes on a sheet.
_T_BOXES = ((105.1, 166.3), (166.3, 238.6))


def _t_header(pdf: FPDF, doc: dict, title: str) -> None:
    _font(pdf, 13, bold=True, color=(3, 91, 168))
    _tx(pdf, 63.5, _fit(pdf, title, T_PAGE_W - 40), center=T_PAGE_W / 2)
    _font(pdf, 15, bold=True, color=PINK)
    _tx(pdf, 75.6, "STATEMENT OF MARKS", center=T_PAGE_W / 2)

    def label(x, baseline, text):
        _font(pdf, 8.5, bold=True, color=LABEL_BLUE)
        _tx(pdf, baseline, text, x=x)

    def value(x, baseline, text, width):
        _font(pdf, 8, color=TEXT)
        _tx(pdf, baseline, _fit(pdf, text, width), x=x)

    label(22.6, 88.7, "Name of the Candidate :")
    value(72.7, 87.6, doc["student_name"].upper(), 139)
    label(22.6, 100.2, "Registration No.")
    label(57.5, 100.2, ":")
    value(61.7, 99.1, doc["registration_no"], 47)
    label(110.2, 100.2, "Centre")
    label(123.3, 100.2, ":")
    value(127.9, 99.1, doc["campus_name"], 40)
    label(168.8, 100.2, "Year")
    label(178.0, 100.2, ":")
    value(182.0, 99.1, doc["year_label"], 30)


def _t_semester_box(pdf: FPDF, sem: dict, top: float, bottom: float) -> None:
    """Text for one of the artwork's fixed boxes: strip title, column
    headings, then the rows (no horizontal rules between them)."""
    head_bottom = top + _T_STRIP_H + _T_HEAD_H
    _font(pdf, 9.5, bold=True, color=(255, 255, 255))
    _tx(pdf, top + 5.0, f"SEMESTER {sem['semester_number']}",
        center=(_T_X0 + _T_X3) / 2)
    _font(pdf, 7.6, bold=True, color=(0, 79, 159))
    head_base = head_bottom - 1.9
    _tx(pdf, head_base, "Subject code", x=_T_X0 + 4.0)
    _tx(pdf, head_base, "Course", x=_T_X1 + 4.0)
    _tx(pdf, head_base, "Grade", center=(_T_X2 + _T_X3) / 2)

    rows = sem["rows"]
    if not rows:
        return
    pitch, size = _rows_layout(len(rows), bottom - head_bottom - 2.0,
                               _T_ROW_PITCH, _T_ROW_SIZE)
    # First baseline sits a little lower than one pitch (template: 10.8
    # mm under the header rule at the 5.45 pitch).
    baseline = head_bottom + min(10.8, pitch + 2.0) - (_T_ROW_PITCH - pitch) * 0.4
    for r in rows:
        _font(pdf, size, color=TEXT)
        _tx(pdf, baseline, _fit(pdf, r["subject_code"], _T_X1 - _T_X0 - 6),
            x=_T_X0 + 4.0)
        _tx(pdf, baseline, _fit(pdf, r["subject_name"], _T_X2 - _T_X1 - 8),
            x=_T_X1 + 4.0)
        _font(pdf, size, color=(0, 0, 0))
        _tx(pdf, baseline, r["grade"], center=(_T_X2 + _T_X3) / 2)
        baseline += pitch


def _t_bottom_block(pdf: FPDF, institute) -> None:
    """Grade system (left), principal (centre), scrutineer (right) and
    the footer line at the artwork's fixed positions."""
    x = (22.6, 34.2, 55.2, 72.3)
    top, head_h, pitch = 262.0, 4.3, 3.56
    _font(pdf, 7.5, bold=True, color=LABEL_BLUE)
    _tx(pdf, 260.9, "GRADE SYSTEM", center=47.5)
    _font(pdf, 4.6, bold=True, color=(255, 255, 255))
    _tx(pdf, top + 3.1, "Grade", center=(x[0] + x[1]) / 2)
    _tx(pdf, top + 3.1, "Range", x=x[1] + 1.9)
    _tx(pdf, top + 3.1, "Grade Points", x=x[2] + 2.3)
    _font(pdf, 4.8, color=LABEL_BLUE)
    y = top + head_h
    for _lower, grade, points, label in GRADE_SCALE:
        y += pitch
        _tx(pdf, y - 1.0, grade, center=(x[0] + x[1]) / 2)
        _tx(pdf, y - 1.0, label, x=x[1] + 1.9)
        _tx(pdf, y - 1.0, points, center=(x[2] + x[3]) / 2)

    _font(pdf, 7.5, bold=True, color=LABEL_BLUE)
    _tx(pdf, 271.8, "Scrutinised by", x=145.8)
    _font(pdf, 7, color=LABEL_BLUE)
    _tx(pdf, 278.5, "Signature  :", x=145.8)
    _tx(pdf, 288.0, "Name :", x=145.8)
    _font(pdf, 7.7, bold=True, color=LABEL_BLUE)
    _tx(pdf, 287.6, SCRUTINISED_BY, x=171.5)

    _font(pdf, 7.2, bold=True, color=LABEL_BLUE)
    _tx(pdf, 289.5, PRINCIPAL, center=116.5)
    _font(pdf, 6.8, color=LABEL_BLUE)
    _tx(pdf, 294.4, "Principal", center=116.5)

    address, phone, email = _footer_text(institute)
    _font(pdf, 6, color=(255, 255, 255))
    text = f"Campus :  {address}         Tel:  {phone}.        e-mail : {email}"
    _tx(pdf, 305.9, _fit(pdf, text, T_PAGE_W - 42), center=T_PAGE_W / 2)


def _t_sheet(pdf: FPDF, doc: dict, year: dict, watermark: str) -> None:
    _page(pdf, _MARKS_CARD_OVERLAY, watermark,
          (13.6, 13.6, T_PAGE_W - 27.2, T_PAGE_H - 27.2))
    title = f"{safe(doc['program_name']).upper()} - {year['label']}"
    _t_header(pdf, doc, title)
    for sem, (top, bottom) in zip(year["semesters"], _T_BOXES):
        _t_semester_box(pdf, sem, top, bottom)
    _t_bottom_block(pdf, doc["institute"])


class NoTranscriptYear(LookupError):
    """The requested year of study has no published marks."""


def render_marks_card_pdf(student, *, only_published: bool = True,
                          year: int | None = None) -> bytes:
    """One sheet per year of study with published marks; `year` limits
    the PDF to that year's sheet (NoTranscriptYear when it has none)."""
    doc = marks_card_document(student, only_published=only_published)
    watermark = safe(doc["institute_name"]).upper() or "JD INSTITUTE"
    years = doc["years"]
    if year is not None:
        years = [y for y in years if y["year"] == year]
        if not years:
            raise NoTranscriptYear(year)

    pdf = FPDF(orientation="P", unit="mm", format=(T_PAGE_W, T_PAGE_H))
    pdf.set_margins(0, 0, 0)
    pdf.set_auto_page_break(False)
    pdf.set_title("Statement of Marks")

    if not years:
        # Nothing published: a blank Year I sheet with a note.
        empty = {"year": 1, "label": "Year I",
                 "semesters": [_empty_semester(1), _empty_semester(2)]}
        _t_sheet(pdf, doc, empty, watermark)
        pdf.set_font("Helvetica", "I", 8)
        pdf.set_text_color(90, 90, 90)
        _tx(pdf, 140.0, "No published marks on record.",
            center=(_T_X0 + _T_X3) / 2)
    for y in years:
        _t_sheet(pdf, doc, y, watermark)

    return bytes(pdf.output())
