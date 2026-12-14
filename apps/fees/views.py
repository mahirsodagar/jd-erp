from datetime import date as _date
from decimal import Decimal

from django.db import transaction
from django.db.models import Q, Sum
from django.http import Http404, HttpResponse
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import status as http
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.admissions.models import Enrollment

from .models import Concession, FeeReceipt, Installment, OtherFee
from .permissions import (
    FeeAccessPolicy, can_touch_enrollment, can_view_all, has_perm,
    visible_enrollments_filter,
)
from .serializers import (
    CancelReceiptSerializer,
    ConcessionDecisionSerializer,
    ConcessionDetailSerializer,
    ConcessionRequestSerializer,
    FeeReceiptCreateSerializer,
    FeeReceiptDetailSerializer,
    FeeReceiptUpdateSerializer,
    InstallmentSerializer,
    OtherFeeSerializer,
)
from .services.balance import (
    concession_ceiling, enrollment_balance, resolve_fee_figures,
)
from .services.fee_link import (
    FeeLinkError, send_fee_link, send_installment_link, send_other_fee_link,
)
from .services.pdf import render_receipt_pdf
from .services.receipt_email import send_receipt_email
from .services.registration import (
    ensure_registration_installment, registration_installment_for_year,
)
from .services.receipt_no import generate_receipt_no
from apps.common.filenames import content_disposition


# --- Installments ------------------------------------------------------

class InstallmentListCreateView(APIView):
    permission_classes = [IsAuthenticated, FeeAccessPolicy]

    def get(self, request):
        if not has_perm(request.user, "fees.installment.view"):
            return Response({"detail": "Permission denied."}, status=http.HTTP_403_FORBIDDEN)
        qs = Installment.objects.select_related("enrollment", "enrollment__student")
        qs = visible_enrollments_filter(qs, request.user)
        if v := request.query_params.get("enrollment"):
            qs = qs.filter(enrollment_id=v)
        return Response(InstallmentSerializer(qs[:500], many=True).data)

    def post(self, request):
        if not has_perm(request.user, "fees.installment.add"):
            return Response({"detail": "Permission denied."}, status=http.HTTP_403_FORBIDDEN)
        s = InstallmentSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        # Same campus scope as the list / receipt create.
        enrollment = s.validated_data["enrollment"]
        if not can_touch_enrollment(request.user, enrollment):
            raise Http404
        s.save(created_by=request.user)
        return Response(s.data, status=http.HTTP_201_CREATED)


class InstallmentBulkCreateView(APIView):
    """Create N installments at once. Body:

        {
          "enrollment": <id>,
          "items": [
            {"sequence": 1, "due_date": "2026-06-01", "amount": "120000", "description": "..."},
            ...
          ]
        }

    All-or-nothing — either every row inserts or none. Useful when the
    counsellor sets up the full schedule on day one.
    """

    permission_classes = [IsAuthenticated, FeeAccessPolicy]

    def post(self, request):
        if not has_perm(request.user, "fees.installment.add"):
            return Response({"detail": "Permission denied."}, status=http.HTTP_403_FORBIDDEN)

        enrollment_id = request.data.get("enrollment")
        items = request.data.get("items") or []
        if not enrollment_id:
            return Response(
                {"enrollment": "Required."}, status=http.HTTP_400_BAD_REQUEST,
            )
        if not isinstance(items, list) or not items:
            return Response(
                {"items": "Provide a non-empty list."},
                status=http.HTTP_400_BAD_REQUEST,
            )

        try:
            enrollment = Enrollment.objects.get(pk=enrollment_id)
        except Enrollment.DoesNotExist:
            return Response(
                {"enrollment": "Not found."}, status=http.HTTP_400_BAD_REQUEST,
            )
        # Visibility — make sure the user can touch this enrollment.
        if not can_touch_enrollment(request.user, enrollment):
            return Response({"detail": "Permission denied."}, status=http.HTTP_403_FORBIDDEN)

        # The serializer's one-per-year check reads the database, which
        # cannot see the other rows of this same payload — so catch a
        # doubled registration row here before any of them insert.
        if sum(
            1 for raw in items
            if raw.get("kind") == Installment.Kind.REGISTRATION
        ) > 1:
            return Response(
                {"items": "Only one registration installment per schedule."},
                status=http.HTTP_400_BAD_REQUEST,
            )

        # The registration row may be there before the plan is: enrolling a
        # student who paid that fee with the application form lays it down
        # with its receipt. Keep that row, skip the caller's copy, and
        # number the new rows around it. Clashes with COURSE rows are
        # still refused, so a double submit can't duplicate the schedule.
        registration = registration_installment_for_year(
            enrollment.student_id, enrollment.academic_year_id,
        )
        if registration is not None:
            items = [
                raw for raw in items
                if raw.get("kind") != Installment.Kind.REGISTRATION
            ]
            taken = registration.sequence
            if (registration.enrollment_id == enrollment.id
                    and any(raw.get("sequence") == taken for raw in items)):
                items = [
                    {**raw, "sequence": raw["sequence"] + 1}
                    if isinstance(raw.get("sequence"), int)
                    and raw["sequence"] >= taken else raw
                    for raw in items
                ]

        # Validate each row through the existing serializer (gets us
        # type checks + decimal conversion + sequence-uniqueness errors
        # for free).
        serializers = []
        errors = []
        for idx, raw in enumerate(items):
            payload = {**raw, "enrollment": enrollment.id}
            s = InstallmentSerializer(data=payload)
            if not s.is_valid():
                errors.append({"index": idx, "errors": s.errors})
            serializers.append(s)
        if errors:
            return Response({"items": errors}, status=http.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            created = []
            for s in serializers:
                s.save(created_by=request.user)
                created.append(s.data)
            # The registration fee is mandatory, so a schedule that omits
            # it gets one anyway. Idempotent per (student, academic year):
            # a caller that already sent the row, or a student promoted
            # mid-year who paid it under their previous enrollment, is a
            # no-op.
            seeded = ensure_registration_installment(
                enrollment, actor=request.user,
            )
            if seeded is not None and not any(
                row.get("id") == seeded.id for row in created
            ):
                created.append(InstallmentSerializer(seeded).data)
            # A course fee paid online at application time is applied to
            # the COURSE rows just laid down, in sequence order. Never
            # raises; idempotent.
            from apps.payments.applicant_fees import (
                settle_applicant_payments_on_enrollment,
            )
            settle_applicant_payments_on_enrollment(
                enrollment, actor=request.user,
            )
        return Response(created, status=http.HTTP_201_CREATED)


class InstallmentDetailView(APIView):
    permission_classes = [IsAuthenticated, FeeAccessPolicy]

    def _obj(self, request, pk):
        try:
            inst = Installment.objects.select_related("enrollment").get(pk=pk)
        except Installment.DoesNotExist as e:
            raise Http404 from e
        self.check_object_permissions(request, inst)
        return inst

    def get(self, request, pk):
        if not has_perm(request.user, "fees.installment.view"):
            return Response({"detail": "Permission denied."}, status=http.HTTP_403_FORBIDDEN)
        return Response(InstallmentSerializer(self._obj(request, pk)).data)

    def patch(self, request, pk):
        if not has_perm(request.user, "fees.installment.edit"):
            return Response({"detail": "Permission denied."}, status=http.HTTP_403_FORBIDDEN)
        inst = self._obj(request, pk)
        # The registration fee is mandatory: only its due date may be
        # rescheduled. The amount is fixed by the fee template and the
        # serializer would reject a mismatch anyway, but refusing the
        # whole request gives a clearer error than a field-level one.
        if inst.kind == Installment.Kind.REGISTRATION:
            editable = {"due_date", "description"}
            attempted = set(request.data) - editable - {"id", "enrollment", "kind"}
            if attempted:
                return Response(
                    {"detail": "Only the due date of a registration "
                               "installment can be changed."},
                    status=http.HTTP_400_BAD_REQUEST,
                )
        s = InstallmentSerializer(inst, data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        s.save()
        return Response(s.data)

    def delete(self, request, pk):
        if not has_perm(request.user, "fees.installment.delete"):
            return Response({"detail": "Permission denied."}, status=http.HTTP_403_FORBIDDEN)
        inst = self._obj(request, pk)
        if inst.kind == Installment.Kind.REGISTRATION:
            return Response(
                {"detail": "The registration fee is mandatory and cannot be "
                           "removed from the schedule."},
                status=http.HTTP_400_BAD_REQUEST,
            )
        if inst.receipts.filter(status=FeeReceipt.Status.ACTIVE).exists():
            return Response(
                {"detail": "Installment has active receipts; cancel them first."},
                status=http.HTTP_400_BAD_REQUEST,
            )
        inst.delete()
        return Response(status=http.HTTP_204_NO_CONTENT)


# --- Other fees --------------------------------------------------------

class OtherFeeListCreateView(APIView):
    """Ad-hoc fees on an enrollment, separate from the scheduled total.
    Carries its own `fees.otherfee.*` keys — adding a one-off charge is a
    different job from editing the scheduled fee plan."""

    permission_classes = [IsAuthenticated, FeeAccessPolicy]

    def get(self, request):
        if not has_perm(request.user, "fees.otherfee.view"):
            return Response({"detail": "Permission denied."}, status=http.HTTP_403_FORBIDDEN)
        qs = OtherFee.objects.select_related("enrollment", "enrollment__student")
        qs = visible_enrollments_filter(qs, request.user)
        if v := request.query_params.get("enrollment"):
            qs = qs.filter(enrollment_id=v)
        return Response(OtherFeeSerializer(qs[:500], many=True).data)

    def post(self, request):
        if not has_perm(request.user, "fees.otherfee.add"):
            return Response({"detail": "Permission denied."}, status=http.HTTP_403_FORBIDDEN)
        s = OtherFeeSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        enrollment = s.validated_data["enrollment"]
        if not (request.user.is_superuser
                or can_view_all(request.user)
                or request.user.campuses.filter(pk=enrollment.campus_id).exists()):
            return Response({"detail": "Enrollment outside your campus scope."},
                            status=http.HTTP_403_FORBIDDEN)
        s.save(created_by=request.user)
        return Response(s.data, status=http.HTTP_201_CREATED)


class OtherFeeDetailView(APIView):
    permission_classes = [IsAuthenticated, FeeAccessPolicy]

    def _obj(self, request, pk):
        try:
            of = OtherFee.objects.select_related("enrollment").get(pk=pk)
        except OtherFee.DoesNotExist as e:
            raise Http404 from e
        self.check_object_permissions(request, of)
        return of

    def delete(self, request, pk):
        if not has_perm(request.user, "fees.otherfee.delete"):
            return Response({"detail": "Permission denied."}, status=http.HTTP_403_FORBIDDEN)
        of = self._obj(request, pk)
        if of.receipts.filter(status=FeeReceipt.Status.ACTIVE).exists():
            return Response(
                {"detail": "This fee has active receipts; cancel them first."},
                status=http.HTTP_400_BAD_REQUEST,
            )
        of.delete()
        return Response(status=http.HTTP_204_NO_CONTENT)


# --- Receipts ----------------------------------------------------------

class FeeReceiptListCreateView(APIView):
    permission_classes = [IsAuthenticated, FeeAccessPolicy]

    def get(self, request):
        qs = FeeReceipt.objects.select_related(
            "enrollment", "enrollment__student", "enrollment__campus",
            "enrollment__course", "enrollment__batch",
            "received_by", "cancelled_by",
        )
        qs = visible_enrollments_filter(qs, request.user)
        params = request.query_params
        if v := params.get("enrollment"):
            qs = qs.filter(enrollment_id=v)
        if v := params.get("status"):
            qs = qs.filter(status=v)
        if v := params.get("payment_mode"):
            qs = qs.filter(payment_mode=v)
        if v := params.get("campus"):
            qs = qs.filter(enrollment__campus_id=v)
        # Accept both received_from/received_to (newer, used by the
        # admission report pages) and from/to (legacy). Same semantics.
        if v := (params.get("received_from") or params.get("from")):
            if d := parse_date(v):
                qs = qs.filter(received_date__gte=d)
        if v := (params.get("received_to") or params.get("to")):
            if d := parse_date(v):
                qs = qs.filter(received_date__lte=d)
        if v := params.get("search"):
            v = v.strip()
            if v:
                qs = qs.filter(
                    Q(receipt_no__icontains=v)
                    | Q(enrollment__student__student_name__icontains=v)
                    | Q(enrollment__student__application_form_id__icontains=v)
                )
        return Response(FeeReceiptDetailSerializer(qs[:500], many=True).data)

    @transaction.atomic
    def post(self, request):
        if not has_perm(request.user, "fees.receipt.create"):
            return Response({"detail": "Permission denied."}, status=http.HTTP_403_FORBIDDEN)
        s = FeeReceiptCreateSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        enrollment = s.validated_data["enrollment"]

        # Campus scope on create
        if not (request.user.is_superuser
                or can_view_all(request.user)
                or request.user.campuses.filter(pk=enrollment.campus_id).exists()):
            return Response({"detail": "Enrollment outside your campus scope."},
                            status=http.HTTP_403_FORBIDDEN)

        receipt = s.save(
            received_by=request.user,
            receipt_no=generate_receipt_no(campus_code=enrollment.campus.code),
        )
        # Receipt PDF to the student + campus receipts inbox. Best-effort.
        send_receipt_email(receipt)
        return Response(
            FeeReceiptDetailSerializer(receipt).data,
            status=http.HTTP_201_CREATED,
        )


class FeeReceiptDetailView(APIView):
    permission_classes = [IsAuthenticated, FeeAccessPolicy]

    def _obj(self, request, pk):
        try:
            r = FeeReceipt.objects.select_related(
                "enrollment", "enrollment__student", "enrollment__campus",
                "enrollment__batch", "enrollment__program",
                "enrollment__student__institute",
                "received_by", "cancelled_by",
            ).get(pk=pk)
        except FeeReceipt.DoesNotExist as e:
            raise Http404 from e
        self.check_object_permissions(request, r)
        return r

    def get(self, request, pk):
        return Response(FeeReceiptDetailSerializer(self._obj(request, pk)).data)

    def patch(self, request, pk):
        if not has_perm(request.user, "fees.receipt.edit"):
            return Response({"detail": "Permission denied."}, status=http.HTTP_403_FORBIDDEN)
        receipt = self._obj(request, pk)
        if receipt.status == FeeReceipt.Status.CANCELLED:
            return Response({"detail": "Cancelled receipts cannot be edited."},
                            status=http.HTTP_400_BAD_REQUEST)
        s = FeeReceiptUpdateSerializer(receipt, data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        s.save()
        return Response(FeeReceiptDetailSerializer(receipt).data)


class FeeReceiptCancelView(APIView):
    permission_classes = [IsAuthenticated, FeeAccessPolicy]

    def post(self, request, pk):
        if not has_perm(request.user, "fees.receipt.cancel"):
            return Response({"detail": "Permission denied."}, status=http.HTTP_403_FORBIDDEN)
        try:
            receipt = FeeReceipt.objects.get(pk=pk)
        except FeeReceipt.DoesNotExist as e:
            raise Http404 from e
        self.check_object_permissions(request, receipt)
        if receipt.status == FeeReceipt.Status.CANCELLED:
            return Response({"detail": "Already cancelled."},
                            status=http.HTTP_400_BAD_REQUEST)
        s = CancelReceiptSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        receipt.status = FeeReceipt.Status.CANCELLED
        receipt.cancelled_by = request.user
        receipt.cancelled_on = timezone.now()
        receipt.cancellation_reason = s.validated_data["reason"]
        receipt.save(update_fields=[
            "status", "cancelled_by", "cancelled_on",
            "cancellation_reason", "updated_on",
        ])
        return Response(FeeReceiptDetailSerializer(receipt).data)


class FeeReceiptPdfView(APIView):
    permission_classes = [IsAuthenticated, FeeAccessPolicy]

    def get(self, request, pk):
        try:
            r = FeeReceipt.objects.select_related(
                "enrollment", "enrollment__student", "enrollment__campus",
                "enrollment__batch", "enrollment__program",
                "enrollment__student__institute", "installment", "other_fee",
                "received_by",
            ).get(pk=pk)
        except FeeReceipt.DoesNotExist as e:
            raise Http404 from e
        self.check_object_permissions(request, r)
        pdf = render_receipt_pdf(r)
        resp = HttpResponse(pdf, content_type="application/pdf")
        resp["Content-Disposition"] = content_disposition(
            [r.enrollment.student.student_name, r.receipt_no], ".pdf", inline=True)
        return resp


class FeeReceiptSendView(APIView):
    """Re-send the receipt PDF to the student (campus inbox in CC).

    The receipt is mailed automatically when it is recorded; this is the
    manual "Send receipt" button for when the student never got it, the
    email address was corrected afterwards, or they simply ask for a copy.
    Same module gate as viewing the receipt — no extra permission key.
    """

    permission_classes = [IsAuthenticated, FeeAccessPolicy]

    def post(self, request, pk):
        try:
            r = FeeReceipt.objects.select_related(
                "enrollment", "enrollment__student", "enrollment__campus",
                "enrollment__batch", "enrollment__program",
                "enrollment__student__institute", "installment", "other_fee",
                "received_by",
            ).get(pk=pk)
        except FeeReceipt.DoesNotExist as e:
            raise Http404 from e
        self.check_object_permissions(request, r)
        if r.status == FeeReceipt.Status.CANCELLED:
            return Response({"detail": "Cancelled receipts cannot be sent."},
                            status=http.HTTP_400_BAD_REQUEST)
        if not (r.enrollment.student.student_email or "").strip():
            return Response(
                {"detail": "The student has no email address on record. "
                           "Add one on the student profile and try again."},
                status=http.HTTP_400_BAD_REQUEST)

        log = send_receipt_email(r)
        if log is None:
            return Response({"detail": "The receipt could not be sent."},
                            status=http.HTTP_502_BAD_GATEWAY)
        payload = {
            "receipt_no": r.receipt_no,
            "recipient": log.recipient,
            "cc": log.cc,
            "status": log.status,
            "error": log.error or "",
        }
        if log.status == log.Status.FAILED:
            return Response(payload, status=http.HTTP_502_BAD_GATEWAY)
        return Response(payload)


# --- Concessions -------------------------------------------------------

class ConcessionListCreateView(APIView):
    permission_classes = [IsAuthenticated, FeeAccessPolicy]

    def get(self, request):
        qs = Concession.objects.select_related(
            "enrollment", "enrollment__student", "enrollment__campus",
            "requested_by", "approver",
        )
        qs = visible_enrollments_filter(qs, request.user)
        params = request.query_params
        if v := params.get("status"):
            qs = qs.filter(status=v)
        if v := params.get("enrollment"):
            qs = qs.filter(enrollment_id=v)
        if v := params.get("campus"):
            qs = qs.filter(enrollment__campus_id=v)
        if v := params.get("requested_from"):
            if d := parse_date(v):
                qs = qs.filter(requested_on__date__gte=d)
        if v := params.get("requested_to"):
            if d := parse_date(v):
                qs = qs.filter(requested_on__date__lte=d)
        if v := params.get("search"):
            v = v.strip()
            if v:
                qs = qs.filter(
                    Q(enrollment__student__student_name__icontains=v)
                    | Q(enrollment__student__application_form_id__icontains=v)
                    | Q(reason__icontains=v)
                    | Q(requested_by__username__icontains=v)
                )
        return Response(ConcessionDetailSerializer(qs[:500], many=True).data)

    def post(self, request):
        if not has_perm(request.user, "fees.concession.request"):
            return Response({"detail": "Permission denied."}, status=http.HTTP_403_FORBIDDEN)
        s = ConcessionRequestSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        enrollment = s.validated_data["enrollment"]
        if not (request.user.is_superuser
                or can_view_all(request.user)
                or request.user.campuses.filter(pk=enrollment.campus_id).exists()):
            return Response({"detail": "Enrollment outside your campus scope."},
                            status=http.HTTP_403_FORBIDDEN)
        c = s.save(requested_by=request.user)
        return Response(ConcessionDetailSerializer(c).data,
                        status=http.HTTP_201_CREATED)


class ConcessionDetailView(APIView):
    permission_classes = [IsAuthenticated, FeeAccessPolicy]

    def _obj(self, request, pk):
        try:
            c = Concession.objects.select_related(
                "enrollment", "enrollment__student",
                "requested_by", "approver",
            ).get(pk=pk)
        except Concession.DoesNotExist as e:
            raise Http404 from e
        self.check_object_permissions(request, c)
        return c

    def get(self, request, pk):
        return Response(ConcessionDetailSerializer(self._obj(request, pk)).data)


class ConcessionDecisionView(APIView):
    permission_classes = [IsAuthenticated, FeeAccessPolicy]

    def post(self, request, pk):
        if not has_perm(request.user, "fees.concession.approve"):
            return Response({"detail": "Permission denied."}, status=http.HTTP_403_FORBIDDEN)
        try:
            c = Concession.objects.get(pk=pk)
        except Concession.DoesNotExist as e:
            raise Http404 from e
        self.check_object_permissions(request, c)
        if c.status != Concession.Status.PENDING:
            return Response({"detail": "Already decided."},
                            status=http.HTTP_400_BAD_REQUEST)
        if c.requested_by_id == request.user.id and not request.user.is_superuser:
            return Response({"detail": "You cannot decide a concession you requested."},
                            status=http.HTTP_403_FORBIDDEN)
        s = ConcessionDecisionSerializer(data=request.data)
        s.is_valid(raise_exception=True)

        # The registration fee is payable in full, so concessions may only
        # discount what is left of the total after it is fenced off.
        # Checked at approval time — a PENDING request can be raised for
        # any amount, it just cannot be granted past the ceiling.
        if s.validated_data["status"] == Concession.Status.APPROVED:
            figures = resolve_fee_figures(c.enrollment)
            ceiling = concession_ceiling(
                figures["total_fee"], figures["registration_fee"],
            )
            already = Decimal(
                Concession.objects.filter(
                    enrollment=c.enrollment,
                    status=Concession.Status.APPROVED,
                ).exclude(pk=c.pk).aggregate(s=Sum("amount"))["s"] or 0
            )
            if already + Decimal(c.amount) > ceiling:
                return Response(
                    {"detail": f"Approving this would discount more than the "
                               f"fee allows. At most {ceiling - already} can "
                               f"still be granted — the registration fee is "
                               f"mandatory and cannot be waived."},
                    status=http.HTTP_400_BAD_REQUEST,
                )

        c.status = s.validated_data["status"]
        c.approver = request.user
        c.approver_remarks = s.validated_data.get("remarks", "")
        c.decided_on = timezone.now()
        c.save(update_fields=["status", "approver", "approver_remarks", "decided_on"])
        return Response(ConcessionDetailSerializer(c).data)


# --- Balance ------------------------------------------------------------

class EnrollmentBalanceView(APIView):
    permission_classes = [IsAuthenticated, FeeAccessPolicy]

    def get(self, request, pk):
        if not has_perm(request.user, "fees.balance.view"):
            return Response({"detail": "Permission denied."}, status=http.HTTP_403_FORBIDDEN)
        try:
            e = Enrollment.objects.select_related(
                "student", "campus", "program", "academic_year",
            ).get(pk=pk)
        except Enrollment.DoesNotExist as exc:
            raise Http404 from exc
        if not (request.user.is_superuser
                or can_view_all(request.user)
                or request.user.campuses.filter(pk=e.campus_id).exists()):
            raise Http404
        return Response({
            "enrollment_id": e.id,
            "student_name": e.student.student_name,
            "student_application_id": e.student.application_form_id,
            **enrollment_balance(e),
        })


class EnrollmentSendFeeLinkView(APIView):
    """`POST /api/fees/enrollments/<pk>/send-fee-link/` — email the
    student a pay link for their next payable installment."""

    permission_classes = [IsAuthenticated, FeeAccessPolicy]

    def post(self, request, pk):
        if not has_perm(request.user, "fees.feelink.send"):
            return Response({"detail": "Permission denied."}, status=http.HTTP_403_FORBIDDEN)
        try:
            e = Enrollment.objects.select_related(
                "student", "campus", "program__institute",
            ).get(pk=pk)
        except Enrollment.DoesNotExist as exc:
            raise Http404 from exc
        if not (request.user.is_superuser
                or can_view_all(request.user)
                or request.user.campuses.filter(pk=e.campus_id).exists()):
            raise Http404
        try:
            result = send_fee_link(enrollment=e, actor=request.user)
        except FeeLinkError as exc:
            return Response({"detail": str(exc)}, status=http.HTTP_400_BAD_REQUEST)
        return Response(result)


class _RowSendFeeLinkBase(APIView):
    """Shared guard for the per-row "Send link" endpoints: the fee-link
    permission plus the caller's campus scope, like the enrollment one."""

    permission_classes = [IsAuthenticated, FeeAccessPolicy]
    model = None
    sender = None
    what = "row"

    def post(self, request, pk):
        if not has_perm(request.user, "fees.feelink.send"):
            return Response({"detail": "Permission denied."}, status=http.HTTP_403_FORBIDDEN)
        try:
            row = self.model.objects.select_related(
                "enrollment", "enrollment__student", "enrollment__campus",
                "enrollment__program__institute",
            ).get(pk=pk)
        except self.model.DoesNotExist as exc:
            raise Http404 from exc
        e = row.enrollment
        if not (request.user.is_superuser
                or can_view_all(request.user)
                or request.user.campuses.filter(pk=e.campus_id).exists()):
            raise Http404
        try:
            result = type(self).sender(**{self.what: row, "actor": request.user})
        except FeeLinkError as exc:
            return Response({"detail": str(exc)}, status=http.HTTP_400_BAD_REQUEST)
        return Response(result)


class InstallmentSendFeeLinkView(_RowSendFeeLinkBase):
    """`POST /api/fees/installments/<pk>/send-fee-link/` — email the
    student a gateway link for this one installment."""
    model = Installment
    sender = staticmethod(send_installment_link)
    what = "installment"


class OtherFeeSendFeeLinkView(_RowSendFeeLinkBase):
    """`POST /api/fees/other-fees/<pk>/send-fee-link/` — email the
    student a gateway link for this one other fee."""
    model = OtherFee
    sender = staticmethod(send_other_fee_link)
    what = "other_fee"


# --- Student panel ------------------------------------------------------

class _StudentMixin:
    def _student(self, request):
        s = getattr(request.user, "student", None)
        if s is None:
            raise Http404("No student record linked to this user.")
        return s


class FeesMeView(_StudentMixin, APIView):
    """Aggregate balance + recent receipts across all the student's enrollments."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        student = self._student(request)
        enrollments = list(student.enrollments.select_related(
            "campus", "program", "academic_year", "batch",
        ))
        result = []
        for e in enrollments:
            result.append({
                "enrollment_id": e.id,
                "program": e.program.name,
                "batch": e.batch.name if e.batch else "",
                "academic_year": e.academic_year.code,
                "status": e.get_status_display(),
                **enrollment_balance(e),
            })
        return Response(result)


class FeesMeReceiptsView(_StudentMixin, APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        student = self._student(request)
        qs = FeeReceipt.objects.filter(
            enrollment__student=student,
        ).select_related("enrollment", "received_by")
        if v := request.query_params.get("status"):
            qs = qs.filter(status=v)
        return Response(FeeReceiptDetailSerializer(qs.order_by("-received_date"), many=True).data)


class FeesMeReceiptPdfView(_StudentMixin, APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        student = self._student(request)
        try:
            r = FeeReceipt.objects.select_related(
                "enrollment", "enrollment__student", "enrollment__campus",
                "enrollment__batch", "enrollment__program",
                "enrollment__student__institute", "installment", "received_by",
            ).get(pk=pk, enrollment__student=student, status=FeeReceipt.Status.ACTIVE)
        except FeeReceipt.DoesNotExist as e:
            raise Http404 from e
        pdf = render_receipt_pdf(r)
        resp = HttpResponse(pdf, content_type="application/pdf")
        resp["Content-Disposition"] = content_disposition(
            [r.enrollment.student.student_name, r.receipt_no], ".pdf", inline=True)
        return resp
