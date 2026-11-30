"""Unassign leads whose owner is not a counsellor at the lead's campus.

    manage.py release_misassigned_leads --dry-run   # list only
    manage.py release_misassigned_leads             # release them
    manage.py release_misassigned_leads --campus COK

Leads are assigned campus-wise; a lead held by someone outside its
campus's counsellor list (an old cross-campus duplicate, a legacy import,
a counsellor moved or removed in HR) is cleared back to Unassigned and a
note is left on the lead's history. Safe to re-run.
"""

from django.core.management.base import BaseCommand, CommandError

from apps.leads.services import release_misassigned_leads
from apps.master.models import Campus


class Command(BaseCommand):
    help = "Unassign leads whose owner is not a counsellor at the lead's campus."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true",
                            help="Report without changing anything.")
        parser.add_argument("--campus", help="Limit to one campus code.")

    def handle(self, *args, **opts):
        campus = None
        if opts["campus"]:
            try:
                campus = Campus.objects.get(code__iexact=opts["campus"])
            except Campus.DoesNotExist as e:
                raise CommandError(f"No campus with code {opts['campus']!r}.") from e

        leads = release_misassigned_leads(campus=campus, dry_run=opts["dry_run"])
        verb = "Would release" if opts["dry_run"] else "Released"
        for lead in leads:
            self.stdout.write(
                f"  #{lead.id} {lead.name} [{lead.campus.code}] "
                f"held by {lead.assign_to.username if lead.assign_to else '?'}"
            )
        self.stdout.write(self.style.SUCCESS(f"{verb} {len(leads)} lead(s)."))
