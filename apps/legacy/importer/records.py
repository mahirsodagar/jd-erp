"""Leaves, relieving, tasks, daily reports, closing awards and who
teaches which subject."""

import re
from collections import Counter
from decimal import Decimal

from apps.academics.models import ClosingAward
from apps.audit_reports.models import AdminDailyReport, FacultyDailyReport
from apps.common.legacy_archive import cutover_date
from apps.employees.models import Employee
from apps.leaves.models import LeaveApplication, LeaveType
from apps.master.models import CurriculumMapping
from apps.relieving.models import RelievingApplication, RelievingApproval, RelievingManager
from apps.student_leaves.models import StudentLeaveApplication
from apps.tasks.models import Task

from .base import Unique, day, email, line, moment, money, norm, num, rows, text
from .coursework import Keys

TENTH = Decimal("0.1")


def run(ctx):
    teaching(ctx)
    leaves(ctx)
    student_leaves(ctx)
    relieving(ctx)
    tasks(ctx)
    faculty_reports(ctx)
    admin_reports(ctx)
    awards(ctx)


def mails(*values):
    """The usable addresses in some free-text fields."""
    found = (email(x) for v in values for x in re.split(r"[,;\s]+", text(v)))
    return list(dict.fromkeys(x for x in found if x))


def teaching(ctx):
    table = "instur_program_sem_sub"
    program, subject, staff = (ctx.map("program_master"), ctx.map("subject_master"),
                               ctx.employee_of_user)
    keys = Keys(ctx, table, CurriculumMapping, "program_id", "semester_id", "subject_id",
                "instructor_id")
    pairs = []
    for r in rows(f"SELECT * FROM {table} ORDER BY pk_id"):
        p, s, e = (program.get(num(r["program_id"])), subject.get(num(r["sub_id"])),
                   staff.get(num(r["instur_id"])))
        sem = num(r["sem_id"])
        missing = [label for label, v in (("program", p), ("subject", s), ("teacher", e),
                                          ("semester", 0 < sem <= 12)) if not v]
        if missing:
            ctx.reject(table, r["pk_id"], "Deleted or missing " + ", ".join(missing),
                       f"subject {r['sub_id']} user {r['instur_id']}")
            continue
        sem = ctx.semester(p, sem)
        if not keys.free(r["pk_id"], p, sem, s, e):
            ctx.reject(table, r["pk_id"], "Same teacher and subject twice",
                       f"subject {r['sub_id']} user {r['instur_id']}")
            continue
        o = CurriculumMapping(program_id=p, semester_id=sem, subject_id=s, instructor_id=e,
                              created_by_id=ctx.user(r["entry_uid"]))
        o._stamp = moment(r["entry_date"])
        pairs.append((r["pk_id"], o))
    ctx.save(table, pairs, stamps="created_at")


# --- leaves -------------------------------------------------------------
#: old leave type id -> (test on LeaveType, code and category if missing)
LEAVE_TYPES = {
    1: (lambda t: t.is_casual, "CASUAL", "LEAVE"),
    2: (lambda t: t.is_comp_off, "COMP_OFF", "LEAVE"),
    3: (lambda t: "visit" in norm(t.name), "VISIT", "ON_DUTY"),
    4: (lambda t: "exam" in norm(t.name), "EXAM_DUTY", "ON_DUTY"),
    5: (lambda t: norm(t.name) in ("other", "others"), "OTHERS", "ON_DUTY"),
    6: (lambda t: t.is_saturday_off, "SATURDAY_OFF", "LEAVE"),
    7: (lambda t: t.is_permission, "PERMISSION", "LEAVE")}


def leave_types(ctx):
    known = ctx.map("leave_types")
    have = list(LeaveType.objects.order_by("-is_active", "id"))
    codes = Unique(t.code for t in have)
    for r in rows("SELECT leave_type_id, leave_type_name FROM leave_types ORDER BY leave_type_id"):
        i, name = r["leave_type_id"], line(r["leave_type_name"], 60)
        if i in known:
            continue
        test, code, category = LEAVE_TYPES.get(
            i, (lambda t, n=norm(name): norm(t.name) == n, f"OLD{i}", "LEAVE"))
        obj = next((t for t in have if test(t)), None)
        if obj is None and category == "ON_DUTY":
            # HR keeps one "On duty" here; the old type goes to the reason
            obj = next((t for t in have if norm(t.name) == "onduty"), None)
        if obj is None:
            obj = LeaveType.objects.create(code=codes.take(code, i, 20), name=name,
                                           category=category, half_day_allowed=True)
            ctx.stats["leave type: created"] += 1
            ctx.log(f"  leave type created: {name}")
        ctx.link("leave_types", [(i, obj)])
    return known


def wanted_leave(ctx, table, key, status, start):
    """Decided ones are history. Undecided ones come over only while they
    are still ahead (client, 2026-12-15); the rest is in the archive."""
    if status != 1 or key in ctx.map(table) or (start and start >= cutover_date()):
        return True
    ctx.leave_out(table, key, "never decided, date has passed")
    return False


def leave_span(r):
    """(last day, session, number of days)"""
    start, end = day(r["leave_fdate"]), day(r["leave_tdate"])
    end, session = max(end or start, start), num(r["leave_fdate_session"])
    session = session if session in (1, 2, 3, 4) else 2
    days = money(r["leave_count"]).quantize(TENTH)
    if not 0 < days < 1000:
        days = Decimal("0.5") if start == end and session != 2 else Decimal((end - start).days + 1)
    return end, session, days


def on_duty_names(kinds):
    """old id -> old name, for the types that share "On duty" here"""
    shared = set(LeaveType.objects.filter(pk__in=kinds.values(), name__iregex=r"^on.?duty$")
                 .values_list("pk", flat=True))
    return {r["leave_type_id"]: line(r["leave_type_name"])
            for r in rows("SELECT leave_type_id, leave_type_name FROM leave_types")
            if kinds.get(r["leave_type_id"]) in shared}


def leaves(ctx):
    table, kinds, staff = "emp_leaves_apply", leave_types(ctx), ctx.map("emp_master")
    duty, pairs = on_duty_names(kinds), []
    for r in rows(f"SELECT * FROM {table} ORDER BY pkid"):
        k, state = r["pkid"], num(r["leave_status"])
        start = day(r["leave_fdate"])
        if not wanted_leave(ctx, table, k, state, start):
            continue
        e, t = staff.get(num(r["emp_id"])), kinds.get(num(r["leave_type"]))
        missing = [label for label, v in (("employee", e), ("leave type", t), ("date", start),
                                          ("status", state in (1, 2, 3))) if not v]
        if missing:
            ctx.reject(table, k, "Deleted or missing " + ", ".join(missing),
                       f"employee {r['emp_id']}")
            continue
        end, session, days = leave_span(r)
        why = [duty.get(num(r["leave_type"]), ""), text(r["emp_leave_remarks"])]
        o = LeaveApplication(
            employee_id=e, leave_type_id=t, from_date=start, to_date=end, from_session=session,
            count=days, reason=": ".join(w for w in why if w),
            manager_email=(mails(r["manager_mail"]) or [""])[0],
            cc_emails=", ".join(mails(r["other_mail"])), status=state,
            approver_remarks=text(r["approver_leave_remarks"]),
            decided_on=moment(r["approved_on"]) if state != 1 else None)
        o._stamp = moment(r["applied_on"])
        pairs.append((k, o))
    ctx.save(table, pairs, stamps="applied_on")


def student_leaves(ctx):
    table, student = "student_leaves", ctx.map("student_master")
    S = StudentLeaveApplication.Status
    pairs = []
    for r in rows(f"SELECT * FROM {table} ORDER BY pk_id"):
        k, state, start = r["pk_id"], num(r["status"]), day(r["leave_date"])
        if not wanted_leave(ctx, table, k, state, start):
            continue
        u, status = student.get(num(r["student_id"])), {
            1: S.SUBMITTED, 2: S.APPROVED, 3: S.REJECTED}.get(state)
        missing = [label for label, v in (("student", u), ("date", start), ("status", status))
                   if not v]
        if missing:
            ctx.reject(table, k, "Deleted or missing " + ", ".join(missing),
                       f"student {r['student_id']}")
            continue
        o = StudentLeaveApplication(
            student_id=u, leave_date=start, leave_edate=max(day(r["leave_edate"]) or start, start),
            student_remarks=text(r["student_remarks"]), status=status,
            batch_mentor_email=(mails(r["batch_mentor"]) or [""])[0],
            module_mentor_email=(mails(r["module_mentor"]) or [""])[0],
            cc_emails=mails(r["othermail_1"], r["othermail_2"]),
            approver_remarks=text(r["approver_remarks"]), decided_by_id=ctx.user(r["approver_id"]),
            decided_at=moment(r["approver_datetime"]) if state != 1 else None)
        o._stamp = moment(r["created_on"])
        pairs.append((k, o))
    ctx.save(table, pairs, stamps="created_at")


# --- relieving ----------------------------------------------------------
def relieving(ctx):
    """Old status = number of levels that approved, 9 = rejected."""
    table, staff = "emp_relieving", ctx.map("emp_master")
    A, L = RelievingApplication, RelievingApproval.Status
    people = {e.pk: e for e in Employee.all_objects.all()}
    by_mail = {}
    for e in people.values():
        for m in mails(e.email_primary, e.email_alternate):
            by_mail.setdefault(m, e)
    pairs, levels = [], []
    ours = set(ctx.map(table).values())
    waiting = {e for pk, e in A.objects.filter(status__in=("SUBMITTED", "IN_REVIEW", "APPROVED"))
               .values_list("pk", "employee_id") if pk not in ours}
    for r in rows(f"SELECT * FROM {table} ORDER BY pkid"):
        k, e, done = r["pkid"], staff.get(num(r["emp_pkid"])), num(r["status"])
        made, last = moment(r["created_on"]), day(r["last_working_date"])
        if not e or done not in (0, 1, 2, 3, 4, 9):
            ctx.reject(table, k, "Employee was deleted" if not e else "Unknown status",
                       f"employee {r['emp_pkid']}")
            continue
        last = last or (made.date() if made else None)
        if not last:
            ctx.reject(table, k, "No last working date", f"employee {r['emp_pkid']}")
            continue
        if done < 4:
            if e in waiting:               # only one may be open per person
                ctx.reject(table, k, "Another relieving application is open",
                           f"employee {r['emp_pkid']}")
                continue
            waiting.add(e)
        o = A(employee_id=e, reason=text(r["remarks"]), last_working_date_requested=last,
              application_type=A.Type.PART_TIME if num(r["rltype"]) == 2 else A.Type.RELIEVING,
              last_working_date_approved=last if done == 4 else None,
              status={0: A.Status.SUBMITTED, 4: A.Status.COMPLETED, 9: A.Status.REJECTED}.get(
                  done, A.Status.IN_REVIEW),
              finalized_at=moment(r["created_4"]) if done == 4 else None,
              submitted_by_id=people[e].user_account_id)
        o._stamp = made
        pairs.append((k, o))
        if done == 4 and o.application_type == A.Type.RELIEVING \
                and people[e].status == Employee.Status.ACTIVE:
            ctx.warn(table, k, "Relieved in the old ERP but Active here", people[e].full_name)
        for n in (1, 2, 3, 4):
            who = by_mail.get((mails(r[f"manager_{n}"]) or [""])[0])
            ok = n <= done < 9
            if not who and not ok and done != 9:
                ctx.warn(table, k, f"Open application: level {n} has no approver here",
                         line(r[f"manager_{n}"]))
            levels.append((k * 10 + n, k, RelievingApproval(
                level=n, label=RelievingManager.DEFAULT_LABELS[n], approver=who,
                status=L.APPROVED if ok else L.PENDING, remarks=text(r[f"remarks_{n}"]),
                decided_at=moment(r[f"created_{n}"]) if ok else None,
                decided_by_id=who.user_account_id if who and ok else None)))
    ctx.save(table, pairs, stamps="submitted_at")
    for _, k, o in levels:
        o.application_id = ctx.map(table)[k]
    ctx.save("emp_relieving_levels", [(i, o) for i, _, o in levels])


def tasks(ctx):
    table = "task_master"
    have = ctx.current(table, Task, "name")
    names = Unique(f"{a}|{n}" for a, n in Task.objects.values_list("assignee_id", "name"))
    pairs = []
    for r in rows(f"SELECT * FROM {table} ORDER BY pkid"):
        k, who, name = r["pkid"], ctx.user(r["task_assign"]), line(r["task_name"])
        if not who:
            ctx.reject(table, k, "No person it was assigned to", name)
            continue
        about, made = text(r["task_remarks"]), moment(r["created_on"])
        if len(name) > 200:
            about = f"{name}\n{about}".strip()
        head = f"{who}|"
        title = names.take(head + (name[:200] or f"Task {k}"), k, 200 + len(head),
                           head + have[k] if have.get(k) else None)
        done = num(r["status"]) == 1
        o = Task(name=title[len(head):], description=about, assignee_id=who,
                 end_date=day(r["task_enddate"]) or (made or ctx.started).date(),
                 assignee_remarks=text(r["task_assign_remarks"]),
                 status=Task.Status.COMPLETED if done else Task.Status.PENDING,
                 completed_at=moment(r["task_complete_date"]) if done else None,
                 created_by_id=ctx.user(r["created_by"]) or who)
        o._stamp = made
        pairs.append((k, o))
    ctx.save(table, pairs, stamps="created_at")


# --- daily reports ------------------------------------------------------
_HOURS = re.compile(r"(\d+(?:\.\d+)?|\.\d+)\s*(?:h|hrs?|hours?)?\.?(?:\s*(?:and)?\s*(\d+)\s*"
                    r"(?:m|mins?|minutes?)\.?)?", re.I)
_MINUTES = re.compile(r"(\d+)\s*(?:m|mins?|minutes?)\.?", re.I)


def hours(value):
    """Hours typed as free text, None when that is not possible."""
    s = line(value)
    if not s or norm(s) in ("", "na", "nil", "none"):       # also "-"
        return Decimal(0)
    s = re.sub(r"^1/2\b", "0.5", s)
    if m := re.fullmatch(r"(\d+):([0-5]\d)(?::00)?", s):
        n = Decimal(m[1]) + Decimal(m[2]) / 60
    elif m := _MINUTES.fullmatch(s):
        n = Decimal(m[1]) / 60
    elif m := _HOURS.fullmatch(s):
        n = Decimal(m[1]) + Decimal(m[2] or 0) / 60
    else:
        return None
    return n.quantize(TENTH) if n <= 24 else None


def faculty_days(ctx, odd=None):
    """One record per teacher and day: first old id -> record. The old
    table has a row per day and kind of work."""
    staff, days = ctx.employee_of_user, {}
    for r in rows("SELECT * FROM faculty_daily_report ORDER BY pkid"):
        who, when = staff.get(num(r["faculty_id"])), day(r["rep_date"])
        about, n = text(r["rep_description"]), hours(r["rep_hour"])
        if n is None:
            if odd is not None:
                odd[line(r["rep_hour"], 40)] += 1
            about, n = f"{about}\n(Hours as entered: {line(r['rep_hour'])})".strip(), Decimal(0)
        reason = ("empty" if not about and not n else "teacher was deleted" if not who
                  else "no date" if not when else "")
        if reason:
            ctx.leave_out("faculty_daily_report", r["pkid"], reason)
            continue
        if (who, when) not in days:
            o = FacultyDailyReport(faculty_id=who, date=when,
                                   submitted_by_id=ctx.user(r["faculty_id"]))
            o._stamp = moment(r["created_on"])
            days[who, when] = (r["pkid"], o)
        first, o = days[who, when]
        ctx.merged.setdefault("faculty_daily_report", {})[r["pkid"]] = first
        kind = {1: "academic", 2: "non_academic"}.get(num(r["fdid"]), "others")
        add(o, f"{kind}_description", about)
        # written twice: the old page always changed both rows
        setattr(o, f"{kind}_hours", max(getattr(o, f"{kind}_hours"), n))
    return dict(days.values())


def add(o, field, value):
    have = getattr(o, field)
    if value and value != have:
        setattr(o, field, f"{have}\n{value}" if have else value)


def faculty_reports(ctx):
    table = "faculty_daily_report"
    keys, pairs, odd = Keys(ctx, table, FacultyDailyReport, "faculty_id", "date"), [], Counter()
    days = faculty_days(ctx, odd)
    ctx.stats["faculty daily report: hours not readable, kept as text"] = sum(odd.values())
    for value, n in odd.most_common(25):
        if n >= 10:
            ctx.log(f"  hours not readable {n:>5} x {value}")
    for k, o in days.items():
        if keys.free(k, o.faculty_id, o.date):
            pairs.append((k, o))
        else:
            ctx.reject(table, k, "A report for this day was written here", f"{o.date}")
    ctx.save(table, pairs, stamps="created_at")


def admin_reports(ctx):
    table, days = "admin_daily_report", {}
    for r in rows(f"SELECT * FROM {table} ORDER BY pkid"):
        who, when = ctx.user(r["user_id"]), day(r["rep_date"])
        one, two = text(r["slot1"]), text(r["slot2"])
        reason = ("empty" if not one and not two else "user was deleted" if not who
                  else "no date" if not when else "")
        if reason:
            ctx.leave_out(table, r["pkid"], reason)
            continue
        if (who, when) not in days:
            o = AdminDailyReport(user_id=who, rep_date=when)
            o._stamp = moment(r["created_on"])
            days[who, when] = (r["pkid"], o)
        ctx.merged.setdefault(table, {})[r["pkid"]] = days[who, when][0]
        add(days[who, when][1], "slot1", one)
        add(days[who, when][1], "slot2", two)
    keys, pairs = Keys(ctx, table, AdminDailyReport, "user_id", "rep_date"), []
    for k, o in days.values():
        if keys.free(k, o.user_id, o.rep_date):
            pairs.append((k, o))
        else:
            ctx.reject(table, k, "A report for this day was written here", f"{o.rep_date}")
    ctx.save(table, pairs, stamps="created_at")


def awards(ctx):
    table = "awards_portfolio"
    student, batch = ctx.map("student_master"), ctx.map("batch_master")
    keys, pairs = Keys(ctx, table, ClosingAward, "student_id", "batch_id"), []
    for r in rows(f"SELECT * FROM {table} ORDER BY pkid"):
        k, u, b = r["pkid"], student.get(num(r["studentid"])), batch.get(num(r["batchid"]))
        words = [text(r[f]) for f in ("awards", "portfolio", "remarks")]
        if not any(words):
            ctx.leave_out(table, k, "empty")
            continue
        if not u or not b:
            ctx.reject(table, k, "Deleted or missing " + ("student" if not u else "batch"),
                       f"student {r['studentid']} batch {r['batchid']}")
            continue
        if not keys.free(k, u, b):
            ctx.reject(table, k, "Awards for this student and batch exist",
                       f"student {r['studentid']} batch {r['batchid']}")
            continue
        o = ClosingAward(student_id=u, batch_id=b, awards=words[0], portfolio=words[1],
                         remarks=words[2], created_by_id=ctx.user(r["created_by"]))
        o._stamp = moment(r["created_on"])
        pairs.append((k, o))
    ctx.save(table, pairs, stamps="created_at")
