"""Client for OpenAI-compatible LLMs (local llama.cpp, Ollama, OpenRouter, OpenAI) with native tool calling."""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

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


class ToolsUnsupportedError(RuntimeError):
    """Raised when the configured LLM endpoint/model does not support native OpenAI tools."""
    pass


def _is_tools_unsupported_error(status: int, body: str) -> bool:
    if status not in (400, 404, 422, 501):
        return False
    low = (body or "").lower()
    markers = (
        "does not support tools",
        "tool use is not supported",
        "tools are not supported",
        "function calling is not supported",
        "tool_choice",
        "unsupported parameter: 'tools'",
        "unrecognized request argument supplied: tools",
        "unknown field \"tools\"",
    )
    return any(m in low for m in markers)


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

    def configure(self, base_url: str | None = None, model: str | None = None, api_key: str | None = None) -> None:
        if base_url is not None and base_url.strip():
            self.base_url = base_url.strip().rstrip("/")
        if model is not None and model.strip():
            self.model = model.strip()
        if api_key is not None:
            self.api_key = api_key.strip()

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    def is_up(self) -> bool:
        try:
            r = self.client.get(f"{self.base_url}/models", headers=self._headers(), timeout=2.5)
            return r.status_code < 500
        except Exception:
            return False

    def complete_message(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        max_tokens: int = 768,
        temperature: float = 0.55,
        top_p: float = 0.9,
        force_json: bool = False,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "top_p": top_p,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        elif force_json:
            payload["response_format"] = {"type": "json_object"}

        # Local llama.cpp extensions only when talking to localhost
        if "127.0.0.1" in self.base_url or "localhost" in self.base_url:
            payload["repeat_penalty"] = 1.04
            payload["chat_template_kwargs"] = {"enable_thinking": False}

        last = None
        for attempt in range(2):
            try:
                r = self.client.post(
                    f"{self.base_url}/chat/completions",
                    json=payload,
                    headers=self._headers(),
                    timeout=httpx.Timeout(self.timeout, connect=5.0),
                )
                if r.status_code >= 400:
                    if tools and _is_tools_unsupported_error(r.status_code, r.text):
                        raise ToolsUnsupportedError(
                            f"The configured model ({self.model}) does not support native OpenAI tool calling. "
                            "Please choose a tool-capable model in Settings."
                        )
                    raise LLMUnavailable(f"LLM returned HTTP {r.status_code}: {r.text[:300]}")
                data = r.json()
                return data["choices"][0]["message"]
            except (LLMUnavailable, ToolsUnsupportedError):
                raise
            except Exception as e:  # noqa: BLE001
                last = e
                time.sleep(0.6 if attempt == 0 else 0)
        raise LLMUnavailable(f"LLM request failed: {last}")

    def complete(self, messages: list[dict], max_tokens: int = 768, temperature: float = 0.55, top_p: float = 0.9) -> str:
        msg = self.complete_message(messages, tools=None, max_tokens=max_tokens, temperature=temperature, top_p=top_p, force_json=True)
        return msg.get("content") or ""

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

    def chat_with_tools(
        self,
        messages: list[dict],
        tools: list[dict],
        execute_tool: Callable[[str, str | dict], dict[str, Any]],
        max_tokens: int = 768,
        temperature: float = 0.55,
        max_tool_rounds: int = 5,
    ) -> dict:
        """Multi-turn native OpenAI tool-calling loop returning the normalized tutor reply dict."""
        convo = list(messages)
        for _ in range(max_tool_rounds):
            msg = self.complete_message(
                convo,
                tools=tools,
                max_tokens=max_tokens,
                temperature=temperature,
                force_json=False,
            )
            tool_calls = msg.get("tool_calls") or []
            if not tool_calls:
                raw = msg.get("content") or ""
                obj = extract_json(raw)
                if isinstance(obj, dict):
                    return normalize_reply(obj)
                return normalize_reply({"reply": raw.strip(), "translation": "", "corrections": [], "tip": ""})

            convo.append({
                "role": "assistant",
                "content": msg.get("content") or "",
                "tool_calls": tool_calls,
            })
            for tc in tool_calls:
                fn = tc.get("function") or {}
                fn_name = str(fn.get("name") or "")
                fn_args = fn.get("arguments") or "{}"
                result = execute_tool(fn_name, fn_args)
                convo.append({
                    "role": "tool",
                    "tool_call_id": tc.get("id") or f"call_{fn_name}",
                    "content": json.dumps(result, ensure_ascii=False),
                })

        # Max tool rounds reached: request final JSON reply without tools
        return self.chat_json(convo, max_tokens=max_tokens, temperature=temperature)
