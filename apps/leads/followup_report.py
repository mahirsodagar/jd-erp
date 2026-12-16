"""Follow-up Report — port of the legacy JD_ERP `leads/followupreport.php`
(2026-11-30, client).

One row PER LEAD — its current (latest) follow-up, newest next-follow-up
date first — with the lead's name / phone / campus / program and who
logged it. Gated on its own key `leads.followup.report`; within it the
rows are scoped like All Leads (own assigned leads unless
`leads.lead.view_all`). Follow-ups on Enrolled / Inactive leads are left
out unless `?include_closed=1`.

A lead's *latest* follow-up is the newest one that carries a next date
(a status change logs an outcome-only follow-up with no date, which must
not hide the real one). Once a newer follow-up pushes the next date out,
the older one is superseded and never shows again (2026-12-01); the
report is the counsellor's call list, not the history — that lives on
the lead's detail page. Without `?next_date=` it lists follow-ups due
today or later (2026-12-02, client: "only future follow-ups").

`due-today/` is the legacy "You have N leads to follow up today" banner:
distinct leads ASSIGNED TO THE CALLER whose latest follow-up is due
today, and ONLY for an active counsellor — an admin or a manager with
`view_all` gets 0, whatever leads they happen to hold (2026-12-02).
"""

from django.db.models import Exists, OuterRef, Q
from django.utils.dateparse import parse_date
from django.utils.timezone import now
from rest_framework import status as http
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.csv_export import csv_response, fmt_date, wants_csv
from apps.common.pagination import paged_rows

from .models import Lead, LeadFollowup
from .permissions import filter_visible
from .reports import _has_perm

PERM = "leads.followup.report"
CLOSED = (Lead.Status.ENROLLED, Lead.Status.INACTIVE)


def _superseded():
    """Exists() — a newer dated follow-up on the same lead (later
    `created_at`, or same instant and a higher id)."""
    newer = (LeadFollowup.objects
             .filter(lead=OuterRef("lead"), next_followup_date__isnull=False)
             .filter(Q(created_at__gt=OuterRef("created_at"))
                     | Q(created_at=OuterRef("created_at"), id__gt=OuterRef("id"))))
    return Exists(newer)


def latest_only(qs):
    """Keep only each lead's latest follow-up that carries a next date."""
    return (qs.filter(next_followup_date__isnull=False)
            .annotate(_superseded=_superseded()).filter(_superseded=False))


def is_counsellor(user) -> bool:
    """Whether `user` is an active counsellor (the flat Counsellors list)."""
    from .services import eligible_counsellors

    return eligible_counsellors().filter(employee__user_account=user).exists()


def _scoped(request):
    """Follow-ups the caller may see, with the report's filters applied."""
    leads = filter_visible(Lead.objects.all(), request.user)
    # Each lead's CURRENT follow-up only: an older one whose date was
    # later pushed out is superseded and must not show anywhere.
    qs = latest_only(
        LeadFollowup.objects
        .filter(lead__in=leads)
        .select_related("lead", "lead__campus", "lead__program",
                        "lead__assign_to", "created_by")
    )
    p = request.query_params
    if p.get("include_closed") != "1":
        qs = qs.exclude(lead__status__in=CLOSED)
    if d := parse_date(p.get("next_date") or ""):
        qs = qs.filter(next_followup_date=d)
    else:
        # The call list: what is due today or later. Past dates belong
        # to the lead's history, not here.
        qs = qs.filter(next_followup_date__gte=now().date())
    if d := parse_date(p.get("from") or ""):
        qs = qs.filter(created_at__date__gte=d)
    if d := parse_date(p.get("to") or ""):
        qs = qs.filter(created_at__date__lte=d)
    if v := p.get("campus"):
        qs = qs.filter(lead__campus_id=v)
    if v := p.get("counsellor"):
        qs = qs.filter(lead__assign_to_id=v)
    if v := p.get("outcome"):
        qs = qs.filter(outcome_category=v.upper())
    if q := (p.get("q") or "").strip():
        cond = (Q(lead__name__icontains=q) | Q(lead__email__icontains=q)
                | Q(lead__phone__icontains=q))
        if q.isdigit():
            cond |= Q(lead_id=int(q))
        qs = qs.filter(cond)
    return qs.order_by("-next_followup_date", "-created_at")


def _row(f: LeadFollowup) -> dict:
    lead = f.lead
    return {
        "id": f.id,
        "lead": lead.id,
        "lead_name": lead.name,
        "phone": lead.phone,
        "email": lead.email,
        "campus_name": lead.campus.name if lead.campus_id else "",
        "program_name": lead.program.name if lead.program_id else "",
        "lead_status": lead.status,
        "assign_to_name": (
            lead.assign_to.full_name or lead.assign_to.username
        ) if lead.assign_to_id else "",
        "followup_type": f.followup_type,
        "next_followup_date": f.next_followup_date,
        "followup_at": f.created_at,
        "outcome_category": f.outcome_category,
        "outcome_disposition": f.outcome_disposition,
        "notes": f.notes,
        "created_by_name": (
            f.created_by.full_name or f.created_by.username
        ) if f.created_by_id else "",
    }


class FollowupReportView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not _has_perm(request.user, PERM):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        qs = _scoped(request)
        if wants_csv(request):
            def rows():
                for f in qs.iterator(chunk_size=500):
                    r = _row(f)
                    yield [
                        r["lead"], r["lead_name"], r["phone"],
                        fmt_date(r["next_followup_date"]), fmt_date(r["followup_at"]),
                        r["outcome_category"], r["outcome_disposition"], r["notes"],
                        r["campus_name"], r["program_name"], r["assign_to_name"],
                        r["created_by_name"],
                    ]
            return csv_response("Followup Report.csv", [
                "Lead ID", "Name", "Phone", "Next Followup Date", "Followup Date",
                "Feedback", "Disposition", "Remarks", "Campus", "Program",
                "Assigned To", "Created By",
            ], rows())
        if request.query_params.get("page"):
            return paged_rows(request, qs, lambda page: [_row(f) for f in page],
                              view=self)
        return Response([_row(f) for f in qs[:2000]])


class FollowupsDueTodayView(APIView):
    """`{"count": N}` — open leads ASSIGNED TO THE CALLER whose latest
    follow-up is due today. Deliberately narrower than the report's
    scope: the banner is for the counsellor who has to make the call, so
    anyone who is not an active counsellor (an admin, a `view_all`
    manager) gets 0 even if leads are parked on them."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not _has_perm(request.user, PERM):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        if not is_counsellor(request.user):
            return Response({"count": 0})
        qs = (LeadFollowup.objects
              .filter(lead__assign_to=request.user)
              .exclude(lead__status__in=CLOSED))
        count = (latest_only(qs)
                 .filter(next_followup_date=now().date())
                 .values("lead_id").distinct().count())
        return Response({"count": count})
