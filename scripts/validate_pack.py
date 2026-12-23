#!/usr/bin/env python3
"""CLI validator for Kotoba declarative Language-Pair Packs.

Usage:
    python scripts/validate_pack.py [pack_dir_or_pair_json...]

With no arguments, validates every pack under ``packs/<lang>/`` and every pair
overlay under ``packs/pairs/*.json``. Exits 0 on pass, 1 on any error.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PACKS_DIR = REPO_ROOT / "packs"

VALID_SEVERITIES = {"low", "medium", "high"}
REQUIRED_MANIFEST_TYPES: dict[str, type | tuple[type, ...]] = {
    "code": str,
    "native_name": str,
    "english_name": str,
    "script": str,
    "rtl": bool,
    "whisper_lang": str,
    "tts_lang_code": str,
    "tts_voices": list,
    "tiers": list,
    "default_tier": str,
    "annotator": str,
    "dictionary": str,
}


def _load_json(path: Path, errors: list[str]) -> Any:
    if not path.is_file():
        errors.append(f"Missing required file: {path}")
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        errors.append(f"Invalid JSON in {path}: {exc}")
        return None


def validate_language_pack(pack_dir: Path) -> list[str]:
    errors: list[str] = []
    if not pack_dir.is_dir():
        return [f"Pack path is not a directory: {pack_dir}"]

    # 1. manifest.json
    manifest = _load_json(pack_dir / "manifest.json", errors)
    tiers: set[str] = set()
    if isinstance(manifest, dict):
        for field, expected_type in REQUIRED_MANIFEST_TYPES.items():
            if field not in manifest:
                errors.append(f"{pack_dir.name}/manifest.json: missing required field '{field}'")
            elif not isinstance(manifest[field], expected_type):
                errors.append(
                    f"{pack_dir.name}/manifest.json: field '{field}' must be {expected_type}, got {type(manifest[field]).__name__}"
                )
        code = manifest.get("code")
        if isinstance(code, str) and code != pack_dir.name:
            errors.append(f"{pack_dir.name}/manifest.json: code '{code}' does not match directory name '{pack_dir.name}'")
        voices = manifest.get("tts_voices")
        if isinstance(voices, list) and (not voices or not all(isinstance(v, str) and v.strip() for v in voices)):
            errors.append(f"{pack_dir.name}/manifest.json: tts_voices must be a non-empty list of strings")
        raw_tiers = manifest.get("tiers")
        if isinstance(raw_tiers, list):
            if not raw_tiers or not all(isinstance(t, str) and t.strip() for t in raw_tiers):
                errors.append(f"{pack_dir.name}/manifest.json: tiers must be a non-empty list of strings")
            else:
                tiers = set(raw_tiers)
                if manifest.get("default_tier") not in tiers:
                    errors.append(
                        f"{pack_dir.name}/manifest.json: default_tier '{manifest.get('default_tier')}' not in tiers {raw_tiers}"
                    )
    elif manifest is not None:
        errors.append(f"{pack_dir.name}/manifest.json: root must be a JSON object")

    # 2. phonology.json
    phonology = _load_json(pack_dir / "phonology.json", errors)
    valid_contrasts: set[str] = set()
    valid_patterns: set[str] = set()
    if isinstance(phonology, dict):
        contrasts = phonology.get("contrasts")
        if not isinstance(contrasts, dict) or not contrasts:
            errors.append(f"{pack_dir.name}/phonology.json: 'contrasts' must be a non-empty object")
        else:
            valid_contrasts = set(contrasts.keys())
            for cid, cobj in contrasts.items():
                if not isinstance(cobj, dict) or not cobj.get("name") or not cobj.get("description"):
                    errors.append(f"{pack_dir.name}/phonology.json: contrast '{cid}' must have 'name' and 'description'")

        patterns = phonology.get("patterns")
        if not isinstance(patterns, list) or not patterns:
            errors.append(f"{pack_dir.name}/phonology.json: 'patterns' must be a non-empty list")
        else:
            for idx, pat in enumerate(patterns):
                if not isinstance(pat, dict):
                    errors.append(f"{pack_dir.name}/phonology.json: pattern[{idx}] must be an object")
                    continue
                pid = pat.get("id")
                if not isinstance(pid, str) or not pid.strip():
                    errors.append(f"{pack_dir.name}/phonology.json: pattern[{idx}] missing valid 'id'")
                    continue
                if pid in valid_patterns:
                    errors.append(f"{pack_dir.name}/phonology.json: duplicate pattern id '{pid}'")
                valid_patterns.add(pid)
                if not isinstance(pat.get("name"), str) or not pat["name"].strip():
                    errors.append(f"{pack_dir.name}/phonology.json: pattern '{pid}' missing 'name'")
                if not isinstance(pat.get("articulation_cue"), str) or not pat["articulation_cue"].strip():
                    errors.append(f"{pack_dir.name}/phonology.json: pattern '{pid}' missing 'articulation_cue'")
                sev = pat.get("severity_default")
                if sev not in VALID_SEVERITIES:
                    errors.append(f"{pack_dir.name}/phonology.json: pattern '{pid}' invalid severity_default '{sev}'")
                contrast = pat.get("contrast")
                if contrast is not None and contrast not in valid_contrasts:
                    errors.append(
                        f"{pack_dir.name}/phonology.json: pattern '{pid}' references unknown contrast '{contrast}'"
                    )
                confs = pat.get("ipa_confusions", [])
                if not isinstance(confs, list):
                    errors.append(f"{pack_dir.name}/phonology.json: pattern '{pid}' ipa_confusions must be a list")
                else:
                    for cidx, rule in enumerate(confs):
                        if not isinstance(rule, dict) or not rule.get("expected") or not rule.get("observed"):
                            errors.append(
                                f"{pack_dir.name}/phonology.json: pattern '{pid}' ipa_confusions[{cidx}] must have 'expected' and 'observed'"
                            )
    elif phonology is not None:
        errors.append(f"{pack_dir.name}/phonology.json: root must be a JSON object")

    # 3. minimal_pairs.json
    minimal_pairs = _load_json(pack_dir / "minimal_pairs.json", errors)
    if isinstance(minimal_pairs, list):
        if not minimal_pairs:
            errors.append(f"{pack_dir.name}/minimal_pairs.json: must be a non-empty list")
        for idx, mp in enumerate(minimal_pairs):
            if not isinstance(mp, dict):
                errors.append(f"{pack_dir.name}/minimal_pairs.json: entry[{idx}] must be an object")
                continue
            pat = mp.get("pattern")
            if not isinstance(pat, str) or pat not in valid_patterns:
                errors.append(
                    f"{pack_dir.name}/minimal_pairs.json: entry[{idx}] references unknown phonology pattern '{pat}'"
                )
            contrast = mp.get("contrast")
            if contrast is not None and contrast not in valid_contrasts:
                errors.append(
                    f"{pack_dir.name}/minimal_pairs.json: entry[{idx}] references unknown contrast '{contrast}'"
                )
            for side in ("a", "b"):
                item = mp.get(side)
                if not isinstance(item, dict):
                    errors.append(f"{pack_dir.name}/minimal_pairs.json: entry[{idx}] missing object '{side}'")
                    continue
                for req in ("text", "reading", "meaning"):
                    if not isinstance(item.get(req), str) or not item[req].strip():
                        errors.append(
                            f"{pack_dir.name}/minimal_pairs.json: entry[{idx}].{side} missing non-empty '{req}'"
                        )
    elif minimal_pairs is not None:
        errors.append(f"{pack_dir.name}/minimal_pairs.json: root must be a JSON list")

    # 4. grammar_taxonomy.json
    grammar = _load_json(pack_dir / "grammar_taxonomy.json", errors)
    if isinstance(grammar, list):
        if not grammar:
            errors.append(f"{pack_dir.name}/grammar_taxonomy.json: must be a non-empty list")
        seen_gram: set[str] = set()
        for idx, item in enumerate(grammar):
            if not isinstance(item, dict):
                errors.append(f"{pack_dir.name}/grammar_taxonomy.json: entry[{idx}] must be an object")
                continue
            gid = item.get("id")
            if not isinstance(gid, str) or not gid.strip():
                errors.append(f"{pack_dir.name}/grammar_taxonomy.json: entry[{idx}] missing valid 'id'")
                continue
            if gid in seen_gram:
                errors.append(f"{pack_dir.name}/grammar_taxonomy.json: duplicate id '{gid}'")
            seen_gram.add(gid)
            if not isinstance(item.get("name"), str) or not item["name"].strip():
                errors.append(f"{pack_dir.name}/grammar_taxonomy.json: '{gid}' missing 'name'")
            if not isinstance(item.get("description"), str) or not item["description"].strip():
                errors.append(f"{pack_dir.name}/grammar_taxonomy.json: '{gid}' missing 'description'")
    elif grammar is not None:
        errors.append(f"{pack_dir.name}/grammar_taxonomy.json: root must be a JSON list")

    # 5. prompt.txt
    prompt_path = pack_dir / "prompt.txt"
    if not prompt_path.is_file() or not prompt_path.read_text(encoding="utf-8").strip():
        errors.append(f"{pack_dir.name}/prompt.txt: missing or empty")

    # 6. scenarios.json (optional, validated when present)
    scenarios_path = pack_dir / "scenarios.json"
    if scenarios_path.is_file():
        scenarios = _load_json(scenarios_path, errors)
        if isinstance(scenarios, list):
            for idx, sc in enumerate(scenarios):
                if not isinstance(sc, dict):
                    errors.append(f"{pack_dir.name}/scenarios.json: entry[{idx}] must be an object")
                    continue
                if "id" not in sc:
                    errors.append(f"{pack_dir.name}/scenarios.json: entry[{idx}] missing 'id'")
                has_title = any(
                    isinstance(sc.get(k), str) and sc[k].strip()
                    for k in ("title", f"title_{pack_dir.name}")
                )
                if not has_title:
                    errors.append(f"{pack_dir.name}/scenarios.json: entry[{idx}] missing 'title'")
                for req in ("en", "level", "register", "tutor_role", "learner_role", "goal"):
                    if not isinstance(sc.get(req), str) or not sc[req].strip():
                        errors.append(f"{pack_dir.name}/scenarios.json: entry[{idx}] missing non-empty '{req}'")
                if tiers and isinstance(sc.get("level"), str) and sc["level"] not in tiers:
                    errors.append(
                        f"{pack_dir.name}/scenarios.json: entry[{idx}] level '{sc['level']}' not in manifest tiers {sorted(tiers)}"
                    )
        elif scenarios is not None:
            errors.append(f"{pack_dir.name}/scenarios.json: root must be a JSON list")

    # 7. frequency_vocab.json (optional, validated when present)
    freq_path = pack_dir / "frequency_vocab.json"
    if freq_path.is_file():
        fvocab = _load_json(freq_path, errors)
        if isinstance(fvocab, list):
            if not fvocab:
                errors.append(f"{pack_dir.name}/frequency_vocab.json: must be a non-empty list")
            seen_vid: set[str] = set()
            for idx, item in enumerate(fvocab):
                if not isinstance(item, dict):
                    errors.append(f"{pack_dir.name}/frequency_vocab.json: entry[{idx}] must be an object")
                    continue
                vid = item.get("id")
                if not isinstance(vid, str) or not vid.strip():
                    errors.append(f"{pack_dir.name}/frequency_vocab.json: entry[{idx}] missing 'id'")
                elif vid in seen_vid:
                    errors.append(f"{pack_dir.name}/frequency_vocab.json: duplicate id '{vid}'")
                else:
                    seen_vid.add(vid)
                if not isinstance(item.get("word"), str) or not item["word"].strip():
                    errors.append(f"{pack_dir.name}/frequency_vocab.json: entry[{idx}] missing 'word'")
                if tiers and isinstance(item.get("tier"), str) and item["tier"] not in tiers:
                    errors.append(
                        f"{pack_dir.name}/frequency_vocab.json: entry[{idx}] tier '{item['tier']}' not in manifest tiers {sorted(tiers)}"
                    )
        elif fvocab is not None:
            errors.append(f"{pack_dir.name}/frequency_vocab.json: root must be a JSON list")

    # 8. register_rules.json (optional, validated when present)
    reg_path = pack_dir / "register_rules.json"
    if reg_path.is_file():
        reg = _load_json(reg_path, errors)
        if isinstance(reg, dict):
            if not isinstance(reg.get("default_register"), str) or not reg["default_register"].strip():
                errors.append(f"{pack_dir.name}/register_rules.json: missing 'default_register'")
            if not isinstance(reg.get("registers"), list) or not reg["registers"]:
                errors.append(f"{pack_dir.name}/register_rules.json: 'registers' must be a non-empty list")
        elif reg is not None:
            errors.append(f"{pack_dir.name}/register_rules.json: root must be a JSON object")

    # 9. prosody_benchmarks.json (optional, validated when present)
    pros_path = pack_dir / "prosody_benchmarks.json"
    if pros_path.is_file():
        pros = _load_json(pros_path, errors)
        if isinstance(pros, dict):
            if not isinstance(pros.get("timing_class"), str) or not pros["timing_class"].strip():
                errors.append(f"{pack_dir.name}/prosody_benchmarks.json: missing 'timing_class'")
            if not isinstance(pros.get("beginner_rate_per_sec"), list) or len(pros["beginner_rate_per_sec"]) != 2:
                errors.append(f"{pack_dir.name}/prosody_benchmarks.json: 'beginner_rate_per_sec' must be a 2-element list")
            if not isinstance(pros.get("native_rate_per_sec"), list) or len(pros["native_rate_per_sec"]) != 2:
                errors.append(f"{pack_dir.name}/prosody_benchmarks.json: 'native_rate_per_sec' must be a 2-element list")
        elif pros is not None:
            errors.append(f"{pack_dir.name}/prosody_benchmarks.json: root must be a JSON object")

    return errors


def validate_pair_overlay(path: Path, known_packs: set[str] | None = None) -> list[str]:
    errors: list[str] = []
    data = _load_json(path, errors)
    if not isinstance(data, dict):
        if data is not None:
            errors.append(f"{path.name}: root must be a JSON object")
        return errors

    src = data.get("source_lang")
    tgt = data.get("target_lang")
    if not isinstance(src, str) or not src.strip():
        errors.append(f"{path.name}: missing non-empty 'source_lang'")
    if not isinstance(tgt, str) or not tgt.strip():
        errors.append(f"{path.name}: missing non-empty 'target_lang'")
    if isinstance(src, str) and isinstance(tgt, str):
        expected_stem = f"{src}-{tgt}"
        if path.stem != expected_stem:
            errors.append(f"{path.name}: filename stem '{path.stem}' does not match '{expected_stem}'")
        if known_packs is not None and tgt not in known_packs:
            errors.append(f"{path.name}: target_lang '{tgt}' has no corresponding pack under packs/")

    patterns = data.get("interference_patterns")
    if not isinstance(patterns, list) or not patterns:
        errors.append(f"{path.name}: 'interference_patterns' must be a non-empty list")
    else:
        seen_ids: set[str] = set()
        for idx, pat in enumerate(patterns):
            if not isinstance(pat, dict):
                errors.append(f"{path.name}: interference_patterns[{idx}] must be an object")
                continue
            pid = pat.get("id")
            if not isinstance(pid, str) or not pid.strip():
                errors.append(f"{path.name}: interference_patterns[{idx}] missing 'id'")
                continue
            if pid in seen_ids:
                errors.append(f"{path.name}: duplicate interference pattern id '{pid}'")
            seen_ids.add(pid)
            for req in ("category", "title", "l1_habit", "l2_target", "coaching_cue"):
                if not isinstance(pat.get(req), str) or not pat[req].strip():
                    errors.append(f"{path.name}: pattern '{pid}' missing non-empty '{req}'")

    if not isinstance(data.get("prompt_fragment"), str) or not data["prompt_fragment"].strip():
        errors.append(f"{path.name}: missing non-empty 'prompt_fragment'")
    return errors


def main(argv: list[str]) -> int:
    targets = [Path(a) for a in argv[1:]]
    all_errors: list[str] = []
    checked = 0

    if not targets:
        if not DEFAULT_PACKS_DIR.is_dir():
            print(f"ERROR: Packs directory not found: {DEFAULT_PACKS_DIR}", file=sys.stderr)
            return 1
        pack_dirs = sorted(
            p for p in DEFAULT_PACKS_DIR.iterdir()
            if p.is_dir() and not p.name.startswith(".") and p.name != "pairs"
        )
        known_packs = {p.name for p in pack_dirs}
        for pdir in pack_dirs:
            checked += 1
            errs = validate_language_pack(pdir)
            if errs:
                all_errors.extend(errs)
            else:
                print(f"OK   pack/{pdir.name}")

        pairs_dir = DEFAULT_PACKS_DIR / "pairs"
        if pairs_dir.is_dir():
            for pair_file in sorted(pairs_dir.glob("*.json")):
                checked += 1
                errs = validate_pair_overlay(pair_file, known_packs=known_packs)
                if errs:
                    all_errors.extend(errs)
                else:
                    print(f"OK   pairs/{pair_file.name}")
    else:
        for target in targets:
            checked += 1
            if target.is_file() and target.suffix == ".json":
                errs = validate_pair_overlay(target)
                label = str(target)
            else:
                errs = validate_language_pack(target)
                label = str(target)
            if errs:
                all_errors.extend(errs)
            else:
                print(f"OK   {label}")

    if checked == 0:
        print("ERROR: No packs found to validate.", file=sys.stderr)
        return 1

    if all_errors:
        print(f"\nFAILED with {len(all_errors)} error(s):", file=sys.stderr)
        for err in all_errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(f"\nAll {checked} pack/overlay target(s) passed validation.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
