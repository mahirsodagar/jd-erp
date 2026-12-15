"""Students, their documents and remarks, enrolments, portal logins."""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal

from django.contrib.auth.hashers import make_password

from apps.accounts.models import User
from apps.admissions.models import (
    Enrollment, Student, StudentDocument, StudentRemark, StudentStatusChange,
)
from apps.admissions.services import sync_portal_access
from apps.master.models import Batch, Institute, Program

from .base import (
    Unique, blood, day, email, increasing, line, moment, num, phone, rows, short_hash, text,
)
from .staff import gender

NO_DOB = date(2000, 1, 1)
CATEGORY = {1: "SC", 2: "ST", 3: "OBC", 4: "GEN", 5: "OTHER"}
HEADER = {1: "SSLC", 2: "PUC", 3: "DIPLOMA", 4: "UG", 5: "PG"}
DOC_TABLES = ("extradata", "pg_extardata")
LEFT = {1: "Inactive", 3: "Dropout"}          # student_master.active_status
S = Enrollment.Status


def run(ctx):
    students(ctx)
    documents(ctx)
    remarks(ctx)


def latest_enrolments():
    """student id -> newest enrolment row"""
    return {r["student_id"]: r for r in rows(
        "SELECT student_id, enrollment_id, acad_year, program_id, campus_id, course_id, "
        "enrollment_status FROM student_enrollmentdata ORDER BY enrollment_id")}


def mail_owners(old, latest):
    """institute e-mail -> the one student who keeps it. It is the portal
    user name, so it cannot be shared: current students come first, then
    the most recent enrolment."""
    best = {}
    for r in old:
        mail = email(r["inst_mail"])
        e = latest.get(r["pk_id"])
        rank = (bool(e) and e["enrollment_status"] == 1 and num(r["active_status"]) == 0,
                e["enrollment_id"] if e else 0, r["pk_id"])
        if mail and (mail not in best or rank > best[mail][0]):
            best[mail] = (rank, r["pk_id"])
    return {mail: pk for mail, (_, pk) in best.items()}


def students(ctx):
    mine = ctx.current("student_master", Student, "application_form_id")
    year, campus, prog, course = (ctx.map(t) for t in (
        "academic_years", "campus_master", "program_master", "course_master"))
    institute_of = dict(Program.objects.values_list("id", "institute_id"))
    institutes = {1: "JDIFT", 2: "JDSD"}
    by_code = dict(Institute.objects.values_list("code", "id"))
    old = rows("SELECT * FROM student_master ORDER BY pk_id")
    latest = latest_enrolments()
    owner = mail_owners(old, latest)
    forms = Unique(Student.objects.values_list("application_form_id", flat=True))
    pairs, previous = [], None
    for r in old:
        pk = r["pk_id"]
        e = latest.get(pk, {})

        def pick(table, column):
            return table.get(num(r[column])) or table.get(num(e.get(column)))

        p, c, y = pick(prog, "program_id"), pick(campus, "campus_id"), pick(year, "acad_year")
        name = line(r["student_name"], 160)
        made = moment(r["created_on"])
        if not y and made:                  # academic years start in June
            yy = made.year % 100 - (made.month < 6)
            y = year.get(yy)
            if y:
                ctx.warn("student_master", pk, f"No academic year; set to {yy}-{yy + 1} "
                         "from the entry date", name)
        missing = [label for label, v in (
            ("program", p), ("campus", c), ("year", y), ("name", name)) if not v]
        if missing:
            ctx.reject("student_master", pk, "Missing " + ", ".join(missing), name)
            continue
        dob, sex = day(r["dob"]), text(r["gender"])
        if not dob:
            ctx.warn("student_master", pk, f"No date of birth; set to {NO_DOB}", name)
        if not sex:
            ctx.warn("student_master", pk, "No gender; set to Other", name)
        form = line(r["application_form_id"])
        form_id = forms.take(form or f"LEGACY-{pk}", pk, 30, mine.get(pk))
        if form and form_id != form:
            ctx.warn("student_master", pk, f"Application number changed to {form_id}", form)
        mail = email(r["inst_mail"])
        if mail and owner[mail] != pk:
            ctx.warn("student_master", pk, "Institute e-mail belongs to another student too; "
                     "left empty here", f"{mail} (kept by legacy student {owner[mail]})")
            mail = ""
        state, city = ctx.places.find(r["address1_stateid"], r["address1_cityid"])
        pstate, pcity = ctx.places.find(r["address2_stateid"], r["address2_cityid"])
        aadhaar = re.sub(r"\D", "", text(r["student_aadhar"]))
        o = Student(
            application_form_id=form_id, student_name=name,
            father_name=line(r["father_name"], 160), mother_name=line(r["mother_name"], 160),
            gender=gender(sex), dob=dob or NO_DOB,
            category=CATEGORY.get(num(r["category"]), "GEN"),
            study_medium=text(r["study_medium"]) if text(r["study_medium"]) in ("E", "H", "O") else "E",
            nationality="OTHERS" if text(r["Nationality"]).lower().startswith("other") else "INDIAN",
            aadhaar_number=aadhaar if re.fullmatch(r"[2-9]\d{11}", aadhaar) else "",
            blood_group=blood(r["blood_group"]),
            institute_id=institute_of.get(p) or by_code[institutes.get(num(r["institue_id"]), "JDIFT")],
            campus_id=c, program_id=p, course_id=pick(course, "course_id"), academic_year_id=y,
            current_address=text(r["address1"]), current_state_id=state, current_city_id=city,
            current_pincode=line(r["address1_pincode"], 10),
            permanent_address=text(r["address2"]), permanent_state_id=pstate,
            permanent_city_id=pcity, permanent_pincode=line(r["address2_pincode"], 10),
            student_mobile=phone(r["s_mobile"]), father_mobile=phone(r["f_mobile"]),
            mother_mobile=phone(r["m_mobile"]), student_email=email(r["s_mail"]),
            father_email=email(r["f_mail"]), mother_email=email(r["m_mail"]),
            institute_email=mail, father_occupation=line(r["f_occup"], 120),
            mother_occupation=line(r["m_occup"], 120), created_by_id=ctx.user(r["created_by"]))
        if not o.student_mobile:
            ctx.warn("student_master", pk, "No usable mobile number", text(r["s_mobile"]))
        previous = o._stamp = made or previous
        pairs.append((pk, o))
    ctx.save("student_master", pairs, stamps="created_on",
             skip=("user_account_id", "parent_user_account_id", "portal_password"))


def percent(raw):
    m = re.fullmatch(r"(\d{1,3}(?:\.\d+)?)\s*%?", raw)
    v = Decimal(m[1]).quantize(Decimal("0.01")) if m else None
    return v if v is not None and v <= 100 else None


def documents(ctx):
    student = ctx.map("student_master")
    exists = {r["pk_id"] for r in rows("SELECT pk_id FROM student_master")}
    names = {r["header_id"]: line(r["header_name"]) for r in rows("SELECT * FROM header_master")}
    for table in DOC_TABLES:
        pairs = []
        for r in rows(f"SELECT * FROM {table} ORDER BY pkid"):
            s, h = student.get(num(r["student_id"])), num(r["header_id"])
            if not s:
                ctx.reject(table, r["pkid"], "Student not imported" if num(r["student_id"]) in exists
                           else "Student was deleted in the old ERP", f"student {r['student_id']}")
                continue
            raw = line(r["percent_obtained"])
            reg = line(r["regno_yearpassing"], 80)
            value = percent(raw)
            if raw and value is None:          # "8.2 CGPA", "First class"
                reg = line(f"{reg} (result: {raw})", 80)
            header = HEADER.get(h, "OTHER")
            pairs.append((r["pkid"], StudentDocument(
                student_id=s, header=header, regno_yearpassing=reg,
                # keeps "Transfer Certificate" etc. readable under "Other"
                school_college=line(r["school_college"], 200)
                or (names.get(h, "") if header == "OTHER" else ""),
                university_board=line(r["university_board"], 200),
                certificate_no=line(r["certificate_no"], 80), percent_obtained=value)))
        ctx.save(table, pairs)


def remarks(ctx):
    student, pairs = ctx.map("student_master"), []
    for r in rows("SELECT * FROM student_remarks ORDER BY pkid"):
        s = student.get(num(r["student_id"]))
        if not s or not text(r["remarks"]):
            ctx.reject("student_remarks", r["pkid"], "Student not imported or empty remark")
            continue
        o = StudentRemark(student_id=s, note=text(r["remarks"]),
                          created_by_id=ctx.user(r["created_by"]))
        o._stamp = moment(r["created_on"])
        pairs.append((r["pkid"], o))
    ctx.save("student_remarks", pairs, stamps="created_on")


def run_enrollments(ctx):
    table = "student_enrollmentdata"
    known = set(ctx.map(table))
    student, year, campus, prog, course, batch, subject, plan = (ctx.map(t) for t in (
        "student_master", "academic_years", "campus_master", "program_master",
        "course_master", "batch_master", "subject_master", "fee_master"))
    status = {1: S.ACTIVE, 2: S.PROMOTED, 5: S.ALUMNI}
    batch_program = dict(Batch.objects.values_list("id", "program_id"))
    pairs, last, mine = [], {}, {}
    for r in rows(f"SELECT * FROM {table} ORDER BY enrollment_id"):
        eid = r["enrollment_id"]
        s, p, c, b, y = (student.get(num(r["student_id"])), prog.get(num(r["program_id"])),
                         campus.get(num(r["campus_id"])), batch.get(num(r["batch_id"])),
                         year.get(num(r["acad_year"])))
        if not p and b:
            p = batch_program[b]
            ctx.warn(table, eid, "No program; taken from the batch", f"student {r['student_id']}")
        sem, st = num(r["sem_id"]), status.get(num(r["enrollment_status"]))
        missing = [label for label, v in (
            ("student", s), ("program", p), ("campus", c), ("batch", b), ("year", y),
            ("semester", 0 < sem <= 12), ("status", st)) if not v]
        if missing:
            ctx.reject(table, eid, "Missing or unknown " + ", ".join(missing),
                       f"student {r['student_id']}")
            continue
        old_electives = [num(x) for x in re.findall(r"\d+", text(r["elective_subjects"]))]
        o = Enrollment(
            student_id=s, program_id=p, course_id=course.get(num(r["course_id"])),
            semester_id=ctx.semester(p, sem), campus_id=c, batch_id=b, academic_year_id=y,
            fee_template_id=plan.get(num(r["fee_id"])), fee_from_schedule=True, status=st,
            elective_subjects=",".join(str(subject[x]) for x in old_electives if x in subject),
            entry_date=day(r["entry_date"]), entry_user_id=ctx.user(r["entry_userid"]))
        # the newest created_on is the student's current enrolment
        last[s] = o._stamp = increasing(moment(r["entry_date"]), last.get(s))
        mine.setdefault(num(r["student_id"]), []).append(o)
        pairs.append((eid, o))

    dropped = leavers(ctx, mine)
    ctx.save(table, pairs, stamps="created_on")
    news = {id(o): o for k, o in pairs
            if k not in known or "status" in ctx.touched.get(table, {}).get(k, ())}
    dropped = [d for d in dropped if id(d[1]) in news]
    for change, o, before in dropped:
        change.enrollments = [{"enrollment": o.pk, "from": before, "to": int(S.DROPPED)}]
    ctx.create(None, [(None, c) for c, _, _ in dropped], stamps="created_on")
    # a student who left, or came back, since the last import
    moved = {o.student_id for o in news.values()}
    for s in Student.objects.exclude(user_account=None).select_related("user_account"):
        if s.pk in moved and sync_portal_access(s) is not None:
            ctx.stats["login: switched on/off"] += 1


def leavers(ctx, mine):
    """Dropout / Inactive students: their live enrolment (or, when they
    left after a promotion, the last one) becomes DROPPED. Alumni who
    were later marked inactive stay alumni."""
    # legacy `logs` also records deletions with type 3
    why = {}
    for r in rows("SELECT type, remarks, op_pkid, created_by, created_on FROM logs "
                  "WHERE type IN (1, 3) ORDER BY pkid"):
        note = text(r["remarks"])
        if (num(r["type"]) == 1 and note != "Student Status Changed to Inactive") \
                or not note or note.endswith("Deleted"):
            continue
        why[num(r["op_pkid"]), num(r["type"])] = r
    out = []
    for r in rows("SELECT pk_id, active_status FROM student_master WHERE active_status IN (1, 3)"):
        o = next((e for e in mine.get(r["pk_id"], []) if e.status == S.ACTIVE), None)
        if o is None:
            newest = (mine.get(r["pk_id"]) or [None])[-1]
            if newest is None or newest.status != S.PROMOTED:
                continue
            o = newest
        before, o.status = int(o.status), S.DROPPED
        kind = num(r["active_status"])
        log = why.get((r["pk_id"], kind))
        change = StudentStatusChange(
            student_id=o.student_id, action=StudentStatusChange.Action.DROPOUT,
            remarks=f"{LEFT[kind]} in the old ERP. {text(log['remarks']) if log else ''}".strip(),
            created_by_id=ctx.user(log["created_by"]) if log else None)
        change._stamp = moment(log["created_on"]) if log else None
        out.append((change, o, before))
    return out


def hashed(passwords):
    """Each hash takes a good part of a second on purpose; hashlib frees
    the interpreter lock, so threads use all cores."""
    with ThreadPoolExecutor() as pool:
        return list(pool.map(make_password, passwords))


def run_logins(ctx):
    """Only current students and their parents (the old portal let nobody
    else in). Everyone keeps their password."""
    student = ctx.map("student_master")
    current = {r["student_id"] for r in rows(
        "SELECT student_id FROM student_enrollmentdata WHERE enrollment_status = 1")}
    old = {student[r["pk_id"]]: r for r in rows(
        "SELECT pk_id, s_password, p_password FROM student_master WHERE active_status = 0")
        if r["pk_id"] in student and r["pk_id"] in current}
    taken = {known_name for pair in User.objects.values_list("username", "email")
             for known_name in (pair[0].casefold(), pair[1].casefold())}
    todo, parents = [], []
    for s in Student.objects.filter(pk__in=list(old)).order_by("pk") if len(old) < 900 else \
            [x for x in Student.objects.order_by("pk") if x.pk in old]:
        r, mail = old[s.pk], s.institute_email
        if s.user_account_id is None:
            password = text(r["s_password"])
            problem = ("no institute e-mail" if not mail else
                       "institute e-mail longer than 64 characters" if len(mail) > 64 else
                       "institute e-mail is already a login" if mail in taken else
                       "no old password" if not password else "")
            if problem:
                ctx.warn("student_master", r["pk_id"],
                         f"Current student without portal login: {problem}",
                         f"{s.student_name} {mail}")
            else:
                taken.add(mail)
                todo.append((s, mail, s.student_name, password))
        if s.parent_user_account_id is None and text(r["p_password"]):
            parents.append((s, r))
    reserved = {m.casefold() for m in Student.objects.exclude(institute_email="")
                .values_list("institute_email", flat=True)}
    parent_logins = []
    for s, r in parents:
        # parents used the student's address with another password; a login
        # name must be unique here, so they get their own address
        mail = next((m for m in (s.father_email, s.mother_email)
                     if m and len(m) <= 64 and m not in taken and m not in reserved), None)
        if mail is None:
            ctx.warn("student_master", r["pk_id"],
                     "Parent login not created: no e-mail of their own, or already used",
                     s.student_name)
            continue
        taken.add(mail)
        name = s.father_name if mail == s.father_email else s.mother_name
        parent_logins.append((s, mail, name, text(r["p_password"])))
    _accounts(ctx, todo, "user_account")
    _accounts(ctx, parent_logins, "parent_user_account")
    _changed_logins(ctx, taken)


def _changed_logins(ctx, taken):
    """Since the last import: a new institute e-mail (the login name) or a
    password changed in the old ERP."""
    table, student = "student_master", ctx.map("student_master")
    people = {s.pk: s for s in Student.objects.select_related("user_account",
                                                              "parent_user_account")}
    for k, fields in ctx.touched.get(table, {}).items():
        s = people[student[k]]
        u, mail = s.user_account, s.institute_email
        if "institute_email" not in fields or u is None or u.username == mail:
            continue
        if not mail or len(mail) > 64 or mail in taken:
            ctx.warn(table, k, "Institute e-mail changed; login name kept",
                     f"{u.username} -> {mail or 'empty'}")
            continue
        taken.add(mail)
        User.objects.filter(pk=u.pk).update(username=mail, email=mail)
        ctx.stats["login name: changed"] += 1
    old = rows("SELECT pk_id, s_password, p_password FROM student_master")
    for column, field in (("s_password", "user_account"), ("p_password", "parent_user_account")):
        marks, now, todo = ctx.marks(table, column), {}, []
        for r in old:
            s, plain = people.get(student.get(r["pk_id"])), text(r[column])
            if s is None or getattr(s, field) is None or not plain:
                continue
            now[r["pk_id"]] = short_hash(plain)
            if marks.get(r["pk_id"], now[r["pk_id"]]) != now[r["pk_id"]]:
                todo.append((s, plain))
        secrets = [""] * len(todo) if ctx.dry_run else hashed([p for _, p in todo])
        for (s, plain), secret in zip(todo, secrets):
            User.objects.filter(pk=getattr(s, field).pk).update(
                password=secret, visible_password=plain)
            if field == "user_account":
                Student.objects.filter(pk=s.pk).update(portal_password=plain)
        ctx.stats[f"password ({field}): changed"] += len(todo)
        ctx.set_marks(table, column, {k: v for k, v in now.items() if marks.get(k) != v})


def _accounts(ctx, wanted, field):
    if ctx.dry_run:
        secrets = [make_password(None)] * len(wanted)
    else:
        ctx.log(f"  hashing {len(wanted)} passwords ...")
        secrets = hashed([w[3] for w in wanted])
    users = [User(username=mail, email=mail, full_name=line(name, 120), is_active=True,
                  password=secret, visible_password=plain)
             for (_, mail, name, plain), secret in zip(wanted, secrets)]
    ctx.create(None, [(None, u) for u in users])
    people = []
    for (s, _, _, plain), u in zip(wanted, users):
        setattr(s, field, u)
        if field == "user_account":
            s.portal_password = plain
        people.append(s)
    fields = [field, "portal_password"] if field == "user_account" else [field]
    Student.objects.bulk_update(people, fields, batch_size=200)
    ctx.stats[f"login ({field}): created"] += len(users)
    if field == "user_account":
        link = User.campuses.through
        link.objects.bulk_create([link(user_id=u.pk, campus_id=s.campus_id)
                                  for s, u in zip(people, users)], batch_size=500)
