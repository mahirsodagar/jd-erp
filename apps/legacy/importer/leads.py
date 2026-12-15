"""Leads with their follow-ups, activity log and campaign (UTM) data."""

import re
from collections import Counter, defaultdict
from datetime import timedelta

from django.utils.text import slugify

from apps.leads.models import Lead, LeadFollowup, LeadStatusHistory, LeadUtm, WebsiteValueMap
from apps.leads.services import normalize_phone
from apps.leads.website_webhook import PLACEHOLDERS, normalise
from apps.master.models import Campus, Institute, LeadSource, Program

from .base import Unique, day, email, line, moment, norm, num, phone, rows, text

ST, OUT = Lead.Status, LeadFollowup.Outcome

#: 5 = "Application Sent" on the old page
STATUS = {"2": ST.INACTIVE, "3": ST.APPLICATION_SUBMITTED, "4": ST.ENROLLED, "5": ST.INTERESTED}

#: old source id -> slug of the same source here; the others are created
SOURCES = {5: "jdi-website", 7: "chatbot", 10: "radio", 11: "direct-phone-call", 12: "landline",
           13: "direct-walkin", 14: "student-reference", 15: "ex-student", 16: "jdsd-website",
           18: "consultants", 19: "faculty-staff-reference", 20: "other-centre-reference",
           22: "other", 24: "whatsapp", 25: "jdi-brochure-download", 27: "jdsd-brochure-download",
           28: "all-course-landing-page", 29: "workshop", 31: "nealesh-sir-reference",
           32: "leaflet-distribution", 34: "summer-camp", 36: "jdi-course-price-reveal"}

#: old feedback id -> call outcome and, where the list here has one, its
#: wording. No entry: says nothing about the student's interest; goes to
#: the notes.
FEEDBACK = {
    1: (OUT.HOT, "Decide and call"), 2: (OUT.WARM, "Student will call back"),
    3: (OUT.NOT_CONNECTED, "switched off"), 4: (OUT.NOT_ANSWERING, "Not answering"),
    5: (OUT.NOT_CONNECTED, "Not reachable"), 6: (OUT.COLD, "wrong number"),
    7: (OUT.COLD, "Not looking for any course"), 8: (OUT.NOT_CONNECTED, "Line busy"),
    9: (OUT.HOT, "Planning to visit the campus"), 10: (OUT.HOT, "Campus visit done"),
    13: (OUT.ENROLLED, None), 14: (OUT.COLD, None), 16: (OUT.COLD, None), 17: (OUT.COLD, None),
    18: (OUT.COLD, None), 19: (OUT.WARM, "Need more time to decide"), 20: (OUT.WARM, None),
    21: (OUT.COLD, None), 22: (OUT.COLD, "feels Fees is high"), 23: (OUT.COLD, "Distance is far"),
    24: (OUT.COLD, None), 25: (OUT.COLD, "Not looking for any course"),
    26: (OUT.COLD, "Looking for Online course"), 27: (OUT.COLD, None), 28: (OUT.WARM, None),
    29: (OUT.COLD, None), 30: (OUT.COLD, "joined somewhere else"),
    32: (OUT.COLD, "Disconnecting calls"), 33: (OUT.COLD, None), 34: (OUT.COLD, None),
    35: (OUT.COLD, "Language Barrier"), 37: (OUT.NOT_CONNECTED, "Temporarily out of service")}

#: The old list shows every lead that names no other campus to Bangalore.
CAMPUS_WORDS = re.compile(r"(bangalore|bengaluru)|(goa|panjim)|(hyderabad|secunderabad)|"
                          r"(cochin|kochi)|(vijayawada)|(mumbai)|(tiruppur|tirupur)")
#: an e-mail seen with more phone numbers than this belongs to no person
SHARED = 5
UNKNOWN_PROGRAM = "OLD-NO-COURSE"


def run(ctx):
    leads(ctx)
    followups(ctx)
    activity(ctx)


def status(r):
    return STATUS.get(text(r["lead_status_id"]), ST.ACTIVE)


def campus_number(value):
    """Old campus id of the first campus named in a free text, or 1."""
    m = CAMPUS_WORDS.search(text(value).lower())
    return m.lastindex if m else 1


# --- course text -> program ---------------------------------------------
LEVELS = (("pgd", r"\b(pg|post ?graduate) ?diploma"), ("adv", r"\badvanced? ?diploma"),
          ("mba", r"\bmba\b"), ("msc", r"\bm ?sc\b"), ("mdes", r"\bm ?des\b"), ("ma", r"\bma\b"),
          ("bba", r"\bbba\b"), ("bsc", r"\bb ?sc\b"), ("bdes", r"\bb ?des\b|\bbva\b|\bbachelors?\b"),
          ("cert", r"\bcertif\w*"), ("dip", r"\bdiploma"))
#: first hit wins, so the special ones come before "interior" and "fashion"
STREAMS = tuple((s, re.compile(p)) for s, p in (
    ("makeup", r"make ?up|beauti|hair"), ("interior styling", r"interior.*styl"),
    ("styling", r"styl"), ("photo", r"photo"), ("uiux", r"\bui ?ux\b|user exp"),
    ("vfx", r"\bvfx\b"), ("animation", r"animation"), ("landscape", r"landscap"),
    ("jewel cad", r"jew.*\bcad\b|\bcad\b.*jew"), ("jewel", r"jewel|jewlry"), ("cad", r"\bcad\b"),
    ("vastu", r"va+stu"), ("furniture", r"furniture"), ("product", r"product"),
    ("set", r"\bset design"), ("film", r"film"), ("motion", r"motion"), ("lingerie", r"lingerie"),
    ("social", r"social media|influencer"), ("merchandising", r"merchandis"),
    ("branding", r"branding"), ("web", r"\bweb\b"), ("architecture", r"architect"),
    ("immersive", r"immersive"), ("business event", r"business.*event|event.*business"),
    ("fashion", r"fashion design.*business"), ("business", r"business"), ("event", r"event"),
    ("visual", r"visual comm"), ("graphic", r"graphic"), ("communication", r"communication"), ("technology", r"technol"),
    ("modular", r"modular"), ("eco", r"eco ?design"), ("interior", r"interior"),
    ("fashion", r"fashion|apparel|garment|textile")))
#: "Fashion Designing Courses" means the diploma, and the old short
#: diplomas are certificate programs here
LEVEL_TRIES = {"": ("dip", "cert", "bdes"), "dip": ("dip", "cert"), "cert": ("cert", "dip")}
_DURATION = re.compile(r"\W*\d+(\.\d+)?\s*(years?|yrs?|months?|weeks?|days?)\s*$", re.I)


def kind(name):
    """("bsc", "interior") for "BSc. in Interior Design - 3 Years"."""
    s = re.sub(r"[^a-z0-9]+", " ", re.sub(r"[.'’]", "", text(name).lower()))
    return (next((k for k, p in LEVELS if re.search(p, s)), ""),
            next((k for k, p in STREAMS if p.search(s)), ""))


class Courses:
    def __init__(self, ctx):
        self.cache, self.by_name, self.by_kind = {}, {}, defaultdict(list)
        programs = {p.pk: p for p in Program.objects.prefetch_related("campuses").order_by("id")
                    if p.code != UNKNOWN_PROGRAM}
        at = {pk: {c.pk for c in p.campuses.all()} for pk, p in programs.items()}
        old = ctx.map("program_master")
        for r in rows("SELECT program_id, program_name FROM program_master ORDER BY program_id"):
            if old.get(r["program_id"]) in programs:
                self.by_name.setdefault(norm(r["program_name"]), old[r["program_id"]])
        self.by_name.update((norm(p.name), p.pk) for p in programs.values())
        self.by_name.pop("", None)
        self.website = dict(WebsiteValueMap.objects.filter(kind="program", is_active=True)
                            .exclude(website_value="*").values_list("website_value", "program_id"))
        for pk, p in programs.items():
            self.by_kind[kind(p.name)].append(pk)
        self.rank = lambda pk, campus, weekend: (
            campus not in at[pk], not programs[pk].is_active,
            ("weekend" in programs[pk].name.lower()) != weekend, len(programs[pk].name), pk)
        self.unknown = Program.objects.filter(code=UNKNOWN_PROGRAM).first()
        if self.unknown is None:
            self.unknown = Program.objects.create(
                code=UNKNOWN_PROGRAM, name="Course not specified (old ERP)", is_active=False,
                institute=Institute.objects.get(code="JDIFT"),
                description="Enquiries of the old ERP that name no known course.")
            self.unknown.campuses.set(Campus.objects.all())

    def find(self, course, campus):
        key = (course, campus)
        if key not in self.cache:
            self.cache[key] = self._find(course, campus)
        return self.cache[key]

    def _find(self, course, campus):
        for name in (course, _DURATION.sub("", course)):
            if norm(name) in self.by_name:
                return self.by_name[norm(name)]
        if self.website.get(normalise(course)):
            return self.website[normalise(course)]
        level, stream = kind(course)
        if stream:
            for level in LEVEL_TRIES.get(level, (level,)):
                found = self.by_kind.get((level, stream))
                if found:
                    return min(found, key=lambda pk: self.rank(
                        pk, campus, "weekend" in course.lower()))
        return self.unknown.pk


def sources(ctx):
    """old source id -> LeadSource pk, 0 = the one for leads without any"""
    known = ctx.map("lead_source")
    have = {s.slug: s for s in LeadSource.objects.all()}
    names = {norm(s.name): s for s in have.values()}
    taken = Unique(have)
    old = {r["source_id"]: line(r["source"], 80)
           for r in rows("SELECT source_id, source FROM lead_source ORDER BY source_id")}
    for i, name in {0: "Other", **old}.items():
        if i in known:
            continue
        obj = have.get(SOURCES.get(i)) or names.get(norm(name))
        if obj is None:
            obj = LeadSource(name=name or f"Source {i} (old ERP)", sort_order=900)
            obj.slug = taken.take(slugify(obj.name), i, 80)
            obj.save()
            names[norm(obj.name)] = obj
            ctx.stats["lead source: created"] += 1
        ctx.link("lead_source", [(i, obj)])
    return known


# --- leads --------------------------------------------------------------
def clock_shift(ctx, old):
    """leads.created_on is a TIMESTAMP, lead_activity.created_on is not.
    Both were written with the same Indian time when staff added a lead,
    so a constant difference is the time zone of the old server."""
    added = {r["pkid"]: r["created_on"] for r in old if num(r["created_by"])}
    seen, gaps = set(), Counter()
    for r in rows("SELECT lead_id, created_on FROM lead_activity "
                  "WHERE activity_remarks LIKE 'Lead Assigned%%' ORDER BY pkid"):
        a, b = moment(r["created_on"]), moment(added.get(r["lead_id"]))
        if a and b and r["lead_id"] not in seen:
            gaps[round((a - b).total_seconds() / 1800)] += 1
        seen.add(r["lead_id"])
    gap, n = (gaps.most_common(1) or [(0, 0)])[0]
    if gap and n >= 20 and n * 2 > sum(gaps.values()):
        ctx.warn("leads", "", "Time of leads added by staff corrected by "
                 f"{gap / 2:g} hours (time zone of the old server)", f"{n} leads agree")
        return timedelta(minutes=30 * gap)
    return timedelta()


def contact(r):
    """(phone, second phone, last 10 digits); two numbers typed into one
    field are split."""
    raw, other = line(r["phone"]), line(r["alt_phone"])
    if len(re.sub(r"\D", "", raw)) > 14:
        parts = [p for p in re.split(r"[/,;&|]| (?=\+)", raw) if phone(p)]
        if parts:
            raw, other = parts[0], other or (parts[1] if len(parts) > 1 else "")
    last = normalize_phone(raw)
    return (phone(raw) or raw[:32], phone(other) or other[:32],
            last if len(last) == 10 and len(set(last)) > 1 else "")


def repeats(people):
    """old id -> (first lead of the same person, how many-th enquiry).
    `people`: (old id, e-mail, last 10 digits), oldest first."""
    numbers = defaultdict(set)
    for _, mail, tel in people:
        if mail and tel:
            numbers[mail].add(tel)
    first, root, nth, size = {}, {}, {}, Counter()
    for k, mail, tel in people:
        keys = [("p", tel)] if tel else []
        if mail and len(numbers[mail]) <= SHARED:
            keys.append(("m", mail))
        hits = [first[x] for x in keys if x in first]
        root[k] = root[min(hits)] if hits else k
        size[root[k]] += 1
        for x in keys:
            first.setdefault(x, k)
        nth[k] = size[root[k]]
    return {k: (root[k], nth[k]) for k in root}


def remarks(r, mail):
    """What has no field of its own goes below the old remark."""
    out = [text(r["remarks"])]
    for label, value in (
            ("Course interest", line(r["course"])),
            ("Campus chosen", "" if len(text(r["campus"]).split()) == 1 and CAMPUS_WORDS.fullmatch(
                text(r["campus"]).lower()) else line(r["campus"])),
            ("Course price asked for", line(r["course_reveal"])), ("Date of birth", line(r["dob"])),
            ("Qualification", line(r["qualification"])),
            ("How did you know", line(r["how_did_you_know"])),
            ("E-mail as entered", "" if mail else line(r["email"]))):
        if normalise(value) not in PLACEHOLDERS:
            out.append(f"{label}: {value}")
    return "\n".join(x for x in out if x)


def leads(ctx):
    table = "leads"
    old = rows("SELECT pkid, name, email, phone, alt_phone, campus, course, course_reveal, dob, "
               "qualification, how_did_you_know, remarks, source, state, city, utm_source, "
               "utm_medium, utm_campaign, lead_status_id, lead_assign, created_by, created_on "
               "FROM leads ORDER BY pkid")
    campus, source, course = ctx.map("campus_master"), sources(ctx), Courses(ctx)
    shift = clock_shift(ctx, old)
    contacts = {r["pkid"]: (email(r["email"]), *contact(r)) for r in old}
    family = repeats([(k, mail, last) for k, (mail, _, _, last) in contacts.items()])
    pairs, no_program, no_user = [], Counter(), 0
    for r in old:
        k = r["pkid"]
        mail, tel, tel2, _ = contacts[k]
        place = campus[campus_number(r["campus"])]
        program = course.find(line(r["course"]), place)
        if program == course.unknown.pk:
            no_program[line(r["course"], 70) or "(empty)"] += 1
        owner = ctx.user(r["lead_assign"])
        no_user += bool(num(r["lead_assign"]) and not owner)
        o = Lead(
            name=line(r["name"], 160) or "(no name)", email=mail, phone=tel,
            phone_normalized=normalize_phone(tel), alternative_phone=tel2,
            campus_id=place, program_id=program, source_id=source.get(num(r["source"]), source[0]),
            assign_to_id=owner, status=status(r), remarks=remarks(r, mail),
            city=line(r["city"], 80), state=line(r["state"], 80),
            occurrence_number=family[k][1], is_repeated=family[k][0] != k,
            created_by_id=ctx.user(r["created_by"]))
        o._stamp = moment(r["created_on"])
        if o._stamp and num(r["created_by"]):
            o._stamp += shift
        pairs.append((k, o))
    # These three are our reading of free text the old ERP never edits:
    # chosen once, so a change of the lists here moves no imported lead.
    ctx.save(table, pairs, stamps="created_at",
             skip=("campus_id", "program_id", "source_id", "duplicate_of_id"))
    ctx.stats["lead: course not specified or not known"] = sum(no_program.values())
    for name, n in no_program.most_common(25):
        if n >= 10:                # rarer texts may hold anything people typed
            ctx.log(f"  no program for {n:>5} x {name}")
    if no_user:
        ctx.stats["lead: assigned to a deleted user, now unassigned"] = no_user
    first_lead(ctx, {k: root for k, (root, _) in family.items() if root != k})

    utm = []
    for r in old:
        values = {f: line(r[f], n) for f, n in (
            ("utm_source", 120), ("utm_medium", 120), ("utm_campaign", 160))}
        if any(values.values()):
            utm.append((r["pkid"], LeadUtm(lead_id=ctx.map(table)[r["pkid"]], **values)))
    ctx.save("leads_utm", utm)


def first_lead(ctx, root):
    """Links each repeated enquiry to the first one."""
    known = ctx.map("leads")
    want = {known[k]: known.get(root.get(k)) for k in known}
    todo = [Lead(pk=pk, duplicate_of_id=want[pk]) for pk, now in
            Lead.objects.order_by().values_list("pk", "duplicate_of_id")
            if pk in want and want[pk] != now]
    Lead.objects.bulk_update(todo, ["duplicate_of"], batch_size=500)


# --- follow-ups and activity --------------------------------------------
def followups(ctx):
    table, lead = "lead_followup", ctx.map("leads")
    words = {r["feedback_id"]: line(r["feedback_name"], 80)
             for r in rows("SELECT feedback_id, feedback_name FROM lead_feedback_master")}
    pairs = []
    for r in rows(f"SELECT * FROM {table} ORDER BY pkid"):
        if num(r["lead_id"]) not in lead:
            ctx.reject(table, r["pkid"], "Lead was deleted", f"lead {r['lead_id']}")
            continue
        fb = num(r["lead_feedback"])
        outcome, wording = FEEDBACK.get(fb, ("", None))
        wording = wording or words.get(fb, "")
        notes = [text(r["followup_remarks"])]
        if wording and not outcome:
            notes, wording = [f"Feedback: {wording}", *notes], ""
        o = LeadFollowup(
            lead_id=lead[num(r["lead_id"])], followup_type=LeadFollowup.Type.PHONE_CALL,
            notes="\n".join(n for n in notes if n),
            next_followup_date=day(r["next_followup_date"]),
            outcome_category=outcome, outcome_disposition=wording,
            created_by_id=ctx.user(r["created_by"]))
        o._stamp = moment(r["created_on"]) or moment(r["followup_date"])
        pairs.append((r["pkid"], o))
    ctx.save(table, pairs, stamps="created_at")


def activity(ctx):
    """The timeline of a lead. Not brought over: "Follow-Up updated", the
    follow-up itself is there."""
    table, lead = "lead_activity", ctx.map("leads")
    users = {r["user_id"]: line(r["Name"]) for r in rows("SELECT user_id, Name FROM users")}
    final = {r["pkid"]: status(r) for r in rows("SELECT pkid, lead_status_id FROM leads")}
    now, pairs = {}, []
    for r in rows(f"SELECT * FROM {table} ORDER BY pkid"):
        k, note = num(r["lead_id"]), text(r["activity_remarks"])
        if k not in lead:
            ctx.stats["lead activity left out: lead was deleted"] += 1
            continue
        was = now.get(k, ST.ACTIVE)
        word = norm(note)
        if word == "leadfollowupupdated":
            ctx.stats["lead activity left out: only says \"follow-up updated\""] += 1
            continue
        # The old page wrote "Enrolled" for Application Submitted, and
        # nothing at all for Enrolled.
        new = {"leadstatuschangedtoactive": ST.ACTIVE, "leadstatuschangedtoinactive": ST.INACTIVE,
               "leadstatuschangedtoenrolled": ST.APPLICATION_SUBMITTED}.get(word)
        if not word:
            if final[k] != ST.ENROLLED:
                ctx.stats["lead activity left out: empty"] += 1
                continue
            new = ST.ENROLLED
        if new:
            now[k], note = new, ""
        else:
            note = re.sub(r"User\s*\(\s*(\d*)\s*\)", lambda m: users.get(num(m[1])) or (
                f"user {m[1]}" if num(m[1]) else "nobody"), note)
        o = LeadStatusHistory(
            lead_id=lead[k], old_status=was if new and new != was else "",
            new_status=new or was, note=line(note, 400),
            changed_by_id=ctx.user(r["created_by"]))
        o._stamp = moment(r["created_on"])
        pairs.append((r["pkid"], o))
    ctx.save(table, pairs, stamps="changed_at")
