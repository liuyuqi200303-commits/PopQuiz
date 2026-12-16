"""用单调时钟计量随机提醒间隔。"""

import math
import random
import time
from typing import Callable

DEFAULT_MINUTES = (5, 15)
MAX_INTERVAL_MINUTES = 120


class ReminderSchedule:
    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        choose_seconds: Callable[[int, int], int] = random.randint,
    ) -> None:
        self._clock = clock
        self._choose_seconds = choose_seconds
        self.minutes = DEFAULT_MINUTES
        self._deadline: float | None = None
        self.duration = 0

    def start(self) -> None:
        lower, upper = self.minutes
        self.duration = self._choose_seconds(lower * 60, upper * 60)
        self._deadline = self._clock() + self.duration

    def cancel(self) -> None:
        self._deadline = None
        self.duration = 0

    @property
    def remaining(self) -> int:
        if self._deadline is None:
            return 0
        return max(0, math.ceil(self._deadline - self._clock()))
