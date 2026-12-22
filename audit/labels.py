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
    "auth.login_throttled": "Вход заблокирован: слишком много попыток",
    "auth.logout": "Выход из системы",
    "auth.password_reset_request": "Запрос восстановления пароля",
    "auth.password_reset_throttled": "Восстановление пароля: слишком много запросов",
    "auth.password_reset": "Пароль изменён по ссылке из письма",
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
    "payment.unknown": "Оплата требует проверки",
    "payment.refund_failed": "Возврат не выполнен",
    "payment.resolve_paid": "Списание подтверждено администратором",
    "payment.resolve_error": "Администратор: деньги не списаны",
    # Расписание
    "schedule.save": "Расписание сохранено",
    "schedule.week": "Шаблон недели применён",
    "schedule.hours": "Изменено время приёма",
    "schedule.day_off": "Выходной день",
    "schedule.open": "Слот открыт",
    "schedule.close": "Слот закрыт",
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
    "schedule": "Расписание",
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

# Подробности платежа в тексте объекта: «Payment#12 service 1500.00 card»
DETAIL_LABELS = {"service": "услуга", "visit": "приём", "card": "картой", "sbp": "через СБП", "cash": "в кассе"}

OBJECT_RE = re.compile(r"^(?P<model>[A-Za-z_]+)#(?P<pk>\d+)(?P<rest>(?:\s.*)?)$")


def action_label(code):
    """Название события по коду; для неизвестного кода — сам код."""
    return ACTION_LABELS.get(code, code)


def object_label(value):
    """«Appointment#12» → «Запись №12»; прочие строки возвращаются без изменений."""
    match = OBJECT_RE.match(value or "")
    if not match:
        return value or ""
    model = match.group("model")
    label = f"{OBJECT_LABELS.get(model, model)} №{match.group('pk')}"
    rest = match.group("rest").strip()
    if model == "Payment":
        # Подробности платежа — отдельные коды; у расписания это готовый текст, он не меняется
        rest = ", ".join(DETAIL_LABELS.get(word, word) for word in rest.split())
    return f"{label} ({rest})" if rest else label


# Цвет метки события в журнале: сбои — красный, отмены и удаления — оранжевый,
# успешная оплата и ответы — зелёный, остальное — синий. Текст метки обязателен.
ERROR_SUFFIXES = ("_failed", ".failed", ".error", "_throttled", ".unknown", ".resolve_error")
WARNING_SUFFIXES = (".cancel", ".delete", ".close", ".day_off", ".refund", ".refunded")
SUCCESS_CODES = {"payment.paid", "payment.mark_paid", "payment.resolve_paid", "ticket.answer"}


def action_color(code):
    """Цвет метки (badge--…) для кода действия."""
    code = code or ""
    if code.endswith(ERROR_SUFFIXES):
        return "red"
    if code.endswith(WARNING_SUFFIXES):
        return "orange"
    if code in SUCCESS_CODES:
        return "green"
    return "blue"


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
