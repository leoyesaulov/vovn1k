"""Тестовые данные для модулей оплаты и раздела администратора."""
import uuid
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.utils import timezone

from accounts.models import User
from appointments.models import Appointment
from catalog.models import Doctor, Service, Specialty
from schedule.models import Slot

PASSWORD = "Secret123"
GOOD_CARD = "4111 1111 1111 1111"
DECLINED_CARD = "4000 0000 0000 0002"  # заглушка: «Карта отклонена банком»
UNAVAILABLE_CARD = "4000 0000 0000 0119"  # заглушка: шлюз недоступен
UNCERTAIN_CARD = "4000 0000 0000 0127"  # заглушка: ответ банка потерян, деньги списаны


def make_user(email, role="client", last_name="Петров", first_name="Пётр", phone=None):
    return User.objects.create_user(
        email, PASSWORD, last_name=last_name, first_name=first_name, middle_name="Иванович",
        role=role, consent_pd=True, phone=phone,
    )


def make_doctor(last_name="Иванова", price="2500.00"):
    user = make_user(f"{last_name.lower()}-doc@clinic.test", role="doctor", last_name=last_name, first_name="Анна")
    specialty, _ = Specialty.objects.get_or_create(name="Терапевт")
    doctor = Doctor.objects.create(user=user, specialty=specialty, experience_years=10)
    service = Service.objects.create(name=f"Консультация терапевта ({last_name})", price=Decimal(price))
    doctor.services.add(service)
    return doctor, service


def make_slot(doctor, days=2, hour=10, minute=0):
    tz = timezone.get_current_timezone()
    day = timezone.localdate() + timedelta(days=days)
    start = timezone.make_aware(datetime.combine(day, time(hour, minute)), tz)
    return Slot.objects.create(doctor=doctor, start_at=start, is_open=True)


def make_appointment(client, doctor, service, slot=None, **extra):
    slot = slot or make_slot(doctor)
    return Appointment.objects.create(client=client, slot=slot, service=service, price=service.price, **extra)


def future_expiry(years=4, four_digit_year=False):
    """Срок действия, который заведомо не истёк (в TC-06 — 12/30)."""
    year = timezone.localdate().year + years
    return f"12/{year}" if four_digit_year else f"12/{year % 100:02d}"


def card_data(kind="service", number=GOOD_CARD, expiry=None, cvc="123", operation_id=None, **extra):
    """Данные формы оплаты; по умолчанию каждый вызов — новая операция, срок карты не истёк."""
    expiry = expiry or future_expiry()
    operation_id = operation_id or uuid.uuid4().hex
    data = {"kind": kind, "card_number": number, "expiry": expiry, "cvc": cvc, "operation_id": operation_id}
    data.update(extra)
    return data


def reset_stub():
    """Очищает память заглушки шлюза между тестами."""
    from payments import gateway

    gateway._stub._operations.clear()
