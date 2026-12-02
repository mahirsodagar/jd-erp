"""Lesson plan review flow (2026-12-01).

* Sequential: HOD first; the P/VP/AM slot opens only after HOD approval.
* A reviewer decides only while their slot is PENDING (new / resubmitted).
* Reject / Needs improvement require remarks.
* The author editing after a decision resubmits: both reviews reset,
  revision + 1, old remarks kept as history, timeline logged.
* An edit of a still-pending plan keeps the revision number.
* Approved by both ⇒ locked: PATCH and DELETE are refused.
* `academics.lesson.reopen` unlocks: both reviews reset, revision + 1.
* Bell notifications reach HOD on submit, P/VP/AM after HOD approval,
  author on every decision.
* `created_by_name` is the person's name, not the username.
* Students have no lesson endpoint any more.
"""

from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import NoReverseMatch, reverse
from rest_framework.test import APIClient

from apps.academics.models import Lesson, LessonReviewLog
from apps.academics.tests_electives import make_faculty
from apps.master.models import (
    AcademicYear, Batch, Campus, Institute, Program, Subject,
)
from apps.notifications.models import InAppNotification
from apps.roles.models import Permission, Role

User = get_user_model()


class LessonReviewFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        inst = Institute.objects.create(name="JDIFT", code="JDIFT")
        cls.campus = Campus.objects.create(name="Main", code="MAIN")
        cls.program = Program.objects.create(
            name="B.Des", code="BDES", institute=inst)
        year = AcademicYear.objects.create(
            code="26-27", start_date=date(2026, 6, 1),
            end_date=date(2027, 5, 31))
        cls.batch = Batch.objects.create(
            name="BD-1", program=cls.program, campus=cls.campus,
            academic_year=year)
        cls.subject = Subject.objects.create(
            name="Pattern Making", code="PM", program=cls.program)

        def user_with(name, *keys, full_name=""):
            u = User.objects.create_user(
                username=name, email=f"{name}@x.com", password="x",
                full_name=full_name)
            role = Role.objects.create(name=f"role-{name}")
            for key in keys:
                perm, _ = Permission.objects.get_or_create(
                    key=key, defaults={"module": "academics", "label": key})
                role.permissions.add(perm)
            u.roles.add(role)
            u.campuses.add(cls.campus)
            return u

        cls.author = user_with("author", "academics.lesson.create",
                               "academics.lesson.view",
                               full_name="Asha Faculty")
        cls.hod_user = user_with("hod", "academics.lesson.view")
        cls.mentor_user = user_with("mentor", "academics.lesson.view")
        cls.admin = user_with("admin", "academics.lesson.view",
                              "academics.lesson.reopen")
        cls.hod_emp = make_faculty(code="E001", name="Hod", campus=cls.campus,
                                   institute=inst)
        cls.hod_emp.user_account = cls.hod_user
        cls.hod_emp.save(update_fields=["user_account"])
        cls.mentor_emp = make_faculty(code="E002", name="Mentor",
                                      campus=cls.campus, institute=inst)
        cls.mentor_emp.user_account = cls.mentor_user
        cls.mentor_emp.save(update_fields=["user_account"])

    def setUp(self):
        self.lesson = Lesson.objects.create(
            batch=self.batch, subject=self.subject, assignment="Draft a bodice",
            submission_due_desc="after the 4th session",
            hod=self.hod_emp, class_mentor=self.mentor_emp,
            created_by=self.author,
        )
        self.detail = reverse("lesson-detail", args=[self.lesson.pk])
        self.review = reverse("lesson-review", args=[self.lesson.pk])
        self.reopen = reverse("lesson-reopen", args=[self.lesson.pk])

    def _as(self, user):
        c = APIClient()
        c.force_authenticate(user)
        return c

    def _decide(self, user, role, decision, remarks=""):
        return self._as(user).post(
            self.review,
            {"role": role, "decision": decision, "remarks": remarks},
            format="json")

    def _approve_both(self):
        self.assertEqual(
            self._decide(self.hod_user, "HOD", "APPROVED").status_code, 200)
        self.assertEqual(
            self._decide(self.mentor_user, "MENTOR", "APPROVED").status_code,
            200)

    def _bell(self, user):
        return list(InAppNotification.objects.filter(recipient=user)
                    .values_list("title", flat=True))

    # --- create ---------------------------------------------------------

    def test_create_logs_submission_and_notifies_hod(self):
        res = self._as(self.author).post(
            reverse("lesson-list-create"),
            {"batch": self.batch.pk, "subject": self.subject.pk,
             "assignment": "x", "submission_due_desc": "later",
             "hod": self.hod_emp.pk, "class_mentor": self.mentor_emp.pk},
            format="json")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["created_by_name"], "Asha Faculty")
        self.assertEqual(res.data["revision"], 1)
        self.assertFalse(res.data["is_locked"])
        self.assertFalse(res.data["mentor_can_review"])
        logs = LessonReviewLog.objects.filter(lesson_id=res.data["id"])
        self.assertEqual([x.action for x in logs], ["SUBMITTED"])
        self.assertIn("Lesson plan awaiting your review",
                      self._bell(self.hod_user))
        # The P/VP/AM hears about it too, though they act only after
        # the HOD (2026-12-02).
        self.assertIn("Lesson plan submitted — HOD reviews first, then you",
                      self._bell(self.mentor_user))

    def test_every_decision_reaches_author_and_the_other_reviewer(self):
        # HOD approves: author + P/VP/AM ("now your turn").
        self._decide(self.hod_user, "HOD", "APPROVED")
        self.assertIn("HOD approved your lesson plan — now with the P/VP/AM",
                      self._bell(self.author))
        self.assertIn("HOD approved the lesson plan — now your turn to review",
                      self._bell(self.mentor_user))
        # P/VP/AM asks for improvements: author + HOD, remarks carried.
        self._decide(self.mentor_user, "MENTOR", "IMPROVE", "add visits")
        self.assertIn("P/VP/AM asked for improvements on your lesson plan",
                      self._bell(self.author))
        self.assertIn("P/VP/AM asked for improvements on the lesson plan",
                      self._bell(self.hod_user))
        body = InAppNotification.objects.filter(
            recipient=self.hod_user, title__startswith="P/VP/AM asked").get().body
        self.assertIn("add visits", body)
        # Nobody is told about their own action.
        self.assertNotIn("HOD approved the lesson plan — now your turn to review",
                         self._bell(self.hod_user))

    def test_hod_rejection_tells_the_mentor_nothing_is_coming(self):
        self._decide(self.hod_user, "HOD", "REJECTED", "wrong batch")
        self.assertIn("HOD rejected your lesson plan", self._bell(self.author))
        self.assertIn("HOD rejected the lesson plan", self._bell(self.mentor_user))

    def test_final_approval_tells_author_and_hod(self):
        self._approve_both()
        self.assertIn("Lesson plan approved by both reviewers", self._bell(self.author))
        self.assertIn("Lesson plan approved by both reviewers", self._bell(self.hod_user))

    def test_detail_carries_history(self):
        self._decide(self.hod_user, "HOD", "IMPROVE", "add dates")
        res = self._as(self.author).get(self.detail)
        self.assertEqual(res.status_code, 200)
        self.assertEqual([h["action"] for h in res.data["history"]],
                         ["IMPROVE"])
        self.assertEqual(res.data["history"][0]["remarks"], "add dates")

    # --- sequential review ---------------------------------------------

    def test_mentor_blocked_until_hod_approves(self):
        res = self._decide(self.mentor_user, "MENTOR", "APPROVED")
        self.assertEqual(res.status_code, 400, res.data)
        self._decide(self.hod_user, "HOD", "APPROVED")
        self.assertIn("HOD approved the lesson plan — now your turn to review",
                      self._bell(self.mentor_user))
        res = self._decide(self.mentor_user, "MENTOR", "APPROVED")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertTrue(res.data["is_locked"])
        self.assertIn("Lesson plan approved by both reviewers",
                      self._bell(self.author))

    def test_to_review_filter_is_sequential(self):
        url = reverse("lesson-list-create") + "?to_review=1"
        self.assertEqual(len(self._as(self.hod_user).get(url).data), 1)
        self.assertEqual(len(self._as(self.mentor_user).get(url).data), 0)
        self._decide(self.hod_user, "HOD", "APPROVED")
        self.assertEqual(len(self._as(self.hod_user).get(url).data), 0)
        self.assertEqual(len(self._as(self.mentor_user).get(url).data), 1)

    def test_summary_counts(self):
        url = reverse("lesson-summary")
        self.assertEqual(self._as(self.hod_user).get(url).data,
                         {"to_review": 1, "needs_attention": 0})
        self._decide(self.hod_user, "HOD", "REJECTED", "no")
        self.assertEqual(self._as(self.author).get(url).data["needs_attention"], 1)
        self.assertEqual(self._as(self.hod_user).get(url).data["to_review"], 0)

    # --- decision rules ------------------------------------------------

    def test_reject_requires_remarks(self):
        res = self._decide(self.hod_user, "HOD", "REJECTED", "")
        self.assertEqual(res.status_code, 400, res.data)
        res = self._decide(self.hod_user, "HOD", "IMPROVE", "   ")
        self.assertEqual(res.status_code, 400, res.data)

    def test_reviewer_cannot_decide_twice(self):
        res = self._decide(self.hod_user, "HOD", "IMPROVE", "add dates")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertIn("HOD asked for improvements on your lesson plan",
                      self._bell(self.author))
        res = self._decide(self.hod_user, "HOD", "APPROVED")
        self.assertEqual(res.status_code, 400, res.data)
        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.hod_status, "IMPROVE")

    def test_only_the_named_reviewer_may_decide_each_step(self):
        """Identity-only review (2026-12-02): the HOD cannot act in the
        P/VP/AM slot and vice versa, and `edit_any` does not let anyone
        decide on a reviewer's behalf. A superuser may."""
        # HOD approves their own step, then tries the P/VP/AM step.
        self.assertEqual(
            self._decide(self.hod_user, "HOD", "APPROVED").status_code, 200)
        res = self._decide(self.hod_user, "MENTOR", "APPROVED")
        self.assertEqual(res.status_code, 403, res.data)
        # P/VP/AM cannot touch the HOD slot.
        res = self._decide(self.mentor_user, "HOD", "REJECTED", "no")
        self.assertEqual(res.status_code, 403, res.data)
        # edit_any holder and a superuser are not reviewers either.
        editor = User.objects.create_user(
            username="editor", email="editor@x.com", password="x")
        role = Role.objects.create(name="role-editor")
        for key in ("academics.lesson.edit_any", "academics.lesson.view"):
            perm, _ = Permission.objects.get_or_create(
                key=key, defaults={"module": "academics", "label": key})
            role.permissions.add(perm)
        editor.roles.add(role)
        editor.campuses.add(self.campus)
        self.assertEqual(
            self._decide(editor, "MENTOR", "APPROVED").status_code, 403)
        url = reverse("lesson-list-create") + "?to_review=1"
        self.assertEqual(len(self._as(editor).get(url).data), 0)
        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.mentor_status, "PENDING")
        # A superuser is the one exception: sees it in the queue and may
        # decide either step.
        root = User.objects.create_superuser(
            username="root", email="root@x.com", password="x")
        root.campuses.add(self.campus)
        self.assertEqual(len(self._as(root).get(url).data), 1)
        res = self._decide(root, "MENTOR", "APPROVED")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertTrue(res.data["is_locked"])

    # --- author edits ---------------------------------------------------

    def test_edit_after_decision_resubmits_and_keeps_history(self):
        self._decide(self.hod_user, "HOD", "IMPROVE", "add dates")
        res = self._as(self.author).patch(
            self.detail, {"assignment": "Draft a bodice with dates"},
            format="json")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["hod_status"], "PENDING")
        self.assertEqual(res.data["mentor_status"], "PENDING")
        self.assertEqual(res.data["revision"], 2)
        self.assertIsNotNone(res.data["resubmitted_at"])
        self.assertEqual(res.data["hod_remarks"], "add dates")   # history
        self.assertEqual([h["action"] for h in res.data["history"]],
                         ["IMPROVE", "RESUBMITTED"])
        self.assertEqual(res.data["history"][1]["revision"], 2)
        self.assertIn("Lesson plan resubmitted for your review",
                      self._bell(self.hod_user))
        self.assertIn("Lesson plan resubmitted — HOD reviews first, then you",
                      self._bell(self.mentor_user))
        # The reviewer can decide again on the resubmission.
        res = self._decide(self.hod_user, "HOD", "APPROVED")
        self.assertEqual(res.status_code, 200, res.data)

    def test_edit_while_pending_keeps_revision(self):
        res = self._as(self.author).patch(
            self.detail, {"assignment": "typo fix"}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["revision"], 1)
        self.assertIsNone(res.data["resubmitted_at"])
        self.assertFalse(LessonReviewLog.objects.filter(
            lesson=self.lesson, action="RESUBMITTED").exists())

    # --- lock -----------------------------------------------------------

    def test_approved_by_both_locks_edit_and_delete(self):
        self._approve_both()
        res = self._as(self.author).get(self.detail)
        self.assertEqual(res.data["overall_status"], "APPROVED")
        self.assertTrue(res.data["is_locked"])
        res = self._as(self.author).patch(
            self.detail, {"assignment": "sneaky change"}, format="json")
        self.assertEqual(res.status_code, 400, res.data)
        res = self._as(self.author).delete(self.detail)
        self.assertEqual(res.status_code, 400, res.data)
        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.assignment, "Draft a bodice")

    def test_pending_plan_can_be_deleted_by_author(self):
        res = self._as(self.author).delete(self.detail)
        self.assertEqual(res.status_code, 204)

    # --- reopen ---------------------------------------------------------

    def test_reopen_requires_key_and_lock(self):
        res = self._as(self.admin).post(self.reopen, {}, format="json")
        self.assertEqual(res.status_code, 400, res.data)     # not locked yet
        self._approve_both()
        res = self._as(self.author).post(self.reopen, {}, format="json")
        self.assertEqual(res.status_code, 403, res.data)
        res = self._as(self.admin).post(
            self.reopen, {"remarks": "dates changed"}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertFalse(res.data["is_locked"])
        self.assertEqual(res.data["revision"], 2)
        self.assertEqual(res.data["hod_status"], "PENDING")
        self.assertEqual(res.data["history"][-1]["action"], "REOPENED")
        self.assertEqual(res.data["history"][-1]["remarks"], "dates changed")
        for u in (self.author, self.hod_user, self.mentor_user):
            self.assertIn("Lesson plan reopened for edit", self._bell(u))
        # Author can edit again now.
        res = self._as(self.author).patch(
            self.detail, {"assignment": "v2"}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["revision"], 2)   # reopen already bumped

    # --- students -------------------------------------------------------

    def test_no_portal_lesson_endpoint(self):
        with self.assertRaises(NoReverseMatch):
            reverse("portal-lessons")
