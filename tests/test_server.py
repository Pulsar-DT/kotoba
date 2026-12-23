"""Backend unit and integration tests for Kotoba server."""
from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from server.db import KotobaDB, mask_api_key
from server.dictionary import JapaneseDictionary
from server.llm import ToolsUnsupportedError, TutorLLM
from server.srs import schedule_review
from server.tools import ToolExecutor, ToolRunContext, tools_for_mode


def test_srs_schedule_progression():
    s1 = schedule_review("good", ease=2.5, interval_days=0.0, reps=0, lapses=0)
    assert s1.reps == 1
    assert s1.interval_days >= 1.0
    assert s1.stability > 0.0

    s2 = schedule_review(
        "good",
        ease=s1.ease,
        interval_days=s1.interval_days,
        reps=s1.reps,
        lapses=s1.lapses,
        stability=s1.stability,
        difficulty=s1.difficulty,
    )
    assert s2.reps == 2
    assert s2.interval_days > s1.interval_days

    s3 = schedule_review(
        "again",
        ease=s2.ease,
        interval_days=s2.interval_days,
        reps=s2.reps,
        lapses=s2.lapses,
        stability=s2.stability,
        difficulty=s2.difficulty,
    )
    assert s3.reps == 0
    assert s3.lapses == 1
    assert s3.interval_days == 0.0


def test_db_vocab_errors_sessions_and_llm_masking(tmp_path: Path):
    db = KotobaDB(tmp_path / "kotoba.db")
    seeded = db.seed_vocab_from_file()
    assert seeded == 10
    assert db.get_vocab_by_word("水")["reading"] == "みず"

    # Upsert & review
    card, created = db.upsert_vocab(word="猫", reading="ねこ", romaji="neko", meaning="cat", level="N5")
    assert created is True
    reviewed = db.review_vocab("猫", "easy")
    assert reviewed["reps"] == 1
    assert reviewed["interval_days"] >= 3.0

    # Error patterns
    e1 = db.log_error("pronunciation", "ra_row", "high", example="ラーメン", note="l/r confusion")
    assert e1["count"] == 1
    e2 = db.log_error("pronunciation", "ra_row", "high")
    assert e2["count"] == 2
    res = db.resolve_error("ra_row", note="Mastered!")
    assert res["resolved"] is True

    # Sessions strip audio_wav_b64
    sess = db.create_session(title="Cafe", mode="chat")
    db.append_message(sess["id"], "assistant", {"reply": "いらっしゃいませ", "audio_wav_b64": "AAAA"})
    loaded = db.get_session(sess["id"])
    assert len(loaded["messages"]) == 1
    assert "audio_wav_b64" not in loaded["messages"][0]["content"]

    # BYO-LLM config masking
    db.update_llm_config(preset="openrouter", base_url="https://openrouter.ai/api/v1", model="openai/gpt-4o-mini", api_key="sk-or-v1-1234567890abcdef")
    masked = db.get_llm_config("http://127.0.0.1:8088/v1", "kotoba", "", mask_key=True)
    assert masked["has_api_key"] is True
    assert masked["api_key"] == mask_api_key("sk-or-v1-1234567890abcdef")
    assert "1234567890" not in masked["api_key"]
    # Updating model with masked key preserves original secret
    db.update_llm_config(model="anthropic/claude-3.5-sonnet", api_key=masked["api_key"])
    raw = db.get_llm_config("http://127.0.0.1:8088/v1", "kotoba", "", mask_key=False)
    assert raw["api_key"] == "sk-or-v1-1234567890abcdef"
    assert raw["model"] == "anthropic/claude-3.5-sonnet"
    db.close()


def test_mode_scoped_tools():
    chat_names = {t["function"]["name"] for t in tools_for_mode("chat")}
    pron_names = {t["function"]["name"] for t in tools_for_mode("pronunciation")}
    read_names = {t["function"]["name"] for t in tools_for_mode("reading")}
    trans_names = {t["function"]["name"] for t in tools_for_mode("translation")}
    vocab_names = {t["function"]["name"] for t in tools_for_mode("vocab_review")}

    assert "lookup_word" in chat_names
    assert "advance_drill_item" not in chat_names
    assert "advance_drill_item" in pron_names
    assert "generate_reading_passage" in read_names
    assert "grade_translation" in trans_names
    assert "next_vocab_card" in vocab_names


def test_dictionary_and_tool_executor(tmp_path: Path):
    db = KotobaDB(tmp_path / "kotoba.db")
    db.seed_vocab_from_file()
    dictionary = JapaneseDictionary(db)
    executor = ToolExecutor(db=db, dictionary=dictionary, scenarios_fn=lambda: [{"id": 1, "title_ja": "カフェ", "en": "Cafe", "level": "N5"}])

    ctx = ToolRunContext(mode="chat")
    r_add = executor.execute("add_vocab", {"word": "図書館"}, ctx)
    assert r_add["ok"] is True
    assert r_add["card"]["reading"] != ""

    r_drill = executor.execute("start_drill", {"type": "pronunciation", "target": "こんにちは", "reps": 3}, ctx)
    assert r_drill["ok"] is True
    assert any(a["type"] == "start_drill" and a["drill_type"] == "pronunciation" for a in ctx.actions)
    assert any(e["tool"] == "add_vocab" for e in ctx.tool_events)
    db.close()


def test_llm_multi_turn_tool_loop_and_fail_fast(tmp_path: Path):
    db = KotobaDB(tmp_path / "kotoba.db")
    dictionary = JapaneseDictionary(db)
    executor = ToolExecutor(db=db, dictionary=dictionary, scenarios_fn=lambda: [])
    llm = TutorLLM(base_url="http://127.0.0.1:9999/v1", model="test-model")

    responses = [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "set_level", "arguments": json.dumps({"level": "N4"})},
                }
            ],
        },
        {
            "role": "assistant",
            "content": json.dumps({"reply": "わかりました！N4にしましょう。", "translation": "Got it! Let's move to N4.", "corrections": [], "tip": ""}),
        },
    ]

    ctx = ToolRunContext(mode="chat")
    with patch.object(llm, "complete_message", side_effect=responses):
        reply = llm.chat_with_tools(
            [{"role": "user", "content": "Bump me to N4"}],
            tools=tools_for_mode("chat"),
            execute_tool=lambda n, a: executor.execute(n, a, ctx),
        )
    assert reply["reply"] == "わかりました！N4にしましょう。"
    assert db.get_profile()["level"] == "N4"
    assert any(a["type"] == "set_level" and a["level"] == "N4" for a in ctx.actions)

    # Verify ToolsUnsupportedError propagates immediately
    with patch.object(llm, "complete_message", side_effect=ToolsUnsupportedError("no tools")):
        with pytest.raises(ToolsUnsupportedError):
            llm.chat_with_tools([{"role": "user", "content": "hi"}], tools=tools_for_mode("chat"), execute_tool=lambda n, a: {})
    db.close()


def test_fastapi_endpoints_and_bearer_auth(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import server.main as sm

    test_db = KotobaDB(tmp_path / "api.db")
    test_db.seed_vocab_from_file()
    test_dict = JapaneseDictionary(test_db)
    monkeypatch.setattr(sm, "db", test_db)
    monkeypatch.setattr(sm, "dictionary", test_dict)
    monkeypatch.setattr(sm, "tool_executor", ToolExecutor(db=test_db, dictionary=test_dict, scenarios_fn=sm.scenarios_list))
    monkeypatch.setenv("KOTOBA_API_TOKEN", "secret-tok")

    client = TestClient(sm.app)

    # /health is open even with bearer auth enabled
    assert client.get("/health").status_code == 200
    # /api/* requires bearer token
    assert client.get("/api/config").status_code == 401
    headers = {"Authorization": "Bearer secret-tok"}
    r_cfg = client.get("/api/config", headers=headers)
    assert r_cfg.status_code == 200
    assert r_cfg.json()["auth_required"] is True

    # Vocab & review
    r_v = client.get("/api/vocab", headers=headers)
    assert r_v.status_code == 200
    assert r_v.json()["counts"]["total"] == 10

    r_rev = client.post("/api/vocab/review", json={"word": "駅", "grade": "good"}, headers=headers)
    assert r_rev.status_code == 200
    assert r_rev.json()["card"]["reps"] == 1

    # Progress & level
    assert client.post("/api/progress/level", json={"level": "N3"}, headers=headers).status_code == 200
    assert client.get("/api/progress", headers=headers).json()["level"] == "N3"

    # Sessions
    s_id = client.post("/api/sessions", json={"title": "Test Chat"}, headers=headers).json()["id"]
    assert client.get(f"/api/sessions/{s_id}", headers=headers).status_code == 200

    # /api/chat fail-fast when LLM does not support tools
    with patch.object(sm.llm, "chat_with_tools", side_effect=ToolsUnsupportedError("model does not support tools")):
        r_fail = client.post("/api/chat", json={"messages": [{"role": "user", "content": "こんにちは"}], "speak": False}, headers=headers)
        assert r_fail.status_code == 422
        assert r_fail.json()["detail"]["code"] == "tools_unsupported"

    # Language packs & pair switching (en -> es)
    r_packs = client.get("/api/packs", headers=headers)
    assert r_packs.status_code == 200
    codes = {p["code"] for p in r_packs.json()["packs"]}
    assert {"ja", "es"}.issubset(codes)

    r_mp = client.get("/api/packs/ja/minimal-pairs", headers=headers)
    assert r_mp.status_code == 200
    assert len(r_mp.json()["minimal_pairs"]) >= 5

    r_pair = client.post("/api/progress/pair", json={"source_lang": "en", "target_lang": "es"}, headers=headers)
    assert r_pair.status_code == 200
    assert r_pair.json()["target_lang"] == "es"
    assert r_pair.json()["level"] == "A1"

    r_es_lvl = client.post("/api/progress/level", json={"level": "B1"}, headers=headers)
    assert r_es_lvl.status_code == 200
    assert r_es_lvl.json()["level"] == "B1"

    # Multi-language isolation: en->es auto-seeds Spanish starter vocab (or starts clean if none) and stays isolated from en->ja
    es_initial = client.get("/api/vocab", headers=headers).json()["counts"]["total"]
    assert client.post("/api/vocab", json={"word": "murciélago", "meaning": "bat", "level": "A2"}, headers=headers).status_code == 200
    assert client.get("/api/vocab", headers=headers).json()["counts"]["total"] == es_initial + 1

    r_back_ja = client.post("/api/progress/pair", json={"source_lang": "en", "target_lang": "ja"}, headers=headers)
    assert r_back_ja.status_code == 200
    assert r_back_ja.json()["level"] == "N3"
    assert client.get("/api/vocab", headers=headers).json()["counts"]["total"] == 10

    r_back_es = client.post("/api/progress/pair", json={"source_lang": "en", "target_lang": "es"}, headers=headers)
    assert r_back_es.status_code == 200
    assert r_back_es.json()["level"] == "B1"
    assert client.get("/api/vocab", headers=headers).json()["counts"]["total"] == es_initial + 1

    r_es_scens = client.get("/api/scenarios", headers=headers)
    assert r_es_scens.status_code == 200
    assert len(r_es_scens.json()["scenarios"]) >= 4

    # Pluggable TTS backend switching + language compatibility enforcement
    # Active pair here is en->es: kokoro, qwen3_tts, chatterbox, piper, openai_compat support 'es' (cosyvoice does not)
    r_tts_cfg = client.get("/api/config/tts", headers=headers)
    assert r_tts_cfg.status_code == 200
    assert {"kokoro", "qwen3_tts", "cosyvoice", "chatterbox", "piper", "openai_compat"}.issubset(
        set(r_tts_cfg.json()["backends"].keys())
    )
    assert "kokoro" in r_tts_cfg.json()["compatible_backends"]
    assert "cosyvoice" not in r_tts_cfg.json()["compatible_backends"]
    assert client.put("/api/config/tts", json={"backend": "cosyvoice"}, headers=headers).status_code == 400

    for b in ("qwen3_tts", "chatterbox", "piper", "openai_compat", "kokoro"):
        r_upd = client.put(
            "/api/config/tts",
            json={"backend": b, "base_url": "http://127.0.0.1:8880/v1", "api_key": "tts-secret-123456"},
            headers=headers,
        )
        assert r_upd.status_code == 200
        assert r_upd.json()["backend"] == b
        assert "123456" not in r_upd.json()["api_key"]

    # Switching to Korean (ko): kokoro is incompatible, qwen3_tts & cosyvoice are compatible
    r_ko = client.post("/api/progress/pair", json={"source_lang": "en", "target_lang": "ko"}, headers=headers)
    assert r_ko.status_code == 200
    assert r_ko.json()["tts_compatible"] is False
    assert "qwen3_tts" in r_ko.json()["compatible_tts_backends"]
    assert client.put("/api/config/tts", json={"backend": "kokoro"}, headers=headers).status_code == 400
    assert client.put("/api/config/tts", json={"backend": "cosyvoice", "base_url": "http://127.0.0.1:50000"}, headers=headers).status_code == 200
    assert client.post("/api/tts", json={"text": "Hola", "language": "es"}, headers=headers).status_code == 422
    # Switching back to en->es auto-restores kokoro (saved earlier for 'es'); switching back to en->ko auto-restores cosyvoice!
    r_es_auto = client.post("/api/progress/pair", json={"source_lang": "en", "target_lang": "es"}, headers=headers)
    assert r_es_auto.status_code == 200
    assert r_es_auto.json()["tts_backend"] == "kokoro"
    assert r_es_auto.json()["tts_compatible"] is True

    r_ko_auto = client.post("/api/progress/pair", json={"source_lang": "en", "target_lang": "ko"}, headers=headers)
    assert r_ko_auto.status_code == 200
    assert r_ko_auto.json()["tts_backend"] == "cosyvoice"
    assert r_ko_auto.json()["tts_compatible"] is True

    client.post("/api/progress/pair", json={"source_lang": "en", "target_lang": "es"}, headers=headers)

    # Living per-pair tutor notes (create, refine, isolate per pair, delete)
    r_n1 = client.post("/api/progress/notes", json={"category": "pronunciation_cue", "note": "Tap tongue lightly for Spanish r"}, headers=headers)
    assert r_n1.status_code == 200
    nid = r_n1.json()["note"]["id"]
    r_n2 = client.post("/api/progress/notes", json={"category": "pronunciation_cue", "note": "Relax tongue tip for Spanish trill rr", "note_id": nid}, headers=headers)
    assert r_n2.status_code == 200
    assert r_n2.json()["note"]["id"] == nid
    assert len(client.get("/api/progress/notes", headers=headers).json()["notes"]) == 1
    assert client.delete(f"/api/progress/notes/{nid}", headers=headers).status_code == 200
    assert len(client.get("/api/progress/notes", headers=headers).json()["notes"]) == 0

    test_db.close()


def test_standalone_voice_server(monkeypatch: pytest.MonkeyPatch):
    import server.voice_server as vs

    monkeypatch.setenv("VOICE_API_KEY", "voice-tok")
    client = TestClient(vs.app)

    assert client.get("/health").status_code == 200
    assert client.get("/v1/voices").status_code == 401

    headers = {"Authorization": "Bearer voice-tok"}
    r_v = client.get("/v1/voices", headers=headers)
    assert r_v.status_code == 200
    assert r_v.json()["backend"] == vs.tts.backend_name

    with patch.object(vs.tts, "synth", return_value=(b"RIFF\x24\x00\x00\x00WAVE", 420)):
        r_sp = client.post(
            "/v1/audio/speech",
            json={"input": "こんにちは", "voice": "jf_alpha", "speed": 0.92, "language": "ja"},
            headers=headers,
        )
        assert r_sp.status_code == 200
        assert r_sp.headers["content-type"] == "audio/wav"
        assert r_sp.headers["x-duration-ms"] == "420"
        assert r_sp.content.startswith(b"RIFF")


def test_wav2vec2_backend_non_ja_transcript_fallback():
    import numpy as np
    from server.pron_backend import Wav2Vec2Backend

    backend = Wav2Vec2Backend()
    audio = np.zeros(16000, dtype=np.float32)
    rep = backend.analyze(audio, target="Buenos días amigo", heard="Buenos dias", asr_confidence=0.9, lang="es")
    assert rep["backend"] == "transcript"
    assert rep["lang"] == "es"
    assert rep["score"] is not None and rep["score"] < 100
    assert any(it.get("type") == "dropped_word" for it in rep["issues"])


def test_multilang_dictionary_pack_vocab_and_prompt_enrichment(tmp_path):
    from server.db import KotobaDB
    from server.dictionary import JapaneseDictionary
    from server.packs import PackRegistry

    db = KotobaDB(tmp_path / "ml.db")
    reg = PackRegistry()
    d = JapaneseDictionary(db, pack_registry=reg)

    # Spanish lookup hits real-corpus frequency_vocab.json
    res_es = d.lookup("gracias", limit=5, lang="es")
    assert res_es["lang"] == "es"
    assert any(e["word"].lower() == "gracias" for e in res_es["entries"])

    # Mandarin lookup hits real-corpus frequency_vocab.json with tone-marked pinyin
    res_zh = d.lookup("你好", limit=5, lang="zh")
    assert any(e["word"] == "你好" and e["reading"] for e in res_zh["entries"])

    # Prompt fragment includes register_rules and prosody_benchmarks
    frag = reg.prompt_fragment_for("en", "es")
    assert "Register rules" in frag
    assert "Prosody benchmark" in frag


def test_fsrs_lemmatized_srs_and_sla_endpoints(tmp_path):
    from fastapi.testclient import TestClient
    import server.main as sm
    from server.db import KotobaDB

    # 1. Lemmatized SRS matching (Japanese conjugated form -> base card)
    db = KotobaDB(tmp_path / "fsrs.db")
    card, _ = db.upsert_vocab(word="食べる", reading="たべる", meaning="to eat", example="毎日りんごを食べる。")
    matched = db.get_vocab_by_word("食べました")
    assert matched is not None and matched["id"] == card["id"]

    # 2. FSRS stability/difficulty progression
    r1 = db.review_vocab("食べました", "good")
    assert r1["reps"] == 1
    assert r1["stability"] > 0.0
    assert 1.0 <= r1["difficulty"] <= 10.0
    r2 = db.review_vocab("食べる", "easy")
    assert r2["reps"] == 2
    assert r2["interval_days"] > r1["interval_days"]
    assert r2["stability"] > r1["stability"]

    # 3. HVPT quiz + Cloze + Shadowing endpoints
    orig_db = sm.db
    orig_token = sm.API_TOKEN
    sm.db = db
    sm.API_TOKEN = ""
    try:
        client = TestClient(sm.app)
        hvpt = client.post("/api/practice/hvpt/quiz", json={"pack": "ja", "speak": False})
        assert hvpt.status_code == 200
        hdata = hvpt.json()
        assert hdata["correct_side"] in ("a", "b")
        assert hdata["speed"] in (0.85, 1.0, 1.1)
        assert hdata["a"].get("text") and hdata["b"].get("text")

        cloze = client.post("/api/practice/cloze", json={"pack": "ja"})
        assert cloze.status_code == 200
        cdata = cloze.json()
        assert "____" in cdata["prompt_sentence"]
        assert cdata["answer"]

        pv = client.get("/api/packs/es/vocab?q=gracias&limit=10")
        assert pv.status_code == 200
        assert pv.json()["total"] >= 1

        # 4. Bulk catch-up tool (mark_known_up_to_tier)
        from server.dictionary import JapaneseDictionary
        from server.tools import ToolExecutor, ToolRunContext

        ex = ToolExecutor(db, JapaneseDictionary(db), lambda: [])
        ctx = ToolRunContext(mode="catchup")
        res = ex.execute("mark_known_up_to_tier", {"tier": "N5", "max_words": 20}, ctx)
        assert res["ok"] is True
        assert res["marked_count"] == 20
        counts = db.vocab_counts()
        assert counts["mastered"] >= 20
    finally:
        sm.db = orig_db
        sm.API_TOKEN = orig_token
