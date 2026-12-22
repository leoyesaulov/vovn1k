"""Журнал событий (ФТ-10, раздел 3 РПЗ): доступ только администратору, фильтры, страницы."""
from datetime import time, timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from audit import services as audit
from audit.labels import ACTION_LABELS, action_label, object_label
from audit.models import AuditEvent
from catalog.models import Doctor, Specialty
from schedule import services as schedule
from schedule.models import Slot

URL = reverse("audit:journal")


def make_user(email, role, last_name="Тестов", phone=None):
    return User.objects.create_user(
        email, "Pass12345", last_name=last_name, first_name="Тест", role=role, phone=phone, consent_pd=True
    )


class JournalAccessTests(TestCase):
    def test_guest_redirected_to_login(self):
        response = self.client.get(URL)
        self.assertRedirects(response, f"{reverse('accounts:login')}?next={URL}", fetch_redirect_response=False)

    def test_client_and_doctor_forbidden(self):
        for role in (User.Role.CLIENT, User.Role.DOCTOR):
            with self.subTest(role=role):
                self.client.force_login(make_user(f"{role}@clinic.test", role))
                response = self.client.get(URL)
                self.assertEqual(response.status_code, 403)
                self.assertTemplateUsed(response, "errors/403.html")

    def test_admin_allowed(self):
        self.client.force_login(make_user("admin@clinic.test", User.Role.ADMIN))
        response = self.client.get(URL)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Журнал событий")


class JournalContentTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = make_user("admin@clinic.test", User.Role.ADMIN, "Админова")
        cls.alice = make_user("alice@clinic.test", User.Role.CLIENT, "Алексеева", "+79005550001")
        cls.bob = make_user("bob@clinic.test", User.Role.CLIENT, "Борисов", "+79005550002")

    def setUp(self):
        self.client.force_login(self.admin)

    def test_real_login_recorded_with_ip_and_shown(self):
        self.client.logout()
        self.client.post(
            reverse("accounts:login"), {"login": "alice@clinic.test", "password": "Pass12345"}, REMOTE_ADDR="192.0.2.15"
        )
        event = AuditEvent.objects.get(action="auth.login")
        self.assertEqual(event.user, self.alice)
        self.assertEqual(event.ip, "192.0.2.15")

        self.client.force_login(self.admin)
        response = self.client.get(URL)
        self.assertContains(response, "Вход в систему")
        self.assertContains(response, "192.0.2.15")
        self.assertContains(response, "Алексеева Т.")

    def test_ip_from_proxy_header(self):
        self.client.logout()
        self.client.post(
            reverse("accounts:login"),
            {"login": "alice@clinic.test", "password": "Pass12345"},
            HTTP_X_FORWARDED_FOR="203.0.113.9, 10.0.0.1",
        )
        self.assertEqual(AuditEvent.objects.get(action="auth.login").ip, "203.0.113.9")

    def test_failed_login_shown_as_guest(self):
        self.client.logout()
        self.client.post(reverse("accounts:login"), {"login": "alice@clinic.test", "password": "Wrong123"})
        self.client.force_login(self.admin)
        response = self.client.get(URL)
        self.assertContains(response, "Неудачная попытка входа")
        self.assertContains(response, "Гость")

    def test_labels(self):
        self.assertEqual(action_label("appointment.cancel"), "Запись отменена")
        self.assertEqual(action_label("ticket.answer"), "Ответ на обращение")
        self.assertEqual(action_label("something.new"), "something.new")
        self.assertEqual(object_label("Appointment#12"), "Запись №12")
        self.assertEqual(object_label("Widget#3"), "Widget №3")
        self.assertEqual(object_label("Payment#5 service sbp"), "Платёж №5 (услуга, через СБП)")
        self.assertEqual(object_label("ivanov@mail.test"), "ivanov@mail.test")

    def test_unknown_action_shown_as_code_and_filterable(self):
        audit.log(self.alice, "custom.event", "X")
        response = self.client.get(URL)
        self.assertContains(response, "custom.event")
        response = self.client.get(URL, {"action": "custom.event"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([e.action for e in response.context["page"]], ["custom.event"])

    def test_filter_by_action_and_group(self):
        audit.log(self.alice, "auth.login", self.alice)
        audit.log(self.alice, "appointment.create", "Appointment#1")
        audit.log(self.alice, "appointment.cancel", "Appointment#1")
        response = self.client.get(URL, {"action": "appointment.create"})
        self.assertEqual([e.action for e in response.context["page"]], ["appointment.create"])
        response = self.client.get(URL, {"action": "appointment.*"})
        self.assertEqual({e.action for e in response.context["page"]}, {"appointment.create", "appointment.cancel"})
        self.assertContains(response, "Запись №1")

    def test_filter_by_user(self):
        audit.log(self.alice, "auth.login", self.alice)
        audit.log(self.bob, "auth.login", self.bob)
        audit.log(None, "auth.login_failed", "bob@clinic.test")
        for query in ("bob@clinic", "Борисов", "+7 (900) 555-00-02"):
            with self.subTest(query=query):
                response = self.client.get(URL, {"q": query})
                events = list(response.context["page"])
                self.assertTrue(events)
                for event in events:
                    self.assertTrue(event.user == self.bob or event.object == "bob@clinic.test")
                self.assertNotIn(self.alice, [e.user for e in events])

    def test_filter_by_date_range(self):
        old = audit.log(self.alice, "auth.login", self.alice)
        AuditEvent.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=10))
        recent = audit.log(self.bob, "auth.login", self.bob)
        today = timezone.localdate()
        response = self.client.get(URL, {"date_from": (today - timedelta(days=1)).isoformat()})
        self.assertEqual(list(response.context["page"]), [recent])
        response = self.client.get(URL, {"date_to": (today - timedelta(days=5)).isoformat()})
        self.assertEqual([e.pk for e in response.context["page"]], [old.pk])

    def test_invalid_date_range_reported(self):
        today = timezone.localdate()
        response = self.client.get(URL, {"date_from": today.isoformat(), "date_to": (today - timedelta(days=3)).isoformat()})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Дата окончания периода раньше даты начала")

    def test_pagination_50_per_page_keeps_filters(self):
        AuditEvent.objects.bulk_create([AuditEvent(user=self.alice, action="auth.login") for _ in range(120)])
        response = self.client.get(URL, {"action": "auth.login"})
        page = response.context["page"]
        self.assertEqual(len(page.object_list), 50)
        self.assertEqual(page.paginator.num_pages, 3)
        self.assertContains(response, "?action=auth.login&amp;page=2")
        response = self.client.get(URL, {"action": "auth.login", "page": 3})
        self.assertEqual(len(response.context["page"].object_list), 20)
        # Номер страницы вне диапазона — последняя страница
        response = self.client.get(URL, {"page": 999})
        self.assertEqual(response.status_code, 200)

    def test_newest_first(self):
        first = audit.log(self.alice, "auth.login", self.alice)
        second = audit.log(self.alice, "auth.logout", self.alice)
        response = self.client.get(URL)
        self.assertEqual([e.pk for e in response.context["page"]][:2], [second.pk, first.pk])


class ScheduleEventsTests(TestCase):
    """События расписания показываются русскими названиями и находятся фильтром «Расписание»."""

    def setUp(self):
        self.admin = make_user("admin@clinic.test", User.Role.ADMIN, "Админова")
        user = make_user("doctor@clinic.test", User.Role.DOCTOR, "Врачов")
        doctor = Doctor.objects.create(user=user, specialty=Specialty.objects.create(name="Терапевт"))
        # Все действия модуля «Расписание», которые пишут события в журнал
        monday = schedule.week_start(schedule.today()) + timedelta(days=7)
        schedule.set_working_hours(doctor, monday, time(9, 0), time(10, 0), actor=user)
        schedule.close_day(doctor, monday, actor=user)
        schedule.apply_week_template(doctor, monday, {monday}, time(9, 0), time(10, 0), actor=user)
        slot = Slot.objects.filter(doctor=doctor, is_open=True).first()
        schedule.set_slot_open(slot, False, actor=user)
        schedule.set_slot_open(slot, True, actor=user)
        schedule.save_week_cells(doctor, monday, set(), actor=user)
        self.doctor, self.monday = doctor, monday
        self.client.force_login(self.admin)

    def test_every_schedule_event_has_label(self):
        codes = set(AuditEvent.objects.values_list("action", flat=True))
        self.assertEqual(codes, {code for code in ACTION_LABELS if code.startswith("schedule.")})

    def test_group_filter_finds_schedule_events(self):
        audit.log(self.admin, "auth.login", self.admin)
        response = self.client.get(URL, {"action": "schedule.*"})
        self.assertEqual(len(response.context["page"].object_list), 6)
        self.assertContains(response, "Расписание: все события")
        self.assertContains(response, "Расписание сохранено")
        self.assertContains(response, f"Врач №{self.doctor.pk} ({self.monday:%d.%m.%Y}: открыто 0, закрыто 2)")


class JournalDesignTests(TestCase):
    """Оформление по правилам шаблона сайта s3: заголовок, фильтры в карточке, таблица, метки, страницы."""

    def setUp(self):
        self.admin = make_user("admin@clinic.test", User.Role.ADMIN, "Админова")
        self.client.force_login(self.admin)

    def test_layout(self):
        from core.tests.design_support import parse_html

        AuditEvent.objects.bulk_create([AuditEvent(user=self.admin, action="auth.login") for _ in range(60)])
        audit.log(None, "auth.login_failed", "x@clinic.test")
        doc = parse_html(self.client.get(URL).content)
        self.assertEqual([h.text() for h in doc.find_all("h1")], ["Журнал событий"])
        self.assertLessEqual(len(doc.find_all(cls="btn--accent")), 1)
        form = doc.find("form", cls="filter-card")
        self.assertTrue(form is not None and form.has_class("card"))
        self.assertIsNotNone(form.find(cls="field--search"))
        self.assertIsNotNone(doc.find("table", cls="table"))
        self.assertIsNotNone(doc.find("span", cls="badge badge--red"))  # неудачный вход — красная метка
        self.assertIsNotNone(doc.find("span", cls="badge badge--blue"))
        nav = doc.find("nav", cls="pagination")
        self.assertIsNotNone(nav.find("span", aria_current="page"))
        self.assertIsNotNone(nav.find("a", rel="next"))

    def test_action_colors(self):
        from audit.labels import action_color

        self.assertEqual(action_color("auth.login_failed"), "red")
        self.assertEqual(action_color("payment.unknown"), "red")
        self.assertEqual(action_color("appointment.cancel"), "orange")
        self.assertEqual(action_color("payment.mark_paid"), "green")
        self.assertEqual(action_color("auth.login"), "blue")
        self.assertEqual(action_color("custom.event"), "blue")
