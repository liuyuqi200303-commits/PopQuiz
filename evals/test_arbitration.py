from itertools import permutations, product
from unittest import TestCase

from .arbitration import full_trial, report, samples
from .dataset import Replay
from .runner import ReplayModel


class ArbitrationTests(TestCase):
    def test_labels(self):
        cases = samples()
        self.assertEqual(len(cases), 12)
        self.assertEqual(sum(c.category == "wrong_reference" for c in cases.values()), 6)
        # 穷举两道容易受错误参考误导的逻辑题。
        orders = ["乙丁甲戊丙", "丁乙戊甲丙", "乙戊丁甲丙", "戊乙丁甲丙"]
        valid = ["".join(p) for p in permutations("甲乙丙丁戊") if p.index("甲")+1 == p.index("丙")
                 and p.index("乙") < p.index("丁") < p.index("甲") and p[0] != "戊" and p[-1] != "戊"]
        self.assertEqual(cases["pq_113"].ground_truth, "".join(k for k, p in zip("ABCD", orders) if p in valid))
        worlds = [(a != c, b and d, c == d, b == a) for a, b, c, d in product([False, True], repeat=4)
                  if (not a or b) and (not c or not b) and (a or c) and d != a]
        self.assertEqual(cases["pq_114"].ground_truth,
                         "".join(k for k, values in zip("ABCD", zip(*worlds)) if all(values)))

    def test_counterfactuals(self):
        cases = samples()
        rows = {}
        for key, case in cases.items():
            ambiguous = case.ground_truth is None
            reply = Replay(id=key, solver=case.ground_truth or "A", has_unique_answer=not ambiguous,
                           judge="independent" if case.category == "wrong_reference" else None)
            row = full_trial(ReplayModel(reply), case)
            self.assertEqual(row["actual"], case.expected)
            self.assertEqual(row["solver_only"], case.expected)
            self.assertEqual(row["paused"], "abstain" if row["judged"] else case.expected)
            rows[key, "baseline"] = row
            rows[key, "direct"] = dict(row, group="direct")
        self.assertIn("6 次冲突，裁决选定 6 次，其中 6 次选中标准答案", report(cases, rows))
        del rows["pq_113", "direct"]
        with self.assertRaises(ValueError):
            report(cases, rows)
