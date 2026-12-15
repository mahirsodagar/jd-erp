from collections import Counter

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.legacy import left_out
from apps.legacy.importer import STEPS, base, sync

from .legacy_import import FILES


class Command(BaseCommand):
    help = ("Account for every row of the old ERP and write readable lists of what was not "
            "imported (Admin > Legacy Archive). Stop the ERP first: it repeats the import as a "
            "trial and undoes it. What it prints holds no names.")

    def add_arguments(self, parser):
        parser.add_argument("--files", default=FILES, help="Legacy uploads folder.")

    def handle(self, *args, files, **opts):
        if base.ALIAS not in settings.DATABASES:
            raise CommandError("LEGACY_DATABASE_URL is not set in .env.")
        say = self._say
        ctx = base.Context(dry_run=True, log=lambda m: None, files_root=files, compare=True)
        with transaction.atomic():
            sync.run(ctx)
            before = left_out.before_trial()
            for name, step in STEPS.items():
                if name != "files":
                    say(f"checking {name} ...")
                    step(ctx)
            check = left_out.Check(ctx, before)
            transaction.set_rollback(True)
        others = check.other_tables()
        say("checking files ...")
        lost_files, good_files = left_out.check_files(files)
        say("writing the lists ...")
        index = left_out.write_all(check, others, lost_files)

        say(f"\n{'Old table':26}{'Rows':>10}{'Imported':>10}{'Joined':>8}{'Not imp.':>10}")
        for table, total, done, part, reasons in check.lines:
            say(f"{table:26}{total:>10,}{done:>10,}{part:>8,}{sum(reasons.values()):>10,}")
            for why, n in reasons.most_common():
                say(f"      {n:>8,}  {why}")
        say("\nOther old tables")
        for table, n, note in others:
            say(f"{table:26}{n:>10,}  {note}")
        say(f"\nFiles in place: {good_files:,}")
        for why, n in Counter(f[3] for f in lost_files).most_common():
            say(f"      {n:>8,}  {why}")
            if why.startswith("PROBLEM"):
                check.bad["files with a problem"] += n

        say("\nRecords here that are no longer as they were imported (edited here since?)")
        fields = Counter((t, f) for t, _, names in ctx.differs for f in names)
        for (table, field), n in sorted(fields.items()):
            say(f"{table:26}{n:>10,}  {field}")
        if not fields:
            say("      none")
        again = {k: n for k, n in ctx.stats.items()
                 if n and k.endswith((": created", ": updated", "still here", "fingerprint"))}
        say("What another import would add or change now")
        for k, n in sorted(again.items()):
            say(f"      {n:>8,}  {k}")
        if not again:
            say("      nothing")

        say(f"\n{len(index)} lists for Admin > Legacy Archive: {settings.LEGACY_LEFT_OUT_DIR}")
        for what, n in check.bad.items():
            say(f"TO LOOK AT: {n:,} {what}")
        say("RESULT: " + ("some rows or files need a look, see above" if check.bad else
                          "every old row is imported, or listed with the reason"))

    def _say(self, msg):
        self.stdout.write(msg)
        self.stdout.flush()
