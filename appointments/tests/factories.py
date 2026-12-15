"""Вспомогательные функции для создания тестовых данных (врачи, клиенты, услуги, слоты)."""
import itertools
from datetime import timedelta

from accounts.models import User
from appointments.models import Appointment
from catalog.models import Doctor, Service, Specialty
from schedule.models import Slot
from schedule.services import aware, parse_hhmm, today

_seq = itertools.count(1)


def make_user(role="client", last_name="Иванов", first_name="Иван", **extra):
    n = next(_seq)
    return User.objects.create_user(
        email=f"{role}{n}@clinic.test",
        password="Passw0rd1",
        last_name=last_name,
        first_name=first_name,
        middle_name=extra.pop("middle_name", "Иванович"),
        phone=extra.pop("phone", f"+7900{n:07d}"),
        role=role,
        consent_pd=True,
        **extra,
    )


def make_client(last_name="Иванов", **extra):
    return make_user("client", last_name=last_name, **extra)


def make_admin(**extra):
    return make_user("admin", last_name="Админов", **extra)


def make_service(name="Первичный приём", price=1500):
    return Service.objects.create(name=name, price=price, duration_min=30)


def make_doctor(last_name="Петров", services=None, specialty="Терапевт"):
    user = make_user("doctor", last_name=last_name, first_name="Алексей", middle_name="Викторович")
    spec, _ = Specialty.objects.get_or_create(name=specialty)
    doctor = Doctor.objects.create(user=user, specialty=spec, experience_years=12)
    for service in services if services is not None else [make_service()]:
        doctor.services.add(service)
    return doctor


def day_after(days=1):
    """Дата через `days` дней от сегодняшней."""
    return today() + timedelta(days=days)


def make_slot(doctor, day=None, hhmm="10:00", is_open=True):
    day = day or day_after(1)
    return Slot.objects.create(doctor=doctor, start_at=aware(day, parse_hhmm(hhmm)), is_open=is_open)


def make_appointment(client, slot, service=None, status=Appointment.Status.CREATED, comment=""):
    service = service or slot.doctor.services.first()
    return Appointment.objects.create(
        client=client, slot=slot, service=service, comment=comment, status=status, price=service.price
    )
