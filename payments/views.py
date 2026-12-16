"""
Представления модуля оплаты.

  * «Оплата» — клиент оплачивает собственную запись (ЛР №3, табл. 1.7);
  * действия администратора со значком «Оплата» на странице «Записи и оплаты»:
    «Отметить оплаченной» и «Оформить возврат» (ЛР №3, табл. 1.11, п. 7),
    а также проверка платежей «Требует проверки»: «Списание подтверждено» / «Не списано».
"""
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST

from accounts.decorators import role_required
from appointments.models import Appointment
from core.templatetags.ui import rub

from . import services
from .forms import PaymentForm
from .models import Payment


def _available_kinds(appointment):
    paid = services.paid_kinds(appointment)
    return [kind for kind in Payment.Kind.values if kind not in paid]


def _already_done(appointment, data):
    """Проведена ли уже операция с идентификатором из формы."""
    operation_id, kind = data.get("operation_id", ""), data.get("kind", "")
    if not services.OPERATION_RE.match(operation_id) or kind not in Payment.Kind.values:
        return False
    key = services.operation_key(appointment, kind, operation_id)
    return any(p.external_id == key and p.status == Payment.Status.PAID for p in appointment.payments.all())


# Поля карты, которые нельзя показывать в отчётах об ошибках и возвращать в форму
CARD_SECRET_FIELDS = ("card_number", "cvc")


@sensitive_post_parameters("card_number", "cvc", "expiry", "holder")
@never_cache
@role_required("client")
def pay(request, appointment_id):
    """Страница «Оплата»: только своя запись, иначе 404 (защита от подмены номера в адресе)."""
    appointment = get_object_or_404(
        Appointment.objects.select_related("slot__doctor__user", "slot__doctor__specialty", "service")
        .prefetch_related("payments"),
        pk=appointment_id,
        client=request.user,
    )
    if request.method == "POST" and _already_done(appointment, request.POST):
        # Повторная отправка формы с тем же идентификатором операции (двойной щелчок):
        # второй платёж не создаётся, клиент видит результат первой операции
        messages.success(request, "Оплата уже выполнена. Статус записи — «Оплачена».")
        return redirect("appointments:my")
    if appointment.status == Appointment.Status.CANCELLED:
        messages.error(request, "Отменённую запись оплатить нельзя")
        return redirect("appointments:my")
    available = _available_kinds(appointment)
    if not available:
        messages.info(request, "Запись уже оплачена")
        return redirect("appointments:my")

    if request.method == "POST":
        form = PaymentForm(request.POST, available_kinds=available)
        if form.is_valid():
            kind = form.cleaned_data["kind"]
            try:
                # При оплате через СБП form.card() — None: данные карты шлюзу не передаются
                services.pay(
                    appointment, kind, form.card(), actor=request.user, request=request,
                    operation_id=form.cleaned_data["operation_id"], method=form.cleaned_data["method"],
                )
            except services.PaymentError as exc:
                # Номер карты и CVC не возвращаются в форму. Новый идентификатор операции —
                # только если прежняя операция завершена; при неизвестном результате
                # повтор идёт с тем же ключом, и банк не спишет деньги дважды
                data = request.POST.copy()
                for name in CARD_SECRET_FIELDS:
                    data.pop(name, None)
                if not exc.retry_same_key:
                    data["operation_id"] = services.new_operation_id()
                form = PaymentForm(data, available_kinds=_available_kinds(appointment))
                form.errors.clear()
                form.add_error(None, str(exc))
            else:
                label = "Услуга оплачена" if kind == Payment.Kind.SERVICE else "Приём оплачен"
                messages.success(
                    request, f"Оплата выполнена: {label.lower()}, {rub(services.amount_for(appointment, kind))}. "
                             f"Статус записи — «Оплачена»."
                )
                return redirect("appointments:my")
    else:
        form = PaymentForm(
            initial={
                "kind": available[0], "method": Payment.Method.CARD, "operation_id": services.new_operation_id(),
            },
            available_kinds=available,
        )

    kind_value = form["kind"].value() or available[0]
    amounts = {kind: services.amount_for(appointment, kind) for kind in Payment.Kind.values}
    kinds = [
        {
            "value": value,
            "label": label,
            "amount": amounts[value],
            "paid": value not in available,
            "checked": value == kind_value,
        }
        for value, label in Payment.Kind.choices
    ]
    return render(request, "payments/pay.html", {
        "title": "Оплата",
        "appointment": appointment,
        "form": form,
        "kinds": kinds,
        "amount": amounts.get(kind_value, amounts[available[0]]),
        # Свежий запрос: платежи записи были загружены (prefetch) до попытки оплаты
        "awaiting_check": appointment.payments.filter(status__in=services.RETRYABLE).exists(),
    })


def _back(request):
    """Возврат на список администратора с сохранением фильтров."""
    target = request.POST.get("next", "")
    if target and url_has_allowed_host_and_scheme(target, {request.get_host()}, request.is_secure()):
        return redirect(target)
    return redirect("appointments:admin_list")


@role_required("admin")
@require_POST
def admin_mark_paid(request, appointment_id):
    """«Отметить оплаченной» — оплата принята в кассе клиники."""
    appointment = get_object_or_404(Appointment, pk=appointment_id)
    kind = request.POST.get("kind", Payment.Kind.SERVICE)
    try:
        payment = services.mark_paid(appointment, kind, actor=request.user, request=request)
    except services.PaymentError as exc:
        messages.error(request, f"Запись №{appointment.pk}: {exc}")
    else:
        messages.success(
            request, f"Запись №{appointment.pk} отмечена оплаченной ({payment.get_kind_display().lower()}, "
                     f"{rub(payment.amount)})"
        )
    return _back(request)


@role_required("admin")
@require_POST
def admin_refund(request, payment_id):
    """«Оформить возврат» по успешному платежу."""
    payment = get_object_or_404(Payment, pk=payment_id)
    try:
        services.refund(payment, actor=request.user, request=request)
    except services.PaymentError as exc:
        messages.error(request, f"Запись №{payment.appointment_id}: {exc}")
    else:
        messages.success(
            request, f"Возврат оформлен: запись №{payment.appointment_id}, "
                     f"{payment.get_kind_display().lower()}, {rub(payment.amount)}"
        )
    return _back(request)


@role_required("admin")
@require_POST
def admin_resolve(request, payment_id):
    """Проверка платежа «Требует проверки» после сверки с банком: списание подтверждено или нет."""
    payment = get_object_or_404(Payment, pk=payment_id)
    charged = request.POST.get("charged") == "1"
    try:
        services.resolve_unknown(payment, charged, actor=request.user, request=request)
    except services.PaymentError as exc:
        messages.error(request, f"Запись №{payment.appointment_id}: {exc}")
    else:
        result = "списание подтверждено, платёж оплачен" if charged else "деньги не списаны, платёж закрыт"
        messages.success(
            request, f"Запись №{payment.appointment_id}, {payment.get_kind_display().lower()}, "
                     f"{rub(payment.amount)}: {result}"
        )
    return _back(request)
