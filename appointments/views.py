"""
Страницы модуля «Записи»:
  * «Запись на приём» — создание и изменение записи клиентом (ЛР №3, табл. 1.5);
  * «Мои записи» — записи клиента по вкладкам, удаление с возможностью отмены (табл. 1.6);
  * «Записи пациентов» — записи к врачу, перенос и отмена (табл. 1.10).

Каждое представление проверяет роль (role_required), выборки ограничены
текущим пользователем, все изменения выполняются только методом POST.
"""
from datetime import time, timedelta
from urllib.parse import urlencode

from django.contrib import messages
from django.core.paginator import Paginator
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from accounts.decorators import role_required
from catalog.models import Doctor
from core.utils import parse_pk
from schedule import services as schedule
from schedule.models import Slot
from schedule.views import BOOKING_DRAFT_KEY

from . import services
from .forms import BookingForm, RescheduleForm
from .models import Appointment

# Ключ сессии: записи, удалённые в этой сессии, которые можно вернуть кнопкой «Отменить»
UNDO_KEY = "appointments_undo"


def _when(slot):
    local = timezone.localtime(slot.start_at)
    return f"{local:%d.%m.%Y} в {local:%H:%M}"


def _alternatives(doctor, day, exclude_id=None):
    """Другое свободное время того же дня — подсказка после «Время уже занято» (по итогам ЛР №6)."""
    if doctor is None or day is None:
        return []
    return [s for s in schedule.free_slots(doctor, day) if s.pk != exclude_id]


def _initial_from_post(data):
    """Начальные значения формы из отправленных данных (обновление списков без сохранения)."""
    return {name: data.get(name, "") for name in ("doctor", "service", "date", "slot", "comment")}


# --- Клиент: «Мои записи» ------------------------------------------------------

# Вкладки «Мои записи» (макет p08): ?tab=upcoming|past|cancelled
MY_TABS = (
    ("upcoming", "Предстоящие"),
    ("past", "Прошедшие"),
    ("cancelled", "Отменённые"),
)
MY_EMPTY = {
    "upcoming": "Предстоящих записей нет.",
    "past": "Прошедших записей нет.",
    "cancelled": "Отменённых записей нет.",
}


def _my_tab(appt, now):
    if not appt.is_active:
        return "cancelled"
    return "upcoming" if appt.slot.start_at >= now else "past"


@role_required("client")
def my(request):
    """«Мои записи»: вкладки «Предстоящие (N) | Прошедшие | Отменённые»."""
    tab = request.GET.get("tab") or "upcoming"
    if tab not in dict(MY_TABS):
        tab = "upcoming"
    all_items = list(
        Appointment.objects.filter(client=request.user)
        .select_related("slot__doctor__user", "slot__doctor__specialty", "service")
        .prefetch_related("payments")
    )
    now = timezone.now()
    groups = {key: [] for key, _ in MY_TABS}
    for a in all_items:
        groups[_my_tab(a, now)].append(a)
    # Предстоящие — ближайшие сверху; прошедшие и отменённые — последние сверху
    items = sorted(groups[tab], key=lambda a: a.slot.start_at, reverse=tab != "upcoming")
    for a in items:
        a.can_edit = a.is_active and a.slot.start_at >= now
        a.can_delete = a.can_edit and not a.is_paid
        # «Оплатить» ведёт к оплате услуги (на странице оплаты можно выбрать и приём)
        a.can_pay = a.is_active and not a.is_service_paid
    tabs = [
        {
            "key": key,
            "label": f"{label} ({len(groups[key])})" if key == "upcoming" else label,
            "count": len(groups[key]),
            "active": key == tab,
        }
        for key, label in MY_TABS
    ]
    return render(request, "appointments/my.html", {
        "title": "Мои записи",
        "tab": tab,
        "tabs": tabs,
        "items": items,
        "empty_text": MY_EMPTY[tab],
    })


# --- Клиент: «Запись на приём» --------------------------------------------------

@role_required("client")
def new(request):
    """Создание записи. Поля «Врач», «Услуга», «Дата», «Время» подставляются из расписания."""
    if request.method == "POST":
        return _save_booking(request, None)

    initial = {}
    slot_id = parse_pk(request.GET.get("slot"))
    service_id = parse_pk(request.GET.get("service"))
    doctor_id = parse_pk(request.GET.get("doctor"))
    slot = Slot.objects.select_related("doctor").filter(pk=slot_id).first() if slot_id is not None else None
    if slot is not None:
        initial.update(doctor=slot.doctor_id, date=timezone.localtime(slot.start_at).date())
        if services.is_free(slot):
            initial["slot"] = slot.pk
        else:
            messages.warning(request, "Выбранное время уже занято. Выберите другое свободное время.")
    elif doctor_id is not None:
        initial["doctor"] = doctor_id
    date = schedule.parse_date(request.GET.get("date"))
    if date and "date" not in initial:
        initial["date"] = date
    if service_id is not None:
        initial["service"] = service_id
    # Комментарий, введённый на странице расписания, хранится в сессии
    draft = request.session.get(BOOKING_DRAFT_KEY)
    if draft and slot is not None and draft.get("slot") == slot.pk:
        initial["comment"] = draft.get("comment", "")
    form = BookingForm(initial=initial)
    return _render_booking(request, form, None)


@role_required("client")
def edit(request, pk):
    """Изменение своей записи; чужая запись — 404 (защита от перебора идентификаторов)."""
    appt = get_object_or_404(
        Appointment.objects.select_related("slot__doctor__user", "service"), pk=pk, client=request.user
    )
    if not appt.is_active:
        messages.error(request, "Отменённую запись изменить нельзя.")
        return redirect("appointments:my")
    if appt.slot.start_at < timezone.now():
        messages.error(request, "Прошедшую запись изменить нельзя.")
        return redirect("appointments:my")
    if request.method == "POST":
        return _save_booking(request, appt)
    form = BookingForm(
        initial={
            "doctor": appt.slot.doctor_id,
            "service": appt.service_id,
            "date": timezone.localtime(appt.slot.start_at).date(),
            "slot": appt.slot_id,
            "comment": appt.comment,
        },
        current_slot=appt.slot,
    )
    return _render_booking(request, form, appt)


def _save_booking(request, appt):
    current_slot = appt.slot if appt else None
    # Без JavaScript: кнопка «Показать время» или выбор подсказанного времени — только обновить форму
    if "refresh" in request.POST or "pick" in request.POST:
        initial = _initial_from_post(request.POST)
        if "pick" in request.POST:
            initial["slot"] = request.POST.get("pick")
        form = BookingForm(initial=initial, current_slot=current_slot)
        return _render_booking(request, form, appt)

    form = BookingForm(request.POST, current_slot=current_slot)
    alternatives = None
    if form.is_valid():
        data = form.cleaned_data
        try:
            if appt is None:
                saved = services.book(
                    request.user, data["slot"], data["service"].pk, data["comment"], request=request
                )
                request.session.pop(BOOKING_DRAFT_KEY, None)
                messages.success(request, f"Запись создана: {saved.doctor.user.short_name}, {_when(saved.slot)}.")
            else:
                saved = services.change(
                    appt, data["slot"], data["service"].pk, data["comment"], actor=request.user, request=request
                )
                messages.success(request, f"Запись изменена: {saved.doctor.user.short_name}, {_when(saved.slot)}.")
            return redirect("appointments:my")
        except services.BookingError as exc:
            form.add_error(None, str(exc))
            alternatives = _alternatives(form.doctor_obj, form.day, exclude_id=data["slot"])
    elif "slot" in form.errors:
        alternatives = _alternatives(form.doctor_obj, form.day)
    return _render_booking(request, form, appt, alternatives)


def _summary(form, appt=None, doctor=None):
    """
    «Сводка записи» (макет p07): врач, услуга, дата и время, стоимость —
    по текущему состоянию формы. В браузере сводку обновляет booking.js.
    """
    doctor = doctor or form.doctor_obj
    service = None
    if "service" in form.fields:
        service_id = parse_pk(form._raw("service"))
        if service_id is not None and doctor is not None:
            service = doctor.services.filter(pk=service_id).first()
    elif appt is not None:
        service = appt.service
    slot = None
    slot_id = parse_pk(form._raw("slot"))
    if slot_id is not None and doctor is not None:
        slot = Slot.objects.filter(pk=slot_id, doctor=doctor).first()
    if slot is not None:
        local = timezone.localtime(slot.start_at)
        when = f"{local:%d.%m.%Y}, {local:%H:%M}"
    elif form.day is not None:
        when = f"{form.day:%d.%m.%Y}"
    else:
        when = ""
    price = None
    if service is not None:
        # Цена записи зафиксирована при записи; при смене услуги — цена новой услуги
        price = appt.price if appt is not None and appt.service_id == service.pk else service.price
    return {
        "doctor": doctor.user.short_name if doctor is not None else "",
        "service": service.name if service is not None else "",
        "when": when,
        "price": price,
    }


def _render_booking(request, form, appt, alternatives=None):
    paid = appt is not None and appt.is_paid
    return render(request, "appointments/form.html", {
        "title": f"Редактирование записи №{appt.pk}" if appt else "Запись на приём",
        "form": form,
        "appointment": appt,
        "is_paid": paid,
        "summary": _summary(form, appt),
        "alternatives": alternatives,
        "options_url": reverse("appointments:options"),
        "today": schedule.today(),
        "horizon": schedule.horizon_date(),
    })


@role_required("client")
@require_POST
def delete(request, pk):
    """«Удалить»: запись получает статус «Отменена», сообщение с кнопкой «Отменить»."""
    appt = get_object_or_404(Appointment, pk=pk, client=request.user)
    if not appt.is_active:
        messages.info(request, "Запись уже отменена.")
        return redirect("appointments:my")
    if appt.slot.start_at < timezone.now():
        messages.error(request, "Прошедшую запись удалить нельзя.")
        return redirect("appointments:my")
    previous = appt.status
    try:
        services.cancel(appt, request.user, request)
    except services.BookingError as exc:
        messages.error(request, str(exc))
        return redirect("appointments:my")
    undo = dict(request.session.get(UNDO_KEY, {}))
    undo[str(appt.pk)] = previous
    request.session[UNDO_KEY] = undo
    messages.success(request, "Запись удалена", extra_tags="undo:" + reverse("appointments:restore", args=[appt.pk]))
    return redirect("appointments:my")


@role_required("client")
@require_POST
def restore(request, pk):
    """Кнопка «Отменить» в сообщении «Запись удалена»: возврат записи, если время ещё свободно."""
    appt = get_object_or_404(Appointment, pk=pk, client=request.user)
    undo = dict(request.session.get(UNDO_KEY, {}))
    if str(appt.pk) not in undo:
        # Вернуть можно только запись, удалённую самим клиентом в этой сессии
        messages.error(request, "Эту запись нельзя восстановить. Создайте новую запись.")
        return redirect("appointments:my")
    try:
        services.restore(appt, request.user, request, status=undo[str(appt.pk)])
    except services.BookingError as exc:
        messages.error(request, f"Не удалось восстановить запись: {str(exc).lower()}. Выберите другое время.")
    else:
        messages.success(request, f"Запись восстановлена: {_when(appt.slot)}.")
    undo.pop(str(appt.pk), None)
    request.session[UNDO_KEY] = undo
    return redirect("appointments:my")


@role_required("client", "doctor", "admin")
@require_GET
def options(request):
    """
    JSON для зависимых списков формы: услуги врача, свободное время на дату
    и ближайшие даты со свободным временем. Данные те же, что на странице расписания.
    """
    doctor_id = parse_pk(request.GET.get("doctor"))
    doctor = Doctor.objects.filter(pk=doctor_id, user__is_active=True).first() if doctor_id is not None else None
    if doctor is None:
        return JsonResponse({"services": [], "slots": [], "dates": []})
    day = schedule.parse_date(request.GET.get("date"))
    slots = []
    if day is not None and schedule.today() <= day <= schedule.horizon_date():
        slots = [
            {"id": s.pk, "time": timezone.localtime(s.start_at).strftime("%H:%M")}
            for s in schedule.free_slots(doctor, day)
        ]
    dates = []
    for s in schedule.free_slots(doctor).only("start_at"):
        d = timezone.localtime(s.start_at).date().isoformat()
        if d not in dates:
            dates.append(d)
    return JsonResponse({
        "services": [
            {"id": s.pk, "name": s.name, "price": f"{int(s.price):,}".replace(",", " ") + " ₽"}
            for s in doctor.services.all()
        ],
        "slots": slots,
        "dates": dates[:60],
    })


# --- Врач: «Записи пациентов» -------------------------------------------------

def _doctor_of(user):
    doctor = Doctor.objects.select_related("user").filter(user=user).first()
    if doctor is None:
        raise Http404("Профиль врача не найден")
    return doctor


DOCTOR_PAGE_SIZE = 10


@role_required("doctor")
def doctor_list(request):
    """
    Записи к врачу: фильтр по дате (по умолчанию сегодня) или все предстоящие,
    по статусу и по фамилии пациента; по 10 записей на странице.
    """
    doctor = _doctor_of(request.user)
    scope = request.GET.get("scope") or "day"
    day = schedule.parse_date(request.GET.get("date")) or schedule.today()
    status = request.GET.get("status") or ""
    patient = (request.GET.get("patient") or "").strip()[:100]
    qs = (
        Appointment.objects.filter(slot__doctor=doctor)
        .select_related("client", "service", "slot")
        .prefetch_related("payments")
        .order_by("slot__start_at")
    )
    if scope == "upcoming":
        qs = qs.filter(slot__start_at__gte=timezone.now())
    else:
        scope = "day"
        qs = qs.filter(
            slot__start_at__gte=schedule.aware(day, time(0, 0)),
            slot__start_at__lt=schedule.aware(day + timedelta(days=1), time(0, 0)),
        )
    if status in Appointment.Status.values:
        qs = qs.filter(status=status)
    else:
        status = ""
    if patient:
        qs = qs.filter(client__last_name__icontains=patient)
    page = Paginator(qs, DOCTOR_PAGE_SIZE).get_page(request.GET.get("page"))
    now = timezone.now()
    items = list(page.object_list)
    for a in items:
        a.can_manage = a.is_active and a.slot.start_at >= now
        # Оплаченную запись отменяет только администратор, оформив возврат
        a.can_cancel = a.can_manage and not a.is_paid
    # Параметры фильтра без номера страницы — для ссылок «предыдущий/следующий день»
    keep = urlencode({k: v for k, v in (("status", status), ("patient", patient)) if v})
    return render(request, "appointments/doctor_list.html", {
        "title": "Записи пациентов",
        "doctor": doctor,
        "items": items,
        "page": page,
        "page_range": page.paginator.get_elided_page_range(page.number, on_each_side=2, on_ends=1),
        "ellipsis": Paginator.ELLIPSIS,
        "day": day,
        "scope": scope,
        "status": status,
        "patient": patient,
        "keep": keep,
        "statuses": Appointment.Status.choices,
        "day_label": schedule.day_label(day),
        "prev_day": day - timedelta(days=1),
        "next_day": day + timedelta(days=1),
        "today": schedule.today(),
    })


def _doctor_back_url(request, appt=None):
    """Возврат к списку врача на тот же день (или на день записи)."""
    day = schedule.parse_date(request.POST.get("back_date") or request.GET.get("back_date"))
    if day is None and appt is not None:
        day = timezone.localtime(appt.slot.start_at).date()
    params = {"date": day.isoformat()} if day else {}
    return reverse("appointments:doctor_list") + ("?" + urlencode(params) if params else "")


@role_required("doctor")
def doctor_edit(request, pk):
    """«Изменить»: перенос записи пациента на другое свободное время врача; статус — «Изменена»."""
    doctor = _doctor_of(request.user)
    appt = get_object_or_404(
        Appointment.objects.select_related("client", "service", "slot"), pk=pk, slot__doctor=doctor
    )
    if not appt.is_active or appt.slot.start_at < timezone.now():
        messages.error(request, "Изменить можно только предстоящую неотменённую запись.")
        return redirect(_doctor_back_url(request, appt))
    alternatives = None
    if request.method == "POST" and "refresh" not in request.POST and "pick" not in request.POST:
        form = RescheduleForm(request.POST, doctor=doctor, current_slot=appt.slot)
        if form.is_valid():
            try:
                saved = services.change(
                    appt, form.cleaned_data["slot"], appt.service_id, appt.comment,
                    actor=request.user, request=request,
                )
            except services.BookingError as exc:
                form.add_error(None, str(exc))
                alternatives = _alternatives(doctor, form.day, exclude_id=form.cleaned_data["slot"])
            else:
                messages.success(request, f"Запись перенесена: {appt.client.short_name}, {_when(saved.slot)}.")
                return redirect(
                    reverse("appointments:doctor_list") + "?" + urlencode(
                        {"date": timezone.localtime(saved.slot.start_at).date().isoformat()}
                    )
                )
    elif request.method == "POST":
        initial = {"date": request.POST.get("date", ""), "slot": request.POST.get("pick") or request.POST.get("slot", "")}
        form = RescheduleForm(initial=initial, doctor=doctor, current_slot=appt.slot)
    else:
        form = RescheduleForm(
            initial={"date": timezone.localtime(appt.slot.start_at).date(), "slot": appt.slot_id},
            doctor=doctor, current_slot=appt.slot,
        )
    return render(request, "appointments/doctor_edit.html", {
        "title": f"Изменение записи №{appt.pk}",
        "form": form,
        "appointment": appt,
        "doctor": doctor,
        "summary": _summary(form, appt, doctor=doctor),
        "alternatives": alternatives,
        "options_url": reverse("appointments:options"),
        "back_url": _doctor_back_url(request, appt),
        "back_date": request.POST.get("back_date") or request.GET.get("back_date") or "",
        "today": schedule.today(),
        "horizon": schedule.horizon_date(),
    })


@role_required("doctor")
@require_POST
def doctor_cancel(request, pk):
    """«Отменить»: статус «Отменена», время освобождается."""
    doctor = _doctor_of(request.user)
    appt = get_object_or_404(Appointment.objects.select_related("client", "slot"), pk=pk, slot__doctor=doctor)
    if not appt.is_active:
        messages.info(request, "Запись уже отменена.")
    elif appt.slot.start_at < timezone.now():
        messages.error(request, "Прошедшую запись отменить нельзя.")
    else:
        try:
            services.cancel(appt, request.user, request)
        except services.BookingError as exc:
            messages.error(request, f"Запись {appt.client.short_name} на {_when(appt.slot)} не отменена. {exc}.")
        else:
            messages.success(
                request, f"Запись {appt.client.short_name} на {_when(appt.slot)} отменена, время освободилось."
            )
    return redirect(_doctor_back_url(request, appt))
