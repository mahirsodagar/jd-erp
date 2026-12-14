"""Short pay links in the fee SMS (`<host>/p/<code>`)."""

from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone

from apps.leads.send_links import send_application_link, send_fee_link
from apps.notifications.models import (
    NotificationDispatchLog, NotificationTemplate,
)

from .models import PaymentRequest
from .tests_smartgateway import SG_ON, _LeadFixture

_ON = {**SG_ON, "SMARTGATEWAY_PUBLIC_BASE_URL": "https://api.dkul.in"}


@override_settings(**_ON)
class ShortPayLinkTests(_LeadFixture):

    def setUp(self):
        super().setUp()
        p = patch("apps.notifications.sms.send_sms", return_value=(True, "ok"))
        p.start()
        self.addCleanup(p.stop)
        NotificationTemplate.objects.update_or_create(
            key="lead.fee_link.sms",
            defaults={"channel": "SMS", "is_active": True, "body_template": (
                "Thank you for choosing {short_name}. Click the following "
                "link {url} to pay your fees."
            )},
        )

    def _send(self):
        result = send_fee_link(lead=self.lead, institute_key="JDSD")
        sms = NotificationDispatchLog.objects.get(pk=result["sms_log_id"])
        return result, sms.body

    def test_sms_has_bare_short_link_and_result_keeps_full_url(self):
        result, body = self._send()
        pr = PaymentRequest.objects.get(pk=result["payment_request_id"])
        link = f"api.dkul.in/p/{pr.short_code}"
        self.assertIn(f"following link {link} to pay", body)
        self.assertNotIn("http", body)
        self.assertLessEqual(len(link), 30)
        self.assertIn("https://api.dkul.in/api/public/pay/", result["url"])

    def test_resend_reuses_the_code(self):
        self.assertEqual(self._send()[1], self._send()[1])

    def test_page_shows_amount_and_pay_button_without_payer_details(self):
        result, _ = self._send()
        pr = PaymentRequest.objects.get(pk=result["payment_request_id"])
        for path in (f"/p/{pr.short_code}", f"/p/{pr.short_code}/"):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, f"/api/public/pay/{pr.token}/")
            self.assertContains(resp, str(pr.amount))
            self.assertNotContains(resp, self.lead.name)

    def test_paid_request_goes_to_the_pay_link(self):
        result, _ = self._send()
        pr = PaymentRequest.objects.get(pk=result["payment_request_id"])
        pr.status = PaymentRequest.Status.PAID
        pr.save()
        resp = self.client.get(f"/p/{pr.short_code}")
        self.assertEqual(resp["Location"], f"/api/public/pay/{pr.token}/")

    def test_unknown_code_is_not_found(self):
        self.assertIn("status=notfound", self.client.get("/p/zzzzzzzz")["Location"])

    @override_settings(SMARTGATEWAY_ENABLED=False)
    def test_manual_fallback_is_short_too(self):
        result, body = self._send()
        self.assertEqual(result["gateway"], "manual")
        link = body.split("following link ")[1].split(" ")[0]
        self.assertTrue(link.startswith("api.dkul.in/p/jdsd/"), link)
        resp = self.client.get(link.removeprefix("api.dkul.in"))
        self.assertEqual(resp["Location"], result["url"])

    def test_manual_link_for_unknown_institute_404s(self):
        self.assertEqual(self.client.get("/p/nope/500").status_code, 404)

    def _send_application(self):
        NotificationTemplate.objects.update_or_create(
            key="lead.application_link.sms",
            defaults={"channel": "SMS", "is_active": True,
                      "body_template": "Dear{name}, complete - {url}"},
        )
        self.lead.application_fee_paid_at = timezone.now()
        self.lead.save()
        result = send_application_link(lead=self.lead, institute_key="JDSD")
        sms = NotificationDispatchLog.objects.get(pk=result["sms_log_id"])
        return result, sms.body

    def test_application_link_is_short_bare_and_opens_the_form(self):
        result, body = self._send_application()
        self.lead.refresh_from_db()
        link = f"api.dkul.in/a/{self.lead.application_short_code}"
        self.assertTrue(body.endswith(f" - {link}"), body)
        self.assertEqual(result["short_url"], f"https://{link}")
        resp = self.client.get(link.removeprefix("api.dkul.in"))
        self.assertEqual(resp["Location"], result["url"])
        self.assertEqual(self._send_application()[1], body)

    def test_unknown_application_code_404s(self):
        self.assertEqual(self.client.get("/a/zzzzzzzz").status_code, 404)

    @override_settings(SMARTGATEWAY_PUBLIC_BASE_URL="")
    def test_application_link_without_public_address_is_refused(self):
        with self.assertRaisesRegex(ValueError, "SMARTGATEWAY_PUBLIC_BASE_URL"):
            self._send_application()
