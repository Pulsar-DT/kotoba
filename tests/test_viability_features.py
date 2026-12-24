"""Tests for Kotoba viability features: daily plan, onboarding, tokenization,
grammar milestones, immersion analysis, CSV/Anki import & export, SSE chat streaming,
and study activity/streak recording."""
from __future__ import annotations

import io
import json
import sqlite3
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import server.main as sm
from server.db import KotobaDB
from server.dictionary import JapaneseDictionary
from server.tools import ToolExecutor


@pytest.fixture()
def client_and_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    test_db = KotobaDB(tmp_path / "viability.db")
    test_db.seed_vocab_from_file()
    test_dict = JapaneseDictionary(test_db)
    monkeypatch.setattr(sm, "db", test_db)
    monkeypatch.setattr(sm, "dictionary", test_dict)
    monkeypatch.setattr(
        sm,
        "tool_executor",
        ToolExecutor(db=test_db, dictionary=test_dict, scenarios_fn=sm.scenarios_list),
    )
    monkeypatch.setenv("KOTOBA_API_TOKEN", "")
    monkeypatch.setattr(sm, "API_TOKEN", "")
    client = TestClient(sm.app)
    yield client, test_db
    test_db.close()


def _make_apkg_bytes(notes: list[tuple[str, str]]) -> bytes:
    """Synthesize a minimal valid Anki .apkg archive in memory."""
    with tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        conn = sqlite3.connect(str(tmp_path))
        conn.execute(
            "CREATE TABLE notes (id INTEGER PRIMARY KEY, flds TEXT NOT NULL, tags TEXT NOT NULL)"
        )
        for idx, (flds, tags) in enumerate(notes, start=1):
            conn.execute("INSERT INTO notes (id, flds, tags) VALUES (?, ?, ?)", (idx, flds, tags))
        conn.commit()
        conn.close()
        db_bytes = tmp_path.read_bytes()
    finally:
        tmp_path.unlink(missing_ok=True)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("collection.anki21", db_bytes)
    return buf.getvalue()


def test_daily_plan_and_alias(client_and_db):
    client, test_db = client_and_db
    test_db.log_error("grammar", "particle_wa_ga", "high", example="私が学生です", note="Topic vs subject")

    r1 = client.get("/api/daily-plan")
    assert r1.status_code == 200
    plan = r1.json()

    assert plan["onboarding_completed"] is False
    assert isinstance(plan["streak"], dict)
    assert plan["streak"]["streak_days"] == 0
    assert plan["due_vocab_count"] == 10
    assert plan["top_weak_spot"] is not None
    assert plan["top_weak_spot"]["pattern"] == "particle_wa_ga"
    assert plan["suggested_scenario"] is not None
    assert plan["suggested_grammar"] is not None
    assert plan["suggested_grammar"]["status"] == "unseen"
    assert plan["estimated_minutes"] >= 5

    # Alias route returns identical shape
    r2 = client.get("/api/daily/plan")
    assert r2.status_code == 200
    assert r2.json() == plan


def test_onboarding_complete_and_offline_catchup(client_and_db):
    client, test_db = client_and_db

    with patch.object(sm.llm, "is_up", return_value=False):
        r = client.post(
            "/api/onboarding/complete",
            json={
                "source_lang": "en",
                "target_lang": "es",
                "level": "A2",
                "catchup_text": "I already finished A1 Spanish and know basic greetings.",
                "seed_starter": True,
            },
        )
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["source_lang"] == "en"
    assert body["target_lang"] == "es"
    assert body["level"] == "A2"
    assert body["seeded_vocab"] >= 0
    assert "A2" in body["catchup_summary"]

    # Daily plan now reflects completed onboarding
    plan = client.get("/api/daily-plan").json()
    assert plan["onboarding_completed"] is True
    assert test_db.get_meta("onboarding_completed") == "1"


def test_tokenize_ja_and_es(client_and_db):
    client, test_db = client_and_db

    # Add a word to deck and verify in_deck flag
    test_db.upsert_vocab(word="猫", reading="ねこ", romaji="neko", meaning="cat", level="N5")

    r_ja = client.post("/api/tokenize", json={"text": "猫は水を飲みます。", "lang": "ja"})
    assert r_ja.status_code == 200
    tokens_ja = r_ja.json()["tokens"]
    assert len(tokens_ja) >= 3
    surfaces = [t["surface"] for t in tokens_ja]
    assert "猫" in surfaces
    cat_tok = next(t for t in tokens_ja if t["surface"] == "猫")
    assert cat_tok["in_deck"] is True
    assert cat_tok["is_punct"] is False

    # Spanish tokenization
    r_es = client.post("/api/tokenize", json={"text": "Hola, ¿cómo estás?", "lang": "es"})
    assert r_es.status_code == 200
    tokens_es = r_es.json()["tokens"]
    word_surfaces = [t["surface"].lower() for t in tokens_es if not t["is_punct"]]
    assert "hola" in word_surfaces


def test_grammar_milestones_get_and_post(client_and_db):
    client, test_db = client_and_db

    r_get = client.get("/api/grammar/milestones")
    assert r_get.status_code == 200
    data = r_get.json()
    assert data["pair"] == "en->ja"
    assert len(data["milestones"]) > 0
    first = data["milestones"][0]
    assert first["status"] == "unseen"
    assert first["practice_count"] == 0

    pid = first["pattern_id"]

    # Update via POST /api/grammar/milestones
    r_post = client.post(
        "/api/grammar/milestones",
        json={"pattern_id": pid, "tier": "N5", "status": "practicing"},
    )
    assert r_post.status_code == 200
    updated = r_post.json()
    assert updated["pattern_id"] == pid
    assert updated["status"] == "practicing"
    assert updated["practice_count"] == 1

    # Update via POST /api/grammar/milestones/{pattern_id}
    r_post2 = client.post(
        f"/api/grammar/milestones/{pid}",
        json={"tier": "N5", "status": "mastered"},
    )
    assert r_post2.status_code == 200
    updated2 = r_post2.json()
    assert updated2["status"] == "mastered"
    assert updated2["practice_count"] == 2

    # Invalid status rejected
    r_bad = client.post(
        "/api/grammar/milestones",
        json={"pattern_id": pid, "tier": "N5", "status": "invalid_status"},
    )
    assert r_bad.status_code == 400

    # Activity drill count incremented
    stats = test_db.get_streak_stats("en->ja")
    assert stats["today_drills"] == 2


def test_immersion_analyze(client_and_db):
    client, test_db = client_and_db

    r = client.post(
        "/api/immersion/analyze",
        json={"text": "今日は図書館で本を読みます。駅で友達に会います。", "lang": "ja"},
    )
    assert r.status_code == 200
    res = r.json()
    assert res["total_words"] > 0
    assert isinstance(res["tokens"], list)
    assert 0.0 <= res["known_pct"] <= 100.0
    assert isinstance(res["recommended_vocab"], list)
    assert res["in_deck_words"] >= 1  # 駅 is in starter deck


def test_vocab_csv_import_export_and_anki_import(client_and_db):
    client, _ = client_and_db

    csv_payload = "word,reading,meaning,example,level\n図書館,としょかん,library,図書館で勉強します。,N5\n電車,でんしゃ,train,電車に乗ります。,N5\n"
    r_imp = client.post("/api/vocab/import", json={"csv": csv_payload, "level": "N5"})
    assert r_imp.status_code == 200
    imp = r_imp.json()
    assert imp["imported"] == 2
    assert imp["skipped"] == 0
    assert imp["total"] == 2

    # Importing duplicates skips them
    r_dup = client.post("/api/vocab/import", json={"csv": csv_payload, "level": "N5"})
    assert r_dup.status_code == 200
    assert r_dup.json()["imported"] == 0
    assert r_dup.json()["skipped"] == 2

    # Synthesized .apkg import
    apkg = _make_apkg_bytes([
        ("<b>桜</b>\x1fさくら\x1fcherry blossom\x1f桜がきれいです。[sound:sakura.mp3]", "jlpt_n5 nature"),
        ("山\x1fやま\x1fmountain\x1f", "jlpt_n5"),
    ])
    r_anki = client.post(
        "/api/vocab/import/anki",
        files={"file": ("deck.apkg", apkg, "application/octet-stream")},
    )
    assert r_anki.status_code == 200
    anki_res = r_anki.json()
    assert anki_res["imported"] == 2
    assert anki_res["skipped"] == 0
    assert anki_res["total"] == 2

    # Export CSV contains imported words
    r_exp = client.get("/api/vocab/export")
    assert r_exp.status_code == 200
    assert "text/csv" in r_exp.headers["content-type"]
    csv_out = r_exp.text
    assert csv_out.startswith("word,reading,meaning,example,level,status,reps,due_at\n")
    assert "図書館" in csv_out
    assert "桜" in csv_out
    assert "cherry blossom" in csv_out
    assert "[sound:" not in csv_out


def test_chat_stream_sse_and_activity_hooks(client_and_db):
    client, test_db = client_and_db

    fake_teacher = {
        "reply": "こんにちは！元気ですか？",
        "translation": "Hello! How are you?",
        "corrections": [],
        "tip": "Try answering with 元気です。",
    }

    with (
        patch.object(sm.llm, "chat_with_tools", return_value=fake_teacher),
        patch.object(sm.tts, "synth", return_value=(b"RIFFWAVE", 420)),
    ):
        r_stream = client.post(
            "/api/chat/stream",
            json={
                "messages": [{"role": "user", "content": "こんにちは"}],
                "speak": True,
                "voice": "jf_alpha",
            },
        )
    assert r_stream.status_code == 200
    assert "text/event-stream" in r_stream.headers["content-type"]

    # Parse SSE events
    events: list[tuple[str, dict]] = []
    cur_event = None
    for line in r_stream.text.splitlines():
        if line.startswith("event: "):
            cur_event = line[len("event: "):].strip()
        elif line.startswith("data: ") and cur_event is not None:
            events.append((cur_event, json.loads(line[len("data: "):])))
            cur_event = None

    event_names = [e[0] for e in events]
    assert "status" in event_names
    assert "token" in event_names
    assert "reply" in event_names
    assert "audio" in event_names
    assert event_names[-1] == "done"

    done_payload = events[-1][1]
    assert done_payload["reply"] == "こんにちは！元気ですか？"
    assert done_payload["audio_ms"] == 420
    assert done_payload["audio_wav_b64"] != ""

    # Review vocab & run HVPT quiz to verify activity/streak recording
    r_rev = client.post("/api/vocab/review", json={"word": "水", "grade": "good"})
    assert r_rev.status_code == 200

    r_hvpt = client.post("/api/practice/hvpt/quiz", json={"pack": "ja", "speak": False})
    assert r_hvpt.status_code == 200

    stats = test_db.get_streak_stats("en->ja")
    assert stats["today_turns"] == 1
    assert stats["today_reviews"] == 1
    assert stats["today_drills"] == 1
    assert stats["streak_days"] >= 1
    assert stats["active_days_30d"] >= 1

    # Also verify /api/daily-plan surfaces the updated streak
    plan = client.get("/api/daily-plan").json()
    assert plan["streak"]["today_turns"] == 1
    assert plan["streak"]["today_reviews"] == 1
    assert plan["streak"]["today_drills"] == 1
    assert plan["streak"]["streak_days"] >= 1
