"""
Вход и выход: TC-03 (ЛР №4) — вход по e-mail и телефону, сообщение об ошибке,
переход в раздел по роли, безопасная обработка параметра next, выход только POST.
"""
from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from audit.models import AuditEvent

PASSWORD = "Test1234"


def make_user(email, role, phone=None, **extra):
    return User.objects.create_user(
        email,
        PASSWORD,
        last_name=extra.pop("last_name", "Тестов"),
        first_name=extra.pop("first_name", "Тест"),
        phone=phone,
        role=role,
        consent_pd=True,
        **extra,
    )


class TC03LoginTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.client_user = make_user("client@clinic.test", User.Role.CLIENT, phone="+79001112233")
        cls.doctor = make_user("doctor@clinic.test", User.Role.DOCTOR, phone="+79002223344")
        cls.admin = make_user("admin@clinic.test", User.Role.ADMIN)

    def login(self, login, password=PASSWORD, **extra):
        return self.client.post(reverse("accounts:login"), {"login": login, "password": password, **extra})

    def test_login_page_without_error_banner(self):
        # Шаг 1: страница открыта, баннера ошибки нет
        response = self.client.get(reverse("accounts:login"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Неверный логин или пароль")
        self.assertContains(response, "Зарегистрироваться")

    def test_wrong_password_shows_banner(self):
        # Шаг 2: client@clinic.test / Wrong123 — вход не выполнен
        response = self.login("client@clinic.test", "Wrong123")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Неверный логин или пароль")
        self.assertNotIn("_auth_user_id", self.client.session)
        # Неудачная попытка записана в журнал вместе с введённым логином
        event = AuditEvent.objects.get(action="auth.login_failed")
        self.assertIsNone(event.user)
        self.assertEqual(event.object, "client@clinic.test")

    def test_unknown_login_shows_same_banner(self):
        # Общее сообщение без раскрытия причины (раздел 3 РПЗ)
        response = self.login("nobody@clinic.test", "Wrong123")
        self.assertContains(response, "Неверный логин или пароль")

    def test_login_by_email_case_insensitive(self):
        response = self.login("Client@Clinic.TEST")
        self.assertRedirects(response, reverse("appointments:my"), fetch_redirect_response=False)
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.client_user.pk)

    def test_login_by_phone(self):
        for phone in ("+7 (900) 111-22-33", "89001112233", "9001112233"):
            with self.subTest(phone=phone):
                self.client.logout()
                response = self.login(phone)
                self.assertRedirects(response, reverse("appointments:my"), fetch_redirect_response=False)

    def test_redirect_by_role(self):
        # Шаги 4, 6, 7: клиент → «Мои записи», врач → «Расписание», администратор → «Записи и оплаты»
        cases = [
            ("client@clinic.test", "/appointments/my/"),
            ("doctor@clinic.test", "/schedule/my/"),
            ("admin@clinic.test", "/appointments/manage/"),
        ]
        for email, url in cases:
            with self.subTest(email=email):
                self.client.logout()
                response = self.login(email)
                self.assertRedirects(response, url, fetch_redirect_response=False)

    def test_login_recorded_in_journal_with_ip(self):
        self.client.post(
            reverse("accounts:login"), {"login": "doctor@clinic.test", "password": PASSWORD}, REMOTE_ADDR="10.0.0.7"
        )
        event = AuditEvent.objects.get(action="auth.login")
        self.assertEqual(event.user, self.doctor)
        self.assertEqual(event.ip, "10.0.0.7")

    def test_safe_next_is_followed(self):
        response = self.login("client@clinic.test", next="/support/")
        self.assertRedirects(response, "/support/", fetch_redirect_response=False)

    def test_external_next_is_ignored(self):
        for next_url in ("https://evil.example/", "//evil.example/path", "http://evil.example"):
            with self.subTest(next=next_url):
                self.client.logout()
                response = self.login("client@clinic.test", next=next_url)
                self.assertRedirects(response, reverse("appointments:my"), fetch_redirect_response=False)

    def test_next_preserved_in_form(self):
        response = self.client.get(reverse("accounts:login") + "?next=/support/")
        self.assertContains(response, 'name="next" value="/support/"')

    def test_inactive_user_cannot_login(self):
        User.objects.filter(pk=self.client_user.pk).update(is_active=False)
        response = self.login("client@clinic.test")
        self.assertContains(response, "Неверный логин или пароль")

    def test_guest_redirected_to_login_from_protected_page(self):
        response = self.client.get(reverse("support:client"))
        self.assertRedirects(response, reverse("accounts:login") + "?next=/support/", fetch_redirect_response=False)


class LogoutTests(TestCase):
    def setUp(self):
        self.user = make_user("client@clinic.test", User.Role.CLIENT)
        self.client.force_login(self.user)

    def test_logout_requires_post(self):
        response = self.client.get(reverse("accounts:logout"))
        self.assertEqual(response.status_code, 405)
        self.assertIn("_auth_user_id", self.client.session)

    def test_logout_by_post(self):
        response = self.client.post(reverse("accounts:logout"))
        self.assertRedirects(response, reverse("catalog:doctors"))
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertTrue(AuditEvent.objects.filter(action="auth.logout", user=self.user).exists())
