from collections import Counter
from unittest import TestCase

from backend.app.services.practice import PracticeService
from backend.app.services.routing_policy import select_route
from .dataset import Replay
from .routing import measure, report, samples
from .runner import ReplayModel


class RoutingTests(TestCase):
    def test_paired_routes(self):
        paths = Counter()
        cases = samples()
        rows = []
        for case in cases:
            reply = Replay(id=case.id, solver=case.ground_truth or "A",
                           has_unique_answer=case.expected != "abstain",
                           judge="independent" if case.category == "wrong_reference" else None)
            service = PracticeService(ReplayModel(reply))
            before = measure("baseline", service, case)
            after = measure("routed", service, case)
            rows.extend([before, after])
            self.assertEqual(before["routes"], ["verify"])
            self.assertEqual(before["actual"], case.expected, case.id)
            self.assertEqual(after["actual"], case.expected, case.id)
            self.assertEqual(after["routes"][0], select_route(case.question, "objective", True).route)
            paths[after["routes"][0]] += 1
        self.assertEqual(paths, {"local": 4, "quick": 4, "verify": 4})
        self.assertIn("全部 · 路由 | 12/12 | 10/10", report(cases, rows))
        with self.assertRaises(ValueError):
            report(cases, rows[:-1])
