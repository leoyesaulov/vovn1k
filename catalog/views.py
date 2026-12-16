"""Страница «Врачи» с поиском, фильтром и постраничным выводом (ФТ-1, макет p04)."""
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import render

from core.utils import parse_pk
from schedule import services as schedule

from .models import Doctor, Specialty

# Карточек врачей на странице: две колонки по три ряда
PAGE_SIZE = 6


def doctors(request):
    query = (request.GET.get("q") or "").strip()[:50]
    specialty_id = request.GET.get("specialty") or ""
    items = Doctor.objects.select_related("user", "specialty").prefetch_related("services").filter(user__is_active=True)
    for word in query.split():
        # Поиск по ФИО: каждое слово должно встретиться в фамилии, имени или отчестве
        items = items.filter(
            Q(user__last_name__icontains=word) | Q(user__first_name__icontains=word) | Q(user__middle_name__icontains=word)
        )
    specialty_pk = parse_pk(specialty_id)
    if specialty_pk is not None:
        items = items.filter(specialty_id=specialty_pk)

    page = Paginator(items, PAGE_SIZE).get_page(request.GET.get("page"))
    doctors_on_page = list(page.object_list)
    # Ближайшее свободное время — одним запросом для всех врачей страницы
    nearest = schedule.nearest_free_times(d.pk for d in doctors_on_page)
    for d in doctors_on_page:
        moment = nearest.get(d.pk)
        d.nearest_label = schedule.nearest_label(moment) if moment else ""

    # Параметры фильтра для ссылок нумерации страниц (номер страницы добавляется в шаблоне)
    filters = {}
    if query:
        filters["q"] = query
    if specialty_pk is not None:
        filters["specialty"] = specialty_pk
    context = {
        "doctors": doctors_on_page,
        "page_obj": page,
        "page_range": page.paginator.get_elided_page_range(page.number, on_each_side=2, on_ends=1),
        "filter_query": urlencode(filters),
        "specialties": Specialty.objects.all(),
        "query": query,
        "specialty_id": specialty_id,
    }
    # При вводе в поиск страница запрашивает только список карточек (с первой страницы)
    if request.headers.get("X-Requested-With") == "fetch":
        return render(request, "catalog/_doctor_list.html", context)
    return render(request, "catalog/doctors.html", context)
