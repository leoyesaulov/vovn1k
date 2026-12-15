"""
Бизнес-логика записей на приём (РПЗ, п. 2.1.2, листинг 2).

Все операции выполняются в транзакции с блокировкой строки слота
(SELECT … FOR UPDATE): два одновременных запроса выстраиваются в очередь.
Дополнительно БД защищена частичным уникальным индексом
uniq_active_appointment_per_slot — двойная защита (логика + ограничение БД).
"""
from django.contrib.auth import get_user_model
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
    # of=("self",): в PostgreSQL блокируется только строка слота, а не присоединённая строка врача
    # (иначе записи к одному врачу на разное время выстраивались бы в очередь друг за другом)
    try:
        return Slot.objects.select_for_update(of=("self",)).select_related("doctor").get(pk=slot_id)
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


def _lock_client(client):
    """
    Блокирует строку клиента: две одновременные записи одного клиента к разным врачам
    (разные слоты — разные блокировки) выстраиваются в очередь на этой строке.
    """
    get_user_model().objects.select_for_update().filter(pk=client.pk).first()


def _check_client_free(client, slot, exclude_pk=None):
    """У клиента нет другой активной записи на то же время (к любому врачу)."""
    clash = Appointment.objects.filter(client=client, slot__start_at=slot.start_at).exclude(
        status=Appointment.Status.CANCELLED
    )
    if exclude_pk:
        clash = clash.exclude(pk=exclude_pk)
    if clash.exists():
        raise BookingError("На это время у пациента уже есть другая запись")


def _is_paid(appt):
    """Есть ли по записи успешный платёж любого вида — то же правило, что Appointment.is_paid."""
    return appt.is_paid


def _is_admin(actor):
    return actor is not None and getattr(actor, "role", None) == "admin"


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
    _lock_client(client)
    slot = _lock_slot(slot_id)
    _check_slot_time(slot)
    _check_slot_free(slot)
    _check_client_free(client, slot)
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
    """
    Изменяет время, услугу или комментарий записи; статус становится «Изменена».

    Если ничего не изменилось, запись возвращается как есть: статус и журнал не трогаются.
    """
    appt = Appointment.objects.select_for_update().get(pk=appointment.pk)
    if appt.status == Appointment.Status.CANCELLED:
        raise BookingError("Отменённую запись нельзя изменить")
    is_admin = _is_admin(actor)
    paid = _is_paid(appt)
    if not is_admin and paid:
        # Оплаченная запись переносится (и меняет услугу) только через администратора
        if str(slot_id) != str(appt.slot_id):
            raise BookingError("Оплаченную запись может перенести только администратор")
        if str(service_id) != str(appt.service_id):
            raise BookingError("Услугу в оплаченной записи может изменить только администратор")
    comment = _check_comment(comment)
    _lock_client(appt.client)
    slot = _lock_slot(slot_id)
    slot_changed = slot.pk != appt.slot_id
    if slot_changed:
        _check_slot_time(slot)
        _check_slot_free(slot, exclude_pk=appt.pk)
        _check_client_free(appt.client, slot, exclude_pk=appt.pk)
    service = _get_service(slot, service_id)
    service_changed = service.pk != appt.service_id
    if service_changed and appt.is_service_paid:
        # Иначе цена записи изменится, а метка «Оплачена» останется от старой суммы
        raise BookingError("Услуга по записи уже оплачена. Чтобы изменить услугу, сначала оформите возврат оплаты")
    if not (slot_changed or service_changed or comment != appt.comment):
        return appt
    appt.slot = slot
    if service_changed:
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
    if not _is_admin(actor) and _is_paid(appt):
        # Оплаченную запись не отменяют ни клиент, ни врач: нужен возврат через администратора
        raise BookingError("Оплаченную запись может отменить только администратор (с возвратом оплаты)")
    if appt.payments.filter(status__in=("pending", "unknown")).exists():
        # Результат оплаты неизвестен (банк мог списать деньги): сначала платёж сверяют с банком
        raise BookingError("Оплата по записи требует проверки. Отмена возможна после сверки платежа с банком")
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
    _lock_client(appt.client)
    slot = _lock_slot(appt.slot_id)
    _check_slot_time(slot)
    _check_slot_free(slot, exclude_pk=appt.pk)
    _check_client_free(appt.client, slot, exclude_pk=appt.pk)
    allowed = {Appointment.Status.CREATED, Appointment.Status.CHANGED}
    appt.status = status if status in allowed else Appointment.Status.CHANGED
    try:
        with transaction.atomic():
            appt.save(update_fields=["status", "updated_at"])
    except IntegrityError:
        raise BookingError("Время уже занято")
    audit.log(actor, "appointment.restore", appt, request)
    return appt
