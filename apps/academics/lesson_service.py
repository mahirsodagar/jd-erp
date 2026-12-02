"""Business logic for Lesson plans + their sequential two-reviewer flow.

Lifecycle (2026-12-01):

* New plan            -> HOD PENDING, P/VP/AM PENDING, revision 1.
                         HOD and P/VP/AM are both notified (the HOD
                         to act, the P/VP/AM so they know it is coming).
* HOD decides         -> APPROVED opens the P/VP/AM slot ("HOD approved,
                         now your turn"); REJECTED / IMPROVE closes the
                         round. The author AND the P/VP/AM are told of
                         every HOD decision (2026-12-02).
* P/VP/AM decides     -> only after the HOD approved. The author AND
                         the HOD are told of every P/VP/AM decision.
                         Both approved ⇒ the plan is LOCKED: no edits,
                         no delete.
* Author edits        -> allowed while not locked. If any decision had
                         been recorded it is a *resubmission*: both
                         slots back to PENDING, revision + 1, both
                         reviewers notified again. Old remarks stay as
                         history.
* Admin reopens       -> `academics.lesson.reopen` on a locked plan:
                         both slots back to PENDING, revision + 1,
                         author + reviewers notified.

Every step is appended to LessonReviewLog.
"""

from django.db import transaction
from django.utils import timezone

from apps.notifications.inapp import notify

from .models import Lesson, LessonReviewLog


class LessonStateError(Exception):
    """Raised when an action is not allowed in the plan's current state."""


# Decisions a reviewer may record.
_DECISIONS = {
    Lesson.ReviewStatus.APPROVED,
    Lesson.ReviewStatus.REJECTED,
    Lesson.ReviewStatus.IMPROVE,
}

_DECISION_LABEL = {
    "APPROVED": "approved",
    "REJECTED": "rejected",
    "IMPROVE": "asked for improvements on",
}


# --- helpers ----------------------------------------------------------

def _log(lesson, *, role, action, actor, remarks=""):
    LessonReviewLog.objects.create(
        lesson=lesson, revision=lesson.revision or 1, role=role,
        action=action, remarks=remarks or "", actor=actor,
    )


def _link(lesson) -> str:
    return f"/lessons/{lesson.pk}"


def _user_of(employee):
    return getattr(employee, "user_account", None) if employee else None


def _plan_label(lesson) -> str:
    return f"{lesson.title} · {lesson.batch.name}"


def _author_label(lesson) -> str:
    u = lesson.created_by
    if not u:
        return "a faculty member"
    return getattr(u, "full_name", "") or u.get_username()


def _notify_reviewers_of_submission(lesson, *, actor, resubmitted: bool):
    """Both reviewers hear about a new / resubmitted plan: the HOD has to
    act now, the P/VP/AM is told it is on its way to them."""
    verb = "resubmitted" if resubmitted else "submitted"
    body = f"{_plan_label(lesson)} — {verb} by {_author_label(lesson)}"
    notify(
        [_user_of(lesson.hod)],
        title=("Lesson plan resubmitted for your review" if resubmitted
               else "Lesson plan awaiting your review"),
        body=body, link=_link(lesson), exclude_user=actor,
    )
    notify(
        [_user_of(lesson.class_mentor)],
        title=(f"Lesson plan {verb} — HOD reviews first, then you"),
        body=body, link=_link(lesson), exclude_user=actor,
    )


def _notify_mentor_turn(lesson, *, actor):
    notify(
        [_user_of(lesson.class_mentor)],
        title="HOD approved the lesson plan — now your turn to review",
        body=_plan_label(lesson), link=_link(lesson), exclude_user=actor,
    )


def _notify_author(lesson, *, title, actor, remarks=""):
    body = _plan_label(lesson) + (f" — {remarks}" if remarks else "")
    notify(
        [lesson.created_by], title=title, body=body,
        link=_link(lesson), exclude_user=actor,
    )


def _notify_other_reviewer(lesson, *, role, decision, actor, remarks=""):
    """Tell the reviewer who did NOT just decide what happened.

    HOD decided -> the P/VP/AM (an approval is their cue, see
    `_notify_mentor_turn`; a rejection / improvement request means
    nothing is coming to them this round). P/VP/AM decided -> the HOD,
    who approved earlier and wants to know the outcome."""
    if role == "HOD":
        if decision == Lesson.ReviewStatus.APPROVED:
            _notify_mentor_turn(lesson, actor=actor)
            return
        recipient, who = _user_of(lesson.class_mentor), "HOD"
    else:
        recipient, who = _user_of(lesson.hod), "P/VP/AM"
    if lesson.is_locked:
        title = "Lesson plan approved by both reviewers"
    else:
        title = f"{who} {_DECISION_LABEL[decision]} the lesson plan"
    body = _plan_label(lesson) + (f" — {remarks}" if remarks else "")
    notify([recipient], title=title, body=body, link=_link(lesson),
           exclude_user=actor)


# --- transitions ------------------------------------------------------

@transaction.atomic
def submit_lesson(*, lesson: Lesson, actor) -> Lesson:
    """Called right after the author creates a plan."""
    _log(lesson, role=LessonReviewLog.Role.AUTHOR,
         action=LessonReviewLog.Action.SUBMITTED, actor=actor)
    _notify_reviewers_of_submission(lesson, actor=actor, resubmitted=False)
    return lesson


@transaction.atomic
def review_lesson(*, lesson: Lesson, role: str, decision: str,
                  remarks: str = "", reviewer) -> Lesson:
    """Record one reviewer's decision (role = 'HOD' or 'MENTOR').

    A reviewer may decide only while their own slot is PENDING, i.e. on
    a new or resubmitted plan; the P/VP/AM additionally only after the
    HOD approved (sequential review). Once decided, the slot stays
    frozen until the author resubmits or an admin reopens."""
    if decision not in _DECISIONS:
        raise ValueError("decision must be APPROVED, REJECTED or IMPROVE.")
    if role not in ("HOD", "MENTOR"):
        raise ValueError("role must be HOD or MENTOR.")

    current = lesson.hod_status if role == "HOD" else lesson.mentor_status
    if current != Lesson.ReviewStatus.PENDING:
        raise LessonStateError(
            "This review has already been recorded. The author must edit "
            "and resubmit the plan before it can be reviewed again."
        )
    if role == "MENTOR" and lesson.hod_status != Lesson.ReviewStatus.APPROVED:
        raise LessonStateError(
            "The P/VP/AM reviews only after the HOD has approved the plan."
        )
    if decision != Lesson.ReviewStatus.APPROVED and not (remarks or "").strip():
        raise LessonStateError(
            "Remarks are required when rejecting or asking for improvements."
        )

    now = timezone.now()
    if role == "HOD":
        lesson.hod_status = decision
        lesson.hod_remarks = remarks or ""
        lesson.hod_decided_at = now
        fields = ["hod_status", "hod_remarks", "hod_decided_at", "updated_at"]
    else:
        lesson.mentor_status = decision
        lesson.mentor_remarks = remarks or ""
        lesson.mentor_decided_at = now
        fields = ["mentor_status", "mentor_remarks", "mentor_decided_at",
                  "updated_at"]
    lesson.save(update_fields=fields)

    _log(lesson, role=role, action=decision, actor=reviewer, remarks=remarks)

    who = "HOD" if role == "HOD" else "P/VP/AM"
    if lesson.is_locked:
        title = "Lesson plan approved by both reviewers"
    elif role == "HOD" and decision == Lesson.ReviewStatus.APPROVED:
        title = "HOD approved your lesson plan — now with the P/VP/AM"
    else:
        title = f"{who} {_DECISION_LABEL[decision]} your lesson plan"
    _notify_author(lesson, title=title, actor=reviewer, remarks=remarks)
    _notify_other_reviewer(lesson, role=role, decision=decision,
                           actor=reviewer, remarks=remarks)
    return lesson


def ensure_editable(lesson: Lesson) -> None:
    """Raise LessonStateError when the plan is approved by both reviewers."""
    if lesson.is_locked:
        raise LessonStateError(
            "This lesson plan has been approved by both reviewers and can "
            "no longer be edited. An admin can reopen it if a change is "
            "really needed."
        )


def ensure_deletable(lesson: Lesson) -> None:
    if lesson.is_locked:
        raise LessonStateError(
            "An approved lesson plan cannot be deleted."
        )


def _reset_slots(lesson: Lesson, *, bump: bool) -> list[str]:
    lesson.hod_status = Lesson.ReviewStatus.PENDING
    lesson.hod_decided_at = None
    lesson.mentor_status = Lesson.ReviewStatus.PENDING
    lesson.mentor_decided_at = None
    fields = [
        "hod_status", "hod_decided_at",
        "mentor_status", "mentor_decided_at", "updated_at",
    ]
    if bump:
        lesson.revision = (lesson.revision or 1) + 1
        lesson.resubmitted_at = timezone.now()
        fields += ["revision", "resubmitted_at"]
    return fields


@transaction.atomic
def reset_reviews(*, lesson: Lesson, actor=None) -> Lesson:
    """Send a lesson back to PENDING for both reviewers after the author
    edits it. Counts as a resubmission (revision + 1, logged, both
    reviewers notified) only when at least one decision had been recorded; a
    plain edit of a still-pending plan keeps its revision number.

    Previous remarks are kept so the author and reviewers can still see
    what was asked for; the review cards show them as history."""
    had_decision = lesson.has_any_decision
    fields = _reset_slots(lesson, bump=had_decision)
    lesson.save(update_fields=fields)
    if had_decision:
        _log(lesson, role=LessonReviewLog.Role.AUTHOR,
             action=LessonReviewLog.Action.RESUBMITTED, actor=actor)
        _notify_reviewers_of_submission(lesson, actor=actor, resubmitted=True)
    return lesson


@transaction.atomic
def reopen_lesson(*, lesson: Lesson, actor, remarks: str = "") -> Lesson:
    """Admin unlock of an approved plan: both reviews back to PENDING,
    revision + 1, so the author can edit and the reviewers decide again."""
    if not lesson.is_locked:
        raise LessonStateError(
            "Only a plan approved by both reviewers can be reopened."
        )
    fields = _reset_slots(lesson, bump=True)
    lesson.save(update_fields=fields)
    _log(lesson, role=LessonReviewLog.Role.ADMIN,
         action=LessonReviewLog.Action.REOPENED, actor=actor, remarks=remarks)
    body = _plan_label(lesson) + (f" — {remarks}" if remarks else "")
    notify(
        [lesson.created_by, _user_of(lesson.hod), _user_of(lesson.class_mentor)],
        title="Lesson plan reopened for edit", body=body,
        link=_link(lesson), exclude_user=actor,
    )
    return lesson
