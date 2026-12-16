"""
Страницы модуля «Расписание»:
  * «Расписание врача» — просмотр недели, выбор дня, слота и услуги (ЛР №3, табл. 1.4);
  * «Врач: расписание» — сетка недели, открытие и закрытие слотов, время приёма (табл. 1.9).
"""
from datetime import timedelta
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from accounts.decorators import role_required
from appointments.services import COMMENT_MAX, is_free
from catalog.models import Doctor
from core.utils import parse_pk

from . import services
from .models import Slot

# Ключ сессии, в котором хранится выбор на странице расписания до входа в систему
BOOKING_DRAFT_KEY = "booking_draft"


def _week_from_request(request):
    return services.clamp_week(services.parse_date(request.GET.get("week") or request.POST.get("week")))


def _schedule_url(doctor, week=None, day=None, service=None):
    url = reverse("schedule:doctor_schedule", args=[doctor.pk])
    params = {}
    if week:
        params["week"] = week.isoformat()
    if day:
        params["day"] = day.isoformat()
    if service:
        params["service"] = service
    return url + ("?" + urlencode(params) if params else "")


def doctor_schedule(request, doctor_id):
    """«Расписание врача»: доступна всем, записаться может только клиент."""
    doctor = get_object_or_404(
        Doctor.objects.select_related("user", "specialty").prefetch_related("services"),
        pk=doctor_id,
        user__is_active=True,
    )
    if request.method == "POST":
        return _start_booking(request, doctor)

    week = _week_from_request(request)
    days = services.client_week(doctor, week)
    # Выбранный день: из адреса, иначе первый день недели со свободным временем
    selected = services.parse_date(request.GET.get("day"))
    if selected not in [d["date"] for d in days]:
        selected = next((d["date"] for d in days if d["free_count"]), None)
        if selected is None:
            selected = max(days[0]["date"], services.today())
    current_day = next(d for d in days if d["date"] == selected)

    first_week = services.week_start(services.today())
    last_week = services.week_start(services.horizon_date())
    doctor_services = list(doctor.services.all())
    service_id = request.GET.get("service") or ""
    selected_service = next((s for s in doctor_services if str(s.pk) == service_id), None)
    if selected_service is None and doctor_services:
        selected_service = doctor_services[0]

    user = request.user
    can_book = not user.is_authenticated or user.role == "client"
    context = {
        "title": f"Расписание: {doctor.user.short_name}",
        "doctor": doctor,
        "week": week,
        "week_label": services.week_label(week),
        "prev_week": week - timedelta(days=7) if week > first_week else None,
        "next_week": week + timedelta(days=7) if week < last_week else None,
        "days": days,
        "current_day": current_day,
        "selected_day_label": services.day_label(selected),
        "summary_date": services.summary_day_label(selected),
        "doctor_services": doctor_services,
        "selected_service": selected_service,
        "can_book": can_book,
        "comment_max": COMMENT_MAX,
    }
    return render(request, "schedule/doctor_schedule.html", context)


def _start_booking(request, doctor):
    """
    Кнопка «Записаться»: выбор (слот, услуга, комментарий) запоминается в сессии,
    после чего клиент попадает на «Запись на приём», а гость — на «Авторизацию»
    с возвратом к записи после входа (РПЗ, п. 2.1.2).
    """
    week = _week_from_request(request)
    day = services.parse_date(request.POST.get("day"))
    service_id = (request.POST.get("service") or "").strip()
    back = _schedule_url(doctor, week, day, service_id)

    user = request.user
    if user.is_authenticated and user.role != "client":
        messages.error(request, "Записаться на приём может только клиент. Войдите под учётной записью клиента.")
        return redirect(back)

    slot_id = parse_pk(request.POST.get("slot"))
    slot = Slot.objects.filter(pk=slot_id, doctor=doctor).first() if slot_id is not None else None
    if slot is None:
        messages.error(request, "Выберите свободное время приёма.")
        return redirect(back)
    if not is_free(slot):
        messages.error(request, "Время уже занято. Выберите другое свободное время.")
        return redirect(back)
    service = next((s for s in doctor.services.all() if str(s.pk) == service_id), None)
    if service is None:
        messages.error(request, "Выберите услугу врача.")
        return redirect(back)
    comment = (request.POST.get("comment") or "").strip()
    if len(comment) > COMMENT_MAX:
        messages.error(request, f"Комментарий не должен превышать {COMMENT_MAX} символов.")
        return redirect(back)

    # Комментарий хранится в сессии, а не в адресе страницы (может содержать жалобы пациента)
    request.session[BOOKING_DRAFT_KEY] = {"slot": slot.pk, "service": service.pk, "comment": comment}
    target = reverse("appointments:new") + "?" + urlencode({"slot": slot.pk, "service": service.pk})
    if not user.is_authenticated:
        messages.info(request, "Войдите в систему, чтобы завершить запись на приём.")
        return redirect_to_login(target)
    return redirect(target)


def _doctor_profile(user):
    doctor = Doctor.objects.select_related("user", "specialty").filter(user=user).first()
    if doctor is None:
        raise Http404("Профиль врача не найден")
    return doctor


@role_required("doctor")
def my_schedule(request):
    """«Врач: расписание»: сетка недели, шаблон рабочего времени, сохранение изменений."""
    doctor = _doctor_profile(request.user)
    week = _week_from_request(request)
    back = reverse("schedule:my_schedule") + "?" + urlencode({"week": week.isoformat()})

    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "template":
                work_days = {d for d in (services.parse_date(v) for v in request.POST.getlist("days")) if d}
                start = services.parse_hhmm(request.POST.get("start") or "")
                end = services.parse_hhmm(request.POST.get("end") or "")
                opened, closed = services.apply_week_template(
                    doctor, week, work_days, start, end, actor=request.user, request=request
                )
                messages.success(
                    request, f"Расписание недели обновлено: открыто слотов — {opened}, закрыто — {closed}."
                )
            elif action == "cells":
                opened, closed, skipped = services.save_week_cells(
                    doctor, week, set(request.POST.getlist("open")), actor=request.user, request=request,
                    shown_keys=set(request.POST.getlist("cell")) or None,
                )
                text = f"Расписание сохранено: открыто слотов — {opened}, закрыто — {closed}."
                if skipped:
                    text += f" Не закрыто слотов, на которые успели записаться пациенты: {skipped}."
                messages.success(request, text)
            else:
                messages.error(request, "Неизвестное действие.")
        except (ValueError, services.ScheduleError) as exc:
            text = str(exc) if isinstance(exc, services.ScheduleError) else "Укажите время «с» и «по» в формате ЧЧ:ММ"
            messages.error(request, text)
        return redirect(back)

    days, rows = services.doctor_week(doctor, week)
    work_days, start, end = services.week_template_defaults(doctor, week)
    first_week = services.week_start(services.today())
    last_week = services.week_start(services.horizon_date())
    context = {
        "title": "Моё расписание",
        "doctor": doctor,
        "week": week,
        "week_label": services.week_label(week),
        "prev_week": week - timedelta(days=7) if week > first_week else None,
        "next_week": week + timedelta(days=7) if week < last_week else None,
        "days": [
            {"date": d, "short": services.WEEKDAYS_SHORT[d.weekday()], "past": d < services.today(),
             "working": d in work_days}
            for d in days
        ],
        "rows": rows,
        "start_choices": services.start_choices(),
        "end_choices": services.end_choices(),
        "tpl_start": start,
        "tpl_end": end,
        # Длительность приёма задана настройкой SLOT_MINUTES и на странице не меняется
        "slot_minutes": settings.SLOT_MINUTES,
        "today": services.today(),
    }
    return render(request, "schedule/my_schedule.html", context)
