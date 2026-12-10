"""Copy master data + employees (with logins) from the old Hostinger VPS
to the client VPS, matched by natural keys (codes / names / usernames),
never by primary key, so it loads cleanly into a database that already
has rows and can be re-run (it updates in place).

Carried: Institute, Degree, University, Campus, Program, Semester,
Program year (master.Course), Department, Designation, Permission (only
keys the roles use), Role, User (employee logins only: same username,
password hash, visible_password, campuses, roles) and Employee
(reporting managers re-linked in a second pass).

States and cities are NOT carried: run `seed_states` and
`seed_indian_cities` first. An employee city missing from the seeded
list is created under its state.

Not a management command on purpose: it runs through `manage.py shell`
on stdin, so the old VPS needs no code change.

Export (old VPS, as root):
    cd /var/www/jd-erp
    sudo -u www-data -H env HOME=/tmp HM_MODE=export HM_FILE=/tmp/hm.json \
        venv/bin/python manage.py shell < hostinger_masters.py
    # also writes /tmp/hm.json.files: media paths to tar (relative to media/)

Import (new VPS, as root):
    cd /var/www/jd-erp
    sudo -u www-data -H env HOME=/tmp HM_MODE=import HM_FILE=/tmp/hm.json HM_DRY=1 \
        venv/bin/python manage.py shell < hostinger_masters.py   # dry run, rolls back
    (same without HM_DRY=1 for the real load)

Add HM_ONLY=<label>,<label> to import only some lists, leaving users,
passwords and employees untouched (e.g. after staff changed passwords).
Also carried: LeadSource, LeaveType, NotificationTemplate,
SystemEmailTemplate, EmailLayout (version history is not carried).
"""

import json
import os

from django.apps import apps
from django.conf import settings
from django.db import models, transaction

MODE = os.environ.get("HM_MODE")
PATH = os.environ.get("HM_FILE", "/tmp/hm.json")
DRY = os.environ.get("HM_DRY") == "1"
# Import only these labels (comma-separated), e.g.
# HM_ONLY=master.LeadSource,leaves.LeaveType — leaves users/passwords alone.
ONLY = {s.strip() for s in os.environ.get("HM_ONLY", "").split(",") if s.strip()}

# (model label, natural-key fields) in dependency order.
SPEC = [
    ("master.Institute", ("code",)),
    ("master.Degree", ("code",)),
    ("master.University", ("code",)),
    ("master.Campus", ("code",)),
    ("master.Program", ("code",)),
    ("master.Semester", ("program", "number")),
    ("master.Course", ("code",)),
    ("employees.Department", ("name",)),
    ("roles.Permission", ("key",)),
    ("accounts.User", ("username",)),
    ("roles.Role", ("name",)),           # after User: Role.users M2M
    ("employees.Designation", ("name",)),
    ("employees.Employee", ("emp_code",)),
    ("master.LeadSource", ("slug",)),
    ("leaves.LeaveType", ("code",)),
    ("notifications.NotificationTemplate", ("key",)),
    ("notifications.SystemEmailTemplate", ("trigger_key", "institute")),
    ("notifications.EmailLayout", ("institute",)),
]
# Referenced but not copied: looked up (cities created if missing).
LOOKUP = {"master.State": ("name",), "master.City": ("state", "name")}
KEYS = {**dict(SPEC), **LOOKUP}
SKIP_FIELDS = {"id", "created_at", "updated_at", "last_login"}
SKIP_M2M = {"groups", "user_permissions"}
SELF_FKS = ("reporting_manager_1", "reporting_manager_2",
            "reporting_manager_3", "reporting_manager_4")


def label(m):
    return m._meta.label


def nk(obj):
    """Natural key of obj as a JSON-able list (FKs nested)."""
    out = []
    for f in KEYS[label(type(obj))]:
        v = getattr(obj, f)
        out.append(nk(v) if isinstance(v, models.Model) else v)
    return out


# ---------------------------------------------------------------- export
def export():
    Employee = apps.get_model("employees.Employee")
    User = apps.get_model("accounts.User")
    Role = apps.get_model("roles.Role")
    Permission = apps.get_model("roles.Permission")

    user_ids = set(Employee.objects.exclude(user_account=None)
                   .values_list("user_account_id", flat=True))
    perm_ids = set(Role.permissions.through.objects.values_list(
        "permission_id", flat=True))
    scope = {
        "accounts.User": User.objects.filter(pk__in=user_ids),
        "roles.Permission": Permission.objects.filter(pk__in=perm_ids),
    }
    data, files = {}, set()
    for lbl, _ in SPEC:
        M = apps.get_model(lbl)
        rows = []
        for obj in scope.get(lbl, M.objects.all()).order_by("pk"):
            row = {"_key": nk(obj), "fields": {}, "fk": {}, "m2m": {}}
            for f in M._meta.concrete_fields:
                if f.name in SKIP_FIELDS:
                    continue
                if f.is_relation:
                    v = getattr(obj, f.name)
                    if v is not None and label(f.related_model) == "accounts.User" \
                            and v.pk not in user_ids:
                        v = None                     # non-employee user: drop link
                    row["fk"][f.name] = None if v is None else nk(v)
                elif isinstance(f, models.FileField):
                    v = getattr(obj, f.name)
                    row["fields"][f.name] = v.name or ""
                    if v.name:
                        files.add(v.name)
                else:
                    row["fields"][f.name] = (
                        None if f.value_from_object(obj) is None
                        else f.value_to_string(obj))
            for f in M._meta.many_to_many:
                if f.name in SKIP_M2M:
                    continue
                qs = getattr(obj, f.name).all()
                if label(f.related_model) == "accounts.User":
                    qs = qs.filter(pk__in=user_ids)
                row["m2m"][f.name] = [nk(x) for x in qs]
            rows.append(row)
        data[lbl] = rows
        print(f"{lbl}: {len(rows)}")
    with open(PATH, "w") as fh:
        json.dump(data, fh, indent=1, default=str)
    with open(PATH + ".files", "w") as fh:
        fh.write("\n".join(sorted(files)) + ("\n" if files else ""))
    missing = [p for p in files if not os.path.exists(os.path.join(settings.MEDIA_ROOT, p))]
    print(f"wrote {PATH} and {PATH}.files ({len(files)} media files, {len(missing)} missing on disk)")


# ---------------------------------------------------------------- import
def resolve(lbl, key):
    if key is None:
        return None
    M = apps.get_model(lbl)
    flt = {}
    for fname, v in zip(KEYS[lbl], key):
        f = M._meta.get_field(fname)
        flt[fname] = resolve(label(f.related_model), v) if f.is_relation else v
    obj = M.objects.filter(**flt).first()
    if obj is None and lbl == "master.City" and flt.get("state"):
        obj = M.objects.create(**flt)
        print(f"  created city {key}")
    if obj is None:
        raise RuntimeError(f"{lbl} {key} not found on this server "
                           f"(run seed_states/seed_indian_cities first?)")
    return obj


def to_python(f, raw):
    if raw is None:
        return None
    if isinstance(f, models.FileField):
        return raw or None
    if raw == "" and f.null and not isinstance(f, (models.CharField, models.TextField)):
        return None
    return f.to_python(raw)


def load():
    with open(PATH) as fh:
        data = json.load(fh)
    stats = {}
    with transaction.atomic():
        for lbl, keyfields in SPEC:
            if ONLY and lbl not in ONLY:
                continue
            M = apps.get_model(lbl)
            created = updated = 0
            for row in data.get(lbl, []):
                flt = {}
                for fname, v in zip(keyfields, row["_key"]):
                    f = M._meta.get_field(fname)
                    flt[fname] = resolve(label(f.related_model), v) if f.is_relation else v
                obj = M.objects.filter(**flt).first()
                is_new = obj is None
                if is_new:
                    obj = M(**flt)
                for fname, raw in row["fields"].items():
                    setattr(obj, fname, to_python(M._meta.get_field(fname), raw))
                for fname, key in row["fk"].items():
                    if fname in SELF_FKS:
                        continue                      # second pass
                    f = M._meta.get_field(fname)
                    setattr(obj, fname, resolve(label(f.related_model), key))
                obj.save()
                for fname, keys in row["m2m"].items():
                    f = M._meta.get_field(fname)
                    getattr(obj, fname).set(
                        [resolve(label(f.related_model), k) for k in keys])
                created += is_new
                updated += not is_new
            stats[lbl] = (created, updated)
        # reporting managers, now that every employee exists
        Employee = apps.get_model("employees.Employee")
        skip_mgrs = ONLY and "employees.Employee" not in ONLY
        for row in ([] if skip_mgrs else data.get("employees.Employee", [])):
            emp = Employee.objects.get(emp_code=row["_key"][0])
            for fname in SELF_FKS:
                key = row["fk"].get(fname)
                setattr(emp, fname + "_id",
                        None if key is None else resolve("employees.Employee", key).pk)
            emp.save(update_fields=list(SELF_FKS))
        for lbl, (c, u) in stats.items():
            print(f"{lbl}: {c} created, {u} updated")
        if DRY:
            transaction.set_rollback(True)
            print("DRY RUN: rolled back, nothing saved")
        else:
            print("Saved.")


if MODE == "export":
    export()
elif MODE == "import":
    load()
else:
    print("Set HM_MODE=export or HM_MODE=import")
