"""CodeGuardian AI - Real-time Inline Code Completion Endpoint.
Provides Colab/Copilot-style ghost-text code completions as the developer types.
"""
from fastapi import APIRouter, HTTPException
from shared.schemas.models import CompletionRequest, CompletionResponse
from backend.providers.factory import get_ai_provider

router = APIRouter(prefix="/complete", tags=["Completion"])


@router.post("", response_model=CompletionResponse)
async def complete_code(payload: CompletionRequest):
    """Generate real-time inline ghost-text code completion."""
    prefix = payload.prefix_code[-1200:] if len(payload.prefix_code) > 1200 else payload.prefix_code
    suffix = payload.suffix_code[:400] if len(payload.suffix_code) > 400 else payload.suffix_code

    # Fast heuristic local completion if prefix ends with specific common triggers
    trimmed_last_line = prefix.splitlines()[-1].strip() if prefix.splitlines() else ""
    
    if trimmed_last_line.startswith("if __name__ =="):
        return CompletionResponse(completion=' "__main__":\n    main()')

    try:
        provider = get_ai_provider()
        from backend.providers.mock_provider import MockAIProvider
        if isinstance(provider, MockAIProvider):
            return CompletionResponse(completion="", confidence=0.0)
        system_prompt = (
            "You are an ultra-fast real-time inline code autocomplete engine like GitHub Copilot or Google Colab.\n"
            f"Language: {payload.language}\n"
            "Return ONLY the exact characters/lines that should be inserted immediately at the cursor position.\n"
            "DO NOT include markdown code fences (no ```).\n"
            "DO NOT repeat the prefix code.\n"
            "DO NOT include explanations."
        )
        user_prompt = (
            f"--- CODE BEFORE CURSOR ---\n{prefix}\n"
            f"<CURSOR>\n"
            f"--- CODE AFTER CURSOR ---\n{suffix}\n\n"
            "Complete the code at <CURSOR>:"
        )

        res = await provider.generate_completion(system_prompt, user_prompt, temperature=0.1)
        # Clean any accidental fences or prefix repeats
        clean_text = res.strip("` \t\r\n")
        if clean_text.startswith("python") or clean_text.startswith("javascript") or clean_text.startswith("typescript"):
            clean_text = clean_text.split("\n", 1)[-1].strip()
            
        return CompletionResponse(completion=clean_text, confidence=0.85)
    except Exception:
        # Fallback empty completion on failure/timeout
        return CompletionResponse(completion="", confidence=0.0)

