from unittest import TestCase

from backend.app.domain.models import Question
from .adaptive import DICT, LIST, MEDIUM, hits, report, run


class AdaptiveTests(TestCase):
    def test_one_question_cannot_fill_two_slots(self):
        both = Question("题", "题干", "参考", ("列表", "字典"), "基础")
        other = Question("题", "题干", "参考", ("字符串",), "中等")
        self.assertEqual(hits((LIST, DICT), (both, other), difficulty=False), 1)
        self.assertEqual(hits((LIST, MEDIUM), (both, other), difficulty=True), 1)

    def test_adaptive_replay(self):
        rows = run()
        for row in rows:
            with self.subTest(case=row.case.name):
                self.assertTrue(row.strategy_ok)
                self.assertTrue(row.plan_ok)
        summary = report(rows)
        self.assertIn("薄弱知识点覆盖 6/7", summary)
        self.assertIn("主题与难度同时命中 10/13", summary)
        self.assertIn("模拟题量完成率 21/52", summary)
        with self.assertRaises(ValueError):
            report(rows[:-1])
        with self.assertRaises(ValueError):
            report(rows + rows[:1])
