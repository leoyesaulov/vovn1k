"""Журнал событий: определение IP-адреса клиента и неизменяемость записей."""
from django.test import RequestFactory, TestCase
from django.urls import reverse

from audit import services as audit
from audit.models import AuditEvent


class ClientIpTests(TestCase):
    def ip(self, forwarded=None, remote="10.0.0.1"):
        meta = {"REMOTE_ADDR": remote}
        if forwarded is not None:
            meta["HTTP_X_FORWARDED_FOR"] = forwarded
        return audit.client_ip(RequestFactory().get("/", **meta))

    def test_valid_forwarded_address_used(self):
        self.assertEqual(self.ip("203.0.113.7"), "203.0.113.7")
        self.assertEqual(self.ip(" 203.0.113.7 , 10.0.0.2"), "203.0.113.7")
        self.assertEqual(self.ip("2001:db8::1"), "2001:db8::1")

    def test_bad_forwarded_value_falls_back_to_remote_addr(self):
        for value in ("unknown", "<script>", "999.1.1.1", "1.2.3.4:8080", ", 203.0.113.7", "x" * 300, ""):
            with self.subTest(value=value):
                self.assertEqual(self.ip(value), "10.0.0.1")

    def test_invalid_remote_addr_gives_none(self):
        self.assertIsNone(self.ip("garbage", remote="not-an-ip"))
        self.assertIsNone(self.ip(None, remote=""))
        self.assertIsNone(audit.client_ip(None))

    def test_login_with_bad_header_does_not_fail(self):
        # Раньше «unknown» записывался в GenericIPAddressField, и на PostgreSQL вход падал с 500
        response = self.client.post(
            reverse("accounts:login"),
            {"login": "nobody@clinic.test", "password": "Wrong1234"},
            HTTP_X_FORWARDED_FOR="unknown",
            REMOTE_ADDR="192.0.2.9",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(AuditEvent.objects.get(action="auth.login_failed").ip, "192.0.2.9")


class AppendOnlyTests(TestCase):
    def setUp(self):
        self.event = audit.log(None, "auth.login_failed", "a@b.ru")

    def test_update_refused(self):
        self.event.object = "подмена"
        with self.assertRaises(ValueError):
            self.event.save()
        self.event.refresh_from_db()
        self.assertEqual(self.event.object, "a@b.ru")

    def test_delete_refused(self):
        with self.assertRaises(ValueError):
            self.event.delete()
        self.assertTrue(AuditEvent.objects.filter(pk=self.event.pk).exists())

    def test_new_events_still_added(self):
        audit.log(None, "auth.login_failed", "c@d.ru")
        self.assertEqual(AuditEvent.objects.count(), 2)
