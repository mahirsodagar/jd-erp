"""Receipt PDF renderer (fpdf2). Pure Python — works on PA free.

Lays out the invoice finance hands to students: institute letterhead
(logo + billing address + GSTIN, all off `Institute`), the student
block, a one-row payment table, the amount in words, and — on page 2 —
the program policies (without the agreement clause or signature boxes,
which only the undertaking carries). Matches the paper receipts issued
in 2026 for both institutes, down to the 4-digit dates.

The tax columns (Basic Fee / SGST / CGST / IGST) only appear when the
receipt actually carries tax. A JD School of Design receipt against the
trust's GSTIN prints a single "Fee Paid" column; a JD Institute receipt
prints the split. That is data-driven, not institute-driven — a
zero-tax receipt anywhere gets the narrow table.

Rendered on demand; we don't store the file. Re-render gives the same
output (status flag included, so cancelled receipts watermark clearly).
"""

from decimal import Decimal
from zoneinfo import ZoneInfo

from fpdf import FPDF

from apps.common.pdf_theme import (
    BODY_W as _BODY_W,
    MARGIN as _MARGIN,
    PAGE_W as _PAGE_W,
    SERIF,
    bullet_dot,
    draw_letterhead_block,
    draw_policy_page,
    draw_rich_line,
    logo_path,
    prints_right,
    rule as _rule,
    safe as _safe,
)
from apps.common.program_policies import policy_for

#: Receipts are stamped in Indian time whatever the server runs on
#: (settings.TIME_ZONE is UTC) — the paper ones show the clock on the
#: counter, not Greenwich.
_RECEIPT_TZ = ZoneInfo("Asia/Kolkata")


def _amount_str(v) -> str:
    """`65000/-` when whole, `65000.50/-` otherwise — the notation on the
    paper receipts."""
    d = Decimal(v or 0)
    if d == d.to_integral_value():
        return f"{int(d)}/-"
    return f"{d:.2f}/-"


def _plain(v) -> str:
    """Tax/basic cells print bare, no currency mark — as on the samples."""
    d = Decimal(v or 0)
    return f"{int(d)}" if d == d.to_integral_value() else f"{d:.2f}"


# --- Amount in words ---------------------------------------------------

_ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight",
         "Nine", "Ten", "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen",
         "Sixteen", "Seventeen", "Eighteen", "Nineteen"]
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy",
         "Eighty", "Ninety"]


def _under_thousand(n: int) -> str:
    if n < 20:
        return _ONES[n]
    if n < 100:
        return (_TENS[n // 10] + (f" {_ONES[n % 10]}" if n % 10 else "")).strip()
    return (f"{_ONES[n // 100]} Hundred"
            + (f" {_under_thousand(n % 100)}" if n % 100 else ""))


def _indian_words(n: int) -> str:
    """Indian numbering: crore / lakh / thousand."""
    if n == 0:
        return "Zero"
    parts: list[str] = []
    for divisor, label in ((10_000_000, "Crore"), (100_000, "Lakh"),
                           (1_000, "Thousand")):
        if n >= divisor:
            parts.append(f"{_indian_words(n // divisor)} {label}"
                         if divisor == 10_000_000
                         else f"{_under_thousand(n // divisor)} {label}")
            n %= divisor
    if n:
        parts.append(_under_thousand(n))
    return " ".join(p for p in parts if p)


def amount_in_words(value) -> str:
    """`Sixty Five Thousand Rupees Only/-`, paise included when non-zero."""
    d = Decimal(value or 0).quantize(Decimal("0.01"))
    rupees = int(d)
    paise = int((d - rupees) * 100)
    words = f"{_indian_words(rupees)} Rupees"
    if paise:
        words += f" and {_indian_words(paise)} Paise"
    return f"{words} Only/-"


# --- Small drawing helpers ---------------------------------------------

#: The bulleted rows are indented 7mm in from the margin, as on the
#: template; the dash is typed, not drawn.
_ROW_X = _MARGIN + 7.0
_ROW_H = 6.0


def _label_value(pdf: FPDF, label: str, value: str, *,
                 label_w: float = 34.0) -> None:
    """`-  Label : value` with the label bold in a fixed-width column so
    the values line up, and the value wrapping to the right margin
    (addresses run long)."""
    pdf.set_x(_ROW_X)
    pdf.set_font("Helvetica", "B", 9)
    pdf.cell(label_w, _ROW_H, _safe(f"-  {label} :"))
    pdf.set_font("Helvetica", "", 9)
    pdf.multi_cell(0, _ROW_H, _safe(value), new_x="LMARGIN", new_y="NEXT")


# --- Header ------------------------------------------------------------

def _receipt_campus(receipt):
    """The centre whose address heads the receipt: the enrolment's
    campus (the applicant's chosen campus for a pre-enrolment receipt),
    else the student's. None when neither is known."""
    enrollment = receipt.enrollment
    campus = getattr(enrollment, "campus", None)
    if campus is None:
        campus = getattr(getattr(enrollment, "student", None), "campus", None)
    return campus


_LOGO_W, _LOGO_H = 42.0, 22.0
# The JD School of Design stationery carries a noticeably larger logo
# than the JD Institute one; its address sits opposite, so the extra
# height costs nothing on the page.
_LOGO_W_RIGHT, _LOGO_H_RIGHT = 58.0, 30.0


def _draw_letterhead(pdf: FPDF, institute, campus=None) -> None:
    """Logo top-left (42x22mm box on JD Institute, 58x30mm on JD School
    of Design), the billing block underneath it: left-aligned on the JD
    Institute stationery, right-aligned (with a wider gap before the
    title) on the JD School of Design one. The block carries the
    student's centre address when the campus has one on file."""
    top = 12.0
    right = prints_right(institute)
    logo_w, logo_h = (
        (_LOGO_W_RIGHT, _LOGO_H_RIGHT) if right else (_LOGO_W, _LOGO_H)
    )
    logo_bottom = top + logo_h
    if path := logo_path(institute):
        try:
            pdf.image(path, x=_MARGIN, y=top, w=logo_w, h=logo_h,
                      keep_aspect_ratio=True)
        except Exception:  # noqa: BLE001 — a corrupt logo must not 500 the document
            path = None
    if not path:
        # No artwork on file: the institute name stands in for the logo.
        pdf.set_xy(_MARGIN, top)
        pdf.set_font("Helvetica", "B", 13)
        pdf.multi_cell(_BODY_W, 6, _safe(getattr(institute, "name", "")))
        logo_bottom = max(logo_bottom, pdf.get_y())

    text_bottom = draw_letterhead_block(
        pdf, institute, x=_MARGIN, y=logo_bottom + 3, width=_BODY_W,
        align="R" if right else "L", size=9, line_h=5.0, color=(0, 0, 0),
        campus=campus,
    )
    pdf.set_y(text_bottom + (10 if right else 4))


# --- Payment table -----------------------------------------------------

def _tax_columns(receipt) -> list[tuple[str, Decimal]]:
    """Only the taxes actually charged, labelled with their rate where it
    can be derived from the basic fee (`SGST (9%)`)."""
    basic = Decimal(receipt.basic_fee or 0)
    out = []
    for label, amount in (("SGST", receipt.sgst), ("CGST", receipt.cgst),
                          ("IGST", receipt.igst)):
        amount = Decimal(amount or 0)
        if not amount:
            continue
        if basic:
            rate = (amount / basic * 100).quantize(Decimal("0.1"))
            rate_s = f"{int(rate)}" if rate == rate.to_integral_value() else f"{rate}"
            label = f"{label} ({rate_s}%)"
        out.append((label, amount))
    return out


def _particular(receipt) -> str:
    if receipt.other_fee_id:
        return receipt.other_fee.name
    if receipt.installment_id:
        return receipt.installment.description or "Fee"
    # A pre-enrolment registration receipt names its purpose directly —
    # see fees.services.registration_receipt.
    return getattr(receipt, "particular", "") or "Fee"


def user_display_name(user) -> str:
    """A person's name for a document: the account's full name, else the
    name on the linked Employee record (many staff accounts were created
    with a blank full_name), else the username. Empty only for None."""
    if user is None:
        return ""
    name = (getattr(user, "full_name", "") or "").strip()
    if name:
        return name
    employee = getattr(user, "employee", None)
    if employee is not None:
        name = (getattr(employee, "full_name", "") or "").strip()
        if name:
            return name
    return (getattr(user, "username", "") or "").strip()


def issued_by_label(receipt) -> str:
    """Who the receipt says issued it: the person behind the receipt
    (client request, 2026-11-26) — the cashier who recorded a counter
    payment, or the staff member who sent the payment link that settled
    online. Only when nobody at all is on record (a student paying from
    the public application form) does it fall back to the institute's
    accounts office, so the line is never blank."""
    user = receipt.received_by if getattr(receipt, "received_by_id", None) else None
    name = user_display_name(user)
    if name:
        return name
    institute = None
    try:
        institute = receipt.enrollment.student.institute
    except AttributeError:
        pass
    inst_name = (getattr(institute, "name", "") or "").strip()
    return f"Accounts Office, {inst_name}" if inst_name else "Accounts Office"


def _mode_label(receipt) -> str:
    """"Online", not "Online (card / netbanking)" — the parenthetical is
    there to help the cashier pick the right mode, and never fits the
    column."""
    return receipt.get_payment_mode_display().split(" (")[0]


#: JD Institute fees are quoted GST-inclusive at this rate, split equally
#: into SGST and CGST. When a receipt has no tax recorded (application
#: and registration receipts, legacy rows) the receipt still prints the
#: split, worked back from the amount paid.
GST_RATE = Decimal("0.18")


def implied_gst_split(amount) -> tuple[Decimal, Decimal]:
    """`(basic_fee, each_half)` for a GST-inclusive `amount`: the half is
    9% of the basic fee rounded to the rupee, and the basic fee is what
    remains so the three always add back to the amount. 30000 gives
    25424 / 2288 / 2288, as on the client's issued receipt."""
    total = Decimal(amount or 0)
    basic_exact = total / (1 + GST_RATE)
    half = (basic_exact * GST_RATE / 2).quantize(Decimal("1"))
    return total - 2 * half, half


def gst_table_parts(receipt, *, derive: bool) -> tuple[Decimal, list[tuple[str, Decimal]]]:
    """`(basic_fee, taxes)` as the payment table prints them: the stored
    split when the receipt carries tax, else — with `derive` — the implied
    SGST/CGST split of the amount paid; without `derive`, no taxes."""
    taxes = _tax_columns(receipt)
    if taxes:
        return Decimal(receipt.basic_fee or 0), taxes
    if not derive:
        return Decimal(receipt.amount or 0), []
    basic, half = implied_gst_split(receipt.amount)
    rate = f"{int(GST_RATE * 100 / 2)}"
    return basic, [(f"SGST ({rate}%)", half), (f"CGST ({rate}%)", half)]


# --- Page 1 ------------------------------------------------------------

def _draw_receipt_page(pdf: FPDF, receipt) -> None:
    enrollment = receipt.enrollment
    student = enrollment.student
    institute = student.institute

    _draw_letterhead(pdf, institute, _receipt_campus(receipt))

    pdf.set_font(SERIF, "B", 12)
    pdf.cell(0, 8, "INVOICE", align="C", new_x="LMARGIN", new_y="NEXT")
    _rule(pdf, gap_before=0, gap_after=4)

    # Two different dates, as on the paper receipts: this line is when
    # the invoice was raised, while the table's "Ref. Date" is when the
    # money was received.
    issued_at = (receipt.created_on.astimezone(_RECEIPT_TZ)
                 if receipt.created_on else None)
    if issued_at:
        date_s = issued_at.strftime("%d-%m-%Y %H:%M:%S")
    elif receipt.received_date:
        date_s = receipt.received_date.strftime("%d-%m-%Y")
    else:
        date_s = ""

    # Date on the left and Receipt No on the right of one line.
    pdf.set_font("Helvetica", "B", 9)
    pdf.cell(12, 6, "Date:")
    pdf.set_font("Helvetica", "", 9)
    pdf.cell(90, 6, _safe(date_s))
    pdf.set_font("Helvetica", "B", 9)
    pdf.cell(28, 6, "Receipt No:")
    pdf.set_font("Helvetica", "", 9)
    pdf.cell(0, 6, _safe(receipt.receipt_no), align="R",
             new_x="LMARGIN", new_y="NEXT")
    _rule(pdf, gap_before=1, gap_after=5)

    year = enrollment.academic_year
    course = enrollment.course.name if enrollment.course_id else enrollment.program.name
    # City / state / pincode are each optional on a Student, so they are
    # assembled independently — a missing state must not take the
    # pincode down with it.
    address = ", ".join(p for p in [
        (student.current_address or "").strip().replace("\n", ", "),
        student.current_city.name if student.current_city_id else "",
        student.current_state.name if student.current_state_id else "",
    ] if p)
    if student.current_pincode:
        address = f"{address} -{student.current_pincode}".strip()

    rows = [
        ("Student ID", student.registration_number or student.application_form_id),
        ("Academic Year", (year.full_name or year.code) if year else ""),
        ("Address", address),
        ("Phone", student.student_mobile),
        ("Course Name", course),
        ("Student Name", student.student_name),
        ("Father's Name", student.father_name),
    ]
    label_w = 36.0 if prints_right(institute) else 34.0
    for label, value in rows:
        _label_value(pdf, label, value or "", label_w=label_w)

    # JD Institute stationery always shows the GST split.
    basic, taxes = gst_table_parts(receipt, derive=True)
    _draw_payment_table_jdi(pdf, receipt, basic, taxes)

    _label_value(pdf, "Amount in words", amount_in_words(receipt.amount),
                 label_w=36)
    _label_value(pdf, "Issued By", issued_by_label(receipt), label_w=25)

    if receipt.status == receipt.Status.CANCELLED:
        pdf.ln(3)
        pdf.set_text_color(200, 0, 0)
        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(0, 6, "CANCELLED", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 9)
        when = (receipt.cancelled_on.strftime("%d-%m-%Y")
                if receipt.cancelled_on else "")
        detail = receipt.cancellation_reason or ""
        if when:
            detail = f"{detail} (cancelled {when})" if detail else f"Cancelled {when}"
        pdf.multi_cell(_BODY_W, 5, _safe(detail), new_x="LMARGIN", new_y="NEXT")
        pdf.set_text_color(0, 0, 0)

    pdf.ln(2)
    pdf.set_x(_MARGIN)
    pdf.set_font("Helvetica", "", 8.5)
    pdf.multi_cell(0, 5, _safe("Cheque/Demand Draft to be made in favor of "
                               f"{institute.cheque_payee}"),
                   new_x="LMARGIN", new_y="NEXT")
    pdf.multi_cell(0, 5, "All Invoices required to be produced by student "
                         "whenever asked for by the institute authorities.",
                   new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.multi_cell(0, 5, "FEES ONCE PAID ARE NOT REFUNDABLE/TRANSFERABLE "
                         "UNDER ANY CIRCUMSTANCES",
                   new_x="LMARGIN", new_y="NEXT")

    if receipt.status == receipt.Status.CANCELLED:
        _draw_cancelled_watermark(pdf)


# --- Page 1, JD School of Design stationery ----------------------------
#
# Positions measured off the client's 2026 receipt (points converted to
# mm). This variant keeps every data source and line of wording of the
# generic page above; only the geometry differs: dot bullets, the name
# rows right-aligned, the narrow seven-column table, and the Receipt No
# on its own line under the Date.

_SD_LEFT = 10.58
_SD_DIV_RIGHT = 199.40
_SD_EDGE_RIGHT = 207.55
_SD_CORP_RIGHT = 208.14
_SD_BULLET_X = 18.52
_SD_TEXT_X = 21.17
_SD_LOGO = (10.58, 10.23, 53.13, 21.02)  # x, y, w, h
_SD_CORP_Y, _SD_CORP_STEP = 33.62, 4.38
_SD_TITLE_Y = 63.30
_SD_DIV1_Y, _SD_DATE_Y, _SD_RCPT_Y, _SD_DIV2_Y = 68.63, 72.40, 76.76, 81.88
_SD_DETAILS_Y, _SD_DETAILS_STEP = 86.20, 4.37
_SD_TABLE_X, _SD_TABLE_MIN_Y = 12.49, 122.27
#: Measured widths, except Ref. No. borrows 8.3mm from Bank & Branch: the
#: client's sample had no reference, while online receipts carry a
#: 16-character order id that must not wrap five deep.
_SD_TABLE_COLS = (12.58, 17.78, 19.23, 19.00, 19.22, 16.91, 16.55)
_SD_HEAD_H, _SD_ROW_MIN_H, _SD_PAD, _SD_LINE_H = 12.02, 8.17, 2.19, 3.81
_SD_BODY = 8.04
_SD_FOOT = 9.0


def _sd_divider(pdf: FPDF, y: float, x1: float = _SD_LEFT,
                x2: float = _SD_DIV_RIGHT) -> None:
    pdf.set_fill_color(204, 204, 204)
    pdf.rect(x1, y, x2 - x1, 0.26, style="F")


def _sd_right_line(pdf: FPDF, segments: list[tuple[str, str]], *,
                   right_x: float, y: float, bullet: bool) -> None:
    """One unwrapped inline-styled line ending at `right_x`."""
    measured = []
    for text, style in segments:
        pdf.set_font("Helvetica", style, _SD_BODY)
        measured.append((_safe(text), style, pdf.get_string_width(_safe(text))))
    x = right_x - sum(m[2] for m in measured)
    if bullet:
        bullet_dot(pdf, x - 2.12, y + 1.75)
    pdf.set_text_color(0, 0, 0)
    for text, style, w in measured:
        pdf.set_font("Helvetica", style, _SD_BODY)
        pdf.set_xy(x, y)
        pdf.cell(w, _SD_BODY * 0.441, text)
        x += w


def _sd_wrap(pdf: FPDF, text: str, max_w: float) -> list[str]:
    """Word-wrap `text` inside `max_w`, breaking a single over-wide token
    after its hyphens first (a date: `07-08-` / `2026`), else at character
    boundaries (an order id in the Ref. No. column)."""
    out: list[str] = []
    for para in _safe(text).split("\n"):
        cur = ""
        for word in para.split(" "):
            if pdf.get_string_width(word) > max_w:
                if cur:
                    out.append(cur)
                if "-" in word:
                    parts = word.split("-")
                    pieces = [p + "-" for p in parts[:-1]] + [parts[-1]]
                    if all(pdf.get_string_width(p) <= max_w for p in pieces):
                        buf = ""
                        for piece in pieces:
                            if buf and pdf.get_string_width(buf + piece) > max_w:
                                out.append(buf)
                                buf = piece
                            else:
                                buf += piece
                        cur = buf
                        continue
                buf = ""
                for ch in word:
                    if buf and pdf.get_string_width(buf + ch) > max_w:
                        out.append(buf)
                        buf = ch
                    else:
                        buf += ch
                cur = buf
                continue
            candidate = word if not cur else f"{cur} {word}"
            if cur and pdf.get_string_width(candidate) > max_w:
                out.append(cur)
                cur = word
            else:
                cur = candidate
        out.append(cur)
    return out or [""]


def _sd_table_cell(pdf: FPDF, x: float, y: float, w: float, h: float,
                   lines: list[str], *, pad: float = _SD_PAD,
                   align: str = "L") -> None:
    pdf.rect(x, y, w, h)
    text_y = y + (h - len(lines) * _SD_LINE_H) / 2
    for line in lines:
        pdf.set_xy(x + pad, text_y)
        pdf.cell(w - 2 * pad, _SD_LINE_H, line, align=align)
        text_y += _SD_LINE_H


# --- Payment table, JD Institute stationery (GST split) ----------------
#
# Measured off the client's 2026 JD Institute receipt: ten columns at
# 8pt with two-line headers, the Basic Fee / SGST / CGST headers set
# flush right, every value flush left. Only the table is on this
# geometry; the rest of the JD Institute page is the generic layout.

_JDI_TABLE_X = 12.62
_JDI_BASE_W = (11.99, 17.74, 12.74, 30.58, 18.04, 23.66)
_JDI_MONEY_W_TWO_TAXES = (17.16, 18.20, 18.38, 16.00)
_JDI_HEAD_H, _JDI_ROW_MIN_H, _JDI_PAD = 12.02, 12.07, 1.94


def _draw_payment_table_jdi(pdf: FPDF, receipt, basic: Decimal,
                            taxes: list[tuple[str, Decimal]]) -> None:
    """The GST table at the measured geometry, starting at the current y.
    With exactly SGST + CGST the money columns take the measured widths;
    any other tax mix shares the same span evenly."""
    ref_date = (receipt.received_date.strftime("%d-%m-%Y")
                if receipt.received_date else "")
    cols: list[tuple[str, str, str]] = [  # header, value, header align
        ("Sl.\nNo", "1", "L"),
        ("Particular", _particular(receipt), "L"),
        ("Mode", _mode_label(receipt), "L"),
        ("Ref.\nNo.", receipt.instrument_ref or "", "L"),
        ("Ref. Date", ref_date, "L"),
        ("Bank &\nBranch", receipt.bank or "", "L"),
        ("Basic\nFee", _plain(basic), "R"),
    ]
    for label, amount in taxes:
        cols.append((label.replace(" (", "\n("), _plain(amount), "R"))
    cols.append(("Fee\nPaid", _amount_str(receipt.amount), "L"))
    if len(taxes) == 2:
        widths = _JDI_BASE_W + _JDI_MONEY_W_TWO_TAXES
    else:
        n = len(taxes) + 2
        widths = _JDI_BASE_W + (sum(_JDI_MONEY_W_TWO_TAXES) / n,) * n

    pdf.set_draw_color(0, 0, 0)
    pdf.set_line_width(0.254)
    pdf.set_text_color(0, 0, 0)
    y = pdf.get_y() + 2

    x = _JDI_TABLE_X
    pdf.set_font("Helvetica", "B", _SD_BODY)
    for (title, _v, align), w in zip(cols, widths):
        _sd_table_cell(pdf, x, y, w, _JDI_HEAD_H,
                       _sd_wrap(pdf, title, w - 2 * _JDI_PAD),
                       pad=_JDI_PAD, align=align)
        x += w
    y += _JDI_HEAD_H

    pdf.set_font("Helvetica", "", _SD_BODY)
    wrapped = [_sd_wrap(pdf, str(v), w - 2 * _JDI_PAD)
               for (_t, v, _a), w in zip(cols, widths)]
    row_h = max(_JDI_ROW_MIN_H,
                max(len(ls) for ls in wrapped) * _SD_LINE_H + 3.53)
    x = _JDI_TABLE_X
    for lines, w in zip(wrapped, widths):
        _sd_table_cell(pdf, x, y, w, row_h, lines, pad=_JDI_PAD)
        x += w
    pdf.set_line_width(0.2)
    pdf.set_y(y + row_h + 4)


def _sd_payment_table(pdf: FPDF, receipt, start_y: float) -> float:
    """Seven-column table at the measured widths; returns the y below."""
    ref_date = (receipt.received_date.strftime("%d-%m-%Y")
                if receipt.received_date else "")
    headers = ["Sl. No", "Particular", "Mode", "Ref.\nNo.", "Ref. Date",
               "Bank & Branch", "Fee Paid"]
    values = ["1", _particular(receipt), _mode_label(receipt),
              receipt.instrument_ref or "", ref_date, receipt.bank or "",
              _amount_str(receipt.amount)]
    pdf.set_draw_color(0, 0, 0)
    pdf.set_line_width(0.254)
    pdf.set_text_color(0, 0, 0)

    x = _SD_TABLE_X
    pdf.set_font("Helvetica", "B", _SD_BODY)
    for title, w in zip(headers, _SD_TABLE_COLS):
        _sd_table_cell(pdf, x, start_y, w, _SD_HEAD_H,
                       _sd_wrap(pdf, title, w - 2 * _SD_PAD))
        x += w
    y = start_y + _SD_HEAD_H

    pdf.set_font("Helvetica", "", _SD_BODY)
    wrapped = [_sd_wrap(pdf, str(v), w - 2 * _SD_PAD)
               for v, w in zip(values, _SD_TABLE_COLS)]
    row_h = max(_SD_ROW_MIN_H,
                max(len(ls) for ls in wrapped) * _SD_LINE_H + 3.53)
    x = _SD_TABLE_X
    for lines, w in zip(wrapped, _SD_TABLE_COLS):
        _sd_table_cell(pdf, x, y, w, row_h, lines)
        x += w
    pdf.set_line_width(0.2)
    return y + row_h


def _draw_receipt_page_sd(pdf: FPDF, receipt) -> None:
    enrollment = receipt.enrollment
    student = enrollment.student
    institute = student.institute

    # Letterhead: logo top-left, address block right-aligned beneath.
    lx, ly, lw, lh = _SD_LOGO
    if path := logo_path(institute):
        try:
            pdf.image(path, x=lx, y=ly, w=lw, h=lh, keep_aspect_ratio=True)
        except Exception:  # noqa: BLE001 — a corrupt logo must not 500 the document
            path = None
    if not path:
        pdf.set_xy(lx, ly)
        pdf.set_font("Helvetica", "B", 13)
        pdf.multi_cell(_SD_DIV_RIGHT - lx, 6, _safe(getattr(institute, "name", "")))
    draw_letterhead_block(
        pdf, institute, x=_SD_LEFT, y=_SD_CORP_Y, width=_SD_CORP_RIGHT - _SD_LEFT,
        align="R", size=_SD_BODY, line_h=_SD_CORP_STEP, color=(0, 0, 0),
        campus=_receipt_campus(receipt),
    )

    pdf.set_font(SERIF, "B", 9)
    pdf.set_xy(0, _SD_TITLE_Y)
    pdf.cell(_PAGE_W, 3.9, "INVOICE", align="C")
    _sd_divider(pdf, _SD_DIV1_Y)

    issued_at = (receipt.created_on.astimezone(_RECEIPT_TZ)
                 if receipt.created_on else None)
    if issued_at:
        date_s = issued_at.strftime("%d-%m-%Y %H:%M:%S")
    elif receipt.received_date:
        date_s = receipt.received_date.strftime("%d-%m-%Y")
    else:
        date_s = ""
    draw_rich_line(pdf, [("Date:", "B"), (date_s, "")],
                   x=_SD_LEFT, y=_SD_DATE_Y, max_w=98.0, size=_SD_BODY,
                   line_h=3.9)
    _sd_right_line(pdf, [("Receipt No", "B"), (f":  {receipt.receipt_no}", "")],
                   right_x=_SD_EDGE_RIGHT, y=_SD_RCPT_Y, bullet=False)
    _sd_divider(pdf, _SD_DIV2_Y)

    year = enrollment.academic_year
    course = enrollment.course.name if enrollment.course_id else enrollment.program.name
    address = ", ".join(p for p in [
        (student.current_address or "").strip().replace("\n", ", "),
        student.current_city.name if student.current_city_id else "",
        student.current_state.name if student.current_state_id else "",
    ] if p)
    if student.current_pincode:
        address = f"{address} -{student.current_pincode}".strip()

    details = [
        ("Student ID :  ", student.registration_number or student.application_form_id),
        ("Academic Year :  ", (year.full_name or year.code) if year else ""),
        ("Address :  ", address),
        ("Phone : ", student.student_mobile),
        ("Course Name :  ", course),
    ]
    y = _SD_DETAILS_Y
    for label, value in details:
        bullet_dot(pdf, _SD_BULLET_X, y + 1.75)
        y = draw_rich_line(pdf, [(label, "B"), (str(value or ""), "")],
                           x=_SD_TEXT_X, y=y, max_w=_SD_DIV_RIGHT - _SD_TEXT_X,
                           size=_SD_BODY, line_h=_SD_DETAILS_STEP)

    names_y = max(110.74, y + 2.65)
    _sd_right_line(pdf, [("Student Name : ", "B"), (student.student_name or "", "")],
                   right_x=_SD_EDGE_RIGHT, y=names_y, bullet=True)
    _sd_right_line(pdf, [("Father's Name :  ", "B"), (student.father_name or "", "")],
                   right_x=_SD_EDGE_RIGHT, y=names_y + 4.36, bullet=True)

    table_y = max(_SD_TABLE_MIN_Y, names_y + 11.5)
    basic, taxes = gst_table_parts(receipt, derive=False)
    if taxes:
        # The measured JDSD table has no tax split; a receipt that was
        # recorded with tax on this stationery borrows the JD Institute
        # GST table. Nothing is derived: the trust charges no GST.
        pdf.set_y(table_y - 2)
        _draw_payment_table_jdi(pdf, receipt, basic, taxes)
        table_bottom = pdf.get_y() - 4
    else:
        table_bottom = _sd_payment_table(pdf, receipt, table_y)

    amount_y = table_bottom + 3.99
    bullet_dot(pdf, _SD_BULLET_X, amount_y + 1.75)
    after_amount = draw_rich_line(
        pdf, [("Amount in words :  ", "B"), (amount_in_words(receipt.amount), "")],
        x=_SD_TEXT_X, y=amount_y, max_w=_SD_DIV_RIGHT - _SD_TEXT_X,
        size=_SD_BODY, line_h=4.23,
    )
    issued_y = max(amount_y + 7.5, after_amount + 3.18)
    _sd_right_line(pdf, [("Issued By : ", "B"), (issued_by_label(receipt), "")],
                   right_x=_SD_EDGE_RIGHT, y=issued_y, bullet=True)
    y = issued_y + 6.0

    if receipt.status == receipt.Status.CANCELLED:
        pdf.set_xy(_SD_LEFT, y)
        pdf.set_text_color(200, 0, 0)
        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(0, 6, "CANCELLED", new_x="LMARGIN", new_y="NEXT")
        pdf.set_x(_SD_LEFT)
        pdf.set_font("Helvetica", "", 9)
        when = (receipt.cancelled_on.strftime("%d-%m-%Y")
                if receipt.cancelled_on else "")
        detail = receipt.cancellation_reason or ""
        if when:
            detail = f"{detail} (cancelled {when})" if detail else f"Cancelled {when}"
        pdf.multi_cell(_SD_DIV_RIGHT - _SD_LEFT, 5, _safe(detail),
                       new_x="LMARGIN", new_y="NEXT")
        pdf.set_text_color(0, 0, 0)
        y = pdf.get_y() + 2

    foot_w = _SD_DIV_RIGHT - _SD_LEFT
    y = draw_rich_line(
        pdf, [("Cheque/Demand Draft to be made in favor of ", ""),
              (institute.cheque_payee, "B")],
        x=_SD_LEFT, y=y, max_w=foot_w, size=_SD_FOOT, line_h=4.74,
    )
    y = draw_rich_line(
        pdf, [("All Invoices required to be produced by student whenever "
               "asked for by the institute authorities.", "")],
        x=_SD_LEFT, y=y, max_w=foot_w, size=_SD_FOOT, line_h=4.74,
    )
    y = draw_rich_line(
        pdf, [("FEES ONCE PAID ARE NOT REFUNDABLE/TRANSFERABLE UNDER ANY "
               "CIRCUMSTANCES", "B")],
        x=_SD_LEFT, y=y, max_w=foot_w, size=_SD_FOOT, line_h=4.74,
    )
    _sd_divider(pdf, y + 0.7)

    if receipt.status == receipt.Status.CANCELLED:
        _draw_cancelled_watermark(pdf)


def _draw_cancelled_watermark(pdf: FPDF) -> None:
    """Diagonal-free but unmissable: large red text across the middle of
    the page, drawn last so it sits over the invoice body."""
    pdf.set_text_color(220, 0, 0)
    pdf.set_font("Helvetica", "B", 54)
    pdf.set_xy(_MARGIN, 120)
    pdf.cell(_BODY_W, 24, "CANCELLED", align="C")
    pdf.set_text_color(0, 0, 0)


# --- Entry point -------------------------------------------------------

def render_receipt_pdf(receipt) -> bytes:
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_margins(_MARGIN, 12, _MARGIN)
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.add_page()

    # The JD School of Design stationery (right-aligned letterhead) has
    # its own measured geometry on both pages; the wording is shared.
    institute = receipt.enrollment.student.institute
    styled = prints_right(institute)
    if styled:
        _draw_receipt_page_sd(pdf, receipt)
    else:
        _draw_receipt_page(pdf, receipt)

    # Page 2: the policies alone. The AGREEMENT clause and the signature
    # boxes belong to the undertaking the student signs; the receipt the
    # institute hands over carries neither.
    program = receipt.enrollment.program
    draw_policy_page(
        pdf,
        policy_for(program.degree_type if program else None, agreement=False,
                   institute=institute),
        signatures=False,
        styled=styled,
    )

    out = pdf.output(dest="S")  # bytearray in fpdf2
    return bytes(out)
