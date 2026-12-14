"""Our own short links for SMS: `api.dkul.in/p/<code>` opens a fee
payment, `api.dkul.in/a/<code>` opens a lead's application form.

Operators silently drop the fee SMS when the link starts with `https://`
or sits on a public shortener such as tinyurl (BulkSMS still reports
success; found by test sends, 2026-12-14). So an SMS carries a bare-domain
link on our own host. Keep it short: a DLT variable is commonly limited to
30 characters. The fixed parts (`<api host>/p/` and `<api host>/a/`) are
what gets registered on the DLT portal, so don't rename them.
"""

from __future__ import annotations

import secrets

from django.db import IntegrityError, transaction

from .errors import PaymentGatewayError
from .manual import clean_amount
from .models import PaymentRequest
from .services import _public_api_base

#: Lower-case only (MySQL compares case-insensitively), no look-alikes.
_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
_CODE_LENGTH = 8


def _sms_base() -> str:
    """This API's host with no scheme, e.g. `api.dkul.in`."""
    return _public_api_base().split("://", 1)[-1]


def _ensure_code(obj, field: str) -> str:
    """`obj`'s code in `field`, created on first use. Resends reuse it."""
    for _ in range(5):
        if getattr(obj, field):
            return getattr(obj, field)
        code = "".join(secrets.choice(_ALPHABET) for _ in range(_CODE_LENGTH))
        try:
            with transaction.atomic():
                # Conditional, so two simultaneous sends agree on one code.
                type(obj).objects.filter(
                    pk=obj.pk, **{f"{field}__isnull": True},
                ).update(**{field: code})
        except IntegrityError:
            continue  # code already taken by another row
        obj.refresh_from_db(fields=[field])
    if getattr(obj, field):
        return getattr(obj, field)
    raise RuntimeError("Could not allocate a short link code.")


def sms_pay_url(payment_request: PaymentRequest) -> str:
    return f"{_sms_base()}/p/{_ensure_code(payment_request, 'short_code')}"


def sms_application_url(lead) -> str:
    """Short link to the lead's application form. Raises `ValueError`
    when this API's public address is not configured."""
    try:
        base = _sms_base()
    except PaymentGatewayError as e:
        raise ValueError(f"Cannot build the application link: {e}") from e
    return f"{base}/a/{_ensure_code(lead, 'application_short_code')}"


def sms_manual_url(institute_key: str, *, amount="") -> str:
    """Short link to the manual-payment page; amount 0 = not known."""
    return f"{_sms_base()}/p/{institute_key.lower()}/{clean_amount(amount) or 0}"
