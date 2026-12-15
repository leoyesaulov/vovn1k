"""
Тесты обезвреживания ссылок в HTML отчётов (docs_site.builder.sanitize_links).

Гиперссылка в .docx может содержать javascript: или data:, а HTML отчёта
выводится на сайте без экранирования, поэтому такие адреса заменяются на «#».
"""
from django.test import SimpleTestCase

from docs_site.builder import _postprocess, sanitize_links


class SanitizeLinksTests(SimpleTestCase):
    def assertNeutralized(self, href):
        source = f'<p><a href="{href}">ссылка</a></p>'
        self.assertEqual(sanitize_links(source), '<p><a href="#">ссылка</a></p>', href)

    def assertKept(self, href):
        source = f'<p><a href="{href}">ссылка</a></p>'
        self.assertEqual(sanitize_links(source), source, href)

    def test_dangerous_schemes_are_replaced(self):
        for href in (
            "javascript:alert(1)",
            "JaVaScRiPt:alert(1)",
            " jav\tascript:alert(1)",
            "jav&#x09;ascript:alert(1)",
            "\x01javascript:alert(1)",
            "java\nscript:alert(1)",
            "javascript&colon;alert(1)",
            "&#106;avascript:alert(1)",
            "data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==",
            "vbscript:msgbox(1)",
            "file:///etc/passwd",
        ):
            with self.subTest(href=href):
                self.assertNeutralized(href)

    def test_safe_links_are_kept(self):
        for href in (
            "https://example.com/a?b=1&amp;c=2",
            "http://example.com/",
            "HTTPS://EXAMPLE.COM/",
            "mailto:info@medline.local",
            "#sec-1",
            "img-1.png",
            "/docs/",
            "../report.html",
            "page/with:colon",
        ):
            with self.subTest(href=href):
                self.assertKept(href)

    def test_single_quotes_and_uppercase_attribute(self):
        self.assertEqual(
            sanitize_links("<a HREF = 'javascript:alert(1)'>x</a>"),
            "<a HREF = '#'>x</a>",
        )

    def test_postprocess_sanitizes_mammoth_output(self):
        raw = (
            '<h1>Введение</h1>'
            '<p><a href="javascript:alert(document.cookie)">плохая</a> и '
            '<a href="https://example.com">хорошая</a></p>'
        )
        body, toc = _postprocess(raw)
        self.assertNotIn("javascript", body.lower())
        self.assertIn('<a href="#">плохая</a>', body)
        self.assertIn('<a href="https://example.com">хорошая</a>', body)
