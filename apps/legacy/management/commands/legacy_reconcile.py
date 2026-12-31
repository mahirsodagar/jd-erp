"""Old against new, after legacy_import. Every old row must be imported
or listed as rejected, and the money must agree to the rupee."""

import csv
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from auditlog.models import LogEntry
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db.models import Count, Max

from apps.academics.models import AlumniRecord, AssignmentSubmission, Attendance, MarksEntry
from apps.admissions.models import Enrollment
from apps.audit_reports.models import FacultyDailyReport
from apps.fees.models import Concession, FeeReceipt, Installment
from apps.leads.models import Lead
from apps.leaves.models import LeaveApplication
from apps.legacy.importer import leads, records, timetable
from apps.legacy.importer.base import Context, money, num, rows

TABLES = (("emp_master", "pk_id"), ("users", "user_id"), ("batch_master", "batch_id"),
          ("subject_master", "subject_id"), ("fee_master", "fee_id"), ("student_master", "pk_id"),
          ("extradata", "pkid"), ("student_remarks", "pkid"),
          ("student_enrollmentdata", "enrollment_id"), ("student_installment", "installment_id"),
          ("student_concession", "pk_id"), ("feecollection", "pkid"),
          ("feecollection_penalty", "pkid"), ("appln_feecollection", "pkid"), ("timetable_pub", "pk_id"),
          ("marksentry", "pkid"), ("assignment_master", "assignment_id"),
          ("assignment_studentmarks", "pk_id"), ("courseware_master", "ctopic_id"),
          ("courseware_attachment", "pk_id"), ("courseware_mapping", "pk_id"),
          ("test_master", "test_id"), ("test_questions", "qns_id"), ("test_mapping", "pk_id"),
          ("student_test_response", "pk_id"), ("leads", "pkid"), ("lead_followup", "pkid"),
          ("lead_activity", "pkid"), ("instur_program_sem_sub", "pk_id"),
          ("emp_leaves_apply", "pkid"), ("student_leaves", "pk_id"), ("emp_relieving", "pkid"),
          ("task_master", "pkid"), ("admin_daily_report", "pkid"), ("awards_portfolio", "pkid"))


#: Differing records named per check.
SHOWN = 40


class Command(BaseCommand):
    help = "Compare the imported data with the old database. Read-only."

    def add_arguments(self, parser):
        parser.add_argument("--report-dir", default=str(Path(settings.BASE_DIR) / "import_reports"))

    def handle(self, *args, report_dir, **opts):
        self.ctx, self.bad = Context(), 0
        say = self.stdout.write
        say(f"{'Table':26}{'Old':>9}{'Imported':>10}{'Not imp.':>10}")
        for table, pk in TABLES:
            old = {r["id"] for r in rows(f"SELECT {pk} AS id FROM {table}")}
            done = old & set(self.ctx.map(table))
            say(f"{table:26}{len(old):>9}{len(done):>10}{len(old - done):>10}")

        say(f"\n{'Money (Rs)':40}{'Old, all':>16}{'Old, imported':>16}{'New':>16}{'Diff':>8}")
        self.money("Installments", "student_installment", "installment_id", "installment_amount",
                   Installment.objects, lambda r: "")
        self.installment_rows()
        self.money("Concessions", "student_concession", "pk_id", "concession_amount",
                   Concession.objects, lambda r: "")
        for label, table in (("Fee receipts", "feecollection"),
                             ("Application receipts", "appln_feecollection")):
            self.money(label, table, "pkid", "receipt_amount", FeeReceipt.objects,
                       lambda r: " cancelled" if num(r["receipt_status"]) == 2 else " active",
                       "receipt_status", lambda o: " cancelled" if o["status"] == "CANCELLED"
                       else " active", "status")

        self.attendance()
        self.points()
        self.alumni()
        self.leads()
        self.records()
        path = self.plans(Path(report_dir))
        say(f"\nFee plan against installments, per enrolment: {path}")
        say("RESULT: " + ("everything imported agrees" if not self.bad
                          else f"{self.bad} line(s) DIFFER"))
        if self.bad:
            raise SystemExit(1)

    def money(self, label, table, pk, column, manager, kind, extra=None, new_kind=None,
              new_extra=None):
        known = self.ctx.map(table)
        everything, imported, new = (defaultdict(Decimal) for _ in range(3))
        for r in rows(f"SELECT {pk} AS id, {column} AS amount"
                      + (f", {extra}" if extra else "") + f" FROM {table}"):
            everything[kind(r)] += money(r["amount"])
            if r["id"] in known:
                imported[kind(r)] += money(r["amount"])
        ids = set(known.values())
        for o in manager.values("id", "amount", *([new_extra] if new_extra else [])).iterator():
            if o["id"] in ids:
                new[new_kind(o) if new_kind else ""] += o["amount"]
        for k in sorted(set(everything) | set(new)):
            diff = new[k] - imported[k]
            self.bad += bool(diff)
            self.stdout.write(f"{label + k:40}{everything[k]:>16,.0f}{imported[k]:>16,.0f}"
                              f"{new[k]:>16,.0f}{diff:>8,.0f}")

    def installment_rows(self):
        """Names the installments behind a difference. No student names:
        this output gets pasted into chats."""
        old = {r["id"]: money(r["amount"]) for r in rows(
            "SELECT installment_id AS id, installment_amount AS amount FROM student_installment")}
        known = {pk: k for k, pk in self.ctx.map("student_installment").items()}
        found = [i for i in Installment.objects.select_related("enrollment__student")
                 .order_by("enrollment_id", "sequence")
                 if i.pk in known and old.get(known[i.pk]) != i.amount]
        ids = [i.pk for i in found]
        edited = dict(LogEntry.objects.get_for_model(Installment).order_by()
                      .filter(object_id__in=ids, action=LogEntry.Action.UPDATE)
                      .values_list("object_id").annotate(m=Max("timestamp")))
        receipts = Counter(FeeReceipt.objects.filter(installment__in=ids, status="ACTIVE")
                           .values_list("installment_id", flat=True))
        for i in found[:SHOWN]:
            k = known[i.pk]
            why = (f"old {old[k]:,.0f}, new {i.amount:,.0f}" if k in old
                   else f"deleted in the old ERP, still here: {i.amount:,.0f}")
            when = f", edited here {edited[i.pk]:%Y-%m-%d}" if i.pk in edited else ""
            self.stdout.write(f"    application {i.enrollment.student.application_form_id}, "
                              f"no. {i.sequence}, due {i.due_date}, old id {k}: {why}{when}, "
                              f"{receipts[i.pk]} active receipt(s)")
        if len(found) > SHOWN:
            self.stdout.write(f"    ... and {len(found) - SHOWN} more")

    def attendance(self):
        ours = set(self.ctx.map("timetable_pub").values())
        old = Counter(st for _, _, st, _ in timetable.wanted(self.ctx))
        new = Counter()
        for r in Attendance.objects.order_by().values("schedule_slot_id", "status") \
                .annotate(n=Count("id")).iterator():
            if r["schedule_slot_id"] in ours:
                new[r["status"]] += r["n"]
        self.stdout.write(f"\n{'Attendance':40}{'Old':>16}{'New':>16}{'Diff':>8}")
        for k in sorted(set(old) | set(new)):
            self.bad += old[k] != new[k]
            self.stdout.write(f"{k:40}{old[k]:>16,}{new[k]:>16,}{new[k] - old[k]:>8,}")
        for k, n in sorted(Counter(why for t, _, why in self.ctx.left_out
                                   if t == "attendance_master").items()):
            self.stdout.write(f"{'left out: ' + k:40}{n:>16,}")

    def points(self):
        self.stdout.write(f"\n{'Marks, sum of all points':40}{'Old':>16}{'New':>16}{'Diff':>8}")
        for label, table, key, old, model, new, only in (
                ("Internal (IA)", "marksentry", "pkid", "iamarks", MarksEntry, "ia_marks", ""),
                ("External (EA)", "marksentry", "pkid", "eamarks", MarksEntry, "ea_marks", ""),
                ("Assignments", "assignment_studentmarks", "pk_id", "marks",
                 AssignmentSubmission, "grade", "WHERE status = 2")):
            known = self.ctx.map(table)
            was = sum(money(r["v"]) for r in rows(
                f"SELECT {key} AS k, {old} AS v FROM {table} {only}") if r["k"] in known)
            ids = set(known.values())
            now = sum(v or 0 for pk, v in model.objects.values_list("pk", new) if pk in ids)
            self.bad += was != now
            self.stdout.write(f"{label:40}{was:>16,.0f}{now:>16,.0f}{now - was:>8,.0f}")

    def alumni(self):
        """Every old Alumni student must be on the Alumni page."""
        enrolled, student = self.ctx.map("student_enrollmentdata"), self.ctx.map("student_master")
        old = {student.get(num(r["student_id"])) for r in rows(
            "SELECT enrollment_id, student_id FROM student_enrollmentdata "
            "WHERE enrollment_status = 5") if r["enrollment_id"] in enrolled}
        new = old & set(AlumniRecord.objects.values_list("student_id", flat=True))
        self.bad += old != new
        self.stdout.write(f"\n{'Alumni':40}{'Old':>16}{'New':>16}{'Diff':>8}")
        self.stdout.write(f"{'Students':40}{len(old):>16,}{len(new):>16,}{len(new) - len(old):>8,}")

    def leads(self):
        known = self.ctx.map("leads")
        was = {known[r["pkid"]]: (r["pkid"], str(leads.status(r))) for r in rows(
            "SELECT pkid, lead_status_id FROM leads") if r["pkid"] in known}
        ids = set(known.values())
        now = {pk: s for pk, s in Lead.objects.order_by().values_list("pk", "status")
               if pk in ids}
        old, new = Counter(s for _, s in was.values()), Counter(now.values())
        self.stdout.write(f"\n{'Leads by status':40}{'Old':>16}{'New':>16}{'Diff':>8}")
        for k in sorted(set(old) | set(new)):
            self.bad += old[k] != new[k]
            self.stdout.write(f"{k:40}{old[k]:>16,}{new[k]:>16,}{new[k] - old[k]:>8,}")
        found = [(pk, k, s, now.get(pk)) for pk, (k, s) in sorted(was.items()) if now.get(pk) != s]
        for pk, k, a, b in found[:SHOWN]:
            self.stdout.write(f"    lead {pk}, old id {k}: old {a}, new {b or 'deleted here'}")
        if len(found) > SHOWN:
            self.stdout.write(f"    ... and {len(found) - SHOWN} more")

    def records(self):
        ctx, kinds = self.ctx, ("academic_hours", "non_academic_hours", "others_hours")
        known = ctx.map("faculty_daily_report")
        was = [o for k, o in records.faculty_days(ctx).items() if k in known]
        ids = set(known.values())
        now = [h for pk, *h in FacultyDailyReport.objects.values_list("pk", *kinds) if pk in ids]
        table = ctx.map("emp_leaves_apply")
        days = sum(records.leave_span(r)[2] for r in rows(
            "SELECT * FROM emp_leaves_apply WHERE leave_status = 2") if r["pkid"] in table)
        ids = set(table.values())
        new_days = sum(n for pk, n in LeaveApplication.objects.filter(status=2)
                       .values_list("pk", "count") if pk in ids)
        self.stdout.write(f"\n{'Daily reports and leaves':40}{'Old':>16}{'New':>16}{'Diff':>8}")
        for label, a, b in (
                ("Faculty report days", len(was), len(now)),
                ("Faculty report hours", sum(getattr(o, f) for o in was for f in kinds),
                 sum(map(sum, now))),
                ("Approved staff leave, days", days, new_days)):
            self.bad += a != b
            self.stdout.write(f"{label:40}{a:>16,}{b:>16,}{b - a:>8,}")

    def plans(self, folder):
        """The new ERP charges the sum of the installments. Lists every
        enrolment where the old fee plan says something else."""
        plan = {r["fee_id"]: money(r["course_fee"])
                for r in rows("SELECT fee_id, course_fee FROM fee_master")}
        due, paid = defaultdict(Decimal), defaultdict(Decimal)
        for e, a in Installment.objects.values_list("enrollment_id", "amount"):
            due[e] += a
        for e, a in FeeReceipt.objects.filter(status="ACTIVE", other_fee=None) \
                .values_list("enrollment_id", "amount"):
            paid[e] += a
        waiver = defaultdict(Decimal)
        for e, a in Concession.objects.values_list("enrollment_id", "amount"):
            waiver[e] += a
        known = self.ctx.map("student_enrollmentdata")
        info = {e.pk: e for e in Enrollment.objects.select_related("student")}
        folder.mkdir(parents=True, exist_ok=True, mode=0o750)
        path = folder / f"fee_check_{datetime.now():%Y%m%d_%H%M%S}.csv"
        counts = defaultdict(int)
        with open(path, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["Finding", "Legacy enrolment", "Application no", "Student", "Status",
                        "Fee plan", "Additional fee", "Concession (any status)", "Installments",
                        "Paid"])
            for r in rows("SELECT enrollment_id, fee_id, addfee FROM student_enrollmentdata"):
                pk = known.get(r["enrollment_id"])
                if pk is None:
                    continue
                fee, extra = plan.get(num(r["fee_id"]), Decimal(0)), money(r["addfee"])
                finding = ("No installments but a fee plan" if fee and not due[pk] else
                           "Paid more than the installments" if paid[pk] > due[pk] else
                           "" if not fee or due[pk] in (fee, fee + extra) else
                           "Installments = plan less concession"
                           if waiver[pk] and due[pk] in (fee - waiver[pk], fee + extra - waiver[pk])
                           else "Installments differ from the plan")
                if finding:
                    counts[finding] += 1
                    e = info[pk]
                    w.writerow([finding, r["enrollment_id"], e.student.application_form_id,
                                e.student.student_name, e.get_status_display(), fee, extra,
                                waiver[pk], due[pk], paid[pk]])
        path.chmod(0o640)
        for k, n in sorted(counts.items()):
            self.stdout.write(f"  {k:45}{n:>7}")
        return path
