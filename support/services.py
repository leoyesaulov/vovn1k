"""
Сервисный слой модуля поддержки.

Все изменения обращений выполняются здесь и фиксируются в журнале
событий (ФТ-10): создание, взятие в работу, ответ, закрытие, повторное открытие.
"""
from django.db import transaction
from django.utils import timezone

from audit import services as audit

from .models import Ticket


class TicketError(Exception):
    """Нарушение правила работы с обращением; текст показывается администратору."""


# Клиент видит три статуса: «Открыто», «Отвечено», «Закрыто» (руководство пользователя, табл. 3).
# Обращение «В работе» для клиента остаётся открытым.
CLIENT_STATUS = {
    Ticket.Status.OPEN: Ticket.Status.OPEN,
    Ticket.Status.IN_PROGRESS: Ticket.Status.OPEN,
    Ticket.Status.ANSWERED: Ticket.Status.ANSWERED,
    Ticket.Status.CLOSED: Ticket.Status.CLOSED,
}

# Код события журнала при смене статуса администратором
STATUS_ACTIONS = {
    Ticket.Status.OPEN: "ticket.reopen",
    Ticket.Status.IN_PROGRESS: "ticket.take",
    Ticket.Status.CLOSED: "ticket.close",
}


def client_status(ticket):
    """Код статуса обращения в том виде, в каком его видит клиент."""
    return CLIENT_STATUS.get(ticket.status, ticket.status)


def create_ticket(client, topic, message, request=None):
    """Клиент отправляет обращение (операция 7)."""
    ticket = Ticket.objects.create(client=client, topic=topic, message=message)
    audit.log(client, "ticket.create", ticket, request)
    return ticket


def close_by_client(ticket, client, request=None):
    """Клиент закрывает своё обращение. Возвращает False, если оно уже закрыто."""
    if ticket.client_id != client.pk or ticket.status == Ticket.Status.CLOSED:
        return False
    ticket.status = Ticket.Status.CLOSED
    ticket.save(update_fields=["status"])
    audit.log(client, "ticket.close", ticket, request)
    return True


@transaction.atomic
def answer_ticket(ticket, admin, text, request=None):
    """
    Администратор отвечает на обращение (операция 11): статус «Отвечено».

    На закрытое обращение ответить нельзя: ответ перевёл бы его обратно
    в «Отвечено», хотя клиент или администратор его уже закрыли.
    """
    ticket = Ticket.objects.select_for_update().get(pk=ticket.pk)
    if ticket.status == Ticket.Status.CLOSED:
        raise TicketError(
            f"Обращение №{ticket.pk} закрыто — ответ не отправлен. Чтобы ответить, сначала откройте его повторно."
        )
    ticket.answer = text
    ticket.answered_by = admin
    ticket.answered_at = timezone.now()
    ticket.status = Ticket.Status.ANSWERED
    ticket.save(update_fields=["answer", "answered_by", "answered_at", "status"])
    audit.log(admin, "ticket.answer", ticket, request)
    return ticket


def set_status(ticket, admin, status, request=None):
    """Администратор меняет статус: «Открыто», «В работе» или «Закрыто»."""
    if status not in STATUS_ACTIONS:
        raise ValueError(f"Недопустимый статус обращения: {status}")
    if ticket.status == status:
        return False
    ticket.status = status
    ticket.save(update_fields=["status"])
    audit.log(admin, STATUS_ACTIONS[status], ticket, request)
    return True
