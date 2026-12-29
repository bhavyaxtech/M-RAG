"""Optional request and Azure usage limits for the public demo."""

from collections import deque
from collections.abc import Iterator
from pathlib import Path
from threading import Lock
from time import monotonic

from fastapi import HTTPException

from api.models import ChatRequest
from scripts.usage_budget import CURRENT_BUDGET, UsageBudget


class DemoLimits:
    def __init__(self, ledger: Path, budget_usd: float | None = None) -> None:
        self.budget = None if budget_usd is None else UsageBudget(ledger, budget_usd)
        self.recent_requests: deque[float] = deque()
        self.lock = Lock()

    def admit(self, request: ChatRequest) -> None:
        max_sources = 8 if request.scope == "collection" else 5
        if request.k > max_sources:
            raise HTTPException(status_code=422, detail=f"This chat can retrieve up to {max_sources} sources per question.")
        if (
            len(request.message) > 2000
            or sum(len(turn.content) for turn in request.history[-6:]) > 24000
        ):
            raise HTTPException(status_code=413, detail="Question or conversation is too long for the public demo.")

        with self.lock:
            now = monotonic()
            while self.recent_requests and now - self.recent_requests[0] >= 60:
                self.recent_requests.popleft()
            if len(self.recent_requests) >= 6:
                raise HTTPException(
                    status_code=429,
                    detail="The public demo is busy. Try again in a minute.",
                    headers={"Retry-After": "60"},
                )
            self.recent_requests.append(now)

    def stream(self, events: Iterator[str]) -> Iterator[str]:
        if self.budget is None:
            yield from events
            return
        while True:
            # Starlette may advance the iterator in a different thread or context
            # on each step. Install the budget only while processing that step.
            token = CURRENT_BUDGET.set(self.budget)
            try:
                event = next(events)
            except StopIteration:
                return
            finally:
                CURRENT_BUDGET.reset(token)
            yield event
