"""
Дизайн-система соответствует макетам ЛР №3 («Лабораторная работа 3 макеты.svg»).

Проверяется, что токены static/css/app.css совпадают со значениями, измеренными прямо в SVG
макетов (шапка, подвал, поля, кнопки, карточки, сетка), что во всех стилях и шаблонах
используются только цвета палитры макетов и что отступы кратны 4 px.
"""
import re
from collections import Counter

from django.test import SimpleTestCase

from .design_support import (
    BASE_DIR,
    colors_in,
    css_root_tokens,
    css_rule,
    mockup_palette,
    mockup_texts,
    project_css_files,
    project_templates,
    px,
    strip_css_comments,
    svg_rects,
)

APP_CSS = BASE_DIR / "static" / "css" / "app.css"


def app_css():
    return APP_CSS.read_text(encoding="utf-8")


def tokens():
    return css_root_tokens(app_css())


def most_common(values):
    return Counter(values).most_common(1)[0][0]


class MockupGeometryTests(SimpleTestCase):
    """Размеры из SVG макета → токены CSS."""

    def test_header_is_white_and_56px(self):
        header = next(r for r in svg_rects("p02") if r.get("y") == "0" and r.get("width") == "1000")
        self.assertEqual(header["fill"].lower(), "#fff")
        self.assertEqual(px(tokens()["--header-height"]), float(header["height"]))
        rule = css_rule(app_css(), ".header")
        self.assertEqual(rule["background"], "var(--surface)")
        self.assertIn("var(--border)", rule["border-bottom"])
        self.assertEqual(css_rule(app_css(), ".header__inner")["min-height"], "var(--header-height)")

    def test_footer_is_dark_and_48px(self):
        footer = next(r for r in svg_rects("p02") if r.get("width") == "1000" and r.get("fill") == "#263238")
        self.assertEqual(px(tokens()["--footer-height"]), float(footer["height"]))
        self.assertEqual(tokens()["--dark"].lower(), "#263238")
        self.assertEqual(css_rule(app_css(), ".footer")["background"], "var(--dark)")
        self.assertEqual(css_rule(app_css(), ".footer__inner")["min-height"], "var(--footer-height)")

    def test_inputs_are_outlined_48px(self):
        inputs = [r for r in svg_rects("p02") if r.get("stroke") == "#CFD8DC" and r.get("fill") == "#fff"]
        self.assertTrue(inputs)
        self.assertEqual(px(tokens()["--input-height"]), float(most_common(r["height"] for r in inputs)))
        self.assertEqual(px(tokens()["--radius-btn"]), float(most_common(r["rx"] for r in inputs)))
        rule = css_rule(app_css(), ".field select")
        self.assertEqual(rule["min-height"], "var(--input-height)")
        self.assertIn("var(--border)", rule["border"])
        # Подпись лежит на рамке поля (плавающая подпись)
        label = css_rule(app_css(), ".field > .field__label")
        self.assertEqual(label["position"], "absolute")
        self.assertEqual(label["background"], "var(--surface)")

    def test_buttons_44_to_48px_radius_4(self):
        # Лист s3: «Кнопки: высота 44–48 px, радиус 4 px». (На p09 кнопка оплаты нарисована 52 px —
        # это расхождение макета с правилом s3; действует правило.)
        heights = set()
        for page in ("p02", "p03", "p06", "p07", "p08", "p10", "p11", "p13", "p14"):
            for r in svg_rects(page):
                if r.get("fill") == "#FFA000":
                    heights.add(float(r["height"]))
                    self.assertEqual(r["rx"], "4")
        self.assertTrue(heights)
        for h in heights:
            self.assertTrue(44 <= h <= 48, h)
        for token in ("--btn-height", "--btn-height-lg"):
            self.assertIn(px(tokens()[token]), heights)
        self.assertEqual(css_rule(app_css(), ".btn")["min-height"], "var(--btn-height)")
        self.assertEqual(css_rule(app_css(), ".btn")["border-radius"], "var(--radius-btn)")
        self.assertEqual(css_rule(app_css(), ".btn--accent")["background"], "var(--accent)")
        self.assertEqual(css_rule(app_css(), ".btn--outline")["background"], "var(--surface)")
        self.assertEqual(css_rule(app_css(), ".btn--danger")["border-color"], "var(--error)")

    def test_cards_white_radius_8(self):
        cards = [r for r in svg_rects("p02") if r.get("stroke") == "#E3E9EB"]
        self.assertTrue(cards)
        self.assertEqual(px(tokens()["--radius-card"]), float(cards[0]["rx"]))
        rule = css_rule(app_css(), ".card")
        self.assertEqual(rule["background"], "var(--surface)")
        self.assertEqual(rule["border-radius"], "var(--radius-card)")
        self.assertIn("var(--shadow)", rule["box-shadow"])

    def test_grid_900_gutter_50_columns_555_345(self):
        main, side = sorted(
            (r for r in svg_rects("p02") if r.get("stroke") == "#E3E9EB"), key=lambda r: float(r["x"])
        )
        gutter = float(main["x"])
        main_w, side_w = float(main["width"]), float(side["width"])
        gap = float(side["x"]) - gutter - main_w
        self.assertEqual(px(tokens()["--gutter"]), gutter)
        self.assertEqual(px(tokens()["--content"]), main_w + gap + side_w)
        self.assertEqual(px(tokens()["--col-main"]), main_w)
        self.assertEqual(px(tokens()["--col-side"]), side_w + gap)  # 345 = 321 + 24 (лист s3)
        self.assertEqual(px(tokens()["--grid-gap"]), gap)
        self.assertEqual(
            css_rule(app_css(), ".grid-2")["grid-template-columns"],
            f"minmax(0, {main_w:g}fr) minmax(0, {side_w:g}fr)",
        )
        # Лист s3 называет те же числа
        s3 = " ".join(mockup_texts("s3"))
        for text in ("900 px", "555 px", "345 px", "поля 50 px"):
            self.assertIn(text, s3)


class PaletteTests(SimpleTestCase):
    """Цвета токенов — ровно те, что подписаны на листе s3 «Шаблон сайта»."""

    S3_COLORS = {
        "Основной": "--primary", "Тёмный": "--primary-dark", "Светлый": "--primary-light", "Акцент": "--accent",
        "Фон": "--bg", "Текст": "--text", "Ошибка": "--error", "Успех": "--success",
    }

    def test_s3_named_colors(self):
        texts = mockup_texts("s3")
        for name, token in self.S3_COLORS.items():
            value = texts[texts.index(name) + 1]
            self.assertEqual(tokens()[token].lower(), value.lower(), name)

    def test_surface_and_neutral_tokens_come_from_mockups(self):
        for name, value in tokens().items():
            for color in colors_in(value):
                self.assertIn(color, mockup_palette(), f"{name}: {value}")

    def test_status_chip_colors_match_mockups(self):
        # Метка «Изменена»/«Не оплачена» (p08) — оранжевая, «Создана» — синяя, «Оплачена» — зелёная
        p08 = svg_rects("p08")
        chip_fills = {r["fill"].lower() for r in p08 if r.get("rx") == "12.0"}
        for token in ("--orange-bg", "--blue-bg", "--green-bg"):
            self.assertIn(tokens()[token].lower(), chip_fills)


class TypographyTests(SimpleTestCase):
    def test_roboto_and_sizes(self):
        t = tokens()
        self.assertTrue(t["--font"].startswith("Roboto"))
        self.assertEqual(px(t["--font-size"]), 14)
        self.assertTrue(26 <= px(t["--font-size-h1"]) <= 38)
        self.assertEqual(px(t["--font-size-h2"]), 22)
        self.assertEqual(px(t["--font-size-caption"]), 12)
        self.assertEqual(css_rule(app_css(), ".page-title")["font-size"], "var(--font-size-h1)")
        self.assertEqual(css_rule(app_css(), "body")["line-height"], "1.5")
        s3 = " ".join(mockup_texts("s3"))
        self.assertIn("H1 — 26–38 px", s3)
        self.assertIn("H2 — 22 px", s3)
        self.assertIn("Основной текст — 14 px", s3)


class StyleLintTests(SimpleTestCase):
    """Все стили и шаблоны проекта используют только цвета макетов и отступы, кратные 4 px."""

    def test_css_files_exist(self):
        names = {p.relative_to(BASE_DIR).as_posix() for p in project_css_files()}
        self.assertIn("static/css/app.css", names)
        self.assertGreater(len(names), 3)

    def test_only_mockup_colors_in_css(self):
        palette = mockup_palette()
        for path in project_css_files():
            css = strip_css_comments(path.read_text(encoding="utf-8"))
            for color in colors_in(css):
                with self.subTest(file=path.name, color=color):
                    self.assertIn(color, palette)

    def test_colors_only_in_tokens_outside_root(self):
        """Вне блока :root цвета задаются только через var(--…) (кроме data URI значков)."""
        for path in project_css_files():
            css = strip_css_comments(path.read_text(encoding="utf-8"))
            css = re.sub(r":root\s*\{.*?\}", "", css, count=1, flags=re.S)
            css = re.sub(r"url\([^)]*\)", "", css)
            for line in css.splitlines():
                if re.search(r"#[0-9a-fA-F]{3,6}\b", line):
                    with self.subTest(file=path.name):
                        self.fail(f"Цвет без токена: {line.strip()}")

    def test_only_mockup_colors_in_templates(self):
        palette = mockup_palette()
        for path in project_templates():
            text = path.read_text(encoding="utf-8")
            for color in colors_in(text):
                with self.subTest(file=str(path.relative_to(BASE_DIR)), color=color):
                    self.assertIn(color, palette)

    def test_no_inline_color_styles_in_templates(self):
        for path in project_templates():
            text = path.read_text(encoding="utf-8")
            for style in re.findall(r'style="([^"]*)"', text):
                with self.subTest(file=str(path.relative_to(BASE_DIR))):
                    self.assertNotRegex(style, r"(?<![\w-])(color|background(-color)?|border(-color)?)\s*:\s*(?!0\b|none\b)", style)

    def test_spacing_multiple_of_4(self):
        """Лист s3: «Отступы — кратные 8 px»; мелкие внутренние отступы — по сетке 4 px."""
        prop = re.compile(r"(?<![\w-])(margin|padding|gap|row-gap|column-gap)(-[a-z]+)?\s*:\s*([^;}]+)")
        for path in project_css_files():
            css = strip_css_comments(path.read_text(encoding="utf-8"))
            for name, side, value in prop.findall(css):
                for number in re.findall(r"(-?\d+(?:\.\d+)?)px", value):
                    with self.subTest(file=path.name, decl=f"{name}{side}: {value.strip()}"):
                        self.assertEqual(float(number) % 4, 0)

    def test_checked_state_selectors_name_the_input_type(self):
        """
        Макет p11: открытая ячейка — светло-зелёная, закрытая — серая. Цвет ячейки задаётся
        через :has(input:checked). Скрытое поле (input type="hidden") тоже подходит под
        :not(:checked), поэтому без указания типа все ячейки перекрашивались в серый.
        """
        loose = re.compile(r":has\(\s*input(?!\[type)[^)]*:(?:not\(\s*)?checked")
        for path in project_css_files():
            css = strip_css_comments(path.read_text(encoding="utf-8"))
            with self.subTest(file=path.name):
                self.assertEqual(loose.findall(css), [], "укажите input[type=checkbox|radio] в :has(...:checked)")


class TableLayoutTests(SimpleTestCase):
    """Макеты p08, p12, p13: заголовки столбцов таблиц — в одну строку."""

    def test_table_headers_do_not_wrap(self):
        rule = css_rule(app_css(), ".table thead th")
        self.assertEqual(rule.get("white-space"), "nowrap")
