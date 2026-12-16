from unittest import TestCase
from unittest.mock import Mock

from links import MAX_LINKS, find_links, open_link, web_url


class WebLinksTest(TestCase):
    def test_extract_from_prose_and_preserve_query_fragment(self):
        text = ("Смотри <HTTPS://Example.com/a?q=a%20b&x=%2f#mark.>\r\n"
                "Книга (https://example.com/wiki/Foo_(bar)). "
                "HTTPS://Example.com/a?q=a%20b&x=%2f#mark.")
        self.assertEqual(find_links(text), (
            "https://Example.com/a?q=a%20b&x=%2f#mark",
            "https://example.com/wiki/Foo_(bar)"))

    def test_addresses(self):
        for url in ("http://localhost:3000", "https://127.0.0.1:7777",
                    "https://[::1]:443/q", "https://[2001:db8::1]",
                    "https://xn--e1afmkfd.xn--p1ai/%D1%8F", "HTTPS://ExAmple.com?x=1#h"):
            with self.subTest(url=url):
                self.assertEqual(find_links(url), (url[:url.index(":")].lower() + url[url.index(":"):],))
        self.assertEqual(find_links("http://x.test http://x.test http://y.test"), (
            "http://x.test", "http://y.test"))

    def test_numeric_hosts_require_canonical_dotted_decimal(self):
        opener = Mock()
        for host in ("12345", "127.1", "0127.0.0.1", "256.2.3.4", "0x7F000001",
                     "0x7f.0.0.1", "1.2.3.4.5", "1.2.00.4"):
            url = f"https://{host}/"
            with self.subTest(host=host):
                self.assertIsNone(web_url(url))
                self.assertEqual(find_links(url), ())
                self.assertFalse(open_link(url, opener))
        opener.assert_not_called()
        for host in ("127.0.0.1", "127.0.0.1.", "0.0.0.0", "255.255.255.255",
                     "123.example.org", "0x1.example.org", "localhost", "[::1]"):
            url = f"https://{host}:8443/path"
            self.assertEqual(find_links(url), (url,))

    def test_invalid_or_non_web_are_never_actions(self):
        denied = (
            "javascript:alert(1)", "file:///tmp/readme", "intent://x.test/#Intent;",
            "data:text/html;base64,AAAA", "mailto:qa@example.test", "www.example.test",
            "abc+https://x.test", "javascript:https://x.test", "//https://x.test",
            "https:///bad", "https://user@x.test", "https://user:pass@x.test",
            "https://x%2Etest", "https://x.test:", "https://x.test:-1",
            "https://x.test:0", "https://x.test:65536", "https://x.test/\\test",
            "https://x.test/%00", "https://x.test/%0astuff", "https://x.test/%7F",
            "https://x.test/%5Cfake", "https://x.test/%zz", "https://x.test/%2",
            "https://x.test/\tpath", "https://x.test/\rpath", "https://x.test/\x00path",
            "https://x.test/\u009fpath", "https://x.test/\u202epath", "https://x.test/\u200b",
            "https://-x.test", "https://x..test", "https://[invalid]",
            "https://[::1]no", "https://x.test/path[part]", "https://x.test/кириллица",
            "https://x.test/" + "a" * 2048,
        )
        for text in denied:
            with self.subTest(text=text[:70]):
                self.assertEqual(find_links(text), ())
                self.assertIsNone(web_url(text))

    def test_maximum_and_structural_newlines(self):
        values = [f"https://x.test/{i}" for i in range(10)]
        self.assertEqual(find_links("\r\n".join(values)), tuple(values[:MAX_LINKS]))

    def test_dispatch_is_explicit_and_never_uses_unvalidated_uri(self):
        opener = Mock(return_value=True)
        for text in ("https://q.test/%0A", "file:///tmp/example", "HTTPS://x@q.test/"):
            self.assertFalse(open_link(text, opener))
        opener.assert_not_called()
        self.assertTrue(open_link("HTTP://example.test/?x=1#h", opener))
        opener.assert_called_once_with("http://example.test/?x=1#h")
        self.assertFalse(open_link("https://example.test/", Mock(return_value=False)))
        failure = Mock(side_effect=RuntimeError("intentionally sensitive error"))
        self.assertFalse(open_link("https://example.test/", failure))
        failure.assert_called_once_with("https://example.test/")
