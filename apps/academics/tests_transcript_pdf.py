"""Academic Transcript + Marks Card (port of legacy aget.php grading)."""

from datetime import date, time
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.academics.models import Attendance, MarksEntry, ScheduleSlot
from apps.academics.tests_electives import make_faculty
from apps.academics.transcript_pdf import (
    MARKS_CARD_SCALE, TRANSCRIPT_SCALE, NoTranscriptYear, grade_for,
    marks_card_document, render_marks_card_pdf, render_transcript_pdf,
    roman, transcript_document, year_of_semester,
)
from apps.admissions.models import Enrollment, Student
from apps.master.models import (
    AcademicYear, Batch, Campus, Institute, Program, Semester, Subject,
    TimeSlot,
)


def _pdf_text(pdf: bytes) -> str:
    """Inflate every content stream and return the raw text operators,
    enough to assert on the words a page carries."""
    import re
    import zlib
    out = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", pdf, re.S):
        try:
            out.append(zlib.decompress(m.group(1)).decode("latin-1"))
        except zlib.error:
            pass
    return "\n".join(out)


class TranscriptPdfTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        institute = Institute.objects.create(name="JDIFT", code="JDIFT")
        campus = Campus.objects.create(name="Main", code="MAIN", city="Bangalore")
        program = Program.objects.create(
            name="B.Des", code="BDES", institute=institute,
        )
        year = AcademicYear.objects.create(
            code="26-27", start_date=date(2026, 6, 1),
            end_date=date(2027, 5, 31),
        )
        cls.sem1 = Semester.objects.create(name="Sem 1", number=1, program=program)
        cls.sem2 = Semester.objects.create(name="Sem 2", number=2, program=program)
        cls.batch = Batch.objects.create(
            name="BD-1", short_name="BD1", program=program, campus=campus,
            academic_year=year,
        )
        ts = TimeSlot.objects.create(
            label="Slot 1", start_time=time(9, 0), end_time=time(10, 0),
        )
        cls.core = Subject.objects.create(name="Core", code="CORE", program=program)
        cls.draw = Subject.objects.create(name="Drawing", code="DRAW", program=program)
        cls.noatt = Subject.objects.create(name="Theory", code="THEO", program=program)
        faculty = make_faculty(code="E1", name="Ann", campus=campus,
                               institute=institute)
        cls.student = Student.objects.create(
            application_form_id="AF-1", student_name="Stu", gender="M",
            dob="2000-01-01", nationality="INDIAN", category="GENERAL",
            institute=institute, campus=campus, program=program,
            academic_year=year,
        )
        Enrollment.objects.create(
            student=cls.student, program=program, semester=cls.sem1,
            campus=campus, batch=cls.batch, academic_year=year,
            status=Enrollment.Status.ACTIVE,
        )
        # Attendance on file in CORE / DRAW, none in THEO. It must not
        # influence the grade nor appear on either document (client,
        # 2026-11-24 score rule; 2026-11-25 column removed).
        for i, st in enumerate(["PRESENT", "PRESENT", "PRESENT", "LATE", "ABSENT"]):
            slot = ScheduleSlot.objects.create(
                batch=cls.batch, subject=cls.core, instructor=faculty,
                time_slot=ts, date=date(2026, 7, 1 + i),
            )
            Attendance.objects.create(schedule_slot=slot, student=cls.student,
                                      status=st)
        # DRAW: 1 of 1 present.
        slot = ScheduleSlot.objects.create(
            batch=cls.batch, subject=cls.draw, instructor=faculty,
            time_slot=ts, date=date(2026, 7, 10),
        )
        Attendance.objects.create(schedule_slot=slot, student=cls.student,
                                  status="PRESENT")

        def marks(subject, sem, ia, ea, published=True):
            return MarksEntry.objects.create(
                student=cls.student, subject=subject, batch=cls.batch,
                semester=sem, ia_marks=ia, ea_marks=ea,
                ia_max=D(40), ea_max=D(40), published=published,
            )

        marks(cls.core, cls.sem1, D(30), D(32))     # 62 / 80 = 77.5 -> 78
        marks(cls.draw, cls.sem2, D(40), D(40))     # 80 / 80 = 100
        marks(cls.noatt, cls.sem1, D(20), D(20))    # 40 / 80 = 50, no attendance
        marks(cls.core, cls.sem2, None, D(10), published=True)  # EA only -> NA
        marks(cls.draw, cls.sem1, D(10), D(10), published=False)  # draft

        cls.admin = get_user_model().objects.create_superuser(
            username="admin", password="x", email="a@example.com",
        )
        cls.outsider = get_user_model().objects.create_user(
            username="nobody", password="x", email="n@example.com",
        )

    # --- grading ---------------------------------------------------------

    def test_grade_bands(self):
        """Both documents use the client's eight-band scale (P is
        exactly 40 %) since the 2026-12-01 templates."""
        self.assertIs(MARKS_CARD_SCALE, TRANSCRIPT_SCALE)
        self.assertEqual(grade_for(78, TRANSCRIPT_SCALE), "A")
        self.assertEqual(grade_for(78), "A")
        self.assertEqual(grade_for(100, TRANSCRIPT_SCALE), "O")
        self.assertEqual(grade_for(80, TRANSCRIPT_SCALE), "A+")
        self.assertEqual(grade_for(49, TRANSCRIPT_SCALE), "C")
        self.assertEqual(grade_for(41, TRANSCRIPT_SCALE), "C")
        self.assertEqual(grade_for(40, TRANSCRIPT_SCALE), "P")
        self.assertEqual(grade_for(39, TRANSCRIPT_SCALE), "F")
        self.assertEqual(grade_for(44, MARKS_CARD_SCALE), "C")
        self.assertEqual(grade_for(None, MARKS_CARD_SCALE), "NA")

    def test_year_of_semester(self):
        self.assertEqual([year_of_semester(n) for n in range(1, 7)],
                         [1, 1, 2, 2, 3, 3])
        self.assertEqual([roman(n) for n in (1, 2, 3, 4, 5, 9)],
                         ["I", "II", "III", "IV", "V", "IX"])

    def test_transcript_document_groups_by_semester_published_only(self):
        doc = transcript_document(self.student)
        self.assertEqual(doc["program_name"], "B.Des")
        self.assertEqual(doc["campus_name"], "Bangalore")
        self.assertEqual(doc["registration_no"], "AF-1")
        self.assertEqual([s["semester_number"] for s in doc["semesters"]], [1, 2])
        # Both semesters sit on the Year I sheet.
        self.assertEqual([(y["year"], y["label"]) for y in doc["years"]],
                         [(1, "Year I")])
        self.assertEqual(
            [s["semester_number"] for s in doc["years"][0]["semesters"]], [1, 2])
        sem1 = {r["subject_code"]: r for r in doc["semesters"][0]["rows"]}
        # Marks only: 62/80 -> 78 -> A.
        self.assertEqual(sem1["CORE"]["score"], 78)
        self.assertEqual(sem1["CORE"]["grade"], "A")
        self.assertNotIn("attendance_pct", sem1["CORE"])
        # No attendance on file does not block the grade.
        self.assertEqual(sem1["THEO"]["score"], 50)
        self.assertEqual(sem1["THEO"]["grade"], "B")
        self.assertNotIn("DRAW", sem1)  # the draft row is excluded
        sem2 = {r["subject_code"]: r for r in doc["semesters"][1]["rows"]}
        self.assertEqual(sem2["DRAW"]["grade"], "O")
        # A missing IA still grades NA — that is missing marks, not
        # missing attendance.
        self.assertIsNone(sem2["CORE"]["score"])
        self.assertEqual(sem2["CORE"]["grade"], "NA")

    def test_marks_card_document_shares_the_transcript_data(self):
        doc = marks_card_document(self.student)
        self.assertEqual(doc["batch_name"], "BD1")
        self.assertEqual(doc["academic_year"], "26-27")
        self.assertEqual(doc["year_label"], "2026 - 2027")
        # No duration on the program: a 2-semester program spans a year.
        self.assertEqual(doc["program_span"], "2026 - 2027")
        rows = {(r["subject_code"], r["grade"])
                for y in doc["years"] for s in y["semesters"] for r in s["rows"]}
        self.assertEqual(rows, {("CORE", "A"), ("THEO", "B"), ("DRAW", "O"),
                                ("CORE", "NA")})
        self.assertEqual([b["semester_number"] for b in doc["boxes"]], [1, 2])
        self.assertNotIn("attendance_pct", doc)

    def test_program_span_from_duration(self):
        program = self.core.program
        program.duration_months = 36
        program.save(update_fields=["duration_months"])
        self.assertEqual(transcript_document(self.student)["program_span"],
                         "2026 - 2029")
        program.duration_months = None
        program.save(update_fields=["duration_months"])

    def test_no_attendance_on_either_document(self):
        """Client, 2026-11-25: no attendance column or total anywhere."""
        for pdf in (render_transcript_pdf(self.student),
                    render_marks_card_pdf(self.student)):
            text = _pdf_text(pdf)
            self.assertNotIn("Attendance", text)
            self.assertNotIn("Overall", text)
            self.assertIn("Grade", text)

    def test_pdfs_render(self):
        for pdf in (render_transcript_pdf(self.student),
                    render_marks_card_pdf(self.student)):
            self.assertTrue(pdf.startswith(b"%PDF"))

    def test_transcript_is_one_trim_sheet_for_every_semester(self):
        """216 x 303 mm sheet, both semesters boxed on one page, and
        the template's title / signature block text present."""
        pdf = render_transcript_pdf(self.student)
        # fpdf2 writes the MediaBox in points: 216mm = 612.28pt, 303mm = 858.90pt.
        self.assertIn(b"/MediaBox [0 0 612.28 858.9", pdf)
        self.assertEqual(pdf.count(b"/Type /Page\n"), 1)
        text = _pdf_text(pdf)
        for needle in ("ACADEMIC TRANSCRIPT", "B.DES", "SEMESTER 1",
                       "SEMESTER 2", "GRADE SYSTEM", "Scrutinised by",
                       "Suma M", "Principal", "Bangalore", "2026 - 2027",
                       "Corporate Office"):
            self.assertIn(needle, text, needle)
        self.assertNotIn("STATEMENT OF MARKS", text)

    def test_marks_card_is_the_framed_sheet_per_year(self):
        pdf = render_marks_card_pdf(self.student)
        # 234mm = 663.31pt, 321mm = 909.92pt.
        self.assertIn(b"/MediaBox [0 0 663.31 909.92]", pdf)
        self.assertEqual(pdf.count(b"/Type /Page\n"), 1)
        text = _pdf_text(pdf)
        for needle in ("STATEMENT OF MARKS", "B.DES - Year I", "SEMESTER 1",
                       "SEMESTER 2", "GRADE SYSTEM", "Scrutinised by",
                       "Suma M", "Principal", "Bangalore", "2026 - 2027"):
            self.assertIn(needle, text, needle)
        self.assertNotIn("ACADEMIC TRANSCRIPT", text)

    def test_many_semesters(self):
        """Marks card: semesters 1..11 = six years = six sheets; `year=`
        picks one. A semester the program defines but has nothing
        published yet (12, paired with 11) still gets its box on the
        Year VI sheet; a year with nothing published at all is skipped.
        Transcript: all twelve boxes, six a sheet, on two sheets."""
        program = self.core.program
        for n in range(3, 13):
            sem = Semester.objects.create(name=f"Sem {n}", number=n,
                                          program=program)
            if n == 12:
                continue
            if n in (7, 8):   # Year IV: defined, nothing published
                continue
            for k in range(4 + (10 if n == 5 else 0)):   # Sem 5 overflows
                subj = Subject.objects.create(
                    name=f"S{n}-{k}", code=f"S{n}{k}", program=program)
                MarksEntry.objects.create(
                    student=self.student, subject=subj, batch=self.batch,
                    semester=sem, ia_marks=D(30), ea_marks=D(30),
                    ia_max=D(40), ea_max=D(40), published=True)
        doc = transcript_document(self.student)
        self.assertEqual([y["year"] for y in doc["years"]], [1, 2, 3, 5, 6])
        self.assertEqual([b["semester_number"] for b in doc["boxes"]],
                         list(range(1, 13)))

        pdf = render_marks_card_pdf(self.student)
        self.assertEqual(pdf.count(b"/Type /Page\n"), 5)
        text = _pdf_text(pdf)
        self.assertIn("SEMESTER 11", text)
        self.assertIn("SEMESTER 12", text)
        self.assertIn("B.DES - Year VI", text)
        self.assertEqual(text.count("GRADE SYSTEM"), 5)

        pdf = render_marks_card_pdf(self.student, year=2)
        self.assertEqual(pdf.count(b"/Type /Page\n"), 1)
        text = _pdf_text(pdf)
        self.assertIn("B.DES - Year II", text)
        self.assertIn("SEMESTER 3", text)
        self.assertIn("SEMESTER 4", text)
        self.assertNotIn("SEMESTER 1\n", text)
        with self.assertRaises(NoTranscriptYear):
            render_marks_card_pdf(self.student, year=4)

        pdf = render_transcript_pdf(self.student)
        self.assertEqual(pdf.count(b"/Type /Page\n"), 2)
        text = _pdf_text(pdf)
        for n in range(1, 13):
            self.assertIn(f"SEMESTER {n}", text)
        self.assertEqual(text.count("ACADEMIC TRANSCRIPT"), 2)

    def test_year_query_param_on_the_marks_card_endpoint(self):
        c = APIClient()
        c.force_authenticate(self.admin)
        url = reverse("marks-card-student-pdf", args=[self.student.pk])
        r = c.get(url, {"year": 1})
        self.assertEqual(r.status_code, 200)
        self.assertIn("Statement_of_Marks_Year_I", r["Content-Disposition"])
        self.assertEqual(c.get(url, {"year": 2}).status_code, 404)
        self.assertEqual(c.get(url, {"year": "x"}).status_code, 400)
        # The transcript ignores `year`.
        url = reverse("transcript-student-pdf", args=[self.student.pk])
        self.assertEqual(c.get(url, {"year": 2}).status_code, 200)

    # --- endpoints -------------------------------------------------------

    def test_endpoints_serve_pdf_to_staff_and_hide_from_outsiders(self):
        c = APIClient()
        c.force_authenticate(self.admin)
        for name in ("transcript-student-pdf", "marks-card-student-pdf"):
            r = c.get(reverse(name, args=[self.student.pk]))
            self.assertEqual(r.status_code, 200, name)
            self.assertEqual(r["Content-Type"], "application/pdf")
            self.assertTrue(r.content.startswith(b"%PDF"))
        c.force_authenticate(self.outsider)
        r = c.get(reverse("transcript-student-pdf", args=[self.student.pk]))
        self.assertEqual(r.status_code, 404)

    # --- per-document keys + campus scope (2026-11-30) -------------------

    def _staff(self, *keys, campus=None):
        """A user holding exactly `keys` through one role, attached to
        `campus` (the student's own campus by default)."""
        from apps.roles.models import Permission, Role

        n = get_user_model().objects.count()
        user = get_user_model().objects.create_user(
            username=f"staff{n}", password="x", email=f"s{n}@example.com",
        )
        role = Role.objects.create(name=f"role{n}")
        for key in keys:
            perm, _ = Permission.objects.get_or_create(
                key=key, defaults={"label": key, "module": "academics"},
            )
            role.permissions.add(perm)
        role.users.add(user)
        user.campuses.add(campus or self.student.campus)
        return user

    def test_each_document_has_its_own_key(self):
        c = APIClient()
        screen = reverse("transcript-student", args=[self.student.pk])
        pdf = reverse("transcript-student-pdf", args=[self.student.pk])
        card = reverse("marks-card-student-pdf", args=[self.student.pk])

        # The on-screen key alone issues no paper.
        c.force_authenticate(self._staff("academics.transcript.view_any"))
        self.assertEqual(c.get(screen).status_code, 200)
        self.assertEqual(c.get(pdf).status_code, 404)
        self.assertEqual(c.get(card).status_code, 404)

        # Transcript download does not include the marks card, or the page.
        c.force_authenticate(self._staff("academics.transcript.download"))
        self.assertEqual(c.get(screen).status_code, 404)
        self.assertEqual(c.get(pdf).status_code, 200)
        self.assertEqual(c.get(card).status_code, 404)

        c.force_authenticate(self._staff("academics.marks_card.download"))
        self.assertEqual(c.get(pdf).status_code, 404)
        self.assertEqual(c.get(card).status_code, 200)

    def test_documents_are_scoped_to_the_callers_campuses(self):
        other = Campus.objects.create(name="Goa", code="GOA", city="Panaji")
        c = APIClient()
        for name, key in (
            ("transcript-student", "academics.transcript.view_any"),
            ("transcript-student-pdf", "academics.transcript.download"),
            ("marks-card-student-pdf", "academics.marks_card.download"),
        ):
            url = reverse(name, args=[self.student.pk])
            c.force_authenticate(self._staff(key, campus=other))
            self.assertEqual(c.get(url).status_code, 404, name)
            c.force_authenticate(self._staff(
                key, "academics.marks.view_all_campuses", campus=other,
            ))
            self.assertEqual(c.get(url).status_code, 200, name)

    def test_student_still_reaches_their_own_documents(self):
        self.student.user_account = self.outsider
        self.student.save(update_fields=["user_account"])
        c = APIClient()
        c.force_authenticate(self.outsider)
        for name in ("transcript-student", "transcript-student-pdf",
                     "marks-card-student-pdf"):
            self.assertEqual(
                c.get(reverse(name, args=[self.student.pk])).status_code, 200, name,
            )

    def test_me_endpoints_need_a_linked_student(self):
        c = APIClient()
        c.force_authenticate(self.outsider)
        self.assertEqual(c.get(reverse("transcript-me-pdf")).status_code, 400)
        self.student.user_account = self.outsider
        self.student.save(update_fields=["user_account"])
        r = c.get(reverse("marks-card-me-pdf"))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b"%PDF"))
