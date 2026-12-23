"""Declarative Language-Pair Pack registry for Kotoba.

Loads language packs from ``packs/<lang>/`` and L1->L2 interference overlays
from ``packs/pairs/<src>-<tgt>.json``.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PACKS_DIR = _REPO_ROOT / "packs"
DEFAULT_DATA_DIR = _REPO_ROOT / "data"

REQUIRED_MANIFEST_FIELDS = (
    "code",
    "native_name",
    "english_name",
    "script",
    "rtl",
    "whisper_lang",
    "tts_lang_code",
    "tts_voices",
    "tiers",
    "default_tier",
    "annotator",
    "dictionary",
)


@dataclass
class LanguagePack:
    code: str
    native_name: str
    english_name: str
    script: str
    rtl: bool
    whisper_lang: str
    tts_lang_code: str
    tts_voices: list[str]
    tiers: list[str]
    default_tier: str
    annotator: str
    dictionary: str
    pack_dir: Path
    phonology: dict[str, Any] = field(default_factory=dict)
    minimal_pairs: list[dict[str, Any]] = field(default_factory=list)
    grammar_taxonomy: list[dict[str, Any]] = field(default_factory=list)
    scenarios: list[dict[str, Any]] = field(default_factory=list)
    frequency_vocab: list[dict[str, Any]] = field(default_factory=list)
    register_rules: dict[str, Any] = field(default_factory=dict)
    prosody_benchmarks: dict[str, Any] = field(default_factory=dict)
    prompt_fragment: str = ""

    def pronunciation_pattern_ids(self) -> list[str]:
        patterns = self.phonology.get("patterns", [])
        return [p["id"] for p in patterns if isinstance(p, dict) and p.get("id")]

    def grammar_pattern_ids(self) -> list[str]:
        return [g["id"] for g in self.grammar_taxonomy if isinstance(g, dict) and g.get("id")]

    def phonology_pattern_map(self) -> dict[str, dict[str, Any]]:
        patterns = self.phonology.get("patterns", [])
        return {p["id"]: p for p in patterns if isinstance(p, dict) and p.get("id")}

    def to_manifest_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "native_name": self.native_name,
            "english_name": self.english_name,
            "script": self.script,
            "rtl": self.rtl,
            "whisper_lang": self.whisper_lang,
            "tts_lang_code": self.tts_lang_code,
            "tts_voices": list(self.tts_voices),
            "tiers": list(self.tiers),
            "default_tier": self.default_tier,
            "annotator": self.annotator,
            "dictionary": self.dictionary,
        }


@dataclass
class PairOverlay:
    source_lang: str
    target_lang: str
    title: str
    interference_patterns: list[dict[str, Any]] = field(default_factory=list)
    prompt_fragment: str = ""
    path: Path | None = None


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


class PackRegistry:
    """Discovers and serves declarative language packs and L1->L2 pair overlays."""

    def __init__(
        self,
        packs_dir: str | Path | None = None,
        data_dir: str | Path | None = None,
    ) -> None:
        self.packs_dir = Path(packs_dir) if packs_dir is not None else DEFAULT_PACKS_DIR
        self.data_dir = Path(data_dir) if data_dir is not None else DEFAULT_DATA_DIR
        self._packs: dict[str, LanguagePack] = {}
        self._pairs: dict[tuple[str, str], PairOverlay] = {}
        self._ja_fallback_scenarios: list[dict[str, Any]] | None = None
        self.reload()

    def reload(self) -> None:
        self._packs.clear()
        self._pairs.clear()
        self._ja_fallback_scenarios = None

        if not self.packs_dir.is_dir():
            log.warning("Packs directory does not exist: %s", self.packs_dir)
            return

        for child in sorted(self.packs_dir.iterdir()):
            if not child.is_dir() or child.name.startswith(".") or child.name == "pairs":
                continue
            manifest_path = child / "manifest.json"
            if not manifest_path.is_file():
                continue
            try:
                pack = self._load_pack(child)
                self._packs[pack.code] = pack
            except Exception as exc:
                log.warning("Skipping invalid language pack %s: %s", child, exc)

        pairs_dir = self.packs_dir / "pairs"
        if pairs_dir.is_dir():
            for path in sorted(pairs_dir.glob("*.json")):
                try:
                    overlay = self._load_pair_overlay(path)
                    self._pairs[(overlay.source_lang, overlay.target_lang)] = overlay
                except Exception as exc:
                    log.warning("Skipping invalid pair overlay %s: %s", path, exc)

    def _load_pack(self, pack_dir: Path) -> LanguagePack:
        manifest = _read_json(pack_dir / "manifest.json")
        if not isinstance(manifest, dict):
            raise ValueError("manifest.json must be a JSON object")
        missing = [k for k in REQUIRED_MANIFEST_FIELDS if k not in manifest]
        if missing:
            raise ValueError(f"manifest.json missing required fields: {', '.join(missing)}")

        phonology_path = pack_dir / "phonology.json"
        phonology = _read_json(phonology_path) if phonology_path.is_file() else {}

        minimal_pairs_path = pack_dir / "minimal_pairs.json"
        minimal_pairs = _read_json(minimal_pairs_path) if minimal_pairs_path.is_file() else []

        grammar_path = pack_dir / "grammar_taxonomy.json"
        grammar_taxonomy = _read_json(grammar_path) if grammar_path.is_file() else []

        scenarios_path = pack_dir / "scenarios.json"
        scenarios = _read_json(scenarios_path) if scenarios_path.is_file() else []

        freq_vocab_path = pack_dir / "frequency_vocab.json"
        frequency_vocab = _read_json(freq_vocab_path) if freq_vocab_path.is_file() else []

        reg_path = pack_dir / "register_rules.json"
        register_rules = _read_json(reg_path) if reg_path.is_file() else {}

        prosody_path = pack_dir / "prosody_benchmarks.json"
        prosody_benchmarks = _read_json(prosody_path) if prosody_path.is_file() else {}

        prompt_path = pack_dir / "prompt.txt"
        prompt_fragment = prompt_path.read_text(encoding="utf-8").strip() if prompt_path.is_file() else ""

        return LanguagePack(
            code=str(manifest["code"]),
            native_name=str(manifest["native_name"]),
            english_name=str(manifest["english_name"]),
            script=str(manifest["script"]),
            rtl=bool(manifest["rtl"]),
            whisper_lang=str(manifest["whisper_lang"]),
            tts_lang_code=str(manifest["tts_lang_code"]),
            tts_voices=[str(v) for v in manifest["tts_voices"]],
            tiers=[str(t) for t in manifest["tiers"]],
            default_tier=str(manifest["default_tier"]),
            annotator=str(manifest["annotator"]),
            dictionary=str(manifest["dictionary"]),
            pack_dir=pack_dir,
            phonology=phonology if isinstance(phonology, dict) else {},
            minimal_pairs=minimal_pairs if isinstance(minimal_pairs, list) else [],
            grammar_taxonomy=grammar_taxonomy if isinstance(grammar_taxonomy, list) else [],
            scenarios=scenarios if isinstance(scenarios, list) else [],
            frequency_vocab=frequency_vocab if isinstance(frequency_vocab, list) else [],
            register_rules=register_rules if isinstance(register_rules, dict) else {},
            prosody_benchmarks=prosody_benchmarks if isinstance(prosody_benchmarks, dict) else {},
            prompt_fragment=prompt_fragment,
        )

    def _load_pair_overlay(self, path: Path) -> PairOverlay:
        data = _read_json(path)
        if not isinstance(data, dict):
            raise ValueError("pair overlay must be a JSON object")
        source_lang = str(data.get("source_lang") or "").strip()
        target_lang = str(data.get("target_lang") or "").strip()
        if not source_lang or not target_lang:
            raise ValueError("pair overlay must specify source_lang and target_lang")
        return PairOverlay(
            source_lang=source_lang,
            target_lang=target_lang,
            title=str(data.get("title") or f"{source_lang}->{target_lang}"),
            interference_patterns=list(data.get("interference_patterns") or []),
            prompt_fragment=str(data.get("prompt_fragment") or "").strip(),
            path=path,
        )

    def list_packs(self) -> list[LanguagePack]:
        return [self._packs[code] for code in sorted(self._packs)]

    def get_pack(self, code: str) -> LanguagePack | None:
        if not code:
            return None
        return self._packs.get(code.lower())

    def get_pair_overlay(self, source_lang: str, target_lang: str) -> PairOverlay | None:
        if not source_lang or not target_lang:
            return None
        return self._pairs.get((source_lang.lower(), target_lang.lower()))

    def error_patterns_for(self, target_lang: str) -> dict[str, list[str]]:
        """Return canonical pronunciation and grammar error pattern IDs for ``target_lang``."""
        pack = self.get_pack(target_lang)
        if pack is None:
            return {"pronunciation": [], "grammar": [], "all": []}
        pron = pack.pronunciation_pattern_ids()
        gram = pack.grammar_pattern_ids()
        return {"pronunciation": pron, "grammar": gram, "all": pron + gram}

    def minimal_pairs_for(self, target_lang: str, pattern: str | None = None) -> list[dict[str, Any]]:
        """Return curated minimal pairs for ``target_lang``, optionally filtered by pattern ID."""
        pack = self.get_pack(target_lang)
        if pack is None:
            return []
        if not pattern:
            return list(pack.minimal_pairs)
        return [mp for mp in pack.minimal_pairs if mp.get("pattern") == pattern]

    def scenarios_for(self, target_lang: str) -> list[dict[str, Any]]:
        """Return roleplay scenarios for ``target_lang`` (falls back to data/scenarios.json for ja)."""
        code = (target_lang or "").lower()
        pack = self.get_pack(code)
        if pack is not None and pack.scenarios:
            return list(pack.scenarios)
        if code == "ja":
            if self._ja_fallback_scenarios is None:
                fallback_path = self.data_dir / "scenarios.json"
                if fallback_path.is_file():
                    loaded = _read_json(fallback_path)
                    self._ja_fallback_scenarios = loaded if isinstance(loaded, list) else []
                else:
                    self._ja_fallback_scenarios = []
            return list(self._ja_fallback_scenarios)
        return []

    def prompt_fragment_for(self, source_lang: str, target_lang: str) -> str:
        """Assemble the target-language tutoring fragment + register/prosody + L1->L2 overlay."""
        parts: list[str] = []
        pack = self.get_pack(target_lang)
        if pack is not None:
            if pack.prompt_fragment:
                parts.append(pack.prompt_fragment)
            if pack.register_rules:
                default_reg = pack.register_rules.get("default_register", "polite")
                regs = pack.register_rules.get("registers") or []
                reg_bits = []
                for r in regs[:3]:
                    name = r.get("label") or r.get("id") or r.get("name", "")
                    markers = ", ".join(str(m) for m in (r.get("markers") or [])[:3])
                    if name and markers:
                        reg_bits.append(f"{name}: {markers}")
                if reg_bits:
                    parts.append(f"Register rules (default: {default_reg}): {'; '.join(reg_bits)}.")
            if pack.prosody_benchmarks:
                timing = pack.prosody_benchmarks.get("timing_class", "")
                unit = pack.prosody_benchmarks.get("unit", "syllable")
                beg = pack.prosody_benchmarks.get("beginner_rate_per_sec")
                nat = pack.prosody_benchmarks.get("native_rate_per_sec")
                if timing:
                    rate_parts = []
                    if isinstance(beg, list) and len(beg) == 2:
                        rate_parts.append(f"beginner {beg[0]}-{beg[1]}")
                    if isinstance(nat, list) and len(nat) == 2:
                        rate_parts.append(f"native {nat[0]}-{nat[1]}")
                    rate_str = f" ({', '.join(rate_parts)} {unit}s/s)" if rate_parts else ""
                    parts.append(f"Prosody benchmark: {timing} rhythm{rate_str}.")
        overlay = self.get_pair_overlay(source_lang, target_lang)
        if overlay is not None:
            if overlay.prompt_fragment:
                parts.append(overlay.prompt_fragment)
            elif overlay.interference_patterns:
                bullets = "; ".join(
                    f"{p.get('title', p.get('id', ''))}: {p.get('coaching_cue', '')}".strip()
                    for p in overlay.interference_patterns[:5]
                )
                if bullets:
                    parts.append(f"L1->L2 interference notes: {bullets}")
        return "\n\n".join(parts)


_DEFAULT_REGISTRY: PackRegistry | None = None


def get_default_registry() -> PackRegistry:
    global _DEFAULT_REGISTRY
    if _DEFAULT_REGISTRY is None:
        _DEFAULT_REGISTRY = PackRegistry()
    return _DEFAULT_REGISTRY
