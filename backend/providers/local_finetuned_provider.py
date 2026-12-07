"""CodeGuardian AI - Local Fine-Tuned Model Provider (PEFT LoRA & GGUF).

Supports:
1. GGUF quantized models via `llama-cpp-python` (recommended for 4GB-8GB consumer GPUs / CPU).
2. Hugging Face + PEFT LoRA adapters (e.g., `models/adapter_config.json` + `adapter_model.safetensors`)
   via `transformers` + `peft` + `torch`, with safe CUDA/VRAM/CPU fallback.
"""
import asyncio
import json
import logging
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.core.config import settings
from backend.providers.base import AIProvider

logger = logging.getLogger("codeguardian.local_llm")


def _extract_json_payload(raw_text: str) -> str:
    """Clean model output and isolate the outermost JSON object if present."""
    cleaned = raw_text.strip()
    # Strip thinking blocks if a reasoning model emits <think>...</think>
    cleaned = re.sub(r"<think>.*?</think>", "", cleaned, flags=re.DOTALL | re.IGNORECASE).strip()
    # Strip markdown code fences
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"\s*```$", "", cleaned, flags=re.MULTILINE).strip()

    try:
        json.loads(cleaned)
        return cleaned
    except json.JSONDecodeError:
        pass

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        candidate = cleaned[start : end + 1]
        try:
            json.loads(candidate)
            return candidate
        except json.JSONDecodeError:
            fixed = re.sub(r",\s*([\]}])", r"\1", candidate)
            try:
                json.loads(fixed)
                return fixed
            except json.JSONDecodeError:
                return candidate
    return cleaned


class LocalFineTunedProvider(AIProvider):
    """Singleton-backed local inference provider for fine-tuned CodeGuardian weights."""

    _lock = threading.Lock()
    _cached_key: Optional[str] = None
    _backend_kind: Optional[str] = None  # "gguf" | "peft" | "hf"
    _llama_model: Any = None
    _hf_model: Any = None
    _hf_tokenizer: Any = None
    _chat_template: Optional[str] = None

    def __init__(self, model_path: Optional[str] = None):
        self.model_path = self._resolve_model_path(model_path)
        self.max_new_tokens = settings.LOCAL_MAX_NEW_TOKENS

    @staticmethod
    def _resolve_model_path(explicit: Optional[str] = None) -> Path:
        if explicit:
            return Path(explicit).expanduser().resolve()
        if settings.LOCAL_MODEL_PATH:
            return Path(settings.LOCAL_MODEL_PATH).expanduser().resolve()
        for folder_name in ("models", "model"):
            candidate = settings.BASE_DIR / folder_name
            if candidate.exists():
                return candidate.resolve()
        return (settings.BASE_DIR / "models").resolve()

    def inspect_weights(self) -> Dict[str, Any]:
        """Inspect the local model directory without loading heavy weights."""
        info: Dict[str, Any] = {
            "path": str(self.model_path),
            "exists": self.model_path.exists(),
            "format": "missing",
            "base_model": None,
            "has_chat_template": False,
            "files": [],
        }
        if not self.model_path.exists():
            return info

        if self.model_path.is_file() and self.model_path.suffix.lower() == ".gguf":
            info["format"] = "gguf"
            info["files"] = [self.model_path.name]
            return info

        if self.model_path.is_dir():
            files = [p.name for p in self.model_path.iterdir() if p.is_file()]
            info["files"] = sorted(files)
            gguf_files = [p for p in self.model_path.iterdir() if p.is_file() and p.suffix.lower() == ".gguf"]
            info["has_chat_template"] = (self.model_path / "chat_template.jinja").exists()

            if gguf_files:
                info["format"] = "gguf"
                info["gguf_file"] = str(gguf_files[0])
            elif (self.model_path / "adapter_config.json").exists():
                info["format"] = "peft_lora"
                try:
                    cfg = json.loads((self.model_path / "adapter_config.json").read_text(encoding="utf-8"))
                    info["base_model"] = cfg.get("base_model_name_or_path")
                    info["lora_r"] = cfg.get("r")
                    info["lora_alpha"] = cfg.get("lora_alpha")
                except Exception:
                    pass
            elif (self.model_path / "config.json").exists():
                info["format"] = "hf_merged"
        return info

    def _format_chatml_prompt(self, system_prompt: str, user_prompt: str) -> str:
        """Render prompt using tokenizer/Jinja template or exact Qwen ChatML markers."""
        messages: List[Dict[str, str]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        if self._hf_tokenizer is not None and hasattr(self._hf_tokenizer, "apply_chat_template"):
            try:
                return self._hf_tokenizer.apply_chat_template(
                    messages,
                    tokenize=False,
                    add_generation_prompt=True,
                )
            except Exception as e:
                logger.debug("Tokenizer chat template fallback triggered: %s", e)

        if self._chat_template:
            try:
                from jinja2 import Template
                return Template(self._chat_template).render(
                    messages=messages,
                    add_generation_prompt=True,
                    tools=None,
                )
            except Exception as e:
                logger.debug("Jinja chat_template fallback triggered: %s", e)

        # Canonical Qwen2.5-Coder ChatML fallback matching models/chat_template.jinja
        return (
            f"<|im_start|>system\n{system_prompt}<|im_end|>\n"
            f"<|im_start|>user\n{user_prompt}<|im_end|>\n"
            "<|im_start|>assistant\n"
        )

    def _ensure_loaded(self) -> None:
        cache_key = str(self.model_path)
        if self._cached_key == cache_key and (self._llama_model is not None or self._hf_model is not None):
            return

        info = self.inspect_weights()
        if not info["exists"] or info["format"] == "missing":
            raise RuntimeError(
                f"Local fine-tuned model directory/file not found at '{self.model_path}'. "
                "Place GGUF weights or PEFT LoRA weights in 'models/', or set CODEGUARDIAN_AI_PROVIDER=mock/gemini."
            )

        tpl_path = self.model_path / "chat_template.jinja" if self.model_path.is_dir() else None
        if tpl_path and tpl_path.exists():
            self._chat_template = tpl_path.read_text(encoding="utf-8")

        fmt = info["format"]

        if fmt == "gguf":
            gguf_target = self.model_path if self.model_path.is_file() else Path(info["gguf_file"])
            try:
                from llama_cpp import Llama
            except ImportError as e:
                raise RuntimeError(
                    f"GGUF model detected at '{gguf_target}', but 'llama-cpp-python' is not installed. "
                    "Install it (`pip install llama-cpp-python`) or configure Ollama/Gemini/mock in .env."
                ) from e

            logger.info("Loading GGUF fine-tuned model: %s", gguf_target)
            self._llama_model = Llama(
                model_path=str(gguf_target),
                n_ctx=settings.LOCAL_CONTEXT_WINDOW,
                n_gpu_layers=-1,  # offloads what fits in VRAM and runs remaining layers on CPU
                verbose=False,
            )
            self._backend_kind = "gguf"
            self._cached_key = cache_key
            return

        # PEFT LoRA or Hugging Face merged weights
        try:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer
        except ImportError as e:
            raise RuntimeError(
                f"Local PEFT/HF weights found at '{self.model_path}' (base: {info.get('base_model')}), "
                "but required ML dependencies ('torch', 'transformers', 'peft') are not installed in this Python "
                "environment. Either install the local ML extras on Python 3.11/3.12, convert the adapter to GGUF "
                "for Ollama/llama.cpp, or set CODEGUARDIAN_AI_PROVIDER=gemini / mock in .env."
            ) from e

        base_model_id = settings.LOCAL_BASE_MODEL or info.get("base_model")
        if fmt == "peft_lora" and not base_model_id:
            raise RuntimeError(
                f"PEFT adapter at '{self.model_path}' does not specify 'base_model_name_or_path' in adapter_config.json."
            )

        load_target = base_model_id if fmt == "peft_lora" else str(self.model_path)
        has_cuda = torch.cuda.is_available()
        vram_gb = (torch.cuda.get_device_properties(0).total_memory / (1024 ** 3)) if has_cuda else 0.0

        kwargs: Dict[str, Any] = {"trust_remote_code": True}
        if has_cuda:
            kwargs["device_map"] = "auto"
            kwargs["torch_dtype"] = torch.float16
            if vram_gb < 6.0:
                logger.warning(
                    "Detected %.2f GB CUDA VRAM; 7B weights may spill to CPU RAM or fail if <6GB free. "
                    "Trying 4-bit bitsandbytes / auto offload.",
                    vram_gb,
                )
            try:
                from transformers import BitsAndBytesConfig
                import bitsandbytes  # noqa: F401
                kwargs["quantization_config"] = BitsAndBytesConfig(
                    load_in_4bit=True,
                    bnb_4bit_compute_dtype=torch.float16,
                    bnb_4bit_quant_type="nf4",
                    llm_int8_enable_fp32_cpu_offload=True,
                )
            except ImportError:
                pass
        else:
            logger.warning("CUDA not available; loading local model on CPU (float32).")
            kwargs["device_map"] = "cpu"
            kwargs["torch_dtype"] = torch.float32

        logger.info("Loading tokenizer & base model '%s'...", load_target)
        tokenizer = AutoTokenizer.from_pretrained(str(self.model_path), trust_remote_code=True)
        model = AutoModelForCausalLM.from_pretrained(load_target, **kwargs)

        if fmt == "peft_lora":
            try:
                from peft import PeftModel
            except ImportError as e:
                raise RuntimeError(
                    "PEFT adapter detected, but 'peft' package is not installed (`pip install peft`)."
                ) from e
            logger.info("Attaching LoRA adapter from '%s'...", self.model_path)
            model = PeftModel.from_pretrained(model, str(self.model_path))

        model.eval()
        self._hf_tokenizer = tokenizer
        self._hf_model = model
        self._backend_kind = fmt
        self._cached_key = cache_key

    def _run_sync_inference(self, prompt: str, temperature: float) -> str:
        with self._lock:
            self._ensure_loaded()

            if self._backend_kind == "gguf":
                out = self._llama_model(
                    prompt,
                    max_tokens=self.max_new_tokens,
                    temperature=max(0.01, temperature),
                    stop=["<|im_end|>", "<|endoftext|>"],
                )
                return out["choices"][0]["text"]

            import torch
            inputs = self._hf_tokenizer(prompt, return_tensors="pt")
            device = next(self._hf_model.parameters()).device
            inputs = {k: v.to(device) for k, v in inputs.items()}
            with torch.no_grad():
                output_ids = self._hf_model.generate(
                    **inputs,
                    max_new_tokens=self.max_new_tokens,
                    do_sample=temperature > 0.05,
                    temperature=max(0.05, temperature),
                    pad_token_id=self._hf_tokenizer.eos_token_id,
                )
            gen_ids = output_ids[0][inputs["input_ids"].shape[1] :]
            return self._hf_tokenizer.decode(gen_ids, skip_special_tokens=True)

    async def generate_completion(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        response_schema: Optional[Dict[str, Any]] = None,
    ) -> str:
        try:
            prompt = self._format_chatml_prompt(system_prompt, user_prompt)
            raw = await asyncio.to_thread(self._run_sync_inference, prompt, temperature)
            extracted = _extract_json_payload(raw)

            # Retry once with explicit strict JSON reminder if output wasn't valid JSON
            try:
                json.loads(extracted)
                return extracted
            except json.JSONDecodeError:
                retry_user = (
                    f"{user_prompt}\n\n"
                    "CRITICAL: Your previous response was not valid JSON. "
                    "Respond ONLY with a single valid JSON object starting with '{' and ending with '}'."
                )
                retry_prompt = self._format_chatml_prompt(system_prompt, retry_user)
                raw_retry = await asyncio.to_thread(self._run_sync_inference, retry_prompt, 0.05)
                return _extract_json_payload(raw_retry)
        except Exception as e:
            raise
