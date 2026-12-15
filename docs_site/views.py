"""
Представления раздела «Документация»: список отчётов, чтение отчёта
и скачивание исходного документа Word.
"""
from django.http import FileResponse, Http404
from django.shortcuts import render
from django.utils.safestring import mark_safe

from .builder import load_built_report
from .reports import DOCX_CONTENT_TYPE, REPORTS, get_report_or_404


def index(request):
    """Карточки шести лабораторных работ и курсовой (курсовая выделена)."""
    labs = [report for report in REPORTS if not report.is_coursework]
    coursework = next((report for report in REPORTS if report.is_coursework), None)
    return render(request, "docs_site/index.html", {
        "title": "Документация",
        "labs": labs,
        "coursework": coursework,
        "reports": REPORTS,
    })


def report(request, slug):
    """Страница отчёта: оглавление слева, текст справа."""
    current = get_report_or_404(slug)
    built = load_built_report(current)
    body, toc = (None, []) if built is None else built

    position = REPORTS.index(current)
    return render(request, "docs_site/report.html", {
        "title": f"{current.label}. {current.title}",
        "report": current,
        # HTML получен командой build_reports из наших собственных .docx
        # (mammoth экранирует текст документа), пользовательского ввода здесь нет.
        "body": mark_safe(body) if body is not None else None,
        "toc": toc,
        "previous": REPORTS[position - 1] if position > 0 else None,
        "next": REPORTS[position + 1] if position + 1 < len(REPORTS) else None,
    })


def download(request, slug):
    """Отдаёт исходный файл .docx с понятным русским именем."""
    current = get_report_or_404(slug)
    try:
        handle = open(current.source_path, "rb")
    except FileNotFoundError:
        raise Http404("Файл отчёта не найден") from None
    return FileResponse(
        handle,
        as_attachment=True,
        filename=current.download_name,
        content_type=DOCX_CONTENT_TYPE,
    )
