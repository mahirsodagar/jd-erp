"""Relieving workflow emails — ported from legacy `hr/hrsave.php`.

Legacy sent four mails:

  apply      → approver 1, cc approvers 2–4        (employee_relieving_application)
  reject     → approver 1, cc approvers 2–4        (employee_relieving_application_rejected)
  completion → employee's PERSONAL mail, cc approvers + institutional
               mail, relieving letter PDF attached  (relieving_letter_employee)
  experience → HR button, sent separately: employee's personal mail,
               cc final approver, experience letter PDF attached
                                                    (experience_letter_employee)

Bell: whoever has to decide next is told when it becomes their turn
(on apply, then after each approval); the applicant is told the outcome;
on completion HR is told the experience letter is waiting to be sent. It
is NOT sent automatically: HR holds it until settlement (user decision,
2026-12-21).

Legacy hard-coded the four approver addresses; here the chain is the
per-application snapshot in `RelievingApproval`, taken from the
institute's Relieving Managers master (L1–L4). A PART_TIME application
("Full time to Part time") uses the same apply / reject mails and, on
completion, a plain approval mail instead of the letter.
Legacy's personal / institutional mail (`emp_email2` / `emp_email1`) map
to `Employee.email_alternate` / `email_primary`. The letter goes to the
personal address because the institutional mailbox is typically closed
once the employee is relieved.

Every send is recorded as a `NotificationDispatchLog` row (linked to the
application) with the transport's verdict. Delivery never raises — a mail
failure must not undo an approval or a finalization.
"""

import logging

from django.contrib.auth import get_user_model

from apps.notifications.inapp import notify, user_by_email
from apps.notifications.models import InAppNotification, NotificationDispatchLog

from .letters import render_experience_letter, render_relieving_letter
from .models import RelievingApplication, RelievingApproval

logger = logging.getLogger(__name__)

# System e-mail keys (apps.notifications.registry; wording editable under
# Communication → System Emails) also registered in
# settings.EMAIL_REPLY_TO_POLICY. Mail leaves From no-reply@dkul.in;
# replies go to the first approver in the chain (the manager handling
# the application), else the Principal's inbox.
TPL_APPLICATION = "hr.relieving.application.email"
TPL_REJECTED = "hr.relieving.application_rejected.email"
TPL_APPROVED = "hr.relieving.application_approved.email"  # PART_TIME completion
TPL_RELIEVING_LETTER = "hr.relieving.letter.email"
TPL_EXPERIENCE_LETTER = "hr.relieving.experience_letter.email"


# --- Plumbing ------------------------------------------------------

def _approver_emails(application) -> list[str]:
    """Approver addresses in level order, skipped / unset levels dropped."""
    rows = (application.approvals
            .exclude(status=RelievingApproval.Status.SKIPPED)
            .select_related("approver")
            .order_by("level"))
    out: list[str] = []
    for row in rows:
        addr = (row.approver.email_primary if row.approver else "") or ""
        if addr and addr.lower() not in (a.lower() for a in out):
            out.append(addr)
    return out


def _join(*groups) -> str:
    """Comma-joined, de-duplicated (case-insensitive), blanks dropped."""
    seen, out = set(), []
    for group in groups:
        for addr in ([group] if isinstance(group, str) else group):
            addr = (addr or "").strip()
            if addr and addr.lower() not in seen:
                seen.add(addr.lower())
                out.append(addr)
    return ", ".join(out)


def _send(*, template: str, application, to: str, cc: str, context: dict,
          attachments=()) -> NotificationDispatchLog:
    """One relieving mail from its system e-mail template (Communication
    → System Emails), logged in NotificationDispatchLog."""
    from apps.notifications.context import employee_vars
    from apps.notifications.services import send_system_email

    # Don't CC the primary recipient.
    cc = _join([c for c in cc.split(",") if c.strip().lower() != to.lower()])

    # Reply-To = the approver handling this application (L1), unless
    # the mail is addressed to them — then the next in the chain. With
    # no approver left, the policy falls back to the Principal of the
    # employee's campus (token PRINCIPAL reads campus_code).
    approvers = _approver_emails(application)
    handler = next((a for a in approvers if a.lower() != to.lower()), "")

    emp = getattr(application, "employee", None)
    return send_system_email(
        template, recipient=to, cc=cc, related=application,
        context={**employee_vars(emp), **context, "reply_to": handler},
        attachments=attachments,
    )


def _safe_send(**kw) -> NotificationDispatchLog | None:
    """Letter rendering or logging can fail too — never let that escape."""
    try:
        return _send(**kw)
    except Exception:  # pragma: no cover — defensive
        logger.exception(
            "Relieving email %s failed for application %s",
            kw.get("template"), getattr(kw.get("application"), "pk", None),
        )
        return None


# --- Events --------------------------------------------------------

def _kind(application) -> tuple[str, str]:
    """(subject noun, last-day caption) per application type."""
    if application.is_relieving:
        return "Relieving", "Last Working Date"
    return "Full-time to Part-time", "Last Working Date as Full-time"


def _login_of(employee):
    return employee.user_account or user_by_email(employee.email_primary)


def bell_next_approver(application) -> int:
    """Tell the approver whose turn it is. Nothing to do once the
    application is rejected, withdrawn or fully approved."""
    if application.status not in (
        RelievingApplication.Status.SUBMITTED,
        RelievingApplication.Status.IN_REVIEW,
    ):
        return 0
    row = (application.approvals
           .filter(status=RelievingApproval.Status.PENDING)
           .select_related("approver__user_account")
           .order_by("level").first())
    if row is None or row.approver is None:
        return 0
    emp = application.employee
    noun, caption = _kind(application)
    return notify(
        [_login_of(row.approver)],
        kind=InAppNotification.Kind.OTHER,
        title=f"{noun} application from {emp.full_name} needs your approval",
        body=f"{caption}: {application.last_working_date_requested:%d %b %Y}. "
             f"{application.reason or ''}".strip(),
        link="/hr/relieving/dashboard",
    )


def _bell_applicant(application, *, title: str, body: str) -> int:
    return notify(
        [_login_of(application.employee)], kind=InAppNotification.Kind.OTHER,
        title=title, body=body, link="/hr/relieving",
    )


def bell_experience_letter_due(application) -> int:
    """Tell the people who can send the experience letter that it is
    waiting: holders of `hr.relieving.finalize` who can also open the
    application (view-all, or an approver on it). Superusers only when
    nobody else can act."""
    users = get_user_model().objects.filter(is_active=True)
    holders = users.filter(roles__permissions__key="hr.relieving.finalize")
    can_open = (
        set(users.filter(roles__permissions__key="hr.relieving.view_all")
            .values_list("pk", flat=True))
        | set(application.approvals.filter(approver__user_account__isnull=False)
              .values_list("approver__user_account_id", flat=True))
    )
    ids = set(holders.values_list("pk", flat=True)) & can_open
    if not ids:
        ids = set(users.filter(is_superuser=True).values_list("pk", flat=True))
    return notify(
        ids, kind=InAppNotification.Kind.OTHER,
        title=f"Experience letter to send: {application.employee.full_name}",
        body="Relieving is complete. Open the application and click "
             "Send experience letter when it can be released.",
        link="/hr/relieving/dashboard?status=COMPLETED",
    )


def notify_submitted(application) -> None:
    bell_next_approver(application)
    emp = application.employee
    approvers = _approver_emails(application)
    if not approvers:
        return
    noun, caption = _kind(application)
    _safe_send(
        template=TPL_APPLICATION, application=application,
        to=approvers[0], cc=_join(approvers[1:]),
        context={
            "Application_Type": noun,
            "Last_Working_Date": f"{application.last_working_date_requested:%d %b %Y}",
            "Last_Working_Date_Caption": caption,
            "Reason": application.reason or "",
        },
    )


def notify_rejected(application) -> None:
    noun, _ = _kind(application)
    _bell_applicant(
        application, title=f"{noun} application rejected",
        body=application.rejection_reason or "",
    )
    approvers = _approver_emails(application)
    if not approvers:
        return
    _safe_send(
        template=TPL_REJECTED, application=application,
        to=approvers[0], cc=_join(approvers[1:]),
        context={
            "Application_Type": noun,
            "Rejected_Level": str(application.rejected_at_level or ""),
            "Rejection_Reason": application.rejection_reason or "(none)",
        },
    )


def notify_completed(application) -> None:
    """RELIEVING: email the relieving letter to the employee (no bell:
    their login is closed by now) and tell HR the experience letter is
    waiting — HR sends that from its own button, see
    `send_experience_letter`. PART_TIME: a plain approval mail to the
    employee, cc the four approvers, so HR knows to update the employee
    record."""
    emp = application.employee
    approvers = _approver_emails(application)
    last_day = (application.last_working_date_approved
                or application.last_working_date_requested)
    inst_name = emp.institute.name

    if not application.is_relieving:
        _bell_applicant(
            application, title="Full-time to Part-time application approved",
            body=f"Last working date as full-time: {last_day:%d %b %Y}.",
        )
        to = emp.email_primary or emp.email_alternate
        if not to:
            return
        _safe_send(
            template=TPL_APPROVED, application=application,
            to=to, cc=_join(approvers),
            context={"Last_Working_Date": f"{last_day:%d %b %Y}"},
        )
        return

    bell_experience_letter_due(application)

    personal = emp.email_alternate or emp.email_primary
    if not personal:
        return

    _safe_send(
        template=TPL_RELIEVING_LETTER, application=application,
        to=personal, cc=_join(approvers, emp.email_primary),
        context={
            "Institute_Name": inst_name,
            "Last_Working_Date": f"{last_day:%d %b %Y}",
            "Letter_No": str(application.relieving_letter_no or ""),
        },
        attachments=[(
            f"{application.relieving_letter_no}.pdf",
            render_relieving_letter(application), "application/pdf",
        )],
    )


def send_experience_letter(application) -> NotificationDispatchLog | None:
    """Email the experience letter to the employee's personal mail, cc the
    final approver. Returns the dispatch log (None when the employee has
    no address or the send blew up) so the caller can report the outcome."""
    emp = application.employee
    personal = emp.email_alternate or emp.email_primary
    if not personal:
        return None
    approvers = _approver_emails(application)
    inst_name = emp.institute.name

    return _safe_send(
        template=TPL_EXPERIENCE_LETTER, application=application,
        to=personal, cc=_join(approvers[-1:]),
        context={
            "Institute_Name": inst_name,
            "Letter_No": str(application.experience_letter_no or ""),
        },
        attachments=[(
            f"{application.experience_letter_no}.pdf",
            render_experience_letter(application), "application/pdf",
        )],
    )
