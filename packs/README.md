# Kotoba language packs

Kotoba's core tutor model, backend and app are language-agnostic. Each language
lives in a self-contained directory under `packs/<id>/` and is loaded by the
stdlib-only `packs.py` loader (shared by the runtime server, prompt builder and
training scripts).

Current packs:

| Id | Language | Levels | Speech | Pronunciation | Status |
| --- | --- | --- | --- | --- | --- |
| `ja` | Japanese (日本語) | JLPT N5–N3 | Whisper `ja`, Kokoro Japanese voices | `ja-mora` wav2vec2 + acoustic checks, pykakasi reading/romaji | Flagship, fully polished |
| `es` | Spanish (Español) | CEFR A1–B1 | Whisper `es`, Kokoro Spanish voices | `transcript` word-level comparison | Starter |
| `fr` | French (Français) | CEFR A1–B1 | Whisper `fr`, Kokoro French voices | `transcript` word-level comparison | Starter |

Set `KOTOBA_PACKS_DIR` to load packs from another directory, and
`KOTOBA_DEFAULT_PACK` to change the default (currently `ja`). The app selects a
pack from Settings and sends `pack=<id>` on API requests.

## Files in a pack

A pack directory contains `pack.json` (the manifest) plus content files named
in the manifest's `files` map:

- `scenarios.json` — roleplay scenarios with `title` (or `title_ja`/`title_native`),
  `en`, `level`, `register`, `tutor_role`, `learner_role`, `goal`.
- `phrases.json` — speaking-drill sentences: `text`, optional `reading` and
  `romanization`.
- `meta.json` — optional curated teaching notes (Japanese flagship).

The manifest sections are:

- **`id`, `name`, `native_name`, `description`, `locale`, `direction`** — pack identity and UI labels.
- **`tutor`** — target `language`, `script` guidance, `levels` and
  `default_level`, `level_prefix` (for example `JLPT` or `CEFR`),
  `level_guidance`, and `instructions[]` (language-specific coaching rules
  appended to the core prompt).
- **`reading`** — display annotation engine and label. `pykakasi` adds hiragana
  readings and Hepburn romaji for Japanese; `none` returns empty strings.
- **`speech.asr`** — Whisper language code.
- **`speech.tts`** — `engine` (`kokoro` or `none`), Kokoro `lang_code`,
  `default_voice`, and `voices[]` (`{ "id", "name" }`).
- **`speech.pronunciation`** — `engine` (`ja-mora` or `transcript`), optional
  model path, and display `unit` / `unit_plural`.
- **`ui`** — glyph, tagline, input placeholder, free-chat hint, speak note,
  greeting and welcome prompt examples.

## Adding a language

1. Copy `packs/es/` to `packs/<id>/` and update `pack.json` (id, names, locale,
   tutor language/script/levels/instructions, ASR language, TTS voices, UI
   strings).
2. Write level-appropriate `scenarios.json` and `phrases.json` content.
3. Restart the backend (or clear the loader cache); the new pack automatically
   appears in `GET /api/packs` and the app's Settings sheet.

New packs without an acoustic model use the transcript analyzer
(`server/pronunciation_transcript.py`) and never invent acoustic measurements.
Japanese's mora analyzer and reading display remain available as the reference
implementation for richer future pack plugins (G2P/display annotators,
dictionary adapters, canonical error taxonomies and starter vocabulary).
