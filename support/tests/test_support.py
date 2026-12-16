"""
Поддержка: операция 7 (клиент) и операция 11 (администратор) руководства пользователя,
ЛР №3 табл. 1.8 и 1.12, ФТ-6, ФТ-8, ФТ-10.
"""
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from audit.models import AuditEvent
from support.models import Ticket

MESSAGE = "Не могу найти свою запись к терапевту на завтра."


def make_user(email, role, last_name="Тестов", phone=None):
    return User.objects.create_user(
        email, "Pass12345", last_name=last_name, first_name="Тест", role=role, phone=phone, consent_pd=True
    )


class SupportTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = make_user("alice@clinic.test", User.Role.CLIENT, "Алексеева", "+79005550001")
        cls.bob = make_user("bob@clinic.test", User.Role.CLIENT, "Борисов", "+79005550002")
        cls.doctor = make_user("doc@clinic.test", User.Role.DOCTOR, "Докторов")
        cls.admin = make_user("admin@clinic.test", User.Role.ADMIN, "Админова")


class ClientSupportTests(SupportTestCase):
    url = reverse("support:client")

    def test_guest_redirected_to_login(self):
        response = self.client.get(self.url)
        self.assertRedirects(response, f"{reverse('accounts:login')}?next={self.url}", fetch_redirect_response=False)

    def test_other_roles_forbidden(self):
        for user in (self.doctor, self.admin):
            with self.subTest(role=user.role):
                self.client.force_login(user)
                self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_page_renders_form(self):
        self.client.force_login(self.alice)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Опишите вопрос — администратор ответит в течение рабочего дня")
        self.assertContains(response, "Тема обращения")
        self.assertContains(response, "Мои обращения")
        self.assertContains(response, "btn--accent", count=1)
        for topic in ("Вопрос по записи", "Оплата", "Технический вопрос", "Другое"):
            self.assertContains(response, topic)
        self.assertContains(response, "data-guard")
        self.assertContains(response, 'maxlength="1000"')
        self.assertContains(response, "data-counter")
        self.assertContains(response, "Отправить")
        self.assertContains(response, "Обращений пока нет")

    def test_create_ticket(self):
        self.client.force_login(self.alice)
        response = self.client.post(self.url, {"topic": "appointment", "message": MESSAGE}, REMOTE_ADDR="10.1.1.1")
        self.assertRedirects(response, self.url)
        ticket = Ticket.objects.get()
        self.assertEqual(ticket.client, self.alice)
        self.assertEqual(ticket.topic, Ticket.Topic.APPOINTMENT)
        self.assertEqual(ticket.status, Ticket.Status.OPEN)
        self.assertEqual(ticket.message, MESSAGE)
        event = AuditEvent.objects.get(action="ticket.create")
        self.assertEqual(event.user, self.alice)
        self.assertEqual(event.object, f"Ticket#{ticket.pk}")
        self.assertEqual(event.ip, "10.1.1.1")
        # Обращение появилось в списке «Мои обращения» со статусом «Открыто»
        response = self.client.get(self.url)
        self.assertContains(response, f'id="ticket-{ticket.pk}"')
        self.assertContains(response, "Вопрос по записи")
        self.assertContains(response, timezone.localtime(ticket.created_at).strftime("%d.%m.%Y"))
        self.assertContains(response, '<span class="badge badge--blue">Открыто</span>', html=True)
        self.assertNotContains(response, "Обращений пока нет")

    def test_message_boundaries(self):
        self.client.force_login(self.alice)
        cases = [("1" * 9, False), ("1" * 10, True), ("1" * 1000, True), ("1" * 1001, False), ("   " + "a" * 9 + "  ", False)]
        for message, ok in cases:
            with self.subTest(length=len(message), ok=ok):
                before = Ticket.objects.count()
                response = self.client.post(self.url, {"topic": "other", "message": message})
                if ok:
                    self.assertEqual(response.status_code, 302)
                    self.assertEqual(Ticket.objects.count(), before + 1)
                else:
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(Ticket.objects.count(), before)
                    self.assertIn("message", response.context["form"].errors)

    def test_nine_chars_rejected_with_message(self):
        self.client.force_login(self.alice)
        response = self.client.post(self.url, {"topic": "payment", "message": "123456789"})
        self.assertContains(response, "не менее 10 символов")
        self.assertFalse(Ticket.objects.exists())

    def test_topic_required_and_validated(self):
        self.client.force_login(self.alice)
        for topic in ("", "hack"):
            with self.subTest(topic=topic):
                response = self.client.post(self.url, {"topic": topic, "message": MESSAGE})
                self.assertIn("topic", response.context["form"].errors)
        self.assertFalse(Ticket.objects.exists())

    def test_only_own_tickets_listed_newest_first(self):
        old = Ticket.objects.create(client=self.alice, topic="payment", message="Первое обращение Алисы")
        new = Ticket.objects.create(client=self.alice, topic="other", message="Второе обращение Алисы")
        Ticket.objects.create(client=self.bob, topic="technical", message="Секретное обращение Боба")
        self.client.force_login(self.alice)
        response = self.client.get(self.url)
        self.assertEqual([t.pk for t in response.context["tickets"]], [new.pk, old.pk])
        self.assertNotContains(response, "Секретное обращение Боба")

    def test_client_sees_in_progress_as_open(self):
        Ticket.objects.create(client=self.alice, topic="other", message=MESSAGE, status=Ticket.Status.IN_PROGRESS)
        self.client.force_login(self.alice)
        response = self.client.get(self.url)
        self.assertContains(response, "Открыто")
        self.assertNotContains(response, "В работе")

    def test_client_closes_own_ticket(self):
        ticket = Ticket.objects.create(client=self.alice, topic="other", message=MESSAGE)
        self.client.force_login(self.alice)
        response = self.client.post(reverse("support:client_close", args=[ticket.pk]))
        self.assertRedirects(response, self.url)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, Ticket.Status.CLOSED)
        self.assertTrue(AuditEvent.objects.filter(action="ticket.close", user=self.alice).exists())
        self.assertContains(self.client.get(self.url), "Закрыто")

    def test_client_cannot_close_others_ticket(self):
        ticket = Ticket.objects.create(client=self.bob, topic="other", message=MESSAGE)
        self.client.force_login(self.alice)
        response = self.client.post(reverse("support:client_close", args=[ticket.pk]))
        self.assertEqual(response.status_code, 404)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, Ticket.Status.OPEN)

    def test_close_requires_post(self):
        ticket = Ticket.objects.create(client=self.alice, topic="other", message=MESSAGE)
        self.client.force_login(self.alice)
        self.assertEqual(self.client.get(reverse("support:client_close", args=[ticket.pk])).status_code, 405)

    def test_message_is_escaped(self):
        self.client.force_login(self.alice)
        self.client.post(self.url, {"topic": "other", "message": "<script>alert('x')</script>"})
        ticket = Ticket.objects.get()
        self.client.force_login(self.admin)
        response = self.client.get(reverse("support:admin"), {"ticket": ticket.pk})
        self.assertNotContains(response, "<script>alert('x')</script>")
        self.assertContains(response, "&lt;script&gt;")


class AdminSupportTests(SupportTestCase):
    url = reverse("support:admin")

    def setUp(self):
        self.ticket = Ticket.objects.create(client=self.alice, topic="payment", message=MESSAGE)

    def test_admin_only(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        for user in (self.alice, self.doctor):
            with self.subTest(role=user.role):
                self.client.force_login(user)
                self.assertEqual(self.client.get(self.url).status_code, 403)
                response = self.client.post(reverse("support:admin_answer", args=[self.ticket.pk]), {"answer": "x" * 20})
                self.assertEqual(response.status_code, 403)
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.answer, "")

    def test_list_shows_client_and_unread_dot(self):
        Ticket.objects.create(client=self.bob, topic="technical", message="Не открывается страница оплаты", status="closed")
        self.client.force_login(self.admin)
        response = self.client.get(self.url, {"status": "all"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Алексеева Т.")
        self.assertContains(response, "Борисов Т.")
        self.assertContains(response, 'class="unread-dot"', count=1)
        self.assertEqual(response.context["open_count"], 1)

    def test_tabs_with_counts_from_db(self):
        """Вкладки «Новые (N) | В работе (N) | Закрытые» со счётчиками из БД; по умолчанию — «Новые»."""
        Ticket.objects.create(client=self.bob, topic="other", message=MESSAGE)
        Ticket.objects.create(client=self.bob, topic="other", message=MESSAGE, status="in_progress")
        Ticket.objects.create(client=self.bob, topic="other", message=MESSAGE, status="closed")
        self.client.force_login(self.admin)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Обращения клиентов")
        self.assertContains(
            response, f'<a class="tab tab--active" href="{self.url}" aria-current="page">Новые (2)</a>', html=True
        )
        self.assertContains(response, f'<a class="tab" href="{self.url}?status=in_progress">В работе (1)</a>', html=True)
        self.assertContains(response, f'<a class="tab" href="{self.url}?status=closed">Закрытые</a>', html=True)
        self.assertNotContains(response, 'name="status" data-autosubmit')  # старый фильтр-список заменён вкладками
        self.assertEqual(len(response.context["tickets"]), 2)
        response = self.client.get(self.url, {"status": "in_progress"})
        self.assertContains(response, "tab tab--active", count=1)
        self.assertContains(response, 'aria-current="page">В работе (1)</a>')

    def test_filter_by_status(self):
        closed = Ticket.objects.create(client=self.bob, topic="technical", message="Закрытое обращение Боба", status="closed")
        self.client.force_login(self.admin)
        response = self.client.get(self.url, {"status": "closed"})
        self.assertEqual(list(response.context["tickets"]), [closed])
        response = self.client.get(self.url, {"status": "all"})
        self.assertEqual(len(response.context["tickets"]), 2)
        # Неизвестный статус — вкладка по умолчанию «Новые»
        response = self.client.get(self.url, {"status": "bogus"})
        self.assertEqual(list(response.context["tickets"]), [self.ticket])

    def test_list_item_structure(self):
        """Карточка в списке: аватар с инициалами, имя, тема, превью, время; выбранная — list-item--active."""
        self.client.force_login(self.admin)
        response = self.client.get(self.url, {"ticket": self.ticket.pk})
        self.assertContains(response, '<span class="avatar avatar--medium" aria-hidden="true">АТ</span>', html=True)
        self.assertContains(response, '<span class="ticket-item__topic">Оплата</span>', html=True)
        self.assertContains(response, f'<span class="ticket-item__preview">{MESSAGE}</span>', html=True)
        self.assertContains(response, "list-item--active", count=1)
        self.assertContains(response, f'href="{self.url}?ticket={self.ticket.pk}" aria-current="true"')
        time = timezone.localtime(self.ticket.created_at).strftime("%H:%M")
        self.assertContains(response, f">{time}</time>")

    def test_list_time_format(self):
        from datetime import datetime, timedelta

        from support.views import list_time

        tz = timezone.get_current_timezone()
        now = datetime(2026, 10, 21, 12, 0, tzinfo=tz)
        self.assertEqual(list_time(datetime(2026, 10, 21, 10, 42, tzinfo=tz), now), "10:42")
        self.assertEqual(list_time(now - timedelta(days=1), now), "вчера")
        self.assertEqual(list_time(datetime(2026, 10, 19, 9, 0, tzinfo=tz), now), "19.10")
        self.assertEqual(list_time(datetime(2025, 10, 19, 9, 0, tzinfo=tz), now), "19.10.2025")

    def test_empty_detail(self):
        self.client.force_login(self.admin)
        response = self.client.get(self.url)
        self.assertContains(response, "Выберите обращение в списке")
        self.assertNotContains(response, "btn--accent")

    def test_detail_shows_contacts(self):
        self.client.force_login(self.admin)
        response = self.client.get(self.url, {"ticket": self.ticket.pk})
        self.assertContains(response, f"Обращение №{self.ticket.pk}")
        self.assertContains(response, "Алексеева Т. · Оплата")
        self.assertContains(response, "+7 (900) 555-00-01")
        self.assertContains(response, "alice@clinic.test")
        self.assertContains(response, MESSAGE)
        self.assertContains(response, "Ответ клиенту")
        self.assertContains(response, "Статус обращения")
        self.assertContains(response, 'form="status-form" data-status-select')
        self.assertContains(response, "Отправить ответ")
        self.assertContains(response, "Закрыть обращение")
        self.assertContains(response, "btn--accent", count=1)
        # Порядок как на макете: ответ → статус → «Отправить ответ» → «Закрыть обращение»
        html = response.content.decode()
        order = [html.index(text) for text in ("Ответ клиенту", "Статус обращения", "Отправить ответ", "Закрыть обращение")]
        self.assertEqual(order, sorted(order))

    def test_closed_ticket_offers_reopen(self):
        self.ticket.status = Ticket.Status.CLOSED
        self.ticket.save(update_fields=["status"])
        self.client.force_login(self.admin)
        response = self.client.get(self.url, {"status": "closed", "ticket": self.ticket.pk})
        self.assertContains(response, "Открыть повторно")
        self.assertNotContains(response, "Закрыть обращение")
        self.assertContains(response, "Статус обращения")

    def test_take_into_work(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("support:admin_status", args=[self.ticket.pk]), {"status": "in_progress"})
        self.assertRedirects(response, f"{self.url}?ticket={self.ticket.pk}")
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.status, Ticket.Status.IN_PROGRESS)
        self.assertTrue(AuditEvent.objects.filter(action="ticket.take", user=self.admin).exists())

    def test_answer_visible_to_client(self):
        self.client.force_login(self.admin)
        answer = "Ваша запись перенесена на 10:30, проверьте раздел «Мои записи»."
        response = self.client.post(
            reverse("support:admin_answer", args=[self.ticket.pk]), {"answer": answer, "filter": "in_progress"}
        )
        self.assertRedirects(response, f"{self.url}?status=in_progress&ticket={self.ticket.pk}")
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.status, Ticket.Status.ANSWERED)
        self.assertEqual(self.ticket.answer, answer)
        self.assertEqual(self.ticket.answered_by, self.admin)
        self.assertIsNotNone(self.ticket.answered_at)
        self.assertTrue(AuditEvent.objects.filter(action="ticket.answer", user=self.admin).exists())

        self.client.force_login(self.alice)
        response = self.client.get(reverse("support:client"))
        self.assertContains(response, "Ответ администратора:")
        self.assertContains(response, "Ваша запись перенесена на 10:30")
        self.assertContains(response, '<span class="badge badge--green">Отвечено</span>', html=True)

    def test_answer_validation(self):
        self.client.force_login(self.admin)
        for text in ("", "коротко", "x" * 1001):
            with self.subTest(length=len(text)):
                response = self.client.post(reverse("support:admin_answer", args=[self.ticket.pk]), {"answer": text})
                self.assertEqual(response.status_code, 400)
                self.assertIn("answer", response.context["answer_form"].errors)
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.status, Ticket.Status.OPEN)
        self.assertFalse(AuditEvent.objects.filter(action="ticket.answer").exists())

    def test_close_and_reopen(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("support:admin_status", args=[self.ticket.pk]), {"status": "closed"})
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.status, Ticket.Status.CLOSED)
        self.client.post(reverse("support:admin_status", args=[self.ticket.pk]), {"status": "open"})
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.status, Ticket.Status.OPEN)
        actions = list(AuditEvent.objects.order_by("pk").values_list("action", flat=True))
        self.assertEqual(actions, ["ticket.close", "ticket.reopen"])

    def test_status_answered_cannot_be_set_manually(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("support:admin_status", args=[self.ticket.pk]), {"status": "answered"})
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.status, Ticket.Status.OPEN)
        self.assertFalse(AuditEvent.objects.exists())

    def test_unknown_ticket_404(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(self.url, {"ticket": 9999}).status_code, 404)
        self.assertEqual(self.client.post(reverse("support:admin_answer", args=[9999]), {"answer": "x" * 20}).status_code, 404)

    def test_answer_to_closed_ticket_refused(self):
        """Ответ на закрытое обращение не отправляется и не переводит его в «Отвечено»."""
        self.ticket.status = Ticket.Status.CLOSED
        self.ticket.save(update_fields=["status"])
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("support:admin_answer", args=[self.ticket.pk]), {"answer": "Ответ на закрытое обращение"},
            follow=True,
        )
        self.assertContains(response, "закрыто — ответ не отправлен")
        self.assertNotContains(response, "Отправить ответ")  # форма ответа скрыта у закрытого обращения
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.status, Ticket.Status.CLOSED)
        self.assertEqual(self.ticket.answer, "")
        self.assertIsNone(self.ticket.answered_by)
        self.assertFalse(AuditEvent.objects.filter(action="ticket.answer").exists())

    def test_answer_ticket_service_refuses_closed(self):
        from support import services

        self.ticket.status = Ticket.Status.CLOSED
        self.ticket.save(update_fields=["status"])
        with self.assertRaises(services.TicketError):
            services.answer_ticket(self.ticket, self.admin, "Ответ на закрытое обращение")

    def test_non_ascii_ticket_id_ignored(self):
        """«²» и арабско-индийские цифры проходили str.isdigit() и роняли int() (ошибка 500)."""
        self.client.force_login(self.admin)
        for value in ("²", "١٢", "1²", "-1", "9" * 30):
            with self.subTest(value=value):
                response = self.client.get(self.url, {"ticket": value})
                self.assertEqual(response.status_code, 200)
                self.assertIsNone(response.context["selected"])
