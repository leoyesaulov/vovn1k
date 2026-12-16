"""
Тесты страниц модуля «Записи» по макетам ЛР №3: p08 «Мои записи» (вкладки, снэкбар),
p07 «Запись на приём» / «Редактирование записи» (поля, сводка), p12 «Записи пациентов»
(фильтр, постраничный вывод) и правило «одна акцентная кнопка на странице».
"""
import re

from django.test import TestCase
from django.urls import reverse

from appointments.models import Appointment
from payments.models import Payment

from .factories import day_after, make_appointment, make_client, make_doctor, make_service, make_slot

ACCENT_RE = re.compile(r'class="[^"]*\bbtn--accent\b')


def accents(response):
    return len(ACCENT_RE.findall(response.content.decode()))


class Fixture(TestCase):
    def setUp(self):
        self.service = make_service("Первичный приём", 2000)
        self.doctor = make_doctor("Смирнова", services=[self.service])
        self.day = day_after(2)
        self.patient = make_client("Иванов")
        self.slot10 = make_slot(self.doctor, self.day, "10:00")
        self.slot11 = make_slot(self.doctor, self.day, "11:00")


class MyTabsTests(Fixture):
    """p08: вкладки «Предстоящие (N) | Прошедшие | Отменённые»."""

    def setUp(self):
        super().setUp()
        self.upcoming = make_appointment(self.patient, self.slot10)
        self.upcoming2 = make_appointment(self.patient, make_slot(self.doctor, day_after(3), "09:00"))
        self.past = make_appointment(self.patient, make_slot(self.doctor, day_after(-2), "09:00"))
        self.cancelled = make_appointment(self.patient, self.slot11, status=Appointment.Status.CANCELLED)
        self.client.force_login(self.patient)

    def test_default_tab_is_upcoming_with_count(self):
        page = self.client.get(reverse("appointments:my"))
        self.assertEqual(page.context["tab"], "upcoming")
        self.assertEqual([a.pk for a in page.context["items"]], [self.upcoming.pk, self.upcoming2.pk])
        self.assertContains(page, 'class="tabs"')
        self.assertContains(page, "Предстоящие (2)")
        self.assertContains(page, "Прошедшие")
        self.assertContains(page, "Отменённые")
        self.assertContains(page, 'href="?tab=past"')
        self.assertContains(page, 'aria-current="page">Предстоящие (2)</a>')
        self.assertContains(page, "btn--icon-edit")
        self.assertContains(page, "btn--icon-delete")
        self.assertContains(page, reverse("appointments:edit", args=[self.upcoming.pk]))
        self.assertNotContains(page, reverse("appointments:edit", args=[self.past.pk]))
        self.assertNotContains(page, "Прошедшие и отменённые")

    def test_past_tab(self):
        page = self.client.get(reverse("appointments:my"), {"tab": "past"})
        self.assertEqual([a.pk for a in page.context["items"]], [self.past.pk])
        self.assertNotContains(page, reverse("appointments:edit", args=[self.past.pk]))
        self.assertNotContains(page, reverse("appointments:delete", args=[self.past.pk]))

    def test_cancelled_tab_without_actions(self):
        page = self.client.get(reverse("appointments:my"), {"tab": "cancelled"})
        self.assertEqual([a.pk for a in page.context["items"]], [self.cancelled.pk])
        self.assertContains(page, "Отменена")
        self.assertNotContains(page, reverse("payments:pay", args=[self.cancelled.pk]))
        self.assertNotContains(page, reverse("appointments:edit", args=[self.cancelled.pk]))
        self.assertNotContains(page, reverse("appointments:delete", args=[self.cancelled.pk]))

    def test_unknown_tab_falls_back_to_upcoming(self):
        page = self.client.get(reverse("appointments:my"), {"tab": "<script>"})
        self.assertEqual(page.context["tab"], "upcoming")
        self.assertNotContains(page, "<script>")

    def test_empty_states_per_tab(self):
        Appointment.objects.all().delete()
        texts = {
            "upcoming": "Предстоящих записей нет.",
            "past": "Прошедших записей нет.",
            "cancelled": "Отменённых записей нет.",
        }
        for tab, text in texts.items():
            page = self.client.get(reverse("appointments:my"), {"tab": tab})
            self.assertContains(page, text, msg_prefix=tab)
            self.assertNotContains(page, "<table", msg_prefix=tab)
            self.assertEqual(accents(page), 1, tab)

    def test_new_appointment_button_opens_booking_form(self):
        page = self.client.get(reverse("appointments:my"))
        new_url = reverse("appointments:new")
        self.assertRegex(page.content.decode(), rf'class="btn btn--accent" href="{re.escape(new_url)}"')
        self.assertContains(page, "Новая запись")

    def test_paid_row_has_disabled_delete(self):
        Payment.objects.create(appointment=self.upcoming, amount=2000, status="paid", external_id="t-p")
        page = self.client.get(reverse("appointments:my"))
        self.assertNotContains(page, reverse("appointments:delete", args=[self.upcoming.pk]))
        self.assertContains(page, "Удаление недоступно: запись оплачена")
        self.assertContains(page, 'aria-disabled="true"')


class SnackbarTests(Fixture):
    """p08: после удаления — тёмный снэкбар «Запись удалена · ОТМЕНИТЬ»."""

    def test_delete_shows_snackbar_with_undo(self):
        appt = make_appointment(self.patient, self.slot10)
        self.client.force_login(self.patient)
        response = self.client.post(reverse("appointments:delete", args=[appt.pk]), follow=True)
        self.assertRedirects(response, reverse("appointments:my"))
        html = response.content.decode()
        self.assertIn('class="alert snackbar"', html)
        self.assertIn("Запись удалена", html)
        restore_url = reverse("appointments:restore", args=[appt.pk])
        snackbar = html[html.index('class="alert snackbar"'):]
        snackbar = snackbar[:snackbar.index("</div>")]
        self.assertIn(f'action="{restore_url}"', snackbar)
        self.assertIn("Отменить", snackbar)
        # Удалённая запись перешла на вкладку «Отменённые»
        self.assertEqual(list(response.context["items"]), [])
        self.assertContains(response, "Предстоящие (0)")


class BookingFormPageTests(Fixture):
    """p07: «Запись на приём» и «Редактирование записи №N»."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.patient)

    def test_new_form_without_doctor(self):
        page = self.client.get(reverse("appointments:new"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, '<h1 class="page-title">Запись на приём</h1>', html=True)
        self.assertContains(page, "Выберите врача, услугу и удобное время")
        self.assertContains(page, "Выберите врача")
        self.assertContains(page, "Сводка записи")
        self.assertContains(page, 'class="summary"')
        self.assertEqual(page.context["summary"], {"doctor": "", "service": "", "when": "", "price": None})
        self.assertContains(page, 'class="field-row"')
        self.assertNotContains(page, "Удалить запись")
        self.assertNotContains(page, "Статус записи")
        self.assertEqual(accents(page), 1)

    def test_new_form_summary_from_slot(self):
        page = self.client.get(reverse("appointments:new"), {"slot": self.slot10.pk, "service": self.service.pk})
        summary = page.context["summary"]
        self.assertEqual(summary["doctor"], self.doctor.user.short_name)
        self.assertEqual(summary["service"], "Первичный приём")
        self.assertEqual(summary["when"], f"{self.day:%d.%m.%Y}, 10:00")
        self.assertContains(page, "2 000 ₽")

    def test_edit_form(self):
        appt = make_appointment(self.patient, self.slot10, comment="Головная боль")
        page = self.client.get(reverse("appointments:edit", args=[appt.pk]))
        self.assertContains(page, f'<h1 class="page-title">Редактирование записи №{appt.pk}</h1>', html=True)
        self.assertContains(page, "Измените данные и сохраните запись")
        self.assertEqual(page.context["title"], f"Редактирование записи №{appt.pk}")
        # Телефон — из профиля, только для чтения (в записи отдельного телефона нет)
        self.assertRegex(page.content.decode(), r'<input type="tel" id="id_phone" value="[^"]+"[^>]*readonly')
        self.assertContains(page, 'data-counter')
        self.assertContains(page, 'class="btn btn--danger" type="submit" form="delete-form"')
        self.assertContains(page, f'action="{reverse("appointments:delete", args=[appt.pk])}" id="delete-form"')
        self.assertContains(page, f'class="btn btn--outline" href="{reverse("appointments:my")}"')
        self.assertContains(page, "Статус записи")
        self.assertContains(page, "Не оплачена")
        self.assertEqual(page.context["summary"]["when"], f"{self.day:%d.%m.%Y}, 10:00")
        self.assertEqual(accents(page), 1)

    def test_edit_paid_disables_delete(self):
        appt = make_appointment(self.patient, self.slot10)
        Payment.objects.create(appointment=appt, amount=2000, status="paid", external_id="t-e")
        page = self.client.get(reverse("appointments:edit", args=[appt.pk]))
        self.assertContains(page, "Запись оплачена")
        self.assertRegex(page.content.decode(), r'form="delete-form"\s+disabled')
        self.assertContains(page, "Оплачена")


class DoctorListPageTests(Fixture):
    """p12: «Записи пациентов» — фильтр, «Показано X из Y», страницы по 10."""

    def setUp(self):
        super().setUp()
        self.items = []
        for i in range(12):
            hhmm = f"{8 + i // 2:02d}:{'30' if i % 2 else '00'}"
            slot = make_slot(self.doctor, day_after(4), hhmm)
            patient = make_client(f"Пациентов{i:02d}")
            self.items.append(make_appointment(patient, slot))
        self.client.force_login(self.doctor.user)
        self.url = reverse("appointments:doctor_list")

    def test_filter_card_and_columns(self):
        page = self.client.get(self.url, {"date": day_after(4).isoformat()})
        self.assertContains(page, '<h1 class="page-title">Записи пациентов</h1>', html=True)
        self.assertContains(page, "filter-card")
        self.assertContains(page, "Все статусы")
        self.assertContains(page, 'placeholder="Фамилия"')
        self.assertContains(page, "field--search")
        self.assertContains(page, ">Показать</button>")
        self.assertContains(page, "Действия")
        self.assertEqual(accents(page), 0)  # на макете p12 акцентной кнопки нет

    def test_pagination_text(self):
        page = self.client.get(self.url, {"date": day_after(4).isoformat()})
        self.assertEqual(len(page.context["items"]), 10)
        self.assertContains(page, "Показано 10 из 12")
        # Общий фрагмент includes/pagination.html: текущая страница + текст для экранного диктора
        self.assertRegex(page.content.decode(), r'<span aria-current="page"><span class="sr-only">Страница </span>1<span class="sr-only"> из 2</span></span>')
        self.assertContains(page, "page=2")
        second = self.client.get(self.url, {"date": day_after(4).isoformat(), "page": 2})
        self.assertEqual([a.pk for a in second.context["items"]], [a.pk for a in self.items[10:]])
        self.assertContains(second, "Показано 2 из 12")
        self.assertContains(second, f"date={day_after(4).isoformat()}")  # фильтр сохраняется в ссылках

    def test_single_page_has_no_pagination(self):
        page = self.client.get(self.url, {"date": day_after(4).isoformat(), "patient": "Пациентов03"})
        self.assertEqual([a.pk for a in page.context["items"]], [self.items[3].pk])
        self.assertContains(page, "Показано 1 из 1")
        self.assertNotContains(page, 'class="pagination"')

    def test_patient_filter_not_found(self):
        page = self.client.get(self.url, {"date": day_after(4).isoformat(), "patient": "Нетакого"})
        self.assertContains(page, "Записи не найдены")

    def test_cancelled_has_no_actions(self):
        appt = self.items[0]
        appt.status = Appointment.Status.CANCELLED
        appt.save()
        page = self.client.get(self.url, {"date": day_after(4).isoformat()})
        self.assertNotContains(page, reverse("appointments:doctor_cancel", args=[appt.pk]))
        self.assertNotContains(page, reverse("appointments:doctor_edit", args=[appt.pk]))
        self.assertContains(page, reverse("appointments:doctor_cancel", args=[self.items[1].pk]))

    def test_doctor_edit_page(self):
        appt = self.items[0]
        page = self.client.get(reverse("appointments:doctor_edit", args=[appt.pk]))
        self.assertContains(page, f"Изменение записи №{appt.pk}")
        self.assertContains(page, "Сводка записи")
        self.assertContains(page, 'class="field-row"')
        self.assertContains(page, appt.client.short_name)
        self.assertEqual(accents(page), 1)
