"""Employees and user accounts.

The 131 current employees (with logins) come from the old Django server
first and are only MATCHED here. Everybody else is needed as the owner of
old records: created Inactive, with a login that cannot be used."""

import re
from datetime import date

from django.contrib.auth.hashers import make_password
from django.core.management.base import CommandError

from apps.accounts.models import User
from apps.employees.models import Department, Designation, Employee
from apps.master.models import Campus, Institute

from .base import Unique, blood, day, email, line, norm, num, phone, rows, text

TEACHING_ROLES = {4, 5, 6}
UNKNOWN_DATE = date(1900, 1, 1)


def run(ctx):
    employees(ctx)
    users(ctx)
    teachers_without_employee(ctx)


def _named(model, old_names):
    """old id -> pk, matched by name without punctuation, else created."""
    have = {norm(n): i for i, n in model.objects.values_list("id", "name")}
    out = {}
    for k, name in old_names.items():
        key = norm(name)
        if not key:
            continue
        if key not in have:
            have[key] = model.objects.create(name=line(name, 120)).pk
        out[k] = have[key]
    return out


def employees(ctx):
    known, campus = ctx.map("emp_master"), ctx.map("campus_master")
    todo = [r for r in rows("SELECT * FROM emp_master ORDER BY pk_id") if r["pk_id"] not in known]
    if not todo:
        return
    current = list(Employee.all_objects.all())
    if not current:
        raise CommandError("No employees found. Load masters and staff from the old "
                           "Django server first (command sheet, section 6b).")
    by_code = {e.emp_code.casefold(): e for e in current}
    by_mail = {e.email_primary.casefold(): e for e in current}
    by_person = {}
    for e in current:
        by_person.setdefault((norm(e.full_name), e.mobile_primary[-10:]), e)

    new, linked = [], []
    for r in todo:
        full = " ".join(filter(None, (line(r[k]) for k in (
            "emp_fristname", "emp_middlename", "emp_familyname"))))
        code_hit = by_code.get(text(r["emp_id"]).casefold())
        # the old ERP reused some codes: a code alone must also fit the name
        if code_hit and norm(code_hit.first_name)[:4] != norm(r["emp_fristname"])[:4]:
            code_hit = None
        hit = (by_mail.get(email(r["emp_email1"])) or by_mail.get(email(r["emp_email2"]))
               or by_person.get((norm(full), phone(r["emp_mobile1"])[-10:])) or code_hit)
        if hit:
            linked.append((r["pk_id"], hit))
            if num(r["status"]) == 0 and hit.status == Employee.Status.INACTIVE:
                ctx.warn("emp_master", r["pk_id"],
                         "Active in the old ERP, Inactive here", f"{hit.emp_code} {full}")
        else:
            new.append((r, full))
            if num(r["status"]) == 0:
                ctx.warn("emp_master", r["pk_id"],
                         "Active in the old ERP but not in the new staff list; "
                         "created Inactive", f"{text(r['emp_id'])} {full}")
    ctx.link("emp_master", linked)
    ctx.stats["employee: matched"] += len(linked)

    dept = _named(Department, {r["dept_id"]: r["dept_name"]
                               for r in rows("SELECT dept_id, dept_name FROM dept_master")})
    old_desig = {r["designation_id"]: line(r["Designation_name"]) for r in rows(
        "SELECT designation_id, Designation_name FROM designation_master")}
    wanted = {num(r["emp_designation"]) for r, _ in new}
    desig = _named(Designation, {k: v for k, v in old_desig.items() if k in wanted})
    no_dept = _named(Department, {0: "Not recorded (old ERP)"})[0]
    no_desig = _named(Designation, {0: "Not recorded (old ERP)"})[0]
    institutes = dict(Institute.objects.values_list("code", "id"))
    home = Campus.objects.get(code="BLR")
    fallback = ctx.places.find(*_any_city(ctx))
    codes = Unique(by_code)
    mails = Unique(by_mail)

    pairs = []
    for r, full in new:
        pk = r["pk_id"]
        state, city = ctx.places.find(r["state_id"], r["city"])
        pstate, pcity = ctx.places.find(r["p_state_id"], r["p_addresscity"])
        joined = day(r["emp_doj"]) or day(r["emp_doa"]) or day(r["created_on"]) or UNKNOWN_DATE
        pairs.append((pk, Employee(
            emp_code=codes.take(re.sub(r"[^A-Z0-9-]", "", text(r["emp_id"]).upper()) or "OLD",
                                pk, 20),
            first_name=line(r["emp_fristname"], 60) or "Unknown",
            middle_name=line(r["emp_middlename"], 60),
            family_name=line(r["emp_familyname"], 60),
            dob=day(r["emp_dob"]) or UNKNOWN_DATE,
            nationality="OTHERS" if text(r["nationality"]).lower().startswith("other") else "INDIAN",
            blood_group=blood(r["bloodgroup"]), gender=gender(r["gender"]),
            qualification=line(r["qualification"], 120),
            employment_type=2 if num(r["employment_type"]) == 2 else 1,
            date_of_appointment=day(r["emp_doa"]) or joined, date_of_joining=joined,
            designation_id=desig.get(num(r["emp_designation"]), no_desig),
            department_id=dept.get(num(r["department_name"]), no_dept),
            campus_id=campus.get(num(r["campus"]), home.pk),
            institute_id=institutes["JDSD" if num(r["entity"]) == 2 else "JDIFT"],
            current_address=text(r["address"]), permanent_address=text(r["p_address"]),
            current_state_id=state or fallback[0], current_city_id=city or fallback[1],
            permanent_state_id=pstate or state or fallback[0],
            permanent_city_id=pcity or city or fallback[1],
            mobile_primary=phone(r["emp_mobile1"]), mobile_alternate=phone(r["emp_mobile2"]),
            email_primary=mails.take(email(r["emp_email1"]) or f"old-staff-{pk}@example.invalid",
                                     pk, 254),
            email_alternate=email(r["emp_email2"]),
            status=Employee.Status.INACTIVE, status_reason="Former staff, from the old ERP.",
        )))
    ctx.create("emp_master", pairs)


def teachers_without_employee(ctx):
    """The old timetable names a login. Where its staff record was deleted
    the old ERP still shows and counts the classes, so such a teacher
    gets an Inactive staff record here."""
    table, known = "users_employee", ctx.map("users_employee")
    emps, account = ctx.map("emp_master"), ctx.map("users")
    teach = {num(r["u"]) for r in rows("SELECT DISTINCT instur_id AS u FROM timetable_pub")}
    todo = [r for r in rows("SELECT user_id, emp_pkid, Name, created_on FROM users ORDER BY user_id")
            if r["user_id"] in teach and r["user_id"] not in known
            and num(r["emp_pkid"]) not in emps]
    if not todo:
        return
    of_account = {e.user_account_id: e for e in Employee.all_objects.exclude(user_account=None)}
    codes = Unique(Employee.all_objects.values_list("emp_code", flat=True))
    blank = _named(Department, {0: "Not recorded (old ERP)"})[0], \
        _named(Designation, {0: "Not recorded (old ERP)"})[0]
    state, city = ctx.places.find(*_any_city(ctx))
    linked, pairs = [], []
    for r in todo:
        uid = r["user_id"]
        hit = of_account.get(account.get(uid))
        if hit:
            linked.append((uid, hit))
            continue
        joined = day(r["created_on"]) or UNKNOWN_DATE
        pairs.append((uid, Employee(
            emp_code=codes.take(f"OLD-U{uid}", uid, 20), first_name=line(r["Name"], 60) or "Unknown",
            dob=UNKNOWN_DATE, nationality="INDIAN", gender="O", employment_type=1,
            date_of_appointment=joined, date_of_joining=joined,
            department_id=blank[0], designation_id=blank[1],
            campus=Campus.objects.get(code="BLR"), institute=Institute.objects.get(code="JDIFT"),
            current_state_id=state, current_city_id=city, permanent_state_id=state,
            permanent_city_id=city, email_primary=f"old-teacher-{uid}@example.invalid",
            user_account_id=account.get(uid), is_teaching=True, status=Employee.Status.INACTIVE,
            status_reason="Staff record was deleted in the old ERP.")))
        ctx.warn("users", uid, "Teacher whose staff record was deleted in the old ERP; "
                 "created Inactive", line(r["Name"]))
    ctx.link(table, linked)
    ctx.create(table, pairs)


def gender(v):
    s = text(v).upper()[:1]
    return s if s in ("M", "F") else "O"


def _any_city(ctx):
    """City is mandatory on an employee; used when the old one is empty."""
    for cid, (name, state) in ctx.places.old_cities.items():
        if state and norm(name) in ("bengaluru", "bangalore"):
            return 0, cid
    for cid, (name, state) in ctx.places.old_cities.items():
        if state and norm(name):
            return 0, cid
    raise CommandError("The old city list matches no state here. Run seed_states first.")


def users(ctx):
    known, emps = ctx.map("users"), ctx.map("emp_master")
    todo = [r for r in rows(
        "SELECT user_id, emp_pkid, user_name, Name, email, role_id, created_on FROM users "
        "ORDER BY user_id") if r["user_id"] not in known]
    accounts = {u.pk: u for u in User.objects.all()}
    by_name = {u.username.casefold(): u for u in accounts.values()}
    by_mail = {u.email.casefold(): u for u in accounts.values()}
    staff = {e.pk: e for e in Employee.all_objects.all()}
    names, mails = Unique(by_name), Unique(by_mail)
    blocked = make_password(None)
    linked, pairs, attach, teaching = [], [], [], []
    for r in todo:
        uid = r["user_id"]
        e = staff.get(emps.get(num(r["emp_pkid"])))
        if e and num(r["role_id"]) in TEACHING_ROLES and not e.is_teaching \
                and e.status == Employee.Status.INACTIVE:
            e.is_teaching = True
            teaching.append(e)
        hit = (accounts.get(e.user_account_id) if e else None) \
            or by_mail.get(email(r["email"])) or by_name.get(text(r["user_name"]).casefold())
        if hit:
            linked.append((uid, hit))
            continue
        u = User(username=names.take(text(r["user_name"]) or f"old-user-{uid}", uid, 64),
                 email=mails.take(email(r["email"]) or f"old-user-{uid}@example.invalid", uid, 254),
                 full_name=line(r["Name"], 120), is_active=False, password=blocked)
        pairs.append((uid, u))
        if e and e.user_account_id is None and all(e is not x for x, _ in attach):
            attach.append((e, u))
    ctx.link("users", linked)
    ctx.stats["user: matched"] += len(linked)
    ctx.create("users", pairs)
    for e, u in attach:
        e.user_account = u
    Employee.all_objects.bulk_update([e for e, _ in attach], ["user_account"], batch_size=200)
    Employee.all_objects.bulk_update(teaching, ["is_teaching"], batch_size=200)
