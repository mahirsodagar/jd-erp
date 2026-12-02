"""Fire installment-due reminder SMS + e-mail to student + parent.

Each matched installment fires four best-effort legs: student SMS,
parent SMS, student e-mail (`fees.installment_due_student.email`) and
parent e-mail (`fees.installment_due_parent.email`, father's address
else mother's). E-mail wording is editable under Communication → System
Emails.

Usage
-----
    # Default: every window in settings.FEE_DUE_REMINDER_DAYS
    # (7, 3, 1 and 0 days before the due date) in ONE run
    python manage.py notify_installments_due

    # Only some windows (comma-separated or repeated)
    python manage.py notify_installments_due --days 7
    python manage.py notify_installments_due --days 3,1,0
    python manage.py notify_installments_due --days 3 --days 0

    # Dry-run — list affected installments, don't send
    python manage.py notify_installments_due --dry-run

Designed to be run from cron ONCE a day; every configured window is
covered by that single run. Because each window matches a different
due date, an installment gets at most one reminder per day.

The command skips installments that are already fully paid (their
linked receipts' active total covers the installment amount).
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Sum
from django.utils import timezone

from apps.fees.models import FeeReceipt, Installment
from apps.fees.notifications import fire_installment_due_reminder


def _parse_days(raw: list[str] | None) -> list[int]:
    """`["7,3", "0"]` → `[7, 3, 0]`; None → the settings default.
    Duplicates dropped, order kept (largest window first)."""
    if not raw:
        values = list(getattr(settings, "FEE_DUE_REMINDER_DAYS", [7]))
    else:
        values = []
        for chunk in raw:
            for part in str(chunk).split(","):
                part = part.strip()
                if not part:
                    continue
                try:
                    values.append(int(part))
                except ValueError as e:
                    raise CommandError(f"--days: '{part}' is not a whole number") from e
    seen: set[int] = set()
    out: list[int] = []
    for v in values:
        if v < 0:
            raise CommandError(f"--days: {v} is negative; use 0 for the due date itself")
        if v not in seen:
            seen.add(v)
            out.append(v)
    if not out:
        raise CommandError("--days: no windows given")
    return sorted(out, reverse=True)


class Command(BaseCommand):
    help = (
        "Fire SMS + e-mail reminders for installments due in N days. "
        "Default: every window in FEE_DUE_REMINDER_DAYS (7, 3, 1, 0). "
        "Skips already-paid installments. Idempotent within a single day."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--days", action="append", default=None,
            help="Days before the due date (0=today, 1=tomorrow, ...). "
                 "Comma-separated and/or repeated. Default: "
                 "settings.FEE_DUE_REMINDER_DAYS.",
        )
        parser.add_argument(
            "--dry-run", action="store_true",
            help="List matched installments without sending.",
        )

    def handle(self, *args, **opts):
        windows = _parse_days(opts.get("days"))
        dry_run = opts["dry_run"]
        today = timezone.localdate()
        verb = "would-fire" if dry_run else "fired"

        totals = {"considered": 0, "fired": 0, "paid_skip": 0, "no_student": 0}
        for days in windows:
            counts = self._run_window(today + timedelta(days=days), dry_run)
            for k in totals:
                totals[k] += counts[k]
            self.stdout.write(self.style.SUCCESS(
                f"installments_due — days={days} target={today + timedelta(days=days)} "
                f"considered={counts['considered']} {verb}={counts['fired']} "
                f"paid_skip={counts['paid_skip']} no_student={counts['no_student']}"
            ))

        if len(windows) > 1:
            self.stdout.write(self.style.SUCCESS(
                f"installments_due — TOTAL windows={windows} "
                f"considered={totals['considered']} {verb}={totals['fired']} "
                f"paid_skip={totals['paid_skip']} no_student={totals['no_student']}"
            ))

    def _run_window(self, target_date, dry_run: bool) -> dict:
        qs = (
            Installment.objects
            .filter(due_date=target_date)
            .select_related(
                "enrollment", "enrollment__student",
                "enrollment__program",
            )
        )

        considered = fired = paid_skip = no_student = 0
        for inst in qs:
            considered += 1

            # Paid check — sum ACTIVE receipts tied to this installment.
            paid = (
                FeeReceipt.objects
                .filter(installment=inst, status=FeeReceipt.Status.ACTIVE)
                .aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
            )
            if paid >= inst.amount:
                paid_skip += 1
                continue

            student = getattr(inst.enrollment, "student", None)
            if student is None:
                no_student += 1
                continue

            if dry_run:
                self.stdout.write(
                    f"  would-fire #{inst.id} seq={inst.sequence} "
                    f"amt={inst.amount} due={inst.due_date} → "
                    f"{student.student_name} ({student.student_mobile}, "
                    f"{student.student_email or 'no email'})"
                )
            else:
                fire_installment_due_reminder(inst)
            fired += 1

        return {
            "considered": considered, "fired": fired,
            "paid_skip": paid_skip, "no_student": no_student,
        }
