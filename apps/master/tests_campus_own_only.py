"""`master.campus.view_own_only` — a RESTRICTIVE key (2026-12-06).

A role holding it sees only the campuses assigned on the user's account
(`User.campuses`) in both campus lists (`/campuses/` and
`/campuses/options/`) and cannot open another campus's record. No
campuses assigned ⇒ empty list. Superusers and the Admin role are never
narrowed.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.permissions import has_perm, role_has
from apps.master.models import Campus, Institute
from apps.relieving.tests_notifications import make_employee
from apps.roles.models import Permission, Role
from apps.roles.seed import RESTRICTIVE_KEYS, seed_admin_role, seed_permissions


class CampusOwnOnlyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        seed_permissions()
        cls.goa = Campus.objects.create(name="Goa", code="GOA")
        cls.blr = Campus.objects.create(name="Bangalore", code="BLR")
        Campus.objects.create(name="Old", code="OLD", is_active=False)

        viewer = Role.objects.create(name="Viewer")
        viewer.permissions.add(Permission.objects.get(key="master.campus.view"))
        own_only = Role.objects.create(name="Own campus only")
        own_only.permissions.add(
            Permission.objects.get(key="master.campus.view"),
            Permission.objects.get(key="master.campus.edit"),
            Permission.objects.get(key="master.campus.view_own_only"),
        )

        User = get_user_model()
        cls.unscoped = User.objects.create_user(
            username="viewer", email="v@example.com", password="x")
        cls.unscoped.roles.add(viewer)
        cls.unscoped.campuses.add(cls.goa)

        cls.scoped = User.objects.create_user(
            username="scoped", email="sc@example.com", password="x")
        cls.scoped.roles.add(own_only)
        cls.scoped.campuses.add(cls.goa)

        cls.scoped_no_campus = User.objects.create_user(
            username="nocampus", email="nc@example.com", password="x")
        cls.scoped_no_campus.roles.add(own_only)

        cls.superuser = User.objects.create_superuser(
            username="root", email="r@example.com", password="x")
        cls.superuser.roles.add(own_only)
        cls.superuser.campuses.add(cls.goa)

    def _client(self, user):
        c = APIClient()
        c.force_authenticate(user)
        return c

    def _codes(self, r):
        self.assertEqual(r.status_code, 200, r.content)
        return sorted(x["code"] for x in r.json())

    def test_key_is_seeded_with_label(self):
        p = Permission.objects.get(key="master.campus.view_own_only")
        self.assertEqual(p.module, "master")
        self.assertEqual(p.label, "View only own campus")

    def test_without_key_assigned_campuses_do_not_narrow(self):
        c = self._client(self.unscoped)
        self.assertEqual(self._codes(c.get(reverse("campus-list-create"))),
                         ["BLR", "GOA", "OLD"])
        self.assertEqual(self._codes(c.get(reverse("campus-options"))),
                         ["BLR", "GOA"])

    def test_key_narrows_both_lists_to_own_campuses(self):
        c = self._client(self.scoped)
        self.assertEqual(self._codes(c.get(reverse("campus-list-create"))),
                         ["GOA"])
        self.assertEqual(self._codes(c.get(reverse("campus-options"))),
                         ["GOA"])

    def test_key_without_campuses_gives_empty_lists(self):
        c = self._client(self.scoped_no_campus)
        self.assertEqual(self._codes(c.get(reverse("campus-list-create"))), [])
        self.assertEqual(self._codes(c.get(reverse("campus-options"))), [])

    def test_other_campus_detail_is_hidden(self):
        c = self._client(self.scoped)
        self.assertEqual(
            c.get(reverse("campus-detail", args=[self.goa.pk])).status_code, 200)
        self.assertEqual(
            c.get(reverse("campus-detail", args=[self.blr.pk])).status_code, 404)
        self.assertEqual(
            c.patch(reverse("campus-detail", args=[self.blr.pk]),
                    {"name": "X"}, format="json").status_code, 404)

    def test_superuser_is_never_narrowed(self):
        c = self._client(self.superuser)
        self.assertEqual(self._codes(c.get(reverse("campus-list-create"))),
                         ["BLR", "GOA", "OLD"])
        self.assertEqual(self._codes(c.get(reverse("campus-options"))),
                         ["BLR", "GOA"])

    def test_admin_role_never_receives_restrictive_keys(self):
        admin = seed_admin_role()
        held = set(admin.permissions.values_list("key", flat=True))
        self.assertIn("master.campus.view", held)
        self.assertFalse(held & RESTRICTIVE_KEYS)


class CampusOwnOnlyDataScopeTests(TestCase):
    """The key also overrides the per-module campus-wide keys, so DATA
    lists (not just campus pickers) narrow to the user's campuses."""

    @classmethod
    def setUpTestData(cls):
        seed_permissions()
        cls.inst = Institute.objects.create(name="JDIFT", code="JDIFT")
        cls.goa = Campus.objects.create(name="Goa", code="GOA")
        cls.blr = Campus.objects.create(name="Bangalore", code="BLR")
        make_employee("E-GOA", institute=cls.inst, campus=cls.goa)
        make_employee("E-BLR", institute=cls.inst, campus=cls.blr)

        def perm(k):
            return Permission.objects.get(key=k)

        wide = Role.objects.create(name="HR all campuses")
        wide.permissions.add(perm("employees.employee.view"),
                             perm("employees.employee.view_all_campuses"),
                             perm("academics.schedule.view_all"),
                             perm("leads.lead.view_all"))
        narrowed = Role.objects.create(name="HR own campus")
        narrowed.permissions.add(perm("employees.employee.view"),
                                 perm("employees.employee.view_all_campuses"),
                                 perm("academics.schedule.view_all"),
                                 perm("leads.lead.view_all"),
                                 perm("master.campus.view_own_only"))

        User = get_user_model()
        cls.wide = User.objects.create_user(
            username="wide", email="w@example.com", password="x")
        cls.wide.roles.add(wide)
        cls.wide.campuses.add(cls.goa)
        cls.narrowed = User.objects.create_user(
            username="narrowed", email="n@example.com", password="x")
        cls.narrowed.roles.add(narrowed)
        cls.narrowed.campuses.add(cls.goa)

    def _client(self, user):
        c = APIClient()
        c.force_authenticate(user)
        return c

    def _emp_codes(self, r):
        self.assertEqual(r.status_code, 200, r.content)
        body = r.json()
        rows = body["results"] if isinstance(body, dict) else body
        return sorted(e["emp_code"] for e in rows)

    def test_role_has_hides_campus_wide_keys_only(self):
        self.assertTrue(role_has(self.wide, "employees.employee.view_all_campuses"))
        self.assertTrue(role_has(self.wide, "academics.schedule.view_all"))
        # Narrowed: campus-wide keys read as NOT held ...
        self.assertFalse(role_has(self.narrowed, "employees.employee.view_all_campuses"))
        self.assertFalse(role_has(self.narrowed, "academics.schedule.view_all"))
        self.assertFalse(has_perm(self.narrowed, "academics.schedule.view_all"))
        # ... but person-scoped and plain keys are untouched.
        self.assertTrue(role_has(self.narrowed, "leads.lead.view_all"))
        self.assertTrue(role_has(self.narrowed, "employees.employee.view"))

    def test_employee_list_narrows_despite_view_all_campuses(self):
        self.assertEqual(
            self._emp_codes(self._client(self.wide).get(reverse("employee-list-create"))),
            ["E-BLR", "E-GOA"])
        self.assertEqual(
            self._emp_codes(self._client(self.narrowed).get(reverse("employee-list-create"))),
            ["E-GOA"])

    def test_me_hides_campus_wide_keys_from_frontend(self):
        keys = set(self._client(self.wide).get(reverse("me")).json()["permissions"])
        self.assertIn("employees.employee.view_all_campuses", keys)
        keys = set(self._client(self.narrowed).get(reverse("me")).json()["permissions"])
        self.assertNotIn("employees.employee.view_all_campuses", keys)
        self.assertNotIn("academics.schedule.view_all", keys)
        self.assertIn("leads.lead.view_all", keys)
        self.assertIn("employees.employee.view", keys)
        self.assertIn("master.campus.view_own_only", keys)


class CampusAccessOverrideTests(CampusOwnOnlyDataScopeTests):
    """`User.campus_access` lets two people on ONE role differ."""

    def _set(self, user, value):
        user.campus_access = value
        user.save(update_fields=["campus_access"])

    def test_own_narrows_one_person_on_a_shared_wide_role(self):
        twin = get_user_model().objects.create_user(
            username="twin", email="t@example.com", password="x",
            campus_access="OWN")
        twin.roles.set(self.wide.roles.all())
        twin.campuses.add(self.goa)
        url = reverse("employee-list-create")
        self.assertEqual(self._emp_codes(self._client(twin).get(url)), ["E-GOA"])
        self.assertEqual(self._emp_codes(self._client(self.wide).get(url)),
                         ["E-BLR", "E-GOA"])
        r = self._client(twin).get(reverse("campus-options"))
        self.assertEqual([c["code"] for c in r.json()], ["GOA"])
        me = self._client(twin).get(reverse("me")).json()
        self.assertNotIn("employees.employee.view_all_campuses", me["permissions"])

    def test_all_lifts_the_role_restriction(self):
        self._set(self.narrowed, "ALL")
        c = self._client(self.narrowed)
        self.assertEqual(self._emp_codes(c.get(reverse("employee-list-create"))),
                         ["E-BLR", "E-GOA"])
        self.assertEqual(len(c.get(reverse("campus-options")).json()), 2)
        self.assertIn("employees.employee.view_all_campuses",
                      c.get(reverse("me")).json()["permissions"])

    def test_all_grants_nothing_the_role_lacks(self):
        self._set(self.narrowed, "ALL")
        self.assertFalse(role_has(self.narrowed, "fees.receipt.view_all"))

    def test_superuser_is_not_narrowed_by_own(self):
        root = get_user_model().objects.create_superuser(
            username="root", email="r@example.com", password="x")
        self._set(root, "OWN")
        r = self._client(root).get(reverse("campus-options"))
        self.assertEqual(len(r.json()), 2)

    def test_changing_it_needs_assign_campuses(self):
        editor = get_user_model().objects.create_user(
            username="editor", email="e@example.com", password="x")
        role = Role.objects.create(name="User editor")
        role.permissions.add(Permission.objects.get(key="accounts.user.edit"),
                             Permission.objects.get(key="accounts.user.add"))
        editor.roles.add(role)
        c = self._client(editor)
        url = f"/api/users/{self.narrowed.pk}/"
        self.assertEqual(
            c.patch(url, {"campus_access": "ALL"}, format="json").status_code, 403)
        new = {"username": "n1", "email": "n1@example.com", "full_name": "N",
               "temporary_password": "Str0ng-pass-91", "campus_access": "ALL"}
        self.assertEqual(c.post("/api/users/", new, format="json").status_code, 403)

        role.permissions.add(
            Permission.objects.get(key="accounts.user.assign_campuses"))
        r = c.patch(url, {"campus_access": "ALL"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["campus_access"], "ALL")
        self.assertEqual(
            c.patch(url, {"campus_access": "X"}, format="json").status_code, 400)
        r = c.post("/api/users/", new, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["campus_access"], "ALL")

    def test_profile_edit_cannot_change_it(self):
        self._client(self.narrowed).patch(
            reverse("me"), {"campus_access": "ALL"}, format="json")
        self.narrowed.refresh_from_db()
        self.assertEqual(self.narrowed.campus_access, "ROLE")
