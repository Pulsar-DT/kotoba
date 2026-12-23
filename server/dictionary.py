"""Offline Japanese dictionary (JMdict via jamdict) merged with the learner's SRS deck."""
from __future__ import annotations

import threading
from typing import Any

import pykakasi

from server.db import KotobaDB

_kks = pykakasi.kakasi()


def kana_and_romaji(text: str) -> tuple[str, str]:
    t = (text or "").strip()
    if not t:
        return "", ""
    try:
        parts = _kks.convert(t)
        hira = "".join(p.get("hira", p.get("orig", "")) for p in parts)
        romaji = " ".join(p.get("hepburn", "") for p in parts if p.get("hepburn", ""))
        return hira, romaji
    except Exception:
        return "", ""


class JapaneseDictionary:
    def __init__(self, db: KotobaDB, pack_registry: Any | None = None):
        self.db = db
        self._pack_registry = pack_registry
        self._jmd = None
        self._jmd_checked = False
        self._lock = threading.Lock()

    def _get_registry(self):
        if self._pack_registry is None:
            try:
                from server.packs import get_default_registry
                self._pack_registry = get_default_registry()
            except Exception:
                self._pack_registry = False
        return self._pack_registry if self._pack_registry else None

    def _get_jamdict(self):
        if self._jmd_checked:
            return self._jmd
        with self._lock:
            if not self._jmd_checked:
                self._jmd_checked = True
                try:
                    from jamdict import Jamdict
                    self._jmd = Jamdict()
                except Exception:
                    self._jmd = None
        return self._jmd

    @property
    def jmdict_available(self) -> bool:
        return self._get_jamdict() is not None

    def _lookup_pack_vocab(self, q: str, lang: str, limit: int, deck_by_word: dict[str, dict]) -> list[dict[str, Any]]:
        reg = self._get_registry()
        if reg is None:
            return []
        pack = reg.get_pack(lang)
        if pack is None or not pack.frequency_vocab:
            return []
        ql = q.lower()
        exact: list[dict[str, Any]] = []
        partial: list[dict[str, Any]] = []
        for item in pack.frequency_vocab:
            w = str(item.get("word") or "")
            r = str(item.get("reading") or "")
            m = str(item.get("meaning") or "")
            if not w:
                continue
            wl, rl, ml = w.lower(), r.lower(), m.lower()
            if ql == wl or (rl and ql == rl):
                exact.append(item)
            elif ql in wl or (rl and ql in rl) or (ml and ql in ml):
                partial.append(item)
        hits = (exact + partial)[:limit]
        out: list[dict[str, Any]] = []
        for item in hits:
            w = str(item.get("word") or "")
            r = str(item.get("reading") or "")
            m = str(item.get("meaning") or "")
            deck_card = deck_by_word.get(w) or self.db.get_vocab_by_word(w)
            out.append({
                "word": w,
                "kanji_forms": [w],
                "reading": r,
                "romaji": r if lang != "ja" else kana_and_romaji(r or w)[1],
                "senses": [{"glosses": [m], "pos": [str(item.get("pos") or "")]}] if m else [],
                "meaning": m,
                "tier": item.get("tier", ""),
                "rank": item.get("rank"),
                "zipf": item.get("zipf"),
                "in_deck": deck_card is not None,
                "srs": {
                    "status": deck_card["status"],
                    "reps": deck_card["reps"],
                    "interval_days": deck_card["interval_days"],
                    "due_at": deck_card["due_at"],
                } if deck_card else None,
            })
        return out

    def lookup(self, query: str, limit: int = 5, lang: str = "ja") -> dict[str, Any]:
        q = (query or "").strip()
        lang_code = (lang or "ja").strip().lower()
        if not q:
            return {"query": "", "lang": lang_code, "entries": [], "deck_matches": [], "jmdict_available": self.jmdict_available}

        deck_matches = self.db.list_vocab(query=q, limit=limit)
        deck_by_word = {c["word"]: c for c in deck_matches}
        entries: list[dict[str, Any]] = []
        seen_words: set[str] = set()

        jmd = self._get_jamdict() if lang_code == "ja" else None
        if jmd is not None:
            try:
                res = jmd.lookup(q)
                for e in (res.entries or [])[:limit]:
                    kanji = [k.text for k in (e.kanji_forms or [])]
                    kana = [k.text for k in (e.kana_forms or [])]
                    senses = []
                    for s in (e.senses or [])[:4]:
                        glosses = [g.text for g in (s.gloss or [])]
                        pos = list(s.pos or [])
                        if glosses:
                            senses.append({"glosses": glosses, "pos": pos})
                    headword = kanji[0] if kanji else (kana[0] if kana else q)
                    reading = kana[0] if kana else ""
                    _, romaji = kana_and_romaji(reading or headword)
                    deck_card = deck_by_word.get(headword) or self.db.get_vocab_by_word(headword)
                    seen_words.add(headword)
                    entries.append({
                        "word": headword,
                        "kanji_forms": kanji,
                        "reading": reading,
                        "romaji": romaji,
                        "senses": senses,
                        "meaning": "; ".join(senses[0]["glosses"]) if senses else "",
                        "in_deck": deck_card is not None,
                        "srs": {
                            "status": deck_card["status"],
                            "reps": deck_card["reps"],
                            "interval_days": deck_card["interval_days"],
                            "due_at": deck_card["due_at"],
                        } if deck_card else None,
                    })
            except Exception:
                pass

        # Search active language pack's real-corpus frequency_vocab (all 12 languages)
        if len(entries) < limit:
            for item in self._lookup_pack_vocab(q, lang_code, limit - len(entries), deck_by_word):
                if item["word"] not in seen_words:
                    seen_words.add(item["word"])
                    entries.append(item)

        # If neither JMdict nor pack vocab matched, still return deck matches or reading
        if not entries and deck_matches:
            for c in deck_matches[:limit]:
                entries.append({
                    "word": c["word"],
                    "kanji_forms": [c["word"]],
                    "reading": c["reading"],
                    "romaji": c["romaji"],
                    "senses": [{"glosses": [c["meaning"]], "pos": []}] if c["meaning"] else [],
                    "meaning": c["meaning"],
                    "in_deck": True,
                    "srs": {
                        "status": c["status"],
                        "reps": c["reps"],
                        "interval_days": c["interval_days"],
                        "due_at": c["due_at"],
                    },
                })
        elif not entries and lang_code == "ja":
            hira, romaji = kana_and_romaji(q)
            if hira:
                entries.append({
                    "word": q,
                    "kanji_forms": [q],
                    "reading": hira,
                    "romaji": romaji,
                    "senses": [],
                    "meaning": "",
                    "in_deck": False,
                    "srs": None,
                })

        return {
            "query": q,
            "lang": lang_code,
            "jmdict_available": self.jmdict_available,
            "entries": entries,
            "deck_matches": deck_matches,
        }

    def enrich_vocab_fields(self, word: str, reading: str = "", meaning: str = "", lang: str = "ja") -> tuple[str, str, str]:
        """Fill missing (reading, romaji, meaning) from JMdict, pack vocab, and pykakasi."""
        r = (reading or "").strip()
        m = (meaning or "").strip()
        lang_code = (lang or "ja").strip().lower()
        if not r or not m:
            res = self.lookup(word, limit=1, lang=lang_code)
            if res["entries"]:
                first = res["entries"][0]
                if not r and first.get("reading"):
                    r = first["reading"]
                if not m and first.get("meaning"):
                    m = first["meaning"]
        if lang_code == "ja":
            hira, romaji = kana_and_romaji(r or word)
            if not r:
                r = hira
            return r, romaji, m
        return r or word, r or word, m
