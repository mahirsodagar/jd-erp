"""Send-link / send-message helpers used by the leads "Send" actions.

These wrap `apps.notifications.services.queue_notification` so the
intent always lands in `NotificationDispatchLog`, and ALSO write a
`LeadCommunication` row so the activity timeline shows what was sent.

Per-institute payment account details (UPI VPA + bank) live in
``settings.INSTITUTE_PAYMENT_DETAILS``, keyed by the institute code
(``JDIFT`` / ``JDSD``). Override per environment via ``.env``.
"""

from __future__ import annotations

import io
import logging
import uuid
from urllib.parse import quote

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.utils import timezone

from apps.notifications.context import lead_vars
from apps.notifications.services import queue_notification

from .models import Lead, LeadCommunication

logger = logging.getLogger("apps.leads")

#: Institutes whose application fee is paid at the college and recorded by
#: the counsellor: no fee link is sent (client, 2026-12-21). Links sent
#: before that still work, so the payment routes stay in place.
FEE_AT_COLLEGE_INSTITUTES = {"JDIFT"}


# --- Dispatch-status helpers ------------------------------------------------

def _sms_result(log) -> dict:
    """Flatten a queued SMS dispatch log into the API fields the UI reads.

    `queue_notification` returns a NotificationDispatchLog whose status is
    already SENT / FAILED (SMS dispatches synchronously) — surface it so
    the counsellor sees the real outcome, not a static "queued". On the
    off chance a ScheduledNotification comes back (future fire_at), report
    it as QUEUED with no error.
    """
    return {
        "sms_log_id": getattr(log, "id", None),
        "sms_status": getattr(log, "status", "QUEUED"),
        "sms_error": getattr(log, "error", "") or "",
    }


def _wa_result(log) -> dict:
    """Flatten the WhatsApp leg into the API fields the UI reads.

    WhatsApp dispatches synchronously through XIRCLS, so the log status is
    already SENT / FAILED. While `WHATSAPP_ENABLED` is off the row stays
    QUEUED (nothing sent) — surfaced here as status=QUEUED, no error.
    """
    return {
        "wa_log_id": getattr(log, "id", None),
        "wa_status": getattr(log, "status", "QUEUED"),
        "wa_error": getattr(log, "error", "") or "",
    }


def _email_result(log) -> dict:
    """Flatten the email leg. `log` is None when the lead has no email."""
    if log is None:
        return {"email_log_id": None, "email_sent": False, "email_error": ""}
    sent = getattr(log, "status", "") == "SENT"
    return {
        "email_log_id": getattr(log, "id", None),
        "email_sent": sent,
        "email_error": "" if sent else (getattr(log, "error", "") or ""),
    }


def _sent_to(lead: Lead, what: str) -> str:
    """One-line reason for the lead's Communications log — the client
    (2026-11-25) does not want the whole template body repeated there."""
    targets = [t for t in (lead.phone and f"SMS {lead.phone}",
                           lead.email and f"email {lead.email}") if t]
    return f"{what} sent via " + (" and ".join(targets) or "no contact on file") + "."


def _first_name(full_name: str) -> str:
    """First whitespace-delimited token of a name, for SMS greetings.

    "Disha Jivani" -> "Disha", "Jethva Hemangi" -> "Jethva". Falls back to
    the whole value when there's no space (single name) or it's blank.
    """
    parts = (full_name or "").split()
    return parts[0] if parts else (full_name or "")


# --- Institute lookup -------------------------------------------------------

def lead_institute_key(lead: Lead) -> str:
    """The institute code the Send box mails for — the one owning the
    lead's program (2026-11-26: the Institute dropdown on the lead page
    was removed; the program decides). Raises ValueError when the program
    has no owning institute (legacy rows), so the caller can say so."""
    program = lead.program if lead.program_id else None
    code = (getattr(getattr(program, "institute", None), "code", "") or "").strip()
    if not code:
        name = getattr(program, "name", "") or "this lead's program"
        raise ValueError(
            f"{name} has no owning institute in Programs master — set it "
            "there first; the institute (and its payment details) follow "
            "the program.",
        )
    return code


def _payment_details(institute_key: str) -> dict:
    """Return UPI / bank details for the institute. Raises if not configured."""
    cfg = getattr(settings, "INSTITUTE_PAYMENT_DETAILS", {})
    if institute_key not in cfg:
        raise ValueError(
            f"No INSTITUTE_PAYMENT_DETAILS entry for '{institute_key}'. "
            f"Configure it in settings/env. Known keys: {list(cfg.keys())}.",
        )
    return cfg[institute_key]


def _application_fee_for_lead(lead: Lead, payment: dict) -> str:
    """Resolve the application-fee amount to print on the fee link email.

    Lookup order:
      1. Active FeeTemplate matching (campus, program) — pick the most
         recent if several years exist (lead has no academic_year FK).
      2. Static `default_amount` from settings.INSTITUTE_PAYMENT_DETAILS,
         used only as a last-resort fallback so the email can still go.
      3. Empty string — UPI URI then drops the amount and the student
         types it in their app.
    """
    from apps.leads.fee_lookup import application_fee_for

    fee = application_fee_for(lead)
    if fee is not None:
        return str(fee)
    return str(payment.get("default_amount") or "")


# --- Token plumbing for the public application form ------------------------

def _ensure_token(lead: Lead) -> uuid.UUID:
    """Generate or reuse the lead's application token. Reuses the existing
    one if present so resending gives the same link."""
    # Conditional, so the auto-send and the payment success page asking at
    # the same moment agree on one token.
    Lead.objects.filter(pk=lead.pk, application_token__isnull=True).update(
        application_token=uuid.uuid4(),
    )
    Lead.objects.filter(pk=lead.pk).update(
        application_token_sent_at=timezone.now(),
    )
    lead.refresh_from_db(
        fields=["application_token", "application_token_sent_at"],
    )
    return lead.application_token


# --- Application form link --------------------------------------------------

def send_application_link(*, lead: Lead, institute_key: str, actor=None) -> dict:
    """Queue SMS + email with the application form link, log a
    `LeadCommunication` row.

    Gated: the application fee MUST be marked paid first. Counsellors
    use `send_fee_link` to email payment instructions, then mark the
    fee paid via the leads API once it's received in the bank.
    """
    if lead.application_fee_paid_at is None:
        raise ValueError(
            "Application fee must be marked paid before the application "
            "link can be sent. Use 'Send Fee Link' first, collect the "
            "payment, then mark it paid on the lead.",
        )

    from apps.payments.short_links import sms_application_url

    payment = _payment_details(institute_key)
    institute_label = payment["payee_name"]

    token = _ensure_token(lead)
    base = getattr(settings, "FRONTEND_BASE_URL", "https://erp.dkul.in").rstrip("/")
    long_url = f"{base}/#/apply/{token}"
    # SMS: bare domain, the form operators let through. Everywhere else
    # the same link with https:// so it is always tappable.
    sms_url = sms_application_url(lead)
    short_url = f"https://{sms_url}"

    first_name = _first_name(lead.name)
    email_subject = f"JD Student Application Link : {lead.name}"

    sms_log = queue_notification(
        template_key="lead.application_link.sms",
        recipient=lead.phone,
        context={"name": first_name, "url": sms_url},
        related=lead,
    )
    # WhatsApp leg — same recipient/link as the SMS. Routed through XIRCLS
    # (trigger "application_form"); stays QUEUED until WHATSAPP_ENABLED
    # is on, so this never breaks the SMS/email send if WhatsApp is off.
    wa_log = queue_notification(
        template_key="lead.application_link.wa",
        recipient=lead.phone,
        context={"name": first_name, "url": short_url},
        related=lead,
    )
    email_log = None
    if lead.email:
        # Template `lead.application_link.email` (Communication → System
        # Emails); variables from the shared lead builder + the link.
        email_log = queue_notification(
            template_key="lead.application_link.email",
            recipient=lead.email,
            context={
                **lead_vars(lead),
                "Application_Form_Link": long_url,
                "Institute_Name": institute_label,
                **_reply_context(lead),
            },
            related=lead,
        )

    comm = LeadCommunication.objects.create(
        lead=lead,
        type=LeadCommunication.Type.SMS,
        subject=email_subject,
        message=_sent_to(lead, "Application form link"),
        sent_at=timezone.now(),
        logged_by=actor,
    )

    return {
        **_sms_result(sms_log),
        **_wa_result(wa_log),
        **_email_result(email_log),
        "communication_id": comm.id,
        "url": long_url,
        "short_url": short_url,
        "institute": institute_label,
    }


# --- Fee instructions email + SMS notice -----------------------------------

def _upi_deeplink(*, vpa: str, payee_name: str, amount: str, note: str) -> str:
    """Build a UPI intent URI per NPCI spec.

    Most Indian UPI apps will scan the QR built from this URI and
    pre-fill payee + amount.
    """
    parts = [
        f"pa={quote(vpa)}",
        f"pn={quote(payee_name)}",
        f"cu=INR",
    ]
    if amount:
        parts.append(f"am={quote(str(amount))}")
    if note:
        parts.append(f"tn={quote(note)}")
    return "upi://pay?" + "&".join(parts)


def _qr_png_bytes(uri: str) -> bytes:
    """Render the UPI URI as a PNG QR. Uses `qrcode[pil]` (already in reqs)."""
    import qrcode

    img = qrcode.make(uri)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _fee_email_html(*, lead: Lead, payment: dict, amount: str, qr_cid: str) -> str:
    """Inline-styled HTML so it survives most mail clients."""
    amount_line = (
        f'<p style="margin: 4px 0 0 0; font-size: 13px;">Amount: '
        f'<strong>&#8377;{amount}</strong></p>'
        if amount
        else ""
    )
    return f"""\
<!doctype html>
<html><body style="font-family: Arial, sans-serif; color: #1f2937; max-width: 560px;">
<p>Dear {lead.name},</p>

<p>Thank you for choosing <strong>{payment['payee_name']}</strong>.
To complete your application, please pay the application fee using
any of the options below.</p>

<table style="border-collapse: collapse; margin-top: 16px;">
  <tr>
    <td style="padding-right: 24px; vertical-align: top;">
      <p style="margin: 0 0 4px 0; font-weight: 600;">Scan to pay (any UPI app)</p>
      <img src="cid:{qr_cid}" alt="UPI QR" style="width: 220px; height: 220px; border: 1px solid #e5e7eb; border-radius: 8px;">
      <p style="margin: 8px 0 0 0; font-size: 13px;">UPI ID: <strong>{payment['vpa']}</strong></p>
      {amount_line}
    </td>
    <td style="vertical-align: top;">
      <p style="margin: 0 0 4px 0; font-weight: 600;">Bank transfer (NEFT / RTGS / IMPS)</p>
      <table style="font-size: 13px; border-collapse: collapse;">
        <tr><td style="padding: 2px 12px 2px 0; color: #6b7280;">Account name</td><td style="padding: 2px 0;">{payment['ac_name']}</td></tr>
        <tr><td style="padding: 2px 12px 2px 0; color: #6b7280;">Account no</td><td style="padding: 2px 0; font-family: monospace;">{payment['ac_no']}</td></tr>
        <tr><td style="padding: 2px 12px 2px 0; color: #6b7280;">IFSC</td><td style="padding: 2px 0; font-family: monospace;">{payment['ifsc']}</td></tr>
        <tr><td style="padding: 2px 12px 2px 0; color: #6b7280;">Bank</td><td style="padding: 2px 0;">{payment['bank']}</td></tr>
        <tr><td style="padding: 2px 12px 2px 0; color: #6b7280;">Branch</td><td style="padding: 2px 0;">{payment['branch']}</td></tr>
      </table>
    </td>
  </tr>
</table>

<p style="margin-top: 20px;">After paying, please reply to this email with
the payment reference (UPI transaction ID / bank reference number) so
we can verify and send your application form link.</p>

<p style="margin-top: 24px;">With Regards,<br>JD Admissions Team</p>
</body></html>
"""


def _fee_email_text(*, lead: Lead, payment: dict, amount: str) -> str:
    """Plain-text fallback for clients that won't render HTML."""
    fee_phrase = (
        f"the application fee of Rs.{amount}"
        if amount
        else "the application fee"
    )
    return (
        f"Dear {lead.name},\n\n"
        f"Thank you for choosing {payment['payee_name']}. To complete "
        f"your application, please pay {fee_phrase} using any of the "
        f"options below.\n\n"
        f"UPI\n"
        f"  UPI ID: {payment['vpa']}\n"
        f"  Payee:  {payment['payee_name']}\n\n"
        f"Bank transfer\n"
        f"  Account name: {payment['ac_name']}\n"
        f"  Account no:   {payment['ac_no']}\n"
        f"  IFSC:         {payment['ifsc']}\n"
        f"  Bank:         {payment['bank']}\n"
        f"  Branch:       {payment['branch']}\n\n"
        f"After paying, please reply with the transaction / reference "
        f"number so we can verify and send your application form link.\n\n"
        f"With Regards,\nJD Admissions Team"
    )


def _manual_fee_link_url(institute_key: str, amount: str) -> str:
    """Our own manual-payment page (UPI QR + bank details) with the
    application fee pre-filled — see `apps.payments.manual`.

    The manually-reconciled flow. Still the fallback whenever the gateway
    is off or a payment request can't be raised. Raises `ValueError`
    when it can't be built (no payment details for the institute, or the
    public origin of this API is not configured).
    """
    from apps.payments.manual import manual_pay_url

    return manual_pay_url(institute_key, amount=amount, purpose="Application fee")


def _fee_link_url(*, lead: Lead, institute_key: str, payment: dict, actor=None):
    """Resolve the URL to put in the fee SMS / WhatsApp / email.

    Prefers a per-lead gateway pay link (HDFC SmartGateway / Razorpay,
    per `apps.payments.routing`), because that is what makes the payment
    self-reconciling: the gateway webhooks back to us and the lead's
    `application_fee_paid_at` is stamped without anyone keying it in.
    Falls back to our manual-payment page (UPI QR / bank details,
    manually reconciled) when the fee has no online route, the gateway
    is switched off, or the request can't be raised — a gateway outage
    must never block a counsellor from sending payment instructions.

    Either way the URL points at OUR public endpoints, not at the bank:
    gateway payment-page sessions expire, and a lead may pay days after
    the SMS lands. See apps.payments.models for the full reasoning.

    Returns `(url, payment_request_or_None)`.
    """
    from apps.payments import routing
    from apps.payments.errors import PaymentGatewayError
    from apps.payments.services import (
        NoOnlineRoute, application_fee_request_for, pay_url_for,
        payable_route,
    )

    amount = _application_fee_for_lead(lead, payment)

    # Which bank account this fee settles into decides which merchant
    # credentials apply — see apps.payments.routing.
    try:
        payable_route(
            routing.route_for_lead(lead, institute_key),
            f"the application fee of lead {lead.id}",
        )
    except NoOnlineRoute as e:
        # By design (no rule for this fee, or its gateway is switched off
        # here), not a fault — the manual link is the intended outcome.
        logger.info("leads: %s Sending the manual fee link.", e)
        return _manual_fee_link_url(institute_key, amount), None
    except PaymentGatewayError as e:
        # Switched on but broken for this account. Falls back safely, but
        # is a misconfiguration someone needs to see.
        logger.error("leads: %s Sending the manual fee link instead.", e)
        return _manual_fee_link_url(institute_key, amount), None

    try:
        payment_request = application_fee_request_for(
            lead=lead,
            amount=amount or None,
            description=f"Application fee — {payment['payee_name']}",
            actor=actor,
            institute_key=institute_key,
        )
    except PaymentGatewayError as e:
        logger.warning(
            "leads: gateway request failed for lead %s (%s) — "
            "falling back to the manual fee link.", lead.id, e,
        )
        return _manual_fee_link_url(institute_key, amount), None

    return pay_url_for(payment_request), payment_request


# Institute name in the fee-link SMS, same as the legacy `sendfeelink.php`.
# A DLT {#var#} holds at most 30 characters, so the full payee name
# ("JD Institute of Fashion Technology", 34) gets the SMS dropped.
_FEE_LINK_SHORT_NAMES = {"JDIFT": "JD Institute", "JDSD": "JD School"}


def send_fee_link(*, lead: Lead, institute_key: str, actor=None) -> dict:
    """Send the fee-payment link to the lead by both SMS and email.

    Matches `send_application_link`'s pattern: both legs go through
    `queue_notification(...)` (so they land in the dispatch log and use
    the registered templates), and both reference the same URL from
    `_fee_link_url`. The SMS body matches the legacy PHP DLT-approved
    wording (template_id 1307168958796572350).
    """
    payment = _payment_details(institute_key)
    institute_label = payment["payee_name"]
    short_name = (
        payment.get("short_name")
        or _FEE_LINK_SHORT_NAMES.get(institute_key, institute_label)
    )

    url, payment_request = _fee_link_url(
        lead=lead, institute_key=institute_key, payment=payment, actor=actor,
    )

    # SMS — verbatim DLT wording from PHP (`sendfeelink.php`). The link is
    # our own short one without https://, the form operators let through
    # (see payments.short_links). WhatsApp, email and the API response
    # keep the full URL.
    from apps.payments.short_links import sms_manual_url, sms_pay_url
    sms_url = (
        sms_pay_url(payment_request) if payment_request
        else sms_manual_url(
            institute_key, amount=_application_fee_for_lead(lead, payment),
        )
    )
    sms_body = (
        f"Dear student, Greetings of the day! Thank you for choosing "
        f"{short_name} for your Design/Art/Media course. Click the "
        f"following link {sms_url} to pay your fees and complete the "
        f"admission process. Best Regards JD Admissions Team"
    )
    sms_log = queue_notification(
        template_key="lead.fee_link.sms",
        recipient=lead.phone,
        context={
            # First name only for the SMS greeting. The current DLT body
            # greets "Dear student" (no name), so this has no visible
            # effect today — it keeps the fee-link SMS correct if the
            # template is ever swapped for a name-bearing one.
            "name": _first_name(lead.name), "url": sms_url,
            "institute": institute_label, "short_name": short_name,
        },
        related=lead,
    )

    # WhatsApp leg — same recipient/link as the SMS. Routed through XIRCLS
    # (trigger from XIRCLS_WA_TRIGGERS["lead.fee_link.wa"]). Dormant until
    # that trigger is filled in settings, so it never breaks SMS/email.
    wa_log = queue_notification(
        template_key="lead.fee_link.wa",
        recipient=lead.phone,
        context={
            "name": _first_name(lead.name), "url": url,
            "institute": institute_label, "short_name": short_name,
        },
        related=lead,
    )

    # Email — template `lead.fee_link.email` (Communication → System
    # Emails), routed through the dispatcher like the SMS/WA legs.
    email_subject = f"{institute_label} — Application fee payment link"
    email_log = None
    if lead.email:
        email_log = queue_notification(
            template_key="lead.fee_link.email",
            recipient=lead.email,
            context={
                **lead_vars(lead),
                "Payment_Link": url,
                "Institute_Name": institute_label,
                **_reply_context(lead),
            },
            related=lead,
        )

    comm = LeadCommunication.objects.create(
        lead=lead,
        type=LeadCommunication.Type.SMS,
        subject=email_subject,
        message=_sent_to(lead, "Application fee payment link"),
        sent_at=timezone.now(),
        logged_by=actor,
    )

    lead.fee_link_sent_at = timezone.now()
    lead.save(update_fields=["fee_link_sent_at"])

    return {
        **_sms_result(sms_log),
        **_wa_result(wa_log),
        **_email_result(email_log),
        "communication_id": comm.id,
        "url": url,
        "institute": institute_label,
        # Non-null only when the URL above is a SmartGateway pay link,
        # i.e. when this payment will reconcile itself. The UI keys the
        # "awaiting payment" badge off this.
        "payment_request_id": getattr(payment_request, "id", None),
        "payment_token": str(getattr(payment_request, "token", "") or ""),
        "gateway": payment_request.gateway if payment_request else "manual",
        "amount": str(getattr(payment_request, "amount", "") or ""),
    }


# Kept for any callers that still want a rich UPI/QR HTML email — not
# wired into send_fee_link any more. Use this directly when you need
# the embedded QR + bank-transfer block.
def send_fee_payment_instructions_email(
    *, lead: Lead, institute_key: str, actor=None,
) -> dict:
    """Rich HTML email with UPI deeplink, QR code, and bank-transfer
    details. Use this when a counsellor wants the student to have full
    payment-method options instead of just a short URL."""
    payment = _payment_details(institute_key)
    institute_label = payment["payee_name"]
    amount = _application_fee_for_lead(lead, payment)

    if not lead.email:
        raise ValueError("Lead has no email on file.")

    upi_uri = _upi_deeplink(
        vpa=payment["vpa"],
        payee_name=payment["payee_name"],
        amount=amount,
        note=f"Application fee L{lead.id}",
    )
    qr_bytes = _qr_png_bytes(upi_uri)
    qr_cid = f"qr-{lead.id}-{int(timezone.now().timestamp())}"

    subject = f"{institute_label} — Application fee payment instructions"
    text_body = _fee_email_text(lead=lead, payment=payment, amount=amount)
    html_body = _fee_email_html(
        lead=lead, payment=payment, amount=amount, qr_cid=qr_cid,
    )

    from apps.notifications.email import resolve_from_email
    from apps.notifications.reply_to import resolve_reply_to

    msg = EmailMultiAlternatives(
        subject=subject,
        body=text_body,
        from_email=resolve_from_email(),
        to=[lead.email],
        reply_to=[resolve_reply_to("lead.fee_link.email", _reply_context(lead))],
    )
    msg.attach_alternative(html_body, "text/html")
    qr_attachment = _build_inline_image(qr_bytes, qr_cid, "fee-qr.png")
    msg.attach(qr_attachment)
    msg.mixed_subtype = "related"

    email_ok = False
    email_err = ""
    try:
        sent = msg.send(fail_silently=False)
        email_ok = bool(sent)
    except Exception as e:
        email_err = f"{type(e).__name__}: {e}"

    comm = LeadCommunication.objects.create(
        lead=lead,
        type=LeadCommunication.Type.EMAIL,
        subject=subject,
        message=(f"Application fee payment instructions (UPI / QR / bank "
                 f"transfer, Rs. {amount}) emailed to {lead.email}."),
        sent_at=timezone.now(),
        logged_by=actor,
    )

    return {
        "email_sent": email_ok,
        "email_error": email_err,
        "communication_id": comm.id,
        "institute": institute_label,
        "amount": amount,
    }


def _build_inline_image(data: bytes, cid: str, filename: str):
    """Wrap PNG bytes as a MIME image with a CID for HTML inline use."""
    from email.mime.image import MIMEImage

    img = MIMEImage(data, _subtype="png")
    img.add_header("Content-ID", f"<{cid}>")
    img.add_header("Content-Disposition", "inline", filename=filename)
    return img


# --- Welcome ----------------------------------------------------------------

# --- Entrance-exam link -----------------------------------------------------

def send_entrance_exam_link(*, attempt, actor=None) -> dict:
    """Email one mapped candidate their tokenized entrance-exam link.

    `attempt` is an `EntranceExamAttempt`. The link carries the attempt's
    `access_token`, so it is per-candidate and must never be forwarded —
    unlike the application link, it is not regenerated on each send.

    Email only: the exam link is long-lived and needs a real browser, and
    there is no DLT-approved SMS template for it.
    """
    lead = attempt.lead
    if not lead.email:
        raise ValueError("Lead has no email on file.")

    exam = attempt.exam
    if exam.status != exam.Status.PUBLISHED:
        raise ValueError(
            f"Exam '{exam.name}' is {exam.status}; publish it before "
            "sending links to candidates.",
        )

    base = getattr(settings, "FRONTEND_BASE_URL", "https://erp.dkul.in").rstrip("/")
    # Hash router — mirrors `examLink()` in the SPA (src/lib/examLink.ts).
    url = f"{base}/#/exam/{attempt.access_token}"

    window_note = (
        f"The exam is open from {timezone.localtime(attempt.start_dt):%d %b %Y, %I:%M %p} "
        f"to {timezone.localtime(attempt.end_dt):%d %b %Y, %I:%M %p}."
    )

    email_log = queue_notification(
        template_key="lead.entrance_exam_link.email",
        recipient=lead.email,
        context={
            **lead_vars(lead),
            "Exam_Name": exam.name,
            "Exam_Link": url,
            "Exam_Duration": str(exam.duration_min),
            "Exam_Window": window_note,
            **_reply_context(lead),
        },
        related=lead,
    )

    comm = LeadCommunication.objects.create(
        lead=lead,
        type=LeadCommunication.Type.EMAIL,
        subject=f"Entrance exam link — {exam.name}",
        message=(
            f"Entrance exam link sent to {lead.email} for '{exam.name}'. "
            f"{window_note}"
        ),
        sent_at=timezone.now(),
        logged_by=actor,
    )

    return {
        **_email_result(email_log),
        "communication_id": comm.id,
        "url": url,
    }


def _reply_context(lead: Lead) -> dict:
    """Reply-To routing for lead mail: the assigned counsellor's address
    (explicit `reply_to`), with the lead's campus so the policy can fall
    back to the campus admissions inbox when no counsellor is set."""
    counsellor = getattr(lead, "assign_to", None)
    return {
        "reply_to": (getattr(counsellor, "email", "") or "").strip(),
        "campus_code": (getattr(lead.campus, "code", "") or "") if lead.campus_id else "",
    }


# Status → (template_key, timeline subject). Fired from
# services.change_status when a lead enters that status; each key has a
# NotificationTemplate row (seeded by migrations / seed command).
STATUS_EMAILS = {
    Lead.Status.INACTIVE: (
        "lead.inactive.email", "We'd love to stay in touch | JD Institute",
    ),
    Lead.Status.NON_RESPONSIVE: (
        "lead.non_responsive.email", "JD Institute | Course Inquiry Follow-up",
    ),
}


def send_status_email(*, lead: Lead, status: str, actor=None):
    """Mail the lead when moved to a status in STATUS_EMAILS and log it on
    the lead timeline. Template vars: First_Name, Course_Name. Never
    raises — a mail failure must not undo the status change."""
    if status not in STATUS_EMAILS or not lead.email:
        return None
    key, subject = STATUS_EMAILS[status]
    try:
        log = queue_notification(
            template_key=key,
            recipient=lead.email,
            context={**lead_vars(lead), **_reply_context(lead)},
            related=lead,
        )
        LeadCommunication.objects.create(
            lead=lead,
            type=LeadCommunication.Type.EMAIL,
            subject=subject,
            message=(f"'{subject}' mail sent to {lead.email} on status "
                     f"change to {status}."),
            sent_at=timezone.now(),
            logged_by=actor,
        )
        return log
    except Exception:  # noqa: BLE001 — log and move on
        import logging
        logging.getLogger(__name__).exception(
            "lead %s: %s mail failed", lead.pk, key,
        )
        return None


def send_welcome_message(*, lead: Lead, actor=None) -> dict:
    if not lead.email:
        raise ValueError("Lead has no email on file.")

    subject = "Welcome Note for New Students and Parents"

    email_log = queue_notification(
        template_key="lead.welcome.email",
        recipient=lead.email,
        context={**lead_vars(lead), **_reply_context(lead)},
        related=lead,
    )

    comm = LeadCommunication.objects.create(
        lead=lead,
        type=LeadCommunication.Type.EMAIL,
        subject=subject,
        message=f"Welcome note emailed to {lead.email}.",
        sent_at=timezone.now(),
        logged_by=actor,
    )

    return {
        "email_log_id": getattr(email_log, "id", None),
        "communication_id": comm.id,
    }


def exam_result_contact(lead) -> str:
    """The {{Contact}} the result mail points candidates at: the lead's
    campus phone, else the institute phone, else the institute email."""
    campus = lead.campus if getattr(lead, "campus_id", None) else None
    phone = (getattr(campus, "phone", "") or "").strip()
    if phone:
        return phone
    program = lead.program if getattr(lead, "program_id", None) else None
    institute = getattr(program, "institute", None) if program is not None else None
    return ((getattr(institute, "phone", "") or "").strip()
            or (getattr(institute, "email", "") or "").strip())


EXAM_RESULT_TEMPLATES = {
    "PASS": "lead.entrance_exam_result.email",
    "FAIL": "lead.entrance_exam_fail.email",
}


def send_entrance_exam_result(*, attempt, actor=None) -> dict | None:
    """Email the Entrance Exam Result to a candidate — once — after staff
    have decided Pass / Fail on the grading page (client 2026-11-26).
    Pass gets the "congratulations on clearing" note, Fail the "regret to
    inform you" note.

    Returns None without sending when no result has been decided, the
    lead has no email, or a result mail already went out. Never raises
    past the dispatch log: a failed send is visible there and the attempt
    stays unmailed so deciding again can retry it.
    """
    if attempt.status != attempt.Status.GRADED or attempt.total_score is None:
        return None
    if attempt.result_mailed_at is not None:
        return None
    template_key = EXAM_RESULT_TEMPLATES.get(attempt.result)
    if template_key is None:
        return None
    exam = attempt.exam
    lead = attempt.lead
    if not lead.email:
        return None

    exam_day = timezone.localdate(attempt.submitted_at or attempt.start_dt)
    email_log = queue_notification(
        template_key=template_key,
        recipient=lead.email,
        context={
            **lead_vars(lead),
            "Exam_Name": exam.name,
            "Exam_Date": exam_day.strftime("%d-%m-%Y"),
            "Score": str(attempt.total_score),
            "Total_Marks": str(exam.total_marks),
            "Contact": exam_result_contact(lead),
            **_reply_context(lead),
        },
        related=lead,
    )
    result = _email_result(email_log)
    if result["email_sent"]:
        attempt.result_mailed_at = timezone.now()
        attempt.save(update_fields=["result_mailed_at", "updated_at"])
        verdict = attempt.get_result_display()
        LeadCommunication.objects.create(
            lead=lead,
            type=LeadCommunication.Type.EMAIL,
            subject=f"Entrance exam result ({verdict}) — {exam.name}",
            message=(
                f"Entrance exam {verdict.lower()} result sent to {lead.email} for "
                f"'{exam.name}' (score {attempt.total_score} / {exam.total_marks})."
            ),
            sent_at=timezone.now(),
            logged_by=actor,
        )
    return result
