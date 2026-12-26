"""Synthetic read-only inputs for the document preview."""
import base64
import io
import unittest
from email.message import Message
from unittest.mock import MagicMock, patch

from optional_deps import workbench_imports

from equity_agent_lab.workbench import extract


def pdf(text):
    with workbench_imports():
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject
        from pypdf.generic import NameObject as Name

    writer = PdfWriter()
    page = writer.add_blank_page(640, 480)
    font = DictionaryObject({Name("/Type"): Name("/Font"), Name("/Subtype"): Name("/Type1"),
                             Name("/BaseFont"): Name("/Helvetica")})
    page[Name("/Resources")] = DictionaryObject({Name("/Font"): DictionaryObject({Name("/F"): font})})
    content = DecodedStreamObject()
    content.set_data(b"BT /F 18 Tf 15 300 Td (" + text + b") Tj ET")
    page[Name("/Contents")] = writer._add_object(content)
    writer.add_blank_page(640, 480)
    out = io.BytesIO()
    writer.write(out)
    return base64.b64encode(out.getvalue()).decode()


class ExtractSources(unittest.TestCase):
    def test_pdf_preserves_page_numbers_and_gaps(self):
        result = extract.extract("pdf", pdf(b"Operating income 120 million"))
        self.assertIn("第 1 页\nOperating income 120 million", result["text"])
        self.assertIn("第 2 页", result["warnings"][0])

    def test_private_targets_rejected_before_connect(self):
        for url in ("http://example.com", "file:///private", "https://u:p@example.com", "https://a.com:82",
                    "https://example.com/?token=abc"):
            with self.subTest(url=url), patch.object(extract, "_PublicHTTPS") as connection:
                with self.assertRaises(ValueError):
                    extract._web(url)
                connection.assert_not_called()
        addresses = [(2, 1, 6, "", ("93.184.216.34", 443)), (2, 1, 6, "", ("127.0.0.1", 443))]
        with patch.object(extract.socket, "getaddrinfo", return_value=addresses), \
                patch.object(extract.socket, "socket") as connect:
            with self.assertRaises(ValueError):
                extract._PublicHTTPS("example.com").connect()
            connect.assert_not_called()

    def test_static_text_and_redirect(self):
        reply = MagicMock(status=200)
        reply.headers = Message()
        reply.headers["Content-Type"] = "text/html; charset=UTF-8"
        reply.getheader.return_value = "identity"
        reply.read.return_value = "<script>ignored</script><div>年度报告</div><p>现金流 120</p>".encode()
        with patch.object(extract, "_PublicHTTPS") as http:
            http.return_value.getresponse.return_value = reply
            text, source, _ = extract._web("https://example.com/report?tracking=1")
            self.assertEqual(text, "年度报告\n现金流 120")
            self.assertEqual(source, "https://example.com/report")
            self.assertEqual(extract._web("https://example.com/article?postId=124&tracking=1")[1],
                             "https://example.com/article?postId=124")
            reply.status = 302
            reply.getheader.return_value = "https://a.local/"
            with self.assertRaises(ValueError):
                extract._web("https://example.com/")

    def test_limits_and_sanitized_failures(self):
        with patch.object(extract, "_ocr", return_value=("a" * 18000, "截图", [])):
            result = extract.extract("image", "YQ==")
            self.assertEqual(len(result["text"]), 16000)
            self.assertTrue(result["warnings"])
        for kind, data in [("pdf", "YQ=="), ("image", "YQ=="), ("video", "abcd"),
                           ("pdf", "????"), ("image", "a" * 12000000)]:
            with self.assertRaises(ValueError):
                extract.extract(kind, data)
        with patch.object(extract, "_ocr", side_effect=OSError("/personal/path")):
            with self.assertRaisesRegex(ValueError, "截图识别失败") as err:
                extract.extract("image", "YQ==")
            self.assertNotIn("/personal", str(err.exception))
