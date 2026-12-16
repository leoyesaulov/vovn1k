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
  * способ оплаты — банковская карта или СБП (Система быстрых платежей); при оплате
    через СБП данные карты не запрашиваются и шлюзу не передаются, способ сохраняется
    в платеже и в журнале; если шлюз не поддерживает СБП, оплата отклоняется
    до создания платежа — деньги не списаны;
  * обращение к банку выполняется вне транзакции БД: сначала фиксируется платёж
    «Не оплачена» (pending), затем вызывается шлюз, затем результат сохраняется
    отдельной транзакцией — запись о платеже не теряется при любом сбое;
  * при определённом отказе банка платёж получает статус «Ошибка», деньги не списаны;
  * если банк не дал определённого ответа (тайм-аут, обрыв связи), платёж получает
    статус «Требует проверки» (unknown): повтор возможен только с тем же
    идентификатором операции (банк не спишет деньги дважды), новая оплата того же
    вида блокируется до проверки администратором (resolve_unknown);
  * все операции фиксируются в журнале событий (ФТ-10).

Сумма «Услуги» — цена услуги, зафиксированная в записи при её создании
(Appointment.price, п. 2.1.2 РПЗ). Сумма «Приёма» — фиксированная стоимость
приёма (консультации) врача VISIT_PRICE: в документации приём назван основным
продуктом клиники, а прейскурант (таблица services) описывает сопутствующие
услуги, поэтому стоимость приёма хранится отдельно и может быть переопределена
параметром PAYMENT_VISIT_PRICE в настройках.
"""
import logging
import re
import uuid
from decimal import Decimal

from django.conf import settings
from django.db import IntegrityError, transaction

from appointments.models import Appointment
from audit import services as audit

from .gateway import GatewayResult, get_gateway
from .models import Payment

logger = logging.getLogger(__name__)

#: Стоимость приёма врача, ₽ (вид оплаты «Приём»)
VISIT_PRICE = Decimal(str(getattr(settings, "PAYMENT_VISIT_PRICE", "1500")))

UNAVAILABLE_MESSAGE = "Платёжный сервис временно недоступен. Повторите попытку позже"
UNCERTAIN_MESSAGE = (
    "Банк не подтвердил результат оплаты, деньги могли быть списаны. Не оплачивайте запись повторно: "
    "можно нажать «Оплатить» ещё раз на этой странице (деньги не спишутся дважды) "
    "или дождаться проверки администратором"
)
ALREADY_PAID = {
    Payment.Kind.SERVICE: "Услуга уже оплачена",
    Payment.Kind.VISIT: "Приём уже оплачен",
}
AWAITING_CHECK = {
    Payment.Kind.SERVICE: "Предыдущая оплата услуги ожидает проверки",
    Payment.Kind.VISIT: "Предыдущая оплата приёма ожидает проверки",
}
AWAITING_CHECK_HINT = (
    ": банк не подтвердил, списаны ли деньги. Не оплачивайте повторно — администратор проверит списание"
)
ALREADY_PROCESSED = "Эта операция уже обработана. Обновите страницу и повторите оплату"
SBP_UNAVAILABLE = (
    "СБП не поддерживается платёжным шлюзом банка. Выберите оплату банковской картой. "
    "Запись остаётся «Не оплачена», деньги не списаны"
)
NO_CARD = "Введите данные банковской карты"
BAD_METHOD = "Выберите способ оплаты: банковская карта или СБП"
METHOD_MISMATCH = (
    "Предыдущая попытка этой оплаты выполнялась способом «{method}», и банк ещё не подтвердил её результат. "
    "Повторите оплату тем же способом (деньги не спишутся дважды) или дождитесь проверки администратором"
)
OPERATION_RE = re.compile(r"^[0-9a-f]{32}$")
# Платежи, по которым банк ещё может вернуть результат: повтор с тем же ключом допустим
RETRYABLE = (Payment.Status.PENDING, Payment.Status.UNKNOWN)


class PaymentError(Exception):
    """
    Нарушение правила оплаты или отказ шлюза; текст показывается пользователю.

    retry_same_key=True — результат операции неизвестен, повторять её можно только
    с тем же идентификатором операции (форма оплаты сохраняет его).
    """

    def __init__(self, message, retry_same_key=False):
        super().__init__(message)
        self.retry_same_key = retry_same_key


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
    paid — есть успешная оплата; unknown — результат оплаты требует проверки;
    refunded — оплаты возвращены; unpaid — не оплачена.
    """
    payments = list(appointment.payments.all())
    statuses = {p.status for p in payments}
    if Payment.Status.PAID in statuses:
        return "paid"
    if any(p.needs_check for p in payments):
        return "unknown"
    if Payment.Status.REFUNDED in statuses:
        return "refunded"
    return "unpaid"


def is_cash(payment):
    """Оплата отмечена администратором (наличные или терминал в кассе), а не через шлюз."""
    return payment.external_id.startswith("cash-")


def audit_object(payment):
    """Объект события журнала: «Payment#12 service 1500.00 card» — вид, сумма, способ (card, sbp, cash)."""
    method = "cash" if is_cash(payment) else (payment.method or Payment.Method.CARD)
    return f"Payment#{payment.pk} {payment.kind} {Decimal(payment.amount):.2f} {method}"[:128]


def _log(actor, action, payment, request):
    audit.log(actor, action, audit_object(payment), request)


def _check_kind(kind):
    if kind not in Payment.Kind.values:
        raise PaymentError("Выберите, что оплачивается: услуга или приём")


def _check_admin(actor, message):
    if actor is None or getattr(actor, "role", None) != "admin":
        raise PaymentError(message)


def _lock_appointment(appointment):
    return Appointment.objects.select_for_update().get(pk=appointment.pk)


def _check_payable(appt, kind):
    if appt.status == Appointment.Status.CANCELLED:
        raise PaymentError("Отменённую запись оплатить нельзя")
    if appt.payments.filter(kind=kind, status=Payment.Status.PAID).exists():
        raise PaymentError(ALREADY_PAID[kind])
    if appt.payments.filter(kind=kind, status__in=RETRYABLE).exists():
        # «Требует проверки» или незавершённая (в том числе зависшая) операция:
        # новая операция могла бы списать деньги второй раз
        raise PaymentError(AWAITING_CHECK[kind] + AWAITING_CHECK_HINT)


def _start(appointment, kind, card, actor, key, method):
    """Фаза 1: платёж «Не оплачена» фиксируется в БД до обращения к банку."""
    with transaction.atomic():
        appt = _lock_appointment(appointment)
        if actor is not None and actor.role == "client" and appt.client_id != actor.pk:
            raise PaymentError("Запись не найдена")
        existing = Payment.objects.select_for_update().filter(external_id=key).first()
        if existing is not None:
            # Повторная отправка той же формы (двойной щелчок, обновление страницы)
            if existing.status == Payment.Status.PAID:
                return existing, True
            if existing.status in RETRYABLE:
                if existing.method != method:
                    # Повтор с тем же ключом возможен только тем же способом: банк знает
                    # операцию по ключу и способу, другой способ мог бы списать деньги дважды
                    raise PaymentError(
                        METHOD_MISMATCH.format(method=Payment.Method(existing.method).label), retry_same_key=True
                    )
                # Результат прежней попытки неизвестен: повторяем с тем же ключом,
                # банк вернёт результат первой операции и не спишет деньги дважды
                return existing, False
            raise PaymentError(ALREADY_PROCESSED)
        _check_payable(appt, kind)
        payment = Payment.objects.create(
            appointment=appt, kind=kind, amount=amount_for(appt, kind), status=Payment.Status.PENDING,
            external_id=key, method=method, card_last4=card.last4 if card is not None else "",
        )
        return payment, False


def _charge(gateway, payment, card, key):
    """Фаза 2: обращение к банку вне транзакции. Любое исключение — результат неизвестен."""
    description = f"МедЛайн: запись №{payment.appointment_id}, {Payment.Kind(payment.kind).label.lower()}"
    try:
        if payment.method == Payment.Method.SBP:
            # СБП: клиент подтверждает перевод в приложении банка, данные карты не передаются
            result = gateway.charge_sbp(payment.amount, description, idempotency_key=key)
        else:
            result = gateway.charge(payment.amount, card, description, idempotency_key=key)
    except Exception as exc:  # noqa: BLE001 — запись о платеже не должна потеряться
        logger.warning("Сбой платёжного шлюза при оплате %s: %s", payment.pk, exc.__class__.__name__)
        result = None
    if not isinstance(result, GatewayResult):
        result = GatewayResult(ok=False, uncertain=True)
    return result


def _refund_duplicate(gateway, payment, actor, request):
    """
    Параллельная оплата того же вида успела раньше: деньги этой операции возвращаются.
    Вызов банка — вне транзакции; при неудаче платёж остаётся «Требует проверки».
    """
    try:
        result = gateway.refund(payment.gateway_id or payment.external_id, payment.amount)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Сбой возврата повторного списания %s: %s", payment.pk, exc.__class__.__name__)
        result = None
    ok = isinstance(result, GatewayResult) and result.ok
    with transaction.atomic():
        payment = Payment.objects.select_for_update().get(pk=payment.pk)
        if ok and payment.status == Payment.Status.UNKNOWN:
            payment.status = Payment.Status.REFUNDED
            payment.save(update_fields=["status", "updated_at"])
            _log(actor, "payment.refund", payment, request)
    if ok:
        return ALREADY_PAID[payment.kind] + ". Повторное списание возвращено на карту"
    _log(actor, "payment.refund_failed", payment, request)
    return (
        ALREADY_PAID[payment.kind] + ". Банк не подтвердил возврат повторного списания — "
        "администратор проверит платёж и вернёт деньги"
    )


def _finish(gateway, payment, result, actor, request):
    """
    Фаза 3: результат банка сохраняется отдельной транзакцией.

    Ошибка для пользователя вызывается уже после выхода из транзакции:
    исключение внутри atomic() откатило бы статус «Ошибка» / «Требует проверки».
    """
    error = None
    duplicate = False
    with transaction.atomic():
        payment = Payment.objects.select_for_update().get(pk=payment.pk)
        if payment.status == Payment.Status.PAID:
            # Параллельный запрос с тем же ключом уже завершил оплату
            return payment
        if payment.status not in RETRYABLE:
            # Администратор уже разобрал платёж, пока ждали ответа банка
            if result.ok and payment.status == Payment.Status.ERROR:
                # Банк всё же подтвердил списание: платёж снова требует проверки
                payment.status = Payment.Status.UNKNOWN
                payment.gateway_id = (result.external_id or payment.external_id)[:64]
                payment.save(update_fields=["status", "gateway_id", "updated_at"])
                _log(actor, "payment.unknown", payment, request)
                error = PaymentError(UNCERTAIN_MESSAGE, retry_same_key=True)
            else:
                error = PaymentError(ALREADY_PROCESSED)
        elif result.ok:
            payment.status = Payment.Status.PAID
            payment.gateway_id = (result.external_id or payment.external_id)[:64]
            try:
                with transaction.atomic():
                    payment.save(update_fields=["status", "gateway_id", "updated_at"])
            except IntegrityError:
                # Деньги списаны, но этот вид уже оплачен другой операцией
                payment.status = Payment.Status.UNKNOWN
                payment.save(update_fields=["status", "gateway_id", "updated_at"])
                duplicate = True
            else:
                _log(actor, "payment.paid", payment, request)
        elif result.uncertain:
            payment.status = Payment.Status.UNKNOWN
            payment.save(update_fields=["status", "updated_at"])
            _log(actor, "payment.unknown", payment, request)
            error = PaymentError(UNCERTAIN_MESSAGE, retry_same_key=True)
        else:
            # Определённый отказ банка: статус записи не меняется, деньги не списаны
            payment.status = Payment.Status.ERROR
            payment.save(update_fields=["status", "updated_at"])
            _log(actor, "payment.error", payment, request)
            reason = (result.error or UNAVAILABLE_MESSAGE).rstrip(".")
            error = PaymentError(f"{reason}. Запись остаётся «Не оплачена», деньги не списаны")
    if duplicate:
        error = PaymentError(_refund_duplicate(gateway, payment, actor, request))
    if error is not None:
        raise error
    return payment


def pay(appointment, kind, card, actor, request=None, operation_id=None, method=Payment.Method.CARD):
    """
    Оплата записи через платёжный шлюз картой или через СБП (операция 6 руководства пользователя).

    card — gateway.Card (данные карты только в памяти); при method="sbp" не используется
    и может быть None. operation_id — идентификатор операции из скрытого поля формы.
    Возвращает успешный платёж или вызывает PaymentError.

    Три фазы: (1) транзакция — проверки и платёж «Не оплачена»; (2) вызов банка
    вне транзакции; (3) транзакция — итоговый статус платежа.
    """
    _check_kind(kind)
    if method not in Payment.Method.values:
        raise PaymentError(BAD_METHOD)
    if method == Payment.Method.SBP:
        card = None  # данные карты при оплате через СБП не передаются шлюзу
    elif card is None:
        raise PaymentError(NO_CARD)
    key = operation_key(appointment, kind, operation_id)
    gateway = get_gateway()
    if method == Payment.Method.SBP and not getattr(gateway, "supports_sbp", False):
        # Отказ до создания платежа и до обращения к банку: деньги не списаны
        raise PaymentError(SBP_UNAVAILABLE)
    payment, done = _start(appointment, kind, card, actor, key, method)
    if done:
        return payment
    result = _charge(gateway, payment, card, key)
    return _finish(gateway, payment, result, actor, request)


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
    _log(actor, "payment.mark_paid", payment, request)
    return payment


def refund(payment, actor, request=None):
    """
    Администратор оформляет возврат успешного платежа (только роль «Администратор»).

    Банку передаётся его идентификатор операции (gateway_id; у платежей, созданных
    до его появления, — external_id). Вызов банка выполняется вне транзакции,
    неудачный возврат фиксируется в журнале (payment.refund_failed).
    """
    _check_admin(actor, "Возврат оформляет только администратор")
    payment = Payment.objects.get(pk=payment.pk)
    if payment.status != Payment.Status.PAID:
        raise PaymentError("Возврат возможен только для оплаченного платежа")
    if not is_cash(payment):
        try:
            result = get_gateway().refund(payment.gateway_id or payment.external_id, payment.amount)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Сбой возврата платежа %s: %s", payment.pk, exc.__class__.__name__)
            result = None
        if not isinstance(result, GatewayResult) or not result.ok:
            _log(actor, "payment.refund_failed", payment, request)
            reason = (result.error if isinstance(result, GatewayResult) else "") or UNAVAILABLE_MESSAGE
            raise PaymentError(f"{reason.rstrip('.')}. Возврат не оформлен")
    with transaction.atomic():
        payment = Payment.objects.select_for_update().get(pk=payment.pk)
        if payment.status == Payment.Status.REFUNDED:
            # Параллельный запрос уже оформил возврат (банк защищён ключом идемпотентности)
            return payment
        if payment.status != Payment.Status.PAID:
            raise PaymentError("Возврат возможен только для оплаченного платежа")
        payment.status = Payment.Status.REFUNDED
        payment.save(update_fields=["status", "updated_at"])
        _log(actor, "payment.refund", payment, request)
    return payment


def resolve_unknown(payment, charged, actor, request=None):
    """
    Администратор разбирает платёж «Требует проверки» после сверки с банком:
    charged=True — деньги списаны, платёж «Оплачена»; False — не списаны, «Ошибка».
    """
    _check_admin(actor, "Проверку платежа выполняет только администратор")
    with transaction.atomic():
        payment = Payment.objects.select_for_update().get(pk=payment.pk)
        if not payment.needs_check:
            raise PaymentError("Платёж не требует проверки")
        if charged:
            payment.status = Payment.Status.PAID
            try:
                with transaction.atomic():
                    payment.save(update_fields=["status", "updated_at"])
            except IntegrityError:
                raise PaymentError(
                    f"{ALREADY_PAID[payment.kind]} другим платежом. Верните деньги по этому списанию "
                    "через банк и отметьте платёж «Не списано»"
                )
            _log(actor, "payment.resolve_paid", payment, request)
        else:
            payment.status = Payment.Status.ERROR
            payment.save(update_fields=["status", "updated_at"])
            _log(actor, "payment.resolve_error", payment, request)
    return payment
