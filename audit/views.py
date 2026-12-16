"""Страница «Журнал событий» — доступна только администратору (ФТ-10, раздел 3 РПЗ)."""
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import render

from accounts.decorators import role_required
from accounts.models import normalize_phone

from .forms import JournalFilterForm
from .labels import ACTION_LABELS
from .models import AuditEvent

PAGE_SIZE = 50


def filter_events(events, data):
    """Применяет к выборке событий проверенные значения фильтра."""
    action = data.get("action") or ""
    if action.endswith(".*"):
        events = events.filter(action__startswith=action[:-1])
    elif action:
        events = events.filter(action=action)

    query = (data.get("q") or "").strip()
    if query:
        user_match = (
            Q(user__last_name__icontains=query)
            | Q(user__first_name__icontains=query)
            | Q(user__email__icontains=query)
            | Q(user__phone__icontains=query)
        )
        phone = normalize_phone(query)
        if phone:
            user_match |= Q(user__phone=phone)
        # Для неудачных входов пользователь не определён — ищем по введённому логину
        # (в журнале он хранится нормализованным: e-mail в нижнем регистре, телефон +7XXXXXXXXXX)
        user_match |= Q(user__isnull=True, object__icontains=query)
        if phone:
            user_match |= Q(user__isnull=True, object=phone)
        events = events.filter(user_match)

    if data.get("date_from"):
        events = events.filter(created_at__date__gte=data["date_from"])
    if data.get("date_to"):
        events = events.filter(created_at__date__lte=data["date_to"])
    return events


@role_required("admin")
def journal(request):
    """Таблица событий с фильтрами и постраничным выводом (по 50 строк)."""
    known = AuditEvent.objects.order_by().values_list("action", flat=True).distinct()
    extra_codes = [code for code in known if code not in ACTION_LABELS]
    form = JournalFilterForm(request.GET or None, extra_codes=extra_codes)

    events = AuditEvent.objects.select_related("user").order_by("-created_at", "-pk")
    if form.is_bound and form.is_valid():
        events = filter_events(events, form.cleaned_data)

    page = Paginator(events, PAGE_SIZE).get_page(request.GET.get("page"))
    context = {
        "form": form,
        "page": page,
        # Номера страниц ‹ 1 2 3 … › (компонент .pagination шаблона сайта s3)
        "page_range": page.paginator.get_elided_page_range(page.number, on_each_side=2, on_ends=1),
        "filtered": form.is_bound and any(request.GET.get(k) for k in ("action", "q", "date_from", "date_to")),
    }
    return render(request, "audit/journal.html", context)
