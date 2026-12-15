"""
Страница «Врачи и услуги» (ФТ-1, ЛР №3 табл. 1.3, операция 3 руководства пользователя).

Примечание: SQLite сравнивает без учёта регистра только латиницу, поэтому
поиск проверяется по фамилии в том же регистре, что и в базе.
"""
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from catalog.models import Doctor, Service, Specialty


def make_doctor(last_name, first_name, specialty, experience=5, services=(), email=None, active=True):
    user = User.objects.create_user(
        email or f"{last_name.lower()}@clinic.test",
        "Pass12345",
        last_name=last_name,
        first_name=first_name,
        role=User.Role.DOCTOR,
        is_active=active,
    )
    doctor = Doctor.objects.create(user=user, specialty=specialty, experience_years=experience)
    doctor.services.set(services)
    return doctor


class DoctorsPageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.therapist = Specialty.objects.create(name="Терапевт")
        cls.cardio = Specialty.objects.create(name="Кардиолог")
        services = [
            Service.objects.create(name=f"Услуга {i}", price=Decimal("1500.00") + i, duration_min=30) for i in range(5)
        ]
        cls.petrov = make_doctor("Петров", "Андрей", cls.therapist, 12, services, email="petrov@clinic.test")
        cls.ivanova = make_doctor("Иванова", "Мария", cls.cardio, 1, services[:2], email="ivanova@clinic.test")
        cls.sidorov = make_doctor("Сидоров", "Олег", cls.cardio, 3, email="sidorov@clinic.test")
        cls.retired = make_doctor("Уволенный", "Врач", cls.therapist, email="old@clinic.test", active=False)

    def get(self, **params):
        return self.client.get(reverse("catalog:doctors"), params)

    def test_page_lists_active_doctors(self):
        response = self.get()
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "catalog/doctors.html")
        self.assertEqual(set(response.context["doctors"]), {self.petrov, self.ivanova, self.sidorov})
        self.assertContains(response, "Петров Андрей")
        self.assertContains(response, "стаж 12 лет")
        self.assertContains(response, "стаж 1 год")
        self.assertContains(response, "стаж 3 года")
        self.assertNotContains(response, "Уволенный")
        # Список специальностей: «Все специальности» по умолчанию
        self.assertContains(response, "Все специальности")
        self.assertContains(response, "Кардиолог")

    def test_available_to_guest_and_shows_schedule_button(self):
        response = self.get()
        self.assertContains(response, reverse("schedule:doctor_schedule", args=[self.petrov.pk]))

    def test_at_most_three_services_shown(self):
        response = self.get(q="Петров")
        content = response.content.decode()
        self.assertIn("Услуга 0", content)
        self.assertIn("Услуга 2", content)
        self.assertNotIn("Услуга 3", content)
        self.assertIn("ещё 2", content)
        self.assertIn("1\u00a0500\u00a0₽", content)

    def test_filter_by_specialty(self):
        response = self.get(specialty=self.cardio.pk)
        self.assertEqual(set(response.context["doctors"]), {self.ivanova, self.sidorov})
        self.assertNotContains(response, "Петров Андрей")

    def test_invalid_specialty_ignored(self):
        response = self.get(specialty="abc")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["doctors"]), 3)

    def test_search_by_surname(self):
        response = self.get(q="Иванова")
        self.assertEqual(list(response.context["doctors"]), [self.ivanova])

    def test_search_by_part_of_surname(self):
        response = self.get(q="Сидо")
        self.assertEqual(list(response.context["doctors"]), [self.sidorov])

    def test_search_by_full_name_words(self):
        response = self.get(q="Петров Андрей")
        self.assertEqual(list(response.context["doctors"]), [self.petrov])

    def test_search_and_specialty_combined(self):
        response = self.get(q="Петров", specialty=self.cardio.pk)
        self.assertEqual(list(response.context["doctors"]), [])
        self.assertContains(response, "Врачи не найдены")

    def test_search_query_limited_to_50_chars(self):
        response = self.get(q="Я" * 80)
        self.assertEqual(len(response.context["query"]), 50)

    def test_fetch_request_returns_list_only(self):
        response = self.client.get(reverse("catalog:doctors"), {"q": "Иванова"}, HTTP_X_REQUESTED_WITH="fetch")
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "catalog/_doctor_list.html")
        self.assertTemplateNotUsed(response, "base.html")
        content = response.content.decode()
        self.assertNotIn("<html", content)
        self.assertNotIn("doctor-search", content)
        self.assertIn("Иванова Мария", content)
        self.assertNotIn("Петров", content)

    def test_search_input_is_escaped(self):
        response = self.get(q="<script>alert(1)</script>")
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "<script>alert(1)</script>")
