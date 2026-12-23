#!/usr/bin/env python3
"""Evaluate a Phone model on held-out multi-language Kotoba tool-calling tasks.

Uses the full runtime tool catalog (not the compact training subset) against a
llama.cpp OpenAI-compatible server with --jinja.
"""
from __future__ import annotations

import argparse
import json
import re
import time
import urllib.request
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def extract_json(text: str):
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
                return json.loads(text[a:b + 1])
            except Exception:
                pass
    return None


def valid_reply_obj(obj) -> tuple[bool, list[str]]:
    errs = []
    if not isinstance(obj, dict):
        return False, ["not an object"]
    for k in ("reply", "translation", "corrections", "tip"):
        if k not in obj:
            errs.append(f"missing {k}")
    if not isinstance(obj.get("reply"), str) or not obj["reply"].strip():
        errs.append("empty reply")
    if not isinstance(obj.get("translation"), str):
        errs.append("translation not string")
    if not isinstance(obj.get("tip"), str):
        errs.append("tip not string")
    corr = obj.get("corrections")
    if not isinstance(corr, list):
        errs.append("corrections not list")
    else:
        for c in corr:
            if not isinstance(c, dict) or any(k not in c for k in ("you_said", "better", "why")):
                errs.append("bad correction")
            elif str(c.get("you_said", "")).strip() == str(c.get("better", "")).strip():
                errs.append("correction unchanged")
    return len(errs) == 0, errs


def call(url: str, model: str, messages: list[dict], tools: list[dict] | None, max_tokens: int = 512,
         temperature: float = 0.2, timeout: float = 120.0) -> tuple[dict, float]:
    payload = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": False,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    req = urllib.request.Request(url.rstrip("/") + "/chat/completions", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    t = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.load(r)
    return data["choices"][0]["message"], round(time.time() - t, 2)


def check_tool_calls(msg: dict, allowed: set[str], expected_names: list[str]) -> tuple[bool, bool, list[str]]:
    tcs = msg.get("tool_calls") or []
    errs = []
    names = []
    ok = True
    for tc in tcs:
        fn = tc.get("function") or {}
        name = str(fn.get("name") or "")
        names.append(name)
        if name not in allowed:
            ok = False
            errs.append(f"unknown tool {name}")
        args = fn.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except Exception as e:  # noqa: BLE001
                ok = False
                errs.append(f"bad args JSON {e}")
                continue
        if not isinstance(args, dict):
            ok = False
            errs.append("args not object")
    if not tcs:
        ok = False
        errs.append("no tool_calls")
    name_match = bool(expected_names) and any(n in expected_names for n in names)
    return ok, name_match, errs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8088/v1")
    ap.add_argument("--model", default="kotoba-phone")
    ap.add_argument("--eval-file", default=str(ROOT / "data" / "tools_eval_raw.jsonl"))
    ap.add_argument("--name", default="phone-tools")
    ap.add_argument("--max-eval", type=int, default=0)
    args = ap.parse_args()

    rows = [json.loads(l) for l in open(args.eval_file, encoding="utf-8") if l.strip()]
    if args.max_eval:
        rows = rows[: args.max_eval]
    results = []
    by_mode = defaultdict(lambda: defaultdict(int))
    by_pack = defaultdict(lambda: defaultdict(int))
    overall = defaultdict(int)

    for idx, rec in enumerate(rows):
        msgs = rec["messages"]
        tools = rec["tools"]
        allowed = {t["function"]["name"] for t in tools}
        mode = rec["mode"]
        pack = rec.get("pack", "ja")
        first_expected = msgs[2] if len(msgs) > 2 else {}
        exp_calls = first_expected.get("tool_calls") or []
        exp_names = [(tc.get("function") or {}).get("name", "") for tc in exp_calls]
        base_msgs = [msgs[0], msgs[1]]
        item = {"id": rec.get("id"), "mode": mode, "pack": pack, "level": rec.get("level"),
                "expected_first_tool": bool(exp_calls)}
        try:
            msg, dt = call(args.url, args.model, base_msgs, tools, max_tokens=384)
            item["first_sec"] = dt
            resp_tcs = msg.get("tool_calls") or []
            content = msg.get("content") or ""
            item["first_raw"] = (json.dumps(resp_tcs, ensure_ascii=False) if resp_tcs else content)[:600]
            if exp_calls:
                ok_tc, name_match, errs = check_tool_calls(msg, allowed, exp_names)
                item["first_tool_valid"] = ok_tc
                item["first_tool_name_match"] = name_match
                item["first_errors"] = errs
                first_ok = ok_tc
                schema_ok = True
                json_ok = True
            else:
                obj = extract_json(content)
                json_ok = obj is not None
                schema_ok, errs = valid_reply_obj(obj) if obj is not None else (False, ["no JSON"])
                item["first_json_valid"] = json_ok
                item["first_schema_ok"] = schema_ok
                item["first_errors"] = errs
                item["first_tool_valid"] = False
                item["first_tool_name_match"] = False
                first_ok = json_ok and schema_ok

            # final reply step (after ground-truth tool rounds, when present)
            final_msgs = [m for m in msgs[:-1]]
            if exp_calls and final_msgs and final_msgs[-1].get("role") != "assistant":
                # if ground truth ended in tool results, ask model for final reply
                fmsg, fdt = call(args.url, args.model, final_msgs, tools, max_tokens=512)
                item["final_sec"] = fdt
                fcontent = fmsg.get("content") or ""
                item["final_raw"] = (json.dumps(fmsg.get("tool_calls"), ensure_ascii=False)
                                     if fmsg.get("tool_calls") else fcontent)[:600]
                fobj = extract_json(fcontent)
                fjson = fobj is not None
                fschema, ferrs = valid_reply_obj(fobj) if fobj is not None else (False, ["no JSON/final content"])
                item["final_json_valid"] = fjson
                item["final_schema_ok"] = fschema
                item["final_errors"] = ferrs
                final_ok = fjson and fschema
            else:
                item["final_json_valid"] = json_ok
                item["final_schema_ok"] = schema_ok
                final_ok = json_ok and schema_ok
        except Exception as e:  # noqa: BLE001
            item["error"] = str(e)
            first_ok = final_ok = False
            item["first_tool_valid"] = False
            item["first_tool_name_match"] = False
            item["first_json_valid"] = False
            item["final_json_valid"] = False
            item["final_schema_ok"] = False

        item["ok"] = bool(first_ok and final_ok)
        results.append(item)

        for bucket, key in ((overall, "all"), (by_mode[mode], mode), (by_pack[pack], pack)):
            bucket["n"] += 1
            bucket["ok"] += int(item["ok"])
            bucket["first_ok"] += int(first_ok)
            bucket["final_ok"] += int(final_ok)
            if exp_calls:
                bucket["tool_expected"] += 1
                bucket["tool_ok"] += int(bool(item.get("first_tool_valid")))
                bucket["tool_name_match"] += int(bool(item.get("first_tool_name_match")))
            else:
                bucket["no_tool_expected"] += 1
                bucket["no_tool_ok"] += int(bool(item.get("first_json_valid") and item.get("first_schema_ok")))
            bucket["json_valid"] += int(bool(item.get("final_json_valid")))
            bucket["schema_ok"] += int(bool(item.get("final_schema_ok")))

    def rate(b, k):
        n = b.get("n", 0)
        return round(b.get(k, 0) / n, 3) if n else 0.0

    def summarize(b):
        return {
            "n": b.get("n", 0),
            "ok_rate": rate(b, "ok"),
            "first_step_ok_rate": rate(b, "first_ok"),
            "final_step_ok_rate": rate(b, "final_ok"),
            "json_valid_rate": rate(b, "json_valid"),
            "schema_ok_rate": rate(b, "schema_ok"),
            "tool_expected": b.get("tool_expected", 0),
            "tool_call_valid_rate": round(b.get("tool_ok", 0) / b["tool_expected"], 3) if b.get("tool_expected") else None,
            "tool_name_match_rate": round(b.get("tool_name_match", 0) / b["tool_expected"], 3) if b.get("tool_expected") else None,
            "no_tool_expected": b.get("no_tool_expected", 0),
            "no_tool_ok_rate": round(b.get("no_tool_ok", 0) / b["no_tool_expected"], 3) if b.get("no_tool_expected") else None,
        }

    out = {
        "name": args.name, "url": args.url, "model": args.model,
        "summary": summarize(overall),
        "by_mode": {k: summarize(v) for k, v in sorted(by_mode.items())},
        "by_pack": {k: summarize(v) for k, v in sorted(by_pack.items())},
        "samples": results,
    }
    p = ROOT / "logs" / f"eval_{args.name}.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=1))
    print(json.dumps({k: out[k] for k in ("summary", "by_mode", "by_pack")}, ensure_ascii=False, indent=2))
    print("saved", p)


if __name__ == "__main__":
    main()
