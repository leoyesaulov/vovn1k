"""Страницы «Поддержка» (клиент) и «Администратор: поддержка» (ФТ-6, ФТ-8)."""
from urllib.parse import urlencode

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.decorators import role_required
from core.utils import parse_pk

from . import services
from .forms import ADMIN_STATUS_CHOICES, AnswerForm, StatusForm, TicketForm
from .models import Ticket

# --- Клиент -----------------------------------------------------------------


@role_required("client")
def client(request):
    """Форма нового обращения и список «Мои обращения» (только свои, новые сверху)."""
    form = TicketForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        services.create_ticket(request.user, form.cleaned_data["topic"], form.cleaned_data["message"], request)
        messages.success(request, "Обращение отправлено. Ответ администратора появится в списке «Мои обращения».")
        return redirect("support:client")
    tickets = list(Ticket.objects.filter(client=request.user).order_by("-created_at", "-pk"))
    for ticket in tickets:
        ticket.client_status = services.client_status(ticket)
    return render(request, "support/client.html", {"form": form, "tickets": tickets})


@require_POST
@role_required("client")
def client_close(request, pk):
    """Клиент закрывает своё обращение. Чужое обращение — 404."""
    ticket = get_object_or_404(Ticket, pk=pk, client=request.user)
    if services.close_by_client(ticket, request.user, request):
        messages.success(request, f"Обращение №{ticket.pk} закрыто.")
    else:
        messages.info(request, f"Обращение №{ticket.pk} уже закрыто.")
    return redirect("support:client")


# --- Администратор ------------------------------------------------------------

FILTER_CHOICES = [("", "Все обращения")] + list(Ticket.Status.choices)
FILTER_VALUES = {value for value, _ in FILTER_CHOICES}


def _status_filter(value):
    return value if value in FILTER_VALUES else ""


def _admin_url(status_filter="", ticket_pk=None):
    params = {}
    if status_filter:
        params["status"] = status_filter
    if ticket_pk:
        params["ticket"] = ticket_pk
    url = reverse("support:admin")
    return f"{url}?{urlencode(params)}" if params else url


def _admin_page(request, status_filter, selected=None, answer_form=None, status_code=200):
    """Список обращений с фильтром и карточка выбранного обращения."""
    tickets = Ticket.objects.select_related("client").order_by("-created_at", "-pk")
    if status_filter:
        tickets = tickets.filter(status=status_filter)
    status_form = None
    if selected is not None:
        if answer_form is None:
            answer_form = AnswerForm(initial={"answer": selected.answer})
        status_form = StatusForm(initial={"status": selected.status})
    context = {
        "tickets": tickets,
        "selected": selected,
        "answer_form": answer_form,
        "status_form": status_form,
        "status_choices": ADMIN_STATUS_CHOICES,
        "filter_choices": FILTER_CHOICES,
        "status_filter": status_filter,
        "open_count": Ticket.objects.filter(status=Ticket.Status.OPEN).count(),
    }
    return render(request, "support/admin.html", context, status=status_code)


@role_required("admin")
def admin(request):
    """Страница «Администратор: поддержка»: фильтр, список, выбранное обращение."""
    status_filter = _status_filter(request.GET.get("status", ""))
    selected = None
    ticket_id = parse_pk(request.GET.get("ticket", ""))
    if ticket_id is not None:
        selected = get_object_or_404(Ticket.objects.select_related("client", "answered_by"), pk=ticket_id)
    return _admin_page(request, status_filter, selected)


@require_POST
@role_required("admin")
def admin_answer(request, pk):
    """Отправка ответа клиенту: статус «Отвечено», фиксируются автор и время ответа."""
    ticket = get_object_or_404(Ticket.objects.select_related("client", "answered_by"), pk=pk)
    status_filter = _status_filter(request.POST.get("filter", ""))
    form = AnswerForm(request.POST)
    if not form.is_valid():
        return _admin_page(request, status_filter, ticket, answer_form=form, status_code=400)
    try:
        services.answer_ticket(ticket, request.user, form.cleaned_data["answer"], request)
    except services.TicketError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Ответ на обращение №{ticket.pk} отправлен клиенту.")
    return redirect(_admin_url(status_filter, ticket.pk))


@require_POST
@role_required("admin")
def admin_status(request, pk):
    """Смена статуса обращения: «Открыто», «В работе» или «Закрыто»."""
    ticket = get_object_or_404(Ticket, pk=pk)
    status_filter = _status_filter(request.POST.get("filter", ""))
    form = StatusForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Выберите статус из списка.")
    elif services.set_status(ticket, request.user, form.cleaned_data["status"], request):
        messages.success(request, f"Обращение №{ticket.pk}: статус «{ticket.get_status_display()}».")
    return redirect(_admin_url(status_filter, ticket.pk))
