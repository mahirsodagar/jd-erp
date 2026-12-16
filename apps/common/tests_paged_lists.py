"""`?page=` on the lists that used to stop at 500 / 1000 rows: every row is
reachable, no row repeats across pages, and the plain list is unchanged."""

from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.academics.tests_electives import make_faculty
from apps.admissions.models import Student
from apps.audit_reports.models import (
    AuditForm, AuditSubmission, CourseEndReport, StudentFeedback,
)
from apps.master.models import (
    AcademicYear, Batch, Campus, Institute, Program, Subject,
)

PAGED_URLS = (
    "/api/academics/schedule/",
    "/api/academics/assignments/",
    "/api/academics/tests/",
    "/api/leaves/allocations/",
    "/api/leaves/applications/",
    "/api/audit-reports/course-end/",
    "/api/audit-reports/batch-mentor/",
    "/api/audit-reports/feedback/",
    "/api/audit-reports/faculty-feedback/",
    "/api/audit-reports/submissions/",
    "/api/audit-reports/zero-hour/",
    "/api/academics/marks/",
    "/api/leads/reports/followups/",
    "/api/leads/reports/user-report/",
    "/api/hr/relieving/",
    "/api/hr/relieving/report/",
    "/api/users/",
    "/api/courseware/topics/",
    "/api/leaves/reports/summary/?start_date=2026-01-01&end_date=2026-12-31",
    "/api/student-leaves/",
    "/api/student-leaves/report/",
    "/api/student-documents/",
    "/api/tasks/",
)


class PagedListTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        inst = Institute.objects.create(name="JDIFT", code="JDIFT")
        campus = Campus.objects.create(name="Main", code="MAIN")
        program = Program.objects.create(name="B.Des", code="BDES", institute=inst)
        year = AcademicYear.objects.create(
            code="26-27", start_date=date(2026, 6, 1), end_date=date(2027, 5, 31))
        cls.batch = Batch.objects.create(
            name="BD-1", program=program, campus=campus, academic_year=year)
        cls.fac = make_faculty(code="E1", name="Ann", campus=campus, institute=inst)
        cls.subjects = [
            Subject.objects.create(name=f"Sub {i}", code=f"S{i}", program=program)
            for i in range(25)]
        # All on one date: the page order must still be stable.
        for s in cls.subjects:
            CourseEndReport.objects.create(
                instructor=cls.fac, subject=s, batch=cls.batch,
                completed_on=date(2026, 7, 1))
        cls.student = Student.objects.create(
            application_form_id="AF-1", student_name="Riya", gender="F",
            dob="2000-01-01", nationality="INDIAN", category="GENERAL",
            institute=inst, campus=campus, program=program, academic_year=year)
        cls.admin = get_user_model().objects.create_superuser(
            username="admin", password="x", email="a@example.com")

    def setUp(self):
        self.c = APIClient()
        self.c.force_authenticate(self.admin)

    def test_every_list_answers_with_the_envelope(self):
        for url in PAGED_URLS:
            with self.subTest(url=url):
                sep = "&" if "?" in url else "?"
                r = self.c.get(f"{url}{sep}page=1&page_size=10&scope=all")
                self.assertEqual(r.status_code, 200, r.content)
                self.assertLessEqual({"count", "results"}, set(r.json()))

    def test_pages_cover_every_row_once(self):
        url = reverse("course-end-list-create")
        ids = []
        for page in (1, 2, 3):
            data = self.c.get(url, {"page": page, "page_size": 10}).json()
            self.assertEqual(data["count"], 25)
            ids += [r["id"] for r in data["results"]]
        self.assertEqual(len(ids), 25)
        self.assertEqual(len(set(ids)), 25)

    def test_page_past_the_end_returns_the_last_page(self):
        r = self.c.get(reverse("course-end-list-create"),
                       {"page": 9, "page_size": 10})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.json()["results"]), 5)

    def test_without_page_the_plain_list_stays(self):
        r = self.c.get(reverse("course-end-list-create"))
        self.assertIsInstance(r.json(), list)
        self.assertEqual(len(r.json()), 25)

    def test_feedback_averages_cover_all_rows_not_one_page(self):
        for i, s in enumerate(self.subjects[:12]):
            StudentFeedback.objects.create(
                student=self.student, subject=s, instructor=self.fac,
                batch=self.batch, type="MIDWAY",
                rating_overall=5 if i < 6 else 3, rating_clarity=4)
        data = self.c.get("/api/audit-reports/feedback/",
                          {"page": 1, "page_size": 10}).json()
        self.assertEqual((data["count"], len(data["results"])), (12, 10))
        self.assertEqual(data["summary"]["overall"], 4)
        self.assertEqual(data["summary"]["clarity"], 4)

    def test_filled_forms_role_filter_pages(self):
        form = AuditForm.objects.create(title="F", created_by=self.admin)
        from apps.roles.models import Role
        role = Role.objects.create(name="Auditor X")
        form.roles.add(role)
        for _ in range(11):
            AuditSubmission.objects.create(form=form, submitted_by=self.admin)
        data = self.c.get("/api/audit-reports/submissions/",
                          {"role": role.pk, "page": 2, "page_size": 10}).json()
        self.assertEqual((data["count"], len(data["results"])), (11, 1))

    def test_tasks_search_pages_and_csv(self):
        from apps.tasks.models import Task
        for i in range(12):
            Task.objects.create(
                name=f"Poster {i}", description="print", end_date=date(2026, 8, 1),
                assignee=self.admin, created_by=self.admin)
        Task.objects.create(name="Other", end_date=date(2026, 8, 1),
                            assignee=self.admin, created_by=self.admin)
        data = self.c.get("/api/tasks/", {"q": "poster", "page": 2,
                                          "page_size": 10}).json()
        self.assertEqual((data["count"], len(data["results"])), (12, 2))
        self.assertEqual(len(self.c.get("/api/tasks/").json()), 13)
        csv = self.c.get("/api/tasks/", {"q": "poster", "output": "csv"})
        lines = csv.content.decode("utf-8-sig").strip().splitlines()
        self.assertEqual(len(lines), 13)
        self.assertTrue(lines[0].startswith("Sl No,Task Name"))
        self.assertIn("01-08-2026,Pending,admin,admin", lines[1])

    def test_student_leave_report_pages_and_csv(self):
        from apps.student_leaves.models import StudentLeaveApplication
        for _ in range(11):
            StudentLeaveApplication.objects.create(
                student=self.student, leave_date=date(2026, 8, 1),
                leave_edate=date(2026, 8, 2), student_remarks="fever",
                batch_mentor_email="m@x.in")
        url = "/api/student-leaves/report/"
        data = self.c.get(url, {"page": 2, "page_size": 10}).json()
        self.assertEqual((data["count"], len(data["results"])), (11, 1))
        csv = self.c.get(url, {"output": "csv"})
        lines = csv.content.decode("utf-8-sig").strip().splitlines()
        self.assertEqual(len(lines), 12)
        self.assertIn("AF-1,Riya,01-08-2026,02-08-2026,2,fever,Submitted", lines[1])

    def test_user_report_page_keeps_the_period(self):
        paged = self.c.get("/api/leads/reports/user-report/",
                           {"page": 1, "period": "7d"}).json()
        plain = self.c.get("/api/leads/reports/user-report/",
                           {"period": "7d"}).json()
        self.assertEqual(set(plain) - {"rows"},
                         set(paged) - {"count", "next", "previous", "results"})
