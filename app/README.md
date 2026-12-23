# Kotoba

A local language tutor for Denial phones and Linux desktops, drawn with GPUI and Denial's mobile materials. Japanese is the flagship language pack, and the same app shell works with the starter Spanish and French packs.

Part of the **Pulsar-DT** organization: <https://github.com/Pulsar-DT/kotoba>.

| Screen | What it does |
| --- | --- |
| Chat | Free conversation, roleplay scenarios for the active language pack (Japanese: 90 scenarios across JLPT N5–N3; Spanish/French: 12 each at CEFR A1–B1), text or voice input, corrections with explanations, readings where supported, tips and spoken teacher replies. |
| Speak | Pronunciation drills: read a sentence aloud, get a score, a per-mora heat strip for Japanese or a word-level comparison for starter packs, concrete issues, an English coaching note, and a retry button. |
| Roleplay sheet | Scenarios for the active pack filterable by level, with Kotoba playing the other role. |
| Settings | Backend URL, language pack selector, teacher voice (voices come from the active pack), autoplay, and the level chip (cycles the active pack's levels). |

The app is a client for the **Kotoba backend** in this repository (`server/`): a fine-tuned Qwen3.5-2B tutor (llama.cpp), Whisper large-v3-turbo ASR (whisper.cpp, language selected by the active pack), a Japanese hiragana wav2vec2 pronunciation model with acoustic っ/long-vowel checks (other packs use transcript-level comparison), and Kokoro TTS with per-pack voices.

![Kotoba](docs/screenshots/kotoba.png)

## Behaviour notes

- The language pack, scenarios, phrases, voices, levels, greeting and UI copy are loaded from `GET /api/packs`, `/api/config`, `/api/scenarios` and `/api/phrases`, and every request carries the active `pack`.
- The first screen is a welcome card with quick prompts. Picking **Free chat** starts with a local greeting; picking a roleplay asks Kotoba to open the scene in character.
- Chat messages are stored in memory only; closing the app clears the conversation.
- The microphone button uses `pw-record` (16 kHz mono WAV) and the speaker button uses `pw-play` (falling back to `mpv`).
- Voice chat sends the recording to `/api/speech/chat`; if the speech analyzer hears unclear sounds, a **Sound check** card appears under your bubble with an **Open in Speak** shortcut.
- Speak mode uses `/api/pronounce`; the first Japanese request loads the pronunciation model, so expect a few seconds before results appear.
- Settings are saved in `$XDG_CONFIG_HOME/kotoba/settings.json` (including the selected `pack`). `KOTOBA_SERVER` overrides the default URL on first launch.

## Running

This is a standalone Cargo workspace (`app/` plus vendored `vendor/denial-look*`). It expects a sibling `gpui-ashare` checkout of the patched GPUI fork at `../gpui-ashare`; see the top-level README.

```sh
cargo run --release -p kotoba-gpui
cargo run --release -p kotoba-gpui -- --fullscreen
```

Start the backend first:

```sh
scripts/run_server.sh
```

On a phone, put the desktop backend's address (or an SSH forward such as `http://127.0.0.1:18472`) in `~/.config/kotoba/settings.json`.

## Installing on a Denial phone

```sh
install -Dm755 target/release/kotoba-gpui /usr/lib/kotoba-gpui/kotoba-gpui
install -Dm644 app/packaging/io.github.coffeecode3d.Kotoba.desktop \
  /usr/share/applications/io.github.coffeecode3d.Kotoba.desktop
install -Dm644 app/packaging/io.github.coffeecode3d.Kotoba.png \
  /usr/share/icons/hicolor/512x512/apps/io.github.coffeecode3d.Kotoba.png
gtk-update-icon-cache -f /usr/share/icons/hicolor
update-desktop-database /usr/share/applications
```

## License

GPL-3.0-or-later: the app is ours, and it links the toolkit's GPL libraries. See `LICENSE`.
