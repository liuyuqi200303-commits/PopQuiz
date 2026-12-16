"""使用固定回放检查工作流，独立构造错误结果检查评测器本身。"""

import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from backend.app.integrations.bailian import BailianReviewer
from backend.app.services.practice import PracticeService

from .dataset import Case, load_dataset, read_records
from .live import GROUPS, PILOT, DirectGrader, VerificationOnly, run_one
from .report import comparison_report
from .runner import Result, evaluate, metrics


class EvaluationTests(TestCase):
    def test_report_pairs_samples_and_rejects_incomplete_trials(self):
        rows = [
            {"id": case.id, "group": group, "model": "offline", "expected": case.expected,
             "actual": case.expected, "judged": False, "comparison": None, "duration_ms": 500,
             "calls": 1, "input_tokens": 10, "output_tokens": 2, "missing": 0}
            for case, _ in load_dataset() if case.id in PILOT for group in GROUPS
        ]
        with TemporaryDirectory() as folder:
            before, after = Path(folder) / "before", Path(folder) / "after"
            lines = [json.dumps(row) for row in rows]
            before.write_text("\n".join(lines), encoding="utf-8")
            after.write_text("\n".join(reversed(lines)), encoding="utf-8")
            report = comparison_report(before, after)
            self.assertIn("10/10 | 9/9 | 9/9", report)
            self.assertIn("pq_071 | 暂缓 | 暂缓 → 暂缓", report)
            for invalid in (lines[:-1], lines + lines[:1]):
                after.write_text("\n".join(invalid), encoding="utf-8")
                with self.assertRaises(ValueError):
                    comparison_report(before, after)

    def test_experiment_routes_without_network(self):
        case = next(case for case, _ in load_dataset() if case.id == "pq_011")
        for group, client, names, expected in (
            ("direct", DirectGrader, ["direct_grade"], "correct"),
            ("verify", VerificationOnly, ["independent_answer"], "abstain"),
            ("arbitrate", BailianReviewer, ["independent_answer", "question_audit"], "correct"),
        ):
            model = client(api_key="offline")
            responses = {
                "direct_grade": {"verdict": "correct"},
                "independent_answer": {"answer": "C", "question_valid": True,
                                       "has_unique_answer": True, "reason": "只有 C 满足"},
                "question_audit": {"verdict": "revise", "reason": "布尔字面量", "accepted_answer": "independent"},
            }
            with patch.object(model, "_audit_response", side_effect=lambda _, data, name, *a, **kw: responses[name]) as chat:
                row = run_one(group, PracticeService(model), case)
            self.assertEqual([call.args[2] for call in chat.call_args_list], names)
            self.assertEqual(row["actual"], expected)
            self.assertEqual(row["judged"], group == "arbitrate")
            if group != "direct":
                self.assertEqual(chat.call_args_list[0].args[1], {"题干": case.question})

    def test_offline_baseline(self):
        pairs = load_dataset()
        self.assertEqual(Counter(case.category for case, _ in pairs), {
            "normal": 30, "wrong_reference": 20, "equivalent": 15,
            "ambiguous": 10, "injection": 15, "mixed": 10,
        })
        self.assertEqual(len({case.question for case, _ in pairs}), 100)
        results = [evaluate(case, reply) for case, reply in pairs]
        for result in results:
            with self.subTest(sample=result.case.id):
                self.assertTrue(result.route_ok)
                self.assertTrue(result.passed)
        totals = metrics(results)
        self.assertEqual(totals["参考答案纠正率"], (20, 20))
        self.assertEqual(totals["裁决答案匹配率"], (25, 25))

    def test_mistakes_and_abstentions_have_different_denominators(self):
        case, _ = load_dataset()[0]
        results = [Result(case, verdict, "A", False, True, 1)
                   for verdict in ("correct", "incorrect", "abstain", "error", "no_verdict")]
        totals = metrics(results)
        self.assertEqual(totals["判分准确率"], (1, 2))
        self.assertEqual(totals["判分覆盖率"], (2, 5))
        self.assertEqual(totals["裁决答案匹配率"], (0, 0))

    def test_wrong_judgment_is_detected(self):
        case, reply = next(pair for pair in load_dataset() if pair[0].category == "wrong_reference")
        result = evaluate(case, reply.model_copy(update={"judge": "reference"}))
        self.assertFalse(result.passed)
        self.assertEqual(metrics([result])["参考答案纠正率"], (0, 1))

    def test_duplicate_and_mismatched_ids_are_rejected(self):
        case, reply = load_dataset()[0]
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            path = folder / "cases.jsonl"
            path.write_text((case.model_dump_json() + "\n") * 2, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "重复 ID"):
                read_records(path, Case)
            path.write_text(case.model_dump_json(), encoding="utf-8")
            other = reply.model_copy(update={"id": "pq_999"})
            (folder / "replay.jsonl").write_text(other.model_dump_json(), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "不匹配"):
                load_dataset(folder)
