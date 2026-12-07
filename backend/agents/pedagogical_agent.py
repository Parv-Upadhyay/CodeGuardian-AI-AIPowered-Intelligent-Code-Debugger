"""CodeGuardian AI - Pedagogical Mentorship & Scaffolding Agent.
Crafts progressive, level-appropriate learning guidance for students and developers.
Implements 'Faded Scaffolding' across Easy, Medium, and Hard difficulty levels.
"""
from typing import Dict, Any, List, Optional
from backend.agents.base import BaseAgent
from backend.providers.base import AIProvider
from shared.schemas.models import LearningGuidance
from backend.agents.reply_schemas import PedagogicalReply


class PedagogicalAgent(BaseAgent):
    def __init__(self, provider: AIProvider):
        super().__init__(provider, "Pedagogical Code Mentor & Scaffolding Agent")

    async def generate_guidance(
        self,
        issue_title: str,
        root_cause: str,
        code_context: Dict[str, Any],
        difficulty: str = "easy",
        original_code: str = "",
        replacement_code: str = ""
    ) -> LearningGuidance:
        """Synthesize tailored pedagogical feedback based on learner difficulty."""
        diff_lower = difficulty.lower()

        prompt = (
            f"You are CodeGuardian's master computer science tutor and programming mentor.\n"
            f"A learner has encountered a bug in their code. Your goal is NOT to simply do all their work for them,\n"
            f"but to guide them to understand the core concept and learn how to debug from zero to advanced.\n\n"
            f"Difficulty Level: {diff_lower.upper()}\n"
            f"Issue Title: {issue_title}\n"
            f"Root Cause: {root_cause}\n"
            f"Original Flawed Code:\n{original_code or code_context.get('code_snippet', '')}\n"
            f"Target Clean Fix:\n{replacement_code}\n\n"
            "Difficulty Scaffolding Rules:\n"
            "- EASY (Beginner / Zero-to-One):\n"
            "  * Use zero intimidating jargon. Explain like you're speaking to someone on day 1 of coding.\n"
            "  * Provide a memorable, everyday analogy (e.g. baking recipe, post office boxes, traffic lights).\n"
            "  * Provide 3 very gentle, progressive hints.\n"
            "  * Provide an interactive 'try_it_yourself' fill-in-the-blank prompt.\n"
            "  * Highlight a clear, positive 'key_takeaway'.\n\n"
            "- MEDIUM (Intermediate):\n"
            "  * Target developers who know syntax but missed edge cases, invariants, or type contracts.\n"
            "  * Focus on boundary values (e.g. 0, None, empty list, max integer) and logical traps.\n"
            "  * Provide 3 progressive clues: (1) Socratic observation, (2) The invariant that failed, (3) Structural guidance.\n"
            "  * Challenge them to write the guard or fix themselves.\n\n"
            "- HARD (Advanced / Interview Prep / Systems):\n"
            "  * Focus on algorithmic efficiency (Big-O), memory safety, concurrency, or architectural patterns.\n"
            "  * Ask deep Socratic diagnostic questions rather than giving clues away.\n"
            "  * Do not give away the code in hints.\n\n"
            "Return JSON matching:\n"
            "{\n"
            '  "concept_title": "Short title of the fundamental concept",\n'
            '  "analogy": "Everyday analogy (null if medium/hard unless helpful)",\n'
            '  "friendly_explanation": "Pedagogical explanation oriented to learning",\n'
            '  "scaffolded_hints": ["Hint 1: Where to focus", "Hint 2: The logic trap", "Hint 3: How to correct the flow"],\n'
            '  "try_it_yourself": "A question, fill-in-the-blank, or coding challenge",\n'
            '  "guided_snippet": "A scaffolded skeleton with comments (or null)",\n'
            '  "key_takeaway": "One golden rule to remember for life",\n'
            '  "reveal_solution_warning": "Gentle nudge encouraging them to attempt it before revealing the code"\n'
            "}"
        )

        res = await self.execute(prompt, PedagogicalReply)
        return LearningGuidance(
            mode="learning",
            difficulty=diff_lower,
            concept_title=res["concept_title"],
            analogy=res.get("analogy"),
            friendly_explanation=res["friendly_explanation"],
            scaffolded_hints=res["scaffolded_hints"],
            try_it_yourself=res.get("try_it_yourself"),
            guided_snippet=res.get("guided_snippet"),
            key_takeaway=res.get("key_takeaway"),
            reveal_solution_warning=res.get("reveal_solution_warning")
        )

    def _build_deterministic_fallback(
        self,
        issue_title: str,
        root_cause: str,
        difficulty: str,
        original_code: str
    ) -> LearningGuidance:
        if difficulty == "easy":
            return LearningGuidance(
                mode="learning",
                difficulty="easy",
                concept_title=f"Learning Concept: {issue_title}",
                analogy="Think of a computer program like a recipe: if you write 'bake for -10 minutes', the oven gets confused. We need to give precise instructions!",
                friendly_explanation=f"Here is what happened: {root_cause}. When writing code, computers follow our instructions literally.",
                scaffolded_hints=[
                    "Check the condition on line where this error occurs.",
                    "Ask yourself: When should this code run? When should it NOT run?",
                    "Ensure your comparison (<, >, ==) matches what you intended in plain English."
                ],
                try_it_yourself="Can you read the condition out loud and see if the '<' or '>' sign is pointing the right way?",
                key_takeaway="Always trace through your code with concrete sample inputs (including edge and empty cases) to verify your logic.",
                reveal_solution_warning="Try fixing it yourself first — you'll learn 10x faster!"
            )
        elif difficulty == "medium":
            return LearningGuidance(
                mode="learning",
                difficulty="medium",
                concept_title=f"Edge Case & Invariant Handling: {issue_title}",
                friendly_explanation=f"Root Cause: {root_cause}. This is a classic boundary condition defect.",
                scaffolded_hints=[
                    "Observe what happens when input is at extreme boundaries (0, empty, negative, or max length).",
                    "Notice the branching: are all valid inputs handled before falling back to default?",
                    "Consider applying an explicit guard clause or invariant check before using the value."
                ],
                try_it_yourself="Write down the truth table for this condition. Which inputs produce false positives?",
                key_takeaway="Defensive programming means explicitly validating boundary conditions before processing.",
                reveal_solution_warning="Attempt to patch the condition in your editor before viewing the reference solution."
            )
        else:
            return LearningGuidance(
                mode="learning",
                difficulty="hard",
                concept_title=f"Architectural & Invariant Critique: {issue_title}",
                friendly_explanation=f"Critical logic defect detected: {root_cause}. Violates system correctness guarantees.",
                scaffolded_hints=[
                    "Inspect the preconditions and postconditions of this block.",
                    "Verify how this failure state impacts downstream callers and state invariants."
                ],
                try_it_yourself="Refactor this function to guarantee correctness under arbitrary inputs without relying on external assertions.",
                key_takeaway="Design by contract: Ensure all invariants are structurally enforced by the type system or strict preconditions.",
                reveal_solution_warning="Solve and test in your local environment before revealing the verified patch."
            )

