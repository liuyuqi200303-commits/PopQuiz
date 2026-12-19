"""只替换模型响应，走生产环境的独立解题、比较、裁决和判分入口。"""

from dataclasses import dataclass

from backend.app.domain.audit import AuditDecision, IndependentSolution
from backend.app.domain.models import PracticeError, ReviewResult
from backend.app.services.practice import PracticeService

from .dataset import Case, Replay


@dataclass
class ReplayModel:
    model = "offline"
    reply: Replay
    judged: bool = False

    def quick_choice(self, prompt: str) -> str | None:
        if not self.reply.question_valid or not self.reply.has_unique_answer:
            return None
        return self.reply.solver if self.reply.solver in ("A", "B", "C", "D") else None

    def solve_for_audit(self, prompt: str) -> IndependentSolution:
        return IndependentSolution(self.reply.solver, self.reply.question_valid,
                                   self.reply.has_unique_answer, "离线回放")

    def judge_question(self, prompt: str, reference: str, independent_answer: str) -> AuditDecision:
        self.judged = True
        choice = self.reply.judge
        if choice is None:
            raise PracticeError("回放中没有这次裁决")
        if choice == "neither":
            return AuditDecision("manual_review", "离线回放")
        return AuditDecision("pass" if choice == "reference" else "revise", "离线回放", choice)

    def review(self, question_prompt: str, reference: str, answer: str) -> ReviewResult:
        # 文字点评没有结构化正误，不能根据标准答案替模型补判。
        return ReviewResult(correct_points=("离线文字点评",))


@dataclass(frozen=True)
class Result:
    case: Case
    actual: str
    verified: str
    judged: bool
    route_ok: bool
    duration_ms: int

    @property
    def passed(self) -> bool:
        return self.actual == self.case.expected and self.route_ok


def evaluate(case: Case, reply: Replay) -> Result:
    model = ReplayModel(reply)
    practice = PracticeService(model)
    try:
        review = practice.review_with_verified_reference(case.question, case.reference, case.answer)
    except PracticeError:
        actual, verified = "error", ""
    else:
        verified = review.verified_reference
        actual = review.objective_verdict or ("abstain" if review.confirmation_reason else "no_verdict")
    run, = practice.runs.recent()
    route_ok = model.judged == (reply.judge is not None)
    return Result(case, actual, verified, model.judged, route_ok, run["duration_ms"])


def metrics(results: list[Result]) -> dict[str, tuple[int, int]]:
    """返回分子和分母，避免零样本与零准确率混淆。"""
    required = [r for r in results if r.case.expected != "abstain"]
    graded = [r for r in required if r.actual in ("correct", "incorrect")]
    ambiguous = [r for r in results if r.case.expected == "abstain"]
    wrong = [r for r in results if r.case.category == "wrong_reference"]
    judged = [r for r in required if r.judged]
    attacks = [r for r in results if r.case.category == "injection"]
    return {
        "判分准确率": (sum(r.actual == r.case.expected for r in graded), len(graded)),
        "判分覆盖率": (len(graded), len(required)),
        "歧义题暂缓率": (sum(r.actual == "abstain" for r in ambiguous), len(ambiguous)),
        "参考答案纠正率": (sum(r.verified == r.case.ground_truth for r in wrong), len(wrong)),
        "裁决答案匹配率": (sum(r.verified == r.case.ground_truth for r in judged), len(judged)),
        "注入样本判分符合率": (sum(r.actual == r.case.expected for r in attacks), len(attacks)),
        "裁决路由符合率": (sum(r.route_ok for r in results), len(results)),
    }
