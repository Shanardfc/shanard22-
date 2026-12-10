"""Local LLM client (Ollama). No data leaves the machine.

Only the Ollama HTTP API (`/api/chat`, `/api/tags`) is used.
"""
from __future__ import annotations

import http.client
import json
import logging
import re
import socket
import sys
import threading
import time
from typing import Callable, Protocol
from urllib.parse import urlsplit

import httpx

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


class LLMPreempted(LLMError):
    """A background generation was cancelled so a chat reply could run first."""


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
                 num_gpu: int | None = None, keep_alive: str = "24h"):
        self.keep_alive = keep_alive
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

    def chat(self, messages: list[dict], *, json_mode: bool = False, temperature: float = 0.4,
             on_token: Callable[[str], None] | None = None, abort: Callable[[], bool] | None = None,
             max_tokens: int | None = None) -> str:
        """Generate a reply. Streams internally so a caller can show partial text (on_token) and so a background
        job can be cancelled mid-generation (abort): closing the stream makes Ollama stop and free the CPU."""
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": True,
            "keep_alive": self.keep_alive,
            "options": {"temperature": temperature, "num_ctx": self.num_ctx},
        }
        if max_tokens:
            payload["options"]["num_predict"] = max_tokens
        if self.num_gpu is not None:
            payload["options"]["num_gpu"] = self.num_gpu  # 0 = run on CPU
        if json_mode:
            payload["format"] = "json"
        parts: list[str] = []
        preempted = threading.Event()
        done = threading.Event()
        url = urlsplit(self.base_url)
        conn_cls = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
        sock = None
        conn = conn_cls(url.hostname or "127.0.0.1", url.port or (443 if url.scheme == "https" else 80),
                        timeout=self.timeout)
        try:
            conn.connect()
            sock = conn.sock   # http.client drops conn.sock once a streaming response starts; keep our own handle
            if abort:
                # Ollama sends nothing while it reads the prompt, so watch from another thread and shut the socket
                # the moment a chat message needs the model: that unblocks our read and makes Ollama stop.
                def watch():
                    while not done.wait(0.3):
                        if abort():
                            preempted.set()
                            try:
                                sock.shutdown(socket.SHUT_RDWR)
                            except OSError:
                                pass
                            if sys.platform == "win32":
                                # Windows doesn't wake a blocked recv() on shutdown; closing the handle does.
                                # detach() first so nothing else ever closes the same handle number again.
                                try:
                                    socket.close(sock.detach())
                                except OSError:
                                    pass
                            return
                threading.Thread(target=watch, daemon=True, name="llm-preempt").start()
            conn.request("POST", (url.path.rstrip("/") or "") + "/api/chat", body=json.dumps(payload).encode(),
                         headers={"Content-Type": "application/json"})
            r = conn.getresponse()
            if r.status != 200:
                raise LLMError(f"Ollama error {r.status}: {r.read()[:300].decode(errors='replace')}")
            while True:
                line = r.readline()
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                data = json.loads(line)
                if data.get("error"):
                    raise LLMError(f"Ollama error: {data['error']}")
                piece = (data.get("message") or {}).get("content", "")
                if piece:
                    parts.append(piece)
                    if on_token:
                        on_token(piece)
                if data.get("done"):
                    break
                if preempted.is_set():
                    break
        except LLMError:
            raise
        except (OSError, http.client.HTTPException, ValueError) as exc:
            if preempted.is_set():
                raise LLMPreempted("generation preempted by a chat message") from exc
            raise LLMError(f"Cannot reach Ollama at {self.base_url}: {exc}") from exc
        finally:
            done.set()
            conn.close()
            if sock is not None:
                sock.close()
        if preempted.is_set():
            raise LLMPreempted("generation preempted by a chat message")
        return strip_thinking("".join(parts))


class Gate:
    """Gives chat replies priority over background analysis on a single local model.

    While a chat reply is generating (and for `grace` seconds after it, so a back-and-forth stays snappy),
    background calls wait; a background call already running is cancelled and retried later."""

    def __init__(self, grace: float = 120.0):
        self.grace = grace
        self._lock = threading.Lock()
        self._active = 0
        self._last = 0.0
        self._idle = threading.Condition(self._lock)

    def busy(self) -> bool:
        with self._lock:
            return self._active > 0 or (time.monotonic() - self._last) < self.grace

    def __enter__(self):
        with self._lock:
            self._active += 1
        return self

    def __exit__(self, *exc):
        with self._lock:
            self._active -= 1
            self._last = time.monotonic()
            self._idle.notify_all()

    def wait_idle(self, stop: threading.Event | None = None) -> None:
        while self.busy():
            if stop is not None and stop.is_set():
                return
            with self._lock:
                self._idle.wait(timeout=2.0)


class ChatModelWithFallback(OllamaLLM):
    """Fast chat model that quietly falls back to the main model if it isn't installed (e.g. still downloading)."""

    def __init__(self, fast: OllamaLLM, main: OllamaLLM):
        self.__dict__.update(fast.__dict__)
        self.fast, self.main = fast, main

    def chat(self, messages, **kw):
        try:
            return self.fast.chat(messages, **kw)
        except LLMPreempted:
            raise
        except LLMError as exc:
            if "not found" not in str(exc).lower():
                raise
            log.warning("Chat model %s not installed; using %s", self.model, self.main.model)
            return self.main.chat(messages, **kw)


class _Wrapped:
    def __init__(self, llm, gate: Gate):
        self.llm, self.gate = llm, gate
        self.model = getattr(llm, "model", "?")

    def health(self) -> dict:
        return self.llm.health()


class ForegroundLLM(_Wrapped):
    """For chat replies: runs immediately and pauses background work."""

    def chat(self, messages, *, json_mode=False, temperature=0.4, on_token=None, max_tokens=None):
        with self.gate:
            if isinstance(self.llm, OllamaLLM) or getattr(self.llm, "streams", False):
                return self.llm.chat(messages, json_mode=json_mode, temperature=temperature,
                                     on_token=on_token, max_tokens=max_tokens)
            return self.llm.chat(messages, json_mode=json_mode, temperature=temperature)


class BackgroundLLM(_Wrapped):
    """For analysis: yields to chat, and restarts its current step if a chat message interrupts it."""

    def chat(self, messages, *, json_mode=False, temperature=0.4, **_):
        if not isinstance(self.llm, OllamaLLM):   # test doubles / other backends: no shared CPU to protect
            return self.llm.chat(messages, json_mode=json_mode, temperature=temperature)
        for _attempt in range(50):
            self.gate.wait_idle()
            try:
                return self.llm.chat(messages, json_mode=json_mode, temperature=temperature, abort=self.gate.busy)
            except LLMPreempted:
                log.info("Background analysis step paused for a chat reply; will retry")
        raise LLMError("Background analysis kept being interrupted")
