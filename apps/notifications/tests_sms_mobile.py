"""BulkSMS refuses +91 numbers, so every number is sent as 10 digits."""

import io
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from django.test import SimpleTestCase, override_settings

from apps.notifications.sms import _bulksms_mobile, send_sms


class BulkSmsMobileTests(SimpleTestCase):
    def test_indian_formats_become_ten_digits(self):
        for raw in ("9876543210", "+919876543210", "919876543210",
                    "+91 98765-43210", "09876543210", "00919876543210"):
            self.assertEqual(_bulksms_mobile(raw), "9876543210", raw)

    def test_other_numbers_are_not_cut(self):
        self.assertEqual(_bulksms_mobile("+971501234567"), "971501234567")
        self.assertEqual(_bulksms_mobile("9198765432"), "9198765432")

    @override_settings(SMS_PROVIDER="bulksms", BULK_SMS_USER="u",
                       BULK_SMS_PASSWORD="p", BULK_SMS_TEMPLATE_IDS={"k": "1"})
    def test_request_carries_the_ten_digits(self):
        reply = io.BytesIO(b'{"status":"success","refid":1}')
        with patch("urllib.request.urlopen", return_value=reply) as m:
            ok, _ = send_sms(recipient="+919876543210", body="x", template_key="k")
        self.assertTrue(ok)
        query = parse_qs(urlparse(m.call_args.args[0]).query)
        self.assertEqual(query["mobile"], ["9876543210"])
