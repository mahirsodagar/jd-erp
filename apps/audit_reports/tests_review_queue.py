"""Admin review marker + dashboard review summary (2026-12-02).

* `review-summary/` returns one count per report type, only for the
  review keys the caller holds; a plain faculty gets `{}`.
* Mark-as-reviewed on 0-Hour / Batch-mentor needs its key, refuses the
  report's own author, stamps reviewed_at / reviewed_by / remarks.
* A reviewed 0-Hour report is locked for everyone (2026-12-03, as
  Lessons); `audit.zero_hour.reopen` clears the marker (back in the
  queue), the earlier remarks stay as history. Batch-mentor keeps the
  older rule: an edit to a reviewed report clears the marker.
* `?review=pending|done` filters both lists.
* Module end counts PENDING; Faculty Feedback counts unreviewed.
"""

from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.academics.tests_electives import make_faculty
from apps.audit_reports.models import (
    BatchMentorReport, CourseEndReport, FacultyFeedback, ZeroHourReport,
)
from apps.master.models import (
    AcademicYear, Batch, Campus, Institute, Program, Subject,
)
from apps.roles.models import Permission, Role

User = get_user_model()


def _user_with(name, *keys):
    u = User.objects.create_user(username=name, email=f"{name}@jd.test", password="x")
    role = Role.objects.create(name=f"T-{name}")
    for k in keys:
        p, _ = Permission.objects.get_or_create(
            key=k, defaults={"module": "audit", "label": k})
        role.permissions.add(p)
    u.roles.add(role)
    return u


class ReviewQueueTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        inst = Institute.objects.create(name="JDIFT", code="JDIFT")
        campus = Campus.objects.create(name="Main", code="MAIN")
        program = Program.objects.create(name="B.Des", code="BDES", institute=inst)
        year = AcademicYear.objects.create(
            code="26-27", start_date=date(2026, 6, 1), end_date=date(2027, 5, 31))
        subject = Subject.objects.create(name="Drawing", code="DRAW", program=program)
        cls.mentor_emp = make_faculty(code="M1", name="Mentor", campus=campus, institute=inst)
        cls.other_emp = make_faculty(code="O1", name="Other", campus=campus, institute=inst)
        cls.batch = Batch.objects.create(
            name="BD-1", program=program, campus=campus, academic_year=year,
            mentor=cls.mentor_emp)

        cls.mentor = _user_with("mentor", "academics.zero_hour.submit")
        cls.mentor_emp.user_account = cls.mentor
        cls.mentor_emp.save(update_fields=["user_account"])

        cls.admin = _user_with(
            "admin",
            "audit.zero_hour.review", "audit.batch_mentor.review",
            "audit.course_end.approve", "audit.faculty_feedback.review",
        )
        cls.zh_only = _user_with("zh", "audit.zero_hour.review")
        cls.nobody = _user_with("nobody")

        cls.zh = ZeroHourReport.objects.create(
            report_date=date(2026, 11, 3), batch=cls.batch, mentor=cls.mentor_emp,
            batch_strength=30, zero_hour_attendance=27, agenda="Portfolio",
            submitted_by=cls.mentor)
        ZeroHourReport.objects.create(
            report_date=date(2026, 11, 4), batch=cls.batch, mentor=cls.mentor_emp,
            batch_strength=30, zero_hour_attendance=20, agenda="Intro",
            submitted_by=cls.mentor)
        cls.bm = BatchMentorReport.objects.create(
            batch=cls.batch, mentor=cls.mentor_emp, year=2026, month=11,
            behavioural_notes="Fine", submitted_by=cls.mentor)
        CourseEndReport.objects.create(
            instructor=cls.other_emp, subject=subject, batch=cls.batch,
            completed_on=date(2026, 10, 30), summary="Done", hod_status="APPROVED")
        CourseEndReport.objects.create(
            instructor=cls.other_emp, subject=subject, batch=cls.batch,
            completed_on=date(2026, 9, 1), summary="Pending one",
            report_type="MID")
        FacultyFeedback.objects.create(
            faculty=cls.other_emp, year=2026, quarter=2, achievements="x")

    def _c(self, user):
        c = APIClient()
        c.force_authenticate(user)
        return c

    # --- summary -----------------------------------------------------

    def test_summary_counts_only_for_held_keys(self):
        r = self._c(self.admin).get(reverse("audit-review-summary"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data, {
            "zero_hour": 2, "batch_mentor": 1,
            "course_end": 1, "faculty_feedback": 1,
        })
        r = self._c(self.zh_only).get(reverse("audit-review-summary"))
        self.assertEqual(r.data, {"zero_hour": 2})
        r = self._c(self.nobody).get(reverse("audit-review-summary"))
        self.assertEqual(r.data, {})

    # --- mark as reviewed --------------------------------------------

    def test_mark_zero_hour_reviewed_and_count_drops(self):
        r = self._c(self.admin).post(
            reverse("zero-hour-review", args=[self.zh.id]),
            {"review_remarks": "Seen"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertIsNotNone(r.data["reviewed_at"])
        self.assertEqual(r.data["reviewed_by"], self.admin.id)
        self.assertEqual(r.data["reviewed_by_name"], self.admin.username)
        self.assertEqual(r.data["review_remarks"], "Seen")
        s = self._c(self.admin).get(reverse("audit-review-summary"))
        self.assertEqual(s.data["zero_hour"], 1)

    def test_mark_batch_mentor_reviewed_without_remarks(self):
        r = self._c(self.admin).post(
            reverse("batch-mentor-review", args=[self.bm.id]), {}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertIsNotNone(r.data["reviewed_at"])
        self.assertEqual(r.data["review_remarks"], "")

    def test_review_needs_key_and_refuses_author(self):
        r = self._c(self.nobody).post(
            reverse("zero-hour-review", args=[self.zh.id]), {}, format="json")
        self.assertEqual(r.status_code, 403)
        r = self._c(self.zh_only).post(
            reverse("batch-mentor-review", args=[self.bm.id]), {}, format="json")
        self.assertEqual(r.status_code, 403)
        # The author holding the key still cannot review their own report.
        reviewer_mentor = self.mentor
        reviewer_mentor.roles.first().permissions.add(
            Permission.objects.get(key="audit.zero_hour.review"))
        r = self._c(reviewer_mentor).post(
            reverse("zero-hour-review", args=[self.zh.id]), {}, format="json")
        self.assertEqual(r.status_code, 403)
        self.assertIn("own report", r.data["detail"])

    # --- review locks 0-Hour (2026-12-03, same as Lessons) ----------------

    def test_reviewed_zero_hour_is_locked_until_reopened(self):
        self._c(self.admin).post(
            reverse("zero-hour-review", args=[self.zh.id]),
            {"review_remarks": "Seen"}, format="json")
        # Filler can neither edit nor delete; *_any holders are locked too.
        r = self._c(self.mentor).patch(
            reverse("zero-hour-detail", args=[self.zh.id]),
            {"agenda": "Portfolio v2"}, format="json")
        self.assertEqual(r.status_code, 400, r.data)
        self.assertIn("reviewed", r.data["detail"])
        editor = _user_with("zh_editor", "academics.zero_hour.edit_any",
                            "academics.zero_hour.delete_any")
        self.assertEqual(self._c(editor).patch(
            reverse("zero-hour-detail", args=[self.zh.id]),
            {"agenda": "x"}, format="json").status_code, 400)
        self.assertEqual(self._c(editor).delete(
            reverse("zero-hour-detail", args=[self.zh.id])).status_code, 400)
        # Reopen needs its own key; the review key alone is not enough.
        self.assertEqual(self._c(self.zh_only).post(
            reverse("zero-hour-reopen", args=[self.zh.id]),
            {}, format="json").status_code, 403)
        opener = _user_with("zh_opener", "audit.zero_hour.reopen")
        r = self._c(opener).post(
            reverse("zero-hour-reopen", args=[self.zh.id]),
            {"review_remarks": "Fix the agenda"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertIsNone(r.data["reviewed_at"])
        self.assertIsNone(r.data["reviewed_by"])
        self.assertEqual(r.data["review_remarks"], "Seen")  # history kept
        self.assertEqual(
            self._c(self.admin).get(reverse("audit-review-summary")).data["zero_hour"], 2)
        # Unlocked: the filler edits again; reopening twice is refused.
        r = self._c(self.mentor).patch(
            reverse("zero-hour-detail", args=[self.zh.id]),
            {"agenda": "Portfolio v2"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self._c(opener).post(
            reverse("zero-hour-reopen", args=[self.zh.id]),
            {}, format="json").status_code, 400)

    # --- list filter ---------------------------------------------------

    def test_review_filter_on_lists(self):
        self._c(self.admin).post(
            reverse("zero-hour-review", args=[self.zh.id]), {}, format="json")
        c = self._c(self.admin)
        pending = c.get(reverse("zero-hour-list-create"), {"review": "pending"})
        self.assertEqual(pending.data["count"], 1)
        done = c.get(reverse("zero-hour-list-create"), {"review": "done"})
        self.assertEqual(done.data["count"], 1)
        self.assertEqual(done.data["results"][0]["id"], self.zh.id)
        bm = c.get(reverse("batch-mentor-list-create"), {"review": "pending"})
        self.assertEqual(len(bm.data), 1)
        bm_done = c.get(reverse("batch-mentor-list-create"), {"review": "done"})
        self.assertEqual(len(bm_done.data), 0)

    def test_review_key_alone_sees_every_report(self):
        c = self._c(self.zh_only)
        r = c.get(reverse("zero-hour-list-create"))
        self.assertEqual(r.data["count"], 2)
