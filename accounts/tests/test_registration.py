"""
Регистрация клиента: TC-01 (позитивный) и TC-02 (граничные значения).

Основание: ЛР №3, табл. 1.1; ЛР №4, тест-кейсы 1 и 2.
"""
from django.test import TestCase
from django.urls import reverse

from accounts.forms import RegistrationForm
from accounts.models import User
from audit.models import AuditEvent

VALID = {
    "last_name": "Иванов",
    "first_name": "Иван",
    "phone": "9001234567",
    "email": "ivanov@mail.test",
    "password": "Rk7vNp2m",
    "password2": "Rk7vNp2m",
    "consent_pd": "on",
}


def data(**changes):
    result = dict(VALID)
    for key, value in changes.items():
        if value is None:
            result.pop(key, None)
        else:
            result[key] = value
    return result


class TC01RegistrationTests(TestCase):
    """TC-01: регистрация нового клиента с корректными данными."""

    def test_page_opens_with_disabled_button_guard(self):
        response = self.client.get(reverse("accounts:register"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Регистрация")
        # Кнопка блокируется сценарием, пока форма заполнена неверно (form[data-guard])
        self.assertContains(response, "data-guard")
        self.assertContains(response, 'data-match="id_password"')
        self.assertContains(response, 'data-mask="phone"')

    def test_successful_registration(self):
        response = self.client.post(reverse("accounts:register"), VALID)
        # Шаг 7: открыта страница «Авторизация»
        self.assertRedirects(response, reverse("accounts:login"))

        user = User.objects.get(email="ivanov@mail.test")
        self.assertEqual(user.role, User.Role.CLIENT)
        self.assertEqual(user.last_name, "Иванов")
        self.assertEqual(user.first_name, "Иван")
        # Шаг 3: телефон приведён к единому виду, отображается как +7 (900) 123-45-67
        self.assertEqual(user.phone, "+79001234567")
        self.assertEqual(user.phone_display, "+7 (900) 123-45-67")
        # Согласие на обработку ПДн и его момент сохранены (ФТ-2, раздел 3 РПЗ)
        self.assertTrue(user.consent_pd)
        self.assertIsNotNone(user.consent_at)
        # Пароль хранится только в виде хэша
        self.assertNotEqual(user.password, "Rk7vNp2m")
        self.assertTrue(user.password.startswith("pbkdf2_sha256$"))
        self.assertTrue(user.check_password("Rk7vNp2m"))
        # Событие регистрации попало в журнал
        self.assertTrue(AuditEvent.objects.filter(action="auth.register", user=user).exists())

    def test_login_after_registration_opens_my_appointments(self):
        self.client.post(reverse("accounts:register"), VALID)
        response = self.client.post(reverse("accounts:login"), {"login": "ivanov@mail.test", "password": "Rk7vNp2m"})
        # Шаг 8: открыта страница «Мои записи»
        self.assertRedirects(response, reverse("appointments:my"), fetch_redirect_response=False)

    def test_phone_with_mask_accepted(self):
        response = self.client.post(reverse("accounts:register"), data(phone="+7 (900) 123-45-67"))
        self.assertRedirects(response, reverse("accounts:login"))
        self.assertTrue(User.objects.filter(phone="+79001234567").exists())

    def test_authenticated_user_redirected_from_register(self):
        user = User.objects.create_user("c@clinic.test", "Pass12345", last_name="Петров", first_name="Пётр", consent_pd=True)
        self.client.force_login(user)
        response = self.client.get(reverse("accounts:register"))
        self.assertRedirects(response, reverse("appointments:my"), fetch_redirect_response=False)


class TC02RegistrationBoundaryTests(TestCase):
    """TC-02: регистрация с некорректными данными и граничные значения."""

    def assert_rejected(self, field, payload, text=None):
        """Форма отклонена, учётная запись не создана, ошибка у нужного поля."""
        count = User.objects.count()
        response = self.client.post(reverse("accounts:register"), payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(User.objects.count(), count)
        form = response.context["form"]
        self.assertIn(field, form.errors)
        if text:
            self.assertIn(text, " ".join(form.errors[field]))
        return response

    def assert_valid(self, payload):
        form = RegistrationForm(payload)
        self.assertTrue(form.is_valid(), form.errors.as_text())

    # --- Фамилия и имя: 2–50 символов, буквы, пробел, дефис ---

    def test_name_one_char_rejected(self):
        self.assert_rejected("last_name", data(last_name="И"), "от 2 до 50 символов")
        self.assert_rejected("first_name", data(first_name="И"), "от 2 до 50 символов")

    def test_name_two_chars_accepted(self):
        self.assert_valid(data(last_name="Ли", first_name="Ян"))

    def test_name_fifty_chars_accepted(self):
        self.assert_valid(data(last_name="Ж" * 50, first_name="Ю" * 50))

    def test_name_fifty_one_chars_rejected(self):
        self.assert_rejected("last_name", data(last_name="Ж" * 51))
        self.assert_rejected("first_name", data(first_name="Ю" * 51))

    def test_name_with_digit_rejected(self):
        # Шаг 7: «Иванов1» — цифра не принимается
        self.assert_rejected("last_name", data(last_name="Иванов1"), "только буквы, пробел и дефис")

    def test_name_with_hyphen_and_space_accepted(self):
        self.assert_valid(data(last_name="Петрова-Водкина", first_name="Анна Мария"))

    # --- Телефон ---

    def test_invalid_phone_rejected(self):
        for phone in ("12345", "+7 (900) 123-45", "900123456789", "телефон"):
            with self.subTest(phone=phone):
                self.assert_rejected("phone", data(phone=phone), "+7 (XXX) XXX-XX-XX")

    def test_duplicate_phone_rejected(self):
        User.objects.create_user(
            "other@mail.test", "Pass12345", last_name="Сидоров", first_name="Сидор", phone="+79001234567", consent_pd=True
        )
        self.assert_rejected("phone", data(phone="8 900 123-45-67"), "уже зарегистрирован")

    # --- E-mail ---

    def test_invalid_email_rejected(self):
        # Шаг 6: «ivanov@» — ошибка формата
        self.assert_rejected("email", data(email="ivanov@"))

    def test_duplicate_email_rejected_case_insensitive(self):
        User.objects.create_user("ivanov@mail.test", "Pass12345", last_name="Иванов", first_name="Пётр", consent_pd=True)
        self.assert_rejected("email", data(email="IVANOV@mail.test"), "уже зарегистрирован")

    # --- Пароль: 8–32 символа, минимум одна буква и одна цифра ---

    def test_password_seven_chars_rejected(self):
        # Шаг 3: Abc1234 (7 символов)
        self.assert_rejected("password", data(password="Abc1234", password2="Abc1234"), "8")

    def test_password_eight_chars_accepted(self):
        self.assert_valid(data(password="Kd7mWq2z", password2="Kd7mWq2z"))

    def test_password_thirty_two_chars_accepted(self):
        password = "Kd7mWq2z" * 4
        self.assertEqual(len(password), 32)
        self.assert_valid(data(password=password, password2=password))

    def test_password_thirty_three_chars_rejected(self):
        # Шаг 5: пароль длиннее 32 символов
        password = "Kd7mWq2z" * 4 + "x"
        self.assertEqual(len(password), 33)
        self.assert_rejected("password", data(password=password, password2=password), "32")

    def test_password_without_letter_rejected(self):
        # Шаг 4: 12345678 (без букв)
        self.assert_rejected("password", data(password="12345678", password2="12345678"), "одну букву и одну цифру")

    def test_password_without_digit_rejected(self):
        self.assert_rejected("password", data(password="Abcdefgh", password2="Abcdefgh"), "одну букву и одну цифру")

    def test_password_mismatch(self):
        # Шаг 2: два разных пароля → «Пароли не совпадают»
        # (в ЛР №4 — Test1234 / Test1235; Test1234 теперь отклоняется как распространённый)
        self.assert_rejected("password2", data(password="Rk7vNp2m", password2="Rk7vNp2n"), "Пароли не совпадают")

    # --- Согласие на обработку ПДн ---

    def test_missing_consent_rejected(self):
        # Шаг 8: все поля верны, согласие не отмечено — учётная запись не создана
        response = self.assert_rejected("consent_pd", data(consent_pd=None))
        form = response.context["form"]
        self.assertEqual(set(form.errors), {"consent_pd"})

    def test_empty_form_rejected(self):
        # Браузер передаёт все поля формы, даже пустые
        empty = {key: "" for key in VALID if key != "consent_pd"}
        response = self.client.post(reverse("accounts:register"), empty)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(User.objects.count(), 0)
        self.assertTrue(
            {"last_name", "first_name", "phone", "email", "password", "password2", "consent_pd"}
            <= set(response.context["form"].errors)
        )
