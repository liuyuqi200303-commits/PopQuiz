"""验证配对实验的隔离、断点续跑和报告口径，禁止外部请求。"""

import io
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from . import adaptive_live as experiment
from .adaptive import ReplayAuthor


class PairedGenerationTests(TestCase):
    def test_paired_batches(self):
        class OfflineAuthor(ReplayAuthor):
            model = experiment.MODEL

            def generate_candidate_batch(self, goal, *, learning_tools=None, targets=None):
                self.tools.append(learning_tools)
                self.plans.append(tuple((t["topic"], t["difficulty"]) for t in targets or []))
                return super().generate_candidate_batch(goal, targets=targets)

        author = OfflineAuthor((("列表", "基础"), ("字典", "基础")))
        author.plans, author.tools = [], []
        experiment.RESULTS.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=experiment.RESULTS.parent) as folder, redirect_stdout(io.StringIO()), \
                patch.object(experiment, "RESULTS", Path(folder) / "test.jsonl"):
            experiment.collect([], author)
            rows = experiment.read_rows()
            experiment.collect(rows, author)
            self.assertEqual(len(author.plans), 12)
            self.assertFalse(any(author.tools))
            cases = {c.name: c for c in experiment.SAMPLES}
            for row, plan in zip(rows, author.plans, strict=True):
                self.assertEqual(plan, cases[row["case"]].expected if row["group"] == "adaptive" else ())
                row["usage"] = dict(calls=1, missing=0, input_tokens=100, output_tokens=20)
            summary = experiment.report(rows)
            self.assertIn("6/6（100.0%）", summary)
            self.assertIn("6/10（60.0%）", summary)
            self.assertEqual(summary.count("6 | 600 | 120 | 720"), 2)
            rows[0]["usage"]["missing"] = 1
            self.assertIn("未知 | 未知 | 未知", experiment.report(rows))
            rows[0].update(failure="校验失败", questions=[])
            partial = experiment.report(rows)
            self.assertIn("普通组通过校验 5/6 批，交付命中 5/10", partial)
            self.assertIn("双方均通过校验的 5 对", partial)
            self.assertEqual(partial.count("5 | 500 | 100 | 600"), 2)
            with self.assertRaises(ValueError):
                experiment.report(rows[:-1])
            with self.assertRaises(ValueError):
                experiment.report(rows + rows[:1])
