"""Local LLM client (Ollama). No data leaves the machine.

Only the Ollama HTTP API (`/api/chat`, `/api/tags`) is used.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Protocol

import httpx

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


class LLM(Protocol):
    model: str

    def chat(self, messages: list[dict], *, json_mode: bool = False, temperature: float = 0.4) -> str: ...


_THINK = re.compile(r"<think>.*?</think>", re.S)


def strip_thinking(text: str) -> str:
    return _THINK.sub("", text).strip()


def parse_json(text: str) -> dict:
    """Parse model output as a JSON object, tolerating code fences / stray prose."""
    text = strip_thinking(text)
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise LLMError("Model did not return JSON")
        try:
            obj = json.loads(text[start:end + 1])
        except json.JSONDecodeError as exc:
            raise LLMError(f"Model returned invalid JSON: {exc}") from exc
    if not isinstance(obj, dict):
        raise LLMError("Model JSON was not an object")
    return obj


class OllamaLLM:
    def __init__(self, base_url: str, model: str, num_ctx: int = 8192, timeout: float = 300.0,
                 num_gpu: int | None = None):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.num_ctx = num_ctx
        self.timeout = timeout
        self.num_gpu = num_gpu

    def health(self) -> dict:
        """Return {'ok': bool, 'models': [...], 'model_present': bool, 'error': str?}."""
        try:
            r = httpx.get(f"{self.base_url}/api/tags", timeout=5)
            r.raise_for_status()
            names = [m.get("name", "") for m in r.json().get("models", [])]
            want = self.model if ":" in self.model else self.model + ":latest"
            return {"ok": True, "models": names, "model_present": want in names or self.model in names}
        except Exception as exc:
            return {"ok": False, "models": [], "model_present": False, "error": str(exc)}

    def chat(self, messages: list[dict], *, json_mode: bool = False, temperature: float = 0.4) -> str:
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": temperature, "num_ctx": self.num_ctx},
        }
        if self.num_gpu is not None:
            payload["options"]["num_gpu"] = self.num_gpu  # 0 = run on CPU
        if json_mode:
            payload["format"] = "json"
        try:
            r = httpx.post(f"{self.base_url}/api/chat", json=payload, timeout=self.timeout)
        except httpx.HTTPError as exc:
            raise LLMError(f"Cannot reach Ollama at {self.base_url}: {exc}") from exc
        if r.status_code != 200:
            raise LLMError(f"Ollama error {r.status_code}: {r.text[:300]}")
        content = (r.json().get("message") or {}).get("content", "")
        return strip_thinking(content)
