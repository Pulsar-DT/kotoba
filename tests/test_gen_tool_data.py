"""Tests for teacher-in-the-loop synthetic tool-calling dataset generator."""
from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path

import pytest

from server.db import VALID_LEVELS
from server.tools import ALL_ERROR_PATTERNS, tools_for_mode
from train.gen_tool_data import (
    VALID_MODES,
    generate_dataset,
    main,
    validate_trajectory,
)


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_dry_run_all_five_modes_and_no_tool_negatives(tmp_path: Path):
    out = tmp_path / "all_modes.jsonl"
    summary = asyncio.run(
        generate_dataset(
            count=25,
            out_path=out,
            modes=list(VALID_MODES),
            seed=123,
            no_tool_ratio=0.45,
            concurrency=4,
            dry_run=True,
        )
    )
    assert summary["requested"] == 25
    assert summary["written"] == 25
    assert summary["rejected"] == 0
    assert summary["with_tool_calls"] > 0
    assert summary["without_tool_calls"] > 0

    records = _read_jsonl(out)
    assert len(records) == 25

    modes_seen = {r["mode"] for r in records}
    assert modes_seen == set(VALID_MODES)

    # Verify both no-tool and tool-calling chat examples were produced
    chat_records = [r for r in records if r["mode"] == "chat"]
    assert any(not r["has_tool_calls"] for r in chat_records)
    assert any(r["has_tool_calls"] for r in chat_records)

    # Verify JSONL schema, tool definitions, and authentic ToolExecutor outputs
    for rec in records:
        ok, errs = validate_trajectory(rec)
        assert ok, f"Record {rec['id']} failed validation: {errs}"
        assert set(rec.keys()) == {"id", "mode", "level", "has_tool_calls", "tools", "messages"}
        assert rec["level"] in VALID_LEVELS
        assert rec["tools"] == tools_for_mode(rec["mode"])

        # System prompt must include Learner Context
        assert "[Learner Context |" in rec["messages"][0]["content"]

        # Check authentic ToolExecutor JSON output on every tool message
        tool_msgs = [m for m in rec["messages"] if m["role"] == "tool"]
        if rec["has_tool_calls"]:
            assert len(tool_msgs) >= 1
            for tm in tool_msgs:
                payload = json.loads(tm["content"])
                assert payload["ok"] is True
                name = tm.get("name")
                if name == "lookup_word":
                    assert "entries" in payload and "jmdict_available" in payload
                elif name == "add_vocab":
                    assert "card" in payload and payload["card"]["id"].startswith("v-")
                    assert payload["card"]["reading"] != ""
                elif name == "record_vocab_review":
                    assert "card" in payload and "interval_days" in payload["card"]
                elif name == "log_error":
                    assert "error_pattern" in payload
                    assert payload["error_pattern"]["pattern"] in ALL_ERROR_PATTERNS
                    assert payload["error_pattern"]["count"] >= 1
                elif name == "grade_translation":
                    assert 0 <= payload["accuracy"] <= 100
                    assert 0 <= payload["naturalness"] <= 100
        else:
            assert len(tool_msgs) == 0


def test_dry_run_no_tool_ratio_bounds(tmp_path: Path):
    out_none = tmp_path / "chat_no_tools.jsonl"
    summary = asyncio.run(
        generate_dataset(
            count=6,
            out_path=out_none,
            modes=["chat"],
            seed=7,
            no_tool_ratio=1.0,
            concurrency=2,
            dry_run=True,
        )
    )
    assert summary["written"] == 6
    assert summary["without_tool_calls"] == 6
    assert summary["with_tool_calls"] == 0


def test_validate_trajectory_rejects_invalid_cases(tmp_path: Path):
    out = tmp_path / "seed_valid.jsonl"
    asyncio.run(
        generate_dataset(
            count=10,
            out_path=out,
            modes=list(VALID_MODES),
            seed=42,
            no_tool_ratio=0.0,
            concurrency=2,
            dry_run=True,
        )
    )
    records = _read_jsonl(out)
    chat_with_tools = next(r for r in records if r["mode"] == "chat" and r["has_tool_calls"])
    pron_rec = next(r for r in records if r["mode"] == "pronunciation" and r["has_tool_calls"])

    # Baseline valid
    ok, errs = validate_trajectory(chat_with_tools)
    assert ok and not errs

    # 1. Invalid / nonexistent tool name
    bad_tool = copy.deepcopy(chat_with_tools)
    first_asst = next(m for m in bad_tool["messages"] if m.get("tool_calls"))
    first_asst["tool_calls"][0]["function"]["name"] = "hallucinated_tool"
    ok, errs = validate_trajectory(bad_tool)
    assert not ok
    assert any("not allowed in mode" in e for e in errs)

    # 2. Out-of-mode tool name (pronunciation tool used in chat mode)
    wrong_mode_tool = copy.deepcopy(chat_with_tools)
    first_asst = next(m for m in wrong_mode_tool["messages"] if m.get("tool_calls"))
    first_asst["tool_calls"][0]["function"]["name"] = "advance_drill_item"
    first_asst["tool_calls"][0]["function"]["arguments"] = json.dumps({"next_target": "テスト"})
    ok, errs = validate_trajectory(wrong_mode_tool)
    assert not ok
    assert any("advance_drill_item" in e and "not allowed" in e for e in errs)

    # 3. Invalid error pattern in log_error
    bad_pattern = copy.deepcopy(pron_rec)
    first_asst = next(m for m in bad_pattern["messages"] if m.get("tool_calls"))
    log_tc = next((tc for tc in first_asst["tool_calls"] if tc["function"]["name"] == "log_error"), None)
    if log_tc is None:
        # Force a log_error call to test pattern rejection
        first_asst["tool_calls"][0]["function"]["name"] = "log_error"
        log_tc = first_asst["tool_calls"][0]
    log_tc["function"]["arguments"] = json.dumps({
        "category": "pronunciation",
        "pattern": "made_up_error_pattern",
        "severity": "medium",
    })
    ok, errs = validate_trajectory(bad_pattern)
    assert not ok
    assert any("ALL_ERROR_PATTERNS" in e or "enum" in e for e in errs)

    # 4. Malformed final JSON (not JSON at all)
    bad_json = copy.deepcopy(chat_with_tools)
    bad_json["messages"][-1]["content"] = "Sure! Here is your answer without JSON."
    ok, errs = validate_trajectory(bad_json)
    assert not ok
    assert any("not valid JSON" in e for e in errs)

    # 5. Final JSON missing required fields
    missing_key = copy.deepcopy(chat_with_tools)
    missing_key["messages"][-1]["content"] = json.dumps({"reply": "こんにちは"})
    ok, errs = validate_trajectory(missing_key)
    assert not ok
    assert any("missing key" in e for e in errs)

    # 6. Tampered tool output detected when expected_tool_outputs is provided
    tampered = copy.deepcopy(chat_with_tools)
    first_tool = next(m for m in tampered["messages"] if m["role"] == "tool")
    tc_id = first_tool["tool_call_id"]
    ok, errs = validate_trajectory(tampered, expected_tool_outputs={tc_id: '{"ok": true, "different": 1}'})
    assert not ok
    assert any("does not match authentic ToolExecutor output" in e for e in errs)


def test_cli_dry_run_entrypoint(tmp_path: Path):
    out = tmp_path / "cli_out.jsonl"
    rc = main(["--dry-run", "--count", "10", "--out", str(out), "--seed", "99"])
    assert rc == 0
    records = _read_jsonl(out)
    assert len(records) == 10
    assert {r["mode"] for r in records} == set(VALID_MODES)
