"""After an online application fee: the form link is sent by itself, and
the payment success page can open the form."""

from decimal import Decimal
from unittest.mock import patch

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from apps.admissions.models import Student
from apps.payments import services
from apps.payments.models import PaymentOrder

from .tests_smartgateway import SG_ON, _LeadFixture, _order_body

SEND = "apps.leads.send_links.send_application_link"


@override_settings(**{**SG_ON, "SMARTGATEWAY_AUTOSEND_APPLICATION_LINK": True})
class AfterApplicationFeeTests(_LeadFixture):

    def setUp(self):
        self.req = services.application_fee_request_for(
            lead=self.lead, amount=Decimal("1000.00"),
        )
        self.order = self._order("AF1N01")
        self.url = reverse("public-pay-application", args=[self.req.token])

    def _order(self, order_id):
        return PaymentOrder.objects.create(
            request=self.req, order_id=order_id, amount=Decimal("1000.00"),
            status=PaymentOrder.Status.PENDING_VBV,
        )

    def _pay(self, order=None):
        order = order or self.order
        with self.captureOnCommitCallbacks(execute=True):
            services.apply_order_body(order, _order_body(order.order_id))
        self.lead.refresh_from_db()

    def test_link_is_sent_for_the_programs_institute(self):
        with patch(SEND) as send:
            self._pay()
        send.assert_called_once()
        self.assertEqual(send.call_args.kwargs["institute_key"], "JDSD")

    def test_link_is_sent_once_however_often_the_fee_is_settled(self):
        with patch(SEND) as send:
            self._pay()
            self._pay()
            self._pay(self._order("AF1N02"))  # paid twice
        send.assert_called_once()

    def test_nothing_is_sent_when_staff_already_recorded_the_fee(self):
        self.lead.application_fee_paid_at = timezone.now()
        self.lead.save()
        with patch(SEND) as send:
            self._pay()
        send.assert_not_called()

    def test_a_failed_send_keeps_the_payment(self):
        with patch(SEND, side_effect=RuntimeError("sms down")):
            self._pay()
        self.assertIsNotNone(self.lead.application_fee_paid_at)

    def test_real_send_and_success_page_share_one_token(self):
        with patch("apps.leads.send_links.queue_notification") as queued:
            self._pay()
        self.assertTrue(queued.called)
        self.assertIsNotNone(self.lead.application_token)
        resp = self.client.get(self.url)
        self.assertEqual(
            resp.json()["application_token"], str(self.lead.application_token))

    def test_no_form_before_payment(self):
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.lead.refresh_from_db()
        self.assertIsNone(self.lead.application_token)

    def test_form_is_offered_even_if_the_message_failed(self):
        with patch(SEND, side_effect=RuntimeError("sms down")):
            self._pay()
        token = self.client.get(self.url).json()["application_token"]
        self.assertTrue(token)
        # The token opens the real form.
        self.assertEqual(self.client.get(
            reverse("public-application", args=[token])).status_code, 200)
        # Asking again gives the same link.
        self.assertEqual(
            self.client.get(self.url).json()["application_token"], token)

    def test_closed_form_is_not_offered(self):
        with patch(SEND):
            self._pay()
        self.lead.application_locked_for_student = True
        self.lead.save()
        self.assertEqual(self.client.get(self.url).json()["application_token"], "")

    def test_submitted_form_is_not_offered(self):
        with patch(SEND):
            self._pay()
        with patch.object(
            type(self.lead), "promoted_student", Student(), create=True,
        ):
            self.assertEqual(
                self.client.get(self.url).json()["application_token"], "")
