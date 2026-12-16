"""
Страницы системы соответствуют макетам ЛР №3 (p02–p14 в «Лабораторная работа 3 макеты.svg»).

Ожидания берутся из самого SVG: пункты меню и активный пункт шапки, блок пользователя,
надписи на янтарной кнопке главного действия, наличие боковой колонки, тексты подвала.
Тексты интерфейса, перечисленные в спецификации страницы, сначала проверяются на наличие
в макете (чтобы тест не разошёлся с макетом), затем — на отрисованной странице.
"""
import re
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse

from appointments.models import Appointment
from appointments.tests.factories import make_slot, make_user
from catalog.models import Doctor, Service, Specialty
from schedule.services import today
from support.models import Ticket

from .design_support import (
    mockup_accent_buttons,
    mockup_header_nav,
    mockup_texts,
    mockup_user_block,
    parse_html,
    svg_rects,
)

# Пункты меню, которых нет на макетах, но которые оставлены по решению заказчика
EXTRA_NAV = {"client": ["Документация"], "doctor": ["Документация"], "admin": ["Журнал", "Документация"], None: ["Документация"]}

FOOTER_TEXTS = ("Клиника «МедЛайн» · г. Ростов-на-Дону, ул. Примерная, 1", "+7 (863) 000-00-00 · info@medline.example")

TEXT_INPUTS = {"text", "email", "password", "tel", "date", "time", "number", "search", None}


def norm(text):
    return " ".join(text.replace(" ", " ").replace(" ", " ").split())


class DesignDataMixin:
    """Данные как на макетах: клиент Иванов П. С., врач Смирнова А. В., администратор Петрова Е. А."""

    @classmethod
    def setUpTestData(cls):
        cls.client_user = make_user("client", last_name="Иванов", first_name="Пётр", middle_name="Сергеевич")
        cls.admin_user = make_user("admin", last_name="Петрова", first_name="Елена", middle_name="Александровна")
        doctor_user = make_user("doctor", last_name="Смирнова", first_name="Анна", middle_name="Викторовна")
        spec = Specialty.objects.create(name="Терапевт")
        cls.service = Service.objects.create(name="Первичный приём", price=2000, duration_min=30)
        cls.doctor = Doctor.objects.create(user=doctor_user, specialty=spec, experience_years=12)
        cls.doctor.services.add(cls.service)
        cls.doctor_user = doctor_user
        day = today() + timedelta(days=1)
        for hhmm in ("09:00", "09:30", "10:00", "10:30", "11:30"):
            make_slot(cls.doctor, day, hhmm)
        cls.appointment = Appointment.objects.create(
            client=cls.client_user, slot=make_slot(cls.doctor, day, "11:00"), service=cls.service,
            status=Appointment.Status.CHANGED, price=cls.service.price,
            comment="Жалобы на головную боль, нужна справка для работы.",
        )
        cls.ticket = Ticket.objects.create(
            client=cls.client_user, topic=Ticket.Topic.APPOINTMENT,
            message="Здравствуйте! Хочу перенести запись на более раннее время.",
        )


class PageConformanceTests(DesignDataMixin, TestCase):
    def render(self, url, user=None):
        if user is not None:
            self.client.force_login(user)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200, url)
        return parse_html(response.content)

    def check_page(self, prefix, url, user, h1, texts=(), dynamic=()):
        """texts — надписи макета; dynamic — надписи с данными (счётчики, номера), которых нет в макете дословно."""
        doc = self.render(url, user)
        role = user.role if user else None
        page_text = norm(doc.text())
        mockup_corpus = norm(" ".join(mockup_texts(prefix)))

        # --- Шапка: белая, логотип, меню и активный пункт как на макете ---
        header = doc.find("header", cls="header")
        self.assertIsNotNone(header, "нет шапки")
        self.assertIsNotNone(header.find("a", cls="logo"))
        self.assertIsNotNone(header.find("span", cls="logo__mark"))
        nav_items, nav_active = mockup_header_nav(prefix)
        nav = header.find("nav", cls="nav")
        links = [norm(a.text()) for a in nav.find_all("a")]
        self.assertEqual(links, nav_items + EXTRA_NAV[role], f"{prefix}: меню")
        current = [norm(a.text()) for a in nav.find_all("a") if a.attrs.get("aria-current") == "page"]
        self.assertEqual(current, [nav_active] if nav_active else [], f"{prefix}: активный пункт")

        # --- Блок пользователя: инициалы, имя, роль, «Выйти» / «Войти», «Регистрация» ---
        user_block = header.find("div", cls="header__user")
        expected = mockup_user_block(prefix)
        if user:
            initials, name, role_label, logout = expected
            self.assertEqual(norm(user_block.find(cls="avatar").text()), initials)
            self.assertEqual(norm(user_block.find(cls="header__name").text()), name)
            self.assertEqual(norm(user_block.find(cls="header__role").text()), role_label)
            self.assertEqual(norm(user_block.find("button").text()), logout)
            self.assertTrue(user_block.find("button").has_class("btn", "btn--outline"))
        else:
            login, register = (a for a in user_block.find_all("a"))
            self.assertEqual([norm(login.text()), norm(register.text())], expected)
            self.assertTrue(login.has_class("btn--outline"))
            self.assertFalse(register.has_class("btn--accent"), "в шапке нет акцентных кнопок")

        # --- Подвал: контакты клиники ---
        footer_text = norm(doc.find("footer", cls="footer").text())
        for text in FOOTER_TEXTS:
            self.assertIn(text, mockup_corpus)
            self.assertIn(text, footer_text)

        # --- Заголовок страницы ---
        h1_nodes = doc.find_all("h1")
        self.assertEqual(len(h1_nodes), 1, f"{prefix}: один заголовок H1")
        self.assertRegex(norm(h1_nodes[0].text()), h1)
        self.assertTrue(h1_nodes[0].has_class("page-title") or h1_nodes[0].has_class("card__title"))

        # --- Тексты интерфейса из макета ---
        for text in texts:
            self.assertIn(norm(text), mockup_corpus, f"{prefix}: «{text}» нет в макете")
            self.assertIn(norm(text), page_text, f"{prefix}: «{text}» нет на странице")
        for text in dynamic:
            self.assertIn(norm(text), page_text, f"{prefix}: «{text}» нет на странице")

        # --- Одна янтарная кнопка главного действия (лист s3) ---
        accents = doc.find_all(cls="btn--accent")
        mock_accents = mockup_accent_buttons(prefix)
        self.assertEqual(len(accents), len(mock_accents), f"{prefix}: кнопки главного действия")
        for node, label in zip(accents, mock_accents):
            first_word = norm(label).lstrip("+ ").split()[0]
            self.assertIn(first_word, norm(node.text()), f"{prefix}: надпись главной кнопки")

        # --- Боковая колонка 345 px, если она есть на макете ---
        has_sidebar = any(
            r.get("x") == "629" and r.get("stroke") == "#E3E9EB" for r in svg_rects(prefix)
        )
        if has_sidebar:
            self.assertIsNotNone(doc.find(cls="grid-2"), f"{prefix}: колонки 555/345")

        # --- Все поля ввода — контурные поля дизайн-системы с подписью ---
        labels_for = {n.attrs.get("for") for n in doc.find_all("label")}
        controls = [
            n for n in doc.iter()
            if (n.tag == "input" and n.attrs.get("type") in TEXT_INPUTS) or n.tag in ("select", "textarea")
        ]
        for control in controls:
            if header in control.ancestors():
                continue
            name = control.attrs.get("name") or control.attrs.get("id")
            self.assertTrue(
                any(a.has_class("field") for a in control.ancestors()),
                f"{prefix}: поле {name} вне .field",
            )
            self.assertTrue(
                control.attrs.get("id") in labels_for or control.attrs.get("aria-label"),
                f"{prefix}: у поля {name} нет подписи",
            )
        return doc

    # --- Гость ---

    def test_p02_registration(self):
        doc = self.check_page("p02", reverse("accounts:register"), None, r"^Регистрация$", [
            "Создайте аккаунт, чтобы записываться на приём онлайн",
            "Фамилия", "Имя", "Отчество", "Телефон", "E-mail", "Пароль", "Повтор пароля",
            "Согласен на обработку персональных данных", "Уже есть аккаунт?",
            "Зачем нужна регистрация", "Запись к врачу онлайн", "История записей и оплат", "Обращения в поддержку",
        ])
        self.assertIsNotNone(doc.find(cls="check-list"))

    def test_p03_login(self):
        doc = self.check_page("p03", reverse("accounts:login"), None, r"^Вход в личный кабинет$", [
            "E-mail или телефон", "Пароль", "Запомнить меня", "Забыли пароль?", "Нет аккаунта?",
            "Зарегистрироваться",
        ])
        self.assertIsNotNone(doc.find(cls="card--narrow"), "вход — одна карточка по центру")

    def test_p03_login_error_banner(self):
        response = self.client.post(reverse("accounts:login"), {"login": "nobody@clinic.test", "password": "Wrong1234"})
        doc = parse_html(response.content)
        alert = doc.find(cls="alert--error")
        self.assertIsNotNone(alert)
        self.assertIn("Неверный логин или пароль", mockup_texts("p03"))
        self.assertIn("Неверный логин или пароль", norm(alert.text()))
        self.assertTrue(doc.find_all(cls="field--invalid"), "поля подсвечены красным")

    def test_p04_doctors(self):
        doc = self.check_page("p04", reverse("catalog:doctors"), None, r"^Врачи$", [
            "Выберите специалиста и удобное время приёма", "Поиск по ФИО", "Специальность",
            "Все специальности", "Найти", "Сбросить", "Смирнова А. В.", "Терапевт · стаж 12 лет",
            "Ближайшее время", "Расписание",
        ])
        self.assertIsNotNone(doc.find(cls="grid-cards"))
        self.assertIsNotNone(doc.find(cls="filter-card"))
        card = doc.find("article", cls="doctor-card")
        self.assertIsNotNone(card.find(cls="avatar"))
        self.assertTrue(card.find_all(cls="chip") or card.find_all(cls="tag"))
        self.assertTrue(card.find("a", cls="btn--outline"))

    def test_p06_doctor_schedule(self):
        doc = self.check_page(
            "p06", reverse("schedule:doctor_schedule", args=[self.doctor.pk]), None, r"^Смирнова Анна Викторовна$",
            ["К списку врачей", "Терапевт · стаж 12 лет", "Свободно", "Занято", "Выбрано", "Ваша запись", "Врач",
             "Дата", "Время", "Услуга", "Стоимость", "Записаться", "Для записи необходимо войти в аккаунт"],
        )
        self.assertIsNotNone(doc.find(cls="day-tabs"))
        self.assertEqual(len(doc.find_all(cls="day-tab")), 7)
        self.assertTrue(doc.find_all(cls="slot"))
        self.assertIsNotNone(doc.find(cls="summary"))

    # --- Клиент ---

    def test_p07_edit_appointment(self):
        doc = self.check_page(
            "p07", reverse("appointments:edit", args=[self.appointment.pk]), self.client_user,
            rf"^Редактирование записи №{self.appointment.pk}$",
            ["Измените данные и сохраните запись", "Врач", "Услуга", "Дата", "Время", "Телефон", "Комментарий",
             "Отмена", "Удалить запись", "Сводка записи", "Дата и время", "Стоимость", "Статус записи",
             "Оплата", "Изменена", "Не оплачена"],
        )
        self.assertIsNotNone(doc.find(cls="btn--danger"))
        self.assertIsNotNone(doc.find(cls="summary"))

    def test_p07_new_appointment_title(self):
        self.client.force_login(self.client_user)
        doc = parse_html(self.client.get(reverse("appointments:new")).content)
        self.assertEqual(norm(doc.find("h1").text()), "Запись на приём")  # название узла на карте p00
        self.assertIn("Запись на приём", mockup_texts("p00"))

    def test_p08_my_appointments(self):
        doc = self.check_page("p08", reverse("appointments:my"), self.client_user, r"^Мои записи$", [
            "Новая запись", "Предстоящие", "Прошедшие", "Отменённые", "Дата и время", "Врач", "Услуга",
            "Статус", "Оплата", "Действия", "Смирнова А. В.", "Терапевт", "Первичный приём", "Изменена",
            "Не оплачена", "Оплатить",
        ], dynamic=["Предстоящие (1)"])
        self.assertIsNotNone(doc.find(cls="tabs"))
        self.assertIsNotNone(doc.find("table", cls="table"))
        self.assertTrue(doc.find_all(cls="btn--icon-edit"))
        self.assertTrue(doc.find_all(cls="btn--icon-delete"))

    def test_p08_delete_shows_snackbar(self):
        self.client.force_login(self.client_user)
        response = self.client.post(reverse("appointments:delete", args=[self.appointment.pk]), follow=True)
        doc = parse_html(response.content)
        snackbar = doc.find(cls="snackbar")
        self.assertIsNotNone(snackbar)
        self.assertIn("Запись удалена", norm(snackbar.text()))
        self.assertIn("ОТМЕНИТЬ", mockup_texts("p08"))
        self.assertEqual(norm(snackbar.find("button", cls="btn--text").text()).upper(), "ОТМЕНИТЬ")

    def test_p09_payment(self):
        doc = self.check_page(
            "p09", reverse("payments:pay", args=[self.appointment.pk]), self.client_user,
            rf"^Оплата записи №{self.appointment.pk}$",
            ["Услуга", "Приём", "Способ оплаты", "Банковская карта", "СБП", "Номер карты", "Срок действия", "CVC",
             "Держатель карты", "Данные карты передаются платёжному шлюзу и не сохраняются",
             "Вернуться к моим записям", "Ваша запись", "Статус оплаты", "Не оплачена", "К оплате", "2 000 ₽"],
        )
        self.assertIsNotNone(doc.find(cls="segmented"))
        self.assertIsNotNone(doc.find(cls="big-sum"))

    def test_p10_client_support(self):
        doc = self.check_page("p10", reverse("support:client"), self.client_user, r"^Поддержка$", [
            "Опишите вопрос — администратор ответит в течение рабочего дня", "Тема обращения", "Сообщение",
            "Мои обращения", "Вопрос по записи", "Открыто",
        ])
        self.assertTrue(doc.find_all(cls="badge--blue"))

    # --- Врач ---

    def test_p11_doctor_schedule(self):
        doc = self.check_page("p11", reverse("schedule:my_schedule"), self.doctor_user, r"^Моё расписание$", [
            "Нажмите на ячейку, чтобы открыть или закрыть время приёма", "Свободно", "Занято записью", "Закрыто",
            "Шаблон недели", "Рабочие дни", "Время с", "Время по", "Длительность приёма", "Применить к неделе",
            "Иванов П.",
        ])
        self.assertTrue(doc.find_all(cls="cell--free"))
        self.assertTrue(doc.find_all(cls="cell--busy"))

    def test_p12_doctor_appointments(self):
        day = self.appointment.slot.start_at.date().isoformat()
        doc = self.check_page(
            "p12", reverse("appointments:doctor_list") + f"?date={day}", self.doctor_user, r"^Записи пациентов$",
            ["Дата", "Статус", "Все статусы", "Пациент", "Показать", "Время", "Услуга", "Действия", "Изменить",
             "Отменить", "Показано", "Иванов Пётр", "Изменена"],
            dynamic=["Показано 1 из 1"],
        )
        self.assertIsNotNone(doc.find(cls="filter-card"))
        self.assertIsNotNone(doc.find("table", cls="table"))

    # --- Администратор ---

    def test_p13_admin_appointments(self):
        doc = self.check_page("p13", reverse("appointments:admin_list"), self.admin_user, r"^Записи и оплаты$", [
            "Добавить запись", "Пациент", "Врач", "Все врачи", "Статус записи", "Оплата", "Найти", "№",
            "Дата и время", "Услуга", "Статус", "Сумма", "Иванов П. С.", "Смирнова А. В.", "Не оплачена", "2 000 ₽",
        ])
        self.assertIsNotNone(doc.find(cls="filter-card"))
        self.assertTrue(doc.find_all(cls="btn--icon-edit"))

    def test_p14_admin_support(self):
        doc = self.check_page(
            "p14", reverse("support:admin") + f"?ticket={self.ticket.pk}", self.admin_user, r"^Обращения клиентов$",
            ["Новые", "В работе", "Закрытые", "Обращение №", "Иванов П. С.", "Вопрос по записи",
             "Ответ клиенту", "Статус обращения", "Закрыть обращение"],
            dynamic=["Новые (1)", f"Обращение №{self.ticket.pk}"],
        )
        self.assertIsNotNone(doc.find(cls="tabs"))
        self.assertTrue(doc.find_all(cls="list-item"))


class NavigationMapTests(DesignDataMixin, TestCase):
    """Условия переходов карты навигации (лист p00)."""

    def test_conditions_are_in_mockup(self):
        texts = " ".join(mockup_texts("p00"))
        self.assertIn("после регистрации открывается форма входа", texts)

    def test_1_registration_opens_login(self):
        response = self.client.post(reverse("accounts:register"), {
            "last_name": "Сидоров", "first_name": "Олег", "middle_name": "", "phone": "+7 (900) 765-43-21",
            "email": "sidorov@clinic.test", "password": "Kz8vQp2mLw", "password2": "Kz8vQp2mLw",
            "consent_pd": "on",
        })
        self.assertRedirects(response, reverse("accounts:login"))

    def test_2_login_opens_role_section(self):
        for user, target in (
            (self.client_user, "appointments:my"),
            (self.doctor_user, "schedule:my_schedule"),
            (self.admin_user, "appointments:admin_list"),
        ):
            with self.subTest(role=user.role):
                self.client.logout()
                response = self.client.post(reverse("accounts:login"), {"login": user.email, "password": "Passw0rd1"})
                self.assertRedirects(response, reverse(target), fetch_redirect_response=False)

    def test_3_guest_book_goes_to_login(self):
        slot = self.doctor.slots.filter(is_open=True, appointments__isnull=True).first()
        response = self.client.post(
            reverse("schedule:doctor_schedule", args=[self.doctor.pk]),
            {"slot": slot.pk, "service": self.service.pk},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith(reverse("accounts:login")))

    def test_4_my_appointments_link_to_booking_form(self):
        self.client.force_login(self.client_user)
        doc = parse_html(self.client.get(reverse("appointments:my")).content)
        hrefs = {a.attrs.get("href"): norm(a.text()) for a in doc.find_all("a")}
        self.assertIn("Новая запись", hrefs.get(reverse("appointments:new"), ""))
        self.assertIn(reverse("appointments:edit", args=[self.appointment.pk]), hrefs)

    def test_5_pay_only_for_unpaid(self):
        self.client.force_login(self.client_user)
        url = reverse("payments:pay", args=[self.appointment.pk])
        self.assertIn(url.encode(), self.client.get(reverse("appointments:my")).content)
        Appointment.objects.filter(pk=self.appointment.pk).update(status=Appointment.Status.CANCELLED)
        doc = parse_html(self.client.get(reverse("appointments:my") + "?tab=cancelled").content)
        self.assertNotIn(url, {a.attrs.get("href") for a in doc.find_all("a")})

    def test_6_role_sections_need_role(self):
        doctor_urls = [reverse("schedule:my_schedule"), reverse("appointments:doctor_list")]
        admin_urls = [reverse("appointments:admin_list"), reverse("support:admin"), reverse("audit:journal")]
        client_urls = [reverse("appointments:my"), reverse("support:client")]
        for user, forbidden in (
            (self.client_user, doctor_urls + admin_urls),
            (self.doctor_user, admin_urls + client_urls),
            (self.admin_user, doctor_urls + client_urls),
        ):
            self.client.force_login(user)
            for url in forbidden:
                with self.subTest(role=user.role, url=url):
                    self.assertIn(self.client.get(url).status_code, (302, 403))

    def test_7_support_client_writes_admin_answers(self):
        self.client.force_login(self.client_user)
        self.client.post(reverse("support:client"), {"topic": "payment", "message": "Списали деньги, статус прежний."})
        ticket = Ticket.objects.get(topic="payment")
        self.client.force_login(self.admin_user)
        doc = parse_html(self.client.get(reverse("support:admin")).content)
        self.assertIn("Списали деньги", norm(doc.text()))
        self.assertIsNotNone(ticket.pk)


class WholeSiteShellTests(DesignDataMixin, TestCase):
    """Каждая страница сайта (в том числе без макета) построена на общем шаблоне дизайн-системы."""

    # Адреса только для POST/JSON/файлов — у них нет страницы
    NON_PAGES = {
        "accounts:logout", "appointments:delete", "appointments:restore", "appointments:options",
        "appointments:doctor_cancel", "payments:admin_mark_paid", "payments:admin_refund", "payments:admin_resolve",
        "payments:admin_appointment_cancel", "payments:admin_appointment_restore", "support:client_close",
        "support:admin_answer", "support:admin_status", "docs_site:download",
    }

    def pages(self):
        from docs_site.reports import REPORTS

        a = self.appointment.pk
        slug = REPORTS[0].slug if REPORTS else None
        pages = [
            (None, "catalog:doctors", []), (None, "accounts:register", []), (None, "accounts:login", []),
            (None, "schedule:doctor_schedule", [self.doctor.pk]), (None, "docs_site:index", []),
            (self.client_user, "appointments:my", []), (self.client_user, "appointments:new", []),
            (self.client_user, "appointments:edit", [a]), (self.client_user, "payments:pay", [a]),
            (self.client_user, "support:client", []),
            (self.doctor_user, "schedule:my_schedule", []), (self.doctor_user, "appointments:doctor_list", []),
            (self.doctor_user, "appointments:doctor_edit", [a]),
            (self.admin_user, "appointments:admin_list", []), (self.admin_user, "payments:admin_appointment_new", []),
            (self.admin_user, "payments:admin_appointment_edit", [a]), (self.admin_user, "support:admin", []),
            (self.admin_user, "audit:journal", []),
        ]
        if slug:
            pages.append((None, "docs_site:report", [slug]))
        for name in ("accounts:password_reset", "accounts:password_reset_done", "accounts:password_reset_complete"):
            pages.append((None, name, []))
        return pages

    def test_every_page_uses_design_shell(self):
        for user, name, args in self.pages():
            with self.subTest(page=name):
                self.client.logout()
                if user:
                    self.client.force_login(user)
                response = self.client.get(reverse(name, args=args))
                self.assertEqual(response.status_code, 200)
                doc = parse_html(response.content)
                self.assertIsNotNone(doc.find("header", cls="header"))
                self.assertIsNotNone(doc.find("footer", cls="footer"))
                self.assertIsNotNone(doc.find("main", id="content"))
                self.assertEqual(len(doc.find_all("h1")), 1)
                self.assertLessEqual(len(doc.find_all(cls="btn--accent")), 1, "не больше одного главного действия")
                footer = norm(doc.find("footer").text())
                self.assertIn(FOOTER_TEXTS[0], footer)

    def test_error_pages_use_design_shell(self):
        response = self.client.get("/no-such-page/")
        self.assertEqual(response.status_code, 404)
        doc = parse_html(response.content)
        self.assertIsNotNone(doc.find("header", cls="header"))
        self.assertIsNotNone(doc.find(cls="card"))

    def test_all_named_pages_are_covered(self):
        """Новая страница должна попасть в список проверок выше (или в NON_PAGES)."""
        from django.urls import get_resolver

        names = set()

        def walk(resolver, ns=""):
            for p in resolver.url_patterns:
                if hasattr(p, "url_patterns"):
                    walk(p, f"{ns}{p.namespace}:" if p.namespace else ns)
                elif p.name:
                    names.add(ns + p.name)

        walk(get_resolver())
        names = {n for n in names if not n.startswith("admin:")}
        covered = {name for _, name, _ in self.pages()} | self.NON_PAGES
        covered |= {"accounts:password_reset_confirm"}  # проверяется в accounts/tests (нужен токен)
        self.assertEqual(sorted(names - covered), [])
