# Kotoba

A local Japanese tutor for Denial phones and Linux desktops, drawn with GPUI and Denial's mobile materials.

| Screen | What it does |
| --- | --- |
| Chat | Free conversation, roleplay scenarios across JLPT N5–N3, text or voice input, corrections with explanations, kana readings, tips and spoken teacher replies. |
| Speak | Pronunciation drills: read a sentence aloud, get a score, per-mora heat strip, concrete sound/timing issues (long vowels, small っ, ら行, つ, ふ, ん, rhythm), an English coaching note, and a retry button. |
| Roleplay sheet | 90 scenarios (café, hotel, izakaya, interview, date, …) filterable by level, with Kotoba playing the other role. |
| Settings | Backend URL, teacher voice (5 Kokoro Japanese voices), autoplay, and the level chip (N5 → N4 → N3). |

The app is a client for the **Kotoba backend** in this repository (`server/`): a fine-tuned Qwen3.5-2B abliterated tutor (llama.cpp), Whisper large-v3-turbo Japanese ASR (whisper.cpp), a hiragana wav2vec2 pronunciation model with acoustic っ/long-vowel checks, and Kokoro Japanese TTS.

![Kotoba](docs/screenshots/kotoba.png)

## Behaviour notes

- The first screen is a welcome card with quick prompts. Picking **Free chat** starts with a local greeting; picking a roleplay asks Kotoba to open the scene in character.
- Chat messages are stored in memory only; closing the app clears the conversation.
- The microphone button uses `pw-record` (16 kHz mono WAV) and the speaker button uses `pw-play` (falling back to `mpv`).
- Voice chat sends the recording to `/api/speech/chat`; if the speech analyzer hears unclear sounds, a **Sound check** card appears under your bubble with an **Open in Speak** shortcut.
- Speak mode uses `/api/pronounce`; the first request loads the pronunciation model, so expect a few seconds before results appear.
- Settings are saved in `$XDG_CONFIG_HOME/kotoba/settings.json`. `KOTOBA_SERVER` overrides the default URL on first launch.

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

On a phone, put the desktop backend's address (or an SSH forward such as `http://127.0.0.1:8765`) in `~/.config/kotoba/settings.json`.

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
