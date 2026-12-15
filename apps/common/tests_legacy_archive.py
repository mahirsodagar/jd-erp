"""Admin > Legacy Archive. The legacy tables are created in the test
database, with the columns the archive queries use."""

import csv
import io
import tempfile
from datetime import date
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.roles.models import Permission, Role
from apps.roles.seed import seed_permissions

from . import legacy_archive as la

URL = "/api/common/legacy-archive/"
TABLES = {
    "emp_leaves_apply": "pkid, emp_id, leave_type, leave_fdate, leave_tdate, leave_count, "
                        "emp_leave_remarks, manager_mail, applied_on, leave_status",
    "emp_master": "pk_id, emp_id, emp_fristname, emp_familyname",
    "leave_types": "leave_type_id, leave_type_name",
    "report_links": "pkid, report_name, report_link, report_link_status, created_on",
}


@override_settings(LEGACY_CUTOVER_DATE=date(2027, 1, 1),
                   DATABASES={**settings.DATABASES, "legacy": {}})
class LegacyArchiveTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        seed_permissions()
        U = get_user_model()
        cls.admin = U.objects.create_user(username="arch", email="a@x.in", password="x")
        role = Role.objects.create(name="Archive")
        role.permissions.set(Permission.objects.filter(key=la.PERM))
        role.users.add(cls.admin)
        cls.other = U.objects.create_user(username="other", email="o@x.in", password="x")

    def setUp(self):
        p = patch.object(la, "ALIAS", "default")
        p.start()
        self.addCleanup(p.stop)
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        with connection.cursor() as c:
            for name, cols in TABLES.items():
                c.execute(f"CREATE TEMPORARY TABLE {name} ("
                          + ", ".join(f"{x.strip()} " + (
                              "integer" if x.strip() in ("pkid", "pk_id", "leave_status")
                              else "varchar(200)") for x in cols.split(",")) + ")")
            self.addCleanup(self._drop)
            c.execute("INSERT INTO emp_master VALUES (7, 'JD007', 'Asha', 'Rao')")
            c.execute("INSERT INTO leave_types VALUES ('1', 'Casual Leave')")
            for pk, start, st in ((1, "2026-10-01", 1), (2, "2026-10-02", 2),
                                  (3, "2027-02-01", 1)):
                c.execute("INSERT INTO emp_leaves_apply VALUES "
                          "(%s,'7','1',%s,%s,'1','=HYPERLINK(1)','m@x.in',NULL,%s)",
                          [pk, start, start, st])
            for pk in range(1, 8):
                c.execute("INSERT INTO report_links VALUES (%s,%s,'http://x','1',NULL)",
                          [pk, f"R{pk}"])

    def _drop(self):
        with connection.cursor() as c:
            for name in TABLES:
                c.execute(f"DROP TABLE IF EXISTS {name}")

    def _csv(self, key):
        r = self.client.get(f"{URL}{key}/")
        self.assertEqual(r.status_code, 200)
        body = b"".join(r.streaming_content).decode("utf-8-sig")
        return list(csv.reader(io.StringIO(body)))

    def test_only_old_pending_leaves(self):
        rows = self._csv("staff-pending-leaves")
        self.assertEqual([r[0] for r in rows[1:]], ["1"])
        self.assertEqual(rows[1][1:5], ["JD007", "Asha", "Rao", "Casual Leave"])
        self.assertEqual(rows[1][8], "'=HYPERLINK(1)")     # no live formula
        self.assertEqual(len(rows[0]), len(rows[1]))

    def test_paging_returns_every_row_once(self):
        with patch.object(la, "CHUNK", 3):
            rows = self._csv("report-links")
        self.assertEqual([r[0] for r in rows[1:]], [str(i) for i in range(1, 8)])

    def test_list_counts_and_unreadable_table(self):
        d = self.client.get(URL).json()
        rows = {m["key"]: m["rows"] for m in d["modules"]}
        self.assertTrue(d["configured"])
        self.assertEqual(rows["staff-pending-leaves"], 1)
        self.assertEqual(rows["report-links"], 7)

    def test_lists_of_the_import(self):
        with tempfile.TemporaryDirectory() as d, override_settings(LEGACY_LEFT_OUT_DIR=d):
            self.assertEqual(self.client.get(f"{URL}left-feecollection/").status_code, 404)
            (Path(d) / "feecollection.csv").write_text("Why,Receipt\nx,1\n")
            (Path(d) / "index.json").write_text(
                '{"lists": [{"key": "feecollection", "label": "Fee receipts", '
                '"description": "x: 1", "rows": 1}]}')
            first = self.client.get(URL).json()["modules"][0]
            self.assertEqual((first["key"], first["label"], first["rows"]),
                             ("left-feecollection", "Fee receipts", 1))
            r = self.client.get(f"{URL}left-feecollection/")
            self.assertEqual(b"".join(r.streaming_content), b"Why,Receipt\nx,1\n")
            self.assertEqual(self.client.get(f"{URL}left-index/").status_code, 404)
            self.client.force_authenticate(self.other)
            self.assertEqual(self.client.get(f"{URL}left-feecollection/").status_code, 403)

    def test_permission_and_unknown_key(self):
        self.assertEqual(self.client.get(f"{URL}users/").status_code, 404)
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get(URL).status_code, 403)
        self.assertEqual(self.client.get(f"{URL}report-links/").status_code, 403)

    def test_headers_match_columns_and_no_secrets(self):
        for m in la.MODULES:
            self.assertEqual(len(m.select.split(",")), len(m.headers), m.key)
            self.assertTrue(m.select.startswith(m.pk + ","), m.key)
            self.assertNotRegex(m.select.lower(), r"password|mailbody")

    def test_phone_numbers_are_kept(self):
        self.assertEqual(la.cell("+91 98765 43210"), "+91 98765 43210")
        self.assertEqual(la.cell("+cmd|x"), "'+cmd|x")


class LegacyArchiveNotConfiguredTests(TestCase):
    def test_page_says_so(self):
        u = get_user_model().objects.create_superuser(
            username="root", email="r@x.in", password="x")
        c = APIClient()
        c.force_authenticate(u)
        with patch.object(la, "ALIAS", "no-such-db"):
            self.assertEqual(c.get(URL).json(), {"configured": False, "modules": []})
            self.assertEqual(c.get(f"{URL}report-links/").status_code, 404)


class LegacyCoursewareFilesTests(TestCase):
    """Imported courseware the portal has no viewer for."""

    def setUp(self):
        from django.core.files.base import ContentFile

        from apps.courseware.models import CoursewareAttachment, CoursewareTopic
        from apps.legacy.models import LegacyMap
        from apps.master.models import (
            AcademicYear, Batch, Campus, Institute, Program, Subject,
        )

        seed_permissions()
        U = get_user_model()
        self.user = U.objects.create_user(username="arch", email="a@x.in", password="x")
        role = Role.objects.create(name="Archive")
        role.permissions.set(Permission.objects.filter(key=la.PERM))
        role.users.add(self.user)
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        o = override_settings(MEDIA_ROOT=tmp.name, MEDIA_ACCEL_PREFIX="")
        o.enable()
        self.addCleanup(o.disable)
        inst = Institute.objects.create(name="JDIFT", code="JDIFT")
        program = Program.objects.create(name="P", code="P", institute=inst)
        batch = Batch.objects.create(
            name="Batch A", program=program, campus=Campus.objects.create(name="Goa", code="GOA"),
            academic_year=AcademicYear.objects.create(
                code="25-26", full_name="2025-2026", start_date=date(2025, 6, 1),
                end_date=date(2026, 5, 31)))
        topic = CoursewareTopic.objects.create(
            name="Week 1", batch=batch,
            subject=Subject.objects.create(name="Draping", code="D1", program=program))
        for n, (name, imported) in enumerate((
                ("1.pptx", True), ("2.pdf", True), ("3.docx", False), ("4.dwg", True))):
            a = CoursewareAttachment.objects.create(
                topic=topic, name=f"Notes {n}", file=ContentFile(b"data" * (n + 1), name=name))
            if imported:
                LegacyMap.objects.create(table="courseware_attachment", legacy_id=n,
                                         model="courseware.CoursewareAttachment", new_id=a.pk)
        self.gone = CoursewareAttachment.objects.get(name="Notes 3")

    def test_list_and_download(self):
        self.gone.file.storage.delete(self.gone.file.name)
        rows = self.client.get(f"{URL}courseware-files/").json()
        self.assertEqual([(r["name"], r["type"], r["size"]) for r in rows],
                         [("Notes 3", "DWG", None), ("Notes 0", "PPTX", 4)])
        self.assertIsNone(rows[0]["url"])
        self.assertEqual((rows[1]["subject"], rows[1]["batch"], rows[1]["campus"]),
                         ("Draping", "Batch A", "Goa"))
        r = APIClient().get(rows[1]["url"])              # the link needs no login
        self.assertEqual(b"".join(r.streaming_content), b"data")
        self.assertEqual(r["Content-Disposition"], 'attachment; filename="Notes_0.pptx"')

    def test_needs_the_archive_key(self):
        other = get_user_model().objects.create_user(username="o", email="o@x.in", password="x")
        self.client.force_authenticate(other)
        self.assertEqual(self.client.get(f"{URL}courseware-files/").status_code, 403)
