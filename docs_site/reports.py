"""
Реестр отчётов раздела «Документация».

Исходные документы Word лежат в каталоге settings.REPORTS_DIR под ASCII-именами
(lab1.docx … lab6.docx, coursework.docx). Команда build_reports превращает их
в HTML-фрагменты (settings.REPORTS_BUILD_DIR/<slug>.html) и файлы оглавления
(<slug>.json), а рисунки складывает в docs_site/static/reports/<slug>/.
"""
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from django.http import Http404

DOCX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

# Каталог для извлечённых рисунков (раздаётся как статика приложения docs_site)
DEFAULT_STATIC_DIR = Path(__file__).resolve().parent / "static" / "reports"


@dataclass(frozen=True)
class Report:
    """Описание одного отчёта: лабораторной работы или курсовой."""

    slug: str
    number: int | None  # номер лабораторной работы; у курсовой — None
    title: str
    description: str
    kind: str = "lab"  # lab — лабораторная работа, coursework — курсовая (РПЗ)

    @property
    def is_coursework(self):
        return self.kind == "coursework"

    @property
    def label(self):
        """Короткая подпись: «ЛР №1» или «Курсовая работа»."""
        if self.is_coursework:
            return "Курсовая работа"
        return f"ЛР №{self.number}"

    @property
    def full_title(self):
        """Заголовок так, как он должен звучать в тексте отчёта."""
        if self.is_coursework:
            return f"Курсовая работа «{self.title}»"
        return f"Лабораторная работа №{self.number} «{self.title}»"

    @property
    def filename(self):
        return f"{self.slug}.docx"

    @property
    def source_path(self):
        return Path(settings.REPORTS_DIR) / self.filename

    @property
    def html_path(self):
        return Path(settings.REPORTS_BUILD_DIR) / f"{self.slug}.html"

    @property
    def toc_path(self):
        return Path(settings.REPORTS_BUILD_DIR) / f"{self.slug}.json"

    @property
    def download_name(self):
        """Имя файла при скачивании (русское, без кавычек и спецсимволов)."""
        if self.is_coursework:
            return f"Курсовая работа (РПЗ) — {self.title}.docx"
        return f"Лабораторная работа {self.number} — {self.title}.docx"

    @property
    def is_built(self):
        return self.html_path.exists()


REPORTS = [
    Report(
        slug="lab1",
        number=1,
        title="Создание диаграммы прецедентов",
        description=(
            "Диаграмма прецедентов UML для системы записи на приём: актёры «Клиент», "
            "«Врач», «Администратор», отношения include/extend и ответы на контрольные вопросы."
        ),
    ),
    Report(
        slug="lab2",
        number=2,
        title="Модели жизненного цикла и выбор программных средств",
        description=(
            "Сравнение каскадной, итерационной и спиральной моделей ЖЦ ИС, обоснование "
            "выбора итерационной модели и план построения системы по итерациям."
        ),
    ),
    Report(
        slug="lab3",
        number=3,
        title="Проектирование графического интерфейса пользователя",
        description=(
            "Карта навигации по ролям, макеты экранных форм, описание элементов "
            "интерфейса и дизайн-концепция в стиле Material Design."
        ),
    ),
    Report(
        slug="lab4",
        number=4,
        title="Тестирование программного средства",
        description=(
            "Виды тестовых проверок, тест-кейсы для регистрации, записи, оплаты и "
            "поддержки, анализ результатов и критерии успешности проекта."
        ),
    ),
    Report(
        slug="lab5",
        number=5,
        title="Пользовательская документация",
        description=(
            "Руководство пользователя системы: назначение и условия применения, подготовка "
            "к работе, описание операций, аварийные ситуации и восстановление данных."
        ),
    ),
    Report(
        slug="lab6",
        number=6,
        title="Анализ качества интерфейсов с помощью юзабилити-метрик",
        description=(
            "Юзабилити-тестирование на десяти респондентах: результативность, временная "
            "эффективность и удовлетворённость по методу «Ассоциации»."
        ),
    ),
    Report(
        slug="coursework",
        number=None,
        kind="coursework",
        title="Проектирование системы электронной записи на приём в частную клинику",
        description=(
            "Расчётно-пояснительная записка: анализ предметной области и требований, "
            "архитектура и модель данных, реализация, интерфейс, тестирование, "
            "руководство пользователя и информационная безопасность."
        ),
    ),
]

REPORTS_BY_SLUG = {report.slug: report for report in REPORTS}


def get_report(slug):
    """Возвращает отчёт по слагу или None."""
    return REPORTS_BY_SLUG.get(slug)


def get_report_or_404(slug):
    report = get_report(slug)
    if report is None:
        raise Http404("Отчёт не найден")
    return report
