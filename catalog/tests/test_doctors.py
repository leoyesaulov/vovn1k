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
        # Карточка: фамилия и инициалы (макет p04: «Смирнова А. В.»)
        self.assertContains(response, "Петров А.")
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
        # На чипах — только названия услуг, без цен (макет p04)
        self.assertNotIn("1\u00a0500\u00a0₽", content)

    def test_filter_by_specialty(self):
        response = self.get(specialty=self.cardio.pk)
        self.assertEqual(set(response.context["doctors"]), {self.ivanova, self.sidorov})
        self.assertNotContains(response, "Петров А.")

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
        self.assertIn("Иванова М.", content)
        self.assertNotIn("Петров", content)

    def test_search_input_is_escaped(self):
        response = self.get(q="<script>alert(1)</script>")
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "<script>alert(1)</script>")


class DoctorsPageLayoutTests(TestCase):
    """Макет p04: фильтр «Найти» / «Сбросить», ближайшее время, нумерация страниц по 6 карточек."""

    @classmethod
    def setUpTestData(cls):
        cls.therapist = Specialty.objects.create(name="Терапевт")
        cls.cardio = Specialty.objects.create(name="Кардиолог")
        # 8 терапевтов и 1 кардиолог: фамилии по алфавиту — порядок карточек
        cls.therapists = [
            make_doctor(f"Терапевтов{chr(ord('А') + i)}", "Иван", cls.therapist, email=f"t{i}@clinic.test")
            for i in range(8)
        ]
        cls.cardiologist = make_doctor("Кардиологов", "Пётр", cls.cardio, email="c@clinic.test")

    def get(self, **params):
        return self.client.get(reverse("catalog:doctors"), params)

    def test_page_copy_and_filter_controls(self):
        response = self.get()
        self.assertContains(response, '<h1 class="page-title">Врачи</h1>', html=True)
        self.assertContains(response, "Выберите специалиста и удобное время приёма")
        self.assertContains(response, 'placeholder="Введите фамилию"')
        self.assertContains(response, "field--search")
        self.assertContains(response, ">Найти</button>")
        # «Сбросить» — ссылка на страницу без условий поиска
        self.assertContains(
            response, f'<a class="btn btn--text" href="{reverse("catalog:doctors")}">Сбросить</a>', html=True
        )
        self.assertContains(response, 'id="doctor-search"')
        self.assertContains(response, 'id="doctor-list"')

    def test_six_doctors_per_page(self):
        first = self.get()
        self.assertEqual(len(first.context["doctors"]), 6)
        self.assertEqual(first.context["page_obj"].paginator.num_pages, 2)
        self.assertContains(first, 'class="pagination"')
        self.assertContains(first, '<span aria-current="page">1</span>', html=True)
        second = self.get(page=2)
        self.assertEqual(len(second.context["doctors"]), 3)
        self.assertEqual(self.get(page="мусор").context["page_obj"].number, 1)
        self.assertEqual(self.get(page=99).context["page_obj"].number, 2)

    def test_pagination_links_keep_filters(self):
        response = self.get(q="Терапевтов", specialty=self.therapist.pk)
        self.assertEqual(response.context["page_obj"].paginator.count, 8)
        url = reverse("catalog:doctors")
        self.assertContains(response, f'href="{url}?q=%D0%A2%D0%B5%D1%80%D0%B0%D0%BF%D0%B5%D0%B2%D1%82%D0%BE%D0%B2'
                                      f'&amp;specialty={self.therapist.pk}&amp;page=2"')

    def test_no_pagination_for_single_page(self):
        response = self.get(specialty=self.cardio.pk)
        self.assertNotContains(response, 'class="pagination"')

    def test_live_search_returns_first_page_with_pagination(self):
        response = self.client.get(reverse("catalog:doctors"), {"q": "Терапевтов"}, HTTP_X_REQUESTED_WITH="fetch")
        self.assertTemplateUsed(response, "catalog/_doctor_list.html")
        self.assertEqual(response.context["page_obj"].number, 1)
        self.assertContains(response, 'class="pagination"')

    def test_nearest_time_labels(self):
        from datetime import time, timedelta

        from appointments.tests.factories import make_appointment, make_client, make_slot
        from schedule import services

        a, b, c = self.therapists[:3]
        tomorrow = services.today() + timedelta(days=1)
        make_slot(a, tomorrow, "10:30")
        make_slot(a, tomorrow, "12:00")
        later = services.today() + timedelta(days=5)
        make_slot(b, later, "09:00")
        # У третьего врача единственный слот занят — свободного времени нет
        service = Service.objects.create(name="Приём", price=Decimal("1000.00"), duration_min=30)
        make_appointment(make_client("Клиентов"), make_slot(c, tomorrow, "09:00"), service=service)
        make_slot(c, tomorrow, "11:00", is_open=False)
        response = self.get()
        self.assertContains(response, "Ближайшее время: завтра, 10:30")
        month = services.MONTHS_SHORT[later.month - 1]
        suffix = f" {later.year}" if later.year != services.today().year else ""
        self.assertContains(response, f"Ближайшее время: {later.day} {month}{suffix}, 09:00")
        self.assertContains(response, "Ближайшее время: нет свободного времени")
        self.assertEqual(services.nearest_label(services.aware(services.today(), time(23, 59))), "сегодня, 23:59")

    def test_nearest_time_without_n_plus_one(self):
        from datetime import timedelta

        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from appointments.tests.factories import make_slot
        from schedule import services

        def count(**params):
            with CaptureQueriesContext(connection) as ctx:
                self.get(**params)
            return len(ctx.captured_queries)

        day = services.today() + timedelta(days=2)
        for d in self.therapists + [self.cardiologist]:
            make_slot(d, day, "10:00")
        # 1 врач на странице и 6 врачей — одинаковое число запросов
        self.assertEqual(count(specialty=self.cardio.pk), count())

    def test_card_markup(self):
        response = self.get(specialty=self.cardio.pk)
        self.assertContains(response, '<article class="card doctor-card">')
        self.assertContains(response, 'class="btn btn--outline"')
        self.assertContains(response, "Кардиологов П.")
