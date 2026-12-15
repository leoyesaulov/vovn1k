"""Тесты команды seed_demo: идемпотентность и работоспособность демо-учётных записей."""
import os
from io import StringIO
from unittest import mock

from django.contrib.auth import authenticate, get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from appointments.models import Appointment
from catalog.models import Doctor, Service, Specialty
from payments.models import Payment
from schedule.models import Slot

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
        self.assertEqual(first["users"], 10)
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
        self.assertTrue(admin.is_staff)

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

    def test_password_from_environment(self):
        with mock.patch.dict(os.environ, {"DEMO_PASSWORD": "Medline2026"}):
            output = run_seed(days=1)
        self.assertIn("DEMO_PASSWORD", output)
        self.assertIsNotNone(authenticate(username="petrov@medline.local", password="Medline2026"))

    def test_generated_password_is_printed(self):
        with mock.patch.dict(os.environ, {"DEMO_PASSWORD": ""}):
            output = run_seed(days=1)
        self.assertIn("сгенерирован случайный", output)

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
