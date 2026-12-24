"""How many LLM calls each node may spend, with calls reserved for the steps still to come.

An optional call runs only if, afterwards, the solution (1) and the verifier (1) can still run.
The web search has a call of its own on top: by then an unknown cause can have used all the others.
"""

from rca.schemas.state import Budget

SOLUTION, VERIFIER = 1, 1


def allowance(node: str, budget: Budget) -> int:
    """LLM calls `node` may spend now, keeping calls for the steps after it."""
    left = budget.calls_left
    if node == "log_analysis":
        return max(0, min(2, left - SOLUTION - VERIFIER))
    if node == "expand_search":
        return 1 if left - 1 >= SOLUTION + VERIFIER else 0
    if node == "solution":
        # up to 2 so a malformed answer can be repaired, but keep one for the verifier
        return max(0, min(2, left - VERIFIER)) or min(1, left)
    if node == "regenerate":
        return min(2, left)
    if node == "verifier":
        return min(1, left)
    if node == "web_search":
        return 1
    return 0


def spend(budget: Budget, calls: int, tokens: int) -> Budget:
    """The budget after a step spent `calls` calls and `tokens` tokens."""
    return budget.model_copy(
        update={
            "llm_calls_used": budget.llm_calls_used + calls,
            "tokens_used": budget.tokens_used + tokens,
        }
    )
