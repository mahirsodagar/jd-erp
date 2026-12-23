"""Time slots, classrooms, holidays, classes and attendance."""

import re
from collections import Counter
from contextlib import contextmanager
from datetime import time, timedelta

from django.db.models import Max

from apps.academics.models import Attendance, ScheduleSlot
from apps.employees.models import Holiday
from apps.master.models import Classroom, Subject, TimeSlot

from .base import Unique, day, line, moment, norm, num, rows, text

STATUS = {"P": Attendance.Status.PRESENT, "A": Attendance.Status.ABSENT,
          "L": Attendance.Status.LATE}
HOLIDAY = "H"                  # not an attendance: the class did not take place
CHUNK = 100_000


def run(ctx):
    time_slots(ctx)
    classrooms(ctx)
    holidays(ctx)
    classes(ctx)


def clock(v):
    if isinstance(v, time):
        return v.replace(microsecond=0)
    if isinstance(v, timedelta):
        v = str(v)
    m = re.match(r"(\d{1,2}):(\d{2})", text(v))
    return time(int(m[1]), int(m[2])) if m and int(m[1]) < 24 and int(m[2]) < 60 else None


def time_slots(ctx):
    """One slot here per start and end time; the old list repeats them."""
    table = "timetable_slots"
    known, have = ctx.map(table), {}
    # Old slots carry no campus (offered everywhere); never reuse a
    # campus's own slot, or another centre's timetable would book it.
    for o in TimeSlot.objects.filter(campus__isnull=True).order_by("-is_active", "id"):
        have.setdefault((o.start_time, o.end_time), o)
    labels = Unique(TimeSlot.objects.values_list("label", flat=True))
    used = {num(r["s"]) for r in rows("SELECT DISTINCT slot_id AS s FROM timetable_pub")}
    for r in rows(f"SELECT * FROM {table} ORDER BY slot_id"):
        sid, start, end = r["slot_id"], clock(r["fromTime"]), clock(r["toTime"])
        if sid in known:
            continue
        if not start or not end:
            ctx.reject(table, sid, "No start or end time", text(r["slot_title"]))
            continue
        label = f"{_ampm(start)} - {_ampm(end)}"
        if norm(label) != norm(r["slot_title"]) and sid in used:
            ctx.warn(table, sid, f"Title and time differ; the time {label} is used",
                     text(r["slot_title"]))
        if (start, end) not in have:
            have[start, end] = TimeSlot.objects.create(
                label=labels.take(label, sid, 40), start_time=start, end_time=end,
                is_active=num(r["is_active"]) == 1)
            ctx.stats["time slot: created"] += 1
        ctx.link(table, [(sid, have[start, end])])


def _ampm(t):
    return f"{t.hour % 12 or 12}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


def classrooms(ctx):
    table = "classroom_master"
    known, campus = ctx.map(table), ctx.map("campus_master")
    have, codes = {}, {}
    for o in Classroom.objects.all():
        have[o.campus_id, norm(o.name)] = o
        codes.setdefault(o.campus_id, Unique()).take(o.code, o.pk, 20)
    for r in rows(f"SELECT * FROM {table} ORDER BY classroom_id"):
        cid, c, name = r["classroom_id"], campus.get(num(r["campus_id"])), \
            line(r["classroom_name"], 80)
        if cid in known:
            continue
        if not c or not name:
            ctx.reject(table, cid, "No campus or name", name)
            continue
        key = (c, norm(name))
        if key not in have:
            code = codes.setdefault(c, Unique()).take(
                re.sub(r"[^A-Z0-9]+", "-", name.upper()).strip("-"), cid, 20)
            have[key] = Classroom.objects.create(name=name, code=code, campus_id=c)
            ctx.stats["classroom: created"] += 1
        ctx.link(table, [(cid, have[key])])


def holidays(ctx):
    table = "holiday_calender_master"
    known, campus, pairs, again = ctx.map(table), ctx.map("campus_master"), [], []
    have = {(h.campus_id, h.date): h for h in Holiday.objects.all()}
    for r in rows(f"SELECT * FROM {table} ORDER BY pkid"):
        c, d = campus.get(num(r["campus_id"])), day(r["holiday_date"])
        if r["pkid"] in known:
            continue
        if not c or not d:
            ctx.reject(table, r["pkid"], "No campus or date", text(r["holiday_name"]))
            continue
        if (c, d) in have:
            again.append((r["pkid"], have[c, d]))      # one holiday per campus and day
            continue
        have[c, d] = Holiday(campus_id=c, date=d, name=line(r["holiday_name"], 120) or "Holiday")
        pairs.append((r["pkid"], have[c, d]))
    ctx.create(table, pairs)
    ctx.link(table, again)


def classes(ctx):
    table = "timetable_pub"
    batch, subject, room, slot = (ctx.map(t) for t in (
        "batch_master", "subject_master", "classroom_master", "timetable_slots"))
    elective = set(Subject.objects.filter(is_elective=True).values_list("pk", flat=True))
    users = {r["user_id"] for r in rows("SELECT user_id FROM users")}
    marks = {}
    for r in rows("SELECT tt_pub_slotid AS s, attendance AS a, COUNT(*) AS n "
                  "FROM attendance_master GROUP BY tt_pub_slotid, attendance"):
        marks.setdefault(num(r["s"]), Counter())[text(r["a"]).upper()] += r["n"]
    pairs = []
    for r in rows(f"SELECT * FROM {table} ORDER BY pk_id"):
        pk = r["pk_id"]
        b, s, t, ts, d = (batch.get(num(r["batch_id"])), subject.get(num(r["sub_id"])),
                          ctx.employee_of_user.get(num(r["instur_id"])),
                          slot.get(num(r["slot_id"])), day(r["attendance_date"]))
        seen = marks.get(pk, Counter())
        missing = [label for label, v in (
            ("batch", b), ("subject", s), ("teacher", t), ("time slot", ts), ("date", d)) if not v]
        if missing:
            ctx.reject(table, pk, "Deleted or missing " + ", ".join(missing),
                       f"{d or ''} batch {r['batch_id']} subject {r['sub_id']} teacher "
                       f"{r['instur_id']}" + (" (login without employee)" if not t and
                                              num(r["instur_id"]) in users else "")
                       + f", {sum(seen.values())} attendance rows")
            continue
        off = bool(seen) and set(seen) == {HOLIDAY}
        o = ScheduleSlot(
            batch_id=b, subject_id=s, instructor_id=t, time_slot_id=ts, date=d,
            classroom_id=room.get(num(r["classroom_id"])), imported=True, is_elective=s in elective,
            status=ScheduleSlot.Status.CANCELLED if off else ScheduleSlot.Status.SCHEDULED,
            notes=line(" ".join(filter(None, ("Holiday." if off else "", text(r["remarks"])))), 400),
            # re-opened by an admin and not yet marked
            attendance_unlocked=num(r["freeze_status"]) == 1 and num(r["att_status"]) == 0,
            created_by_id=ctx.user(r["entry_uid"]))
        o._stamp = moment(r["entry_date"])
        pairs.append((pk, o))
    ctx.save(table, pairs, stamps="created_at")


# --- attendance: a million rows -------------------------------------------
def wanted(ctx):
    """(class pk, student pk, status, old row) of every old row that belongs
    here; the others go to `ctx.left_out`. Keyed by class and student,
    so no LegacyMap rows are kept for them."""
    slot, student = ctx.map("timetable_pub"), ctx.map("student_master")
    # marked twice: the last one counts
    last = {(num(r["s"]), num(r["u"])): r["k"] for r in rows(
        "SELECT tt_pub_slotid AS s, student_id AS u, MAX(pkid) AS k FROM attendance_master "
        "GROUP BY tt_pub_slotid, student_id HAVING COUNT(*) > 1")}
    after = 0
    while True:
        part = rows("SELECT pkid, student_id, tt_pub_slotid, attendance, created_on, created_by "
                    f"FROM attendance_master WHERE pkid > %s ORDER BY pkid LIMIT {CHUNK}", [after])
        if not part:
            return
        after = part[-1]["pkid"]
        for r in part:
            old = num(r["tt_pub_slotid"]), num(r["student_id"])
            s, u, mark = slot.get(old[0]), student.get(old[1]), text(r["attendance"]).upper()
            reason = ("Holiday" if mark == HOLIDAY else
                      "class missing or not imported" if not s else
                      "student missing or not imported" if not u else
                      "unknown mark" if mark not in STATUS else
                      "marked twice" if last.get(old, r["pkid"]) != r["pkid"] else "")
            if reason:
                ctx.leave_out("attendance_master", r["pkid"], reason)
            else:
                yield s, u, STATUS[mark], r


@contextmanager
def own_times(model, *names):
    """Keep the old date and time in auto_now / auto_now_add fields."""
    fields = [model._meta.get_field(n) for n in names]
    before = [(f.auto_now, f.auto_now_add) for f in fields]
    try:
        for f in fields:
            f.auto_now = f.auto_now_add = False
        yield
    finally:
        for f, (now, add) in zip(fields, before):
            f.auto_now, f.auto_now_add = now, add


def run_attendance(ctx):
    table, codes = "attendance_master", list(Attendance.Status.values)
    back = dict(zip(codes, range(len(codes))))
    ours = set(ctx.map("timetable_pub").values())
    # packed into integers: a million tuples would take several times the memory
    have = {(s << 32) + u: pk * 8 + back[st] for pk, s, u, st in Attendance.objects.order_by()
            .values_list("pk", "schedule_slot_id", "student_id", "status").iterator(CHUNK)
            if s in ours}
    pk = Attendance.objects.aggregate(m=Max("pk"))["m"] or 0
    new, change, made = [], {}, 0

    def flush():
        with own_times(Attendance, "marked_at", "created_at"):
            Attendance.objects.bulk_create(new, batch_size=2000)
        new.clear()

    for s, u, status, r in wanted(ctx):
        was = have.pop((s << 32) + u, None)
        if was is None:
            pk, made = pk + 1, made + 1
            when = moment(r["created_on"]) or ctx.started
            new.append(Attendance(pk=pk, schedule_slot_id=s, student_id=u, status=status,
                                  marked_by_id=ctx.user(r["created_by"]), marked_at=when,
                                  created_at=when))
            if len(new) >= 20_000:
                flush()
                if made % 200_000 == 0:
                    ctx.log(f"  {made} attendance rows ...")
        elif codes[was % 8] != status:
            change.setdefault(status, []).append(was // 8)
    flush()
    for status, pks in change.items():
        for n in range(0, len(pks), 500):
            Attendance.objects.filter(pk__in=pks[n:n + 500]).update(status=status)
    gone = [v // 8 for v in have.values()]               # no longer in the old ERP
    if gone and ctx.remove:
        for n in range(0, len(gone), 500):
            Attendance.objects.filter(pk__in=gone[n:n + 500]).delete()
        ctx.stats["attendance: removed"] += len(gone)
    elif gone:
        ctx.warn(table, "", "Attendance rows not in the old ERP; still here", str(len(gone)))
    ctx.stats["attendance: created"] += made
    ctx.stats["attendance: updated"] += sum(map(len, change.values()))
