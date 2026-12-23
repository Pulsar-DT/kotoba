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
    def __init__(self, db: KotobaDB):
        self.db = db
        self._jmd = None
        self._jmd_checked = False
        self._lock = threading.Lock()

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

    def lookup(self, query: str, limit: int = 5) -> dict[str, Any]:
        q = (query or "").strip()
        if not q:
            return {"query": "", "entries": [], "deck_matches": [], "jmdict_available": self.jmdict_available}

        deck_matches = self.db.list_vocab(query=q, limit=limit)
        deck_by_word = {c["word"]: c for c in deck_matches}
        entries: list[dict[str, Any]] = []

        jmd = self._get_jamdict()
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

        # If JMdict isn't installed or had no match, still return reading + deck matches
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
        elif not entries:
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
            "jmdict_available": jmd is not None,
            "entries": entries,
            "deck_matches": deck_matches,
        }

    def enrich_vocab_fields(self, word: str, reading: str = "", meaning: str = "") -> tuple[str, str, str]:
        """Fill missing (reading, romaji, meaning) from JMdict and pykakasi."""
        r = (reading or "").strip()
        m = (meaning or "").strip()
        if not r or not m:
            res = self.lookup(word, limit=1)
            if res["entries"]:
                first = res["entries"][0]
                if not r and first.get("reading"):
                    r = first["reading"]
                if not m and first.get("meaning"):
                    m = first["meaning"]
        hira, romaji = kana_and_romaji(r or word)
        if not r:
            r = hira
        return r, romaji, m
