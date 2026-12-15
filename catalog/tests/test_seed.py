"""Тесты команды seed_demo: идемпотентность и работоспособность демо-учётных записей."""
import os
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.contrib.auth import authenticate, get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone

from appointments.models import Appointment
from catalog.models import Doctor, Service, Specialty
from payments.models import Payment
from schedule.models import Slot
from schedule.services import horizon_date

PASSWORD = "Demo2026pass"


def run_seed(*args, **kwargs):
    out = StringIO()
    call_command("seed_demo", *args, stdout=out, **kwargs)
    return out.getvalue()


def counts():
    return {
        "users": get_user_model().objects.count(),
        "specialties": Specialty.objects.count(),
        "services": Service.objects.count(),
        "doctors": Doctor.objects.count(),
        "slots": Slot.objects.count(),
        "appointments": Appointment.objects.count(),
        "payments": Payment.objects.count(),
    }


class SeedDemoTests(TestCase):
    def test_seed_is_idempotent(self):
        run_seed(password=PASSWORD, days=14)
        first = counts()
        self.assertEqual(first["doctors"], 8)
        # 8 врачей, администратор клиники, системный администратор, клиент
        self.assertEqual(first["users"], 11)
        self.assertGreater(first["slots"], 0)
        self.assertGreaterEqual(first["appointments"], 2)

        output = run_seed(password=PASSWORD, days=14)
        self.assertEqual(counts(), first)
        self.assertIn("уже существовали", output)

    def test_accounts_can_authenticate(self):
        run_seed(password=PASSWORD, days=7)
        User = get_user_model()
        admin = authenticate(username="admin@medline.local", password=PASSWORD)
        self.assertIsNotNone(admin)
        self.assertEqual(admin.role, User.Role.ADMIN)
        # Администратор клиники работает только в интерфейсе системы, без панели Django
        self.assertFalse(admin.is_staff)
        self.assertFalse(admin.is_superuser)

        sysadmin = authenticate(username="sysadmin@medline.local", password=PASSWORD)
        self.assertIsNotNone(sysadmin)
        self.assertTrue(sysadmin.is_staff)
        self.assertTrue(sysadmin.is_superuser)

        doctor = authenticate(username="ivanova@medline.local", password=PASSWORD)
        self.assertIsNotNone(doctor)
        self.assertEqual(doctor.role, User.Role.DOCTOR)
        self.assertTrue(Doctor.objects.filter(user=doctor).exists())

        # Клиент входит и по e-mail, и по телефону
        client = authenticate(username="client@medline.local", password=PASSWORD)
        self.assertIsNotNone(client)
        self.assertTrue(client.consent_pd)
        self.assertEqual(authenticate(username="+7 (900) 000-00-01", password=PASSWORD), client)

    def test_demo_appointments_paid_and_unpaid(self):
        run_seed(password=PASSWORD, days=21)
        appointments = list(Appointment.objects.filter(client__email="client@medline.local"))
        self.assertTrue(any(a.is_paid for a in appointments))
        self.assertTrue(any(not a.is_paid for a in appointments))
        for appt in appointments:
            # Цена зафиксирована из прейскуранта, услуга оказывается выбранным врачом
            self.assertEqual(appt.price, appt.service.price)
            self.assertTrue(appt.slot.doctor.services.filter(pk=appt.service_id).exists())

    @override_settings(DEBUG=True)
    def test_password_from_environment(self):
        # Пример из README допустим в режиме отладки
        with mock.patch.dict(os.environ, {"DEMO_PASSWORD": "Medline2026"}):
            output = run_seed(days=1)
        self.assertIn("DEMO_PASSWORD", output)
        self.assertIsNotNone(authenticate(username="petrov@medline.local", password="Medline2026"))

    @override_settings(DEBUG=False)
    def test_sample_password_refused_without_debug(self):
        # Опубликованный пароль на промышленном стенде дал бы любому вход под администратором
        for kwargs, env in (({}, {"DEMO_PASSWORD": "Medline2026"}), ({"password": "Medline2026"}, {})):
            with self.subTest(kwargs=kwargs), mock.patch.dict(os.environ, env):
                with self.assertRaisesMessage(CommandError, "Medline2026"):
                    run_seed(days=1, **kwargs)
        self.assertFalse(get_user_model().objects.exists())

    @override_settings(DEBUG=False)
    def test_own_password_accepted_without_debug(self):
        with mock.patch.dict(os.environ, {"DEMO_PASSWORD": "Kd7mWq2zLp"}):
            run_seed(days=1)
        self.assertIsNotNone(authenticate(username="petrov@medline.local", password="Kd7mWq2zLp"))

    def test_generated_password_passes_validators(self):
        # Сгенерированный пароль удовлетворяет всем AUTH_PASSWORD_VALIDATORS
        from django.contrib.auth.password_validation import validate_password

        from catalog.management.commands.seed_demo import generate_password

        for _ in range(50):
            validate_password(generate_password())

    def test_slots_reach_horizon_and_skip_past(self):
        # Расписание доходит до последнего дня горизонта записи (сегодня + 60 дней) включительно
        # и не содержит уже прошедших слотов, которые клиент всё равно не смог бы выбрать
        before = timezone.now()
        run_seed(password=PASSWORD)
        horizon = horizon_date()
        # В воскресенье не работает ни один демо-врач, в субботу — Новиков, Смирнова и Волкова
        last_working = horizon if horizon.weekday() != 6 else horizon - timedelta(days=1)
        self.assertTrue(Slot.objects.filter(start_at__date=last_working).exists())
        self.assertFalse(Slot.objects.filter(start_at__date__gt=horizon).exists())
        self.assertFalse(Slot.objects.filter(start_at__lt=before).exists())

    def test_weak_password_rejected(self):
        with self.assertRaises(CommandError):
            run_seed(password="short1", days=1)
        self.assertFalse(get_user_model().objects.exists())

    def test_reset_recreates_demo_data(self):
        run_seed(password=PASSWORD, days=7)
        before = counts()
        run_seed(password=PASSWORD, days=7, reset=True)
        self.assertEqual(counts()["users"], before["users"])
        self.assertEqual(counts()["doctors"], before["doctors"])
