"""
Бизнес-логика записей на приём (РПЗ, п. 2.1.2, листинг 2).

Все операции выполняются в транзакции с блокировкой строки слота
(SELECT … FOR UPDATE): два одновременных запроса выстраиваются в очередь.
Дополнительно БД защищена частичным уникальным индексом
uniq_active_appointment_per_slot — двойная защита (логика + ограничение БД).
"""
from django.db import IntegrityError, transaction
from django.utils import timezone

from audit import services as audit
from catalog.models import Service
from schedule.models import Slot
from schedule.services import horizon_date

from .models import Appointment

COMMENT_MAX = 500


class BookingError(Exception):
    """Нарушение бизнес-правила записи; текст показывается пользователю рядом с формой."""


def _lock_slot(slot_id):
    try:
        return Slot.objects.select_for_update().select_related("doctor").get(pk=slot_id)
    except (Slot.DoesNotExist, ValueError, TypeError):
        raise BookingError("Время недоступно")


def _check_slot_time(slot):
    """Слот открыт, ещё не начался и лежит не дальше горизонта записи (сегодня + 60 дней)."""
    if not slot.is_open or slot.start_at < timezone.now():
        raise BookingError("Время недоступно")
    if timezone.localtime(slot.start_at).date() > horizon_date():
        raise BookingError("Запись возможна не дальше чем на 60 дней вперёд")


def _check_slot_free(slot, exclude_pk=None):
    busy = Appointment.objects.filter(slot=slot).exclude(status=Appointment.Status.CANCELLED)
    if exclude_pk:
        busy = busy.exclude(pk=exclude_pk)
    if busy.exists():
        raise BookingError("Время уже занято")


def _is_paid(appt):
    """Есть ли по записи успешный платёж (услуга или приём)."""
    return appt.payments.filter(status="paid").exists()


def _get_service(slot, service_id):
    try:
        return slot.doctor.services.get(pk=service_id)
    except (Service.DoesNotExist, ValueError, TypeError):
        raise BookingError("Услуга недоступна у выбранного врача")


def _check_comment(comment):
    comment = (comment or "").strip()
    if len(comment) > COMMENT_MAX:
        raise BookingError(f"Комментарий не должен превышать {COMMENT_MAX} символов")
    return comment


def is_free(slot):
    """Свободен ли слот для записи (открыт, в допустимом окне, без активной записи)."""
    try:
        _check_slot_time(slot)
        _check_slot_free(slot)
    except BookingError:
        return False
    return True


@transaction.atomic
def book(client, slot_id, service_id, comment="", request=None, actor=None):
    """
    Создаёт запись клиента на свободный слот.

    actor — кто выполняет действие (по умолчанию сам клиент; администратор
    может записать клиента сам). Возвращает созданную запись.
    """
    comment = _check_comment(comment)
    slot = _lock_slot(slot_id)
    _check_slot_time(slot)
    _check_slot_free(slot)
    service = _get_service(slot, service_id)
    try:
        with transaction.atomic():
            appt = Appointment.objects.create(
                client=client, slot=slot, service=service, comment=comment, price=service.price
            )
    except IntegrityError:
        # Сработало ограничение БД: параллельный запрос успел занять слот
        raise BookingError("Время уже занято")
    audit.log(actor or client, "appointment.create", appt, request)
    return appt


@transaction.atomic
def change(appointment, slot_id, service_id, comment="", actor=None, request=None):
    """Изменяет время, услугу или комментарий записи; статус становится «Изменена»."""
    appt = Appointment.objects.select_for_update().get(pk=appointment.pk)
    if appt.status == Appointment.Status.CANCELLED:
        raise BookingError("Отменённую запись нельзя изменить")
    is_admin = actor is not None and actor.role == "admin"
    if not is_admin and appt.payments.filter(status="paid").exists():
        # Оплаченная запись переносится (и меняет услугу) только через администратора
        if str(slot_id) != str(appt.slot_id):
            raise BookingError("Оплаченную запись может перенести только администратор")
        if str(service_id) != str(appt.service_id):
            raise BookingError("Услугу в оплаченной записи может изменить только администратор")
    comment = _check_comment(comment)
    slot = _lock_slot(slot_id)
    if slot.pk != appt.slot_id:
        _check_slot_time(slot)
        _check_slot_free(slot, exclude_pk=appt.pk)
    service = _get_service(slot, service_id)
    appt.slot = slot
    if service.pk != appt.service_id:
        appt.service = service
        appt.price = service.price
    appt.comment = comment
    appt.status = Appointment.Status.CHANGED
    try:
        with transaction.atomic():
            appt.save()
    except IntegrityError:
        raise BookingError("Время уже занято")
    audit.log(actor or appt.client, "appointment.change", appt, request)
    return appt


@transaction.atomic
def cancel(appointment, actor, request=None):
    """Удаление записи клиентом или отмена врачом: статус «Отменена», слот освобождается."""
    appt = Appointment.objects.select_for_update().get(pk=appointment.pk)
    if appt.status == Appointment.Status.CANCELLED:
        return appt
    if actor is not None and getattr(actor, "role", None) == "client" and _is_paid(appt):
        # Оплаченную запись клиент не удаляет: нужен возврат через администратора
        raise BookingError("Оплаченную запись может отменить только администратор (с возвратом оплаты)")
    appt.status = Appointment.Status.CANCELLED
    appt.save(update_fields=["status", "updated_at"])
    audit.log(actor, "appointment.cancel", appt, request)
    return appt


@transaction.atomic
def restore(appointment, actor, request=None, status=None):
    """
    Отмена удаления (кнопка «Отменить»): возможна, если слот всё ещё свободен.

    status — статус, который был у записи до удаления («Создана» или «Изменена»);
    если не передан, запись получает статус «Изменена».
    """
    appt = Appointment.objects.select_for_update().get(pk=appointment.pk)
    if appt.status != Appointment.Status.CANCELLED:
        return appt
    slot = _lock_slot(appt.slot_id)
    _check_slot_time(slot)
    _check_slot_free(slot, exclude_pk=appt.pk)
    allowed = {Appointment.Status.CREATED, Appointment.Status.CHANGED}
    appt.status = status if status in allowed else Appointment.Status.CHANGED
    try:
        with transaction.atomic():
            appt.save(update_fields=["status", "updated_at"])
    except IntegrityError:
        raise BookingError("Время уже занято")
    audit.log(actor, "appointment.restore", appt, request)
    return appt
