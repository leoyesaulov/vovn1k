"""
Тесты раздела «Документация»: список отчётов, сборка HTML из .docx,
страница отчёта, скачивание исходника и обработка неизвестных адресов.

Используется SimpleTestCase: разделу не нужна база данных.
"""
import base64
import json
import shutil
import tempfile
import unittest
import zipfile
from io import StringIO
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from docs_site.reports import DOCX_CONTENT_TYPE, REPORTS, get_report

# Рисунок 1×1 пиксель в формате PNG
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg=="
)

NAMESPACES = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"'
)


def _p(text, bold=False, center=False, style=None, font=None):
    """Абзац WordprocessingML с заданным оформлением."""
    ppr = ""
    if style or center:
        ppr = "<w:pPr>"
        ppr += f'<w:pStyle w:val="{style}"/>' if style else ""
        ppr += '<w:jc w:val="center"/>' if center else ""
        ppr += "</w:pPr>"
    rpr = ""
    if bold or font:
        rpr = "<w:rPr>"
        rpr += f'<w:rFonts w:ascii="{font}" w:hAnsi="{font}"/>' if font else ""
        rpr += "<w:b/>" if bold else ""
        rpr += "</w:rPr>"
    return f'<w:p>{ppr}<w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


IMAGE_PARAGRAPH = (
    '<w:p><w:r><w:drawing><wp:inline><wp:extent cx="9525" cy="9525"/>'
    '<wp:docPr id="1" name="Рисунок 1" descr="Тестовая схема"/>'
    '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
    '<pic:pic><pic:blipFill><a:blip r:embed="rIdImg1"/></pic:blipFill></pic:pic>'
    "</a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>"
)

TABLE = (
    "<w:tbl><w:tr>"
    "<w:tc>" + _p("Ячейка А1") + "</w:tc>"
    "<w:tc>" + _p("Ячейка Б1") + "</w:tc>"
    "</w:tr></w:tbl>"
)


def make_tiny_docx(path):
    """Создаёт маленький .docx: титульный лист, заголовки, листинг, рисунок, таблица."""
    body = "".join([
        _p("МИНИСТЕРСТВО НАУКИ И ВЫСШЕГО ОБРАЗОВАНИЯ", bold=True, center=True),
        _p("Содержание", bold=True, center=True),
        _p("Лабораторная работа №9", style="Heading1"),
        _p("«Тема из документа»", style="Heading1"),
        _p("1 Описание системы", bold=True),
        _p("Обычный абзац текста отчёта."),
        _p(""),
        _p("1.1 Подраздел с листингом", bold=True),
        _p("def hello():", font="Courier New"),
        _p("    return 42", font="Courier New"),
        IMAGE_PARAGRAPH,
        _p("Рисунок 1 – Тестовая схема", center=True),
        TABLE,
        _p("Приложение А", bold=True, center=True),
        _p("Дополнительные материалы", bold=True, center=True),
        _p("Текст приложения."),
    ])
    document = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document {NAMESPACES}><w:body>{body}</w:body></w:document>'
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>'
        "</w:styles>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Default Extension="png" ContentType="image/png"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        "</Types>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        "</Relationships>"
    )
    document_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rIdStyles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '<Relationship Id="rIdImg1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/image1.png"/>'
        "</Relationships>"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", root_rels)
        archive.writestr("word/document.xml", document)
        archive.writestr("word/styles.xml", styles)
        archive.writestr("word/_rels/document.xml.rels", document_rels)
        archive.writestr("word/media/image1.png", PNG_1X1)


class TempDirsMixin:
    """Временные каталоги для исходников, HTML и рисунков (рабочие файлы не трогаются)."""

    @classmethod
    def make_dirs(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="docs_site_test_"))
        cls.build_dir = cls.tmp / "generated"
        cls.static_dir = cls.tmp / "static_reports"
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)


class TinyDocxBuildTests(TempDirsMixin, SimpleTestCase):
    """Сборка и показ отчёта на маленьком сгенерированном документе."""

    slug = "lab3"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.make_dirs()
        sources = cls.tmp / "reports"
        sources.mkdir()
        make_tiny_docx(sources / f"{cls.slug}.docx")
        cls.overrides = override_settings(
            REPORTS_DIR=sources, REPORTS_BUILD_DIR=cls.build_dir, REPORTS_STATIC_DIR=cls.static_dir,
        )
        cls.overrides.enable()
        cls.addClassCleanup(cls.overrides.disable)
        call_command("build_reports", cls.slug, stdout=StringIO(), stderr=StringIO())
        cls.html = (cls.build_dir / f"{cls.slug}.html").read_text(encoding="utf-8")
        cls.meta = json.loads((cls.build_dir / f"{cls.slug}.json").read_text(encoding="utf-8"))

    def test_title_page_is_dropped(self):
        self.assertNotIn("МИНИСТЕРСТВО", self.html)
        self.assertNotIn("Содержание", self.html)

    def test_lab_title_is_normalized(self):
        # Номер берётся из реестра, тема со следующей строки склеивается с заголовком
        expected = get_report(self.slug).full_title
        self.assertIn(f'<h2 id="sec-1">{expected}</h2>', self.html)
        self.assertNotIn("Тема из документа", self.html)

    def test_headings_and_toc(self):
        self.assertIn('<h2 id="sec-2">1 Описание системы</h2>', self.html)
        self.assertIn('<h3 id="sec-3">1.1 Подраздел с листингом</h3>', self.html)
        toc = self.meta["toc"]
        self.assertEqual([item["level"] for item in toc], [1, 1, 2, 1])
        self.assertEqual(toc[-1]["text"], "Приложение А. Дополнительные материалы")
        self.assertTrue(all(item["id"].startswith("sec-") for item in toc))

    def test_code_caption_table_and_empty_paragraphs(self):
        self.assertIn("<pre>def hello():\n    return 42</pre>", self.html)
        self.assertIn('<p class="doc-caption">Рисунок 1 – Тестовая схема</p>', self.html)
        self.assertIn("<table>", self.html)
        self.assertIn("Ячейка Б1", self.html)
        self.assertNotIn("<p></p>", self.html)

    def test_images_are_files_not_base64(self):
        self.assertNotIn("data:image", self.html)
        self.assertIn(f'src="{settings.STATIC_URL}reports/{self.slug}/img-1.png"', self.html)
        self.assertIn('alt="Тестовая схема"', self.html)
        self.assertEqual((self.static_dir / self.slug / "img-1.png").read_bytes(), PNG_1X1)
        self.assertEqual(self.meta["images"], 1)

    def test_rebuild_is_skipped_when_unchanged(self):
        out = StringIO()
        call_command("build_reports", self.slug, stdout=out, stderr=StringIO())
        self.assertIn("без изменений", out.getvalue())

    def test_report_page_renders_body_and_toc(self):
        response = self.client.get(reverse("docs_site:report", args=[self.slug]))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "docs_site/report.html")
        self.assertContains(response, 'class="doc-layout"')
        self.assertContains(response, '<a href="#sec-2" class="toc-h1">1 Описание системы</a>', html=True)
        self.assertContains(response, "<pre>def hello():")  # HTML вставлен без экранирования

    def test_unbuilt_report_shows_friendly_message(self):
        response = self.client.get(reverse("docs_site:report", args=["lab4"]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Отчёт ещё не собран")
        self.assertContains(response, "python manage.py build_reports")

    def test_download_returns_docx(self):
        response = self.client.get(reverse("docs_site:download", args=[self.slug]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], DOCX_CONTENT_TYPE)
        self.assertIn("attachment", response["Content-Disposition"])
        self.assertIn("filename*=utf-8''", response["Content-Disposition"])
        content = b"".join(response.streaming_content)
        self.assertEqual(content, (Path(settings.REPORTS_DIR) / f"{self.slug}.docx").read_bytes())

    def test_download_of_missing_source_is_404(self):
        response = self.client.get(reverse("docs_site:download", args=["lab4"]))
        self.assertEqual(response.status_code, 404)

    def test_missing_sources_make_command_fail(self):
        from django.core.management.base import CommandError

        with self.assertRaises(CommandError):
            call_command("build_reports", "lab4", stdout=StringIO(), stderr=StringIO())
        call_command("build_reports", "lab4", allow_missing=True, stdout=StringIO(), stderr=StringIO())


class IndexAndRoutingTests(SimpleTestCase):
    def test_index_lists_all_reports(self):
        response = self.client.get(reverse("docs_site:index"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["reports"]), 7)
        self.assertEqual(len(REPORTS), 7)
        for report in REPORTS:
            self.assertContains(response, reverse("docs_site:report", args=[report.slug]))
            self.assertContains(response, reverse("docs_site:download", args=[report.slug]))
            self.assertContains(response, report.title)
        self.assertContains(response, ">Читать</a>", count=7)
        self.assertContains(response, ">Скачать .docx</a>", count=7)
        self.assertContains(response, "doc-card--featured", count=1)

    def test_unknown_slug_is_404(self):
        self.assertEqual(self.client.get("/docs/lab99/").status_code, 404)
        self.assertEqual(self.client.get("/docs/lab99/download/").status_code, 404)
        self.assertEqual(self.client.get("/docs/coursework/download/extra/").status_code, 404)

    def test_build_command_rejects_unknown_slug(self):
        from django.core.management.base import CommandError

        with self.assertRaises(CommandError):
            call_command("build_reports", "lab99", stdout=StringIO(), stderr=StringIO())


REAL_SOURCES = [Path(settings.REPORTS_DIR) / name for name in ("lab1.docx", "lab2.docx")]


@unittest.skipUnless(all(path.exists() for path in REAL_SOURCES), "Нет исходных отчётов в каталоге reports/")
class RealReportsBuildTests(TempDirsMixin, SimpleTestCase):
    """Сборка настоящих отчётов (ЛР №1 с рисунком и ЛР №2) во временный каталог."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.make_dirs()
        cls.overrides = override_settings(REPORTS_BUILD_DIR=cls.build_dir, REPORTS_STATIC_DIR=cls.static_dir)
        cls.overrides.enable()
        cls.addClassCleanup(cls.overrides.disable)
        call_command("build_reports", "lab1", "lab2", stdout=StringIO(), stderr=StringIO())

    def test_lab1_page_with_image(self):
        response = self.client.get(reverse("docs_site:report", args=["lab1"]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ответы на контрольные вопросы")
        self.assertContains(response, "/static/reports/lab1/img-1.")
        self.assertTrue(any((self.static_dir / "lab1").iterdir()))
        # Вопросы чередуются с ответами — нумерация должна продолжаться
        self.assertContains(response, '<ol start="2">')

    def test_lab2_number_is_fixed_and_has_tables(self):
        response = self.client.get(reverse("docs_site:report", args=["lab2"]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Лабораторная работа №2 «Модели жизненного цикла")
        self.assertNotContains(response, "Лабораторная работа №3")
        self.assertContains(response, "<table>")
        self.assertGreaterEqual(len(response.context["toc"]), 5)


class DesignTests(SimpleTestCase):
    """Документация и страницы ошибок по правилам шаблона сайта s3 (макетов нет)."""

    def test_index_cards_and_single_accent(self):
        from core.tests.design_support import parse_html

        doc = parse_html(self.client.get(reverse("docs_site:index")).content)
        self.assertEqual(len(doc.find_all("h1")), 1)
        self.assertEqual(len(doc.find_all(cls="btn--accent")), 1)
        self.assertEqual(len(doc.find_all("article", cls="card doc-card")), 7)

    def test_404_is_centred_card_with_teal_button(self):
        from core.tests.design_support import parse_html

        response = self.client.get("/docs/lab99/")
        self.assertEqual(response.status_code, 404)
        doc = parse_html(response.content)
        self.assertEqual([h.text() for h in doc.find_all("h1")], ["Страница не найдена"])
        card = doc.find(cls="card card--narrow")
        self.assertIsNotNone(card)
        button = card.find("a", cls="btn")
        self.assertEqual(button.attrs["href"], reverse("catalog:doctors"))
        self.assertFalse(doc.find_all(cls="btn--accent"))
