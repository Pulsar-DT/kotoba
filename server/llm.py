"""Client for the local Kotoba GGUF model (llama.cpp server, OpenAI-compatible)."""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

DEFAULT_SYSTEM_ADDENDUM = (
    "\nStay in character. Your Japanese reply must be idiomatic, natural Japanese that a native speaker would actually say here: "
    "1-2 short sentences, no stiff textbook lines, no unnecessary repetition of what the learner just said, and no out-of-character remarks. "
    "Correct real errors briefly inside the JSON; do not derail the roleplay."
)


def extract_json(text: str) -> Any:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except Exception:
        a, b = text.find("{"), text.rfind("}")
        if a >= 0 and b > a:
            try:
                return json.loads(text[a : b + 1])
            except Exception:
                pass
    return None


def normalize_reply(obj: Any) -> dict:
    """Coerce whatever the model returned into the public reply shape."""
    if not isinstance(obj, dict):
        text = str(obj or "").strip()
        return {"reply": text, "translation": "", "corrections": [], "tip": ""}
    reply = obj.get("reply", "")
    reply = reply.strip() if isinstance(reply, str) else str(reply)
    translation = obj.get("translation", "")
    translation = translation.strip() if isinstance(translation, str) else ""
    tip = obj.get("tip", "")
    tip = tip.strip() if isinstance(tip, str) else ""
    corrections = []
    raw = obj.get("corrections")
    if isinstance(raw, list):
        for c in raw:
            if not isinstance(c, dict):
                continue
            a = str(c.get("you_said", "")).strip()
            b = str(c.get("better", "")).strip()
            why = str(c.get("why", "")).strip()
            if not b or not why or a == b:
                continue
            corrections.append({"you_said": a, "better": b, "why": why})
    return {"reply": reply, "translation": translation, "corrections": corrections, "tip": tip}


class LLMUnavailable(RuntimeError):
    pass


@dataclass
class TutorLLM:
    base_url: str = "http://127.0.0.1:8088/v1"
    model: str = "kotoba"
    api_key: str = ""
    timeout: float = 180.0
    client: httpx.Client = field(init=False, repr=False)

    def __post_init__(self):
        self.base_url = self.base_url.rstrip("/")
        self.client = httpx.Client(timeout=httpx.Timeout(self.timeout, connect=5.0))

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    def is_up(self) -> bool:
        try:
            r = self.client.get(f"{self.base_url}/models", timeout=2.0)
            return r.status_code < 500
        except Exception:
            return False

    def complete(self, messages: list[dict], max_tokens: int = 768, temperature: float = 0.55,
                 top_p: float = 0.9) -> str:
        payload = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "top_p": top_p,
            "repeat_penalty": 1.04,
            "chat_template_kwargs": {"enable_thinking": False},
            "response_format": {"type": "json_object"},
            "stream": False,
        }
        last = None
        for attempt in range(2):
            try:
                r = self.client.post(f"{self.base_url}/chat/completions", json=payload, headers=self._headers(),
                                     timeout=httpx.Timeout(self.timeout, connect=5.0))
                if r.status_code >= 400:
                    raise LLMUnavailable(f"LLM returned HTTP {r.status_code}: {r.text[:300]}")
                data = r.json()
                msg = data["choices"][0]["message"]
                return msg.get("content") or ""
            except LLMUnavailable:
                raise
            except Exception as e:  # noqa: BLE001
                last = e
                time.sleep(0.6 if attempt == 0 else 0)
        raise LLMUnavailable(f"LLM request failed: {last}")

    def chat_json(self, messages: list[dict], max_tokens: int = 768, temperature: float = 0.55) -> dict:
        raw = ""
        for attempt in range(2):
            raw = self.complete(messages, max_tokens=max_tokens, temperature=temperature + 0.08 * attempt)
            obj = extract_json(raw)
            if isinstance(obj, dict) and isinstance(obj.get("reply"), str) and obj["reply"].strip():
                return normalize_reply(obj)
        obj = extract_json(raw)
        if isinstance(obj, dict):
            return normalize_reply(obj)
        return normalize_reply({"reply": raw.strip(), "translation": "", "corrections": [], "tip": ""})

    def quick_text(self, prompt: str, max_tokens: int = 32) -> str:
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "temperature": 0.0,
            "stream": False,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        r = self.client.post(f"{self.base_url}/chat/completions", json=payload, headers=self._headers(), timeout=20.0)
        r.raise_for_status()
        return r.json()["choices"][0]["message"].get("content", "")
