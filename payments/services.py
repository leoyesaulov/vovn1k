"""
Бизнес-логика оплаты (ФТ-5, ФТ-8; РПЗ, п. 2.3.3 и разд. 3).

Правила:
  * оплачивается услуга («Услуга») или приём врача («Приём»); у записи может быть
    не более одной успешной оплаты каждого вида — проверка в транзакции
    с блокировкой строки записи (SELECT … FOR UPDATE) и частичный уникальный
    индекс uniq_paid_payment_per_kind в БД (двойная защита);
  * каждой операции клиника назначает уникальный идентификатор (external_id),
    он же ключ идемпотентности для шлюза: повторное нажатие «Оплатить»
    с тем же идентификатором не создаёт второй платёж и не списывает деньги дважды;
  * данные карты передаются только шлюзу, в БД сохраняются лишь последние 4 цифры;
  * при ошибке шлюза запись остаётся «Не оплачена», деньги не списываются;
  * все операции фиксируются в журнале событий (ФТ-10).

Сумма «Услуги» — цена услуги, зафиксированная в записи при её создании
(Appointment.price, п. 2.1.2 РПЗ). Сумма «Приёма» — фиксированная стоимость
приёма (консультации) врача VISIT_PRICE: в документации приём назван основным
продуктом клиники, а прейскурант (таблица services) описывает сопутствующие
услуги, поэтому стоимость приёма хранится отдельно и может быть переопределена
параметром PAYMENT_VISIT_PRICE в настройках.
"""
import re
import uuid
from decimal import Decimal

from django.conf import settings
from django.db import IntegrityError, transaction

from appointments.models import Appointment
from audit import services as audit

from .gateway import GatewayError, get_gateway
from .models import Payment

#: Стоимость приёма врача, ₽ (вид оплаты «Приём»)
VISIT_PRICE = Decimal(str(getattr(settings, "PAYMENT_VISIT_PRICE", "1500")))

UNAVAILABLE_MESSAGE = "Платёжный сервис временно недоступен. Повторите попытку позже"
ALREADY_PAID = {
    Payment.Kind.SERVICE: "Услуга уже оплачена",
    Payment.Kind.VISIT: "Приём уже оплачен",
}
OPERATION_RE = re.compile(r"^[0-9a-f]{32}$")


class PaymentError(Exception):
    """Нарушение правила оплаты или отказ шлюза; текст показывается пользователю."""


def new_operation_id():
    """Новый идентификатор операции для формы оплаты (32 шестнадцатеричных символа)."""
    return uuid.uuid4().hex


def operation_key(appointment, kind, operation_id):
    """
    Ключ операции, сохраняемый в external_id и передаваемый шлюзу как ключ идемпотентности.

    Включает номер записи и вид оплаты, чтобы один и тот же идентификатор
    формы нельзя было применить к другой записи.
    """
    if not OPERATION_RE.match(operation_id or ""):
        operation_id = new_operation_id()
    return f"ml-{appointment.pk}-{kind}-{operation_id}"


def amount_for(appointment, kind):
    """Сумма к оплате по виду: услуга — цена из записи, приём — стоимость приёма."""
    if kind == Payment.Kind.VISIT:
        return VISIT_PRICE
    return appointment.price


def paid_kinds(appointment):
    """Множество видов оплаты, уже оплаченных по записи."""
    return set(
        Payment.objects.filter(appointment=appointment, status=Payment.Status.PAID).values_list("kind", flat=True)
    )


def payment_state(appointment):
    """
    Сводный статус оплаты записи для меток и фильтров:
    paid — есть успешная оплата; refunded — оплаты возвращены; unpaid — не оплачена.
    """
    statuses = {p.status for p in appointment.payments.all()}
    if Payment.Status.PAID in statuses:
        return "paid"
    if Payment.Status.REFUNDED in statuses:
        return "refunded"
    return "unpaid"


def _check_kind(kind):
    if kind not in Payment.Kind.values:
        raise PaymentError("Выберите, что оплачивается: услуга или приём")


def _lock_appointment(appointment):
    return Appointment.objects.select_for_update().get(pk=appointment.pk)


def _check_payable(appt, kind):
    if appt.status == Appointment.Status.CANCELLED:
        raise PaymentError("Отменённую запись оплатить нельзя")
    if appt.payments.filter(kind=kind, status=Payment.Status.PAID).exists():
        raise PaymentError(ALREADY_PAID[kind])


def pay(appointment, kind, card, actor, request=None, operation_id=None):
    """
    Оплата записи картой через платёжный шлюз (операция 6 руководства пользователя).

    card — gateway.Card (данные карты только в памяти); operation_id — идентификатор
    операции из скрытого поля формы. Возвращает успешный платёж или вызывает PaymentError.
    """
    _check_kind(kind)
    key = operation_key(appointment, kind, operation_id)
    gateway = get_gateway()
    error = None
    with transaction.atomic():
        appt = _lock_appointment(appointment)
        if actor is not None and actor.role == "client" and appt.client_id != actor.pk:
            raise PaymentError("Запись не найдена")
        existing = Payment.objects.filter(external_id=key).first()
        if existing is not None:
            # Повторная отправка той же формы (двойной щелчок, обновление страницы)
            if existing.status == Payment.Status.PAID:
                return existing
            raise PaymentError("Эта операция уже обработана. Обновите страницу и повторите оплату")
        _check_payable(appt, kind)
        amount = amount_for(appt, kind)
        payment = Payment.objects.create(
            appointment=appt, kind=kind, amount=amount, status=Payment.Status.PENDING,
            external_id=key, card_last4=card.last4,
        )
        description = f"МедЛайн: запись №{appt.pk}, {Payment.Kind(kind).label.lower()}"
        try:
            result = gateway.charge(amount, card, description, idempotency_key=key)
        except GatewayError:
            result = None
        if result is not None and result.ok:
            payment.status = Payment.Status.PAID
            try:
                with transaction.atomic():
                    payment.save(update_fields=["status", "updated_at"])
            except IntegrityError:
                # Параллельная оплата успела раньше: возвращаем деньги этой операции
                gateway.refund(key, amount)
                payment.status = Payment.Status.REFUNDED
                payment.save(update_fields=["status", "updated_at"])
                audit.log(actor, "payment.refund", payment, request)
                error = ALREADY_PAID[kind]
            else:
                audit.log(actor, "payment.paid", payment, request)
        else:
            # Ошибка шлюза: статус записи не меняется, деньги не списаны
            payment.status = Payment.Status.ERROR
            payment.save(update_fields=["status", "updated_at"])
            audit.log(actor, "payment.error", payment, request)
            reason = (result.error if result is not None else "") or UNAVAILABLE_MESSAGE
            error = f"{reason}. Запись остаётся «Не оплачена», деньги не списаны"
    if error:
        raise PaymentError(error)
    return payment


@transaction.atomic
def mark_paid(appointment, kind, actor, request=None):
    """Администратор отмечает запись оплаченной (оплата в кассе клиники)."""
    _check_kind(kind)
    appt = _lock_appointment(appointment)
    _check_payable(appt, kind)
    try:
        with transaction.atomic():
            payment = Payment.objects.create(
                appointment=appt, kind=kind, amount=amount_for(appt, kind),
                status=Payment.Status.PAID, external_id=f"cash-{uuid.uuid4().hex}",
            )
    except IntegrityError:
        raise PaymentError(ALREADY_PAID[kind])
    audit.log(actor, "payment.mark_paid", payment, request)
    return payment


def is_cash(payment):
    """Оплата отмечена администратором (наличные или терминал в кассе), а не через шлюз."""
    return payment.external_id.startswith("cash-")


@transaction.atomic
def refund(payment, actor, request=None):
    """Администратор оформляет возврат успешного платежа (только роль «Администратор»)."""
    if actor is None or actor.role != "admin":
        raise PaymentError("Возврат оформляет только администратор")
    payment = Payment.objects.select_for_update().get(pk=payment.pk)
    if payment.status != Payment.Status.PAID:
        raise PaymentError("Возврат возможен только для оплаченного платежа")
    if not is_cash(payment):
        try:
            result = get_gateway().refund(payment.external_id, payment.amount)
        except GatewayError:
            result = None
        if result is None or not result.ok:
            raise PaymentError((result.error if result is not None else "") or UNAVAILABLE_MESSAGE)
    payment.status = Payment.Status.REFUNDED
    payment.save(update_fields=["status", "updated_at"])
    audit.log(actor, "payment.refund", payment, request)
    return payment
