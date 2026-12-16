"""Attendance Report module — read-only reporting on top of ScheduleSlot
+ Attendance. Powers the five-tab Attendance Report page (Activity,
Batch-Wise, Student-Wise, Remarks, Instructor Module Log) plus the two
drill-down views (per-slot roster reuses the existing roster endpoint;
per-module date-grid lives here).

Percentage convention matches the rest of the app: "present-like" =
PRESENT + LATE, taken over the rows that were actually marked.
"""

from datetime import datetime
from itertools import islice

from django.db.models import Count, Q

from apps.admissions.models import Enrollment
from apps.master.models import Batch

from .attendance_service import INSTITUTE_TZ
from .models import Attendance, ScheduleSlot

PRESENT_LIKE = ("PRESENT", "LATE")
SHORTAGE_THRESHOLD = 75.0


def _pct(present: int, total: int) -> float:
    return round(present / total * 100, 2) if total else 0.0


def _slot_qs(*, from_date=None, to_date=None, academic_year=None,
             campus=None, program=None, batch=None, instructor=None,
             subject=None):
    """Scheduled slots narrowed by the common report filters. Academic
    year / campus / program are resolved through the slot's batch."""
    qs = ScheduleSlot.objects.filter(status=ScheduleSlot.Status.SCHEDULED)
    if from_date:
        qs = qs.filter(date__gte=from_date)
    if to_date:
        qs = qs.filter(date__lte=to_date)
    if batch:
        qs = qs.filter(batch_id=batch)
    if program:
        qs = qs.filter(batch__program_id=program)
    if campus:
        qs = qs.filter(batch__campus_id=campus)
    if academic_year:
        qs = qs.filter(batch__academic_year_id=academic_year)
    if instructor:
        qs = qs.filter(instructor_id=instructor)
    if subject:
        qs = qs.filter(subject_id=subject)
    return qs


def _roster(batch, semester=None):
    qs = (Enrollment.objects
          .filter(batch=batch, status=Enrollment.Status.ACTIVE)
          .select_related("student"))
    if semester:
        qs = qs.filter(semester_id=semester)
    return qs.order_by("student__student_name")


# === Slot lists: Activity, Instructor Module Log, Remarks =============
#
# These can match every class ever held (~70k classes / ~1M attendance
# rows since the legacy import), so each report is a queryset plus a row
# builder: the view pages the queryset and builds rows for that page only.
# Attendance is counted per chunk of slots by `_mark_counts`. Never
# annotate the counts onto the queryset: that joins and groups all the
# attendance before LIMIT applies, and the request times out.

ROW_CHUNK = 1000

NEWEST_FIRST = ("-date", "-time_slot__start_time", "-id")
OLDEST_FIRST = ("date", "time_slot__start_time", "id")


def _mark_counts(slots) -> dict:
    """slot id -> (marked, present-like) for the given slots. Slots with
    no attendance are absent from the result."""
    return {
        slot_id: (marked, present)
        for slot_id, marked, present in (
            Attendance.objects
            .filter(schedule_slot_id__in=[s.id for s in slots])
            .order_by()
            .values_list("schedule_slot_id")
            .annotate(marked=Count("id"),
                      present=Count("id", filter=Q(status__in=PRESENT_LIKE)))
        )
    }


def iter_rows(qs, build):
    """Every row of a slot report, a chunk at a time (CSV export)."""
    slots = qs.iterator(chunk_size=ROW_CHUNK)
    while chunk := list(islice(slots, ROW_CHUNK)):
        yield from build(chunk)


# === Tab 1 / Tab 5 — Activity Report & Instructor Module Log =========

def activity_slots(*, order: str = "desc", **filters):
    """Scheduled slots for the Activity report.

    Accepts the `_slot_qs` filters; `instructor=<employee_id>` produces
    the Instructor Module Log (same shape).

    `order` — "desc" (default, client 2026-11-30 / reconfirmed
    2026-12-02 for Activity, Instructor Module Log and Remarks): the
    latest session day tops the list, with the last slot of a day above
    its earlier ones. "asc" is available via `?order=asc`."""
    return (_slot_qs(**filters)
            .select_related("batch", "batch__campus", "batch__program",
                            "subject", "instructor", "time_slot", "classroom",
                            "created_by")
            .order_by(*(OLDEST_FIRST if order == "asc" else NEWEST_FIRST)))


def activity_rows(slots) -> list[dict]:
    """One row per slot with its attendance status + %."""
    counts = _mark_counts(slots)
    rows = []
    for s in slots:
        marked, present = counts.get(s.id, (0, 0))
        rows.append({
            "slot_id": s.id,
            "date": str(s.date),
            "time_slot": s.time_slot.label,
            # Room is optional on a slot; blank when none was booked.
            "classroom": s.classroom.name if s.classroom_id else "",
            "subject": f"{s.subject.name} ({s.subject.code})",
            "instructor": s.instructor.full_name,
            "updated": marked > 0,
            "present": present,
            "marked": marked,
            "percentage": _pct(present, marked),
            "updated_on": s.updated_at.isoformat() if marked else None,
            "batch": s.batch.short_name or s.batch.name,
            "campus": s.batch.campus.name,
            "program": s.batch.program.name,
            "entry_date": str(s.created_at.date()) if s.created_at else None,
            "entry_user": (s.created_by.username if s.created_by_id else ""),
            "remarks": s.notes,
            "frozen": s.attendance_frozen,
        })
    return rows


ACTIVITY_CSV_HEADER = [
    "Date", "Slot", "Classroom", "Subject", "Instructor", "Status",
    "Percentage", "Present", "Marked", "Updated On", "Batch", "Center",
    "Program", "Entry Date", "Entry User", "Remarks",
]


def _csv_datetime(iso) -> str:
    """dd-mm-yy, h:mm AM/PM in India time, as the screen shows it."""
    if not iso:
        return ""
    d = datetime.fromisoformat(iso).astimezone(INSTITUTE_TZ)
    return f"{d:%d-%m-%y}, {d.hour % 12 or 12}:{d:%M} {'AM' if d.hour < 12 else 'PM'}"


def activity_csv_row(r: dict) -> list:
    return [
        r["date"], r["time_slot"], r["classroom"], r["subject"],
        r["instructor"], "Updated" if r["updated"] else "Not Updated",
        f"{r['percentage']:g}%", r["present"], r["marked"],
        _csv_datetime(r["updated_on"]), r["batch"], r["campus"],
        r["program"], r["entry_date"] or "", r["entry_user"], r["remarks"],
    ]


# === Tab 4 — Remarks Report ==========================================

def remarks_slots(**filters):
    """Slots for the remarks of a batch (optionally one subject).
    Newest first (client 2026-12-02), like the Activity report."""
    return (_slot_qs(**filters)
            .select_related("batch", "subject", "instructor", "time_slot")
            .order_by(*NEWEST_FIRST))


def remarks_rows(slots) -> list[dict]:
    counts = _mark_counts(slots)
    return [
        {
            "slot_id": s.id,
            "date": str(s.date),
            "time_slot": s.time_slot.label,
            "subject": f"{s.subject.name} ({s.subject.code})",
            "remarks": s.notes,
            "instructor": s.instructor.full_name,
            "batch": s.batch.short_name or s.batch.name,
            "updated": s.id in counts,
        }
        for s in slots
    ]


REMARKS_CSV_HEADER = [
    "Date", "Slot", "Subject", "Remarks", "Instructor", "Batch", "Status",
]


def remarks_csv_row(r: dict) -> list:
    return [
        r["date"], r["time_slot"], r["subject"], r["remarks"],
        r["instructor"], r["batch"],
        "Updated" if r["updated"] else "Not Updated",
    ]


# === Tab 2 — Batch Wise ==============================================

def batch_wise_report(*, batch, from_date=None, to_date=None,
                      semester=None) -> dict:
    """Student × subject cross-tab for one batch, plus a per-module
    summary and a shortage flag (<75%)."""
    slots = _slot_qs(batch=batch.id, from_date=from_date, to_date=to_date)
    subjects = list(
        {s.subject_id: {"id": s.subject_id,
                        "code": s.subject.code,
                        "name": s.subject.name}
         for s in slots.select_related("subject")}.values()
    )
    subjects.sort(key=lambda x: x["code"])
    roster = list(_roster(batch, semester))
    student_ids = [e.student_id for e in roster]

    # (student, subject) -> {present, total}
    agg = (Attendance.objects
           .filter(schedule_slot__in=slots, student_id__in=student_ids)
           .values("student_id", "schedule_slot__subject_id")
           .annotate(
               present=Count("id", filter=Q(status__in=PRESENT_LIKE)),
               total=Count("id"),
           ))
    cell = {}
    for a in agg:
        cell[(a["student_id"], a["schedule_slot__subject_id"])] = (
            a["present"], a["total"],
        )

    rows = []
    module_totals = {s["id"]: [0, 0] for s in subjects}
    for e in roster:
        s = e.student
        cells = {}
        tot_present = tot_marked = 0
        for subj in subjects:
            present, total = cell.get((s.id, subj["id"]), (0, 0))
            cells[subj["id"]] = {
                "present": present, "total": total,
                "pct": _pct(present, total),
            }
            tot_present += present
            tot_marked += total
            module_totals[subj["id"]][0] += present
            module_totals[subj["id"]][1] += total
        overall = _pct(tot_present, tot_marked)
        rows.append({
            "student_id": s.id,
            "application_form_id": s.application_form_id,
            "name": s.student_name,
            "cells": cells,
            "total_present": tot_present,
            "total_marked": tot_marked,
            "overall_pct": overall,
            "shortage": tot_marked > 0 and overall < SHORTAGE_THRESHOLD,
        })

    module_summary = [
        {
            "subject_id": subj["id"],
            "code": subj["code"],
            "name": subj["name"],
            "present": module_totals[subj["id"]][0],
            "total": module_totals[subj["id"]][1],
            "pct": _pct(*module_totals[subj["id"]]),
        }
        for subj in subjects
    ]

    return {
        "batch_id": batch.id,
        "batch_name": batch.name,
        "from": str(from_date) if from_date else None,
        "to": str(to_date) if to_date else None,
        "semester": semester,
        "subjects": subjects,
        "rows": rows,
        "module_summary": module_summary,
    }


# === Tab — Program Wise ==============================================

def program_wise_report(*, program, campus=None, academic_year=None,
                        from_date=None, to_date=None) -> dict:
    """One row per batch of a program: strength, classes held / marked,
    overall % and how many students sit below the 75% line. Rolls the
    batches up into a programme total."""
    batches = (Batch.objects
               .filter(program=program, is_active=True)
               .select_related("campus", "academic_year")
               .order_by("-academic_year__start_date", "campus__name", "name"))
    if campus:
        batches = batches.filter(campus_id=campus)
    if academic_year:
        batches = batches.filter(academic_year_id=academic_year)
    batches = list(batches)
    batch_ids = [b.id for b in batches]

    slots = _slot_qs(program=program.id, from_date=from_date, to_date=to_date,
                     campus=campus, academic_year=academic_year)
    slot_agg = {
        r["batch_id"]: r
        for r in (slots.values("batch_id")
                  .annotate(held=Count("id", distinct=True),
                            marked_slots=Count(
                                "id", filter=Q(attendance_entries__isnull=False),
                                distinct=True)))
    }

    strength = dict(
        Enrollment.objects
        .filter(batch_id__in=batch_ids, status=Enrollment.Status.ACTIVE)
        .values_list("batch_id")
        .annotate(n=Count("id"))
    )

    # Per (batch, student) present/total → shortage count per batch.
    per_student = (Attendance.objects
                   .filter(schedule_slot__in=slots)
                   .values("schedule_slot__batch_id", "student_id")
                   .annotate(present=Count("id", filter=Q(status__in=PRESENT_LIKE)),
                             total=Count("id")))
    totals = {bid: [0, 0, 0] for bid in batch_ids}  # present, marked, shortage
    for r in per_student:
        t = totals.setdefault(r["schedule_slot__batch_id"], [0, 0, 0])
        t[0] += r["present"]
        t[1] += r["total"]
        if r["total"] and _pct(r["present"], r["total"]) < SHORTAGE_THRESHOLD:
            t[2] += 1

    rows = []
    sum_students = sum_held = sum_marked_slots = sum_present = sum_marked = sum_short = 0
    for b in batches:
        present, marked, short = totals.get(b.id, [0, 0, 0])
        sa = slot_agg.get(b.id, {})
        held = sa.get("held", 0)
        marked_slots = sa.get("marked_slots", 0)
        n = strength.get(b.id, 0)
        rows.append({
            "batch_id": b.id,
            "batch_name": b.name,
            "short_name": b.short_name,
            "campus": b.campus.name,
            "academic_year": b.academic_year.code,
            "students": n,
            "slots_held": held,
            "slots_marked": marked_slots,
            "present": present,
            "marked": marked,
            "pct": _pct(present, marked),
            "shortage_count": short,
        })
        sum_students += n
        sum_held += held
        sum_marked_slots += marked_slots
        sum_present += present
        sum_marked += marked
        sum_short += short

    return {
        "program_id": program.id,
        "program_name": program.name,
        "program_code": program.code,
        "from": str(from_date) if from_date else None,
        "to": str(to_date) if to_date else None,
        "rows": rows,
        "totals": {
            "batches": len(rows),
            "students": sum_students,
            "slots_held": sum_held,
            "slots_marked": sum_marked_slots,
            "present": sum_present,
            "marked": sum_marked,
            "pct": _pct(sum_present, sum_marked),
            "shortage_count": sum_short,
        },
    }


# === Tab 3 — Student Wise ============================================

def student_wise_report(*, student, from_date=None, to_date=None) -> dict:
    """Per-subject attendance for one student in their CURRENT batch,
    with absent/late dates. Earlier batches (transfer / promotion) are
    excluded on purpose — see `attendance_service.current_batch`."""
    from .attendance_service import current_batch

    batch = current_batch(student)
    qs = (Attendance.objects
          .filter(student=student, schedule_slot__batch=batch)
          .select_related("schedule_slot", "schedule_slot__subject"))
    if from_date:
        qs = qs.filter(schedule_slot__date__gte=from_date)
    if to_date:
        qs = qs.filter(schedule_slot__date__lte=to_date)

    by_subject = {}
    for a in qs:
        subj = a.schedule_slot.subject
        row = by_subject.setdefault(subj.id, {
            "subject_id": subj.id,
            "code": subj.code,
            "name": subj.name,
            "present": 0,
            "total": 0,
            "absent_dates": [],
            "late_dates": [],
        })
        row["total"] += 1
        if a.status in PRESENT_LIKE:
            row["present"] += 1
        d = str(a.schedule_slot.date)
        if a.status == Attendance.Status.ABSENT:
            row["absent_dates"].append(d)
        elif a.status == Attendance.Status.LATE:
            row["late_dates"].append(d)

    subjects = []
    tot_present = tot_total = 0
    for row in sorted(by_subject.values(), key=lambda x: x["code"]):
        row["pct"] = _pct(row["present"], row["total"])
        row["absent_dates"].sort()
        row["late_dates"].sort()
        tot_present += row["present"]
        tot_total += row["total"]
        subjects.append(row)

    return {
        "student_id": student.id,
        "name": student.student_name,
        "application_form_id": student.application_form_id,
        "batch_id": batch.id if batch else None,
        "batch_name": (batch.short_name or batch.name) if batch else "",
        "subjects": subjects,
        "totals": {
            "present": tot_present,
            "total": tot_total,
            "pct": _pct(tot_present, tot_total),
        },
    }


# === Full Report modal — per-module date grid ========================

def module_grid(*, subject_id, batch, from_date=None, to_date=None) -> dict:
    """Students (rows) × slots/dates (columns) status grid for one
    subject in one batch."""
    slots = list(
        _slot_qs(batch=batch.id, subject=subject_id,
                 from_date=from_date, to_date=to_date)
        .select_related("time_slot", "subject")
        .order_by("date", "time_slot__start_time")
    )
    slot_cols = [
        {"slot_id": s.id, "date": str(s.date), "time_slot": s.time_slot.label}
        for s in slots
    ]
    subject_label = (f"{slots[0].subject.name} ({slots[0].subject.code})"
                     if slots else "")
    roster = list(_roster(batch))
    student_ids = [e.student_id for e in roster]

    marks = (Attendance.objects
             .filter(schedule_slot__in=slots, student_id__in=student_ids)
             .values_list("student_id", "schedule_slot_id", "status"))
    by_student = {}
    for sid, slot_id, status in marks:
        by_student.setdefault(sid, {})[slot_id] = status

    rows = [
        {
            "student_id": e.student_id,
            "application_form_id": e.student.application_form_id,
            "name": e.student.student_name,
            "cells": by_student.get(e.student_id, {}),
        }
        for e in roster
    ]
    return {
        "batch_id": batch.id,
        "batch_name": batch.name,
        "subject": subject_label,
        "slots": slot_cols,
        "rows": rows,
    }


# === Semester dropdown (derived) =====================================

def batch_semesters(batch) -> list[dict]:
    """Distinct semesters present among the batch's active enrollments —
    the schema has no semester on slots, so we derive the filter here."""
    rows = (Enrollment.objects
            .filter(batch=batch, status=Enrollment.Status.ACTIVE)
            .values("semester_id", "semester__number", "semester__name")
            .distinct()
            .order_by("semester__number"))
    return [
        {"id": r["semester_id"],
         "number": r["semester__number"],
         "name": r["semester__name"]}
        for r in rows
    ]
