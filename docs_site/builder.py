"""
Конвертация отчётов Word (.docx) в HTML для раздела «Документация».

Используется библиотека mammoth. Порядок работы для одного отчёта:

1. Документ разбирается mammoth, после чего функция _DocumentTransform
   нормализует абзацы верхнего уровня:
   * абзацы со стилями «Заголовок 1–3» / «Heading 1–3» становятся заголовками;
   * если стилей нет (курсовая, ЛР №1), заголовком считается короткий
     полужирный абзац с номером раздела («2.1 …», «2.1.1 …») или со словом
     «Введение», «Заключение», «Приложение А» и т. п.;
   * титульный лист, задание и оглавление (всё, что стоит до первого
     заголовка) отбрасываются — на сайте есть своё оглавление;
   * строки листингов (моноширинный шрифт) объединяются в блок <pre>;
   * подписи «Рисунок N – …», «Таблица N – …» получают отдельный класс.
2. Рисунки сохраняются файлами в docs_site/static/reports/<slug>/img-N.<ext>
   и подключаются по адресу статики (а не base64 внутри HTML).
3. В готовом HTML ссылки с недопустимой схемой (javascript:, data: и т. п.)
   заменяются на «#», удаляются пустые абзацы, заголовкам присваиваются якоря
   sec-1, sec-2, …, а оглавление (уровни 1–3) сохраняется в JSON.

Заголовки документа сдвигаются на один уровень вниз (h1 → h2 и т. д.),
потому что <h1> на странице — это название самого отчёта.
"""
import hashlib
import html
import json
import mimetypes
import os
import re
import shutil
from io import BytesIO
from pathlib import Path
from urllib.parse import urljoin

import mammoth
from django.conf import settings
from django.templatetags.static import static
from django.utils.html import strip_tags
from mammoth import documents, transforms

from .reports import DEFAULT_STATIC_DIR

# Версия алгоритма: при её изменении все отчёты пересобираются заново
BUILDER_VERSION = 5

# Карта стилей mammoth. Собственные стили medline-* назначает _DocumentTransform.
STYLE_MAP = r"""
p[style-name='medline-h1'] => h2:fresh
p[style-name='medline-h2'] => h3:fresh
p[style-name='medline-h3'] => h4:fresh
p[style-name='medline-h4'] => h5:fresh
p[style-name='medline-code'] => pre:separator('\n')
p[style-name='medline-caption'] => p.doc-caption:fresh
p[style-name='medline-center'] => p.doc-center:fresh
p[style-name='Heading 1'] => h2:fresh
p[style-name='Heading 2'] => h3:fresh
p[style-name='Heading 3'] => h4:fresh
p[style-name='Heading 4'] => h5:fresh
p[style-name='Заголовок 1'] => h2:fresh
p[style-name='Заголовок 2'] => h3:fresh
p[style-name='Заголовок 3'] => h4:fresh
p[style-name='Заголовок 4'] => h5:fresh
p[style-name='Title'] => h2:fresh
p[style-name='Название'] => h2:fresh
r[style-name='HTML Code'] => code
"""

# Расширения файлов для типов изображений, которые понимают браузеры
IMAGE_EXTENSIONS = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/gif": ".gif",
    "image/bmp": ".bmp",
    "image/svg+xml": ".svg",
    "image/webp": ".webp",
    "image/tiff": ".tiff",
    "image/x-emf": ".emf",
    "image/x-wmf": ".wmf",
}

MONOSPACE_FONTS = {
    "courier new", "courier", "consolas", "lucida console", "menlo", "monaco",
    "source code pro", "jetbrains mono", "dejavu sans mono", "liberation mono",
    "cascadia code", "cascadia mono", "fira code", "fira mono", "roboto mono",
}

HEADING_STYLE_RE = re.compile(r"^(?:heading|заголовок)\s*(\d)$", re.IGNORECASE)
# «2 Разработка …», «2.1 …», «2.1.1 …» (точка после номера допускается)
NUMBERED_TITLE_RE = re.compile(r"^(\d+(?:\.\d+){0,3})\.?\s+\S")
# Ненумерованные структурные элементы отчёта (ГОСТ 7.32)
SECTION_TITLE_RE = re.compile(
    r"^(?:введение|заключение|выводы?(?: по работе)?|ответы на контрольные вопросы|"
    r"контрольные вопросы|перечень .+|список .+|приложение\s+[а-яa-z](?:[.\s].*)?)$",
    re.IGNORECASE,
)
LAB_TITLE_RE = re.compile(r"^лабораторная работа\b", re.IGNORECASE)
APPENDIX_RE = re.compile(r"^приложение\s+[а-яa-z]\.?$", re.IGNORECASE)
CAPTION_RE = re.compile(r"^(?:рисунок|таблица|листинг)\s+[а-яa-z]?\.?\d+(?:\.\d+)*\s*[–—-]", re.IGNORECASE)
TRAILING_PUNCT = (".", ",", ":", ";", "?", "!")
MAX_TITLE_LENGTH = 160

HEADING_TAG_RE = re.compile(r"<h([2-5])>(.*?)</h\1>", re.S)
EMPTY_PARAGRAPH_RE = re.compile(r"<p(?: class=\"[^\"]*\")?>(?:\s|&nbsp;| |<br />)*</p>")
PRE_RE = re.compile(r"(<pre>.*?</pre>)", re.S)
LIST_TAG_RE = re.compile(r"<(/?)(ol|ul|li|h[2-5])\b[^>]*>")
# Формула в таблице из двух ячеек: «выражение | (N)»
FORMULA_TABLE_RE = re.compile(
    r"<table><tr><td>((?:(?!</td>).)*)</td><td><p>\((\d+)\)</p></td></tr></table>", re.S
)
# Атрибут href в готовом HTML (mammoth пишет значения в двойных кавычках,
# экранируя &, <, >, ")
HREF_ATTR_RE = re.compile(r"(\shref\s*=\s*)([\"'])(.*?)\2", re.IGNORECASE | re.S)
# Схема URL в начале адреса: «javascript:», «data:» и т. п.
URL_SCHEME_RE = re.compile(r"^([a-z][a-z0-9+.\-]*):")
# Разрешённые схемы ссылок; ссылки без схемы (относительные и «#якорь») допускаются
SAFE_URL_SCHEMES = {"http", "https", "mailto"}


# --- Вспомогательные функции разбора документа ---------------------------
def _text_of(element):
    """Текст элемента документа mammoth (табуляции заменяются пробелами)."""
    parts = []
    for node in transforms.get_descendants(element):
        if isinstance(node, documents.Text):
            parts.append(node.value)
        elif isinstance(node, documents.Tab):
            parts.append(" ")
    return re.sub(r"\s+", " ", "".join(parts).replace(" ", " ")).strip()


def _text_runs(paragraph):
    return [
        run for run in transforms.get_descendants_of_type(paragraph, documents.Run)
        if _text_of(run)
    ]


def _is_bold(paragraph):
    runs = _text_runs(paragraph)
    return bool(runs) and all(run.is_bold for run in runs)


def _is_code(paragraph):
    runs = _text_runs(paragraph)
    return bool(runs) and all((run.font or "").lower() in MONOSPACE_FONTS for run in runs)


def _has_image(paragraph):
    return bool(transforms.get_descendants_of_type(paragraph, documents.Image))


def _styled_heading_level(paragraph):
    match = HEADING_STYLE_RE.match(paragraph.style_name or "")
    return int(match.group(1)) if match else None


def _heuristic_heading_level(paragraph, text):
    """Уровень заголовка для документов, где разделы оформлены вручную."""
    if paragraph.numbering is not None or not text or len(text) > MAX_TITLE_LENGTH:
        return None
    if not _is_bold(paragraph) or text.endswith(TRAILING_PUNCT):
        return None
    numbered = NUMBERED_TITLE_RE.match(text)
    if numbered:
        return min(numbered.group(1).count(".") + 1, 3)
    if SECTION_TITLE_RE.match(text) or LAB_TITLE_RE.match(text):
        return 1
    return None


def _make_paragraph(text, style_name):
    return documents.paragraph([documents.run([documents.Text(text)])], style_name=style_name)


class _DocumentTransform:
    """Нормализация абзацев верхнего уровня (см. описание модуля)."""

    def __init__(self, report):
        self.report = report
        self._children = []

    def __call__(self, document):
        children = self._children = list(document.children)
        info = [self._describe(child) for child in children]
        result = []
        first_heading = None
        skip = set()

        for index, (child, (text, level)) in enumerate(zip(children, info)):
            if index in skip:
                continue
            if level is not None:
                text, consumed = self._normalize_title(text, index, info)
                skip.update(consumed)
                if first_heading is None:
                    first_heading = len(result)
                result.append(_make_paragraph(text, f"medline-h{min(level, 4)}"))
                continue
            result.append(self._restyle(child, text, index, children))

        # Титульный лист, задание и оглавление стоят до первого заголовка
        if first_heading:
            result = result[first_heading:]
        return document.copy(children=result)

    def _describe(self, child):
        """(текст, уровень заголовка или None) для элемента верхнего уровня."""
        if not isinstance(child, documents.Paragraph):
            return "", None
        text = _text_of(child)
        if not text or _has_image(child):
            return text, None
        level = _styled_heading_level(child)
        if level is None:
            level = _heuristic_heading_level(child, text)
        return text, level

    def _next_text_index(self, index, info):
        for position in range(index + 1, len(info)):
            if info[position][0]:
                return position
        return None

    def _normalize_title(self, text, index, info):
        """Приводит название ЛР к единому виду и склеивает «Приложение А» с его названием."""
        consumed = set()
        following = self._next_text_index(index, info)
        if LAB_TITLE_RE.match(text) and not self.report.is_coursework:
            # В исходниках номер ЛР бывает указан с ошибкой, а тема — отдельной строкой
            text = self.report.full_title
            if following is not None and info[following][1] and info[following][0].startswith("«"):
                consumed.update(range(index + 1, following + 1))
        elif APPENDIX_RE.match(text) and following is not None:
            next_text, next_level = info[following]
            if len(next_text) <= MAX_TITLE_LENGTH and (next_level or self._is_bold_at(following)):
                text = f"{text.rstrip('.')}. {next_text}"
                consumed.update(range(index + 1, following + 1))
        return text, consumed

    def _is_bold_at(self, index):
        child = self._children[index]
        return isinstance(child, documents.Paragraph) and _is_bold(child)

    def _restyle(self, child, text, index, children):
        if not isinstance(child, documents.Paragraph) or child.style_name or child.numbering:
            return child
        if _is_code(child):
            return child.copy(style_name="medline-code")
        if not text and self._between_code(index, children):
            # Пустая строка внутри листинга сохраняется, чтобы блок <pre> не разрывался
            return _make_paragraph(" ", "medline-code")
        if text and CAPTION_RE.match(text):
            return child.copy(style_name="medline-caption")
        if text and child.alignment == "center" and not _has_image(child):
            return child.copy(style_name="medline-center")
        return child

    @staticmethod
    def _between_code(index, children):
        def code_at(position):
            return 0 <= position < len(children) and isinstance(children[position], documents.Paragraph) and _is_code(children[position])

        return code_at(index - 1) and code_at(index + 1)


# --- Рисунки ----------------------------------------------------------------
def _static_url(path):
    """Адрес файла статики; до collectstatic манифеста может не быть."""
    try:
        return static(path)
    except ValueError:
        return urljoin(settings.STATIC_URL, path)


class _ImageWriter:
    """Сохраняет рисунки документа в файлы и возвращает атрибуты <img>."""

    def __init__(self, slug, target_dir):
        self.slug = slug
        self.target_dir = target_dir
        self.count = 0
        self.warnings = []

    def __call__(self, image):
        self.count += 1
        content_type = (image.content_type or "").lower()
        extension = IMAGE_EXTENSIONS.get(content_type) or mimetypes.guess_extension(content_type) or ".bin"
        if extension in {".emf", ".wmf", ".tiff", ".bin"}:
            self.warnings.append(f"Рисунок {self.count}: формат {content_type or 'неизвестен'} может не отображаться в браузере")
        name = f"img-{self.count}{extension}"
        with image.open() as source:
            data = source.read()
        (self.target_dir / name).write_bytes(data)

        attributes = {
            "src": _static_url(f"reports/{self.slug}/{name}"),
            "alt": (image.alt_text or "").strip() or f"Иллюстрация {self.count}",
            "loading": "lazy",
        }
        attributes.update(self._dimensions(data))
        return attributes

    @staticmethod
    def _dimensions(data):
        """Ширина и высота помогают браузеру не «прыгать» при загрузке рисунков."""
        try:
            from PIL import Image
        except ImportError:  # Pillow — необязательная зависимость для сборки
            return {}
        try:
            with Image.open(BytesIO(data)) as picture:
                width, height = picture.size
        except Exception:  # noqa: BLE001 — нечитаемый рисунок просто выводится без размеров
            return {}
        return {"width": str(width), "height": str(height)}


# --- Постобработка HTML -----------------------------------------------------
def _is_safe_href(value):
    """
    Ссылка безопасна, если это http(s):, mailto:, якорь «#…» или относительный адрес.

    Значение сначала раскодируется (&amp;, &#x09;, &colon; …), затем из него
    удаляются пробельные и управляющие символы и регистр приводится к нижнему:
    браузер точно так же игнорирует их, поэтому « jav\tascript:» — это javascript:.
    """
    cleaned = "".join(
        ch for ch in html.unescape(value)
        if not (ord(ch) <= 0x20 or 0x7F <= ord(ch) <= 0x9F or ch.isspace())
    ).lower()
    scheme = URL_SCHEME_RE.match(cleaned)
    return scheme is None or scheme.group(1) in SAFE_URL_SCHEMES


def sanitize_links(body):
    """
    Заменяет на «#» адреса ссылок с недопустимой схемой (javascript:, data:,
    vbscript:, file: …). Гиперссылка в .docx может указывать на что угодно,
    а HTML отчёта выводится на сайте без экранирования.
    """
    def replace(match):
        prefix, quote, value = match.groups()
        if _is_safe_href(value):
            return match.group(0)
        return f"{prefix}{quote}#{quote}"

    return HREF_ATTR_RE.sub(replace, body)


def _postprocess(raw_html):
    """
    Обезвреживает ссылки, удаляет пустые абзацы, расставляет якоря заголовков
    и собирает оглавление.
    """
    parts = PRE_RE.split(sanitize_links(raw_html))
    for position in range(0, len(parts), 2):  # чётные части — вне <pre>
        part = parts[position].replace("\t", " ")
        parts[position] = EMPTY_PARAGRAPH_RE.sub("", part)
    body = "".join(parts)

    toc = []
    counter = 0

    def add_anchor(match):
        nonlocal counter
        counter += 1
        tag_level, inner = int(match.group(1)), match.group(2)
        anchor = f"sec-{counter}"
        level = tag_level - 1  # уровень заголовка в исходном документе
        if level <= 3:
            toc.append({"level": level, "id": anchor, "text": html.unescape(strip_tags(inner)).strip()})
        return f'<h{tag_level} id="{anchor}">{inner}</h{tag_level}>'

    body = HEADING_TAG_RE.sub(add_anchor, body)
    body = FORMULA_TABLE_RE.sub(
        r'<div class="doc-formula"><div class="doc-formula__body">\1</div>'
        r'<span class="doc-formula__number">(\2)</span></div>',
        body,
    )
    return _continue_numbering(body), toc


def _continue_numbering(body):
    """
    Продолжает нумерацию списков, разорванных обычными абзацами.

    В Word вопрос и ответ на него часто чередуются, а нумерация вопросов
    сквозная. mammoth выводит каждый вопрос отдельным <ol>, и браузер
    начинает счёт заново, поэтому в пределах раздела (до следующего
    заголовка) последующим спискам верхнего уровня добавляется start="N".
    """
    parts = []
    position = 0
    depth = 0
    counter = 0
    top_is_ordered = False
    for match in LIST_TAG_RE.finditer(body):
        closing, tag = match.group(1), match.group(2)
        if tag.startswith("h"):
            if not closing and depth == 0:
                counter = 0
            continue
        if tag in ("ol", "ul"):
            if closing:
                depth -= 1
                continue
            depth += 1
            if depth == 1:
                top_is_ordered = tag == "ol"
                if top_is_ordered and counter:
                    parts.append(body[position:match.start()])
                    parts.append(f'<ol start="{counter + 1}">')
                    position = match.end()
            continue
        if tag == "li" and not closing and depth == 1 and top_is_ordered:
            counter += 1
    parts.append(body[position:])
    return "".join(parts)


# --- Публичный интерфейс ------------------------------------------------------
def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for chunk in iter(lambda: source.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def static_dir():
    """Каталог для рисунков; в тестах переопределяется настройкой REPORTS_STATIC_DIR."""
    return Path(getattr(settings, "REPORTS_STATIC_DIR", DEFAULT_STATIC_DIR))


def is_up_to_date(report, source_hash):
    """Отчёт уже собран из того же файла той же версией сборщика."""
    if not (report.html_path.exists() and report.toc_path.exists()):
        return False
    try:
        meta = json.loads(report.toc_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return meta.get("source_sha256") == source_hash and meta.get("builder_version") == BUILDER_VERSION


def _write_atomic(path, text):
    tmp_path = path.with_name(path.name + ".tmp")
    tmp_path.write_text(text, encoding="utf-8")
    os.replace(tmp_path, path)


def build_report(report, source_path=None):
    """
    Собирает один отчёт и возвращает словарь с метаданными
    (оглавление, число рисунков, предупреждения mammoth).
    """
    source_path = Path(source_path or report.source_path)
    source_hash = file_sha256(source_path)

    images_dir = static_dir() / report.slug
    if images_dir.exists():
        shutil.rmtree(images_dir)  # повторная сборка не оставляет устаревших файлов
    images_dir.mkdir(parents=True, exist_ok=True)
    report.html_path.parent.mkdir(parents=True, exist_ok=True)

    image_writer = _ImageWriter(report.slug, images_dir)
    with open(source_path, "rb") as source:
        result = mammoth.convert_to_html(
            source,
            style_map=STYLE_MAP,
            convert_image=mammoth.images.img_element(image_writer),
            transform_document=_DocumentTransform(report),
        )

    body, toc = _postprocess(result.value)
    warnings = sorted({message.message for message in result.messages}) + image_writer.warnings
    meta = {
        "slug": report.slug,
        "title": report.full_title,
        "source_sha256": source_hash,
        "builder_version": BUILDER_VERSION,
        "images": image_writer.count,
        "tables": body.count("<table"),
        "toc": toc,
        "warnings": warnings,
    }
    _write_atomic(report.html_path, body)
    _write_atomic(report.toc_path, json.dumps(meta, ensure_ascii=False, indent=1))
    return meta


def load_built_report(report):
    """Возвращает (html, оглавление) собранного отчёта или None, если сборки нет."""
    try:
        body = report.html_path.read_text(encoding="utf-8")
        meta = json.loads(report.toc_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return body, meta.get("toc", [])
