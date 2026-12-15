"""
Защита учётных записей: единый вид e-mail и телефона, согласие клиента,
ошибки панели Django вместо 500, ограничение попыток входа, маскирование
логина в журнале, проверки пароля и секретного ключа.
"""
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts import throttle
from accounts.backends import EmailOrPhoneBackend
from accounts.models import User
from audit.models import AuditEvent

PASSWORD = "Rk7vNp2m"
LOGIN_URL = reverse("accounts:login")
ADMIN_ADD_URL = reverse("admin:accounts_user_add")


def make_user(email, role=User.Role.CLIENT, phone=None, **extra):
    return User.objects.create_user(
        email, PASSWORD, last_name="Тестов", first_name="Тест", phone=phone, role=role, consent_pd=True, **extra
    )


class UserNormalizationTests(TestCase):
    def test_email_lowercased_on_save(self):
        user = User(email="  Petrov@Clinic.TEST ", last_name="Петров", first_name="Пётр", role=User.Role.DOCTOR)
        user.save()
        self.assertEqual(user.email, "petrov@clinic.test")

    def test_case_variant_email_refused_by_full_clean(self):
        make_user("ivanov@clinic.test")
        duplicate = User(email="IVANOV@clinic.test", last_name="Иванов", first_name="Иван", consent_pd=True)
        with self.assertRaises(ValidationError) as ctx:
            duplicate.full_clean()
        self.assertIn("email", ctx.exception.message_dict)
        self.assertIn("уже существует", " ".join(ctx.exception.message_dict["email"]))

    def test_own_email_does_not_conflict_on_edit(self):
        user = make_user("ivanov@clinic.test")
        user.first_name = "Пётр"
        user.full_clean(exclude=["password"])

    def test_phone_normalized(self):
        cases = {
            "8 (900) 111-22-33": "+79001112233",
            "+7 900 111 22 33": "+79001112233",
            "9001112233": "+79001112233",
            "": None,
            "   ": None,
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                User.objects.all().delete()
                user = User(email="p@clinic.test", last_name="Тестов", first_name="Тест", phone=raw, consent_pd=True)
                user.full_clean(exclude=["password"])
                user.save()
                user.refresh_from_db()
                self.assertEqual(user.phone, expected)

    def test_invalid_phone_refused(self):
        user = User(email="p@clinic.test", last_name="Тестов", first_name="Тест", phone="12345", consent_pd=True)
        with self.assertRaises(ValidationError) as ctx:
            user.full_clean(exclude=["password"])
        self.assertIn("phone", ctx.exception.message_dict)

    def test_two_users_without_phone_allowed(self):
        # Пустой телефон хранится как NULL и не нарушает уникальность
        make_user("a@clinic.test", phone="")
        make_user("b@clinic.test", phone="")
        self.assertEqual(User.objects.filter(phone__isnull=True).count(), 2)

    def test_client_without_consent_refused(self):
        user = User(email="c@clinic.test", last_name="Тестов", first_name="Тест", role=User.Role.CLIENT)
        with self.assertRaises(ValidationError) as ctx:
            user.full_clean(exclude=["password"])
        self.assertIn("consent_pd", ctx.exception.message_dict)

    def test_consent_at_filled(self):
        user = User(email="c@clinic.test", last_name="Тестов", first_name="Тест", consent_pd=True)
        user.save()
        self.assertIsNotNone(user.consent_at)


class AdminUserFormTests(TestCase):
    """Создание и изменение учётных записей в панели Django: ошибки у полей, а не 500."""

    @classmethod
    def setUpTestData(cls):
        cls.sysadmin = User.objects.create_superuser("root@clinic.test", PASSWORD, last_name="Админ", first_name="Сис")

    def setUp(self):
        self.client.force_login(self.sysadmin)

    def add_user(self, **changes):
        payload = {
            "email": "new@clinic.test",
            "last_name": "Новиков",
            "first_name": "Николай",
            "phone": "",
            "role": User.Role.CLIENT,
            "consent_pd": "on",
            "usable_password": "true",
            "password1": "Kd7mWq2zLp",
            "password2": "Kd7mWq2zLp",
        }
        payload.update(changes)
        payload = {k: v for k, v in payload.items() if v is not None}
        return self.client.post(ADMIN_ADD_URL, payload)

    def form_errors(self, response):
        self.assertEqual(response.status_code, 200)
        return response.context["adminform"].form.errors

    def test_add_form_has_consent_field(self):
        response = self.client.get(ADMIN_ADD_URL)
        self.assertContains(response, 'name="consent_pd"')

    def test_client_without_consent_shows_form_error(self):
        response = self.add_user(consent_pd=None)
        errors = self.form_errors(response)
        self.assertIn("consent_pd", errors)
        self.assertFalse(User.objects.filter(email="new@clinic.test").exists())

    def test_doctor_without_consent_created(self):
        response = self.add_user(role=User.Role.DOCTOR, consent_pd=None)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(User.objects.filter(email="new@clinic.test", role=User.Role.DOCTOR).exists())

    def test_client_with_consent_created_normalized(self):
        response = self.add_user(email="New@Clinic.Test", phone="89001112233")
        self.assertEqual(response.status_code, 302)
        user = User.objects.get(email="new@clinic.test")
        self.assertEqual(user.phone, "+79001112233")
        self.assertIsNotNone(user.consent_at)

    def test_case_variant_email_shows_form_error(self):
        make_user("taken@clinic.test")
        response = self.add_user(email="TAKEN@clinic.test")
        errors = self.form_errors(response)
        self.assertIn("email", errors)
        self.assertEqual(User.objects.filter(email__iexact="taken@clinic.test").count(), 1)

    def test_masked_phone_accepted(self):
        response = self.add_user(phone="+7 (900) 111-22-33")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(User.objects.get(email="new@clinic.test").phone, "+79001112233")

    def test_invalid_phone_shows_form_error(self):
        response = self.add_user(phone="12345")
        self.assertIn("phone", self.form_errors(response))

    def test_change_form_case_variant_email_shows_error(self):
        make_user("taken@clinic.test")
        user = make_user("other@clinic.test")
        url = reverse("admin:accounts_user_change", args=[user.pk])
        response = self.client.post(
            url,
            {
                "email": "Taken@Clinic.test",
                "last_name": user.last_name,
                "first_name": user.first_name,
                "middle_name": "",
                "phone": "",
                "role": user.role,
                "is_active": "on",
                "consent_pd": "on",
                "consent_at_0": "",
                "consent_at_1": "",
            },
        )
        self.assertIn("email", self.form_errors(response))


class DuplicateEmailLoginTests(TestCase):
    """Данные до миграции 0002 могли содержать e-mail, различающиеся только регистром."""

    def test_ambiguous_login_returns_none_not_500(self):
        make_user("dup@clinic.test")
        # Новое ограничение не даёт создать такие записи, поэтому get() подменяется так,
        # будто нашлись две учётные записи
        with mock.patch.object(User.objects, "get", side_effect=User.MultipleObjectsReturned):
            self.assertIsNone(EmailOrPhoneBackend().authenticate(None, username="DUP@clinic.test", password=PASSWORD))
            response = self.client.post(LOGIN_URL, {"login": "DUP@clinic.test", "password": PASSWORD})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Неверный логин или пароль")


class FailedLoginMaskingTests(TestCase):
    def failed_object(self, login):
        AuditEvent.objects.filter(action="auth.login_failed").delete()
        self.client.post(LOGIN_URL, {"login": login, "password": "Wrong1234"})
        return AuditEvent.objects.get(action="auth.login_failed").object

    def test_only_normalized_login_stored(self):
        cases = {
            "Client@Clinic.TEST": "client@clinic.test",
            "8 (900) 111-22-33": "+79001112233",
            # Пароль, по ошибке введённый в поле логина, в журнал не попадает
            "MySecret2026": "—",
            "not-an-email@": "—",
            "": "—",
        }
        for login, expected in cases.items():
            with self.subTest(login=login):
                self.assertEqual(self.failed_object(login), expected)

    def test_normalize_login(self):
        self.assertEqual(throttle.normalize_login(" A@B.RU "), "a@b.ru")
        self.assertEqual(throttle.normalize_login("+7 (900) 111-22-33"), "+79001112233")
        self.assertIsNone(throttle.normalize_login("hunter2"))
        self.assertIsNone(throttle.normalize_login(None))


class LoginThrottleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = make_user("victim@clinic.test", phone="+79001112233")

    def post(self, login, password="Wrong1234", ip="198.51.100.1"):
        return self.client.post(LOGIN_URL, {"login": login, "password": password}, REMOTE_ADDR=ip)

    def test_thresholds_are_module_constants(self):
        self.assertEqual(throttle.MAX_FAILURES_PER_LOGIN, 5)
        self.assertEqual(throttle.MAX_FAILURES_PER_IP, 20)
        self.assertEqual(throttle.WINDOW, timedelta(minutes=15))

    def test_login_throttled_after_five_failures(self):
        for i in range(throttle.MAX_FAILURES_PER_LOGIN):
            # Разные IP и разное написание логина — счётчик ведётся по нормализованному логину
            self.post("Victim@Clinic.test" if i % 2 else "victim@clinic.test", ip=f"198.51.100.{i + 1}")
        with mock.patch("accounts.forms.authenticate") as auth:
            response = self.post("victim@clinic.test", password=PASSWORD, ip="198.51.100.99")
        auth.assert_not_called()  # пароль даже не проверяется
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, throttle.THROTTLE_MESSAGE)
        self.assertNotIn("_auth_user_id", self.client.session)
        event = AuditEvent.objects.get(action="auth.login_throttled")
        self.assertEqual(event.object, "victim@clinic.test")
        self.assertEqual(event.ip, "198.51.100.99")
        # Заблокированная попытка не продлевает блокировку
        self.assertEqual(AuditEvent.objects.filter(action="auth.login_failed").count(), 5)

    def test_phone_variants_share_counter(self):
        for phone in ("89001112233", "+7 (900) 111-22-33", "9001112233", "+79001112233", "8 900 111 22 33"):
            self.post(phone)
        response = self.post("+7 900 111-22-33", password=PASSWORD)
        self.assertContains(response, throttle.THROTTLE_MESSAGE)

    def test_four_failures_do_not_block(self):
        for _ in range(throttle.MAX_FAILURES_PER_LOGIN - 1):
            self.post("victim@clinic.test")
        response = self.post("victim@clinic.test", password=PASSWORD)
        self.assertEqual(response.status_code, 302)

    def test_ip_throttled_after_twenty_failures(self):
        for i in range(throttle.MAX_FAILURES_PER_IP):
            self.post(f"user{i}@clinic.test", ip="203.0.113.5")
        response = self.post("victim@clinic.test", password=PASSWORD, ip="203.0.113.5")
        self.assertContains(response, throttle.THROTTLE_MESSAGE)
        # С другого адреса пользователь входит
        response = self.post("victim@clinic.test", password=PASSWORD, ip="203.0.113.6")
        self.assertEqual(response.status_code, 302)

    def test_unrecognized_logins_do_not_share_counter(self):
        # Все нераспознанные логины записываются как «—», но лимит по логину к ним не применяется
        for i in range(throttle.MAX_FAILURES_PER_LOGIN):
            self.post(f"garbage{i}", ip=f"192.0.2.{i + 1}")
        response = self.post("victim@clinic.test", password=PASSWORD, ip="192.0.2.50")
        self.assertEqual(response.status_code, 302)

    def test_block_expires_after_window(self):
        for _ in range(throttle.MAX_FAILURES_PER_LOGIN):
            self.post("victim@clinic.test")
        later = timezone.now() + throttle.WINDOW + timedelta(seconds=1)
        with mock.patch("accounts.throttle.timezone.now", return_value=later):
            response = self.post("victim@clinic.test", password=PASSWORD)
        self.assertEqual(response.status_code, 302)


class PasswordValidatorTests(TestCase):
    def register(self, password, email="kd@mail.test"):
        return self.client.post(
            reverse("accounts:register"),
            {
                "last_name": "Иванов",
                "first_name": "Иван",
                "phone": "9001234567",
                "email": email,
                "password": password,
                "password2": password,
                "consent_pd": "on",
            },
        )

    def test_coursework_validator_stays_first(self):
        self.assertEqual(
            [v["NAME"].rsplit(".", 1)[-1] for v in settings.AUTH_PASSWORD_VALIDATORS],
            ["LengthAndCompositionValidator", "CommonPasswordValidator", "UserAttributeSimilarityValidator"],
        )

    def test_common_password_rejected(self):
        for password in ("Test1234", "Password1", "Qwerty123"):
            with self.subTest(password=password):
                response = self.register(password)
                self.assertEqual(response.status_code, 200)
                self.assertIn("распространён", " ".join(response.context["form"].errors["password"]))
        self.assertFalse(User.objects.exists())

    def test_password_similar_to_email_rejected(self):
        response = self.register("ivanovich2026", email="ivanovich2026@mail.test")
        self.assertEqual(response.status_code, 200)
        self.assertIn("password", response.context["form"].errors)

    def test_strong_password_accepted(self):
        response = self.register("Kd7mWq2zLp")
        self.assertRedirects(response, reverse("accounts:login"))


class SecretKeySettingsTests(TestCase):
    """Настройки импортируются в отдельном процессе с разными переменными окружения."""

    BASE_DIR = Path(settings.BASE_DIR)

    def import_settings(self, **env):
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("DJANGO_", "POSTGRES_"))}
        clean.update(env)
        return subprocess.run(
            [sys.executable, "-c", "import config.settings as s; print(len(s.SECRET_KEY))"],
            cwd=self.BASE_DIR,
            env=clean,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def assert_refused(self, **env):
        result = self.import_settings(**env)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("ImproperlyConfigured", result.stderr)

    def assert_accepted(self, **env):
        result = self.import_settings(**env)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_weak_keys_refused_in_production(self):
        weak = {
            "missing": "",
            "example": "change-me",
            "django default": "django-insecure-" + "x" * 60,
            "short": "s3cr3t-but-only-forty-nine-characters-long-xxxxxx"[:49],
        }
        for name, key in weak.items():
            with self.subTest(name):
                self.assert_refused(DJANGO_SECRET_KEY=key)

    def test_strong_key_accepted(self):
        self.assert_accepted(DJANGO_SECRET_KEY="k" * 25 + "Z9" * 13)

    def test_allow_insecure_key_parsed_as_bool(self):
        # Сборка образа (Dockerfile): ключа нет, DJANGO_ALLOW_INSECURE_KEY=1
        self.assert_accepted(DJANGO_ALLOW_INSECURE_KEY="1")
        # Раньше любое непустое значение, даже «0», отключало проверку
        self.assert_refused(DJANGO_ALLOW_INSECURE_KEY="0")
        self.assert_refused(DJANGO_ALLOW_INSECURE_KEY="false", DJANGO_SECRET_KEY="change-me")

    def test_debug_allows_dev_key(self):
        self.assert_accepted(DJANGO_DEBUG="1")
        self.assert_accepted(DJANGO_DEBUG="1", DJANGO_SECRET_KEY="change-me")
