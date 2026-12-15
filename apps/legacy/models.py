from django.db import models


class LegacyMap(models.Model):
    """Which row of the old PHP ERP became which row here.

    Lets an import step be re-run (only new and changed rows are written), lets later
    steps find their parents, and tells the clean-up of `dkul_legacy`
    which rows were really imported. Several old rows may point at one
    new row (two spellings of one program)."""

    table = models.CharField(max_length=40)
    legacy_id = models.BigIntegerField()
    model = models.CharField(max_length=60)
    new_id = models.BigIntegerField()
    prints = models.JSONField(
        null=True, blank=True,
        help_text="Field name -> short hash of the value the old ERP gave it at the last "
                  "import. A later import writes only fields whose hash changed, so work "
                  "done here on other fields is kept. Keys starting with @ are marks for "
                  "files and passwords.")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["table", "legacy_id"],
                                    name="uniq_legacy_table_id"),
        ]
        indexes = [models.Index(fields=["model", "new_id"])]

    def __str__(self):
        return f"{self.table}#{self.legacy_id} -> {self.model}#{self.new_id}"
