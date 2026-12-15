"""Marks, assignments and submissions, courseware, online tests."""

from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from apps.academics.models import (
    Assignment, AssignmentSubmission, MarksEntry, Test, TestAttempt, TestQuestion, TestResponse,
)
from apps.admissions.models import Enrollment
from apps.courseware.models import CoursewareAttachment, CoursewareMapping, CoursewareTopic
from apps.master.models import Batch, Subject

from .base import line, moment, money, num, rows, text

SUB = AssignmentSubmission.Status


def run(ctx):
    marks(ctx)
    assignments(ctx)
    submissions(ctx)
    courseware(ctx)
    tests(ctx)


class Keys:
    """Pairs that must be unique here; a record may keep its own."""

    def __init__(self, ctx, table, model, *fields):
        self.known, self.fresh = ctx.map(table), set()
        self.have = {tuple(v[1:]): v[0] for v in model.objects.values_list("pk", *fields)}

    def free(self, legacy_id, *key):
        own = self.known.get(legacy_id)
        if self.have.setdefault(key, own) != own or (own is None and key in self.fresh):
            return False
        self.fresh.add(key)
        return True


def marks(ctx):
    table = "marksentry"
    student, subject, batch = (ctx.map(t) for t in (
        "student_master", "subject_master", "batch_master"))
    program = dict(Batch.objects.values_list("id", "program_id"))
    keys = Keys(ctx, table, MarksEntry, "student_id", "subject_id", "semester_id")
    pairs = []
    for r in rows(f"SELECT * FROM {table} ORDER BY pkid"):
        u, s, b, sem = (student.get(num(r["studentid"])), subject.get(num(r["subjectid"])),
                        batch.get(num(r["batchid"])), num(r["semid"]))
        missing = [label for label, v in (("student", u), ("subject", s), ("batch", b),
                                          ("semester", 0 < sem <= 12)) if not v]
        if missing:
            ctx.reject(table, r["pkid"], "Deleted or missing " + ", ".join(missing),
                       f"student {r['studentid']} subject {r['subjectid']}")
            continue
        sem = ctx.semester(program[b], sem)
        if not keys.free(r["pkid"], u, s, sem):
            ctx.reject(table, r["pkid"], "Marks for this student, subject and semester exist",
                       f"student {r['studentid']} subject {r['subjectid']}")
            continue
        made, by, public = moment(r["created_on"]), ctx.user(r["created_by"]), num(r["publish"]) == 1
        o = MarksEntry(
            student_id=u, subject_id=s, batch_id=b, semester_id=sem,
            ia_marks=r["iamarks"], ia_max=r["iamax"] or 40,
            ea_marks=r["eamarks"], ea_max=r["eamax"] or 40,
            published=public, published_at=made if public else None,
            published_by_id=by if public else None, entered_by_id=by)
        o._stamp = made
        pairs.append((r["pkid"], o))
    ctx.save(table, pairs, stamps="created_at")


class Reach:
    """Batch of an assignment or topic. Older ones name none: then the batch
    most of the students it was given to were in."""

    def __init__(self, ctx, mapping, key, extra=()):
        self.ctx, self.given = ctx, {}
        for r in rows(f"SELECT * FROM {mapping}"):
            self.given.setdefault(num(r[key]), []).append(r)
        self.extra = {}
        for k, s in extra:
            self.extra.setdefault(k, set()).add(s)
        self.batches = {b.pk: b for b in Batch.objects.all()}
        self.of = {}
        for s, b, y in Enrollment.objects.values_list("student_id", "batch_id",
                                                      "academic_year_id"):
            self.of.setdefault(s, []).append((b, y))

    def batch(self, old, batch_id, subject, year):
        maps = self.ctx.map("batch_master"), self.ctx.map("student_master")
        if maps[0].get(num(batch_id)):
            return self.batches[maps[0][num(batch_id)]]
        given = self.given.get(old, [])
        direct = Counter(maps[0].get(num(r["batch_id"])) for r in given)
        direct.pop(None, None)
        if direct:
            return self.batches[direct.most_common(1)[0][0]]
        people = {maps[1].get(num(r["student_id"])) for r in given} | {
            maps[1].get(s) for s in self.extra.get(old, ())}
        for same_year in (True, False):
            votes = Counter(b for s in people for b, y in self.of.get(s, ())
                            if b and self.batches[b].program_id == subject.program_id
                            and (y == year or not same_year))
            if votes:
                return self.batches[votes.most_common(1)[0][0]]
        return None


def assignments(ctx):
    table = "assignment_master"
    subject, year = ctx.map("subject_master"), ctx.map("academic_years")
    subjects = {s.pk: s for s in Subject.objects.all()}
    reach = Reach(ctx, "assignment_mapping", "assignment_id", (
        (num(r["assignment_id"]), num(r["student_id"])) for r in rows(
            "SELECT assignment_id, student_id FROM assignment_studentmarks")))
    pairs = []
    for r in rows(f"SELECT * FROM {table} ORDER BY assignment_id"):
        aid, s = r["assignment_id"], subjects.get(subject.get(num(r["subject_id"])))
        name = line(r["assignment_name"], 200)
        b = s and reach.batch(aid, r["batch_id"], s, year.get(num(r["acad_year"])))
        if not s or not b:
            ctx.reject(table, aid, "Deleted or missing subject" if not s else
                       "No batch, and given to no student", name)
            continue
        given = reach.given.get(aid, [])
        made = moment(r["created_on"])
        ends = [d for d in (moment(g["e_datetime"]) for g in given) if d]
        o = Assignment(
            subject_id=s.pk, program_id=b.program_id, campus_id=b.campus_id, batch_id=b.pk,
            semester_id=s.semester_id, title=name or f"Assignment {aid}",
            description={"IA": "Internal assessment (IA).", "EA": "External assessment (EA)."}.get(
                text(r["assmentype"]).upper(), ""),
            max_marks=max(0, num(r["max_marks"])),
            # one due date per assignment here: the latest anybody had
            due_date=max(ends) if ends else made or datetime(2023, 1, 1, tzinfo=timezone.utc),
            # not given to anybody yet = not visible to students
            is_published=bool(given), created_by_id=ctx.user(r["created_by"]))
        o._stamp = made
        pairs.append((aid, o))
    ctx.save(table, pairs, stamps="created_at")


def submissions(ctx):
    table = "assignment_studentmarks"
    student, parent = ctx.map("student_master"), ctx.map("assignment_master")
    keys = Keys(ctx, table, AssignmentSubmission, "assignment_id", "student_id")
    folder = Path(ctx.files_root or "/nonexistent") / "student_assessments"
    pairs = []
    for r in rows(f"SELECT * FROM {table} ORDER BY pk_id"):
        a, u = parent.get(num(r["assignment_id"])), student.get(num(r["student_id"]))
        if not a or not u:
            ctx.reject(table, r["pk_id"], "Deleted or missing " + ", ".join(
                label for label, v in (("assignment", a), ("student", u)) if not v),
                f"assignment {r['assignment_id']} student {r['student_id']}")
            continue
        if not keys.free(r["pk_id"], a, u):
            ctx.reject(table, r["pk_id"], "Second submission of one student",
                       f"assignment {r['assignment_id']} student {r['student_id']}")
            continue
        state = {0: SUB.RESUBMIT, 2: SUB.GRADED}.get(num(r["status"]), SUB.SUBMITTED)
        stamp = moment(r["created_on"])
        # grading overwrote the submission time; the uploaded file still has it
        sent = stamp if state == SUB.SUBMITTED else None
        if sent is None and text(r["attachment"]):
            try:
                sent = datetime.fromtimestamp(
                    int((folder / Path(text(r["attachment"])).name).stat().st_mtime), timezone.utc)
            except OSError:
                sent = stamp
        graded = state == SUB.GRADED
        o = AssignmentSubmission(
            assignment_id=a, student_id=u, status=state, submitted_at=sent or stamp,
            grade=r["marks"] if graded else None, feedback=text(r["remarks"]),
            graded_by_id=ctx.user(r["created_by"]) if graded else None,
            graded_at=stamp if graded else None)
        o._stamp = sent or stamp
        pairs.append((r["pk_id"], o))
    ctx.save(table, pairs, stamps="created_at")


def courseware(ctx):
    table = "courseware_master"
    subject, year, student = (ctx.map(t) for t in (
        "subject_master", "academic_years", "student_master"))
    subjects = {s.pk: s for s in Subject.objects.all()}
    reach = Reach(ctx, "courseware_mapping", "ctopic_id")
    pairs = []
    for r in rows(f"SELECT * FROM {table} ORDER BY ctopic_id"):
        tid, s = r["ctopic_id"], subjects.get(subject.get(num(r["subject_id"])))
        name = line(r["ctopic_name"], 200)
        b = s and reach.batch(tid, r["batch_id"], s, year.get(num(r["acad_year"])))
        if not s or not b:
            ctx.reject(table, tid, "Deleted or missing subject" if not s else
                       "No batch, and given to no student", name)
            continue
        o = CoursewareTopic(subject_id=s.pk, batch_id=b.pk, name=name or f"Topic {tid}",
                            is_published=bool(reach.given.get(tid)),
                            created_by_id=ctx.user(r["created_by"]))
        o._stamp = moment(r["created_on"])
        pairs.append((tid, o))
    ctx.save(table, pairs, stamps="created_at")

    topic, pairs = ctx.map(table), []
    for r in rows("SELECT * FROM courseware_attachment ORDER BY pk_id"):
        t = topic.get(num(r["ctopic_id"]))
        if not t:
            ctx.reject("courseware_attachment", r["pk_id"], "Topic missing or not imported",
                       text(r["attachment"]))
            continue
        o = CoursewareAttachment(topic_id=t, name=line(r["attachment_name"], 200) or "File",
                                 uploaded_by_id=ctx.user(r["created_by"]))
        o._stamp = moment(r["created_on"])
        pairs.append((r["pk_id"], o))
    ctx.save("courseware_attachment", pairs, stamps="created_at")

    table, pairs = "courseware_mapping", []
    keys = Keys(ctx, table, CoursewareMapping, "topic_id", "student_id")
    for r in rows(f"SELECT * FROM {table} ORDER BY pk_id"):
        t, u = topic.get(num(r["ctopic_id"])), student.get(num(r["student_id"]))
        if not t or not u:
            ctx.leave_out(table, r["pk_id"], "topic or student missing or not imported")
        elif not keys.free(r["pk_id"], t, u):
            ctx.leave_out(table, r["pk_id"], "same topic given to the same student twice")
        else:
            o = CoursewareMapping(topic_id=t, student_id=u)
            o._stamp = moment(r["created_on"])
            pairs.append((r["pk_id"], o))
    ctx.save(table, pairs, stamps="created_at")


def tests(ctx):
    subject, prog, year, student = (ctx.map(t) for t in (
        "subject_master", "program_master", "academic_years", "student_master"))
    questions, given = {}, {}
    for r in rows("SELECT * FROM test_questions ORDER BY qns_id"):
        questions.setdefault(r["test_id"], []).append(r)
    for r in rows("SELECT * FROM test_mapping ORDER BY pk_id"):
        given.setdefault(r["test_id"], []).append(r)

    pairs = []
    for r in rows("SELECT * FROM test_master ORDER BY test_id"):
        tid, s = r["test_id"], subject.get(num(r["subject_id"]))
        if not s:
            ctx.reject("test_master", tid, "Deleted or missing subject", line(r["test_name"]))
            continue
        o = Test(name=line(r["test_name"], 200), instructions=text(r["test_instructions"]),
                 duration_min=max(0, num(r["test_time"])), subject_id=s,
                 program_id=prog.get(num(r["program_id"])),
                 academic_year_id=year.get(num(r["acad_year"])),
                 status=Test.Status.PUBLISHED if given.get(tid) else Test.Status.DRAFT,
                 total_marks=sum(money(q["pos_mark"]) for q in questions.get(tid, ())),
                 created_by_id=ctx.user(r["created_by"]))
        o._stamp = moment(r["created_on"])
        pairs.append((tid, o))
    ctx.save("test_master", pairs, stamps="created_at")

    test, pairs, answer = ctx.map("test_master"), [], {}
    for tid, qs in questions.items():
        for n, q in enumerate(qs, 1):
            if tid not in test:
                ctx.reject("test_questions", q["qns_id"], "Test missing or not imported")
                continue
            mcq = num(q["qns_type"]) == 1
            key = text(q["answer_key"])
            # old options are numbered 1-4, ours count from 0
            answer[q["qns_id"]] = (tid, mcq, key, money(q["pos_mark"]))
            pairs.append((q["qns_id"], TestQuestion(
                test_id=test[tid], description=text(q["qns_desc"]),
                type=TestQuestion.Type.MCQ if mcq else TestQuestion.Type.SHORT,
                options=[text(q[f"option{i}"]) for i in range(1, 5)] if mcq else [],
                answer_key=_index(key) if mcq else key, marks=money(q["pos_mark"]),
                sort_order=n)))
    ctx.save("test_questions", pairs)

    replies, points, open_ = [], {}, set()
    for r in rows("SELECT * FROM student_test_response ORDER BY pk_id"):
        q = answer.get(num(r["qns_id"]))
        if not q:
            ctx.reject("student_test_response", r["pk_id"], "Question missing or not imported")
            continue
        tid, mcq, key, worth = q
        raw, who = text(r["response"]), (tid, num(r["student_id"]))
        score = (worth if raw == key else Decimal(0)) if mcq else \
            money(r["marks"]) if text(r["marks"]) else None
        points[who] = points.get(who, 0) + (score or 0)
        if score is None:
            open_.add(who)
        replies.append((r, who, _index(raw) if mcq else raw, score, mcq))

    keys = Keys(ctx, "test_mapping", TestAttempt, "test_id", "student_id")
    pairs = []
    for tid, people in given.items():
        for r in people:
            t, u = test.get(tid), student.get(num(r["student_id"]))
            if not t or not u or not keys.free(r["pk_id"], t, u):
                ctx.reject("test_mapping", r["pk_id"], "Test or student missing, or given twice",
                           f"test {tid} student {r['student_id']}")
                continue
            who, done = (tid, num(r["student_id"])), num(r["status"]) == 1
            start, end = moment(r["s_datetime"]), moment(r["e_datetime"])
            made = moment(r["created_on"]) or datetime(2023, 1, 1, tzinfo=timezone.utc)
            o = TestAttempt(
                test_id=t, student_id=u, start_dt=start or made, end_dt=end or start or made,
                status=(TestAttempt.Status.NOT_STARTED if not done else
                        TestAttempt.Status.SUBMITTED if who in open_ else
                        TestAttempt.Status.GRADED),
                total_score=points.get(who, 0) if done and who not in open_ else None)
            o._stamp = made
            pairs.append((r["pk_id"], o))
    ctx.save("test_mapping", pairs, stamps="created_at")

    attempt = {}
    for _, o in pairs:
        attempt[o.test_id, o.student_id] = o.pk
    keys = Keys(ctx, "student_test_response", TestResponse, "attempt_id", "question_id")
    asked, pairs = ctx.map("test_questions"), []
    for r, (tid, s), value, score, mcq in replies:
        a, q = attempt.get((test.get(tid), student.get(s))), asked.get(num(r["qns_id"]))
        if not a or not q or not keys.free(r["pk_id"], a, q):
            ctx.reject("student_test_response", r["pk_id"], "No such attempt, or answered twice",
                       f"test {tid} student {s}")
            continue
        o = TestResponse(attempt_id=a, question_id=q, answer=value, marks_awarded=score,
                         is_auto_graded=mcq)
        o._stamp = moment(r["created_on"])
        pairs.append((r["pk_id"], o))
    ctx.save("student_test_response", pairs, stamps="created_at")


def _index(v):
    return str(num(v) - 1) if num(v) > 0 else ""
