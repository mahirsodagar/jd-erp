"""Receipt PDF + receipt number format.

The PDF is binary, so these assert the things that actually break in
production — the amount-in-words wording, which columns the tax split
adds, that a missing logo or blank letterhead still renders, and that
the number sequence keeps counting per campus-year without tripping over
legacy `RCP-` numbers.
"""

import io
from datetime import date
from decimal import Decimal

from django.core.files.base import ContentFile
from django.test import TestCase

from apps.admissions.models import Enrollment, Student
from apps.common.program_policies import policy_for
from apps.fees.models import FeeReceipt
from apps.fees.services.pdf import (
    amount_in_words, gst_table_parts, implied_gst_split, issued_by_label,
    render_receipt_pdf,
)
from apps.fees.services.receipt_no import generate_receipt_no
from apps.master.models import (
    AcademicYear, Batch, Campus, Institute, Program, Semester,
)


class AmountInWordsTests(TestCase):

    def test_matches_paper_receipts(self):
        self.assertEqual(amount_in_words(65000),
                         "Sixty Five Thousand Rupees Only/-")
        self.assertEqual(amount_in_words(75000),
                         "Seventy Five Thousand Rupees Only/-")

    def test_lakhs_and_crores_use_indian_grouping(self):
        self.assertEqual(amount_in_words(150000),
                         "One Lakh Fifty Thousand Rupees Only/-")
        self.assertEqual(amount_in_words(12500000),
                         "One Crore Twenty Five Lakh Rupees Only/-")

    def test_paise_and_zero(self):
        self.assertEqual(amount_in_words(Decimal("100.50")),
                         "One Hundred Rupees and Fifty Paise Only/-")
        self.assertEqual(amount_in_words(0), "Zero Rupees Only/-")


class ReceiptNumberTests(TestCase):

    def test_format_and_sequence_per_campus_year(self):
        self.assertEqual(generate_receipt_no(campus_code="bng", year=2026),
                         "JDBNG0001-2026")

    def test_ignores_legacy_and_other_campus_numbers(self):
        base = _fixture()
        _receipt(base, receipt_no="RCP-BNG-2026-00042")
        _receipt(base, receipt_no="JDBNG0007-2026")
        _receipt(base, receipt_no="JDBNG0009-2025")   # different year
        _receipt(base, receipt_no="JDGOA0011-2026")   # different campus
        self.assertEqual(generate_receipt_no(campus_code="BNG", year=2026),
                         "JDBNG0008-2026")

    def test_serial_widens_past_four_digits(self):
        base = _fixture()
        _receipt(base, receipt_no="JDBNG9999-2026")
        self.assertEqual(generate_receipt_no(campus_code="BNG", year=2026),
                         "JDBNG10000-2026")


class PolicyPageTests(TestCase):

    def test_diploma_vs_degree_document(self):
        self.assertEqual(policy_for("Diploma")[0][1],
                         "DIPLOMA PROGRAM POLICIES")
        self.assertEqual(policy_for("M.Sc")[0][1], "BSC/MSC PROGRAM POLICIES")
        self.assertEqual(policy_for("")[0][1], "BSC/MSC PROGRAM POLICIES")

    def test_receipt_variant_drops_the_agreement_clause(self):
        """The paper receipt ends at section 3; only the undertaking
        carries AGREEMENT and the signature boxes."""
        for degree_type in ("Diploma", "B.Sc"):
            full = policy_for(degree_type)
            receipt = policy_for(degree_type, agreement=False)
            self.assertIn(("h2", "AGREEMENT"), full)
            self.assertNotIn(("h2", "AGREEMENT"), receipt)
            self.assertEqual(len(full) - len(receipt), 2)

    @staticmethod
    def _line(doc, lead):
        return next(b for b in doc if b[:2] == ("li", lead))[2]

    def test_id_card_line_matches_the_2026_terms(self):
        """The short template line (client, 2026-11-30) with the Rs.1000
        replacement fee from both institutes' signed 2026 terms. Same
        line whatever the degree type, and for an institute we don't
        know."""
        for institute in ("JDIFT", "JDSD", "jdsd", None, "BRAND-NEW",
                          Institute(code="JDSD", name="JD School of Design")):
            for degree_type in ("Diploma", "B.Sc"):
                line = self._line(
                    policy_for(degree_type, institute=institute, agreement=False),
                    "ID Cards:")
                self.assertEqual(
                    line, "Mandatory at all times. Replacement fee: Rs.1000.")
                self.assertNotIn("Rs.500", line)

    def test_late_fee_line_per_institute(self):
        """JDSD: 12% per annum; JDIFT: Rs.500/- per day — the figures in
        each institute's signed 2026 terms. Anyone else gets the generic
        line. Diploma and degree documents print the same wording."""
        for degree_type in ("Diploma", "B.Sc"):
            jdsd = self._line(policy_for(degree_type, institute="JDSD"),
                              "Late Payments:")
            self.assertIn("12% per annum", jdsd)
            jdift = self._line(policy_for(degree_type, institute="jdift"),
                               "Late Payments:")
            self.assertIn("Rs.500/- per day", jdift)
            other = self._line(policy_for(degree_type), "Late Payments:")
            self.assertIn("as per institutional policy", other)
        # The old "Delayed Payments:" label is gone from both documents.
        for degree_type in ("Diploma", "B.Sc"):
            self.assertFalse(any(b[:2] == ("li", "Delayed Payments:")
                                 for b in policy_for(degree_type)))

    def test_every_receipt_kind_shares_one_policy_page(self):
        """Application, registration, course, installment and other-fee
        receipts all go through `policy_for(degree_type, institute=...)`,
        so the same inputs must give byte-identical blocks — and the
        module-level documents must never be mutated by the swap."""
        a = policy_for("Diploma", institute="JDSD", agreement=False)
        b = policy_for("Diploma", institute="JDSD", agreement=False)
        self.assertEqual(a, b)
        generic = self._line(policy_for("Diploma"), "Late Payments:")
        self.assertIn("as per institutional policy", generic)


class IssuedByTests(TestCase):
    """Every receipt names an issuer: the cashier when a staff member
    recorded it, the institute's accounts office otherwise (gateway
    settlements and registration / application receipts have no human
    behind them). Client request, 2026-11-25."""

    def test_cashier_name_when_recorded_by_staff(self):
        from django.contrib.auth import get_user_model
        user = get_user_model().objects.create_user(
            username="cashier1", email="c1@example.com", password="x",
            full_name="Priya Nair",
        )
        base = _fixture()
        r = _receipt(base, received_by=user)
        self.assertEqual(issued_by_label(r), "Priya Nair")

    def test_username_when_no_full_name(self):
        from django.contrib.auth import get_user_model
        user = get_user_model().objects.create_user(
            username="cashier2", email="c2@example.com", password="x",
        )
        r = _receipt(_fixture(), received_by=user)
        self.assertEqual(issued_by_label(r), "cashier2")

    def test_employee_name_when_account_has_no_full_name(self):
        # Staff accounts seeded from the Employee Master carry a blank
        # full_name; the name on the linked Employee row wins over the
        # username (client: issuer must be a person's name, 2026-11-26).
        from types import SimpleNamespace
        from apps.fees.services.pdf import user_display_name
        user = SimpleNamespace(
            full_name="", username="emp042",
            employee=SimpleNamespace(full_name="Rahul Menon"),
        )
        self.assertEqual(user_display_name(user), "Rahul Menon")
        self.assertEqual(user_display_name(None), "")

    def test_accounts_office_fallback_for_online_receipts(self):
        base = _fixture()
        r = _receipt(base, received_by=None)
        label = issued_by_label(r)
        self.assertTrue(label.startswith("Accounts Office, "), label)
        self.assertIn(base.student.institute.name, label)
        # And the serializer the Fee Reports export reads says the same.
        from apps.fees.serializers import FeeReceiptDetailSerializer
        self.assertEqual(FeeReceiptDetailSerializer(r).data["received_by_name"], label)

    def test_duck_typed_receipts_get_a_label_too(self):
        """Registration / application receipts are plain objects, not
        FeeReceipt rows; they must not blow up on missing attributes."""
        from types import SimpleNamespace
        inst = SimpleNamespace(name="JD School of Design")
        r = SimpleNamespace(
            received_by_id=None, received_by=None,
            enrollment=SimpleNamespace(student=SimpleNamespace(institute=inst)),
        )
        self.assertEqual(issued_by_label(r), "Accounts Office, JD School of Design")


class ImpliedGstSplitTests(TestCase):
    """JD Institute fees are GST-inclusive at 18%: the receipt works the
    split back from the amount paid, rounding each 9% half to the rupee
    and giving the remainder to the basic fee so the row still adds up."""

    def test_matches_the_client_sample(self):
        self.assertEqual(implied_gst_split(Decimal("30000")),
                         (Decimal("25424"), Decimal("2288")))

    def test_always_adds_back_to_the_amount(self):
        for amount in ("50000", "1000", "999", "65000", "12345.50"):
            basic, half = implied_gst_split(Decimal(amount))
            self.assertEqual(basic + 2 * half, Decimal(amount), amount)

    def test_fifty_thousand(self):
        self.assertEqual(implied_gst_split(Decimal("50000")),
                         (Decimal("42372"), Decimal("3814")))

    def test_table_parts_prefer_the_stored_split(self):
        from types import SimpleNamespace
        stored = SimpleNamespace(basic_fee=Decimal("55084"), sgst=Decimal("4958"),
                                 cgst=Decimal("4958"), igst=0, amount=Decimal("65000"))
        basic, taxes = gst_table_parts(stored, derive=True)
        self.assertEqual(basic, Decimal("55084"))
        self.assertEqual([t[0] for t in taxes], ["SGST (9%)", "CGST (9%)"])

        untaxed = SimpleNamespace(basic_fee=Decimal("1000"), sgst=0, cgst=0, igst=0,
                                  amount=Decimal("1000"))
        basic, taxes = gst_table_parts(untaxed, derive=True)
        self.assertEqual(basic, Decimal("848"))
        self.assertEqual(taxes, [("SGST (9%)", Decimal("76")), ("CGST (9%)", Decimal("76"))])
        self.assertEqual(gst_table_parts(untaxed, derive=False),
                         (Decimal("1000"), []))


class RenderTests(TestCase):

    def test_renders_with_tax_split(self):
        base = _fixture(gstin="29AAEPD3991M2Z8")
        r = _receipt(base, basic_fee=Decimal("55084"), sgst=Decimal("4958"),
                     cgst=Decimal("4958"), amount=Decimal("65000"))
        out = render_receipt_pdf(r)
        self.assertTrue(out.startswith(b"%PDF"))
        self.assertGreater(len(out), 2000)

    def test_renders_without_tax(self):
        base = _fixture(payee_name="JD Educational Trust")
        r = _receipt(base, basic_fee=Decimal("75000"), amount=Decimal("75000"))
        self.assertTrue(render_receipt_pdf(r).startswith(b"%PDF"))

    def test_renders_with_blank_letterhead_and_no_logo(self):
        """A freshly seeded institute has no address, no GSTIN, no logo —
        the receipt must still come out rather than 500."""
        base = _fixture(letterhead=False)
        r = _receipt(base, amount=Decimal("1000"))
        self.assertTrue(render_receipt_pdf(r).startswith(b"%PDF"))

    def test_uploaded_logo_is_embedded(self):
        """The logo prints once a file is actually on the institute.

        Institutes ship with `logo` empty, which is why receipts came out
        with the name in text — so assert the image reaches the PDF, not
        just that rendering survives.
        """
        base = _fixture()
        institute = base.student.institute
        institute.logo.save("logo.png", ContentFile(_png_bytes()), save=True)
        self.addCleanup(institute.logo.delete, save=False)

        out = render_receipt_pdf(_receipt(base, amount=Decimal("1000")))
        # fpdf2 writes embedded raster images as /Image XObjects.
        self.assertIn(b"/Subtype /Image", out)

    def test_a_logo_row_whose_file_went_missing_still_renders(self):
        """Media can be wiped independently of the database — a dangling
        path must fall back to the name, not 500 the download."""
        base = _fixture()
        institute = base.student.institute
        institute.logo.name = "institute/logos/gone.png"
        institute.save(update_fields=["logo"])

        out = render_receipt_pdf(_receipt(base, amount=Decimal("1000")))
        self.assertTrue(out.startswith(b"%PDF"))
        self.assertNotIn(b"/Subtype /Image", out)

    def test_both_stationery_variants_render(self):
        """Placement changes where the letterhead and the name rows sit;
        both layouts must come out of the same renderer."""
        for placement in (Institute.LetterheadPlacement.LEFT,
                          Institute.LetterheadPlacement.RIGHT):
            with self.subTest(placement=placement):
                base = _fixture(placement=placement)
                r = _receipt(base, amount=Decimal("75000"))
                self.assertTrue(render_receipt_pdf(r).startswith(b"%PDF"))

    def test_renders_cancelled(self):
        base = _fixture()
        r = _receipt(base, status=FeeReceipt.Status.CANCELLED,
                     cancellation_reason="Duplicate entry")
        self.assertTrue(render_receipt_pdf(r).startswith(b"%PDF"))


# --- fixtures ----------------------------------------------------------

def _png_bytes() -> bytes:
    """A tiny real PNG — fpdf2 decodes the image, so a stub won't do."""
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (255, 0, 128)).save(buf, format="PNG")
    return buf.getvalue()


def _fixture(*, gstin="", payee_name="", letterhead=True, degree_type="Diploma",
             placement=Institute.LetterheadPlacement.LEFT):
    # Suffixed so a test can build two institutes (the placement
    # variants) without tripping the unique codes.
    n = Institute.objects.count() or ""
    institute = Institute.objects.create(
        name=f"JD Institute of Fashion Technology{n}", code=f"JDI{n}",
        letterhead_placement=placement,
        letterhead_title="Corporate Center" if letterhead else "",
        address="#40, Swan house, 4th cross,\nResidency Road, Bangalore-560025"
                if letterhead else "",
        phone="+91 99019 99903" if letterhead else "",
        email="jdfashion@jdindia.com" if letterhead else "",
        gstin=gstin, payee_name=payee_name,
    )
    campus, _ = Campus.objects.get_or_create(
        code="BNG", defaults={"name": "Bangalore"},
    )
    program = Program.objects.create(
        name=f"Diploma in Fashion Business Management{n}", code=f"DFBM{n}",
        institute=institute, degree_type=degree_type,
    )
    year, _ = AcademicYear.objects.get_or_create(
        code="2026-27", defaults={
            "full_name": "2026-27", "start_date": date(2026, 6, 1),
            "end_date": date(2027, 5, 31),
        },
    )
    student = Student.objects.create(
        application_form_id=f"JDI-2026-{Student.objects.count():04d}",
        student_name="Anjalishree BK", father_name="BK Prasanna Kumar",
        gender="F", dob=date(2006, 1, 1), nationality="Indian",
        institute=institute, campus=campus, program=program,
        academic_year=year, current_address="#123, Snehal Residence",
        student_mobile="6366280706",
        student_email=f"a{Student.objects.count()}@example.com",
    )
    semester = Semester.objects.create(number=1, name="Semester 1",
                                       program=program)
    batch = Batch.objects.create(
        name=f"DFBM Aug 2026{n}", campus=campus, program=program,
        academic_year=year, start_semester=semester,
    )
    enrollment = Enrollment.objects.create(
        student=student, program=program, campus=campus, batch=batch,
        semester=semester, academic_year=year,
        status=Enrollment.Status.ACTIVE,
    )
    return enrollment


def _receipt(enrollment, **kwargs):
    kwargs.setdefault("receipt_no", f"JDBNG{FeeReceipt.objects.count() + 100}-2026")
    kwargs.setdefault("basic_fee", Decimal("1000"))
    kwargs.setdefault("amount", kwargs["basic_fee"])
    kwargs.setdefault("payment_mode", FeeReceipt.PaymentMode.ONLINE)
    kwargs.setdefault("instrument_ref", "IN42623155106395")
    kwargs.setdefault("received_date", date(2026, 8, 19))
    return FeeReceipt.objects.create(enrollment=enrollment, **kwargs)


class CampusLetterheadTests(TestCase):
    """Receipts head with the student's centre address when the campus
    has one (client 2026-12-02); both stationery variants must render."""

    def test_renders_with_campus_address_on_both_layouts(self):
        for placement in (Institute.LetterheadPlacement.LEFT,
                          Institute.LetterheadPlacement.RIGHT):
            base = _fixture(gstin="29AAEPD3991M2Z8", placement=placement)
            campus = base.campus
            campus.address = "Plot 12, Patto Plaza,\nPanaji, Goa - 403001"
            campus.phone = "0832 242 0000"
            campus.gstin = "30AAATJ5101D1ZL"
            campus.save()
            r = _receipt(base, amount=Decimal("1000"))
            out = render_receipt_pdf(r)
            self.assertTrue(out.startswith(b"%PDF"), placement)
