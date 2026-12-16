"""
Восстановление пароля по ссылке из письма, «Запомнить меня» и отчество при регистрации
(макеты ЛР №3 p02, p03).
"""
import re
from unittest import mock

from django.core import mail
from django.test import TestCase
from django.urls import reverse

from accounts import throttle
from accounts.forms import RegistrationForm
from accounts.models import User
from accounts.views import REMEMBER_ME_AGE
from audit.models import AuditEvent

from .test_login import PASSWORD, make_user
from .test_registration import VALID, data

RESET_URL = reverse("accounts:password_reset")
DONE_URL = reverse("accounts:password_reset_done")
COMPLETE_URL = reverse("accounts:password_reset_complete")
NEW_PASSWORD = "Mv4tLq9wZx"


class RememberMeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = make_user("client@clinic.test", User.Role.CLIENT)

    def login(self, **extra):
        return self.client.post(
            reverse("accounts:login"), {"login": "client@clinic.test", "password": PASSWORD, **extra}
        )

    def test_checkbox_on_login_page(self):
        response = self.client.get(reverse("accounts:login"))
        self.assertContains(response, 'name="remember"')
        self.assertContains(response, "Запомнить меня")
        self.assertContains(response, f'href="{RESET_URL}"')
        self.assertContains(response, "Забыли пароль?")

    def test_unchecked_session_ends_with_browser(self):
        response = self.login()
        self.assertEqual(response.status_code, 302)
        self.assertTrue(self.client.session.get_expire_at_browser_close())
        # Cookie без срока действия — сеансовая
        self.assertEqual(response.cookies["sessionid"]["max-age"], "")

    def test_checked_session_kept_fourteen_days(self):
        response = self.login(remember="on")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(REMEMBER_ME_AGE, 60 * 60 * 24 * 14)
        self.assertFalse(self.client.session.get_expire_at_browser_close())
        self.assertEqual(self.client.session.get_expiry_age(), REMEMBER_ME_AGE)
        self.assertEqual(int(response.cookies["sessionid"]["max-age"]), REMEMBER_ME_AGE)

    def test_error_marks_fields_invalid(self):
        response = self.client.post(reverse("accounts:login"), {"login": "client@clinic.test", "password": "Wrong1234"})
        self.assertContains(response, 'id="login-error"')
        self.assertContains(response, 'class="field field--outlined field--invalid"', count=2)
        self.assertContains(response, 'aria-invalid="true"', count=2)

    def test_no_invalid_state_without_error(self):
        response = self.client.get(reverse("accounts:login"))
        self.assertNotContains(response, 'class="field field--outlined field--invalid"')
        self.assertNotContains(response, 'aria-invalid="true"')


class MiddleNameRegistrationTests(TestCase):
    def test_middle_name_saved(self):
        response = self.client.post(reverse("accounts:register"), data(middle_name="Сергеевич"))
        self.assertRedirects(response, reverse("accounts:login"))
        self.assertEqual(User.objects.get(email=VALID["email"]).middle_name, "Сергеевич")

    def test_middle_name_optional(self):
        form = RegistrationForm(data(middle_name=""))
        self.assertTrue(form.is_valid(), form.errors.as_text())
        form = RegistrationForm(data(middle_name=None))
        self.assertTrue(form.is_valid(), form.errors.as_text())

    def test_middle_name_validated_like_names(self):
        for value in ("С", "Сергеевич1", "С" * 51):
            with self.subTest(value=value):
                form = RegistrationForm(data(middle_name=value))
                self.assertFalse(form.is_valid())
                self.assertIn("middle_name", form.errors)

    def test_page_matches_mockup_copy(self):
        response = self.client.get(reverse("accounts:register"))
        for text in (
            "Создайте аккаунт, чтобы записываться на приём онлайн",
            "Отчество",
            "Согласен на обработку персональных данных",
            "Уже есть аккаунт?",
            "Зачем нужна регистрация",
            "Запись к врачу онлайн",
        ):
            self.assertContains(response, text)
        self.assertContains(response, 'name="middle_name"')


class PasswordResetTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = make_user("client@clinic.test", User.Role.CLIENT, first_name="Пётр")

    def request_reset(self, email="client@clinic.test", ip="198.51.100.1"):
        return self.client.post(RESET_URL, {"email": email}, REMOTE_ADDR=ip)

    def reset_link(self):
        self.assertEqual(len(mail.outbox), 1)
        match = re.search(r"https?://[^/\s]+(/accounts/password-reset/[^/\s]+/[^/\s]+/)", mail.outbox[0].body)
        self.assertIsNotNone(match, mail.outbox[0].body)
        return match.group(1)

    def open_form(self, link):
        """Переход по ссылке: Django прячет токен в сессию и перенаправляет на …/set-password/."""
        response = self.client.get(link)
        self.assertEqual(response.status_code, 302)
        return response["Location"]

    def test_pages_open(self):
        for url in (RESET_URL, DONE_URL, COMPLETE_URL):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_request_sends_mail_in_russian(self):
        response = self.request_reset("Client@Clinic.TEST")
        self.assertRedirects(response, DONE_URL)
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ["client@clinic.test"])
        self.assertIn("восстановление пароля", message.subject)
        self.assertIn("Здравствуйте, Пётр!", message.body)
        self.assertIn("Ссылка действует 1 ч", message.body)
        event = AuditEvent.objects.get(action=throttle.RESET_ACTION)
        self.assertEqual(event.object, "client@clinic.test")

    def test_unknown_email_same_response(self):
        known = self.request_reset("client@clinic.test")
        unknown = self.request_reset("nobody@clinic.test")
        self.assertRedirects(unknown, DONE_URL)
        self.assertEqual(known["Location"], unknown["Location"])
        self.assertEqual(len(mail.outbox), 1)  # письмо только известному адресу
        done_known = self.client.get(known["Location"]).content
        done_unknown = self.client.get(unknown["Location"]).content
        self.assertEqual(done_known, done_unknown)

    def test_inactive_user_gets_no_mail(self):
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        self.assertRedirects(self.request_reset(), DONE_URL)
        self.assertEqual(mail.outbox, [])

    def test_link_sets_new_password(self):
        self.request_reset()
        form_url = self.open_form(self.reset_link())
        response = self.client.get(form_url)
        self.assertContains(response, "Новый пароль")
        self.assertContains(response, 'data-match="id_new_password1"')
        response = self.client.post(form_url, {"new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD})
        self.assertRedirects(response, COMPLETE_URL)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW_PASSWORD))
        self.assertTrue(AuditEvent.objects.filter(action=throttle.RESET_DONE_ACTION, user=self.user).exists())
        # Вход с новым паролем
        response = self.client.post(reverse("accounts:login"), {"login": "client@clinic.test", "password": NEW_PASSWORD})
        self.assertEqual(response.status_code, 302)

    def test_new_password_validated_like_registration(self):
        self.request_reset()
        form_url = self.open_form(self.reset_link())
        cases = {
            "Abc1234": ("new_password1", "8"),  # короче 8 символов
            "Kd7mWq2z" * 4 + "x": ("new_password1", "32"),  # длиннее 32
            "12345678": ("new_password1", "одну букву и одну цифру"),
            "Abcdefgh": ("new_password1", "одну букву и одну цифру"),
            "Test1234": ("new_password1", "распространён"),
        }
        for password, (field, text) in cases.items():
            with self.subTest(password=password):
                response = self.client.post(form_url, {"new_password1": password, "new_password2": password})
                self.assertEqual(response.status_code, 200)
                errors = response.context["form"].errors
                self.assertIn(field, errors)
                self.assertIn(text, " ".join(errors[field]))
        response = self.client.post(form_url, {"new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD + "x"})
        self.assertIn("Пароли не совпадают", response.context["form"].errors["new_password2"])
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))

    def test_link_rejected_after_use(self):
        self.request_reset()
        link = self.reset_link()
        form_url = self.open_form(link)
        self.client.post(form_url, {"new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD})
        # Повторный переход по той же ссылке в новом сеансе
        self.client.logout()
        response = self.client.get(link)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["validlink"])
        self.assertContains(response, "Ссылка недействительна")
        self.assertContains(response, f'href="{RESET_URL}"')

    def test_forged_link_rejected(self):
        response = self.client.get(
            reverse("accounts:password_reset_confirm", kwargs={"uidb64": "MQ", "token": "abc-123"})
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["validlink"])

    def test_email_throttle_is_silent(self):
        for _ in range(throttle.MAX_RESETS_PER_EMAIL):
            self.request_reset(ip="198.51.100.2")
        self.assertEqual(len(mail.outbox), throttle.MAX_RESETS_PER_EMAIL)
        response = self.request_reset(ip="198.51.100.3")
        # Тот же ответ, но письмо не отправлено
        self.assertRedirects(response, DONE_URL)
        self.assertEqual(len(mail.outbox), throttle.MAX_RESETS_PER_EMAIL)
        self.assertTrue(AuditEvent.objects.filter(action=throttle.RESET_THROTTLED_ACTION).exists())

    def test_ip_throttle_shows_message(self):
        for i in range(throttle.MAX_RESETS_PER_IP):
            self.request_reset(f"user{i}@clinic.test", ip="203.0.113.5")
        with mock.patch("django.contrib.auth.forms.PasswordResetForm.send_mail") as send:
            response = self.request_reset(ip="203.0.113.5")
        send.assert_not_called()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, throttle.RESET_THROTTLE_MESSAGE)
        # С другого адреса запрос проходит
        self.assertRedirects(self.request_reset(ip="203.0.113.6"), DONE_URL)
