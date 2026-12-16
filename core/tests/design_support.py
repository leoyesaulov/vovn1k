"""
Помощники тестов соответствия дизайну (макеты ЛР №3).

Источник истины — файл макетов «Лабораторная работа 3 макеты.svg» в корне проекта:
  - p00…p14 — макеты страниц, s3 — шаблон сайта и правила дизайн-концепции;
  - s1/s2 — мудборды (Metro, s2, отклонён и в палитру не входит).

Здесь же — простой разбор CSS и HTML без сторонних библиотек.
"""
import re
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path

from django.conf import settings

BASE_DIR = Path(settings.BASE_DIR)
MOCKUP_SVG = BASE_DIR / "Лабораторная работа 3 макеты.svg"

# Страницы макета, из которых берётся палитра (мудборды s1/s2 — только варианты концепции)
PALETTE_PAGES = ("p", "s3")

HEX_RE = re.compile(r"(?:#|%23)([0-9a-fA-F]{6}|[0-9a-fA-F]{3})(?![0-9a-zA-Z])")
RGB_RE = re.compile(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*[\d.]+\s*)?\)")


# --- Макет ---------------------------------------------------------------------

@lru_cache(maxsize=1)
def mockup_pages():
    """{id страницы: SVG-разметка страницы} — без служебных метаданных и маркеров-аннотаций."""
    text = MOCKUP_SVG.read_text(encoding="utf-8")
    text = re.sub(r"<metadata>.*?</metadata>", "", text, flags=re.S)
    parts = re.split(r'<g id="([^"]+)" transform="translate\(0 \d+\)">', text)
    pages = {}
    for i in range(1, len(parts), 2):
        body = parts[i + 1]
        # Красные кружки с номерами — аннотации к макету, а не элементы интерфейса
        body = re.sub(r'<g><rect[^>]*fill="#D32F2F" stroke="#fff".*?</g>', "", body, flags=re.S)
        pages[parts[i]] = body
    return pages


def mockup_page(prefix):
    for pid, body in mockup_pages().items():
        if pid.startswith(prefix):
            return body
    raise KeyError(prefix)


def mockup_texts(prefix):
    """Все надписи страницы макета (без пустых)."""
    import html

    texts = re.findall(r"<text[^>]*>(.*?)</text>", mockup_page(prefix), flags=re.S)
    return [html.unescape(re.sub(r"<[^>]+>", "", t)).strip() for t in texts if t.strip()]


def normalize_hex(value):
    value = value.lower().lstrip("#")
    if len(value) == 3:
        value = "".join(c * 2 for c in value)
    return "#" + value


@lru_cache(maxsize=1)
def mockup_palette():
    """Множество цветов, которые используются на страницах макета и в шаблоне сайта s3."""
    colors = set()
    for pid, body in mockup_pages().items():
        if pid.startswith("s") and not pid.startswith("s3"):
            continue
        colors.update(normalize_hex(m) for m in HEX_RE.findall(body))
    return frozenset(colors)


def colors_in(text):
    """Все цвета (hex, %23hex в data URI, rgb/rgba) в тексте CSS или шаблона."""
    found = [normalize_hex(m) for m in HEX_RE.findall(text)]
    for r, g, b in RGB_RE.findall(text):
        found.append("#%02x%02x%02x" % (int(r), int(g), int(b)))
    return found


def svg_rects(prefix):
    """Прямоугольники страницы макета: список словарей атрибутов."""
    rects = []
    for tag in re.findall(r"<rect\b[^>]*>", mockup_page(prefix)):
        rects.append(dict(re.findall(r'([\w-]+)="([^"]*)"', tag)))
    return rects


# --- Файлы проекта ----------------------------------------------------------------

def _project_files(pattern):
    skip = {".venv", "staticfiles", "node_modules", ".git", "media"}
    for path in sorted(BASE_DIR.rglob(pattern)):
        if not skip.intersection(path.relative_to(BASE_DIR).parts):
            yield path


def project_css_files():
    return list(_project_files("*.css"))


def project_templates():
    return list(_project_files("*.html"))


def strip_css_comments(css):
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def css_root_tokens(css):
    """Переменные первого блока :root — токены дизайн-системы."""
    css = strip_css_comments(css)
    match = re.search(r":root\s*\{(.*?)\}", css, flags=re.S)
    return {k.strip(): v.strip() for k, v in re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", match.group(1))}


def _strip_at_blocks(css):
    """Убирает блоки @media/@supports целиком: правила для узких экранов не считаются базовыми."""
    out, i = [], 0
    while i < len(css):
        if css[i] == "@":
            start = css.find("{", i)
            if start == -1:
                break
            depth, j = 1, start + 1
            while j < len(css) and depth:
                depth += {"{": 1, "}": -1}.get(css[j], 0)
                j += 1
            i = j
            continue
        out.append(css[i])
        i += 1
    return "".join(out)


def css_rules(css):
    """Список (селектор, {свойство: значение}) верхнего уровня (без @media)."""
    css = _strip_at_blocks(strip_css_comments(css))
    rules = []
    for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        decls = dict(
            (k.strip().lower(), v.strip()) for k, v in re.findall(r"([\w-]+)\s*:\s*([^;]+)", body)
        )
        rules.append((" ".join(selector.split()), decls))
    return rules


def css_rule(css, selector):
    """Объявления правила с точно таким селектором (объединяются, если правил несколько)."""
    merged = {}
    for sel, decls in css_rules(css):
        if selector in [s.strip() for s in sel.split(",")]:
            merged.update(decls)
    return merged


def px(value):
    m = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)px\s*", value)
    return float(m.group(1)) if m else None


# --- HTML -------------------------------------------------------------------------

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class Node:
    def __init__(self, tag, attrs, parent=None):
        self.tag = tag
        self.attrs = dict(attrs)
        self.parent = parent
        self.children = []

    @property
    def classes(self):
        return set((self.attrs.get("class") or "").split())

    def has_class(self, *names):
        return all(n in self.classes for n in names)

    def iter(self):
        for child in self.children:
            if isinstance(child, Node):
                yield child
                yield from child.iter()

    def find_all(self, tag=None, cls=None, **attrs):
        out = []
        for node in self.iter():
            if tag and node.tag != tag:
                continue
            if cls and not all(c in node.classes for c in cls.split()):
                continue
            if any(node.attrs.get(k.rstrip("_").replace("_", "-")) != v for k, v in attrs.items()):
                continue
            out.append(node)
        return out

    def find(self, tag=None, cls=None, **attrs):
        found = self.find_all(tag, cls, **attrs)
        return found[0] if found else None

    def ancestors(self):
        node = self.parent
        while node is not None:
            yield node
            node = node.parent

    def text(self):
        parts = []
        for child in self.children:
            parts.append(child.text() if isinstance(child, Node) else child)
        return " ".join(" ".join(parts).split())


class _TreeBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#document", {})
        self.current = self.root

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs, self.current)
        self.current.children.append(node)
        if tag not in VOID:
            self.current = node

    def handle_startendtag(self, tag, attrs):
        self.current.children.append(Node(tag, attrs, self.current))

    def handle_endtag(self, tag):
        node = self.current
        while node is not None and node.tag != tag:
            node = node.parent
        if node is not None and node.parent is not None:
            self.current = node.parent

    def handle_data(self, data):
        self.current.children.append(data)


def parse_html(content):
    if isinstance(content, bytes):
        content = content.decode("utf-8")
    builder = _TreeBuilder()
    builder.feed(content)
    builder.close()
    return builder.root


def _svg_texts_with_attrs(prefix):
    import html

    out = []
    for attrs, inner in re.findall(r"<text\b([^>]*)>(.*?)</text>", mockup_page(prefix), flags=re.S):
        a = dict(re.findall(r'([\w-]+)="([^"]*)"', attrs))
        a["text"] = html.unescape(re.sub(r"<[^>]+>", "", inner)).strip()
        out.append(a)
    return out


def mockup_header_nav(prefix):
    """Пункты меню в шапке макета и активный пункт (бирюзовый текст 15 px в строке y=34)."""
    items, active = [], None
    for t in _svg_texts_with_attrs(prefix):
        if t.get("y") == "34" and t.get("font-size") == "15" and float(t["x"]) > 150:
            items.append(t["text"])
            if t.get("fill", "").upper() == "#00796B":
                active = t["text"]
    return items, active


def mockup_accent_buttons(prefix):
    """Надписи на янтарных кнопках (главное действие) страницы макета."""
    labels = []
    texts = _svg_texts_with_attrs(prefix)
    for r in svg_rects(prefix):
        if r.get("fill", "").upper() != "#FFA000":
            continue
        x, y, w, h = (float(r[k]) for k in ("x", "y", "width", "height"))
        for t in texts:
            tx, ty = float(t.get("x", -1)), float(t.get("y", -1))
            if x <= tx <= x + w and y <= ty <= y + h and t["text"]:
                labels.append(t["text"])
                break
    return labels


def mockup_user_block(prefix):
    """Инициалы, имя и роль в шапке макета (справа от меню)."""
    texts = [t for t in _svg_texts_with_attrs(prefix) if float(t.get("y", 999)) < 50 and float(t.get("x", 0)) > 600]
    return [t["text"] for t in texts]
