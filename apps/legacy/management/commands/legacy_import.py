from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.legacy.importer import STEPS, base, sync

FILES = "/var/www/jd-erp-legacy/uploads"


class Command(BaseCommand):
    help = ("Import the old PHP ERP from the `legacy` database. Stop the ERP first. "
            "Sends no e-mail, SMS or WhatsApp.")

    def add_arguments(self, parser):
        parser.add_argument("step", choices=["all", *STEPS])
        parser.add_argument("--dry-run", action="store_true",
                            help="Do everything, write the report, then undo it.")
        parser.add_argument("--remove-deleted", action="store_true",
                            help="Also remove imported records the old ERP has deleted since. "
                                 "Without it they are only listed.")
        parser.add_argument("--files", default=FILES, help="Legacy uploads folder.")
        parser.add_argument("--report-dir", default=str(Path(settings.BASE_DIR) / "import_reports"))

    def handle(self, *args, step, dry_run, remove_deleted, files, report_dir, **opts):
        if base.ALIAS not in settings.DATABASES:
            raise CommandError("LEGACY_DATABASE_URL is not set in .env.")
        folder = Path(report_dir)
        folder.mkdir(parents=True, exist_ok=True, mode=0o750)
        report = folder / (f"import_{datetime.now():%Y%m%d_%H%M%S}_{step}"
                           f"{'_trial' if dry_run else ''}.csv")
        report.touch(mode=0o640)               # fail now, not after the import
        ctx = base.Context(dry_run=dry_run, log=self._say, files_root=files,
                           remove=remove_deleted)
        names = list(STEPS) if step == "all" else [step]
        try:
            with transaction.atomic():         # database steps: all or nothing
                sync.run(ctx)
                for name in names:
                    if name != "files":
                        self._say(f"{name} ...")
                        STEPS[name](ctx)
                if dry_run:
                    transaction.set_rollback(True)
            if "files" in names:               # copies cannot be rolled back
                self._say("files ...")
                STEPS["files"](ctx)
        finally:
            ctx.write_report(report)
        for key, n in sorted(ctx.stats.items()):
            self._say(f"  {key:45} {n:>8}")
        self._say(f"Rejected: {len(ctx.rejects)}   To check: {len(ctx.warnings)}   "
                  f"Changed since the last import: {len(ctx.updates)}\nReport: {report}")
        self._say("Trial run: nothing was saved." if dry_run else "Saved.")

    def _say(self, msg):
        self.stdout.write(msg)
        self.stdout.flush()
