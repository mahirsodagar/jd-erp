from rest_framework.permissions import BasePermission


# Maps the HTTP method to the granular CRUD suffix used when a view
# declares `perm_base` instead of a single `required_perm`.
METHOD_PERM_SUFFIX = {
    "GET": "view",
    "HEAD": "view",
    "OPTIONS": "view",
    "POST": "add",
    "PUT": "edit",
    "PATCH": "edit",
    "DELETE": "delete",
}


OWN_CAMPUS_ONLY_KEY = "master.campus.view_own_only"

#: Keys whose meaning is "see data from EVERY campus, not just mine" but
#: whose name does not end in `.view_all_campuses`. Together with that
#: suffix rule they form the campus-wide set that
#: `master.campus.view_own_only` switches off (see `is_campus_wide_key`).
#: Keys like `leads.lead.view_all` or `audit.*.view_all` are NOT campus
#: scopes — they widen from "mine" to "everyone's" — so they stay.
CAMPUS_WIDE_KEYS = frozenset({
    "leaves.report.view_all",
    "fees.receipt.view_all",
    "academics.schedule.view_all",
    "academics.lesson.view_all",
    "student_leaves.report.view_all",
    "student_documents.view_all",
})


def is_campus_wide_key(key: str) -> bool:
    return key.endswith(".view_all_campuses") or key in CAMPUS_WIDE_KEYS


def own_campus_only(user) -> bool:
    """True when the user's campus lists AND campus-scoped data must be
    narrowed to the campuses assigned on their account (`User.campuses`).

    `master.campus.view_own_only` is a RESTRICTIVE key: holding it takes
    access away, so superusers are never narrowed even though `has_perm`
    says yes to every key for them.

    `User.campus_access` overrides the role for one person: OWN narrows
    without the key, ALL lifts the key. ALL only removes the restriction;
    it never grants a campus-wide key the user's roles do not carry.
    """
    if not user or not user.is_authenticated or user.is_superuser:
        return False
    if user.campus_access == user.CampusAccess.OWN:
        return True
    if user.campus_access == user.CampusAccess.ALL:
        return False
    return user.roles.filter(permissions__key=OWN_CAMPUS_ONLY_KEY).exists()


def role_has(user, key: str) -> bool:
    """Raw "one of the user's roles carries this key" check, WITHOUT the
    superuser bypass — the single place every per-app `_has` copy should
    call. A campus-wide key (`*.view_all_campuses`, `CAMPUS_WIDE_KEYS`)
    reads as NOT held while `own_campus_only(user)` is true, so every module's campus scoping falls back to `User.campuses`.
    """
    if not user or not user.is_authenticated:
        return False
    if is_campus_wide_key(key) and own_campus_only(user):
        return False
    return user.roles.filter(permissions__key=key).exists()


def has_perm(user, key: str) -> bool:
    """Module-level check, mirroring the helpers in the other apps.

    Used where a view needs several different keys depending on which
    fields the request touches, rather than one blanket `required_perm`
    (see `apps.accounts.views.UserDetailView.patch`).
    """
    if not user or not user.is_authenticated:
        return False
    return bool(user.is_superuser or role_has(user, key))


def scope_campuses(qs, user):
    """Narrow a Campus queryset to the user's own campuses when
    `own_campus_only` applies to them. No campuses assigned ⇒ empty."""
    if own_campus_only(user):
        return qs.filter(pk__in=user.campuses.values_list("pk", flat=True))
    return qs


class HasPerm(BasePermission):
    """Checks that the request user has the required permission. Superusers bypass.

    A view declares its requirement in one of two ways:

    - `required_perm = "accounts.user.view"` — a single fixed key, checked
      for every method. Use for non-CRUD / action endpoints.
    - `perm_base = "master.campus"` — a CRUD resource base. The actual key
      is resolved per request method via `METHOD_PERM_SUFFIX`, e.g. a GET
      needs `master.campus.view`, a POST `master.campus.add`, PATCH/PUT
      `master.campus.edit`, DELETE `master.campus.delete`.

    Permission keys map to Permission rows attached to a user's roles.
    """

    message = "You do not have permission to perform this action."

    def _resolve(self, request, view):
        perm = getattr(view, "required_perm", None)
        if perm:
            return perm
        base = getattr(view, "perm_base", None)
        if base:
            suffix = METHOD_PERM_SUFFIX.get(request.method, "edit")
            return f"{base}.{suffix}"
        return None

    def has_permission(self, request, view):
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if user.is_superuser:
            return True
        perm = self._resolve(request, view)
        if not perm:
            return True
        return role_has(user, perm)
