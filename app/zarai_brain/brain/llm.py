"""Client for an OpenAI-compatible chat server.

Works with Google Gemini (https://generativelanguage.googleapis.com/v1beta/openai, the hosted model since
2026-12-04), Ollama (http://localhost:11434/v1), vLLM, llama.cpp server and LM Studio. Asks for JSON output;
reasoning models' <think> blocks are stripped, and Qwen3 / Gemini are told not to think to keep latency low.
LLM_API_KEY may hold several keys separated by commas: a key that is out of quota, busy or refused is skipped.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Protocol

import httpx


ATTEMPT_TIMEOUT_S = 12.0   # Gemini: a try that takes longer is stalled (eval median 5 s, slowest real answer 12 s)
_STRS = {"type": "array", "items": {"type": "string"}}
# the reply format of prompts.py, as a JSON schema (sent to Gemini)
REPLY_SCHEMA = {
    "type": "object",
    "required": ["answer", "key_points", "actions", "follow_ups", "used_sources", "confidence"],
    "properties": {
        "answer": {"type": "string"}, "key_points": _STRS, "follow_ups": _STRS, "used_sources": _STRS,
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "actions": {"type": "array", "items": {"type": "object", "required": ["type"], "properties": {
            "type": {"type": "string"}, "crop": {"type": "string"}, "crop_id": {"type": "string"}}}},
    },
}


class LLMError(Exception):
    pass


@dataclass
class LLMReply:
    text: str
    model: str
    latency_ms: int
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class ChatModel(Protocol):
    name: str

    def chat(self, messages: list[dict], *, json_mode: bool = True, timeout: float | None = None) -> LLMReply: ...

    def health(self) -> dict: ...


_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)


def strip_think(text: str) -> str:
    text = _THINK.sub("", text or "")
    # an unterminated <think> (cut off by max_tokens) leaves nothing usable
    if "<think>" in text.lower():
        text = text[: text.lower().index("<think>")]
    return text.strip()


def extract_json(text: str) -> dict | None:
    """The first JSON object in [text], tolerating ```json fences and prose."""
    t = strip_think(text)
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t.strip(), flags=re.I)
    try:
        v = json.loads(t)
        return v if isinstance(v, dict) else None
    except json.JSONDecodeError:
        pass
    start = t.find("{")
    while start >= 0:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(t)):
            ch = t[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        v = json.loads(t[start : i + 1])
                        return v if isinstance(v, dict) else None
                    except json.JSONDecodeError:
                        break
        start = t.find("{", start + 1)
    return None


class OpenAICompatible:
    def __init__(self, base_url: str, model: str, api_key: str = "none", temperature: float = 0.2,
                 max_tokens: int = 700, timeout: float = 25.0, client: httpx.Client | None = None):
        self.base_url = base_url.rstrip("/")
        self.name = model
        self.keys = [k.strip() for k in (api_key or "none").split(",") if k.strip()] or ["none"]
        self._key = 0  # the key that worked last
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout
        self._client = client or httpx.Client()

    @property
    def _qwen3(self) -> bool:
        return "qwen3" in self.name.lower()

    @property
    def api_key(self) -> str:
        return self.keys[self._key]

    @property
    def _gemini(self) -> bool:
        return self.name.lower().startswith("gemini")

    def chat(self, messages: list[dict], *, json_mode: bool = True, timeout: float | None = None) -> LLMReply:
        msgs = [dict(m) for m in messages]
        if self._qwen3 and msgs and msgs[-1]["role"] == "user":
            msgs[-1]["content"] = msgs[-1]["content"] + "\n/no_think"
        body: dict = {
            "model": self.name,
            "messages": msgs,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "stream": False,
        }
        if self._qwen3:
            # Ollama 0.40 ignores /no_think on /v1: it spends max_tokens on a separate `reasoning`
            # field and leaves `content` empty (-> bad_output). This turns thinking off there.
            body["reasoning_effort"] = "none"
        if self._gemini:
            body["reasoning_effort"] = "none"
        if json_mode and self._gemini:
            # Gemini ignores the format described in the prompt and invents its own keys (2026-12-04: 15/53 evals
            # rejected); with the schema it keeps to it (48/53)
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "reply", "schema": REPLY_SCHEMA}}
        elif json_mode:
            body["response_format"] = {"type": "json_object"}
        t0 = time.perf_counter()
        budget = timeout or self.timeout
        # A hosted free tier now and then stalls a request or says busy / out of quota; a second try (next key, or
        # the same one) usually answers at once, so one attempt may use only part of the budget. A self-hosted
        # server gets one attempt with all of it.
        attempts = max(2, len(self.keys)) if self._gemini else len(self.keys)
        r = None
        for i in range(attempts):
            left = budget - (time.perf_counter() - t0)
            if left < 2:
                break
            try:
                r = self._client.post(
                    f"{self.base_url}/chat/completions",
                    json=body,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    timeout=min(left, ATTEMPT_TIMEOUT_S) if self._gemini and i < attempts - 1 else left,
                )
            except httpx.TimeoutException:
                r = None
            except httpx.HTTPError as e:
                raise LLMError(f"cannot reach model server: {e}") from e
            if r is not None and r.status_code not in (401, 403, 429, 503):
                break
            if len(self.keys) > 1:
                self._key = (self._key + 1) % len(self.keys)   # stalled / out of quota / busy / refused: next key
        if r is None:
            raise LLMError(f"timeout after {budget:.0f}s")
        if r.status_code == 400 and json_mode:
            # some servers / models do not support response_format: try plain
            return self.chat(messages, json_mode=False, timeout=timeout)
        if r.status_code != 200:
            raise LLMError(f"model server {r.status_code}: {r.text[:200]}")
        data = r.json()
        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as e:
            raise LLMError(f"unexpected reply: {str(data)[:200]}") from e
        usage = data.get("usage") or {}
        return LLMReply(
            text=strip_think(text),
            model=data.get("model", self.name),
            latency_ms=int((time.perf_counter() - t0) * 1000),
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
        )

    def health(self) -> dict:
        try:
            r = self._client.get(f"{self.base_url}/models", timeout=3,
                                 headers={"Authorization": f"Bearer {self.api_key}"})
            ids = [m.get("id") for m in (r.json().get("data") or [])] if r.status_code == 200 else []
            return {"reachable": r.status_code == 200, "model": self.name, "keys": len(self.keys),
                    "model_loaded": (self.name in ids or f"models/{self.name}" in ids) if ids else None}
        except Exception as e:  # noqa: BLE001 - health must never raise
            return {"reachable": False, "model": self.name, "error": str(e)[:120]}
