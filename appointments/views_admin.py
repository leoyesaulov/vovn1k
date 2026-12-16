"""
Раздел администратора «Записи и оплаты» (ЛР №3, табл. 1.11; руководство пользователя, операция 10).

Администратор ищет записи по фамилии пациента, врачу, статусу, оплате и датам,
добавляет запись по телефону (выбирая пациента), изменяет и удаляет записи.
Добавление, изменение, удаление и восстановление выполняются функциями
сервисного слоя appointments.services (транзакция с блокировкой слота),
действия с оплатой — функциями payments.services. Все действия журналируются.
"""
from django import forms
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.template.defaultfilters import date as date_filter
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from accounts.decorators import role_required
from accounts.models import User
from catalog.models import Doctor, Service
from core.templatetags.ui import rub
from core.utils import parse_pk
from payments import services as payment_services
from payments.models import Payment
from schedule import services as schedule
from schedule.models import Slot

from . import services
from .models import Appointment

PAGE_SIZE = 20

PAYMENT_FILTER_CHOICES = [
    ("", "Все"),
    ("paid", "Оплачена"),
    ("unpaid", "Не оплачена"),
    ("refunded", "Возврат"),
    ("unknown", "Требует проверки"),
]


class DoctorChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return f"{obj.user.short_name} — {obj.specialty}"


class ClientChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        phone = f" · {obj.phone_display}" if obj.phone else ""
        return f"{obj.full_name}{phone}"


def _doctors(include=None, active_only=True):
    """
    Врачи для выпадающих списков. Для записи — только с активной учётной записью;
    include — врач редактируемой записи, который остаётся в списке, даже если его учётная запись отключена.
    """
    qs = Doctor.objects.select_related("user", "specialty")
    if active_only:
        cond = Q(user__is_active=True)
        if include is not None:
            cond |= Q(pk=getattr(include, "pk", include))
        qs = qs.filter(cond)
    return qs.order_by("user__last_name", "user__first_name")


class AppointmentFilterForm(forms.Form):
    """Строка фильтров над таблицей записей."""

    q = forms.CharField(
        label="Пациент", required=False, max_length=50,
        widget=forms.TextInput(attrs={"type": "search", "placeholder": "Фамилия", "maxlength": "50"}),
    )
    doctor = DoctorChoiceField(
        label="Врач", queryset=_doctors(active_only=False), required=False, empty_label="Все врачи"
    )
    status = forms.ChoiceField(
        label="Статус записи", required=False, choices=[("", "Все")] + Appointment.Status.choices
    )
    payment = forms.ChoiceField(label="Оплата", required=False, choices=PAYMENT_FILTER_CHOICES)
    date_from = forms.DateField(label="Дата с", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    date_to = forms.DateField(label="Дата по", required=False, widget=forms.DateInput(attrs={"type": "date"}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # В фильтре остаются и отключённые врачи: по ним нужно находить прошлые записи
        self.fields["doctor"].queryset = _doctors(active_only=False)

    def clean(self):
        data = super().clean()
        if data.get("date_from") and data.get("date_to") and data["date_from"] > data["date_to"]:
            self.add_error("date_to", "Дата «по» не может быть раньше даты «с»")
        return data

    def apply(self, qs):
        data = self.cleaned_data
        q = (data.get("q") or "").strip()
        if q:
            # SQLite сравнивает кириллицу с учётом регистра, поэтому ищем и вариант с заглавной буквы
            cond = Q(client__last_name__icontains=q) | Q(client__last_name__icontains=q[:1].upper() + q[1:].lower())
            digits = "".join(ch for ch in q if "0" <= ch <= "9")  # только ASCII-цифры
            if len(digits) >= 4:
                cond |= Q(client__phone__contains=digits)
            qs = qs.filter(cond)
        if data.get("doctor"):
            qs = qs.filter(slot__doctor=data["doctor"])
        if data.get("status"):
            qs = qs.filter(status=data["status"])
        paid = Payment.objects.filter(status=Payment.Status.PAID).values("appointment_id")
        refunded = Payment.objects.filter(status=Payment.Status.REFUNDED).values("appointment_id")
        unknown = Payment.objects.filter(status__in=payment_services.RETRYABLE).values("appointment_id")
        if data.get("payment") == "paid":
            qs = qs.filter(pk__in=paid)
        elif data.get("payment") == "unknown":
            qs = qs.filter(pk__in=unknown).exclude(pk__in=paid)
        elif data.get("payment") == "unpaid":
            qs = qs.exclude(pk__in=paid).exclude(pk__in=refunded).exclude(pk__in=unknown)
        elif data.get("payment") == "refunded":
            qs = qs.filter(pk__in=refunded).exclude(pk__in=paid)
        if data.get("date_from"):
            qs = qs.filter(slot__start_at__date__gte=data["date_from"])
        if data.get("date_to"):
            qs = qs.filter(slot__start_at__date__lte=data["date_to"])
        return qs


def free_slot_choices(doctor, current=None):
    """
    Свободные открытые слоты врача в пределах горизонта записи, сгруппированные по датам.

    current — слот редактируемой записи: он остаётся в списке, даже если уже прошёл.
    """
    busy = Appointment.objects.exclude(status=Appointment.Status.CANCELLED).values("slot_id")
    # То же окно, что у клиента и в services.book: по последний день горизонта включительно
    slots = schedule.bookable_slots(doctor).exclude(pk__in=busy)
    if current is not None:
        slots = Slot.objects.filter(Q(pk__in=slots.values("pk")) | Q(pk=current.pk))
    groups = {}
    for slot in slots.order_by("start_at"):
        start = timezone.localtime(slot.start_at)
        label = date_filter(start, "d.m.Y, l")
        text = date_filter(start, "H:i")
        if current is not None and slot.pk == current.pk:
            text += " (текущее время записи)"
        groups.setdefault(label, []).append((slot.pk, text))
    return [("", "Выберите время")] + list(groups.items())


class AdminAppointmentForm(forms.Form):
    """Форма «Добавить запись» / изменение записи администратором."""

    client = ClientChoiceField(
        label="Пациент", queryset=User.objects.none(), empty_label="Выберите пациента",
        error_messages={"required": "Выберите пациента", "invalid_choice": "Пациент не найден"},
    )
    doctor = DoctorChoiceField(
        label="Врач", queryset=Doctor.objects.none(), empty_label="Выберите врача",
        error_messages={"required": "Выберите врача", "invalid_choice": "Врач не найден"},
    )
    slot = forms.TypedChoiceField(
        label="Дата и время", coerce=int, choices=[("", "Сначала выберите врача")],
        error_messages={"required": "Выберите время приёма",
                        "invalid_choice": "Время недоступно — выберите другое свободное время"},
    )
    service = forms.ModelChoiceField(
        label="Услуга", queryset=Service.objects.none(), empty_label="Выберите услугу",
        error_messages={"required": "Выберите услугу", "invalid_choice": "Услуга недоступна у выбранного врача"},
    )
    comment = forms.CharField(
        label="Комментарий", required=False, max_length=services.COMMENT_MAX,
        widget=forms.Textarea(attrs={"rows": 3, "maxlength": services.COMMENT_MAX, "data-counter": ""}),
    )

    def __init__(self, *args, appointment=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.appointment = appointment
        self.fields["doctor"].queryset = _doctors(include=appointment.slot.doctor_id if appointment else None)
        if appointment is not None:
            # Пациент записи не меняется — при необходимости создаётся новая запись
            del self.fields["client"]
        else:
            self.fields["client"].queryset = User.objects.filter(
                role=User.Role.CLIENT, is_active=True
            ).order_by("last_name", "first_name", "middle_name")
        doctor = self._selected_doctor()
        self.doctor = doctor
        if doctor is None:
            self.fields["service"].empty_label = "Сначала выберите врача"
        if doctor is not None:
            current = appointment.slot if appointment is not None and appointment.slot.doctor_id == doctor.pk else None
            self.fields["slot"].choices = free_slot_choices(doctor, current)
            self.fields["service"].queryset = doctor.services.order_by("name")
            self.fields["service"].label_from_instance = lambda s: f"{s.name} — {rub(s.price)}"

    def _selected_doctor(self):
        raw = self.data.get("doctor") if self.is_bound else self.initial.get("doctor")
        pk = parse_pk(getattr(raw, "pk", raw))
        if pk is None:
            return None
        return self.fields["doctor"].queryset.filter(pk=pk).first()


def _safe_next(request, fallback="appointments:admin_list"):
    target = request.POST.get("next") or request.GET.get("next") or ""
    if target and url_has_allowed_host_and_scheme(target, {request.get_host()}, request.is_secure()):
        return target
    return reverse(fallback)


@role_required("admin")
def admin_list(request):
    """Таблица записей с фильтрами, метками статусов и действиями администратора."""
    form = AppointmentFilterForm(request.GET or None)
    qs = (
        Appointment.objects.select_related("client", "slot__doctor__user", "slot__doctor__specialty", "service")
        .prefetch_related("payments")
        .order_by("-slot__start_at", "-pk")
    )
    if form.is_bound and form.is_valid():
        qs = form.apply(qs)
    page = Paginator(qs, PAGE_SIZE).get_page(request.GET.get("page"))
    rows = []
    for appt in page:
        payments = list(appt.payments.all())
        paid = [p for p in payments if p.status == Payment.Status.PAID]
        paid_kinds = {p.kind for p in paid}
        # Вид оплаты с незавершённой операцией («Требует проверки») отметить оплаченным нельзя
        pending_kinds = {p.kind for p in payments if p.status in payment_services.RETRYABLE}
        unpaid = [] if appt.status == Appointment.Status.CANCELLED else [
            {"kind": value, "label": label.lower(), "amount": payment_services.amount_for(appt, value)}
            for value, label in Payment.Kind.choices if value not in paid_kinds | pending_kinds
        ]
        rows.append({
            "appointment": appt,
            "payment_state": payment_services.payment_state(appt),
            "paid": paid,
            "paid_labels": ", ".join(p.get_kind_display().lower() for p in sorted(paid, key=lambda p: p.kind != "service")),
            "unpaid": unpaid,
            "can_cancel": appt.status != Appointment.Status.CANCELLED and not paid and not pending_kinds,
            "can_edit": appt.status != Appointment.Status.CANCELLED,
        })
    return render(request, "appointments/admin/list.html", {
        "title": "Администратор: записи и оплаты",
        "form": form,
        "page": page,
        # Номера страниц ‹ 1 2 3 … 9 › (макет p13)
        "page_range": page.paginator.get_elided_page_range(page.number, on_each_side=2, on_ends=1),
        "rows": rows,
        # Фильтр по датам свёрнут под «Период приёма» и раскрыт, если даты заданы или введены с ошибкой
        "period_open": bool(request.GET.get("date_from") or request.GET.get("date_to")),
        "filtered": bool(request.GET.get("q") or request.GET.get("doctor") or request.GET.get("status")
                         or request.GET.get("payment") or request.GET.get("date_from") or request.GET.get("date_to")),
    })


def _render_form(request, form, appointment=None):
    return render(request, "appointments/admin/form.html", {
        "title": "Изменение записи" if appointment else "Добавить запись",
        "form": form,
        "appointment": appointment,
        "next": _safe_next(request),
    })


@role_required("admin")
def appointment_new(request):
    """«Добавить запись»: запись пациента по телефону (операция 10, шаг 3)."""
    if request.method == "POST" and "reload" not in request.POST:
        form = AdminAppointmentForm(request.POST)
        if form.is_valid():
            data = form.cleaned_data
            try:
                appt = services.book(
                    data["client"], data["slot"], data["service"].pk, data["comment"],
                    request=request, actor=request.user,
                )
            except services.BookingError as exc:
                form.add_error(None, str(exc))
            else:
                messages.success(request, f"Запись №{appt.pk} создана: {appt.client.short_name}, "
                                          f"{date_filter(timezone.localtime(appt.slot.start_at), 'd.m.Y H:i')}")
                return redirect(_safe_next(request))
    elif request.method == "POST":
        # Выбран другой врач: показываем его свободное время и услуги без проверки формы
        form = AdminAppointmentForm(initial=request.POST.dict())
    else:
        form = AdminAppointmentForm(initial={k: request.GET[k] for k in ("client", "doctor") if request.GET.get(k)})
    return _render_form(request, form)


@role_required("admin")
def appointment_edit(request, pk):
    """Изменение записи администратором (в том числе перенос оплаченной записи)."""
    appt = get_object_or_404(
        Appointment.objects.select_related("client", "slot__doctor__user", "service"), pk=pk
    )
    if appt.status == Appointment.Status.CANCELLED:
        messages.error(request, f"Запись №{appt.pk} отменена — её нельзя изменить")
        return redirect(_safe_next(request))
    if request.method == "POST" and "reload" not in request.POST:
        form = AdminAppointmentForm(request.POST, appointment=appt)
        if form.is_valid():
            data = form.cleaned_data
            try:
                services.change(
                    appt, data["slot"], data["service"].pk, data["comment"], actor=request.user, request=request
                )
            except services.BookingError as exc:
                form.add_error(None, str(exc))
            else:
                messages.success(request, f"Запись №{appt.pk} изменена")
                return redirect(_safe_next(request))
    elif request.method == "POST":
        form = AdminAppointmentForm(initial=request.POST.dict(), appointment=appt)
    else:
        form = AdminAppointmentForm(appointment=appt, initial={
            "doctor": appt.slot.doctor_id, "slot": appt.slot_id, "service": appt.service_id, "comment": appt.comment,
        })
    return _render_form(request, form, appt)


@role_required("admin")
@require_POST
def appointment_cancel(request, pk):
    """Значок «Удалить»: статус «Отменена», время освобождается. Для оплаченных записей недоступен."""
    appt = get_object_or_404(Appointment, pk=pk)
    with transaction.atomic():
        locked = Appointment.objects.select_for_update().get(pk=appt.pk)
        if locked.is_paid:
            messages.error(request, f"Запись №{pk} оплачена — удалить её нельзя. Сначала оформите возврат")
            return redirect(_safe_next(request))
        if locked.status == Appointment.Status.CANCELLED:
            messages.info(request, f"Запись №{pk} уже удалена")
            return redirect(_safe_next(request))
        try:
            services.cancel(locked, actor=request.user, request=request)
        except services.BookingError as exc:
            messages.error(request, f"Запись №{pk} не удалена: {exc}")
            return redirect(_safe_next(request))
    undo = reverse("payments:admin_appointment_restore", args=[pk])
    messages.success(request, f"Запись №{pk} удалена", extra_tags=f"undo:{undo}")
    return redirect(_safe_next(request))


@role_required("admin")
@require_POST
def appointment_restore(request, pk):
    """Кнопка «Отменить» в сообщении об удалении: восстановление, если время ещё свободно."""
    appt = get_object_or_404(Appointment, pk=pk)
    try:
        services.restore(appt, actor=request.user, request=request)
    except services.BookingError as exc:
        messages.error(request, f"Запись №{pk} не восстановлена: {exc}")
    else:
        messages.success(request, f"Запись №{pk} восстановлена")
    return redirect(_safe_next(request))
