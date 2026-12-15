"""
Человекочитаемые названия событий журнала (ФТ-10).

Если код действия отсутствует в словаре, в журнале показывается сам код —
так новые события других модулей не теряются.
"""
import re

# Код действия → название на русском языке
ACTION_LABELS = {
    # Учётные записи
    "auth.register": "Регистрация клиента",
    "auth.login": "Вход в систему",
    "auth.login_failed": "Неудачная попытка входа",
    "auth.logout": "Выход из системы",
    # Записи на приём
    "appointment.create": "Запись создана",
    "appointment.change": "Запись изменена",
    "appointment.cancel": "Запись отменена",
    "appointment.restore": "Отмена удаления записи",
    "appointment.delete": "Запись удалена",
    # Оплата
    "payment.create": "Платёж создан",
    "payment.start": "Начата оплата",
    "payment.paid": "Оплата прошла",
    "payment.error": "Ошибка оплаты",
    "payment.failed": "Ошибка оплаты",
    "payment.mark_paid": "Оплата отмечена администратором",
    "payment.refund": "Оформлен возврат",
    "payment.refunded": "Оформлен возврат",
    # Расписание
    "slot.create": "Слоты добавлены",
    "slot.open": "Слот открыт",
    "slot.close": "Слот закрыт",
    "slot.delete": "Слоты удалены",
    "slot.hours": "Изменено время приёма",
    # Обращения в поддержку
    "ticket.create": "Обращение отправлено",
    "ticket.take": "Обращение взято в работу",
    "ticket.answer": "Ответ на обращение",
    "ticket.close": "Обращение закрыто",
    "ticket.reopen": "Обращение открыто повторно",
}

# Группы событий для фильтра журнала: префикс кода → название
ACTION_GROUPS = {
    "auth": "Вход и регистрация",
    "appointment": "Записи на приём",
    "payment": "Оплата",
    "slot": "Расписание",
    "ticket": "Поддержка",
}

# Название модели объекта события (audit.log записывает «Appointment#12»)
OBJECT_LABELS = {
    "User": "Пользователь",
    "Appointment": "Запись",
    "Payment": "Платёж",
    "Slot": "Слот",
    "ScheduleSlot": "Слот",
    "Ticket": "Обращение",
    "Doctor": "Врач",
    "Service": "Услуга",
}

OBJECT_RE = re.compile(r"^(?P<model>[A-Za-z_]+)#(?P<pk>\d+)$")


def action_label(code):
    """Название события по коду; для неизвестного кода — сам код."""
    return ACTION_LABELS.get(code, code)


def object_label(value):
    """«Appointment#12» → «Запись №12»; прочие строки возвращаются без изменений."""
    match = OBJECT_RE.match(value or "")
    if not match:
        return value or ""
    model = match.group("model")
    return f"{OBJECT_LABELS.get(model, model)} №{match.group('pk')}"


def action_choices(extra_codes=()):
    """
    Варианты фильтра «Действие»: группы («payment.*») и отдельные события.

    extra_codes — коды, уже встречающиеся в журнале, но отсутствующие в словаре.
    """
    choices = [("", "Все действия")]
    codes = set(ACTION_LABELS) | set(extra_codes)
    for prefix, group in ACTION_GROUPS.items():
        items = [(f"{prefix}.*", f"{group}: все события")]
        items += [(code, action_label(code)) for code in sorted(codes) if code.split(".", 1)[0] == prefix]
        choices.append((group, items))
    others = sorted(code for code in codes if code.split(".", 1)[0] not in ACTION_GROUPS)
    if others:
        choices.append(("Прочие", [(code, action_label(code)) for code in others]))
    return choices
