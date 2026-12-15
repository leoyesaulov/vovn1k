"""Страница «Врачи и услуги» с поиском и фильтром (ФТ-1)."""
from django.db.models import Q
from django.shortcuts import render

from core.utils import parse_pk

from .models import Doctor, Specialty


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
    context = {
        "doctors": items,
        "specialties": Specialty.objects.all(),
        "query": query,
        "specialty_id": specialty_id,
    }
    # При вводе в поиск страница запрашивает только список карточек
    if request.headers.get("X-Requested-With") == "fetch":
        return render(request, "catalog/_doctor_list.html", context)
    return render(request, "catalog/doctors.html", context)
