"""The fee overview the undertaking prints.

The PDF itself is binary, so these assert the numbers and the wording of
each money row — which installment counts as the up-front payment, that
a paid row says when and how it was paid while an unpaid one says when
it is due, and that the balance excludes what was already taken.
"""

import io
from datetime import date, datetime
from decimal import Decimal

from django.core.files.base import ContentFile
from django.test import TestCase
from django.utils import timezone

from apps.admissions.models import Enrollment, Student
from apps.admissions.services_undertaking import (
    fee_overview, render_undertaking_pdf,
)
from apps.fees.models import Concession, FeeReceipt, Installment
from apps.leads.models import Lead
from apps.master.models import (
    AcademicYear, Batch, Campus, Institute, LeadSource, Program, Semester,
)


class UndertakingTests(TestCase):

    def setUp(self):
        self.enrollment = _fixture()

    # --- schedule --------------------------------------------------

    def test_registration_is_the_up_front_row_and_leaves_the_balance(self):
        _installment(self.enrollment, 1, "30000", kind=Installment.Kind.REGISTRATION,
                     due=date(2025, 9, 4))
        _installment(self.enrollment, 2, "72500", due=date(2026, 11, 18))
        _installment(self.enrollment, 3, "72500", due=date(2026, 12, 18))

        o = fee_overview(self.enrollment)
        self.assertEqual(o["total_fee"], Decimal("175000"))
        self.assertEqual(o["balance_due"], Decimal("145000"))
        self.assertEqual(o["balance_lines"], [
            "72500 to be paid on 18-11-26",
            "72500 to be paid on 18-12-26",
        ])

    def test_paid_rows_say_when_and_how(self):
        reg = _installment(self.enrollment, 1, "30000",
                           kind=Installment.Kind.REGISTRATION)
        _installment(self.enrollment, 2, "72500", due=date(2026, 11, 18))
        _receipt(self.enrollment, reg, "30000", date(2025, 9, 4))

        o = fee_overview(self.enrollment)
        self.assertEqual(o["upfront_line"], "30000 Paid on 04-09-25 - Online")

    def test_cancelled_receipts_do_not_mark_a_row_paid(self):
        reg = _installment(self.enrollment, 1, "30000",
                           kind=Installment.Kind.REGISTRATION,
                           due=date(2025, 9, 4))
        _receipt(self.enrollment, reg, "30000", date(2025, 9, 4),
                 status=FeeReceipt.Status.CANCELLED)

        o = fee_overview(self.enrollment)
        self.assertEqual(o["upfront_line"], "30000 to be paid on 04-09-25")

    def test_down_payment_stands_in_when_there_is_no_registration_row(self):
        _installment(self.enrollment, 1, "50000", description="Down payment")
        _installment(self.enrollment, 2, "50000", due=date(2026, 11, 18))

        o = fee_overview(self.enrollment)
        self.assertEqual(o["balance_due"], Decimal("50000"))
        self.assertEqual(len(o["balance_lines"]), 1)

    def test_concession_counts_towards_the_total_fee(self):
        _installment(self.enrollment, 1, "30000",
                     kind=Installment.Kind.REGISTRATION)
        Concession.objects.create(enrollment=self.enrollment,
                                  amount=Decimal("5000"), reason="Merit",
                                  status=Concession.Status.APPROVED)

        o = fee_overview(self.enrollment)
        self.assertEqual(o["total_fee"], Decimal("35000"))
        self.assertEqual(o["concession"], Decimal("5000"))

    def test_pending_concession_is_ignored(self):
        _installment(self.enrollment, 1, "30000",
                     kind=Installment.Kind.REGISTRATION)
        Concession.objects.create(enrollment=self.enrollment,
                                  amount=Decimal("5000"), reason="Merit")

        self.assertEqual(fee_overview(self.enrollment)["total_fee"],
                         Decimal("30000"))

    # --- rendering -------------------------------------------------

    # --- application fee ---------------------------------------------

    def test_application_fee_is_its_own_row_and_out_of_tuition(self):
        _installment(self.enrollment, 1, "30000", kind=Installment.Kind.REGISTRATION)
        _installment(self.enrollment, 2, "72500")
        _paid_application_fee(self.enrollment, "1000",
                              datetime(2026, 9, 4, 11, 0))

        o = fee_overview(self.enrollment)
        self.assertEqual(o["application_fee_line"], "1000 Paid on 04-09-26")
        self.assertEqual(o["total_fee"], Decimal("102500"))
        self.assertEqual(o["tuition_fee"], Decimal("101500"))
        # What is still owed doesn't depend on the application fee.
        self.assertEqual(o["balance_due"], Decimal("72500"))

    def test_hand_recorded_application_fee_is_picked_up(self):
        """Not only gateway payments — a fee a counsellor marked paid on
        the lead prints too."""
        _paid_application_fee(self.enrollment, "500",
                              datetime(2026, 8, 1, 10, 0), mode="CASH")
        self.assertEqual(fee_overview(self.enrollment)["application_fee_line"],
                         "500 Paid on 01-08-26")

    def test_no_lead_or_unpaid_fee_leaves_tuition_as_the_total(self):
        _installment(self.enrollment, 1, "50000")
        o = fee_overview(self.enrollment)
        self.assertEqual(o["application_fee_line"], "")
        self.assertEqual(o["tuition_fee"], Decimal("50000"))

        lead = _lead_for(self.enrollment)
        lead.save()
        o = fee_overview(self.enrollment)
        self.assertEqual(o["application_fee_line"], "")
        self.assertEqual(o["tuition_fee"], Decimal("50000"))

    def test_renders_with_application_fee(self):
        _installment(self.enrollment, 1, "50000")
        _paid_application_fee(self.enrollment, "1000",
                              datetime(2026, 9, 4, 11, 0))
        self.assertTrue(render_undertaking_pdf(self.enrollment).startswith(b"%PDF"))

    def test_renders_diploma(self):
        _installment(self.enrollment, 1, "30000",
                     kind=Installment.Kind.REGISTRATION)
        _installment(self.enrollment, 2, "72500", due=date(2026, 11, 18))
        out = render_undertaking_pdf(self.enrollment, remarks="Batch shifted",
                                     submitted_by="Kutheja Sarwath")
        self.assertTrue(out.startswith(b"%PDF"))
        self.assertGreater(len(out), 2000)

    def test_no_signature_block_even_when_one_is_on_file(self):
        """The schedule has no signature boxes (removed 2026-11-17), so an
        institute signature on file is never embedded in it."""
        institute = self.enrollment.student.institute
        institute.signature.save("sig.png", ContentFile(_png_bytes()),
                                 save=True)
        self.addCleanup(institute.signature.delete, save=False)

        out = render_undertaking_pdf(self.enrollment)
        self.assertNotIn(b"/Subtype /Image", out)
        self.assertNotIn(b"Authorised Signatory", out)

    def test_right_placement_stationery_renders(self):
        institute = self.enrollment.student.institute
        institute.letterhead_placement = Institute.LetterheadPlacement.RIGHT
        institute.save(update_fields=["letterhead_placement"])
        self.assertTrue(
            render_undertaking_pdf(self.enrollment).startswith(b"%PDF"),
        )

    def test_renders_degree_program_with_no_schedule_at_all(self):
        """An enrollment with no installments yet must still print — the
        counsellor generates the undertaking while setting the fee up."""
        e = _fixture(degree_type="M.Sc", code_suffix="2")
        self.assertTrue(render_undertaking_pdf(e).startswith(b"%PDF"))


# --- fixtures ----------------------------------------------------------

def _png_bytes() -> bytes:
    """A tiny real PNG — fpdf2 decodes the image, so a stub won't do."""
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (0, 0, 90)).save(buf, format="PNG")
    return buf.getvalue()


def _fixture(*, degree_type="Diploma", code_suffix=""):
    institute, _ = Institute.objects.get_or_create(
        code="JDI", defaults={
            "name": "JD Institute of Fashion Technology",
            "letterhead_title": "Corporate Center",
            "address": "#40, Swan house, 4th cross,\nResidency Road, Bangalore-560025",
            "phone": "+91 99019 99903", "email": "jdfashion@jdindia.com",
            "gstin": "29AAEPD3991M2Z8",
        },
    )
    campus, _ = Campus.objects.get_or_create(code="BNG",
                                             defaults={"name": "Bangalore"})
    program = Program.objects.create(
        name=f"Diploma in Fashion Design{code_suffix}",
        code=f"DFD{code_suffix}", institute=institute,
        degree_type=degree_type, duration_months=12,
    )
    year, _ = AcademicYear.objects.get_or_create(
        code="2026-27", defaults={
            "full_name": "2026-27", "start_date": date(2026, 6, 1),
            "end_date": date(2027, 5, 31),
        },
    )
    student = Student.objects.create(
        application_form_id=f"JDI-2026-000{code_suffix or '1'}",
        student_name="Kuruva Srujan", gender="M", dob=date(2006, 1, 1),
        nationality="Indian", institute=institute, campus=campus,
        program=program, academic_year=year, student_mobile="6300757263",
        student_email=f"srujan{code_suffix}@example.com",
    )
    semester = Semester.objects.create(number=1, name="Semester 1",
                                       program=program)
    batch = Batch.objects.create(
        name=f"Nov 2026{code_suffix}", campus=campus, program=program,
        academic_year=year, start_semester=semester,
    )
    return Enrollment.objects.create(
        student=student, program=program, campus=campus, batch=batch,
        semester=semester, academic_year=year,
        status=Enrollment.Status.ACTIVE,
    )


def _installment(enrollment, sequence, amount, *, kind=None, due=None,
                 description=""):
    return Installment.objects.create(
        enrollment=enrollment, sequence=sequence, amount=Decimal(amount),
        kind=kind or Installment.Kind.COURSE, due_date=due or date(2026, 11, 18),
        description=description or f"Installment {sequence}",
    )


def _receipt(enrollment, installment, amount, received, *, status=None):
    return FeeReceipt.objects.create(
        enrollment=enrollment, installment=installment,
        receipt_no=f"JDBNG{FeeReceipt.objects.count() + 1:04d}-2026",
        basic_fee=Decimal(amount), amount=Decimal(amount),
        payment_mode=FeeReceipt.PaymentMode.ONLINE, received_date=received,
        status=status or FeeReceipt.Status.ACTIVE,
    )


def _lead_for(enrollment):
    student = enrollment.student
    lead = Lead.objects.create(
        name=student.student_name, phone=student.student_mobile,
        email=student.student_email, campus=enrollment.campus,
        program=enrollment.program,
        source=LeadSource.objects.get_or_create(
            slug="website", defaults={"name": "Website"})[0],
    )
    student.lead_origin = lead
    student.save(update_fields=["lead_origin"])
    return lead


def _paid_application_fee(enrollment, amount, paid_at, *, mode="ONLINE"):
    lead = _lead_for(enrollment)
    lead.application_fee_amount = Decimal(amount)
    lead.application_fee_paid_at = timezone.make_aware(paid_at)
    lead.application_fee_mode = mode
    lead.save()
    return lead


class UndertakingCampusLetterheadTests(TestCase):

    def test_renders_with_campus_address(self):
        enrollment = _fixture(code_suffix="C")
        campus = enrollment.campus
        campus.address = "Plot 12, Patto Plaza,\nPanaji, Goa - 403001"
        campus.gstin = "30AAATJ5101D1ZL"
        campus.save()
        out = render_undertaking_pdf(enrollment, submitted_by="Accounts")
        self.assertTrue(out.startswith(b"%PDF"))
