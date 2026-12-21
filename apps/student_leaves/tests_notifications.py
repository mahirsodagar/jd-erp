"""Student leave mail does NOT copy the campus leave inbox: those are for
staff leave only (client, 2026-12-21; reverses 2026-11-20)."""

from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from apps.student_leaves.notifications import (
    send_leave_accepted, send_leave_applied,
)


def _app(campus_code="GOA", **extra):
    student = SimpleNamespace(
        student_name="Asha", student_email="asha@example.com",
        campus=SimpleNamespace(code=campus_code),
    )
    fields = dict(
        pk=1, student=student,
        leave_date=date(2026, 11, 20), leave_edate=date(2026, 11, 21),
        days=2, student_remarks="fever",
        batch_mentor_email="mentor@jdinstitute.edu.in",
        module_mentor_email="module@jdinstitute.edu.in",
        cc_emails=[],
    )
    fields.update(extra)
    return SimpleNamespace(**fields)


@override_settings(
    LEAVES_HR_INBOX="leave@jdinstitute.edu.in",
    LEAVE_CAMPUS_INBOXES={"GOA": "leave.goa@jdinstitute.edu.in", "COK": ""},
)
class StudentLeaveCcTests(SimpleTestCase):
    def _sent(self, fn, app):
        with patch("apps.student_leaves.notifications.queue_notification") as q:
            fn(app)
        return q.call_args.kwargs

    def test_applied_does_not_copy_the_campus_leave_inbox(self):
        kw = self._sent(send_leave_applied, _app())
        self.assertEqual(kw["recipient"], "mentor@jdinstitute.edu.in")
        self.assertEqual(
            kw["cc"].split(","),
            ["module@jdinstitute.edu.in", "asha@example.com"],
        )

    def test_accepted_goes_to_the_student_only(self):
        kw = self._sent(send_leave_accepted, _app())
        self.assertEqual(kw["recipient"], "asha@example.com")
        self.assertEqual(kw["cc"], "")

    def test_no_fallback_to_the_hr_inbox(self):
        for fn in (send_leave_applied, send_leave_accepted):
            kw = self._sent(fn, _app(campus_code="COK"))
            self.assertNotIn("leave@", kw["cc"])
