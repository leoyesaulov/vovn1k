"""
Тесты расписания: страница «Расписание врача» (табл. 1.4) и «Врач: расписание»
(табл. 1.9, тест-кейс TC-07 ЛР №4).
"""
import re
from datetime import time, timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from appointments import services as booking
from appointments.tests.factories import (
    day_after, make_appointment, make_client, make_doctor, make_service, make_slot,
)
from audit.models import AuditEvent
from schedule import services
from schedule.models import Slot


def keys_of_open_slots(doctor, monday):
    """Ключи открытых ячеек недели — как их отправляет форма «Сохранить расписание»."""
    result = []
    for s in Slot.objects.filter(
        doctor=doctor, is_open=True,
        start_at__gte=services.aware(monday, time(0, 0)),
        start_at__lt=services.aware(monday + timedelta(days=7), time(0, 0)),
    ):
        result.append(timezone.localtime(s.start_at).strftime("%Y-%m-%dT%H:%M"))
    return result


class ScheduleFixture(TestCase):
    def setUp(self):
        self.service = make_service()
        self.doctor = make_doctor("Петров", services=[self.service])
        self.day = day_after(2)
        self.monday = services.week_start(self.day)
        services.generate_slots(self.doctor, self.day, time(9, 0), time(13, 0))
        self.patient = make_client("Смирнова")
        self.slot11 = Slot.objects.get(doctor=self.doctor, start_at=services.aware(self.day, time(11, 0)))
        self.slot12 = Slot.objects.get(doctor=self.doctor, start_at=services.aware(self.day, time(12, 0)))
        self.appt = make_appointment(self.patient, self.slot12)

    def public_url(self):
        return reverse("schedule:doctor_schedule", args=[self.doctor.pk]) + (
            f"?week={self.monday.isoformat()}&day={self.day.isoformat()}"
        )


class TC07DoctorScheduleTests(ScheduleFixture):
    """TC-07: врач закрывает свободный слот и не может закрыть занятый."""

    def test_close_free_slot_and_keep_busy(self):
        self.client.force_login(self.doctor.user)
        page = self.client.get(reverse("schedule:my_schedule") + f"?week={self.monday.isoformat()}")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Сохранить расписание")
        self.assertContains(page, "Есть несохранённые изменения")
        self.assertContains(page, self.patient.last_name)  # в занятой ячейке — фамилия пациента
        key11 = timezone.localtime(self.slot11.start_at).strftime("%Y-%m-%dT%H:%M")
        key12 = timezone.localtime(self.slot12.start_at).strftime("%Y-%m-%dT%H:%M")
        # Отправляем все открытые ячейки, кроме 11:00 и занятой 12:00
        keys = [k for k in keys_of_open_slots(self.doctor, self.monday) if k not in (key11, key12)]
        shown = [c["key"] for row in page.context["rows"] for c in row["cells"] if c["state"] != "busy" and not c["past"]]
        self.assertNotIn(key12, shown)
        response = self.client.post(
            reverse("schedule:my_schedule"),
            {"action": "cells", "week": self.monday.isoformat(), "open": keys, "cell": shown},
            follow=True,
        )
        self.assertNotContains(response, "успели записаться")
        self.assertContains(response, "Расписание сохранено")
        self.slot11.refresh_from_db()
        self.slot12.refresh_from_db()
        self.assertFalse(self.slot11.is_open)
        self.assertTrue(self.slot12.is_open, "Занятый слот не закрывается")
        self.appt.refresh_from_db()
        self.assertTrue(self.appt.is_active)
        self.assertTrue(AuditEvent.objects.filter(action="schedule.save", user=self.doctor.user).exists())

        # Клиент: слота 11:00 нет среди свободных, клиент не может на него записаться
        self.client.force_login(make_client("Кузнецов"))
        page = self.client.get(self.public_url())
        shown = [i["slot"].pk for i in page.context["current_day"]["slots"]]
        self.assertNotIn(self.slot11.pk, shown)
        self.assertNotContains(page, f'value="{self.slot11.pk}"')
        with self.assertRaises(booking.BookingError):
            booking.book(make_client("Орлов"), self.slot11.pk, self.service.pk)

    def test_slot_booked_while_doctor_edits_is_not_closed(self):
        key11 = timezone.localtime(self.slot11.start_at).strftime("%Y-%m-%dT%H:%M")
        shown = keys_of_open_slots(self.doctor, self.monday)
        shown.remove(timezone.localtime(self.slot12.start_at).strftime("%Y-%m-%dT%H:%M"))  # занятая — не в форме
        # Пока врач редактировал, клиент записался на 11:00
        make_appointment(make_client("Орлов"), self.slot11)
        opened, closed, skipped = services.save_week_cells(
            self.doctor, self.monday, [k for k in shown if k != key11], actor=self.doctor.user, shown_keys=shown
        )
        self.assertEqual((opened, closed, skipped), (0, 0, 1))
        self.slot11.refresh_from_db()
        self.assertTrue(self.slot11.is_open)
        # Ячейки, которых не было в форме (занятая 12:00), не считаются пропущенными
        self.slot12.refresh_from_db()
        self.assertTrue(self.slot12.is_open)

    def test_open_closed_cell_creates_slot(self):
        self.client.force_login(self.doctor.user)
        new_key = f"{self.day.isoformat()}T15:00"
        keys = keys_of_open_slots(self.doctor, self.monday) + [new_key]
        self.client.post(reverse("schedule:my_schedule"), {"action": "cells", "week": self.monday.isoformat(), "open": keys})
        slot = Slot.objects.get(doctor=self.doctor, start_at=services.aware(self.day, time(15, 0)))
        self.assertTrue(slot.is_open)
        self.assertTrue(booking.is_free(slot))

    def test_set_slot_open_refuses_busy(self):
        with self.assertRaises(services.ScheduleError):
            services.set_slot_open(self.slot12, False, actor=self.doctor.user)
        services.set_slot_open(self.slot11, False, actor=self.doctor.user)
        self.slot11.refresh_from_db()
        self.assertFalse(self.slot11.is_open)

    def test_week_template_sets_hours_and_keeps_booked(self):
        self.client.force_login(self.doctor.user)
        other_day = self.day + timedelta(days=1) if self.day.weekday() < 6 else self.day - timedelta(days=1)
        work_days = [self.day.isoformat()]
        if other_day >= services.today():
            services.generate_slots(self.doctor, other_day, time(9, 0), time(10, 0))
        response = self.client.post(
            reverse("schedule:my_schedule"),
            {"action": "template", "week": self.monday.isoformat(), "days": work_days, "start": "09:00", "end": "11:00"},
            follow=True,
        )
        self.assertContains(response, "Расписание недели обновлено")
        open_times = {
            timezone.localtime(s.start_at).strftime("%H:%M")
            for s in Slot.objects.filter(doctor=self.doctor, is_open=True, start_at__date=self.day)
        }
        # 09:00–11:00 открыты, 11:00 и позже закрыты, кроме занятого 12:00
        self.assertEqual(open_times, {"09:00", "09:30", "10:00", "10:30", "12:00"})
        if other_day >= services.today():
            self.assertFalse(
                Slot.objects.filter(doctor=self.doctor, is_open=True, start_at__date=other_day).exists(),
                "Нерабочий день закрыт",
            )
        self.assertTrue(AuditEvent.objects.filter(action="schedule.week").exists())

    def test_hours_validation(self):
        with self.assertRaises(services.ScheduleError):
            services.set_working_hours(self.doctor, self.day, time(9, 0), time(9, 0))
        with self.assertRaises(services.ScheduleError):
            services.set_working_hours(self.doctor, self.day, time(6, 30), time(9, 0))
        with self.assertRaises(services.ScheduleError):
            services.set_working_hours(self.doctor, self.day, time(20, 30), time(21, 0))  # «с» — не позже 20:00
        with self.assertRaises(services.ScheduleError):
            services.set_working_hours(self.doctor, self.day, time(9, 0), time(21, 30))
        with self.assertRaises(services.ScheduleError):
            services.set_working_hours(self.doctor, day_after(-1), time(9, 0), time(10, 0))
        self.client.force_login(self.doctor.user)
        response = self.client.post(
            reverse("schedule:my_schedule"),
            {"action": "template", "week": self.monday.isoformat(), "days": [self.day.isoformat()],
             "start": "12:00", "end": "10:00"},
            follow=True,
        )
        self.assertContains(response, "позже времени «с»")

    def test_set_working_hours_for_day(self):
        opened, closed = services.set_working_hours(self.doctor, self.day, time(8, 0), time(10, 0), actor=self.doctor.user)
        self.assertEqual(opened, 0)  # новые слоты создаются открытыми
        self.assertEqual(closed, 5)  # 10:00, 10:30, 11:00, 11:30, 12:30 (12:00 занят)
        times = sorted(
            timezone.localtime(s.start_at).strftime("%H:%M")
            for s in services.free_slots(self.doctor, self.day)
        )
        self.assertEqual(times, ["08:00", "08:30", "09:00", "09:30"])
        self.assertTrue(AuditEvent.objects.filter(action="schedule.hours").exists())

    def test_choices_for_from_and_to(self):
        starts = services.start_choices()
        ends = services.end_choices()
        self.assertEqual(starts[0], time(7, 0))
        self.assertEqual(starts[-1], time(20, 0))
        self.assertEqual(ends[0], time(7, 30))
        self.assertEqual(ends[-1], time(21, 0))

    def test_doctor_without_profile_gets_404(self):
        from appointments.tests.factories import make_user

        self.client.force_login(make_user("doctor", last_name="Безпрофильный"))
        self.assertEqual(self.client.get(reverse("schedule:my_schedule")).status_code, 404)


class PublicScheduleTests(ScheduleFixture):
    """«Расписание врача»: неделя, вкладки дней, слоты (табл. 1.4)."""

    def test_guest_sees_free_and_busy_slots(self):
        page = self.client.get(self.public_url())
        self.assertEqual(page.status_code, 200)
        states = {i["slot"].pk: i["state"] for i in page.context["current_day"]["slots"]}
        self.assertEqual(states[self.slot11.pk], "free")
        self.assertEqual(states[self.slot12.pk], "busy")
        self.assertContains(page, "Для записи необходимо войти в аккаунт")
        self.assertContains(page, self.service.name)

    def test_week_switcher_limits(self):
        far_past = services.week_start(services.today()) - timedelta(days=21)
        page = self.client.get(reverse("schedule:doctor_schedule", args=[self.doctor.pk]), {"week": far_past.isoformat()})
        self.assertEqual(page.context["week"], services.week_start(services.today()))
        self.assertIsNone(page.context["prev_week"])
        far_future = services.today() + timedelta(days=200)
        page = self.client.get(reverse("schedule:doctor_schedule", args=[self.doctor.pk]), {"week": far_future.isoformat()})
        self.assertEqual(page.context["week"], services.week_start(services.horizon_date()))
        self.assertIsNone(page.context["next_week"])
        page = self.client.get(reverse("schedule:doctor_schedule", args=[self.doctor.pk]), {"week": "мусор"})
        self.assertEqual(page.status_code, 200)

    def test_days_without_free_slots_are_disabled(self):
        page = self.client.get(self.public_url())
        by_day = {d["date"]: d["free_count"] for d in page.context["days"]}
        self.assertEqual(by_day[self.day], 7)  # 9:00–13:00 = 8 слотов, один занят
        self.assertTrue(all(count == 0 for d, count in by_day.items() if d != self.day))
        self.assertContains(page, 'aria-disabled="true"')

    def test_default_day_is_first_with_free_slots(self):
        page = self.client.get(
            reverse("schedule:doctor_schedule", args=[self.doctor.pk]), {"week": self.monday.isoformat()}
        )
        self.assertEqual(page.context["current_day"]["date"], self.day)

    def test_inactive_or_missing_doctor_404(self):
        self.assertEqual(self.client.get(reverse("schedule:doctor_schedule", args=[99999])).status_code, 404)

    def test_nearest_free_slot(self):
        nearest = services.nearest_free_slot(self.doctor)
        self.assertEqual(timezone.localtime(nearest.start_at).time(), time(9, 0))
        busy_or_closed = make_slot(self.doctor, day_after(1), "08:00", is_open=False)
        self.assertNotEqual(services.nearest_free_slot(self.doctor), busy_or_closed)

    def test_week_label(self):
        from datetime import date

        self.assertEqual(services.week_label(date(2026, 12, 14)), "14 – 20 декабря 2026")
        self.assertEqual(services.week_label(date(2026, 12, 28)), "28 декабря 2026 – 3 января 2027")


class PublicSchedulePageStructureTests(ScheduleFixture):
    """Макет p06: карточка врача, неделя, 7 плиток дней, слоты, блок «Ваша запись»."""

    def test_structure_and_copy(self):
        page = self.client.get(self.public_url())
        content = page.content.decode()
        self.assertContains(page, "К списку врачей")
        self.assertContains(page, f'href="{reverse("catalog:doctors")}"')
        self.assertContains(page, f'<h1 class="card__title doctor-head__name" id="doctor-name">{self.doctor.full_name}</h1>', html=True)
        self.assertContains(page, "avatar--large")
        self.assertContains(page, services.week_label(self.monday))
        self.assertEqual(len(re.findall(r'class="day-tab[ "]', content)), 7)
        self.assertContains(page, "day-tab--active")
        self.assertContains(page, "day-tab--disabled")
        self.assertContains(page, 'class="slots"')
        self.assertContains(page, "slot--busy")
        for text in ("Свободно", "Занято", "Выбрано", "Ваша запись", "Врач", "Дата", "Время", "Стоимость"):
            self.assertContains(page, text)
        self.assertContains(page, self.doctor.user.short_name)
        self.assertContains(page, f'data-date="{services.summary_day_label(self.day)}"')
        self.assertContains(page, 'data-time="11:00"')
        self.assertContains(page, 'id="summary-date"')
        # Ровно одна янтарная кнопка — «Записаться»
        self.assertEqual(content.count("btn--accent"), 1)
        # Комментарий — необязательное поле: он переносится на страницу «Запись на приём»
        self.assertContains(page, 'name="comment"')
        self.assertNotContains(page, "style=")

    def test_client_does_not_see_login_note(self):
        self.client.force_login(make_client("Кузнецов"))
        page = self.client.get(self.public_url())
        self.assertNotContains(page, "Для записи необходимо войти в аккаунт")
        self.assertTrue(page.context["can_book"])

    def test_summary_day_label(self):
        from datetime import date

        self.assertEqual(services.summary_day_label(date(2026, 10, 21)), "21 октября, среда")


class MySchedulePageStructureTests(ScheduleFixture):
    """Макет p11: «Моё расписание» — сетка недели и карточка «Шаблон недели»."""

    def test_structure_and_copy(self):
        self.client.force_login(self.doctor.user)
        page = self.client.get(reverse("schedule:my_schedule") + f"?week={self.monday.isoformat()}")
        content = page.content.decode()
        self.assertContains(page, '<h1 class="page-title">Моё расписание</h1>', html=True)
        self.assertContains(page, "Нажмите на ячейку, чтобы открыть или закрыть время приёма")
        self.assertContains(page, 'class="grid-2"')
        self.assertContains(page, services.week_label(self.monday))
        self.assertContains(page, "cell--free")
        self.assertContains(page, "cell--closed")
        self.assertContains(page, "cell--busy")
        # Занятая ячейка: фамилия и инициал пациента — «Смирнова И.»
        self.assertContains(page, f"{self.patient.last_name} {self.patient.first_name[0]}.")
        for text in ("Свободно", "Занято записью", "Закрыто", "Шаблон недели", "Рабочие дни", "Время с", "Время по",
                     "Длительность приёма", "30 минут", "Применить к неделе", "Сохранить расписание",
                     "Есть несохранённые изменения"):
            self.assertContains(page, text)
        self.assertEqual(content.count('class="day-pill"'), 7)
        # Кнопка «Сохранить расписание» в правой карточке отправляет форму сетки
        self.assertContains(page, 'form="cells-form"')
        self.assertEqual(content.count("btn--accent"), 1)
        self.assertNotContains(page, "style=")
        self.assertNotContains(page, "container--wide")
