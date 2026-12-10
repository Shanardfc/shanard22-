"""Optional cloud AI: Claude (Anthropic API) instead of the local model.

Off unless NEXUS_AI=claude and a credential is present (ANTHROPIC_API_KEY in .env, or an `ant auth login` profile).
The user approved sending conversation transcripts to this service (Dec 2026). If the cloud call fails (offline,
no credit, outage), Nexus falls back to the local Ollama model so nothing stops working.

Same interface as OllamaLLM.chat(), so the rest of Nexus doesn't care which one it talks to.
"""
from __future__ import annotations

import logging
from typing import Callable

from .llm import LLMError

log = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"


def split_messages(messages: list[dict]) -> tuple[str, list[dict]]:
    """Ollama-style messages -> (system, messages) for the Messages API.

    The first system message becomes the top-level system prompt (stable, so it's cached). Later system messages
    (per-turn context) are folded into the next user message, and same-role neighbours are merged."""
    system, out = "", []
    pending_ctx: list[str] = []
    for i, m in enumerate(messages):
        role, content = m.get("role"), str(m.get("content") or "")
        if role == "system":
            if i == 0 and not system:
                system = content
            else:
                pending_ctx.append(content)
            continue
        if role == "user" and pending_ctx:
            content = "\n\n".join(pending_ctx + [content])
            pending_ctx = []
        if out and out[-1]["role"] == role:
            out[-1]["content"] += "\n\n" + content
        else:
            out.append({"role": role, "content": content})
    if pending_ctx:   # context after the last user message: attach it to that message
        if out and out[-1]["role"] == "user":
            out[-1]["content"] += "\n\n" + "\n\n".join(pending_ctx)
        else:
            out.append({"role": "user", "content": "\n\n".join(pending_ctx)})
    if not out or out[0]["role"] != "user":
        out.insert(0, {"role": "user", "content": "(start)"})
    return system, out


class ClaudeLLM:
    """Claude via the official Anthropic SDK, with the local model as a safety net."""
    streams = True   # supports on_token / max_tokens

    def __init__(self, model: str = "claude-opus-5-5", effort: str = "low", fallback=None, client=None,
                 timeout: float = 90.0):
        if client is None:
            import anthropic   # only needed when the cloud option is switched on
            client = anthropic.Anthropic(timeout=timeout, max_retries=2)
        self.client = client
        self.model = model
        self.effort = effort
        self.fallback = fallback

    def health(self) -> dict:
        return {"ok": True, "models": [self.model], "model_present": True}

    def chat(self, messages: list[dict], *, json_mode: bool = False, temperature: float | None = None,
             on_token: Callable[[str], None] | None = None, max_tokens: int | None = None, **_) -> str:
        system, msgs = split_messages(messages)
        if json_mode:
            system += "\n\nReply with ONLY a JSON object: no code fences, no other text."
        # Thinking is always on for this model and counts toward max_tokens, so give it room; callers' small
        # limits were sized for the local model's visible output.
        kw = dict(model=self.model, max_tokens=max(int(max_tokens or 0) * 4, 8000), messages=msgs,
                  system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}] if system else [],
                  output_config={"effort": self.effort}, betas=[FALLBACK_BETA], fallbacks="default")
        try:
            if on_token is not None:
                parts = []
                with self.client.beta.messages.stream(**kw) as stream:
                    for text in stream.text_stream:
                        parts.append(text)
                        on_token(text)
                    final = stream.get_final_message()
            else:
                final = self.client.beta.messages.create(**kw)
        except Exception as exc:   # network, auth, credit, overload: keep Nexus working on the local model
            return self._fall_back(messages, json_mode, on_token, max_tokens, exc)
        if getattr(final, "stop_reason", None) == "refusal":
            return self._fall_back(messages, json_mode, on_token, max_tokens, "the request was declined")
        text = "".join(getattr(b, "text", "") for b in final.content if getattr(b, "type", "") == "text").strip()
        usage = getattr(final, "usage", None)
        if usage is not None:
            log.info("Claude %s: %s in (%s cached) / %s out", self.model, getattr(usage, "input_tokens", "?"),
                     getattr(usage, "cache_read_input_tokens", 0), getattr(usage, "output_tokens", "?"))
        return text

    def _fall_back(self, messages, json_mode, on_token, max_tokens, why) -> str:
        if self.fallback is None:
            raise LLMError(f"Claude unavailable: {why}")
        log.warning("Claude unavailable (%s); using the local model", str(why)[:200])
        kw = {"json_mode": json_mode}
        if on_token is not None:
            kw["on_token"] = on_token
        if max_tokens:
            kw["max_tokens"] = max_tokens
        try:
            return self.fallback.chat(messages, **kw)
        except TypeError:
            return self.fallback.chat(messages, json_mode=json_mode)


class ClaudeCodeLLM:
    """Claude through the Claude Code CLI signed in to the user's Claude subscription (no API key needed).

    Every call is one `claude -p` run with NO tools: the transcript is untrusted text, so Claude can only read it and
    answer; it can't run commands, open files or browse. Nothing is saved as a session. The user approved sending
    live transcripts to Claude and signing Claude Code in to their account (Dec 2026).
    """
    streams = False

    def __init__(self, model: str = "haiku", exe: str | None = None, timeout: float = 90.0, run=None):
        import shutil
        import os
        self.model = model
        self.timeout = timeout
        self.exe = exe or shutil.which("claude") or os.path.join(os.path.expanduser("~"), ".local", "bin",
                                                                  "claude.exe" if os.name == "nt" else "claude")
        self._run = run   # tests inject a fake runner

    def health(self) -> dict:
        return {"ok": True, "models": [self.model], "model_present": True}

    def command(self, system_file: str) -> list[str]:
        return [self.exe, "-p", "--model", self.model, "--tools", "", "--no-session-persistence",
                "--output-format", "text", "--system-prompt-file", system_file]

    def chat(self, messages: list[dict], *, json_mode: bool = False, **_) -> str:
        import os
        import subprocess
        import tempfile
        system, msgs = split_messages(messages)
        if json_mode:
            system += "\n\nReply with ONLY a JSON object: no code fences, no other text."
        prompt = "\n\n".join(m["content"] if m["role"] == "user" else f"(Your earlier reply: {m['content']})"
                             for m in msgs)
        work = tempfile.mkdtemp(prefix="nexus-claude-")   # empty folder: no project files or instructions load
        sys_file = os.path.join(work, "system.txt")
        try:
            with open(sys_file, "w", encoding="utf-8") as f:
                f.write(system or "You are a helpful assistant.")
            run = self._run or subprocess.run
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                res = run(self.command(sys_file), input=prompt, capture_output=True, text=True, encoding="utf-8",
                          timeout=self.timeout, cwd=work, creationflags=flags)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise LLMError(f"Claude Code didn't answer: {exc}") from exc
        finally:
            try:
                os.remove(sys_file)
                os.rmdir(work)
            except OSError:
                pass
        out = (res.stdout or "").strip()
        if res.returncode != 0 or not out:
            raise LLMError(f"Claude Code failed ({res.returncode}): {(res.stderr or out)[:200]}")
        if json_mode and out.startswith("```"):
            out = out.strip("`").removeprefix("json").strip()
        return out
