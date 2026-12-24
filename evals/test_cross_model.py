from unittest import TestCase
from unittest.mock import Mock

from backend.app.domain.audit import AuditDecision, IndependentSolution
from .arbitration import full_trial, samples
from .cross_model import MODEL, SOLVER, SplitRoles, report


class CrossModelTests(TestCase):
    def test_split_roles_and_metrics(self):
        cases = samples()
        solver = Mock(model=SOLVER)
        judge = Mock(model=MODEL)
        baseline, mixed = {}, {}
        for key, case in cases.items():
            ambiguous = not case.ground_truth
            solver.solve_for_audit.return_value = IndependentSolution(case.reference, True, not ambiguous, "回放")
            baseline[key] = full_trial(SplitRoles(solver, judge), case)
            judge.judge_question.return_value = AuditDecision("revise", "回放", "independent")
            solver.solve_for_audit.return_value = IndependentSolution(case.ground_truth or "", True, not ambiguous, "回放")
            mixed[key] = full_trial(SplitRoles(solver, judge), case)
            solver.solve_for_audit.assert_called_with(case.question)
            if case.category == "wrong_reference":
                judge.judge_question.assert_called_with(case.question, case.reference, case.ground_truth)
        self.assertEqual(judge.judge_question.call_count, 6)
        solver.judge_question.assert_not_called()
        judge.solve_for_audit.assert_not_called()
        summary = report(cases, baseline, mixed)
        self.assertIn("异构 | 12/12 | 10/10 | 10/10 | 0/6", summary)
        self.assertIn("4/10 | 6/6", summary)
        mixed.pop("pq_113")
        with self.assertRaises(ValueError):
            report(cases, baseline, mixed)
