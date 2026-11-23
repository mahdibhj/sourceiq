"""The PDF renderer fetches nothing outside the document
(docs/SECURITY_REVIEW.md, WeasyPrint finding)."""

from unittest.mock import patch

from django.test import SimpleTestCase

from .renderers.pdf import render_pdf


class PdfExternalFetchTests(SimpleTestCase):
    def test_file_and_http_urls_are_never_opened(self):
        html = (
            "<html><head><style>body{background:url(http://169.254.169.254/latest/meta-data/)}</style>"
            '<link rel="stylesheet" href="http://redis:6379/"></head>'
            '<body><img src="file:///etc/hostname"><p>hello</p>'
            '<img src="data:image/gif;base64,R0lGODlhAQABAAAAACw=">'
            "</body></html>"
        )
        from weasyprint import URLFetcher

        opened = []
        real_open = URLFetcher.open

        def spy(self, request, *args, **kwargs):
            opened.append(getattr(request, "full_url", request))
            return real_open(self, request, *args, **kwargs)

        with patch.object(URLFetcher, "open", spy):
            pdf = render_pdf(html)
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertTrue(all(str(url).startswith("data:") for url in opened), opened)
