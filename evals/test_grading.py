from unittest import TestCase

from .grading import LABELS, MODEL, index_rows, report
from .routing import samples


class GradingTests(TestCase):
    def setUp(self):
        self.cases = samples()
        self.rows = [
            dict(id=c.id, group=g, model=MODEL, expected=c.expected, actual=c.expected,
                 duration_ms=100, calls=1, input_tokens=90, output_tokens=10,
                 missing=0, judged=False, comparison=None)
            for c in self.cases for g in LABELS
        ]

    def test_paired_changes_and_abstentions(self):
        self.rows[0]["actual"] = "abstain"
        self.rows[4]["actual"] = "correct"
        summary = report(self.cases, self.rows)
        self.assertIn("单次直接判分 | 11/12 | 9/10 | 9/9", summary)
        self.assertIn("完整核验与按需裁决改善 1 题，退步 1 题，持平 10 题", summary)
        self.assertIn("智能路由改善 1 题，退步 0 题", summary)

    def test_resume_only_missing_direct(self):
        existing = self.rows[1:]
        self.assertEqual(len(index_rows(self.cases, existing, partial=True)), 35)
        with self.assertRaises(ValueError):
            report(self.cases, existing)
        with self.assertRaises(ValueError):
            index_rows(self.cases, existing[:-1], partial=True)
        with self.assertRaises(ValueError):
            report(self.cases, self.rows + self.rows[:1])
        for change in ({"model": "other"}, {"expected": "incorrect"}, {"actual": "invalid"}):
            with self.assertRaises(ValueError):
                report(self.cases, [{**self.rows[0], **change}, *existing])
