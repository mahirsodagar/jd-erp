"""Payment public endpoints (SmartGateway + Razorpay) + a small read API.

Three of these are unauthenticated by JWT, for three different reasons:

* `PayRedirectView`    — the student clicking a link in an SMS. Bearer
                         auth is the token in the URL.
* `PayReturnView`      — SmartGateway bouncing the payer's browser back.
* `SmartGatewayWebhookView` — server-to-server, authenticated by the
                         Basic credentials configured in the dashboard.
* `RazorpayWebhookView` — server-to-server, authenticated by the HMAC
                         signature over the body.

The pay and return views serve both gateways; `PaymentRequest.gateway`
decides which client they talk to.

All of these declare `authentication_classes = []` so DRF's SessionAuth
doesn't enforce CSRF on requests that can't carry a CSRF token.
"""

from __future__ import annotations

import json
import logging

from django.conf import settings
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views import View
from rest_framework import status as http
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from . import razorpay, routing
from .errors import PaymentGatewayError
from .gateway import (
    check_webhook_auth,
    is_enabled,
    is_sandbox,
    merchant_config,
    missing_settings,
    verify_return_signature,
)
from .models import PaymentOrder, PaymentRequest
from .permissions import CanReconcilePayments, CanViewPaymentRequests
from .serializers import PaymentRequestSerializer
from .services import (
    gateway_missing_settings,
    gateway_usable,
    process_razorpay_webhook,
    process_webhook_event,
    reconcile_order,
    start_or_resume_order,
)

logger = logging.getLogger("apps.payments")


class ManualPayPageView(View):
    """`GET /api/public/pay/manual/<INSTITUTE>/?amount=&for=` — the fee
    link for a fee with no online route (see `apps.payments.manual`).

    Plain HTML, no auth: the student opens it from an SMS. `amount` and
    `for` are advisory and only shape what the page prints.
    """

    def get(self, request, institute):
        from .manual import render_page

        try:
            html = render_page(
                institute,
                amount=request.GET.get("amount", ""),
                purpose=request.GET.get("for", ""),
            )
        except LookupError:
            raise Http404("Unknown institute")
        return HttpResponse(html)


class ShortManualPayView(View):
    """`GET /p/<institute>/<amount>` — SMS form of the manual-payment link."""

    def get(self, request, institute, amount):
        from .manual import manual_pay_url

        try:
            return redirect(manual_pay_url(
                institute, amount=amount, purpose="Application fee",
            ))
        except ValueError:
            raise Http404("Unknown institute")


class ShortPayLinkView(View):
    """`GET /p/<code>` — what the fee SMS points at (payments.short_links).

    Shows what is being paid and a Pay button instead of redirecting:
    links whitelisted on DLT should open a page of our own. Never names
    the payer, since the code is all the authentication there is.
    """

    def get(self, request, code):
        payment_request = PaymentRequest.objects.filter(short_code=code).first()
        if payment_request is None:
            return _result_redirect("notfound")
        pay_url = reverse("public-pay", args=[payment_request.token])
        if not payment_request.is_open:
            # Paid / cancelled: the pay link already explains those.
            return redirect(pay_url)
        response = render(request, "payments/short_pay.html", {
            "title": (payment_request.description
                      or payment_request.get_purpose_display()),
            "amount": payment_request.amount,
            "pay_url": pay_url,
        })
        response["Cache-Control"] = "no-store"
        response["X-Robots-Tag"] = "noindex"
        return response


class ShortApplicationLinkView(View):
    """`GET /a/<code>` — short form of a lead's application link. Expiry
    and locking stay with the form itself (admissions.public_views)."""

    def get(self, request, code):
        from apps.leads.models import Lead

        token = (
            Lead.objects.filter(application_short_code=code)
            .values_list("application_token", flat=True).first()
        )
        if token is None:
            raise Http404("Unknown application link")
        base = settings.FRONTEND_BASE_URL.rstrip("/")
        response = redirect(f"{base}/#/apply/{token}")
        response["Cache-Control"] = "no-store"
        return response


def _form_params(request) -> dict:
    """Form-encoded body params, when the return_url is set to POST.

    SmartGateway sends the return_url as GET by default, but the
    dashboard has a flag to switch it to POST — handle both so flipping
    that setting doesn't silently break signature validation.
    """
    if request.method != "POST":
        return {}
    try:
        return request.POST.dict()
    except Exception:
        return {}


def _result_redirect(outcome: str, token=None, purpose: str = ""):
    """Bounce the payer to the SPA's result page.

    The SPA owns the "thanks / that failed" screen; this endpoint only
    decides which outcome to name. `purpose` rides along so that screen
    can say the right thing — an applicant paying a form fee and a
    student paying an installment need different next steps.
    """
    base = getattr(settings, "FRONTEND_BASE_URL", "").rstrip("/")
    suffix = f"&ref={token}" if token else ""
    if purpose:
        suffix += f"&for={purpose}"
    return redirect(f"{base}/#/payment/result?status={outcome}{suffix}")


class PayRedirectView(APIView):
    """`GET /api/public/pay/<token>/` — what the student's SMS points at.

    Mints a SmartGateway session on the spot and 302s to the hosted
    payment page. Deliberately indirect: the bank's page expires, this
    URL doesn't, so the same SMS still works days later.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, token):
        payment_request = (
            PaymentRequest.objects
            .select_related(
                "lead", "lead__campus",
                "installment", "installment__enrollment",
                "installment__enrollment__student",
            )
            .filter(token=token)
            .first()
        )
        if payment_request is None:
            return _result_redirect("notfound")
        purpose = payment_request.purpose

        if payment_request.status == PaymentRequest.Status.PAID:
            return _result_redirect("alreadypaid", token, purpose)
        if payment_request.status == PaymentRequest.Status.CANCELLED:
            return _result_redirect("cancelled", token, purpose)

        if not gateway_usable(payment_request.gateway, payment_request.account):
            logger.error(
                "payments: pay link opened for request %s but %s is not "
                "usable for account %r (missing: %s).",
                payment_request.pk, payment_request.gateway,
                payment_request.account,
                ", ".join(gateway_missing_settings(
                    payment_request.gateway, payment_request.account,
                )) or "the master switch",
            )
            return _result_redirect("unavailable", token, purpose)

        try:
            order = start_or_resume_order(payment_request)
        except PaymentGatewayError as e:
            logger.warning(
                "payments: could not start order for request %s: %s",
                payment_request.pk, e,
            )
            return _result_redirect("unavailable", token, purpose)

        return redirect(order.payment_page_url)


class PayReturnView(APIView):
    """`GET/POST /api/public/pay/<token>/return/` — SmartGateway's return_url.

    A browser redirect is not evidence of payment (the payer can close
    the tab, or forge the hop), so this never trusts its own parameters:
    it re-reads the order from `/orders/{id}` and reports whatever that
    says. The webhook remains the primary settlement path; this just
    means the student sees the right screen immediately.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, token):
        return self._handle(request, token)

    def post(self, request, token):
        return self._handle(request, token)

    def _handle(self, request, token):
        payment_request = (
            PaymentRequest.objects
            .select_related(
                "lead", "installment", "installment__enrollment",
                "installment__enrollment__student",
            )
            .filter(token=token)
            .first()
        )
        if payment_request is None:
            return _result_redirect("notfound")
        purpose = payment_request.purpose

        order = payment_request.orders.order_by("-created_on").first()
        if order is None:
            return _result_redirect("unknown", token, purpose)

        # SmartGateway signs these params with the RESPONSE_KEY, so unlike
        # a bare redirect they can actually be trusted. We still prefer a
        # fresh read of the order below — a signed "CHARGED" can still be
        # followed by a failed capture — but a valid signature gives us
        # something to fall back on if that read fails.
        params = {
            k: v for k, v in
            {**request.GET.dict(), **_form_params(request)}.items()
        }
        is_razorpay = payment_request.gateway == routing.GATEWAY_RAZORPAY
        if is_razorpay:
            # Razorpay's callback: razorpay_payment_link_status is "paid"
            # on success; mapped onto our vocabulary for the fallback below.
            signed_ok = razorpay.verify_callback_signature(
                params, payment_request.account,
            )
            signed_status = razorpay.LINK_STATUS_MAP.get(
                str(params.get("razorpay_payment_link_status") or "").lower(), "",
            )
            has_signature = bool(params.get("razorpay_signature"))
            # The payer may have paid an older link still open in a tab;
            # settle the one the callback names, not merely the newest.
            named = payment_request.orders.filter(
                order_id=params.get("razorpay_payment_link_reference_id") or "",
            ).first()
            if named is not None:
                order = named
        else:
            signed_ok = (
                verify_return_signature(params, payment_request.account)
                if params else False
            )
            signed_status = str(params.get("status") or "").upper()
            has_signature = bool(params.get("signature"))
        if has_signature and not signed_ok:
            # Someone hand-edited the redirect, or RESPONSE_KEY is wrong.
            # Not fatal — we re-read the order anyway — but it should
            # never happen in a healthy integration.
            logger.warning(
                "payments: return_url signature did NOT validate for %s "
                "(order %s). Check %s.",
                token, order.order_id,
                f"RAZORPAY_{payment_request.account}_KEY_SECRET" if is_razorpay
                else "SMARTGATEWAY_RESPONSE_KEY",
            )

        try:
            order = reconcile_order(order)
        except PaymentGatewayError as e:
            logger.warning(
                "payments: return_url reconcile failed for %s: %s",
                order.order_id, e,
            )
            # Fall back to the signed status when we have one — it is
            # authenticated, just possibly not the final word.
            if signed_ok:
                if signed_status in PaymentOrder.PAID_STATUSES:
                    return _result_redirect("success", token, purpose)
                if signed_status in PaymentOrder.TERMINAL_STATUSES:
                    return _result_redirect("failed", token, purpose)
            # The payment may well have succeeded — the webhook or the
            # reconcile cron will settle it. Don't tell the student it
            # failed.
            return _result_redirect("pending", token, purpose)

        if order.is_paid:
            return _result_redirect("success", token, purpose)
        if order.is_terminal:
            return _result_redirect("failed", token, purpose)
        return _result_redirect("pending", token, purpose)


class SmartGatewayWebhookView(APIView):
    """POST target for SmartGateway's webhook.

    Answers 200 for anything it has durably recorded — including events
    it chose to skip and events that failed to apply — because a non-2xx
    makes SmartGateway retry, and retrying won't fix a payload we've
    already stored. Only bad credentials or an unparseable body get a 4xx.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        if not check_webhook_auth(request.headers.get("Authorization", "")):
            logger.warning(
                "payments: rejected SmartGateway webhook with bad/missing "
                "Basic credentials.",
            )
            return Response(
                {"detail": "Invalid credentials."},
                status=http.HTTP_401_UNAUTHORIZED,
            )

        try:
            body = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            return Response(
                {"detail": f"Malformed JSON: {e}"},
                status=http.HTTP_400_BAD_REQUEST,
            )
        if not isinstance(body, dict):
            return Response(
                {"detail": "Expected a JSON object."},
                status=http.HTTP_400_BAD_REQUEST,
            )

        # SmartGateway stamps `id` on every event; fall back to a
        # composite so a payload missing it still can't be applied twice.
        content_order = (body.get("content") or {}).get("order") or {}
        event_id = str(
            body.get("id")
            or f"{body.get('event_name')}:{content_order.get('order_id')}:"
               f"{body.get('date_created')}",
        )

        event = process_webhook_event(event_id=event_id, body=body)
        return Response(
            {"status": event.status, "event_id": event.event_id},
            status=http.HTTP_200_OK,
        )


class PaymentRequestListView(APIView):
    """Payment requests for one lead — `?lead=<id>`.

    Read-only: requests are raised as a side effect of sending a fee
    link, never directly from the UI.
    """

    permission_classes = [IsAuthenticated, CanViewPaymentRequests]

    def get(self, request):
        qs = PaymentRequest.objects.select_related("lead").prefetch_related(
            "orders",
        )
        lead_id = request.query_params.get("lead")
        if lead_id:
            qs = qs.filter(lead_id=lead_id)
        purpose = request.query_params.get("purpose")
        if purpose:
            qs = qs.filter(purpose=purpose)
        return Response(PaymentRequestSerializer(qs[:100], many=True).data)


class PaymentRequestReconcileView(APIView):
    """Re-read this request's latest order from SmartGateway.

    The manual escape hatch for a webhook that never arrived — a
    counsellor can force the check instead of waiting on support.
    """

    permission_classes = [IsAuthenticated, CanReconcilePayments]

    def post(self, request, pk):
        payment_request = PaymentRequest.objects.filter(pk=pk).first()
        if payment_request is None:
            return Response(
                {"detail": "Payment request not found."},
                status=http.HTTP_404_NOT_FOUND,
            )

        order = payment_request.orders.order_by("-created_on").first()
        if order is None:
            return Response(
                {"detail": "The student has not opened the payment link yet, "
                           "so there is nothing to check."},
                status=http.HTTP_409_CONFLICT,
            )
        try:
            reconcile_order(order)
        except PaymentGatewayError as e:
            return Response(
                {"detail": str(e)}, status=http.HTTP_502_BAD_GATEWAY,
            )
        payment_request.refresh_from_db()
        return Response(PaymentRequestSerializer(payment_request).data)


class PaymentRequestReceiptPdfView(APIView):
    """`GET /api/payments/requests/<pk>/receipt/pdf/` — the receipt for a
    paid request, whatever it paid for (see `receipts`). 404 until the
    request is settled."""

    permission_classes = [IsAuthenticated, CanViewPaymentRequests]

    def get(self, request, pk):
        from django.http import Http404

        from .receipts import payer_name, pdf_response, receipt_pdf_for_request

        pr = (
            PaymentRequest.objects
            .select_related("lead", "lead__campus", "lead__program",
                            "student", "paid_order")
            .filter(pk=pk)
            .first()
        )
        if pr is None:
            raise Http404
        found = receipt_pdf_for_request(pr)
        if found is None:
            return Response({"detail": "No receipt yet — the payment is not settled."},
                            status=http.HTTP_404_NOT_FOUND)
        return pdf_response(*found, payer=payer_name(pr))


class PublicPaymentReceiptView(APIView):
    """`GET /api/public/pay/<token>/receipt/` — the payer downloads their
    own receipt from the result page.

    The token is the same unguessable UUID the pay link itself carries,
    so holding it already means holding the payment; nothing more is
    revealed than the emailed receipt.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, token):
        from .receipts import payer_name, pdf_response, receipt_pdf_for_request

        pr = (
            PaymentRequest.objects
            .select_related("lead", "lead__campus", "lead__program",
                            "student", "paid_order")
            .filter(token=token)
            .first()
        )
        found = receipt_pdf_for_request(pr) if pr is not None else None
        if found is None:
            return Response({"detail": "No receipt is available for this payment."},
                            status=http.HTTP_404_NOT_FOUND)
        return pdf_response(*found, payer=payer_name(pr))


class PublicPaymentApplicationView(APIView):
    """`GET /api/public/pay/<token>/application/` — the application form
    to offer on the result page once the application fee is paid.

    404 until the fee is settled (the page retries). `application_token`
    is "" when there is no form to offer: already submitted, closed by
    the counsellor, or expired. A submitted form is withheld because it
    shows personal details (Aadhaar, address, parents) that a pay link,
    which people forward to whoever is paying, must not open.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, token):
        from apps.admissions.public_views import _resolve_lead
        from apps.leads.send_links import _ensure_token

        pr = (
            PaymentRequest.objects
            .select_related("lead", "lead__promoted_student")
            .filter(
                token=token, purpose=PaymentRequest.Purpose.APPLICATION_FEE,
                status=PaymentRequest.Status.PAID,
                lead__application_fee_paid_at__isnull=False,
            )
            .first()
        )
        if pr is None:
            return Response({"detail": "This payment is not confirmed yet."},
                            status=http.HTTP_404_NOT_FOUND)
        lead = pr.lead
        if (lead.application_locked_for_student
                or getattr(lead, "promoted_student", None) is not None):
            return Response({"application_token": ""})
        if lead.application_token is None:
            _ensure_token(lead)
        try:
            _resolve_lead(lead.application_token)
        except Http404:  # link expired
            return Response({"application_token": ""})
        return Response({"application_token": str(lead.application_token)})


class SmartGatewayStatusView(APIView):
    """Whether the gateway is configured, and in which mode.

    Lets the UI show "SmartGateway: sandbox" next to the fee-link button
    so nobody mistakes a test payment for a real one.
    """

    # Merchant / account configuration is for the staff who send fee
    # links, not every login (students included).
    permission_classes = [IsAuthenticated, CanViewPaymentRequests]

    def get(self, request):
        enabled = is_enabled()
        gaps = missing_settings()
        return Response({
            "enabled": enabled,
            # Switched on but unusable — the UI calls this out rather than
            # looking identical to a deliberate opt-out.
            "misconfigured": bool(
                getattr(settings, "SMARTGATEWAY_ENABLED", False) and gaps,
            ),
            "missing_settings": gaps,
            "mode": ("sandbox" if is_sandbox() else "production") if enabled else None,
            "webhook_configured": bool(
                getattr(settings, "SMARTGATEWAY_WEBHOOK_USERNAME", "")
                and getattr(settings, "SMARTGATEWAY_WEBHOOK_PASSWORD", ""),
            ),
            "autosend_application_link": bool(
                getattr(settings, "SMARTGATEWAY_AUTOSEND_APPLICATION_LINK", False),
            ),
            # One row per settlement account, so "why can't this JDSD
            # student pay?" is answerable without shelling into the box.
            "accounts": [
                {
                    "key": key,
                    "label": meta["label"],
                    "bank_account": meta["bank_account"],
                    "enabled": is_enabled(key),
                    "missing_settings": missing_settings(key),
                    "routes_by_reference_id": bool(
                        merchant_config(key).gateway_reference_id,
                    ),
                }
                for key, meta in routing.ACCOUNTS.items()
            ],
            "routes": routing.routes(),
            "razorpay": {
                "enabled": bool(getattr(settings, "RAZORPAY_ENABLED", False)),
                # Same shape as SmartGateway's rows: each Razorpay account
                # is its own merchant with its own keys and webhook secret.
                "accounts": [
                    {
                        "key": key,
                        "label": routing.account_label(key),
                        "enabled": razorpay.is_enabled(key),
                        "missing_settings": razorpay.missing_settings(key),
                        "mode": (
                            ("test" if razorpay.is_test_mode(key) else "live")
                            if razorpay.is_enabled(key) else None
                        ),
                        "webhook_configured": bool(
                            razorpay.account_config(key).webhook_secret,
                        ),
                    }
                    for key in razorpay.configured_accounts()
                ],
            },
        })


class RazorpayWebhookView(APIView):
    """`POST /api/public/razorpay/webhook/` — Razorpay's webhook.

    Authenticated by `X-Razorpay-Signature`, an HMAC of the raw body with
    the dashboard's webhook secret. Same answering rule as SmartGateway's:
    200 for anything durably recorded, 4xx only for a bad signature or an
    unparseable body.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        raw = request.body
        if not razorpay.verify_webhook_signature(
            raw, request.headers.get("X-Razorpay-Signature", ""),
        ):
            logger.warning(
                "payments: rejected Razorpay webhook with a bad/missing "
                "signature (or no RAZORPAY_*_WEBHOOK_SECRET set).",
            )
            return Response(
                {"detail": "Invalid signature."},
                status=http.HTTP_401_UNAUTHORIZED,
            )
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            return Response(
                {"detail": f"Malformed JSON: {e}"},
                status=http.HTTP_400_BAD_REQUEST,
            )
        if not isinstance(body, dict):
            return Response(
                {"detail": "Expected a JSON object."},
                status=http.HTTP_400_BAD_REQUEST,
            )

        link = ((body.get("payload") or {}).get("payment_link") or {}).get("entity") or {}
        event_id = (
            request.headers.get("X-Razorpay-Event-Id")
            or f"{body.get('event')}:{link.get('id')}:{body.get('created_at')}"
        )
        event = process_razorpay_webhook(event_id=event_id, body=body)
        return Response(
            {"status": event.status, "event_id": event.event_id},
            status=http.HTTP_200_OK,
        )
