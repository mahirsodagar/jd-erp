from django.contrib.auth.models import AbstractBaseUser, PermissionsMixin
from django.db import models
from django.utils import timezone

from .managers import UserManager


class User(AbstractBaseUser, PermissionsMixin):
    """Tenant-scoped user. Lives inside a tenant schema, so two tenants
    can have the same username/email without collision."""

    username = models.CharField(max_length=64, unique=True)
    email = models.EmailField(unique=True)
    full_name = models.CharField(max_length=120, blank=True)

    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)

    campuses = models.ManyToManyField(
        "master.Campus", related_name="users", blank=True,
        help_text="Campuses this user can act in. Empty = no campus scope assigned.",
    )

    class CampusAccess(models.TextChoices):
        ROLE = "ROLE", "As per role"
        OWN = "OWN", "Own campuses only"
        ALL = "ALL", "All campuses"

    # Per-person override of `master.campus.view_own_only`, so two people
    # on the same role can differ (2026-12-16). Read only by
    # `apps.accounts.permissions.own_campus_only`.
    campus_access = models.CharField(
        max_length=4, choices=CampusAccess.choices,
        default=CampusAccess.ROLE,
        help_text="ROLE = the role's 'View only own campus' key decides; "
                  "OWN = always limited to the assigned campuses; "
                  "ALL = the key is ignored for this user. ALL grants no "
                  "permission the role does not already carry.",
    )

    # Module F.3 — counsellor availability for round-robin assignment.
    is_available = models.BooleanField(
        default=True,
        help_text="If False, the round-robin assigner skips this user.",
    )
    unavailable_reason = models.CharField(
        max_length=120, blank=True,
        help_text="e.g. 'On leave', 'Out of office', 'Disabled by admin'.",
    )

    date_joined = models.DateTimeField(default=timezone.now)

    # Plain-text copy of the CURRENT password, shown on Admin -> Users to
    # holders of `accounts.user.reset_password` (client decision
    # 2026-11-24, the same stance as `Student.portal_password`). Every
    # path that sets a password writes it: the manager on create,
    # `apps.admissions.services.sync_portal_password` on admin reset,
    # self-change, forgot-password and portal change. Blank until the
    # first reset after accounts.0004 — hashes cannot be read back.
    visible_password = models.CharField(
        max_length=128, blank=True,
        help_text="Plain-text copy of the current password, kept so "
                  "Admin -> Users can show it (client decision 2026-11-24). "
                  "Written by every path that sets a password; blank until "
                  "the first reset after this field was added.",
    )

    USERNAME_FIELD = "username"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS = ["email"]

    objects = UserManager()

    class Meta:
        db_table = "accounts_user"

    def __str__(self):
        return self.username
