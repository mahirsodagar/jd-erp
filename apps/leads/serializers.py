from django.contrib.auth import get_user_model
from rest_framework import serializers

from apps.master.models import Campus, LeadSource, Program

from .fee_lookup import active_application_fee_map
from .models import (
    Counsellor,
    Lead, LeadCommunication, LeadFollowup, LeadStatusHistory, LeadUtm,
)

User = get_user_model()


class CounsellorSerializer(serializers.ModelSerializer):
    """One employee marked as a counsellor. Writes only take `employee`
    (plus sort_order / is_active); everything else is read-through from
    the employee record so the list needs no second call."""

    full_name = serializers.CharField(source="employee.full_name", read_only=True)
    emp_code = serializers.CharField(source="employee.emp_code", read_only=True)
    designation = serializers.CharField(
        source="employee.designation.name", read_only=True,
    )
    department = serializers.CharField(
        source="employee.department.name", read_only=True,
    )
    campus = serializers.CharField(source="employee.campus.name", read_only=True)
    email = serializers.CharField(source="employee.email_primary", read_only=True)
    user = serializers.IntegerField(
        source="employee.user_account_id", read_only=True,
    )
    username = serializers.CharField(
        source="employee.user_account.username", read_only=True, default="",
    )
    # Mirrors User.is_available — an unavailable counsellor is skipped
    # by the round-robin but stays on the list.
    is_available = serializers.BooleanField(
        source="employee.user_account.is_available", read_only=True, default=False,
    )
    unavailable_reason = serializers.CharField(
        source="employee.user_account.unavailable_reason",
        read_only=True, default="",
    )

    class Meta:
        model = Counsellor
        fields = ["id", "employee", "full_name", "emp_code", "designation",
                  "department", "campus", "email", "user", "username",
                  "sort_order", "is_active", "is_available",
                  "unavailable_reason", "created_at", "updated_at"]
        read_only_fields = ["id", "full_name", "emp_code", "designation",
                            "department", "campus", "email", "user",
                            "username", "is_available", "unavailable_reason",
                            "created_at", "updated_at"]

    def validate_employee(self, employee):
        if employee.is_deleted:
            raise serializers.ValidationError("This employee has been deleted.")
        if employee.status != employee.Status.ACTIVE:
            raise serializers.ValidationError("This employee is not active.")
        if employee.user_account_id is None:
            raise serializers.ValidationError(
                "This employee has no portal account. Provision one from "
                "the employee record before making them a counsellor."
            )
        return employee


def validate_assign_to_is_counsellor(user, campus=None):
    """Leads may only be held by a counsellor — of the lead's campus.

    The pickers already list that campus's counsellors only; this is the
    matching check at the API boundary so a hand-rolled request can't
    park a lead on somebody who is not on the list, or on another
    campus's counsellor. Existing owners are untouched — this fires only
    when an assignment is being set.
    """
    if user is None:
        return user
    from .services import eligible_counsellors

    if not eligible_counsellors().filter(employee__user_account=user).exists():
        raise serializers.ValidationError(
            "This user is not a counsellor who can take leads. Add them on "
            "the Counsellors page first."
        )
    if campus is not None and not (
        eligible_counsellors(campus).filter(employee__user_account=user).exists()
    ):
        raise serializers.ValidationError(
            f"This counsellor is not at the {campus} campus. Leads are "
            "assigned to counsellors of the lead's own campus."
        )
    return user


class LeadUtmSerializer(serializers.ModelSerializer):
    class Meta:
        model = LeadUtm
        fields = [
            "utm_source", "utm_campaign", "utm_medium",
            "utm_term", "utm_content",
        ]


class _LeadBaseSerializer(serializers.ModelSerializer):
    """Shared validation: program must be offered at the chosen campus."""

    def validate(self, attrs):
        campus = attrs.get("campus") or getattr(self.instance, "campus", None)
        program = attrs.get("program") or getattr(self.instance, "program", None)
        if campus and program and not program.campuses.filter(pk=campus.pk).exists():
            raise serializers.ValidationError({
                "program": "This program is not offered at the chosen campus.",
            })
        return attrs


class LeadCreateSerializer(_LeadBaseSerializer):
    """Manual create, used by counselors via the Add Lead form.

    `assign_to` is optional — if omitted, the round-robin assigner picks
    the next eligible counsellor (Module F.3). If nobody is eligible the
    lead is created unassigned.

    `father_mobile` and `father_email` are required on create (model is
    blank=True so historical rows stay valid, but the Add Lead form
    must capture them — enforced here at the API boundary).
    """

    class Meta:
        model = Lead
        fields = [
            "name", "email", "phone",
            "father_mobile", "father_email",
            "campus", "program", "source", "assign_to",
            "remarks", "city", "state",
        ]
        extra_kwargs = {
            "assign_to": {"required": False, "allow_null": True},
            "father_mobile": {"required": True, "allow_blank": False},
            "father_email": {"required": True, "allow_blank": False},
        }

    def validate(self, attrs):
        attrs = super().validate(attrs)
        # Checked here rather than in validate_assign_to so the campus
        # is already resolved: the owner must be a counsellor of it.
        if attrs.get("assign_to"):
            try:
                validate_assign_to_is_counsellor(
                    attrs["assign_to"], attrs.get("campus"),
                )
            except serializers.ValidationError as e:
                raise serializers.ValidationError({"assign_to": e.detail}) from e
        return attrs


class LeadUpdateSerializer(_LeadBaseSerializer):
    """Edit lead — does NOT include status (use the status endpoint)
    or assign_to (use the reassign endpoint). Those changes are routed
    through services to write history rows."""

    class Meta:
        model = Lead
        fields = [
            "name", "email", "phone",
            "father_mobile", "father_email",
            "campus", "program", "source",
            "remarks", "city", "state",
        ]


class LeadDetailSerializer(serializers.ModelSerializer):
    campus_name = serializers.CharField(source="campus.name", read_only=True)
    program_name = serializers.CharField(source="program.name", read_only=True)
    # The institute the Send box mails for: it follows the program
    # (2026-11-26, the Institute dropdown was removed from the lead page).
    institute_code = serializers.CharField(
        source="program.institute.code", read_only=True, default="")
    institute_name = serializers.CharField(
        source="program.institute.name", read_only=True, default="")
    source_name = serializers.CharField(source="source.name", read_only=True)
    assign_to_name = serializers.CharField(source="assign_to.username", read_only=True)
    created_by_name = serializers.CharField(source="created_by.username", read_only=True)
    application_locked_by_name = serializers.CharField(
        source="application_locked_by.username",
        read_only=True, default="",
    )
    application_fee_recorded_by_name = serializers.CharField(
        source="application_fee_recorded_by.username",
        read_only=True, default="",
    )
    utm = LeadUtmSerializer(read_only=True)
    application_fee_due = serializers.SerializerMethodField()
    fee_link_url = serializers.SerializerMethodField()

    def get_application_fee_due(self, obj) -> str:
        """What master data says this lead owes — the counsellor's screen
        shows it before any payment is recorded, so the amount quoted on
        the phone matches the one in the fee-link email.

        Blank when no active FeeTemplate covers the lead's campus/program.
        The map is built once per serializer (a `many=True` list shares
        one child instance), so listing 500 leads costs one extra query,
        not 500.
        """
        if not (obj.campus_id and obj.program_id):
            return ""
        fees = getattr(self, "_application_fee_map", None)
        if fees is None:
            fees = active_application_fee_map()
            self._application_fee_map = fees
        fee = fees.get((obj.campus_id, obj.program_id))
        # A template charging zero is "no fee to quote", not "₹0 due".
        return str(fee) if fee else ""

    def get_fee_link_url(self, obj) -> str:
        """The fee link the counsellor would send, for the lead page to
        preview — mirrors `send_links._fee_link_url` without raising a
        new request.

        The lead's open per-lead pay link (SmartGateway / Razorpay) when
        one exists, else our manual-payment page for the lead's program's
        institute. Blank in lists: it costs queries per row and the list
        screen never shows it.
        """
        if isinstance(self.parent, serializers.ListSerializer):
            return ""
        from apps.payments.manual import manual_pay_url
        from apps.payments.services import (
            open_application_fee_request, pay_url_for,
        )

        request = open_application_fee_request(obj)
        if request:
            return pay_url_for(request)
        program = obj.program if obj.program_id else None
        institute = getattr(getattr(program, "institute", None), "code", "")
        try:
            return manual_pay_url(
                institute, amount=self.get_application_fee_due(obj),
                purpose="Application fee",
            )
        except ValueError:
            return ""

    class Meta:
        model = Lead
        fields = [
            "id", "name", "email", "phone",
            "father_mobile", "father_email",
            "campus", "campus_name",
            "program", "program_name",
            "institute_code", "institute_name",
            "source", "source_name",
            "assign_to", "assign_to_name",
            "status", "remarks", "city", "state",
            "is_repeated", "duplicate_of",
            "occurrence_number",
            "alternative_phone", "alternative_email",
            "phone_normalized",
            "application_token", "application_token_sent_at",
            "application_locked_for_student",
            "application_locked_at",
            "application_locked_by", "application_locked_by_name",
            "application_fee_paid_at", "application_fee_amount",
            "application_fee_mode", "application_fee_ref",
            "application_fee_notes",
            "application_fee_recorded_by",
            "application_fee_recorded_by_name",
            "application_fee_receipt_no",
            "application_fee_due",
            "fee_link_sent_at", "fee_link_url",
            "created_by", "created_by_name",
            "created_at", "updated_at",
            "utm",
        ]
        read_only_fields = fields


class LeadIntakeSerializer(_LeadBaseSerializer):
    """Payload for the public intake endpoint.

    External callers reference master records by either id or code/slug
    (more forgiving since they may not know our internal ids).
    UTM fields are accepted at the top level.
    """

    campus_code = serializers.CharField(required=False, write_only=True)
    program_code = serializers.CharField(required=False, write_only=True)
    source_slug = serializers.CharField(required=False, write_only=True)
    assign_to_username = serializers.CharField(required=False, write_only=True)

    utm_source = serializers.CharField(required=False, allow_blank=True, write_only=True)
    utm_campaign = serializers.CharField(required=False, allow_blank=True, write_only=True)
    utm_medium = serializers.CharField(required=False, allow_blank=True, write_only=True)
    utm_term = serializers.CharField(required=False, allow_blank=True, write_only=True)
    utm_content = serializers.CharField(required=False, allow_blank=True, write_only=True)

    class Meta:
        model = Lead
        fields = [
            "name", "email", "phone",
            "campus", "campus_code",
            "program", "program_code",
            "source", "source_slug",
            "assign_to", "assign_to_username",
            "remarks", "city", "state",
            "utm_source", "utm_campaign", "utm_medium", "utm_term", "utm_content",
        ]
        extra_kwargs = {
            "campus": {"required": False},
            "program": {"required": False},
            "source": {"required": False},
            "assign_to": {"required": False},
        }

    def _resolve(self, model, *, id_value, lookup_field, lookup_value, label):
        if id_value:
            return id_value
        if lookup_value:
            try:
                return model.objects.get(**{lookup_field: lookup_value})
            except model.DoesNotExist:
                raise serializers.ValidationError({label: f"Unknown {label} '{lookup_value}'."})
        raise serializers.ValidationError({label: f"{label} is required."})

    def validate(self, attrs):
        attrs["campus"] = self._resolve(
            Campus, id_value=attrs.get("campus"),
            lookup_field="code", lookup_value=attrs.pop("campus_code", None),
            label="campus",
        )
        attrs["program"] = self._resolve(
            Program, id_value=attrs.get("program"),
            lookup_field="code", lookup_value=attrs.pop("program_code", None),
            label="program",
        )
        attrs["source"] = self._resolve(
            LeadSource, id_value=attrs.get("source"),
            lookup_field="slug", lookup_value=attrs.pop("source_slug", None),
            label="source",
        )
        # Unlike campus/program/source, an owner is optional: omitting it
        # is how an automated caller asks for round-robin assignment
        # (`Lead.assign_to` help_text). When one IS named it must be a
        # counsellor, same rule as the manual form.
        assign_to_username = attrs.pop("assign_to_username", None)
        if attrs.get("assign_to") or assign_to_username:
            owner = self._resolve(
                User, id_value=attrs.get("assign_to"),
                lookup_field="username", lookup_value=assign_to_username,
                label="assign_to",
            )
            try:
                attrs["assign_to"] = validate_assign_to_is_counsellor(
                    owner, attrs["campus"],
                )
            except serializers.ValidationError as e:
                raise serializers.ValidationError({"assign_to": e.detail}) from e
        else:
            attrs.pop("assign_to", None)
        return super().validate(attrs)

    def split_payload(self):
        """Returns (lead_kwargs, utm_dict) after validation."""
        data = dict(self.validated_data)
        utm = {
            "utm_source": data.pop("utm_source", "") or "",
            "utm_campaign": data.pop("utm_campaign", "") or "",
            "utm_medium": data.pop("utm_medium", "") or "",
            "utm_term": data.pop("utm_term", "") or "",
            "utm_content": data.pop("utm_content", "") or "",
        }
        return data, utm


class StatusChangeSerializer(serializers.Serializer):
    new_status = serializers.ChoiceField(choices=Lead.Status.choices)
    note = serializers.CharField(required=False, allow_blank=True, max_length=400)


class ReassignSerializer(serializers.Serializer):
    """Pass the lead as `context["lead"]` so the new owner is checked
    against the lead's campus."""

    assign_to = serializers.PrimaryKeyRelatedField(queryset=User.objects.all())

    def validate_assign_to(self, value):
        lead = self.context.get("lead")
        return validate_assign_to_is_counsellor(
            value, getattr(lead, "campus", None),
        )


class StatusHistorySerializer(serializers.ModelSerializer):
    changed_by_name = serializers.CharField(source="changed_by.username", read_only=True)

    class Meta:
        model = LeadStatusHistory
        fields = ["id", "old_status", "new_status", "note",
                  "changed_by", "changed_by_name", "changed_at"]
        read_only_fields = fields


class LeadFollowupSerializer(serializers.ModelSerializer):
    created_by_name = serializers.CharField(source="created_by.username", read_only=True)

    class Meta:
        model = LeadFollowup
        fields = [
            "id", "lead", "followup_type",
            "outcome_category", "outcome_disposition",
            "notes", "next_followup_date",
            "created_by", "created_by_name", "created_at",
        ]
        read_only_fields = ["id", "created_by", "created_by_name", "created_at"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # A follow-up belongs to the lead it was logged on; visibility is
        # checked against that lead, so it must not be re-pointed.
        if self.instance is not None:
            self.fields["lead"].read_only = True

    def validate(self, attrs):
        from .outcomes import is_valid_disposition
        cat = attrs.get("outcome_category") or getattr(self.instance, "outcome_category", "")
        disp = attrs.get("outcome_disposition") or getattr(self.instance, "outcome_disposition", "")
        if cat and disp and not is_valid_disposition(cat, disp):
            raise serializers.ValidationError({
                "outcome_disposition": (
                    f"'{disp}' is not a valid disposition for category {cat}."
                )
            })
        # 2026-11-30 (client): every new follow-up carries a call outcome.
        # The status-change guard that used to enforce this is gone, so
        # the follow-up form is the one place outcomes get recorded.
        if self.instance is None and not cat:
            raise serializers.ValidationError({
                "outcome_category": "Pick a call outcome for this follow-up.",
            })
        return attrs


class LeadCommunicationSerializer(serializers.ModelSerializer):
    logged_by_name = serializers.CharField(source="logged_by.username", read_only=True)

    class Meta:
        model = LeadCommunication
        fields = ["id", "lead", "type", "subject", "message", "sent_at",
                  "logged_by", "logged_by_name", "logged_at"]
        read_only_fields = ["id", "logged_by", "logged_by_name", "logged_at"]
