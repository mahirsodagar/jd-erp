"""Student leave bell notifications and e-mails.

Bell: applied → the batch mentor (who decides it); approved / rejected →
the student.

E-mails go via the notifications layer (ZeptoMail, From
no-reply@dkul.in). Every send writes a NotificationDispatchLog row
(GFK → the application) for audit.

    submitted → `student_leaves.applied.email`
                To batch mentor; CC module mentor + student's CCs + student;
                Reply-To the student
    approved  → `student_leaves.accepted.email`
                To student; Reply-To the batch mentor

The campus leave inboxes (settings LEAVE_CAMPUS_INBOXES) are for STAFF
leave only and are not copied here (client, 2026-12-21).

Both templates use the same variables (names must match exactly):
    Student_Name, Leave_Start_Date, Leave_End_Date, Leave_Count, Reason
"""

from __future__ import annotations

import logging

from apps.notifications.inapp import notify, user_by_email
from apps.notifications.models import InAppNotification
from apps.notifications.services import queue_notification

from .models import StudentLeaveApplication

log = logging.getLogger(__name__)

APPLIED_KEY = "student_leaves.applied.email"
ACCEPTED_KEY = "student_leaves.accepted.email"

_DATE_FMT = "%d-%m-%Y"


def leave_context(app: StudentLeaveApplication) -> dict:
    from apps.notifications.context import student_vars

    return {
        **student_vars(app.student),
        "Leave_Start_Date": app.leave_date.strftime(_DATE_FMT),
        "Leave_End_Date": app.leave_edate.strftime(_DATE_FMT),
        "Leave_Count": str(app.days),
        "Reason": app.student_remarks or "-",
    }


def _queue(app, key, recipient, cc="", reply_to=""):
    """Never raises — a mail failure must not undo the leave action."""
    try:
        return queue_notification(
            template_key=key, recipient=recipient,
            context={**leave_context(app), "reply_to": reply_to},
            cc=cc, related=app,
        )
    except Exception:  # noqa: BLE001 — log and move on
        log.exception("student leave %s: %s mail failed", app.pk, key)
        return None


def _span(app: StudentLeaveApplication) -> str:
    start = app.leave_date.strftime(_DATE_FMT)
    if app.leave_date == app.leave_edate:
        return f"{start} (1 day)"
    return f"{start} to {app.leave_edate.strftime(_DATE_FMT)} ({app.days} days)"


def bell_leave_applied(app: StudentLeaveApplication) -> int:
    """Tell the batch mentor's login that a leave is waiting for them."""
    return notify(
        [user_by_email(app.batch_mentor_email)],
        kind=InAppNotification.Kind.LEAVE,
        title=f"Student leave request from {app.student.student_name}",
        body=f"{_span(app)}. {app.student_remarks or ''}".strip(),
        link="/student-leaves",
    )


def bell_leave_decided(app: StudentLeaveApplication) -> int:
    """Tell the student's login that their leave was approved / rejected."""
    return notify(
        [app.student.user_account],
        kind=InAppNotification.Kind.LEAVE,
        title=f"Leave {app.get_status_display().lower()}",
        body=f"{_span(app)}. {app.approver_remarks or ''}".strip(),
        link="/portal/leaves",
    )


def send_leave_applied(app: StudentLeaveApplication):
    """Mail the batch mentor that a student applied for leave."""
    to = (app.batch_mentor_email or "").strip()
    if not to:
        log.warning("student leave %s has no batch mentor email", app.pk)
        return None
    cc, seen = [], {to.lower()}
    for e in [app.module_mentor_email, *(app.cc_emails or []),
              app.student.student_email]:
        e = (e or "").strip()
        if e and e.lower() not in seen:
            seen.add(e.lower())
            cc.append(e)
    return _queue(app, APPLIED_KEY, to, ",".join(cc),
                  reply_to=(app.student.student_email or "").strip())


def send_leave_accepted(app: StudentLeaveApplication):
    """Mail the student that their leave was approved."""
    recipient = (app.student.student_email or "").strip()
    if not recipient:
        log.warning("student leave %s approved but student has no email", app.pk)
        return None
    return _queue(app, ACCEPTED_KEY, recipient,
                  reply_to=(app.batch_mentor_email or "").strip())
