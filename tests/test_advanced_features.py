"""Comprehensive tests for multi-user auth, per-user DB isolation, two-tier dictionaries,
sentence mining & multi-mode SRS, weak phonemes & pitch-contour shadowing,
immersion library & subtitle mining, guided curriculum & script trainer,
mistake notebook & journal coach, and one-click backup/restore."""
from __future__ import annotations

import base64
import io
import math
import struct
import wave
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import server.main as sm
from server.auth import AuthStore, UserDBPool
from server.db import KotobaDB
from server.dictionary import JapaneseDictionary
from server.full_dictionary import build_full_dictionary_from_entries
from server.tools import ToolExecutor


def _make_tone_wav(f0_start: float, f0_end: float, duration_s: float = 0.6, sr: int = 16000) -> bytes:
    """Synthesize a clean 16-bit mono PCM WAV with a linear frequency sweep."""
    n = int(sr * duration_s)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        phase = 0.0
        frames = bytearray()
        for i in range(n):
            t = i / max(n - 1, 1)
            freq = f0_start + (f0_end - f0_start) * t
            phase += 2.0 * math.pi * freq / sr
            sample = int(0.6 * 32767.0 * math.sin(phase))
            frames.extend(struct.pack("<h", sample))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Give each test an isolated default KotobaDB, AuthStore, UserDBPool, and full-dict dir."""
    test_db = KotobaDB(tmp_path / "default.db")
    test_db.seed_vocab_from_file()
    test_auth = AuthStore(tmp_path / "auth.db")
    test_pool = UserDBPool(default_db=test_db, users_dir=tmp_path / "users")
    full_dir = tmp_path / "full_dicts"
    full_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(sm, "db", test_db)
    monkeypatch.setattr(sm, "auth_store", test_auth)
    monkeypatch.setattr(sm, "user_db_pool", test_pool)
    monkeypatch.setattr(sm, "dictionary", JapaneseDictionary(sm._scoped_db))
    monkeypatch.setattr(
        sm,
        "tool_executor",
        ToolExecutor(db=sm._scoped_db, dictionary=sm.dictionary, scenarios_fn=sm.scenarios_list),
    )
    monkeypatch.setenv("KOTOBA_API_TOKEN", "")
    monkeypatch.setenv("KOTOBA_AUTH_REQUIRED", "1")
    monkeypatch.setenv("KOTOBA_FULL_DICT_DIR", str(full_dir))
    monkeypatch.setattr(sm, "API_TOKEN", "")

    client = TestClient(sm.app)
    yield client, test_db, test_auth, test_pool, full_dir

    test_pool.close_all()
    test_auth.close()
    test_db.close()


def test_multi_user_auth_lifecycle_and_db_isolation(isolated_env):
    client, _db, _auth, _pool, _full_dir = isolated_env

    # 1. Before any users exist: single-user local mode works without auth
    st0 = client.get("/api/auth/status").json()
    assert st0["has_users"] is False
    assert st0["auth_enabled"] is False
    assert client.get("/api/vocab").status_code == 200

    # 2. Bootstrap first user -> becomes admin
    r_reg_a = client.post(
        "/api/auth/register",
        json={"username": "alice", "password": "password123", "display_name": "Alice"},
    )
    assert r_reg_a.status_code == 200
    data_a = r_reg_a.json()
    assert data_a["user"]["username"] == "alice"
    assert data_a["user"]["is_admin"] is True
    token_a = data_a["token"]
    hdr_a = {"Authorization": f"Bearer {token_a}"}

    # 3. Once users exist, unauthenticated /api/* requests return 401
    assert client.get("/api/vocab").status_code == 401
    assert client.get("/api/health").status_code == 200
    st1 = client.get("/api/auth/status", headers=hdr_a).json()
    assert st1["auth_enabled"] is True
    assert st1["authenticated"] is True
    assert st1["user"]["username"] == "alice"

    # 4. Admin switches signup_mode to "invite"
    r_mode = client.put("/api/auth/admin/signup-mode", json={"signup_mode": "invite"}, headers=hdr_a)
    assert r_mode.status_code == 200
    assert r_mode.json()["signup_mode"] == "invite"

    # Registration without invite code fails with 403
    r_no_inv = client.post("/api/auth/register", json={"username": "bob", "password": "password123"})
    assert r_no_inv.status_code == 403

    # 5. Admin creates an invite code and Bob registers with it (non-admin)
    r_inv = client.post("/api/auth/invites", json={"max_uses": 1, "expires_days": 7}, headers=hdr_a)
    assert r_inv.status_code == 200
    code = r_inv.json()["code"]
    assert any(i["code"] == code for i in client.get("/api/auth/invites", headers=hdr_a).json()["invites"])

    r_reg_b = client.post(
        "/api/auth/register",
        json={"username": "bob", "password": "password123", "invite_code": code},
    )
    assert r_reg_b.status_code == 200
    data_b = r_reg_b.json()
    assert data_b["user"]["is_admin"] is False
    token_b = data_b["token"]
    hdr_b = {"Authorization": f"Bearer {token_b}"}

    # 6. Per-user DB isolation: Alice's vocab is invisible to Bob and vice versa
    assert client.post(
        "/api/vocab",
        json={"word": "桜", "reading": "さくら", "meaning": "cherry blossom"},
        headers=hdr_a,
    ).status_code == 200
    assert client.post(
        "/api/vocab",
        json={"word": "紅葉", "reading": "もみじ", "meaning": "autumn leaves"},
        headers=hdr_b,
    ).status_code == 200

    alice_words = {w["word"] for w in client.get("/api/vocab", headers=hdr_a).json()["words"]}
    bob_words = {w["word"] for w in client.get("/api/vocab", headers=hdr_b).json()["words"]}
    assert "桜" in alice_words and "紅葉" not in alice_words
    assert "紅葉" in bob_words and "桜" not in bob_words

    # 7. Non-admin Bob gets 403 on admin endpoints
    assert client.put("/api/llm/config", json={"model": "hacked"}, headers=hdr_b).status_code == 403
    assert client.put("/api/tts/config", json={"backend": "kokoro"}, headers=hdr_b).status_code == 403
    assert client.put("/api/auth/admin/signup-mode", json={"signup_mode": "open"}, headers=hdr_b).status_code == 403
    assert client.get("/api/auth/users", headers=hdr_b).status_code == 403
    assert client.post("/api/auth/invites", json={"max_uses": 5}, headers=hdr_b).status_code == 403
    assert client.delete("/api/dictionaries/ja", headers=hdr_b).status_code == 403

    # 8. Admin can list users and update user flags
    users = client.get("/api/auth/users", headers=hdr_a).json()["users"]
    assert len(users) == 2
    bob_id = data_b["user"]["id"]
    r_upd = client.put(f"/api/auth/users/{bob_id}", json={"is_admin": False}, headers=hdr_a)
    assert r_upd.status_code == 200
    assert r_upd.json()["user"]["id"] == bob_id

    # 9. Change password + login + /api/auth/me
    assert client.get("/api/auth/me", headers=hdr_b).json()["user"]["username"] == "bob"
    r_cpw = client.post(
        "/api/auth/change-password",
        json={"old_password": "password123", "new_password": "newpassword456"},
        headers=hdr_b,
    )
    assert r_cpw.status_code == 200
    assert client.post("/api/auth/login", json={"username": "bob", "password": "password123"}).status_code == 401
    r_login = client.post("/api/auth/login", json={"username": "bob", "password": "newpassword456"})
    assert r_login.status_code == 200
    new_token_b = r_login.json()["token"]

    # 10. Logout revokes token
    assert client.post("/api/auth/logout", headers={"Authorization": f"Bearer {new_token_b}"}).status_code == 200
    assert client.get("/api/vocab", headers={"Authorization": f"Bearer {new_token_b}"}).status_code == 401


def test_two_tier_dictionaries_and_scoped_lookup(isolated_env):
    client, _db, _auth, _pool, full_dir = isolated_env

    # List all 12 language packs
    r_list = client.get("/api/dictionaries")
    assert r_list.status_code == 200
    dicts = r_list.json()["dictionaries"]
    assert len(dicts) == 12
    es_before = next(d for d in dicts if d["lang"] == "es")
    assert es_before["full_installed"] is False

    # Build a tiny custom full SQLite dictionary for Spanish with an inflected form
    build_full_dictionary_from_entries(
        lang="es",
        entries=[
            {
                "word": "susurrar",
                "reading": "susurrar",
                "ipa": "/susuˈraɾ/",
                "meaning": "to whisper",
                "pos": "verb",
                "example": "Ella susurró un secreto.",
                "freq_rank": 1200,
            }
        ],
        forms=[("susurró", 1, "preterite 3sg")],
        full_dir=full_dir,
        source="test-fixture",
    )

    # Verify status reports full_installed = True
    dicts_after = client.get("/api/dictionaries").json()["dictionaries"]
    es_after = next(d for d in dicts_after if d["lang"] == "es")
    assert es_after["full_installed"] is True
    assert es_after["full_count"] == 1

    # Scoped lookup: full finds inflected form "susurró" -> lemma "susurrar"
    r_full = client.get("/api/dictionary/lookup", params={"q": "susurró", "lang": "es", "scope": "full"})
    assert r_full.status_code == 200
    entries_full = r_full.json()["entries"]
    assert any(e["word"] == "susurrar" and e["source_tier"] == "full" for e in entries_full)

    # Scope=common should NOT return the full-only entry
    r_common = client.get("/api/dictionary/lookup", params={"q": "susurró", "lang": "es", "scope": "common"})
    assert r_common.status_code == 200
    assert not any(e["word"] == "susurrar" for e in r_common.json()["entries"])

    # Scope=both returns it too
    r_both = client.get("/api/dictionary", params={"q": "susurró", "lang": "es", "scope": "both"})
    assert r_both.status_code == 200
    assert any(e["word"] == "susurrar" for e in r_both.json()["entries"])

    # Install status & delete
    assert client.get("/api/dictionaries/es/status").status_code == 200
    assert client.delete("/api/dictionaries/es").json()["ok"] is True
    es_deleted = next(d for d in client.get("/api/dictionaries").json()["dictionaries"] if d["lang"] == "es")
    assert es_deleted["full_installed"] is False


def test_context_sentence_mining_and_multimode_srs_queue(isolated_env):
    client, _db, _auth, _pool, _full_dir = isolated_env

    r_add = client.post(
        "/api/vocab",
        json={
            "word": "図書館",
            "reading": "としょかん",
            "meaning": "library",
            "context_sentence": "毎日図書館で日本語を勉強します。",
            "context_source": "anime_ep01.srt",
            "audio_b64": "UklGRg==",
        },
    )
    assert r_add.status_code == 200
    card = r_add.json()["card"]
    assert card["context_sentence"] == "毎日図書館で日本語を勉強します。"
    assert card["context_source"] == "anime_ep01.srt"

    r_q = client.get("/api/srs/queue", params={"mode": "cloze", "limit": 20, "lang": "ja"})
    assert r_q.status_code == 200
    data = r_q.json()
    assert data["mode"] == "cloze"
    match = next(c for c in data["cards"] if c["word"] == "図書館")
    assert match["cloze_sentence"] == "毎日_____で日本語を勉強します。"


def test_weak_phonemes_and_pitch_contour_shadowing(isolated_env):
    client, test_db, _auth, _pool, _full_dir = isolated_env

    # Record phoneme stats and fetch weak phonemes + drill
    test_db.record_phoneme_stats(
        "ja",
        [
            {"phoneme": "つ", "is_error": True, "confidence": 0.3},
            {"phoneme": "つ", "is_error": True, "confidence": 0.35},
            {"phoneme": "あ", "is_error": False, "confidence": 0.95},
        ],
    )
    r_weak = client.get("/api/phonemes/weak", params={"lang": "ja", "limit": 5})
    assert r_weak.status_code == 200
    wdata = r_weak.json()
    assert wdata["lang"] == "ja"
    assert wdata["weak_phonemes"][0]["phoneme"] == "つ"
    assert wdata["weak_phonemes"][0]["error_rate"] == 1.0
    assert len(wdata["drill"]["practice_prompts"]) >= 1

    # Pitch-contour shadowing comparison with synthetic rising sweeps
    ref_wav = _make_tone_wav(160.0, 260.0, duration_s=0.6)
    user_wav = _make_tone_wav(180.0, 290.0, duration_s=0.6)
    r_sh = client.post(
        "/api/shadowing/compare",
        json={
            "ref_audio_b64": base64.b64encode(ref_wav).decode(),
            "user_audio_b64": base64.b64encode(user_wav).decode(),
        },
    )
    assert r_sh.status_code == 200
    sdata = r_sh.json()
    assert sdata["ok"] is True
    assert sdata["score"] >= 70.0
    assert len(sdata["ref_contour"]) > 0
    assert len(sdata["user_contour"]) > 0
    assert sdata["feedback"]


def test_immersion_library_subtitle_mining_and_story_generator(isolated_env):
    client, _db, _auth, _pool, _full_dir = isolated_env

    # Library CRUD
    r_create = client.post(
        "/api/library",
        json={
            "title": "Morning Walk",
            "text": "今日は駅まで歩きました。水を飲みました。",
            "lang": "ja",
            "source_type": "article",
        },
    )
    assert r_create.status_code == 200
    item_id = r_create.json()["item"]["id"]

    r_list = client.get("/api/library", params={"lang": "ja"})
    assert r_list.status_code == 200
    assert any(it["id"] == item_id for it in r_list.json()["items"])

    r_get = client.get(f"/api/library/{item_id}")
    assert r_get.status_code == 200
    assert r_get.json()["id"] == item_id
    assert "tokens" in r_get.json()["analysis"]

    r_prog = client.put(f"/api/library/{item_id}/progress", json={"read_progress": 0.75})
    assert r_prog.status_code == 200
    assert r_prog.json()["item"]["read_progress"] == pytest.approx(0.75)

    assert client.delete(f"/api/library/{item_id}").status_code == 200
    assert client.get(f"/api/library/{item_id}").status_code == 404

    # Subtitle i+1 mining (.srt)
    srt_text = (
        "1\n"
        "00:00:01,000 --> 00:00:03,000\n"
        "水 駅\n\n"
        "2\n"
        "00:00:04,000 --> 00:00:06,000\n"
        "水 駅 宇宙\n"
    )
    r_sub = client.post("/api/subtitles/mine", json={"raw_text": srt_text, "lang": "ja", "max_results": 10})
    assert r_sub.status_code == 200
    sub_data = r_sub.json()
    assert sub_data["total_cues"] == 2
    assert sub_data["i_plus_one_count"] >= 1
    assert any(c["target_word"] == "宇宙" for c in sub_data["candidates"])

    # Story generator (offline fallback + save to library)
    with patch.object(sm.llm, "is_up", return_value=False):
        r_story = client.post(
            "/api/library/generate-story",
            json={"topic": "coffee shop", "level": "N5", "save": True, "lang": "ja"},
        )
    assert r_story.status_code == 200
    story_data = r_story.json()
    assert story_data["ok"] is True
    assert story_data["text"]
    assert story_data["item"] is not None


def test_curriculum_units_and_script_trainer(isolated_env):
    client, _db, _auth, _pool, _full_dir = isolated_env

    r_units = client.get("/api/curriculum/units", params={"lang": "ja"})
    assert r_units.status_code == 200
    udata = r_units.json()
    assert udata["total_units"] == 6
    assert udata["units"][0]["unlocked"] is True
    assert len(udata["units"][0]["vocab"]) >= 10

    # Script deck
    r_deck = client.get("/api/script/deck", params={"lang": "ja", "group": "hiragana"})
    assert r_deck.status_code == 200
    deck = r_deck.json()
    assert deck["total_count"] >= 40
    assert deck["mastered_count"] == 0

    # Script quiz
    r_quiz = client.get("/api/script/quiz", params={"lang": "ja", "group": "hiragana", "count": 5})
    assert r_quiz.status_code == 200
    qs = r_quiz.json()["questions"]
    assert len(qs) == 5
    assert all(q["answer"] in q["options"] for q in qs)

    # Record 3 correct answers for 'あ' -> becomes mastered
    for _ in range(3):
        r_ans = client.post("/api/script/answer", json={"lang": "ja", "char": "あ", "is_correct": True})
        assert r_ans.status_code == 200
    assert r_ans.json()["mastered"] is True

    r_deck2 = client.get("/api/script/deck", params={"lang": "ja", "group": "hiragana"})
    assert r_deck2.json()["mastered_count"] == 1


def test_mistake_notebook_and_journal_coach(isolated_env):
    client, _db, _auth, _pool, _full_dir = isolated_env

    # Mistake notebook CRUD
    r_mk = client.post(
        "/api/mistakes",
        json={
            "lang": "ja",
            "user_said": "電車に乗るに行きます",
            "natural_phrasing": "電車に乗りに行きます",
            "explanation": "Use the verb stem + に行く for purpose.",
            "category": "grammar",
        },
    )
    assert r_mk.status_code == 200
    mid = r_mk.json()["mistake"]["id"]

    assert len(client.get("/api/mistakes", params={"lang": "ja"}).json()["mistakes"]) == 1
    r_tog = client.put(f"/api/mistakes/{mid}", json={"mastered": True})
    assert r_tog.status_code == 200
    assert r_tog.json()["mistake"]["mastered"] is True
    assert len(client.get("/api/mistakes", params={"lang": "ja", "include_mastered": False}).json()["mistakes"]) == 0
    assert client.delete(f"/api/mistakes/{mid}").status_code == 200

    # Writing / Journal coach (offline fallback)
    with patch.object(sm.llm, "is_up", return_value=False):
        r_jn = client.post(
            "/api/journal/check",
            json={
                "lang": "ja",
                "prompt": "What did you do today?",
                "user_text": "今日は駅で水を飲みました。",
            },
        )
    assert r_jn.status_code == 200
    jdata = r_jn.json()
    assert jdata["ok"] is True
    assert jdata["entry"]["feedback"]["mode"] == "offline"
    assert len(client.get("/api/journal", params={"lang": "ja"}).json()["entries"]) == 1


def test_backup_export_and_restore_roundtrip(isolated_env):
    client, _db, _auth, _pool, _full_dir = isolated_env

    # Add a marker vocab card before export
    assert client.post(
        "/api/vocab",
        json={"word": "花火", "reading": "はなび", "meaning": "fireworks"},
    ).status_code == 200

    # Export ZIP
    r_exp = client.get("/api/backup/export")
    assert r_exp.status_code == 200
    assert r_exp.headers["content-type"] == "application/zip"
    zip_bytes = r_exp.content
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        names = set(zf.namelist())
        assert "kotoba.db" in names
        assert "manifest.json" in names

    # Mutate DB after export
    assert client.post(
        "/api/vocab",
        json={"word": "雪だるま", "reading": "ゆきだるま", "meaning": "snowman"},
    ).status_code == 200
    words_mutated = {w["word"] for w in client.get("/api/vocab").json()["words"]}
    assert "花火" in words_mutated and "雪だるま" in words_mutated

    # Restore via JSON zip_b64
    r_res = client.post(
        "/api/backup/restore",
        json={"zip_b64": base64.b64encode(zip_bytes).decode()},
    )
    assert r_res.status_code == 200
    assert r_res.json()["ok"] is True

    # Verify state reverted to snapshot
    words_restored = {w["word"] for w in client.get("/api/vocab").json()["words"]}
    assert "花火" in words_restored
    assert "雪だるま" not in words_restored
