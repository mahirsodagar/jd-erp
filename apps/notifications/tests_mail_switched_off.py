"""A server whose .env sets the console/dummy backend must not log mail
as SENT (2026-12-23: experience letters showed "Last sent" on the client
VPS while its mail was still switched off)."""
from django.test import SimpleTestCase, override_settings

from apps.notifications.email import send_email


class MailSwitchedOffTests(SimpleTestCase):
    @override_settings(EMAIL_BACKEND="django.core.mail.backends.console.EmailBackend",
                       DEFAULT_FROM_EMAIL="no-reply@example.com")
    def test_console_backend_reports_not_sent(self):
        ok, detail = send_email(recipient="a@example.com", subject="s", body="b")
        self.assertFalse(ok)
        self.assertIn("switched off", detail)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.dummy.EmailBackend",
                       DEFAULT_FROM_EMAIL="no-reply@example.com")
    def test_dummy_backend_reports_not_sent(self):
        ok, _ = send_email(recipient="a@example.com", subject="s", body="b")
        self.assertFalse(ok)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
                       DEFAULT_FROM_EMAIL="no-reply@example.com")
    def test_locmem_still_counts_as_sent(self):
        ok, _ = send_email(recipient="a@example.com", subject="s", body="b")
        self.assertTrue(ok)
