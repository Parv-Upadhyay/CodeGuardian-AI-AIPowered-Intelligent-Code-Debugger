"""Demo 4 - Unverifiable Fix: Honest Agent Fallback.
Demonstrates that CodeGuardian AI refuses to fabricate or guess unverified fixes
when domain constraints or requirements are ambiguous or contradictory.
"""


def complex_heuristics_resolver(state_vector: list, alpha: float) -> list:
    """Complex proprietary algorithm with unspecified domain constraints.
    CodeGuardian AI will recognize that automatic repair without specifications
    cannot be confidently validated.
    """
    if len(state_vector) == 0:
        return []
    # Ambiguous business boundary
    return [x * alpha for x in state_vector]
