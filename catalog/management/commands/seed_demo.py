"""
Команда `seed_demo` — заполнение системы демонстрационными данными.

Создаёт справочники (специальности, услуги с ценами), врачей с учётными
записями, администратора клиники, системного администратора (панель Django),
демо-клиента, расписание врачей на горизонт записи (60 дней) и несколько
демонстрационных записей на приём.

Команда идемпотентна: повторный запуск не создаёт дубликатов.
Существующие объекты ищутся по естественным ключам (название, e-mail) и не
изменяются; расписание только продлевается на дни после последнего
существующего слота врача, поэтому правки врачей (закрытые и удалённые
слоты) сохраняются. Её можно безопасно выполнять при каждом старте
контейнера (переменная SEED_DEMO=1).

Пароль демо-учётных записей берётся из параметра --password, иначе из
переменной окружения DEMO_PASSWORD; если не задан ни один — генерируется
случайный и выводится в консоль. Опубликованный в README пример пароля
(Medline2026) допускается только в режиме отладки (DJANGO_DEBUG=1).
"""
import os
import secrets
import string
import uuid
from datetime import time, timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model, password_validation
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Max, ProtectedError, Q
from django.utils import timezone

from appointments.models import Appointment
from audit.models import AuditEvent
from catalog.models import Doctor, Service, Specialty
from payments.models import Payment
from schedule.models import Slot
from schedule.services import generate_slots, horizon_date
from support.models import Ticket

# --- Справочник специальностей ---------------------------------------------
SPECIALTIES = [
    "Терапевт",
    "Кардиолог",
    "Невролог",
    "Офтальмолог",
    "Стоматолог",
    "Педиатр",
    "Дерматолог",
]

# --- Прейскурант: наименование, цена (₽), длительность (мин) ----------------
SERVICES = [
    ("Первичный приём терапевта", 1800, 30),
    ("Повторный приём терапевта", 1400, 30),
    ("ЭКГ с расшифровкой", 1200, 30),
    ("Консультация кардиолога", 2500, 30),
    ("Суточное мониторирование ЭКГ по Холтеру", 3500, 30),
    ("Консультация невролога", 2300, 30),
    ("Повторная консультация невролога", 1900, 30),
    ("Консультация офтальмолога", 2000, 30),
    ("Проверка остроты зрения и подбор очков", 1500, 30),
    ("Консультация стоматолога", 1000, 30),
    ("Профессиональная гигиена полости рта", 4500, 30),
    ("Лечение кариеса с установкой пломбы", 5500, 30),
    ("Приём педиатра", 1900, 30),
    ("Консультация дерматолога", 2100, 30),
    ("Дерматоскопия новообразований", 1600, 30),
]

# Рабочие дни: 0 — понедельник … 5 — суббота
WEEKDAYS = (0, 1, 2, 3, 4)
WEEKDAYS_SAT = (0, 1, 2, 3, 4, 5)

# --- Врачи (вымышленные) -----------------------------------------------------
# График: {номер дня недели: (начало, конец)}
DOCTORS = [
    {
        "email": "ivanova@medline.local",
        "last_name": "Иванова",
        "first_name": "Елена",
        "middle_name": "Сергеевна",
        "specialty": "Терапевт",
        "experience": 14,
        "bio": "Врач-терапевт высшей категории. Диагностика и лечение заболеваний внутренних органов, "
        "профилактические осмотры, ведение пациентов с хроническими заболеваниями.",
        "services": ["Первичный приём терапевта", "Повторный приём терапевта", "ЭКГ с расшифровкой"],
        "schedule": {d: ("09:00", "15:00") for d in WEEKDAYS},
    },
    {
        "email": "novikov@medline.local",
        "last_name": "Новиков",
        "first_name": "Алексей",
        "middle_name": "Евгеньевич",
        "specialty": "Терапевт",
        "experience": 3,
        "bio": "Врач-терапевт. Лечение простудных заболеваний, ОРВИ, оформление справок и направлений, "
        "приём в вечернее время и по субботам.",
        "services": ["Первичный приём терапевта", "Повторный приём терапевта"],
        "schedule": {**{d: ("14:00", "20:00") for d in WEEKDAYS}, 5: ("09:00", "14:00")},
    },
    {
        "email": "petrov@medline.local",
        "last_name": "Петров",
        "first_name": "Андрей",
        "middle_name": "Викторович",
        "specialty": "Кардиолог",
        "experience": 21,
        "bio": "Кандидат медицинских наук, врач-кардиолог. Артериальная гипертензия, нарушения ритма сердца, "
        "ишемическая болезнь сердца, подбор терапии.",
        "services": ["Консультация кардиолога", "ЭКГ с расшифровкой", "Суточное мониторирование ЭКГ по Холтеру"],
        "schedule": {d: ("12:00", "20:00") for d in WEEKDAYS},
    },
    {
        "email": "smirnova@medline.local",
        "last_name": "Смирнова",
        "first_name": "Ольга",
        "middle_name": "Николаевна",
        "specialty": "Невролог",
        "experience": 9,
        "bio": "Врач-невролог. Головные боли, головокружения, боли в спине, нарушения сна, "
        "последствия травм нервной системы.",
        "services": ["Консультация невролога", "Повторная консультация невролога"],
        "schedule": {**{d: ("08:00", "14:00") for d in WEEKDAYS}, 5: ("09:00", "13:00")},
    },
    {
        "email": "kuznetsov@medline.local",
        "last_name": "Кузнецов",
        "first_name": "Дмитрий",
        "middle_name": "Игоревич",
        "specialty": "Офтальмолог",
        "experience": 12,
        "bio": "Врач-офтальмолог. Проверка зрения, подбор очков и контактных линз, диагностика глаукомы "
        "и катаракты, наблюдение пациентов с близорукостью.",
        "services": ["Консультация офтальмолога", "Проверка остроты зрения и подбор очков"],
        "schedule": {d: ("10:00", "18:00") for d in WEEKDAYS},
    },
    {
        "email": "volkova@medline.local",
        "last_name": "Волкова",
        "first_name": "Анна",
        "middle_name": "Михайловна",
        "specialty": "Стоматолог",
        "experience": 7,
        "bio": "Врач-стоматолог-терапевт. Лечение кариеса и его осложнений, профессиональная гигиена, "
        "эстетические реставрации зубов.",
        "services": [
            "Консультация стоматолога",
            "Профессиональная гигиена полости рта",
            "Лечение кариеса с установкой пломбы",
        ],
        "schedule": {**{d: ("13:00", "20:00") for d in WEEKDAYS}, 5: ("10:00", "15:00")},
    },
    {
        "email": "morozov@medline.local",
        "last_name": "Морозов",
        "first_name": "Сергей",
        "middle_name": "Павлович",
        "specialty": "Педиатр",
        "experience": 18,
        "bio": "Врач-педиатр. Наблюдение детей от рождения до 18 лет, профилактические осмотры, "
        "вакцинация по графику, лечение острых заболеваний.",
        "services": ["Приём педиатра", "ЭКГ с расшифровкой"],
        "schedule": {d: ("08:00", "13:00") for d in WEEKDAYS},
    },
    {
        "email": "lebedeva@medline.local",
        "last_name": "Лебедева",
        "first_name": "Мария",
        "middle_name": "Александровна",
        "specialty": "Дерматолог",
        "experience": 5,
        "bio": "Врач-дерматовенеролог. Акне, дерматиты, псориаз, грибковые заболевания кожи и ногтей, "
        "осмотр и дерматоскопия родинок.",
        "services": ["Консультация дерматолога", "Дерматоскопия новообразований"],
        "schedule": {d: ("11:00", "17:00") for d in WEEKDAYS},
    },
]

ADMIN = {
    "email": "admin@medline.local",
    "last_name": "Орлова",
    "first_name": "Наталья",
    "middle_name": "Викторовна",
}

# Системный администратор — единственная демо-учётная запись с доступом к /django-admin/.
# Администратор клиники (ADMIN) работает только в интерфейсе системы.
SYSADMIN = {
    "email": "sysadmin@medline.local",
    "last_name": "Системный",
    "first_name": "Администратор",
    "middle_name": "",
}

CLIENT = {
    "email": "client@medline.local",
    "last_name": "Соколов",
    "first_name": "Павел",
    "middle_name": "Андреевич",
    "phone": "+79000000001",
}

# Демонстрационные записи клиента: врач, услуга, через сколько дней, оплачена ли, комментарий
DEMO_APPOINTMENTS = [
    ("ivanova@medline.local", "Первичный приём терапевта", 2, True, "Плановый профилактический осмотр"),
    ("petrov@medline.local", "Консультация кардиолога", 5, False, "Повышенное давление по вечерам"),
    ("volkova@medline.local", "Профессиональная гигиена полости рта", 9, False, ""),
]

DEMO_EMAILS = [ADMIN["email"], SYSADMIN["email"], CLIENT["email"]] + [d["email"] for d in DOCTORS]

# Пример пароля из README: известен всем, поэтому вне режима отладки запрещён
SAMPLE_PASSWORD = "Medline2026"


def generate_password(length=12):
    """Случайный пароль из букв и цифр, удовлетворяющий правилам ЛР №3."""
    alphabet = string.ascii_letters + string.digits
    while True:
        password = "".join(secrets.choice(alphabet) for _ in range(length))
        if any(c.isalpha() for c in password) and any(c.isdigit() for c in password):
            return password


class Command(BaseCommand):
    help = "Заполняет систему демонстрационными данными (идемпотентно)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--password",
            help="Пароль демо-учётных записей (по умолчанию — переменная окружения DEMO_PASSWORD).",
        )
        parser.add_argument(
            "--days",
            type=int,
            default=settings.BOOKING_HORIZON_DAYS,
            help="На сколько дней вперёд построить расписание врачей "
            "(по умолчанию и не более чем — горизонт записи).",
        )
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Удалить демо-данные (учётные записи @medline.local, их записи, платежи и расписание) "
            "и создать их заново.",
        )

    # ------------------------------------------------------------------
    def handle(self, *args, **options):
        password, source = self._resolve_password(options.get("password"))
        self.stats = {"specialties": 0, "services": 0, "users": 0, "doctors": 0, "slots": 0, "appointments": 0}
        self.created_users = []

        with transaction.atomic():
            if options["reset"]:
                self._reset()
            specialties = self._seed_specialties()
            services = self._seed_services()
            self._seed_admin(password)
            self._seed_sysadmin(password)
            client = self._seed_client(password)
            doctors = self._seed_doctors(password, specialties, services)
            self._seed_slots(doctors, options["days"])
            self._seed_appointments(client, doctors, services)

        self._report(password, source)

    # --- Пароль ----------------------------------------------------------
    def _resolve_password(self, option_value):
        if option_value:
            password, source = option_value, "параметр --password"
        elif os.environ.get("DEMO_PASSWORD"):
            password, source = os.environ["DEMO_PASSWORD"], "переменную окружения DEMO_PASSWORD"
        else:
            password, source = generate_password(), None
        if password == SAMPLE_PASSWORD and not settings.DEBUG:
            raise CommandError(
                f"Пароль {SAMPLE_PASSWORD} опубликован в README и допустим только в режиме отладки "
                "(DJANGO_DEBUG=1). Задайте собственный DEMO_PASSWORD или оставьте его пустым — "
                "тогда пароль будет сгенерирован."
            )
        try:
            password_validation.validate_password(password)
        except ValidationError as exc:
            raise CommandError("Пароль демо-учётных записей не прошёл проверку: " + " ".join(exc.messages))
        return password, source

    # --- Сброс демо-данных -------------------------------------------------
    def _reset(self):
        """
        Удаляет только демо-данные: учётные записи из DEMO_EMAILS и всё, что от
        них зависит. Если с демо-врачами связаны записи реальных клиентов,
        удаление прерывается, а транзакция откатывается.
        """
        User = get_user_model()
        users = User.objects.filter(email__in=DEMO_EMAILS)
        demo_doctors = Doctor.objects.filter(user__in=users)
        demo_appointments = Appointment.objects.filter(client__email=CLIENT["email"])
        foreign = Appointment.objects.filter(slot__doctor__in=demo_doctors).exclude(client__email=CLIENT["email"])
        if foreign.exists():
            raise CommandError(
                "У демо-врачей есть записи других клиентов — сброс отменён, чтобы не потерять реальные данные."
            )
        try:
            Payment.objects.filter(appointment__in=demo_appointments).delete()
            demo_appointments.delete()
            Ticket.objects.filter(client__in=users).delete()
            Ticket.objects.filter(answered_by__in=users).update(answered_by=None)
            AuditEvent.objects.filter(user__in=users).delete()
            Slot.objects.filter(doctor__in=demo_doctors).delete()
            demo_doctors.delete()
            users.delete()
            # Справочники удаляются, только если на них больше никто не ссылается
            for service in Service.objects.filter(name__in=[s[0] for s in SERVICES]):
                if not service.doctors.exists() and not service.appointments.exists():
                    service.delete()
            Specialty.objects.filter(name__in=SPECIALTIES, doctors__isnull=True).delete()
        except ProtectedError as exc:
            raise CommandError(f"Сброс невозможен: на демо-данные ссылаются другие объекты ({exc}).")
        self.stdout.write(self.style.WARNING("Демо-данные удалены."))

    # --- Справочники -------------------------------------------------------
    def _seed_specialties(self):
        result = {}
        for name in SPECIALTIES:
            obj, created = Specialty.objects.get_or_create(name=name)
            self.stats["specialties"] += created
            result[name] = obj
        return result

    def _seed_services(self):
        result = {}
        for name, price, duration in SERVICES:
            obj = Service.objects.filter(name=name).order_by("pk").first()
            if obj is None:
                obj = Service.objects.create(name=name, price=Decimal(price), duration_min=duration)
                self.stats["services"] += 1
            result[name] = obj
        return result

    # --- Учётные записи ----------------------------------------------------
    def _get_or_create_user(self, password, email, **fields):
        User = get_user_model()
        user = User.objects.filter(email__iexact=email).first()
        if user is not None:
            return user
        role = fields.pop("role")
        if fields.pop("superuser", False):
            # Только системный администратор получает доступ к панели Django (/django-admin/)
            user = User.objects.create_superuser(email, password, role=role, **fields)
        else:
            user = User.objects.create_user(email, password, role=role, **fields)
        self.stats["users"] += 1
        self.created_users.append(email)
        return user

    def _seed_admin(self, password):
        # Администратор клиники — обычная учётная запись с ролью admin, без is_staff/is_superuser.
        # Уже существующая учётная запись (в том числе созданная прежними версиями
        # команды как суперпользователь) не изменяется.
        User = get_user_model()
        return self._get_or_create_user(password, role=User.Role.ADMIN, **ADMIN)

    def _seed_sysadmin(self, password):
        User = get_user_model()
        return self._get_or_create_user(password, role=User.Role.ADMIN, superuser=True, **SYSADMIN)

    def _seed_client(self, password):
        User = get_user_model()
        fields = dict(CLIENT)
        if User.objects.filter(phone=fields["phone"]).exclude(email__iexact=fields["email"]).exists():
            # Телефон уже занят реальным пользователем — демо-клиент создаётся без телефона
            fields["phone"] = None
        return self._get_or_create_user(
            password, role=User.Role.CLIENT, consent_pd=True, consent_at=timezone.now(), **fields
        )

    def _seed_doctors(self, password, specialties, services):
        User = get_user_model()
        result = []
        for data in DOCTORS:
            user = self._get_or_create_user(
                password,
                email=data["email"],
                role=User.Role.DOCTOR,
                last_name=data["last_name"],
                first_name=data["first_name"],
                middle_name=data["middle_name"],
            )
            doctor = Doctor.objects.filter(user=user).first()
            if doctor is None:
                doctor = Doctor.objects.create(
                    user=user,
                    specialty=specialties[data["specialty"]],
                    experience_years=data["experience"],
                    bio=data["bio"],
                )
                doctor.services.set([services[name] for name in data["services"]])
                self.stats["doctors"] += 1
            result.append((doctor, data))
        return result

    # --- Расписание --------------------------------------------------------
    def _seed_slots(self, doctors, days):
        """
        Строит слоты по графику врача на `days` дней вперёд, начиная с сегодняшнего,
        но не дальше горизонта записи (последний доступный для записи день включается).
        Слоты сегодняшнего дня, которые уже начались, не создаются.
        Дни, на которые у врача уже есть расписание, не трогаются: продлевается
        только период после последнего существующего слота.
        """
        today = timezone.localdate()
        now = timezone.now()
        last_day = min(horizon_date(), today + timedelta(days=days))
        for doctor, data in doctors:
            last_slot = doctor.slots.aggregate(last=Max("start_at"))["last"]
            day = today
            if last_slot is not None:
                day = max(today, timezone.localtime(last_slot).date() + timedelta(days=1))
            while day <= last_day:
                hours = data["schedule"].get(day.weekday())
                if hours:
                    start, end = (time.fromisoformat(h) for h in hours)
                    self.stats["slots"] += generate_slots(doctor, day, start, end, not_before=now)
                day += timedelta(days=1)

    # --- Демонстрационные записи ------------------------------------------
    def _seed_appointments(self, client, doctors, services):
        """Создаёт записи демо-клиента, только если у него ещё нет ни одной записи."""
        if Appointment.objects.filter(client=client).exists():
            return
        by_email = {data["email"]: doctor for doctor, data in doctors}
        now = timezone.now()
        for email, service_name, days_ahead, paid, comment in DEMO_APPOINTMENTS:
            doctor = by_email[email]
            service = services[service_name]
            slot = (
                Slot.objects.filter(
                    doctor=doctor,
                    is_open=True,
                    start_at__gte=now + timedelta(days=days_ahead),
                )
                .exclude(Q(appointments__status__in=[Appointment.Status.CREATED, Appointment.Status.CHANGED]))
                .order_by("start_at")
                .first()
            )
            if slot is None:
                continue
            # Цена фиксируется на момент записи из прейскуранта
            appointment = Appointment.objects.create(
                client=client, slot=slot, service=service, comment=comment, price=service.price
            )
            if paid:
                Payment.objects.create(
                    appointment=appointment,
                    kind=Payment.Kind.SERVICE,
                    amount=service.price,
                    status=Payment.Status.PAID,
                    external_id=f"demo-{uuid.uuid4().hex}",
                    card_last4="4242",
                )
            self.stats["appointments"] += 1

    # --- Итоговый отчёт ----------------------------------------------------
    def _report(self, password, source):
        s = self.stats
        self.stdout.write(
            self.style.SUCCESS(
                "Демо-данные готовы. Создано: "
                f"специальностей — {s['specialties']}, услуг — {s['services']}, "
                f"учётных записей — {s['users']}, врачей — {s['doctors']}, "
                f"слотов расписания — {s['slots']}, записей на приём — {s['appointments']}."
            )
        )
        self.stdout.write("Демонстрационные учётные записи:")
        self.stdout.write(f"  администратор: {ADMIN['email']}")
        self.stdout.write(f"  сисадмин:      {SYSADMIN['email']} (панель Django /django-admin/)")
        self.stdout.write(f"  клиент:        {CLIENT['email']} (телефон {CLIENT['phone']})")
        for data in DOCTORS:
            self.stdout.write(f"  врач:          {data['email']} ({data['specialty'].lower()})")

        if not self.created_users:
            self.stdout.write("Учётные записи уже существовали — их пароли не изменялись.")
        elif source:
            self.stdout.write(f"Пароль новых учётных записей задан через {source}.")
        else:
            self.stdout.write(
                self.style.WARNING(
                    f"Пароль не задан (DEMO_PASSWORD / --password) — сгенерирован случайный: {password}\n"
                    "Сохраните его: повторно он выведен не будет."
                )
            )
