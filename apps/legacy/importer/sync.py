"""Before a repeated import: what was deleted, there or here."""

from collections import Counter

from django.apps import apps
from django.contrib.admin.utils import NestedObjects

from apps.accounts.models import User
from apps.admissions.models import Student
from apps.fees.models import FeeReceipt, OtherFee
from apps.legacy.models import LegacyMap

from .base import rows

#: Tables kept in step with the old ERP, parents first. Years, campuses,
#: programs and staff are only ever added to: their truth is here.
TABLES = (("batch_master", "batch_id"), ("subject_master", "subject_id"), ("fee_master", "fee_id"),
          ("student_master", "pk_id"), ("extradata", "pkid"), ("pg_extardata", "pkid"),
          ("student_remarks", "pkid"), ("student_enrollmentdata", "enrollment_id"),
          ("student_installment", "installment_id"), ("student_concession", "pk_id"),
          ("feecollection", "pkid"), ("appln_feecollection", "pkid"), ("timetable_pub", "pk_id"),
          ("marksentry", "pkid"), ("assignment_master", "assignment_id"),
          ("assignment_studentmarks", "pk_id"), ("courseware_master", "ctopic_id"),
          ("courseware_attachment", "pk_id"), ("courseware_mapping", "pk_id"),
          ("test_master", "test_id"), ("test_questions", "qns_id"), ("test_mapping", "pk_id"),
          ("student_test_response", "pk_id"), ("leads", "pkid"), ("leads_utm", "pkid"),
          ("lead_followup", "pkid"), ("lead_activity", "pkid"),
          ("instur_program_sem_sub", "pk_id"), ("emp_leaves_apply", "pkid"),
          ("student_leaves", "pk_id"), ("emp_relieving", "pkid"), ("task_master", "pkid"),
          ("faculty_daily_report", "pkid"), ("admin_daily_report", "pkid"),
          ("awards_portfolio", "pkid"))
#: Our own names for a second record made from one old row.
READ_FROM = {"leads_utm": "leads"}


def run(ctx):
    gone_here(ctx)
    for table, pk in reversed(TABLES):                    # children first
        gone_there(ctx, table, pk, ctx.remove)


def gone_here(ctx):
    """Deleted here by somebody: forgotten, so it is imported again."""
    for label in LegacyMap.objects.order_by().values_list("model", flat=True).distinct():
        model = apps.get_model(label)
        have = set(getattr(model, "all_objects", model._default_manager)
                   .values_list("pk", flat=True))
        stale = [m for m in LegacyMap.objects.filter(model=label) if m.new_id not in have]
        for m in stale:
            ctx.warn(m.table, m.legacy_id, "Was deleted here; imported again")
        LegacyMap.objects.filter(pk__in=[m.pk for m in stale]).delete()


def gone_there(ctx, table, pk, remove):
    old = {r["id"] for r in rows(f"SELECT {pk} AS id FROM {READ_FROM.get(table, table)}")}
    maps = {m.legacy_id: m for m in LegacyMap.objects.filter(table=table)
            if m.legacy_id not in old}
    if maps and not old:
        ctx.warn(table, "", "Old table is empty; nothing removed")
        return
    for k, m in sorted(maps.items()):
        model = apps.get_model(m.model)
        obj = getattr(model, "all_objects", model._default_manager).get(pk=m.new_id)
        others = attached(obj)
        detail = ", ".join(f"{n} {name}" for name, n in others.items())
        if not remove or others:
            ctx.warn(table, k, "Deleted in the old ERP; still here"
                     + (", other records depend on it" if others else ""), detail or str(obj))
            ctx.stats[f"{table}: deleted in the old ERP, still here"] += 1
            continue
        if isinstance(obj, Student):
            User.objects.filter(pk__in=[obj.user_account_id, obj.parent_user_account_id]) \
                .update(is_active=False)
        fee = obj.other_fee_id if isinstance(obj, FeeReceipt) else None
        ctx.updates.append(("REMOVED", table, k, "Deleted in the old ERP", str(obj)))
        obj.delete()
        if fee:
            OtherFee.objects.filter(pk=fee, receipts=None).delete()
        m.delete()
        ctx._maps.pop(table, None)
        ctx.stats[f"{table}: removed"] += 1


def attached(obj):
    """What would be deleted along with it, or blocks the deletion."""
    c = NestedObjects(using=obj._state.db)
    c.collect([obj])
    found = [o for group in c.data.values() for o in group] + list(c.protected)
    return Counter(o._meta.verbose_name for o in found
                   if o != obj and not o._meta.auto_created)
