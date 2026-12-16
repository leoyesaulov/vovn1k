"""
Бизнес-логика расписания: генерация, открытие и закрытие слотов, свободные окна.

Правила (РПЗ, п. 2.1.2, ФТ-7):
  * слоты длительностью 30 минут в границах 07:00–21:00;
  * слоты, на которые уже есть активные записи, при изменении расписания
    остаются неизменными, остальные открываются или закрываются;
  * прошедшие слоты не меняются;
  * клиенты видят только открытые слоты в пределах 60 дней (ФТ-4).
"""
from datetime import date, datetime, time, timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Min
from django.utils import timezone

from audit import services as audit

from .models import Slot

# Статусы записи, при которых слот считается занятым (все, кроме «Отменена»)
ACTIVE_STATUSES = ("created", "changed")

WEEKDAYS_SHORT = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
WEEKDAYS_FULL = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
MONTHS_GEN = [
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
]
# Сокращённые названия месяцев для карточек врачей: «22 окт., 09:00»
MONTHS_SHORT = [
    "янв.", "февр.", "марта", "апр.", "мая", "июня",
    "июля", "авг.", "сент.", "окт.", "нояб.", "дек.",
]


class ScheduleError(Exception):
    """Нарушение правила расписания; текст показывается врачу."""


# --- Время и календарь ------------------------------------------------------

def parse_hhmm(value):
    """Преобразует строку «ЧЧ:ММ» во время."""
    hours, minutes = value.split(":")
    return time(int(hours), int(minutes))


def day_bounds():
    """Допустимые границы приёма (по умолчанию 07:00–21:00)."""
    return parse_hhmm(settings.SCHEDULE_DAY_START), parse_hhmm(settings.SCHEDULE_DAY_END)


def slot_step():
    return timedelta(minutes=settings.SLOT_MINUTES)


def today():
    return timezone.localdate()


def horizon_date():
    """Последний день, на который возможна запись: сегодня + 60 дней (ФТ-4)."""
    return today() + timedelta(days=settings.BOOKING_HORIZON_DAYS)


def week_start(day):
    """Понедельник недели, содержащей день `day`."""
    return day - timedelta(days=day.weekday())


def week_days(monday):
    return [monday + timedelta(days=i) for i in range(7)]


def parse_date(value):
    """Дата из строки ГГГГ-ММ-ДД или ДД.ММ.ГГГГ; None, если формат неверный."""
    value = (value or "").strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def clamp_week(monday):
    """Неделя не раньше текущей и не позже недели, в которую попадает горизонт записи."""
    first = week_start(today())
    last = week_start(horizon_date())
    if monday is None or monday < first:
        return first
    if monday > last:
        return last
    return week_start(monday)


def week_label(monday):
    """Подпись недели, как на макетах p06 и p11: «19 – 25 октября 2026» или «28 декабря 2026 – 3 января 2027»."""
    sunday = monday + timedelta(days=6)
    if monday.month == sunday.month:
        return f"{monday.day} – {sunday.day} {MONTHS_GEN[sunday.month - 1]} {sunday.year}"
    left = f"{monday.day} {MONTHS_GEN[monday.month - 1]}"
    if monday.year != sunday.year:
        left += f" {monday.year}"
    return f"{left} – {sunday.day} {MONTHS_GEN[sunday.month - 1]} {sunday.year}"


def day_label(day):
    """«вторник, 15 декабря»."""
    return f"{WEEKDAYS_FULL[day.weekday()]}, {day.day} {MONTHS_GEN[day.month - 1]}"


def summary_day_label(day):
    """Дата в блоке «Ваша запись» (макет p06): «21 октября, среда»."""
    return f"{day.day} {MONTHS_GEN[day.month - 1]}, {WEEKDAYS_FULL[day.weekday()]}"


def nearest_label(moment):
    """Ближайшее время в карточке врача (макет p04): «сегодня, 16:00», «завтра, 10:30», «22 окт., 09:00»."""
    local = timezone.localtime(moment)
    day = local.date()
    if day == today():
        prefix = "сегодня"
    elif day == today() + timedelta(days=1):
        prefix = "завтра"
    else:
        prefix = f"{day.day} {MONTHS_SHORT[day.month - 1]}"
        if day.year != today().year:
            prefix += f" {day.year}"
    return f"{prefix}, {local:%H:%M}"


def aware(day, at):
    """Момент времени в часовом поясе клиники."""
    return timezone.make_aware(datetime.combine(day, at), timezone.get_current_timezone())


def row_times():
    """Начала всех 30-минутных интервалов рабочего дня клиники (07:00 … 20:30)."""
    start, end = day_bounds()
    current = datetime.combine(date.min, start)
    finish = datetime.combine(date.min, end)
    result = []
    while current + slot_step() <= finish:
        result.append(current.time())
        current += slot_step()
    return result


def start_choices():
    """Варианты времени «с»: от 07:00 до 20:00 с шагом 30 минут (ЛР №3, табл. 1.9)."""
    _, end = day_bounds()
    last = (datetime.combine(date.min, end) - timedelta(hours=1)).time()
    return [t for t in row_times() if t <= last]


def end_choices():
    """Варианты времени «по»: от 07:30 до 21:00 с шагом 30 минут."""
    return [(datetime.combine(date.min, t) + slot_step()).time() for t in row_times()]


# --- Выборки ----------------------------------------------------------------

def busy_slot_ids(slots):
    """Множество идентификаторов слотов, на которые есть активная запись."""
    from appointments.models import Appointment

    ids = [s.pk for s in slots]
    return set(
        Appointment.objects.filter(slot_id__in=ids, status__in=ACTIVE_STATUSES).values_list("slot_id", flat=True)
    )


def bookable_slots(doctor):
    """Слоты врача, доступные клиентам: открыты, ещё не начались и не дальше горизонта записи."""
    return Slot.objects.filter(
        doctor=doctor,
        is_open=True,
        start_at__gte=timezone.now(),
        start_at__lt=aware(horizon_date() + timedelta(days=1), time(0, 0)),
    )


def free_slots(doctor, day=None):
    """Свободные слоты врача (без активной записи); при указании `day` — только этого дня."""
    qs = bookable_slots(doctor).exclude(appointments__status__in=ACTIVE_STATUSES)
    if day is not None:
        qs = qs.filter(start_at__gte=aware(day, time(0, 0)), start_at__lt=aware(day + timedelta(days=1), time(0, 0)))
    return qs.order_by("start_at")


def nearest_free_slot(doctor):
    """Ближайшее свободное время врача (для карточки врача) или None."""
    return free_slots(doctor).first()


def nearest_free_times(doctor_ids):
    """
    Ближайшее свободное время сразу для нескольких врачей (страница «Врачи»):
    {id врача: начало слота}. Один запрос с группировкой вместо запроса на каждого врача.
    Условия те же, что в free_slots(): слот открыт, не начался, в пределах горизонта записи, без активной записи.
    """
    qs = (
        Slot.objects.filter(
            doctor_id__in=list(doctor_ids),
            is_open=True,
            start_at__gte=timezone.now(),
            start_at__lt=aware(horizon_date() + timedelta(days=1), time(0, 0)),
        )
        .exclude(appointments__status__in=ACTIVE_STATUSES)
        .order_by()
        .values("doctor_id")
        .annotate(first=Min("start_at"))
    )
    return {row["doctor_id"]: row["first"] for row in qs}


def client_week(doctor, monday):
    """
    Расписание недели для клиента: список дней со слотами и их состоянием.

    Каждый день: {"date", "short", "slots": [{"slot", "state"}], "free_count"}.
    Состояния слота: free — свободен; busy — занят; past — время прошло.
    Закрытые врачом слоты клиенту не показываются.
    """
    days = week_days(monday)
    slots = list(
        Slot.objects.filter(
            doctor=doctor,
            is_open=True,
            start_at__gte=aware(days[0], time(0, 0)),
            start_at__lt=aware(days[-1] + timedelta(days=1), time(0, 0)),
        ).order_by("start_at")
    )
    busy = busy_slot_ids(slots)
    now = timezone.now()
    limit = horizon_date()
    result = []
    for d in days:
        items = []
        for s in slots:
            if timezone.localtime(s.start_at).date() != d:
                continue
            if s.start_at < now or d > limit:
                state = "past"
            elif s.pk in busy:
                state = "busy"
            else:
                state = "free"
            items.append({"slot": s, "state": state})
        result.append({
            "date": d,
            "short": WEEKDAYS_SHORT[d.weekday()],
            "slots": items,
            "free_count": sum(1 for i in items if i["state"] == "free"),
        })
    return result


def doctor_week(doctor, monday):
    """
    Сетка недели для врача: строки — 30-минутные интервалы, столбцы — дни.

    Возвращает (days, rows); rows — список {"time", "cells"}, ячейка —
    {"key", "date", "time", "state", "slot", "patient", "past"}, где state:
    free — открыт и свободен; busy — есть запись; closed — закрыт или не создан.
    """
    from appointments.models import Appointment

    days = week_days(monday)
    slots = Slot.objects.filter(
        doctor=doctor,
        start_at__gte=aware(days[0], time(0, 0)),
        start_at__lt=aware(days[-1] + timedelta(days=1), time(0, 0)),
    )
    by_moment = {timezone.localtime(s.start_at).replace(tzinfo=None): s for s in slots}
    patients = {
        a.slot_id: a.client
        for a in Appointment.objects.filter(slot__in=list(by_moment.values()), status__in=ACTIVE_STATUSES)
        .select_related("client")
    }
    now = timezone.now()
    rows = []
    for t in row_times():
        cells = []
        for d in days:
            moment = datetime.combine(d, t)
            slot = by_moment.get(moment)
            patient = patients.get(slot.pk) if slot else None
            if patient is not None:
                state = "busy"
            elif slot is not None and slot.is_open:
                state = "free"
            else:
                state = "closed"
            cells.append({
                "key": moment.strftime("%Y-%m-%dT%H:%M"),
                "date": d,
                "time": t,
                "state": state,
                "slot": slot,
                "patient": patient,
                "past": aware(d, t) < now,
            })
        rows.append({"time": t, "cells": cells})
    return days, rows


def week_template_defaults(doctor, monday):
    """Начальные значения блока «Шаблон недели»: дни и часы открытых слотов, иначе Пн–Пт 09:00–18:00."""
    days = week_days(monday)
    slots = list(
        Slot.objects.filter(
            doctor=doctor,
            is_open=True,
            start_at__gte=aware(days[0], time(0, 0)),
            start_at__lt=aware(days[-1] + timedelta(days=1), time(0, 0)),
        )
    )
    if not slots:
        return set(days[:5]), time(9, 0), time(18, 0)
    local = [timezone.localtime(s.start_at) for s in slots]
    work_days = {m.date() for m in local}
    start = min(m.time() for m in local)
    end = (datetime.combine(date.min, max(m.time() for m in local)) + slot_step()).time()
    return work_days, start, end


# --- Изменение расписания ---------------------------------------------------

def generate_slots(doctor, day, start, end, is_open=True, not_before=None):
    """
    Создаёт серию 30-минутных слотов врача на день `day` с `start` по `end`.

    Уже существующие слоты не дублируются (уникальность doctor + start_at).
    not_before — не создавать слоты, начинающиеся раньше этого момента.
    Возвращает количество созданных слотов.
    """
    step = slot_step()
    current = aware(day, start)
    finish = aware(day, end)
    existing = set(
        Slot.objects.filter(doctor=doctor, start_at__gte=current, start_at__lt=finish).values_list("start_at", flat=True)
    )
    new_slots = []
    while current + step <= finish:
        if current not in existing and (not_before is None or current >= not_before):
            new_slots.append(Slot(doctor=doctor, start_at=current, is_open=is_open))
        current += step
    Slot.objects.bulk_create(new_slots, ignore_conflicts=True)
    return len(new_slots)


def validate_hours(start, end):
    """Проверка границ приёма: 07:00 ≤ «с» < «по» ≤ 21:00, шаг 30 минут."""
    if start not in start_choices():
        raise ScheduleError("Время «с» должно быть от 07:00 до 20:00 с шагом 30 минут")
    if end not in end_choices():
        raise ScheduleError("Время «по» должно быть не позже 21:00 с шагом 30 минут")
    if end <= start:
        raise ScheduleError("Время «по» должно быть позже времени «с»")


def _lock_day(doctor, day):
    """Блокирует слоты дня (SELECT … FOR UPDATE), чтобы не закрыть слот одновременно с записью на него."""
    return list(
        Slot.objects.select_for_update().filter(
            doctor=doctor,
            start_at__gte=aware(day, time(0, 0)),
            start_at__lt=aware(day + timedelta(days=1), time(0, 0)),
        )
    )


def _apply_hours(doctor, day, start, end):
    """Открывает слоты дня в интервале [start, end), остальные свободные закрывает. Возвращает (открыто, закрыто)."""
    now = timezone.now()
    if start is not None:
        generate_slots(doctor, day, start, end, not_before=now)
    slots = _lock_day(doctor, day)
    busy = busy_slot_ids(slots)
    lo = aware(day, start) if start is not None else None
    hi = aware(day, end) if end is not None else None
    to_open, to_close = [], []
    for s in slots:
        if s.start_at < now or s.pk in busy:
            continue  # прошедшие и занятые слоты не меняются
        inside = lo is not None and lo <= s.start_at and s.start_at + slot_step() <= hi
        if inside and not s.is_open:
            to_open.append(s.pk)
        elif not inside and s.is_open:
            to_close.append(s.pk)
    Slot.objects.filter(pk__in=to_open).update(is_open=True)
    Slot.objects.filter(pk__in=to_close).update(is_open=False)
    return len(to_open), len(to_close)


@transaction.atomic
def set_working_hours(doctor, day, start, end, actor=None, request=None):
    """
    Задаёт время приёма врача на день: слоты с `start` по `end` создаются
    или открываются, остальные закрываются, кроме слотов с записями.
    """
    validate_hours(start, end)
    if day < today():
        raise ScheduleError("Нельзя изменить расписание прошедшего дня")
    result = _apply_hours(doctor, day, start, end)
    audit.log(actor, "schedule.hours", f"Doctor#{doctor.pk} {day:%d.%m.%Y} {start:%H:%M}–{end:%H:%M}", request)
    return result


@transaction.atomic
def close_day(doctor, day, actor=None, request=None):
    """Выходной день: закрывает все свободные слоты дня (записи остаются)."""
    if day < today():
        raise ScheduleError("Нельзя изменить расписание прошедшего дня")
    result = _apply_hours(doctor, day, None, None)
    audit.log(actor, "schedule.day_off", f"Doctor#{doctor.pk} {day:%d.%m.%Y}", request)
    return result


@transaction.atomic
def apply_week_template(doctor, monday, work_days, start, end, actor=None, request=None):
    """
    «Применить к неделе»: в отмеченные рабочие дни — приём с `start` по `end`,
    в остальные дни недели свободные слоты закрываются. Прошедшие дни не меняются.
    Возвращает (открыто, закрыто).
    """
    validate_hours(start, end)
    opened = closed = 0
    for d in week_days(monday):
        if d < today():
            continue
        if d in work_days:
            o, c = _apply_hours(doctor, d, start, end)
        else:
            o, c = _apply_hours(doctor, d, None, None)
        opened += o
        closed += c
    days_text = ",".join(WEEKDAYS_SHORT[d.weekday()] for d in sorted(work_days)) or "—"
    audit.log(
        actor, "schedule.week",
        f"Doctor#{doctor.pk} {monday:%d.%m.%Y} {days_text} {start:%H:%M}–{end:%H:%M}", request,
    )
    return opened, closed


def _parse_cell_keys(keys, days, times):
    result = set()
    for key in keys:
        try:
            moment = datetime.strptime(key, "%Y-%m-%dT%H:%M")
        except (TypeError, ValueError):
            continue
        if moment.date() in days and moment.time() in times:
            result.add(moment)
    return result


@transaction.atomic
def save_week_cells(doctor, monday, open_keys, actor=None, request=None, shown_keys=None):
    """
    «Сохранить расписание»: приводит ячейки недели к состоянию из формы.

    open_keys  — строки «ГГГГ-ММ-ДДTЧЧ:ММ» ячеек, которые должны быть открыты;
    shown_keys — ячейки, которые врач видел как переключаемые (свободные или закрытые);
                 если не переданы, рассматриваются все будущие ячейки недели.
    Остальные ячейки закрываются. Занятые и прошедшие не меняются.
    Возвращает (открыто, закрыто, пропущено занятых): последнее — ячейки, которые врач
    хотел закрыть, но на них успели записаться.
    """
    now = timezone.now()
    days = week_days(monday)
    times = row_times()
    wanted = _parse_cell_keys(open_keys, days, times)
    shown = _parse_cell_keys(shown_keys, days, times) if shown_keys is not None else None
    # Создаём недостающие открытые слоты
    existing_all = {
        timezone.localtime(s.start_at).replace(tzinfo=None): s
        for s in Slot.objects.filter(
            doctor=doctor, start_at__gte=aware(days[0], time(0, 0)),
            start_at__lt=aware(days[-1] + timedelta(days=1), time(0, 0)),
        )
    }
    new_slots = [
        Slot(doctor=doctor, start_at=aware(m.date(), m.time()), is_open=True)
        for m in wanted
        if m not in existing_all and aware(m.date(), m.time()) >= now
    ]
    Slot.objects.bulk_create(new_slots, ignore_conflicts=True)
    opened = len(new_slots)
    # Остальные слоты недели блокируем и переключаем
    slots = []
    for d in days:
        if d >= today():
            slots.extend(_lock_day(doctor, d))
    busy = busy_slot_ids(slots)
    to_open, to_close, skipped = [], [], 0
    for s in slots:
        if s.start_at < now:
            continue
        moment = timezone.localtime(s.start_at).replace(tzinfo=None)
        if shown is not None and moment not in shown and moment not in wanted:
            continue  # ячейка не была в форме (например, отображалась занятой)
        want_open = moment in wanted
        if s.pk in busy:
            if not want_open:
                skipped += 1  # занятый слот закрыть нельзя
            continue
        if want_open and not s.is_open:
            to_open.append(s.pk)
        elif not want_open and s.is_open:
            to_close.append(s.pk)
    Slot.objects.filter(pk__in=to_open).update(is_open=True)
    Slot.objects.filter(pk__in=to_close).update(is_open=False)
    opened += len(to_open)
    audit.log(
        actor, "schedule.save",
        f"Doctor#{doctor.pk} {monday:%d.%m.%Y}: открыто {opened}, закрыто {len(to_close)}", request,
    )
    return opened, len(to_close), skipped


@transaction.atomic
def set_slot_open(slot, is_open, actor=None, request=None):
    """Открывает или закрывает один слот. Слот с записью закрыть нельзя."""
    slot = Slot.objects.select_for_update().get(pk=slot.pk)
    if slot.start_at < timezone.now():
        raise ScheduleError("Нельзя изменить прошедшее время")
    if not is_open and busy_slot_ids([slot]):
        raise ScheduleError("На это время есть запись — закрыть его нельзя")
    if slot.is_open != is_open:
        slot.is_open = is_open
        slot.save(update_fields=["is_open"])
        audit.log(actor, "schedule.open" if is_open else "schedule.close", slot, request)
    return slot
