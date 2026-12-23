"""Alumni > Old Alumni: search of the old ERP's old_data_dump. The table is
created in the test database with the columns the queries use."""

from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.roles.models import Permission, Role
from apps.roles.seed import seed_permissions

from . import legacy_alumni as la
from . import legacy_archive

URL = "/api/common/old-alumni/"
COLS = [c for c, _ in la.PROFILE + la.RECORD if c != "pkid"]
COLS = list(dict.fromkeys(COLS))   # Program/Batch appear twice


@override_settings(DATABASES={**settings.DATABASES, "legacy": {}})
class OldAlumniTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        seed_permissions()
        U = get_user_model()
        cls.user = U.objects.create_user(username="alu", email="a@x.in", password="x")
        role = Role.objects.create(name="Old alumni")
        role.permissions.set(Permission.objects.filter(key=la.PERM))
        role.users.add(cls.user)
        cls.other = U.objects.create_user(username="other", email="o@x.in", password="x")

    def setUp(self):
        p = patch.object(legacy_archive, "ALIAS", "default")
        p.start()
        self.addCleanup(p.stop)
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        with connection.cursor() as c:
            c.execute("CREATE TEMPORARY TABLE old_data_dump (pkid integer, "
                      + ", ".join(f"{x} varchar(200)" for x in COLS) + ")")
            self.addCleanup(self._drop)
            rows = (
                (1, "JD100", "Asha Rao", "9876500001", "Fashion", "B1", "Pattern", "80"),
                (2, "JD100", "Asha Rao", "9876500001", "Fashion", "B1", "Draping", "75"),
                (3, "JD200", "Ravi 100% Kumar", "9876500002", "Interior", "B2", "CAD", "60"),
                (4, "", "Asha Blank", "", "", "", "", ""),
            )
            for pk, card, name, mob, prog, batch, subj, marks in rows:
                c.execute(
                    "INSERT INTO old_data_dump (pkid, StudentIdCardNo, StudentName, "
                    "StudentMobileNumber, Program, Batch, SubjectName, MarksObtained) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                    [pk, card, name, mob, prog, batch, subj, marks],
                )

    def _drop(self):
        with connection.cursor() as c:
            c.execute("DROP TABLE IF EXISTS old_data_dump")

    def test_search_groups_by_card(self):
        d = self.client.get(URL, {"q": "asha"}).json()
        self.assertTrue(d["configured"])
        self.assertEqual([(r["id_card_no"], r["rows"]) for r in d["results"]],
                         [("JD100", 2)])

    def test_search_by_card_and_mobile_and_wildcards(self):
        get = lambda q: [r["id_card_no"] for r in self.client.get(URL, {"q": q}).json()["results"]]
        self.assertEqual(get("jd2"), ["JD200"])
        self.assertEqual(get("500001"), ["JD100"])
        self.assertEqual(get("100%"), ["JD200"])     # % is literal, not a wildcard
        self.assertEqual(get("a"), [])                # too short

    def test_record(self):
        d = self.client.get(f"{URL}record/", {"card": "JD100"}).json()
        self.assertEqual(d["profile"]["name"], "Asha Rao")
        self.assertEqual([(r["id"], r["subject"], r["marks_obtained"]) for r in d["records"]],
                         [(1, "Pattern", "80"), (2, "Draping", "75")])
        self.assertEqual(self.client.get(f"{URL}record/", {"card": "NOPE"}).status_code, 404)

    def test_permission(self):
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get(URL, {"q": "asha"}).status_code, 403)
        self.assertEqual(self.client.get(f"{URL}record/", {"card": "JD100"}).status_code, 403)
