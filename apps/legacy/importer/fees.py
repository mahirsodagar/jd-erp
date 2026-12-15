"""Installments, concessions and receipts. Receipt numbers are kept."""

from datetime import date
from itertools import count

from apps.admissions.models import Enrollment
from apps.fees.models import Concession, FeeReceipt, Installment, OtherFee

from .base import Unique, day, line, moment, money, num, rows, text

MODE = {0: "CASH", 1: "CHEQUE", 2: "ONLINE", 3: "ONLINE", 4: "ONLINE"}
CARD = {3: "Debit card", 4: "Credit card"}
LABEL = {0: "Down payment", 1: "1st installment", 2: "2nd installment",
         3: "3rd installment", 4: "4th installment", 5: "5th installment"}
APPLICATION = "Application fee"


def run(ctx):
    installments(ctx)
    concessions(ctx)
    numbers = Unique(FeeReceipt.objects.values_list("receipt_no", flat=True))
    receipts(ctx, numbers)
    application_receipts(ctx, numbers)


def installments(ctx):
    table = "student_installment"
    known, enrol = ctx.map(table), ctx.map("student_enrollmentdata")
    groups, mine = {}, set()
    for r in rows(f"SELECT * FROM {table} ORDER BY installment_id"):
        e, due, amount = enrol.get(num(r["enrollment_id"])), day(r["installment_date"]), \
            money(r["installment_amount"])
        if not e or amount < 0:
            ctx.reject(table, r["installment_id"],
                       "Negative amount" if e else "Enrolment missing or not imported",
                       f"enrolment {r['enrollment_id']}, Rs {amount}")
            continue
        if not due:
            made = moment(r["created_on"])
            due = made.date() if made else date(2000, 1, 1)
            ctx.warn(table, r["installment_id"], f"No due date; set to {due}",
                     text(r["installment_date"]))
        mine.add(known.get(r["installment_id"]))
        groups.setdefault(e, []).append((due, num(r["installment_type"]), r["installment_id"],
                                         amount, r))
    # numbers held by installments added here, or deleted in the old ERP
    held = {(e, n) for pk, e, n in Installment.objects.values_list(
        "id", "enrollment_id", "sequence") if pk not in mine}
    pairs = []
    for e, items in groups.items():
        # the old type repeats within some enrolments: number by due date
        numbers = (n for n in count(1) if (e, n) not in held)
        for n, (due, kind, old, amount, r) in zip(numbers, sorted(items, key=lambda x: x[:3])):
            o = Installment(enrollment_id=e, sequence=n, due_date=due, amount=amount,
                            description=LABEL.get(kind, ""), created_by_id=ctx.user(r["created_by"]))
            o._stamp = moment(r["created_on"])
            pairs.append((old, o))
    ctx.save(table, pairs, stamps="created_on")


def concessions(ctx):
    table = "student_concession"
    enrol, pairs = ctx.map("student_enrollmentdata"), []
    status = {1: Concession.Status.APPROVED}
    for r in rows(f"SELECT * FROM {table} ORDER BY pk_id"):
        e = enrol.get(num(r["enroll_id"]))
        if not e:
            ctx.reject(table, r["pk_id"], "Enrolment missing or not imported",
                       f"enrolment {r['enroll_id']}, Rs {r['concession_amount']}")
            continue
        o = Concession(
            enrollment_id=e, amount=money(r["concession_amount"]),
            reason=text(r["concession_remarks"]) or "Not recorded in the old ERP",
            status=status.get(num(r["c_status"]), Concession.Status.PENDING),
            requested_by_id=ctx.user(r["entry_user"]), approver_id=ctx.user(r["approver_id"]),
            approver_remarks=text(r["approver_remarks"]), decided_on=moment(r["approver_date"]))
        o._stamp = moment(r["entry_date"])
        pairs.append((r["pk_id"], o))
    ctx.save(table, pairs, stamps="requested_on")


def _receipt(ctx, table, r, numbers, mine, **links):
    old_no = line(r["receipt_no"])
    number = numbers.take(old_no or f"OLD-{table[:3].upper()}-{r['pkid']}", r["pkid"], 40,
                          mine.get(r["pkid"]))
    if number != old_no:
        ctx.warn(table, r["pkid"], f"Receipt number changed to {number}", old_no)
    amount = money(r["receipt_amount"])
    parts = [money(r[k]) for k in ("basic_fee", "SGST", "CGST", "IGST")]
    if abs(sum(parts) - amount) > 2:                   # legacy rounded to rupees
        ctx.warn(table, r["pkid"], "Basic fee + GST differs from the receipt amount",
                 f"{number}: {sum(parts)} / {amount}")
    entered, mode = moment(r["entry_date"]), num(r["Payment_mode"])
    cancelled = num(r["receipt_status"]) == 2
    dated = day(r["instrument_date"])
    notes = [CARD.get(mode, ""), f"Instrument date {dated:%d-%m-%Y}" if dated and mode else "",
             "" if cancelled else text(r.get("remarks"))]
    o = FeeReceipt(
        receipt_no=number, basic_fee=parts[0], sgst=parts[1], cgst=parts[2], igst=parts[3],
        amount=amount, payment_mode=MODE.get(mode, "ONLINE"),
        instrument_ref=line(r["instrument_ref_no"], 80), bank=line(r["Bank_name"], 120),
        received_date=day(r["receipt_date"]) or (entered.date() if entered else date(2000, 1, 1)),
        notes=". ".join(filter(None, notes)),
        status=FeeReceipt.Status.CANCELLED if cancelled else FeeReceipt.Status.ACTIVE,
        cancellation_reason=(text(r.get("remarks")) or "Not recorded") if cancelled else "",
        received_by_id=ctx.user(r["entry_user_id"]), **links)
    o._stamp = entered
    return o


def receipts(ctx, numbers):
    enrol, plan = ctx.map("student_enrollmentdata"), ctx.map("student_installment")
    home = dict(Installment.objects.values_list("id", "enrollment_id"))
    # the penalty table was empty in 2026-12; anything in it is refused loudly
    for r in rows("SELECT pkid, receipt_no, receipt_amount FROM feecollection_penalty"):
        ctx.reject("feecollection_penalty", r["pkid"], "Penalty receipts are not handled",
                   f"{r['receipt_no']}, Rs {r['receipt_amount']}")
    table = "feecollection"
    mine, pairs = ctx.current(table, FeeReceipt, "receipt_no"), []
    for r in rows(f"SELECT * FROM {table} ORDER BY pkid"):
        e = enrol.get(num(r["enroll_id"]))
        if not e:
            ctx.reject(table, r["pkid"], "Enrolment missing or not imported",
                       f"{r['receipt_no']}, enrolment {r['enroll_id']}, Rs {r['receipt_amount']}")
            continue
        i = plan.get(num(r["installment_id"]))
        if i and home[i] != e:
            ctx.warn(table, r["pkid"], "Receipt names an installment of another enrolment; "
                     "kept without installment", text(r["receipt_no"]))
            i = None
        pairs.append((r["pkid"], _receipt(ctx, table, r, numbers, mine, enrollment_id=e,
                                          installment_id=i)))
    ctx.save(table, pairs, stamps="created_on")


def application_receipts(ctx, numbers):
    """Shown as "Application fee" (paid, outside the course fee) under the
    student's first enrolment."""
    table = "appln_feecollection"
    known, student = set(ctx.map(table)), ctx.map("student_master")
    mine = ctx.current(table, FeeReceipt, "receipt_no")
    first = {}
    for e, s in Enrollment.objects.order_by("created_on", "id").values_list("id", "student_id"):
        first.setdefault(s, e)
    pairs, fees = [], []
    for r in rows(f"SELECT * FROM {table} ORDER BY pkid"):
        s = student.get(num(r["student_id"]))
        e = first.get(s)
        if not e:
            ctx.reject(table, r["pkid"],
                       "Student never enrolled" if s else "Student missing or not imported",
                       f"{r['receipt_no']}, student {r['student_id']}, Rs {r['receipt_amount']}")
            continue
        o = _receipt(ctx, table, r, numbers, mine, enrollment_id=e)
        pairs.append((r["pkid"], o))
        if r["pkid"] in known:
            continue
        fee = OtherFee(enrollment_id=e, name=APPLICATION, amount=o.amount,
                       created_by_id=o.received_by_id)
        fee._stamp = o._stamp
        fees.append((o, fee))
    ctx.create(None, fees, stamps="created_on")
    for o, fee in fees:
        o.other_fee = fee
    ctx.save(table, pairs, stamps="created_on", skip=("other_fee_id",))
    for k, o in pairs:
        if ctx.touched.get(table, {}).get(k, set()) & {"amount", "enrollment_id"}:
            OtherFee.objects.filter(receipts=o.pk).update(amount=o.amount,
                                                          enrollment_id=o.enrollment_id)
