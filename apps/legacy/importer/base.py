"""Shared tools: reading the old database, cleaning values, bookkeeping.

Rows are written with bulk_create / update() on purpose: they fire no
signals, so an import never sends a receipt e-mail / SMS and writes no
audit entries."""

import csv
import hashlib
import re
import unicodedata
from collections import Counter
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from functools import cached_property
from zoneinfo import ZoneInfo

from django.db import connections, models
from django.db.models import Max
from django.utils import timezone

from apps.legacy.models import LegacyMap

ALIAS = "legacy"
IST = ZoneInfo("Asia/Kolkata")        # the ERP itself runs on UTC
BATCH = 500


# --- reading ------------------------------------------------------------
def rows(sql, params=()):
    with connections[ALIAS].cursor() as cur:
        cur.execute(sql, params)
        cols = [c[0] for c in cur.description]
        data = cur.fetchall()
    return [dict(zip(cols, r)) for r in data]


# --- cleaning -----------------------------------------------------------
def text(v, limit=None):
    s = "" if v is None else re.sub(r"[ \t]+", " ", str(v)).strip()
    if s.upper() == "NULL":
        s = ""
    return s[:limit] if limit else s


def line(v, limit=None):
    return text(re.sub(r"\s+", " ", text(v)), limit)


def norm(v):
    """Key for comparing names: letters and digits only."""
    return re.sub(r"[^a-z0-9]+", "", text(v).lower())


def num(v):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return 0


def money(v):
    try:
        n = Decimal(str(v).strip() or "0").quantize(Decimal("0.01"))
        return n if n.is_finite() else Decimal("0.00")      # "NaN", saved by the old pages
    except (InvalidOperation, AttributeError):
        return Decimal("0.00")


def day(v):
    """A plausible date or None (the old tables hold 0000-00-00)."""
    if isinstance(v, datetime):
        v = v.date()
    elif not isinstance(v, date):
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})", text(v))
        try:
            v = date(*map(int, m.groups())) if m else None
        except ValueError:
            v = None
    return v if v and 1900 <= v.year <= 2100 else None


def moment(v):
    """Aware datetime or None. The old server wrote local (IST) time."""
    if isinstance(v, datetime):
        d = v
    else:
        base = day(v)
        if base is None:
            return None
        m = re.search(r"(\d{2}):(\d{2}):(\d{2})", text(v))
        try:
            d = datetime.combine(base, time(*map(int, m.groups())) if m else time())
        except ValueError:
            d = datetime.combine(base, time())
    if d.year < 2000:
        return None
    return d if timezone.is_aware(d) else timezone.make_aware(d, IST)


def phone(v):
    """+91XXXXXXXXXX for an Indian mobile, +digits otherwise, '' if hopeless."""
    d = re.sub(r"\D", "", text(v)).lstrip("0")
    if len(d) == 10:
        return "+91" + d
    return "+" + d if 8 <= len(d) <= 14 else ""


def email(v):
    s = re.sub(r"\s+", "", text(v)).lower()
    return s if re.fullmatch(r"[^@,;]+@[^@,;]+\.[^@,;.]+", s) and len(s) <= 254 else ""


_BLOOD = re.compile(r"^(A1B|A2B|AB|A1|A2|A|B|O|0)(.*)$")


def blood(v):
    s = re.sub(r"[\s.]+", "", text(v).upper())
    m = _BLOOD.match(s)
    if not m:
        return ""
    group = {"0": "O", "A1": "A", "A2": "A", "A1B": "AB", "A2B": "AB"}.get(m[1], m[1])
    rest = m[2]
    if "NEG" in rest or rest.startswith("-"):
        # "O-POSITIVE" uses the dash as a separator
        return group + ("+" if "POS" in rest else "-")
    if "+" in rest or "POS" in rest:
        return group + "+"
    return ""                       # group without Rh factor: do not guess


def ci(v):
    """MySQL's idea of equal text: no case, accents or trailing spaces."""
    s = unicodedata.normalize("NFKD", str(v))
    return "".join(c for c in s if not unicodedata.combining(c)).casefold().rstrip()


class Unique:
    """Hands out values for a unique column."""

    def __init__(self, taken=()):
        self.taken = {ci(t) for t in taken if t}

    def take(self, wanted, suffix, limit, mine=None):
        """`mine`: the value this record already has; it may keep it."""
        value, n = wanted[:limit].strip(), 0
        while not value or (ci(value) in self.taken and value != mine):
            n += 1
            tail = f"-{suffix}" + (f"-{n}" if n > 1 else "")
            value = (wanted[:limit - len(tail)].strip() + tail).strip("-")
        self.taken.add(ci(value))
        return value


def prints(obj, skip=()):
    """Field -> short hash of its value, see LegacyMap.prints."""
    out = {}
    for f in obj._meta.concrete_fields:
        # files are copied by their own step
        if f.primary_key or f.attname in skip or isinstance(f, models.FileField) \
                or getattr(f, "auto_now", False) or getattr(f, "auto_now_add", False):
            continue
        v = getattr(obj, f.attname)
        if v is not None and not f.is_relation:
            v = f.to_python(v)
        if isinstance(v, Decimal):
            v = v.quantize(Decimal(1).scaleb(-f.decimal_places))
        elif isinstance(v, datetime):
            v = v.astimezone(ZoneInfo("UTC")).isoformat()
        out[f.attname] = short_hash(repr(str(v) if v is not None else None))
    return out


def short_hash(value):
    return hashlib.blake2b(value.encode(), digest_size=5).hexdigest()


def fingerprinted(mark):
    """"@..." keys are marks for files and passwords, not fields."""
    return any(not k.startswith("@") for k in mark.prints or ())


# --- one run ------------------------------------------------------------
class Context:
    def __init__(self, *, dry_run=False, log=print, files_root=None, remove=False, compare=False):
        self.compare = compare     # also check every imported record field by field
        self.remove, self.started = remove, timezone.now()
        self.dry_run, self.log, self.files_root = dry_run, log, files_root
        self.rejects, self.warnings, self.updates = [], [], []
        self.left_out = []         # (table, legacy id, reason): not wanted here
        self.merged = {}           # table -> {legacy id: id of the row it went into}
        self.differs = []          # (table, legacy id, [fields]), only with `compare`
        self.stats = Counter()
        self._maps = {}
        self.touched = {}          # table -> {legacy id: set of changed fields}

    # -- bookkeeping
    def reject(self, table, legacy_id, reason, detail=""):
        if legacy_id in self.map(table):
            self.warn(table, legacy_id, f"Imported earlier; now {reason[:1].lower()}{reason[1:]}. "
                      "Kept as it was", detail)
            return
        self.rejects.append(("REJECTED", table, legacy_id, reason, detail))
        self.stats[f"{table}: rejected"] += 1

    def leave_out(self, table, legacy_id, reason):
        """Not brought over on purpose. Kept apart from the rejects, which
        are broken rows; `legacy_left_out` lists both."""
        self.left_out.append((table, legacy_id, reason))
        self.stats[f"{table} left out: {reason}"] += 1

    def warn(self, table, legacy_id, reason, detail=""):
        self.warnings.append(("CHECK", table, legacy_id, reason, detail))

    def map(self, table):
        if table not in self._maps:
            self._maps[table] = dict(LegacyMap.objects.filter(table=table)
                                     .values_list("legacy_id", "new_id"))
        return self._maps[table]

    def current(self, table, model, field):
        """legacy id -> value the imported record has now"""
        manager = getattr(model, "all_objects", model._default_manager)
        have = dict(manager.values_list("pk", field))
        return {k: have.get(pk) for k, pk in self.map(table).items()}

    def marks(self, table, key):
        """legacy id -> what set_marks() stored under "@key" """
        return {k: p["@" + key] for k, p in LegacyMap.objects.filter(
            table=table, prints__isnull=False).values_list("legacy_id", "prints")
            if "@" + key in p}

    def set_marks(self, table, key, values):
        todo = [m for m in LegacyMap.objects.filter(table=table) if m.legacy_id in values]
        for m in todo:
            m.prints = {**(m.prints or {}), "@" + key: values[m.legacy_id]}
        LegacyMap.objects.bulk_update(todo, ["prints"], batch_size=BATCH)

    def link(self, table, pairs, prints_of=None):
        """pairs: (legacy id, saved object)"""
        known = self.map(table)
        new = [LegacyMap(table=table, legacy_id=k, model=o._meta.label, new_id=o.pk,
                         prints=prints_of(o) if prints_of else None)
               for k, o in pairs if k not in known]
        LegacyMap.objects.bulk_create(new, batch_size=BATCH)
        known.update((m.legacy_id, m.new_id) for m in new)

    def save(self, table, pairs, *, stamps=None, skip=()):
        """Writes what differs from the last import: new rows are created,
        known rows get the fields that changed in the old ERP. `pairs`
        holds every old row, built the same way each time."""
        known = self.map(table)
        skip = {*skip, stamps}
        self._update(table, [(k, o) for k, o in pairs if k in known], skip)
        self.create(table, [(k, o) for k, o in pairs if k not in known], stamps=stamps, skip=skip)

    def _update(self, table, pairs, skip):
        if not pairs:
            return
        model = type(pairs[0][1])
        manager = getattr(model, "all_objects", model._default_manager)
        known, touched = self.map(table), self.touched.setdefault(table, {})
        before = {m.legacy_id: m for m in LegacyMap.objects.filter(table=table)}
        self._shorten(table, model, pairs)
        warned = len(self.warnings)
        # imported before fingerprints existed: compare with the record itself
        bare = {known[k] for k, _ in pairs if self.compare or not fingerprinted(before[k])}
        here = {o.pk: o for o in manager.all() if o.pk in bare} if bare else {}
        same, marks, work = set(), [], []
        for k, o in pairs:
            o.pk, mark, now = known[k], before[k], prints(o, skip)
            first = not fingerprinted(mark)
            if self.compare:
                was = prints(here[o.pk], skip)
                diff = [f for f in now if now[f] != was[f]]
                if diff:
                    self.differs.append((table, k, diff))
            if first:
                was = prints(here[o.pk], skip)
                diff = [f for f in now if now[f] != was[f]]
                if diff:
                    self.warnings.append(("CHECK", table, k, "Differs from the old ERP; left as "
                                          "it is here", ", ".join(diff)))
                self.stats[f"{model._meta.verbose_name}: first fingerprint"] += 1
                changed = []
            else:
                # a field added to the model later is no change
                changed = [f for f in now if mark.prints.get(f, now[f]) != now[f]]
            if changed:
                work.append((o, changed))
                touched[k] = set(changed)
                self.updates.append(("UPDATED", table, k, "Changed in the old ERP",
                                     ", ".join(changed)))
            else:
                same.add(k)
            if first or changed or now.keys() - mark.prints.keys():
                kept = {f: v for f, v in (mark.prints or {}).items() if f.startswith("@")}
                mark.prints = {**now, **kept}
                marks.append(mark)
        if table == "student_installment":
            # (enrolment, sequence) is unique and renumbering swaps them
            moved = [o.pk for o, f in work if "sequence" in f or "enrollment_id" in f]
            manager.filter(pk__in=moved).update(sequence=models.F("sequence") + 10000)
            for o, changed in work:
                if o.pk in moved and "sequence" not in changed:
                    changed.append("sequence")
        for o, changed in work:
            manager.filter(pk=o.pk).update(**{f: getattr(o, f) for f in changed})
        LegacyMap.objects.bulk_update(marks, ["prints"], batch_size=BATCH)
        if work:
            self.stats[f"{model._meta.verbose_name}: updated"] += len(work)
        # reported when the row was first imported
        self.warnings[:warned] = [w for w in self.warnings[:warned]
                                  if w[1] != table or w[2] not in same]

    def create(self, table, pairs, *, stamps=None, skip=None):
        """bulk_create + link. `stamps` names a field that auto_now_add
        overwrote; its wanted value is read from obj._stamp."""
        objs = [o for _, o in pairs]
        if not objs:
            return
        model = type(objs[0])
        manager = getattr(model, "all_objects", model._default_manager)
        # MySQL does not hand back the ids of a bulk insert, so they are
        # set here. Safe because the ERP is stopped while this runs.
        last = manager.aggregate(m=Max("pk"))["m"] or 0
        for n, o in enumerate(objs, last + 1):
            o.pk = n
        self._shorten(table, model, pairs)
        manager.bulk_create(objs, batch_size=BATCH)
        if stamps:
            old = [o for o in objs if getattr(o, "_stamp", None)]
            for o in old:
                setattr(o, stamps, o._stamp)
            manager.bulk_update(old, [stamps], batch_size=BATCH)
        if table:
            self.link(table, pairs, skip is not None and (lambda o: prints(o, skip)))
        self.stats[f"{model._meta.verbose_name}: created"] += len(objs)

    def _shorten(self, table, model, pairs):
        """MySQL refuses text longer than its column and would stop the
        whole import; cut it and say so instead."""
        limits = [(f.attname, f.max_length) for f in model._meta.concrete_fields
                  if f.max_length and not f.is_relation]
        for legacy_id, o in pairs:
            for name, limit in limits:
                value = getattr(o, name)
                if isinstance(value, str) and len(value) > limit:
                    setattr(o, name, value[:limit])
                    self.warn(table or model._meta.label, legacy_id,
                              f"{name} cut to {limit} characters", value)

    def write_report(self, path):
        with open(path, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["Result", "Legacy table", "Legacy ID", "Reason", "Detail"])
            w.writerows(self.rejects + self.warnings + self.updates)

    # -- lookups used by several steps
    @cached_property
    def places(self):
        return Places(self)

    def user(self, legacy_user_id):
        return self.map("users").get(num(legacy_user_id))

    @cached_property
    def employee_of_user(self):
        """old users.user_id -> Employee pk. The old timetable, batches and
        reports store the user id, not the employee id."""
        emps = self.map("emp_master")
        return {**self.map("users_employee"),
                **{r["user_id"]: emps[num(r["emp_pkid"])]
                   for r in rows("SELECT user_id, emp_pkid FROM users")
                   if num(r["emp_pkid"]) in emps}}

    def semester(self, program_id, number):
        """Semester N of a program, created when the program lacks it."""
        from apps.master.models import Semester
        cache = self.__dict__.setdefault("_sems", {})
        if not cache:
            cache.update(((p, n), i) for p, n, i in
                         Semester.objects.values_list("program_id", "number", "id"))
            cache.setdefault(None, None)
        key = (program_id, number)
        if key not in cache:
            name = f"Semester {number}"
            if Semester.objects.filter(program_id=program_id, name=name).exists():
                name = f"Semester {number} (old ERP)"
            cache[key] = Semester.objects.create(
                program_id=program_id, number=number, name=name).pk
            self.stats["semester: created"] += 1
        return cache[key]


class Places:
    """Old state / city ids -> new State / City."""

    ALIASES = {"orissa": "odisha", "pondicherry": "puducherry", "uttaranchal": "uttarakhand",
               "newdelhi": "delhi", "jammukashmir": "jammuandkashmir",
               "andamannicobarislands": "andamanandnicobarislands",
               "dadraandnagarhaveli": "dadraandnagarhavelianddamananddiu",
               "damananddiu": "dadraandnagarhavelianddamananddiu"}

    def __init__(self, ctx):
        from apps.master.models import City, State
        self.ctx = ctx
        states = {norm(n): i for i, n in State.objects.values_list("id", "name")}
        self.states = {}
        for r in rows("SELECT state_id, state_name FROM state_master"):
            k = norm(r["state_name"])
            self.states[r["state_id"]] = states.get(k) or states.get(self.ALIASES.get(k))
        self.old_cities = {r["city_id"]: (line(r["city_name"], 80).title(),
                                          self.states.get(r["state_id"]))
                           for r in rows("SELECT city_id, city_name, state_id FROM city_master")}
        self.cities = {(s, norm(n)): i for i, n, s in
                       City.objects.values_list("id", "name", "state_id")}

    def find(self, state_id, city_id):
        """(state pk, city pk), each None when unknown."""
        from apps.master.models import City
        name, city_state = self.old_cities.get(num(city_id), ("", None))
        state = city_state or self.states.get(num(state_id))
        if not state or not norm(name):
            return state, None
        key = (state, norm(name))
        if key not in self.cities:
            self.cities[key] = City.objects.create(name=name, state_id=state).pk
            self.ctx.stats["city: created"] += 1
        return state, self.cities[key]


def increasing(when, previous):
    """`when`, moved just after `previous` if needed, so that ordering by
    created_on gives the old id order even where the old date is missing."""
    when = when or previous or timezone.make_aware(datetime(2020, 1, 1), IST)
    return previous + timedelta(seconds=1) if previous and when <= previous else when
