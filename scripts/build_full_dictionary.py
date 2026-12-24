#!/usr/bin/env python3
"""Build offline full SQLite FTS5 dictionaries (Tier 2) for Kotoba language packs.

Usage:
    .venv/bin/python scripts/build_full_dictionary.py ja zh es
    .venv/bin/python scripts/build_full_dictionary.py --all
    .venv/bin/python scripts/build_full_dictionary.py --status
    .venv/bin/python scripts/build_full_dictionary.py ja --max-entries 5000
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server.full_dictionary import (  # noqa: E402
    ALL_PACK_LANGS,
    build_full_dictionary,
    list_dictionary_statuses,
)


def _fmt_size(num_bytes: int) -> str:
    if num_bytes <= 0:
        return "-"
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.1f} MB"


def _print_status(full_dir: Path | None = None) -> None:
    rows = list_dictionary_statuses(full_dir=full_dir)
    header = f"{'LANG':<6} {'COMMON':>8} {'FULL':>10} {'FORMS':>10} {'SIZE':>10}  SOURCE"
    print(header)
    print("-" * len(header) + "-" * 24)
    for r in rows:
        full_str = f"{r['full_count']:,}" if r["full_installed"] else "-"
        forms_str = f"{r['full_forms_count']:,}" if r["full_installed"] else "-"
        size_str = _fmt_size(r["full_size_bytes"])
        src = r["full_source"] or ("not installed" if not r["full_installed"] else "")
        print(f"{r['lang']:<6} {r['common_count']:>8,} {full_str:>10} {forms_str:>10} {size_str:>10}  {src}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build offline full SQLite FTS5 dictionaries for Kotoba."
    )
    parser.add_argument(
        "langs",
        nargs="*",
        help=f"Language codes to build ({', '.join(ALL_PACK_LANGS)})",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Build full dictionaries for all 12 supported languages",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="Show Common + Full dictionary status for all 12 languages",
    )
    parser.add_argument(
        "--max-entries",
        type=int,
        default=None,
        help="Optional cap on number of headword entries per language (for quick builds)",
    )
    parser.add_argument(
        "--dir",
        type=Path,
        default=None,
        help="Optional output directory (defaults to data/dictionaries or KOTOBA_FULL_DICT_DIR)",
    )
    args = parser.parse_args(argv)

    if args.status:
        _print_status(full_dir=args.dir)
        return 0

    targets = list(ALL_PACK_LANGS) if args.all else [l.strip().lower() for l in args.langs if l.strip()]
    if not targets:
        parser.print_help()
        return 1

    invalid = [t for t in targets if t not in ALL_PACK_LANGS]
    if invalid:
        print(f"Unsupported language(s): {', '.join(invalid)}", file=sys.stderr)
        print(f"Supported: {', '.join(ALL_PACK_LANGS)}", file=sys.stderr)
        return 2

    failures = 0
    for lang in targets:
        t0 = time.monotonic()
        print(f"[{lang}] Building full dictionary...")
        try:
            res = build_full_dictionary(
                lang=lang,
                full_dir=args.dir,
                max_entries=args.max_entries,
                progress_cb=lambda msg, _l=lang: print(f"  [{_l}] {msg}"),
            )
            dt = time.monotonic() - t0
            print(
                f"[{lang}] Built {res['path']} — "
                f"{res['entry_count']:,} entries, {res['form_count']:,} forms, "
                f"{_fmt_size(res['size_bytes'])} ({res['source']}) in {dt:.1f}s"
            )
        except Exception as exc:
            failures += 1
            print(f"[{lang}] ERROR: {exc}", file=sys.stderr)

    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
