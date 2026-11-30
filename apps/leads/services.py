"""Business rules that span multiple models — kept out of views/serializers
so they can be shared between the manual-create endpoint and the
automated intake endpoint.

Module F.2 hardens the dedup logic per the JD Lead-to-Admission Process
PDF: phone normalization, occurrence numbering, alt-contact merging,
and auto-assignment of duplicates to the counsellor who first received
the lead.
"""

import re

from django.db import transaction
from django.db.models import Q

from .models import Lead, LeadStatusHistory


# --- Phone normalization ----------------------------------------------

# --- Round-robin counsellor assignment (F.3) --------------------------

def _campus_id(campus) -> int | None:
    """Accept a Campus instance or a pk."""
    if campus is None:
        return None
    return getattr(campus, "pk", campus)


def eligible_counsellors(campus=None):
    """Counsellors that can currently receive a lead, in rotation order.

    A counsellor drops out if they are paused, their employee record is
    inactive or soft-deleted, they have no portal account, or that
    account is deactivated / marked unavailable.

    With `campus` (instance or pk) only that campus's counsellors are
    returned — a counsellor's campus is `Employee.campus`. Leads are
    assigned campus-wise, so every assignment path passes the lead's
    campus; the bare call is for admin listings.
    """
    from apps.employees.models import Employee
    from .models import Counsellor

    qs = (
        Counsellor.objects
        .filter(
            is_active=True,
            employee__is_deleted=False,
            employee__status=Employee.Status.ACTIVE,
            employee__user_account__isnull=False,
            employee__user_account__is_active=True,
            employee__user_account__is_available=True,
        )
        .select_related("employee", "employee__user_account",
                        "employee__campus")
        .order_by("sort_order", "id")
    )
    campus_id = _campus_id(campus)
    if campus_id is not None:
        qs = qs.filter(employee__campus_id=campus_id)
    return qs


def can_take_leads(user, campus=None) -> bool:
    """True when `user` is an eligible counsellor right now — for that
    campus, when one is given."""
    if user is None:
        return False
    return (
        eligible_counsellors(campus)
        .filter(employee__user_account=user)
        .exists()
    )


def assign_via_round_robin(campus):
    """Pick the next eligible counsellor at `campus`. Returns a User or
    None when that campus has nobody who can take a lead — the lead is
    then created unassigned rather than sent to another campus.

    Race-safe via select_for_update on the campus's rotation row. The
    pointer is an offset into a list that is recomputed each call, so
    pausing or adding a counsellor shifts where the next lead lands —
    fair over time, but not a strict cycle.
    """
    from .models import CounsellorRotation

    campus_id = _campus_id(campus)
    if campus_id is None:
        return None

    with transaction.atomic():
        # get_or_create first so the lock below always has a row to take.
        CounsellorRotation.objects.get_or_create(campus_id=campus_id)
        rotation = (
            CounsellorRotation.objects
            .select_for_update()
            .get(campus_id=campus_id)
        )

        counsellors = list(eligible_counsellors(campus_id))
        if not counsellors:
            return None

        idx = rotation.pointer % len(counsellors)
        chosen = counsellors[idx].employee.user_account
        rotation.pointer = (rotation.pointer + 1) % len(counsellors)
        rotation.save(update_fields=["pointer", "updated_at"])
        return chosen


def release_misassigned_leads(*, campus=None, dry_run=False) -> list[Lead]:
    """Unassign every lead whose owner is not an eligible counsellor at
    the lead's own campus.

    Catches leads that slipped past the campus rule — duplicates that
    followed a root owner to another campus before 2026-11-30, imports
    from the legacy system, counsellors moved to another campus in HR or
    removed from the Counsellors page. Returns the leads it released
    (or would release, with `dry_run`). Each release is noted on the
    lead's history so the hand-off is visible on the detail page.
    """
    from .models import Counsellor

    qs = Lead.objects.filter(assign_to__isnull=False).select_related(
        "assign_to", "campus",
    )
    if campus is not None:
        qs = qs.filter(campus_id=_campus_id(campus))

    # One pass over the counsellor list instead of a query per lead.
    allowed: dict[int, set[int]] = {}
    for c in eligible_counsellors():
        allowed.setdefault(c.employee.campus_id, set()).add(
            c.employee.user_account_id,
        )

    released = [
        lead for lead in qs
        if lead.assign_to_id not in allowed.get(lead.campus_id, set())
    ]
    if dry_run or not released:
        return released

    with transaction.atomic():
        for lead in released:
            who = lead.assign_to.username
            lead.assign_to = None
            lead.save(update_fields=["assign_to", "updated_at"])
            LeadStatusHistory.objects.create(
                lead=lead, old_status=lead.status, new_status=lead.status,
                note=f"Unassigned — {who} is not a counsellor at "
                     f"{lead.campus.name}.",
            )
    return released


def normalize_phone(raw: str | None) -> str:
    """Return the last 10 digits of `raw`, stripping +91, country codes,
    spaces, dashes, parentheses. Empty string if nothing usable."""
    if not raw:
        return ""
    digits = re.sub(r"\D+", "", raw)
    return digits[-10:] if len(digits) >= 10 else digits


# --- Duplicate detection ----------------------------------------------

def find_duplicates(*, email: str, phone_normalized: str) -> list[Lead]:
    """All existing leads that match by email OR phone (case-insensitive,
    normalized). Earliest first."""
    if not email and not phone_normalized:
        return []
    filters = Q()
    if email:
        filters |= Q(email__iexact=email)
    if phone_normalized:
        filters |= Q(phone_normalized=phone_normalized)
    return list(Lead.objects.filter(filters).order_by("created_at"))


def _occurrence_label(n: int) -> str:
    if n <= 1: return "Primary"
    if n == 2: return "Secondary"
    if n == 3: return "Tertiary"
    return "Repeated"


# --- Lead create with full F.2 dedup logic ----------------------------

@transaction.atomic
def create_lead(*, data: dict, created_by=None, utm: dict | None = None) -> Lead:
    """Create a Lead with normalized phone, occurrence numbering,
    alt-contact merging on partial matches, and auto-assignment of
    duplicates back to the original counsellor."""

    # Pop fields the model doesn't have
    data = dict(data)
    raw_phone = data.get("phone", "")
    phone_norm = normalize_phone(raw_phone)
    email = (data.get("email") or "").strip()

    # Find existing leads that match
    existing = find_duplicates(email=email, phone_normalized=phone_norm)

    # No match → fresh lead. Auto-assign via the lead's campus
    # round-robin if no `assign_to` was supplied (PDF Phase 2 SLA).
    if not existing:
        if not data.get("assign_to"):
            rr = assign_via_round_robin(data.get("campus"))
            if rr is not None:
                data["assign_to"] = rr

        lead = Lead.objects.create(
            created_by=created_by,
            phone_normalized=phone_norm,
            occurrence_number=1,
            **data,
        )
        if utm and any(v for v in utm.values()):
            from .models import LeadUtm
            LeadUtm.objects.create(lead=lead, **{
                k: v for k, v in utm.items() if v is not None
            })
        LeadStatusHistory.objects.create(
            lead=lead, old_status="", new_status=lead.status,
            changed_by=created_by, note="Lead created.",
        )
        return lead

    # Match found — figure out occurrence + duplicate root
    root = existing[0]
    if root.duplicate_of_id:
        # If root is itself flagged, walk up.
        root = root.duplicate_of or root

    # Count the entire duplicate family (root + already-flagged dups),
    # not just the matches against the new lead's email/phone. This
    # correctly assigns "Tertiary" when the same person comes in via
    # different (email, phone) tuples that each match the root via a
    # different field.
    family_count = Lead.objects.filter(
        Q(pk=root.pk) | Q(duplicate_of=root)
    ).count()
    next_seq = family_count + 1

    # Auto-assign to the original counsellor (overrides any incoming
    # assign_to) so one person keeps the whole conversation. Unless they
    # can no longer take leads at all (paused on the Counsellors page,
    # left, or lost their portal account) — or the repeat enquiry names
    # a different campus and they are not a counsellor there (2026-11-30:
    # the campus rule wins; a lead must never sit with someone outside
    # its campus's counsellor list). Then an explicit assign_to wins, and
    # failing that the lead goes round its campus rotation like a fresh
    # one — which leaves it unassigned when that campus has nobody.
    owner = root.assign_to
    if owner is not None and not can_take_leads(owner, data.get("campus")):
        owner = None
    data["assign_to"] = (
        owner or data.get("assign_to")
        or assign_via_round_robin(data.get("campus"))
    )

    lead = Lead.objects.create(
        created_by=created_by,
        phone_normalized=phone_norm,
        is_repeated=True,
        duplicate_of=root,
        occurrence_number=next_seq,
        **data,
    )

    # Alt-contact merge: if a previous lead had the SAME email but a
    # DIFFERENT phone (or vice versa), surface the new value as an alt
    # on the root so the counsellor can see all known numbers/emails.
    _merge_alts(root, new_email=email, new_phone=raw_phone, new_phone_norm=phone_norm)

    if utm and any(v for v in utm.values()):
        from .models import LeadUtm
        LeadUtm.objects.create(lead=lead, **{
            k: v for k, v in utm.items() if v is not None
        })

    LeadStatusHistory.objects.create(
        lead=lead, old_status="", new_status=lead.status,
        changed_by=created_by,
        note=f"Lead created — duplicate of #{root.id} "
             f"({_occurrence_label(next_seq)}, occurrence {next_seq}).",
    )
    return lead


def _merge_alts(root: Lead, *, new_email: str, new_phone: str, new_phone_norm: str) -> None:
    """If root has same email but different phone → store new phone as alt.
    If same phone but different email → store new email as alt."""
    changed = []

    # Same email, diff phone → alt phone
    if (new_phone_norm
            and root.email.lower() == (new_email or "").lower()
            and root.phone_normalized != new_phone_norm
            and not root.alternative_phone):
        root.alternative_phone = new_phone
        changed.append("alternative_phone")

    # Same phone, diff email → alt email
    if (new_email
            and root.phone_normalized == new_phone_norm
            and root.email.lower() != new_email.lower()
            and not root.alternative_email):
        root.alternative_email = new_email
        changed.append("alternative_email")

    if changed:
        root.save(update_fields=changed + ["updated_at"])


# --- Status transitions (unchanged from Module B) ---------------------

@transaction.atomic
def change_status(*, lead: Lead, new_status: str, changed_by, note: str = "") -> Lead:
    if new_status == lead.status:
        return lead
    old = lead.status
    lead.status = new_status
    lead.save(update_fields=["status", "updated_at"])
    LeadStatusHistory.objects.create(
        lead=lead, old_status=old, new_status=new_status,
        changed_by=changed_by, note=note,
    )
    from .send_links import STATUS_EMAILS, send_status_email
    if new_status in STATUS_EMAILS:
        # After commit, so a rolled-back status change never mails the lead.
        transaction.on_commit(lambda: send_status_email(
            lead=lead, status=new_status, actor=changed_by,
        ))
    return lead


def record_note(*, lead: Lead, note: str, changed_by=None) -> LeadStatusHistory:
    """Append a note to the lead timeline without moving the status.

    `LeadStatusHistory` is the only append-only log the lead detail page
    renders, so events that change the lead but not its stage — a program
    swap made on the application form, say — land here too. `old_status`
    stays blank, which is what tells the UI to draw a single pill instead
    of an `A → B` transition.
    """
    return LeadStatusHistory.objects.create(
        lead=lead, old_status="", new_status=lead.status,
        changed_by=changed_by, note=note[:400],
    )


def has_recent_outcome(lead: Lead) -> bool:
    """True if a follow-up with an outcome_category has been logged AFTER
    the most recent status-history entry. Used by the status-progression
    guard (F.4): the CRM must not advance a stage without a logged outcome.
    """
    from .models import LeadFollowup, LeadStatusHistory
    last_change = (
        LeadStatusHistory.objects.filter(lead=lead).order_by("-changed_at").first()
    )
    qs = LeadFollowup.objects.filter(lead=lead).exclude(outcome_category="")
    if last_change:
        qs = qs.filter(created_at__gte=last_change.changed_at)
    return qs.exists()


def find_overdue_hot_leads(*, hours: int = 24):
    """Hot leads whose `next_followup_date` is older than `hours` ago,
    still PENDING. Used by the escalation command (F.4 + F.5)."""
    from datetime import timedelta
    from django.utils import timezone
    from .models import LeadFollowup

    cutoff = timezone.now() - timedelta(hours=hours)
    cutoff_date = cutoff.date()

    # Latest followup per lead with HOT outcome and overdue date.
    hot_followups = LeadFollowup.objects.filter(
        outcome_category=LeadFollowup.Outcome.HOT,
        next_followup_date__lt=cutoff_date,
    ).select_related("lead").order_by("lead_id", "-created_at")

    seen = set()
    overdue = []
    for fu in hot_followups:
        if fu.lead_id in seen:
            continue
        seen.add(fu.lead_id)
        if fu.lead.status in Lead.OPEN_STATUSES:
            overdue.append((fu.lead, fu))
    return overdue


# --- Backfill helper for existing data --------------------------------

def backfill_phone_normalized() -> int:
    """One-shot helper: populate `phone_normalized` on existing rows.
    Called by migration data-fix or by a management command."""
    count = 0
    for lead in Lead.objects.filter(phone_normalized="").iterator():
        norm = normalize_phone(lead.phone)
        if norm:
            Lead.objects.filter(pk=lead.pk).update(phone_normalized=norm)
            count += 1
    return count
