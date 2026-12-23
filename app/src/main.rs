//! Kotoba — a local language tutor for Denial phones and the desktop.
//!
//! The app is a thin, touch-first client for the local Kotoba backend:
//! roleplay chat with corrections, voice input, pronunciation drills and
//! spoken teacher replies. The tutor language comes from server-side Kotoba
//! language packs, so the same app works with Japanese, Spanish, French, …

mod api;
mod audio;

use std::path::PathBuf;
use std::process::Child;

use denial_look::mobile::{GESTURE_INSET, GROUP_HEIGHT, ISLAND_GAP};
use denial_look::{Appearance, INSET, Look, SettingsWatch, motion};
use denial_look_gpui::input::{Submitted, TextInput};
use denial_look_gpui::{
    Icon, backing, chip, color, control_fill, glass_group, icon, island, modal_layer, modal_sheet, solid,
};
use gpui::{
    AnyElement, App, AsyncApp, Context, Div, Entity, FocusHandle, Focusable, Font, FontWeight, Hsla, KeyBinding,
    Render, ScrollHandle, SharedString, Stateful, Subscription, Task, WeakEntity, Window, WindowBackgroundAppearance,
    WindowBounds, WindowOptions, actions, div, prelude::*, px, relative, size,
};
use gpui_platform::application;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

actions!(kotoba, [Back]);

const COMPOSER_H: f32 = 72.0;

// ---------------------------------------------------------------------------
// Data
// ---------------------------------------------------------------------------

#[derive(Clone, Serialize, Deserialize, Default)]
struct Scenario {
    #[serde(default)]
    id: usize,
    #[serde(default)]
    title: String,
    #[serde(default)]
    title_native: String,
    #[serde(default)]
    title_ja: String,
    #[serde(default)]
    en: String,
    #[serde(default)]
    level: String,
    #[serde(default)]
    register: String,
    #[serde(default)]
    tutor_role: String,
    #[serde(default)]
    learner_role: String,
    #[serde(default)]
    goal: String,
}

impl Scenario {
    fn display_title(&self) -> String {
        if !self.title.is_empty() {
            self.title.clone()
        } else if !self.title_native.is_empty() {
            self.title_native.clone()
        } else if !self.title_ja.is_empty() {
            self.title_ja.clone()
        } else {
            self.en.clone()
        }
    }

    fn to_api(&self) -> Value {
        json!({
            "id": self.id,
            "title": self.display_title(),
            "title_native": self.title_native,
            "title_ja": self.title_ja,
            "en": self.en,
            "level": self.level,
            "register": self.register,
            "tutor_role": self.tutor_role,
            "learner_role": self.learner_role,
            "goal": self.goal,
        })
    }
}

#[derive(Clone, Serialize, Deserialize, Default)]
struct PackInfo {
    #[serde(default)]
    id: String,
    #[serde(default)]
    name: String,
    #[serde(default)]
    native_name: String,
    #[serde(default)]
    description: String,
    #[serde(default)]
    glyph: String,
}

#[derive(Clone, Serialize, Deserialize, Default)]
struct Phrase {
    #[serde(default)]
    text: String,
    #[serde(default)]
    reading: String,
    #[serde(default)]
    romanization: String,
}

#[derive(Clone, Serialize, Deserialize, Default)]
struct Correction {
    #[serde(default)]
    you_said: String,
    #[serde(default)]
    better: String,
    #[serde(default)]
    why: String,
}

#[derive(Clone, Serialize, Deserialize, Default)]
struct TeacherMsg {
    #[serde(default)]
    reply: String,
    #[serde(default)]
    translation: String,
    #[serde(default)]
    corrections: Vec<Correction>,
    #[serde(default)]
    tip: String,
    #[serde(default)]
    reading: String,
    #[serde(default)]
    romaji: String,
    #[serde(default)]
    assistant_json: String,
    #[serde(default)]
    audio_wav_b64: String,
    #[serde(default)]
    audio_ms: i64,
}

#[derive(Clone)]
enum ChatItem {
    User(String),
    UserVoice { text: String, report: Option<PronResult> },
    Teacher(TeacherMsg),
    Error(String),
}

#[derive(Clone, Serialize, Deserialize, Default)]
struct PronIssue {
    #[serde(rename = "type", default)]
    kind: String,
    #[serde(default)]
    severity: String,
    #[serde(default)]
    kana: String,
    #[serde(default)]
    romaji: String,
    #[serde(default)]
    hint: String,
    #[serde(default)]
    observed_ms: Option<i64>,
    #[serde(default)]
    expected_ms: Option<i64>,
}

#[derive(Clone, Serialize, Deserialize, Default)]
struct PronMora {
    #[serde(default)]
    kana: String,
    #[serde(default)]
    romaji: String,
    #[serde(default)]
    score: Option<i64>,
    #[serde(default)]
    kana_score: i64,
    #[serde(default)]
    flags: Vec<String>,
    #[serde(default)]
    issue: Option<String>,
}

#[derive(Clone, Serialize, Deserialize, Default)]
struct Fluency {
    #[serde(default)]
    duration_ms: i64,
    #[serde(default)]
    speech_ms: i64,
    #[serde(default)]
    mora_per_second: f64,
    #[serde(default)]
    pause_count: i64,
    #[serde(default)]
    longest_pause_ms: i64,
    #[serde(default)]
    base_mora_ms: i64,
}

#[derive(Clone, Serialize, Deserialize, Default)]
struct PronResult {
    #[serde(default)]
    score: Option<i64>,
    #[serde(default)]
    target: Option<String>,
    #[serde(default)]
    kana: String,
    #[serde(default)]
    heard: String,
    #[serde(default)]
    mora: Vec<PronMora>,
    #[serde(default)]
    issues: Vec<PronIssue>,
    #[serde(default)]
    fluency: Fluency,
    #[serde(default)]
    target_reading: String,
    #[serde(default)]
    target_romaji: String,
    #[serde(default)]
    coach_reply: String,
    #[serde(default)]
    coach_tip: String,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Mode {
    Chat,
    Speak,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Overlay {
    Scenarios,
    Settings,
}

#[derive(Clone, Serialize, Deserialize)]
struct Settings {
    #[serde(default = "default_server")]
    server_url: String,
    #[serde(default = "default_voice")]
    voice: String,
    #[serde(default = "default_true")]
    autoplay: bool,
    #[serde(default = "default_level")]
    level: String,
    #[serde(default = "default_pack")]
    pack: String,
}

fn default_server() -> String {
    std::env::var("KOTOBA_SERVER").unwrap_or_else(|_| "http://127.0.0.1:8765".to_owned())
}
fn default_voice() -> String {
    "jf_alpha".to_owned()
}
fn default_true() -> bool {
    true
}
fn default_level() -> String {
    "N5".to_owned()
}
fn default_pack() -> String {
    "ja".to_owned()
}

impl Default for Settings {
    fn default() -> Self {
        Self {
            server_url: default_server(),
            voice: default_voice(),
            autoplay: true,
            level: default_level(),
            pack: default_pack(),
        }
    }
}

fn settings_path() -> PathBuf {
    let base = std::env::var_os("XDG_CONFIG_HOME")
        .map(PathBuf::from)
        .or_else(|| std::env::var_os("HOME").map(|h| PathBuf::from(h).join(".config")))
        .unwrap_or_else(|| PathBuf::from("."));
    base.join("kotoba/settings.json")
}

fn load_settings() -> Settings {
    std::fs::read(settings_path())
        .ok()
        .and_then(|b| serde_json::from_slice(&b).ok())
        .unwrap_or_default()
}

fn save_settings(s: &Settings) {
    let path = settings_path();
    if let Some(parent) = path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    if let Ok(json) = serde_json::to_vec_pretty(s) {
        let _ = std::fs::write(path, json);
    }
}

const VOICES: [(&str, &str); 5] = [
    ("jf_alpha", "Alpha"),
    ("jm_kumo", "Kumo"),
    ("jf_nezumi", "Nezumi"),
    ("jf_tebukuro", "Tebukuro"),
    ("jf_gongitsune", "Gongitsune"),
];

const PHRASES: [(&str, &str, &str); 12] = [
    ("おばあさんはコーヒーを飲みます。", "おばあさんはこーひーをのみます。", "obāsan wa kōhī o nomimasu."),
    ("がっこうへ行きます。", "がっこうへいきます。", "gakkō e ikimasu."),
    ("ちょっと待ってください。", "ちょっとまってください。", "chotto matte kudasai."),
    ("ここは静かです。", "ここはしずかです。", "koko wa shizuka desu."),
    ("ありがとうございます。", "ありがとうございます。", "arigatō gozaimasu."),
    ("すみません、水をください。", "すみません、みずをください。", "sumimasen, mizu o kudasai."),
    ("日本語を勉強しています。", "にほんごをべんきょうしています。", "nihongo o benkyō shite imasu."),
    ("ゆっくり話してください。", "ゆっくりはなしてください。", "yukkuri hanashite kudasai."),
    ("一緒に帰りましょう。", "いっしょにかえりましょう。", "issho ni kaerimashō."),
    ("新幹線で大阪に行きます。", "しんかんせんでおおさかにいきます。", "shinkansen de Ōsaka ni ikimasu."),
    ("富士山は高いです。", "ふじさんはたかいです。", "Fujisan wa takai desu."),
    ("音楽を聞くのが好きです。", "おんがくをきくのがすきです。", "ongaku o kiku no ga suki desu."),
];

const WELCOME_PROMPTS: [&str; 4] = [
    "Explain は vs が simply.",
    "Correct my Japanese: 私はコーヒーが飲みたいです。",
    "Teach me how to order at an izakaya.",
    "How do I pronounce らりるれろ?",
];

// ---------------------------------------------------------------------------
// Model helpers
// ---------------------------------------------------------------------------

fn as_str(v: &Value, key: &str) -> String {
    v.get(key).and_then(|x| x.as_str()).unwrap_or("").to_owned()
}

fn pron_from_report(report: &Value) -> Option<PronResult> {
    if !report.is_object() {
        return None;
    }
    serde_json::from_value::<PronResult>(report.clone()).ok()
}

fn teacher_from_value(v: &Value) -> TeacherMsg {
    let mut msg: TeacherMsg = serde_json::from_value(v.clone()).unwrap_or_default();
    if msg.assistant_json.is_empty() {
        msg.assistant_json = compact_teacher_json(&msg);
    }
    msg
}

fn compact_teacher_json(m: &TeacherMsg) -> String {
    let corrections: Vec<Value> = m
        .corrections
        .iter()
        .map(|c| json!({"you_said": c.you_said, "better": c.better, "why": c.why}))
        .collect();
    json!({"reply": m.reply, "translation": m.translation, "corrections": corrections, "tip": m.tip}).to_string()
}

fn default_greeting() -> TeacherMsg {
    let mut msg = TeacherMsg {
        reply: "こんにちは！今日は何を話しましょうか。".into(),
        translation: "Hi! What would you like to talk about today?".into(),
        corrections: vec![],
        tip: "Type or tap the mic. I'll correct your Japanese as we chat, or pick a roleplay above.".into(),
        reading: "こんにちは！きょうはなにをはなしましょうか。".into(),
        romaji: "konnichiwa! kyō wa nani o hanashimashō ka.".into(),
        ..Default::default()
    };
    msg.assistant_json = compact_teacher_json(&msg);
    msg
}

fn fallback_phrases() -> Vec<Phrase> {
    PHRASES
        .iter()
        .map(|(t, r, ro)| Phrase { text: (*t).to_owned(), reading: (*r).to_owned(), romanization: (*ro).to_owned() })
        .collect()
}

fn fallback_voices() -> Vec<(String, String)> {
    VOICES.iter().map(|(id, name)| ((*id).to_owned(), (*name).to_owned())).collect()
}

fn mostly_japanese(text: &str) -> bool {
    let jp = text.chars().filter(|c| matches!(*c as u32, 0x3040..=0x30ff | 0x3400..=0x4dbf | 0x4e00..=0x9fff)).count();
    let latin = text.chars().filter(|c| c.is_ascii_alphabetic()).count();
    jp >= 2 && latin <= jp
}

fn display_issue_kind(kind: &str) -> String {
    match kind {
        "long_vowel" => "LONG VOWEL".into(),
        "sokuon" => "SMALL っ".into(),
        "r_sound" => "ら行".into(),
        "tsu" => "つ".into(),
        "fu" => "ふ".into(),
        "n_sound" => "ん".into(),
        "mora_timing" => "RHYTHM".into(),
        "yoon" => "SMALL KANA".into(),
        "quiet_or_unclear" => "VOLUME".into(),
        "pace_fast" => "PACE".into(),
        "pace_slow" => "PACE".into(),
        other => other.replace('_', " ").to_uppercase(),
    }
}

// ---------------------------------------------------------------------------
// App
// ---------------------------------------------------------------------------

pub struct Kotoba {
    look: Look,
    font: Font,
    focus_handle: FocusHandle,
    status_top: f32,
    viewport: (f32, f32),

    settings: Settings,
    packs: Vec<PackInfo>,
    pack_name: String,
    pack_glyph: String,
    pack_tagline: String,
    pack_placeholder: String,
    pack_free_hint: String,
    pack_speak_note: String,
    pack_level_prefix: String,
    pack_reading_label: String,
    pack_unit: String,
    pack_welcome: Vec<String>,
    pack_voices: Vec<(String, String)>,
    pack_levels: Vec<String>,
    pack_phrases: Vec<Phrase>,
    pack_greeting: TeacherMsg,
    scenarios: Vec<Scenario>,
    scenario: Option<Scenario>,
    scenario_level: String,
    mode: Mode,
    items: Vec<ChatItem>,
    pending: Option<&'static str>,
    input: Entity<TextInput>,
    settings_input: Entity<TextInput>,
    settings_error: Option<String>,

    overlay: Option<Overlay>,
    scroll: ScrollHandle,
    sheet_scroll: ScrollHandle,
    speak_scroll: ScrollHandle,

    recording: Option<audio::Recording>,
    record_mode: Option<Mode>,
    player: Option<Child>,

    pron_target: String,
    pron_reading: String,
    pron_romaji: String,
    pron_pending: bool,
    pron_result: Option<PronResult>,
    speak_error: Option<String>,
    speak_index: usize,
    tts_pending: bool,

    _settings: Task<()>,
    _subs: Vec<Subscription>,
}

impl Focusable for Kotoba {
    fn focus_handle(&self, _: &App) -> FocusHandle {
        self.focus_handle.clone()
    }
}

impl Kotoba {
    pub fn new(window: &mut Window, cx: &mut Context<Self>) -> Self {
        let look = Look::load();
        let font = gpui::font(look.font_family(&cx.text_system().all_font_names()));
        let (status_top, insets) = denial_look_gpui::under_status_bar(window, cx, |this: &mut Self| &mut this.status_top);
        let settings = load_settings();
        let (t, r, ro) = PHRASES[0];

        let input = cx.new(|cx| {
            let mut input = TextInput::new("Type in Japanese or English…", &look, 2, cx);
            input.set_text_size(16.0, cx);
            input
        });
        let settings_input = cx.new(|cx| {
            let mut field = TextInput::new("http://127.0.0.1:8765", &look, 1, cx);
            field.set_text(settings.server_url.clone(), cx);
            field
        });
        let submitted = cx.subscribe_in(&input, window, |this, _input, _: &Submitted, window, cx| {
            this.submit_composer(window, cx);
        });
        let mut subs: Vec<Subscription> = insets.into_iter().collect();
        subs.push(submitted);

        let mut view = Self {
            look,
            font,
            focus_handle: cx.focus_handle(),
            status_top,
            viewport: (540.0, 1100.0),
            scenario_level: settings.level.clone(),
            settings,
            packs: Vec::new(),
            pack_name: "Japanese".into(),
            pack_glyph: "こ".into(),
            pack_tagline: "Your local Japanese tutor. Chat, get corrected, and nail your pronunciation.".into(),
            pack_placeholder: "Type in Japanese or English…".into(),
            pack_free_hint: "Ask anything or just talk in Japanese".into(),
            pack_speak_note: "Kotoba listens with Whisper, checks each mora with a Japanese speech model, and measures っ and long vowels from the waveform.".into(),
            pack_level_prefix: "JLPT".into(),
            pack_reading_label: "Romaji".into(),
            pack_unit: "mora".into(),
            pack_welcome: WELCOME_PROMPTS.iter().map(|s| (*s).to_owned()).collect(),
            pack_voices: fallback_voices(),
            pack_levels: vec!["N5".into(), "N4".into(), "N3".into()],
            pack_phrases: fallback_phrases(),
            pack_greeting: default_greeting(),
            scenarios: Vec::new(),
            scenario: None,
            mode: Mode::Chat,
            items: Vec::new(),
            pending: None,
            input,
            settings_input,
            settings_error: None,
            overlay: None,
            scroll: ScrollHandle::new(),
            sheet_scroll: ScrollHandle::new(),
            speak_scroll: ScrollHandle::new(),
            recording: None,
            record_mode: None,
            player: None,
            pron_target: t.to_owned(),
            pron_reading: r.to_owned(),
            pron_romaji: ro.to_owned(),
            pron_pending: false,
            pron_result: None,
            speak_error: None,
            speak_index: 0,
            tts_pending: false,
            _settings: cx.spawn(async move |this, cx| Self::follow_settings(this, cx).await),
            _subs: subs,
        };
        view.refresh_packs(cx);
        view.refresh_scenarios(cx);
        let initial_pack = view.settings.pack.clone();
        view.load_pack_config(initial_pack, true, cx);
        window.focus(&view.focus_handle, cx);
        view
    }

    fn greeting(&self) -> TeacherMsg {
        if !self.pack_greeting.reply.is_empty() {
            let mut msg = self.pack_greeting.clone();
            if msg.assistant_json.is_empty() {
                msg.assistant_json = compact_teacher_json(&msg);
            }
            return msg;
        }
        default_greeting()
    }

    async fn follow_settings(this: WeakEntity<Self>, cx: &mut AsyncApp) {
        let mut watch = match SettingsWatch::new() {
            Ok(w) => w,
            Err(_) => return,
        };
        loop {
            if watch.changed().await.is_err() {
                return;
            }
            let look = cx.background_spawn(async { Look::load() }).await;
            if this
                .update(cx, |view, cx| {
                    view.font = gpui::font(look.font_family(&cx.text_system().all_font_names()));
                    view.look = look;
                    view.input.update(cx, |i, cx| i.restyle(&view.look, cx));
                    view.settings_input.update(cx, |i, cx| i.restyle(&view.look, cx));
                    cx.notify();
                })
                .is_err()
            {
                return;
            }
        }
    }

    fn ink(&self) -> Hsla {
        solid(self.look.palette.foreground)
    }
    fn secondary(&self) -> Hsla {
        solid(self.look.palette.secondary)
    }
    fn accent(&self) -> Hsla {
        solid(self.look.accent)
    }
    fn on_accent(&self) -> Hsla {
        solid(self.look.on_accent)
    }
    fn accent_text(&self) -> Hsla {
        solid(self.look.accent_text)
    }
    fn error_color(&self) -> Hsla {
        solid(self.look.palette.error)
    }
    fn good_color(&self) -> Hsla {
        match self.look.appearance {
            Appearance::Dark => solid(0x6FD08C),
            Appearance::Light => solid(0x1E7B45),
        }
    }
    fn warn_color(&self) -> Hsla {
        match self.look.appearance {
            Appearance::Dark => solid(0xF0B64A),
            Appearance::Light => solid(0xA56500),
        }
    }
    fn danger(&self) -> Hsla {
        solid(0xD2453B)
    }
    fn base_url(&self) -> String {
        self.settings.server_url.trim().trim_end_matches('/').to_owned()
    }

    /// Left offset of the centered app column on wide windows (0 on phones).
    fn col_x(&self) -> f32 {
        let w = self.viewport.0;
        ((w - w.min(720.0)) / 2.0).max(0.0)
    }

    // ------------------------------------------------------------ networking

    fn refresh_packs(&mut self, cx: &mut Context<Self>) {
        let url = format!("{}/api/packs", self.base_url());
        cx.spawn(async move |this, cx| {
            let result = cx.background_spawn(async move { api::get_json(&url, 8) }).await;
            if let Ok(v) = result {
                let list: Vec<PackInfo> = v
                    .get("packs")
                    .cloned()
                    .and_then(|x| serde_json::from_value(x).ok())
                    .unwrap_or_default();
                let _ = this.update(cx, |this, cx| {
                    if !list.is_empty() {
                        this.packs = list;
                    }
                    cx.notify();
                });
            }
        })
        .detach();
    }

    fn load_pack_config(&mut self, pack_id: String, reset_speak: bool, cx: &mut Context<Self>) {
        let base = self.base_url();
        let config_url = format!("{base}/api/config?pack={pack_id}");
        let phrases_url = format!("{base}/api/phrases?pack={pack_id}");
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move {
                    let cfg = api::get_json(&config_url, 8)?;
                    let phrases = api::get_json(&phrases_url, 8).unwrap_or(Value::Null);
                    Ok::<(Value, Value), String>((cfg, phrases))
                })
                .await;
            if let Ok((cfg, phrases)) = result {
                let _ = this.update(cx, |this, cx| {
                    this.apply_pack_config(&pack_id, &cfg, &phrases, reset_speak, cx);
                    cx.notify();
                });
            }
        })
        .detach();
    }

    fn apply_pack_config(&mut self, pack_id: &str, cfg: &Value, phrases_resp: &Value, reset_speak: bool, cx: &mut Context<Self>) {
        let pack = cfg.get("pack").cloned().unwrap_or(Value::Null);
        let ui = cfg.get("ui").cloned().unwrap_or(Value::Null);
        let pack_code = {
            let s = as_str(&pack, "id");
            if s.is_empty() { pack_id.to_owned() } else { s }
        };
        self.settings.pack = pack_code.clone();

        self.pack_name = as_str(&pack, "name");
        self.pack_glyph = as_str(&pack, "glyph");
        if self.pack_glyph.is_empty() {
            self.pack_glyph = as_str(&ui, "glyph");
        }
        if self.pack_glyph.is_empty() {
            self.pack_glyph = "こ".into();
        }
        self.pack_tagline = as_str(&ui, "tagline");
        self.pack_placeholder = as_str(&ui, "input_placeholder");
        self.pack_free_hint = as_str(&ui, "free_chat_hint");
        self.pack_speak_note = as_str(&ui, "speak_note");
        self.pack_level_prefix = as_str(cfg, "level_prefix");

        let reading_label = cfg.get("reading").map(|r| as_str(r, "label")).unwrap_or_default();
        if !reading_label.is_empty() {
            self.pack_reading_label = reading_label;
        }
        let unit = cfg
            .get("pronunciation")
            .map(|p| as_str(p, "unit"))
            .unwrap_or_default();
        if !unit.is_empty() {
            self.pack_unit = unit;
        }

        let voices: Vec<(String, String)> = cfg
            .get("voice_options")
            .and_then(|v| v.as_array())
            .map(|arr| {
                arr.iter()
                    .filter_map(|v| {
                        let id = as_str(v, "id");
                        if id.is_empty() {
                            None
                        } else {
                            let name = as_str(v, "name");
                            Some((id, if name.is_empty() { String::new() } else { name }))
                        }
                    })
                    .collect()
            })
            .unwrap_or_default();
        if !voices.is_empty() {
            self.pack_voices = voices;
        }
        if !self.pack_voices.iter().any(|(id, _)| id == &self.settings.voice) {
            let default_voice = {
                let v = as_str(cfg, "default_voice");
                if v.is_empty() { self.pack_voices.first().map(|(id, _)| id.clone()).unwrap_or_default() } else { v }
            };
            self.settings.voice = default_voice;
        }

        let levels: Vec<String> = cfg
            .get("levels")
            .and_then(|v| v.as_array())
            .map(|arr| arr.iter().filter_map(|x| x.as_str().map(str::to_owned)).collect())
            .unwrap_or_default();
        if !levels.is_empty() {
            self.pack_levels = levels;
        }
        if !self.pack_levels.iter().any(|l| l == &self.settings.level) {
            let default_level = {
                let l = as_str(cfg, "default_level");
                if l.is_empty() { self.pack_levels.first().cloned().unwrap_or_else(default_level) } else { l }
            };
            self.settings.level = default_level;
        }
        if !self.pack_levels.iter().any(|l| l == &self.scenario_level) && self.scenario_level != "All" {
            self.scenario_level = self.settings.level.clone();
        }

        let welcome: Vec<String> = ui
            .get("welcome_prompts")
            .and_then(|v| v.as_array())
            .map(|arr| arr.iter().filter_map(|x| x.as_str().map(str::to_owned)).collect())
            .unwrap_or_default();
        if !welcome.is_empty() {
            self.pack_welcome = welcome;
        }
        if let Some(greeting) = ui.get("greeting").filter(|g| g.is_object()) {
            if let Ok(mut msg) = serde_json::from_value::<TeacherMsg>(greeting.clone()) {
                if !msg.reply.is_empty() {
                    if msg.assistant_json.is_empty() {
                        msg.assistant_json = compact_teacher_json(&msg);
                    }
                    self.pack_greeting = msg;
                }
            }
        }

        let phrases: Vec<Phrase> = phrases_resp
            .get("phrases")
            .cloned()
            .and_then(|x| serde_json::from_value(x).ok())
            .unwrap_or_default();
        let phrases: Vec<Phrase> = phrases.into_iter().filter(|p| !p.text.is_empty()).collect();
        if !phrases.is_empty() {
            self.pack_phrases = phrases;
        }
        if reset_speak || self.pron_target.is_empty() {
            self.speak_index = 0;
            if let Some(p) = self.pack_phrases.first() {
                self.pron_target = p.text.clone();
                self.pron_reading = p.reading.clone();
                self.pron_romaji = p.romanization.clone();
            }
            self.pron_result = None;
            self.speak_error = None;
        }
        if !self.pack_placeholder.is_empty() {
            let placeholder = self.pack_placeholder.clone();
            self.input.update(cx, |input, cx| input.set_placeholder(placeholder, cx));
        }
        save_settings(&self.settings);
        self.refresh_scenarios(cx);
    }

    fn refresh_scenarios(&mut self, cx: &mut Context<Self>) {
        let url = format!("{}/api/scenarios?pack={}", self.base_url(), self.settings.pack);
        cx.spawn(async move |this, cx| {
            let result = cx.background_spawn(async move { api::get_json(&url, 8) }).await;
            if let Ok(v) = result {
                let list: Vec<Scenario> = v
                    .get("scenarios")
                    .cloned()
                    .and_then(|x| serde_json::from_value(x).ok())
                    .unwrap_or_default();
                let _ = this.update(cx, |this, cx| {
                    this.scenarios = list;
                    cx.notify();
                });
            }
        })
        .detach();
    }

    fn select_pack(&mut self, pack_id: String, cx: &mut Context<Self>) {
        if self.recording.is_some() {
            return;
        }
        if pack_id == self.settings.pack {
            return;
        }
        self.settings.pack = pack_id.clone();
        self.scenario = None;
        self.items.clear();
        self.pending = None;
        self.pron_result = None;
        self.speak_error = None;
        self.scenarios.clear();
        save_settings(&self.settings);
        self.load_pack_config(pack_id, true, cx);
        cx.notify();
    }

    fn history_payload(&self, extra_user: Option<&str>) -> Vec<Value> {
        let mut msgs: Vec<Value> = Vec::new();
        for item in &self.items {
            match item {
                ChatItem::User(text) => msgs.push(json!({"role": "user", "content": text})),
                ChatItem::UserVoice { text, .. } => msgs.push(json!({"role": "user", "content": text})),
                ChatItem::Teacher(msg) => {
                    let content = if msg.assistant_json.is_empty() {
                        compact_teacher_json(msg)
                    } else {
                        msg.assistant_json.clone()
                    };
                    msgs.push(json!({"role": "assistant", "content": content}));
                }
                ChatItem::Error(_) => {}
            }
        }
        if let Some(text) = extra_user {
            msgs.push(json!({"role": "user", "content": text}));
        }
        if msgs.len() > 16 {
            msgs = msgs.split_off(msgs.len() - 16);
        }
        msgs
    }

    fn chat_payload(&self, extra_user: Option<&str>) -> Value {
        json!({
            "pack": self.settings.pack,
            "messages": self.history_payload(extra_user),
            "scenario": self.scenario.as_ref().map(|s| s.to_api()),
            "speak": self.settings.autoplay,
            "voice": self.settings.voice,
            "level": self.settings.level,
            "temperature": 0.55,
        })
    }

    fn spawn_chat(&mut self, payload: Value, pending_label: &'static str, cx: &mut Context<Self>) {
        self.pending = Some(pending_label);
        self.scroll.scroll_to_bottom();
        cx.notify();
        let url = format!("{}/api/chat", self.base_url());
        let autoplay = self.settings.autoplay;
        cx.spawn(async move |this, cx| {
            let result = cx.background_spawn(async move { api::post_json(&url, &payload, 180) }).await;
            let _ = this.update(cx, |this, cx| {
                this.pending = None;
                match result {
                    Ok(v) => {
                        let msg = teacher_from_value(&v);
                        if autoplay && !msg.audio_wav_b64.is_empty() {
                            if let Err(e) = this.play_b64(&msg.audio_wav_b64) {
                                this.items.push(ChatItem::Error(e));
                            }
                        }
                        this.items.push(ChatItem::Teacher(msg));
                    }
                    Err(e) => this.items.push(ChatItem::Error(e)),
                }
                this.scroll.scroll_to_bottom();
                cx.notify();
            });
        })
        .detach();
    }

    fn send_text(&mut self, text: String, cx: &mut Context<Self>) {
        if text.trim().is_empty() || self.pending.is_some() || self.recording.is_some() {
            return;
        }
        self.mode = Mode::Chat;
        self.items.push(ChatItem::User(text.trim().to_owned()));
        let payload = self.chat_payload(None);
        self.spawn_chat(payload, "Kotoba is thinking…", cx);
    }

    fn submit_composer(&mut self, _window: &mut Window, cx: &mut Context<Self>) {
        if self.mode != Mode::Chat || self.pending.is_some() || self.recording.is_some() {
            return;
        }
        let text = self.input.read(cx).text().trim().to_owned();
        if text.is_empty() {
            return;
        }
        self.input.update(cx, |input, cx| input.clear(cx));
        self.send_text(text, cx);
    }

    fn choose_scenario(&mut self, scenario: Scenario, window: &mut Window, cx: &mut Context<Self>) {
        if self.pending.is_some() || self.recording.is_some() {
            return;
        }
        self.overlay = None;
        self.scenario = Some(scenario);
        self.mode = Mode::Chat;
        self.items.clear();
        self.pron_result = None;
        self.speak_error = None;
        window.focus(&self.focus_handle, cx);
        let payload = self.chat_payload(Some("Let's start the roleplay now. Greet me in character with one short question."));
        self.spawn_chat(payload, "Setting the scene…", cx);
    }

    fn start_free_chat(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        if self.pending.is_some() || self.recording.is_some() {
            return;
        }
        self.overlay = None;
        self.scenario = None;
        self.mode = Mode::Chat;
        self.items = vec![ChatItem::Teacher(self.greeting())];
        self.pron_result = None;
        self.speak_error = None;
        self.scroll.scroll_to_bottom();
        window.focus(&self.focus_handle, cx);
        cx.notify();
    }

    // ------------------------------------------------------------ recording

    fn toggle_recording(&mut self, mode: Mode, cx: &mut Context<Self>) {
        if self.recording.is_some() {
            self.stop_recording(cx);
            return;
        }
        if self.pending.is_some() || self.pron_pending {
            return;
        }
        if mode == Mode::Speak {
            self.speak_error = None;
            self.pron_result = None;
        }
        match audio::Recording::start() {
            Ok(rec) => {
                self.recording = Some(rec);
                self.record_mode = Some(mode);
                if let Some(mut old) = self.player.take() {
                    let _ = old.kill();
                    let _ = old.wait();
                }
                cx.notify();
            }
            Err(e) => {
                if mode == Mode::Speak {
                    self.speak_error = Some(e);
                } else {
                    self.items.push(ChatItem::Error(e));
                    self.scroll.scroll_to_bottom();
                }
                cx.notify();
            }
        }
    }

    fn cancel_recording(&mut self) {
        if let Some(rec) = self.recording.take() {
            drop(rec);
        }
        self.record_mode = None;
    }

    fn stop_recording(&mut self, cx: &mut Context<Self>) {
        let Some(rec) = self.recording.take() else {
            return;
        };
        let mode = self.record_mode.take().unwrap_or(Mode::Chat);
        match rec.stop() {
            Err(e) => {
                if mode == Mode::Speak {
                    self.speak_error = Some(e);
                } else {
                    self.items.push(ChatItem::Error(e));
                    self.scroll.scroll_to_bottom();
                }
                cx.notify();
            }
            Ok(bytes) => {
                let b64 = api::encode_b64(&bytes);
                if mode == Mode::Speak {
                    self.send_pronounce(b64, cx);
                } else {
                    self.send_voice_chat(b64, cx);
                }
            }
        }
    }

    fn send_voice_chat(&mut self, audio_b64: String, cx: &mut Context<Self>) {
        self.pending = Some("Listening and thinking…");
        self.scroll.scroll_to_bottom();
        cx.notify();
        let url = format!("{}/api/speech/chat", self.base_url());
        let payload = json!({
            "pack": self.settings.pack,
            "audio_b64": audio_b64,
            "messages": self.history_payload(None),
            "scenario": self.scenario.as_ref().map(|s| s.to_api()),
            "speak": self.settings.autoplay,
            "voice": self.settings.voice,
            "level": self.settings.level,
        });
        let autoplay = self.settings.autoplay;
        cx.spawn(async move |this, cx| {
            let result = cx.background_spawn(async move { api::post_json(&url, &payload, 180) }).await;
            let _ = this.update(cx, |this, cx| {
                this.pending = None;
                match result {
                    Ok(v) => {
                        let ok = v.get("ok").and_then(|x| x.as_bool()).unwrap_or(false);
                        if !ok {
                            let message = as_str(&v, "message");
                            this.items.push(ChatItem::Error(if message.is_empty() {
                                "I didn't catch that. Tap the mic and try again.".into()
                            } else {
                                message
                            }));
                        } else {
                            let transcript = as_str(&v, "transcript");
                            let report = v
                                .get("pronunciation")
                                .and_then(pron_from_report)
                                .filter(|r| !r.issues.is_empty());
                            this.items.push(ChatItem::UserVoice { text: transcript, report });
                            if let Some(t) = v.get("teacher") {
                                let msg = teacher_from_value(t);
                                if autoplay && !msg.audio_wav_b64.is_empty() {
                                    if let Err(e) = this.play_b64(&msg.audio_wav_b64) {
                                        this.items.push(ChatItem::Error(e));
                                    }
                                }
                                this.items.push(ChatItem::Teacher(msg));
                            }
                        }
                    }
                    Err(e) => this.items.push(ChatItem::Error(e)),
                }
                this.scroll.scroll_to_bottom();
                cx.notify();
            });
        })
        .detach();
    }

    // --------------------------------------------------------- pronunciation

    fn send_pronounce(&mut self, audio_b64: String, cx: &mut Context<Self>) {
        let target = self.pron_target.clone();
        if target.trim().is_empty() {
            return;
        }
        self.pron_pending = true;
        self.pron_result = None;
        self.speak_error = None;
        cx.notify();
        let url = format!("{}/api/pronounce", self.base_url());
        let voice = self.settings.voice.clone();
        let pack = self.settings.pack.clone();
        let payload = json!({"pack": pack, "audio_b64": audio_b64, "target": target, "voice": voice});
        cx.spawn(async move |this, cx| {
            let result = cx.background_spawn(async move { api::post_json(&url, &payload, 180) }).await;
            let _ = this.update(cx, |this, cx| {
                this.pron_pending = false;
                match result {
                    Ok(v) => {
                        let report = v.get("pronunciation").and_then(pron_from_report);
                        match report {
                            Some(mut report) => {
                                report.target_reading = as_str(&v, "target_reading");
                                report.target_romaji = as_str(&v, "target_romaji");
                                if let Some(t) = v.get("teacher") {
                                    report.coach_reply = as_str(t, "reply");
                                    report.coach_tip = as_str(t, "tip");
                                }
                                this.pron_result = Some(report);
                            }
                            None => {
                                this.speak_error = Some("The pronunciation analyzer returned an unexpected response.".into());
                            }
                        }
                    }
                    Err(e) => this.speak_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    fn next_phrase(&mut self, cx: &mut Context<Self>) {
        if self.recording.is_some() || self.pron_pending {
            return;
        }
        if self.pack_phrases.is_empty() {
            self.pack_phrases = fallback_phrases();
        }
        self.speak_index = (self.speak_index + 1) % self.pack_phrases.len();
        let p = &self.pack_phrases[self.speak_index];
        self.pron_target = p.text.clone();
        self.pron_reading = p.reading.clone();
        self.pron_romaji = p.romanization.clone();
        self.pron_result = None;
        self.speak_error = None;
        cx.notify();
    }

    fn play_b64(&mut self, b64: &str) -> Result<(), String> {
        let child = audio::play_b64(b64, self.player.take())?;
        self.player = Some(child);
        Ok(())
    }

    fn play_tts_phrase(&mut self, cx: &mut Context<Self>) {
        if self.tts_pending {
            return;
        }
        let text = self.pron_target.clone();
        if text.trim().is_empty() {
            return;
        }
        self.tts_pending = true;
        cx.notify();
        let url = format!("{}/api/tts", self.base_url());
        let voice = self.settings.voice.clone();
        let pack = self.settings.pack.clone();
        let payload = json!({"pack": pack, "text": text, "voice": voice, "speed": 0.85});
        cx.spawn(async move |this, cx| {
            let result = cx.background_spawn(async move { api::post_bytes(&url, &payload, 90) }).await;
            let _ = this.update(cx, |this, cx| {
                this.tts_pending = false;
                match result {
                    Ok(bytes) => {
                        if let Err(e) = audio::play_wav(bytes, this.player.take()).map(|c| this.player = Some(c)) {
                            this.speak_error = Some(e);
                        }
                    }
                    Err(e) => this.speak_error = Some(format!("Could not play the example: {e}")),
                }
                cx.notify();
            });
        })
        .detach();
    }

    fn open_speak(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        if self.recording.is_some() {
            return;
        }
        self.mode = Mode::Speak;
        if self.pron_target.is_empty() {
            if self.pack_phrases.is_empty() {
                self.pack_phrases = fallback_phrases();
            }
            if let Some(p) = self.pack_phrases.get(self.speak_index).or_else(|| self.pack_phrases.first()) {
                self.pron_target = p.text.clone();
                self.pron_reading = p.reading.clone();
                self.pron_romaji = p.romanization.clone();
            }
        }
        self.overlay = None;
        self.speak_error = None;
        window.focus(&self.focus_handle, cx);
        cx.notify();
    }

    fn practice_from_chat(&mut self, text: String, reading: String, romaji: String, window: &mut Window, cx: &mut Context<Self>) {
        if self.recording.is_some() || self.pending.is_some() {
            return;
        }
        self.pron_target = text;
        self.pron_reading = reading;
        self.pron_romaji = romaji;
        self.pron_result = None;
        self.speak_error = None;
        self.overlay = None;
        self.mode = Mode::Speak;
        window.focus(&self.focus_handle, cx);
        cx.notify();
    }

    fn use_voice_report_for_drill(&mut self, text: String, report: PronResult, window: &mut Window, cx: &mut Context<Self>) {
        if self.recording.is_some() {
            return;
        }
        self.pron_reading = report.kana.clone();
        self.pron_romaji = String::new();
        self.pron_target = text;
        self.pron_result = Some(report);
        self.speak_error = None;
        self.mode = Mode::Speak;
        self.overlay = None;
        window.focus(&self.focus_handle, cx);
        cx.notify();
    }

    // -------------------------------------------------------------- settings

    fn open_settings(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        self.cancel_recording();
        self.overlay = Some(Overlay::Settings);
        self.settings_error = None;
        let url = self.settings.server_url.clone();
        self.settings_input.update(cx, |field, cx| field.set_text(url, cx));
        let handle = self.settings_input.read(cx).focus_handle(cx);
        window.focus(&handle, cx);
        cx.notify();
    }

    fn save_server_url(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        let raw = self.settings_input.read(cx).text().trim().trim_end_matches('/').to_owned();
        if !(raw.starts_with("http://") || raw.starts_with("https://")) || raw.len() < 10 {
            self.settings_error = Some("Use a full address like http://192.168.6.124:8765".into());
            cx.notify();
            return;
        }
        self.settings.server_url = raw;
        save_settings(&self.settings);
        self.settings_error = None;
        self.overlay = None;
        self.refresh_packs(cx);
        let pack_id = self.settings.pack.clone();
        self.load_pack_config(pack_id, false, cx);
        self.refresh_scenarios(cx);
        window.focus(&self.focus_handle, cx);
        cx.notify();
    }

    fn level_cycle(&mut self, cx: &mut Context<Self>) {
        if self.recording.is_some() {
            return;
        }
        if self.pack_levels.is_empty() {
            self.pack_levels = vec!["N5".into(), "N4".into(), "N3".into()];
        }
        let pos = self
            .pack_levels
            .iter()
            .position(|l| l == &self.settings.level)
            .map(|i| (i + 1) % self.pack_levels.len())
            .unwrap_or(0);
        self.settings.level = self.pack_levels[pos].clone();
        self.scenario_level = self.settings.level.clone();
        save_settings(&self.settings);
        cx.notify();
    }

    fn close_overlay(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        self.overlay = None;
        window.focus(&self.focus_handle, cx);
        cx.notify();
    }

    // ------------------------------------------------------------- UI pieces

    /// A small pill button. `active` paints it in the accent color.
    fn pill_button<F>(
        &self,
        id: impl Into<SharedString>,
        label: impl Into<SharedString>,
        active: bool,
        cx: &mut Context<Self>,
        f: F,
    ) -> Stateful<Div>
    where
        F: Fn(&mut Self, &mut Window, &mut Context<Self>) + 'static,
    {
        let label = label.into();
        let id: SharedString = id.into();
        let (bg, fg) = if active {
            (self.accent(), self.on_accent())
        } else {
            (control_fill(&self.look), self.ink())
        };
        div()
            .id(id)
            .h(px(34.))
            .px(px(12.))
            .flex_none()
            .rounded_full()
            .flex()
            .items_center()
            .justify_center()
            .gap(px(5.))
            .bg(bg)
            .text_size(px(13.))
            .font_weight(FontWeight::MEDIUM)
            .text_color(fg)
            .cursor_pointer()
            .on_click(cx.listener(move |this, _: &gpui::ClickEvent, window, cx| f(this, window, cx)))
            .child(label)
    }

    fn icon_button<F>(
        &self,
        id: &'static str,
        glyph: Icon,
        size: f32,
        icon_size: f32,
        bg: Hsla,
        fg: Hsla,
        cx: &mut Context<Self>,
        f: F,
    ) -> Stateful<Div>
    where
        F: Fn(&mut Self, &mut Window, &mut Context<Self>) + 'static,
    {
        div()
            .id(id)
            .size(px(size))
            .flex_none()
            .rounded_full()
            .flex()
            .items_center()
            .justify_center()
            .bg(bg)
            .cursor_pointer()
            .on_click(cx.listener(move |this, _: &gpui::ClickEvent, window, cx| f(this, window, cx)))
            .child(icon(glyph, px(icon_size), fg))
    }

    fn top_bar(&self, cx: &mut Context<Self>) -> Div {
        let subtitle = match self.mode {
            Mode::Speak => "Pronunciation drill · read it aloud".to_owned(),
            Mode::Chat => match &self.scenario {
                Some(sc) => format!("{} · {} · {}", sc.en, sc.level, sc.register),
                None => {
                    if self.pack_level_prefix.is_empty() {
                        format!("Free chat · {}", self.settings.level)
                    } else {
                        format!("Free chat · {} {}", self.pack_level_prefix, self.settings.level)
                    }
                }
            },
        };
        glass_group(&self.look)
            .absolute()
            .top(px(self.status_top + INSET))
            .left(px(self.col_x() + INSET))
            .right(px(self.col_x() + INSET))
            .h(px(GROUP_HEIGHT))
            .px(px(8.))
            .flex()
            .items_center()
            .gap(px(10.))
            .child(
                div()
                    .size(px(38.))
                    .flex_none()
                    .rounded_full()
                    .bg(self.accent())
                    .flex()
                    .items_center()
                    .justify_center()
                    .text_size(px(19.))
                    .font_weight(FontWeight::SEMIBOLD)
                    .text_color(self.on_accent())
                    .child(self.pack_glyph.clone()),
            )
            .child(
                div()
                    .flex_1()
                    .min_w(px(0.))
                    .flex()
                    .flex_col()
                    .gap(px(1.))
                    .child(
                        div()
                            .flex()
                            .items_baseline()
                            .gap(px(7.))
                            .child(div().text_size(px(17.)).font_weight(FontWeight::SEMIBOLD).child("Kotoba"))
                            .child(div().text_size(px(12.)).text_color(self.secondary()).child("ことば")),
                    )
                    .child(div().text_size(px(11.5)).text_color(self.secondary()).truncate().child(subtitle)),
            )
            .child(self.icon_button(
                "kotoba-settings",
                Icon::Settings,
                40.0,
                20.0,
                control_fill(&self.look),
                self.ink(),
                cx,
                |this, window, cx| this.open_settings(window, cx),
            ))
    }

    fn chip_strip(&self, cx: &mut Context<Self>) -> Div {
        let scenario_label = match &self.scenario {
            Some(sc) => sc.display_title(),
            None => format!("Free chat · {}", self.pack_name),
        };
        let scenario_pill = {
            let fill = if self.scenario.is_some() { self.accent_text() } else { self.secondary() };
            div()
                .id("kotoba-scenario")
                .flex_1()
                .min_w(px(0.))
                .h(px(34.))
                .flex()
                .items_center()
                .justify_center()
                .gap(px(6.))
                .px(px(10.))
                .rounded_full()
                .bg(control_fill(&self.look))
                .cursor_pointer()
                .on_click(cx.listener(|this, _: &gpui::ClickEvent, window, cx| {
                    if this.recording.is_some() {
                        return;
                    }
                    this.cancel_recording();
                    this.overlay = Some(Overlay::Scenarios);
                    window.focus(&this.focus_handle, cx);
                    cx.notify();
                }))
                .child(icon(Icon::Message, px(15.), fill))
                .child(
                    div()
                        .min_w(px(0.))
                        .truncate()
                        .text_size(px(13.))
                        .font_weight(FontWeight::MEDIUM)
                        .text_color(self.ink())
                        .child(scenario_label),
                )
        };
        let tab_chat = self.pill_button("kotoba-tab-chat", "Chat", self.mode == Mode::Chat, cx, |this, window, cx| {
            if this.recording.is_some() {
                return;
            }
            this.mode = Mode::Chat;
            this.overlay = None;
            window.focus(&this.focus_handle, cx);
            cx.notify();
        });
        let tab_speak = self.pill_button("kotoba-tab-speak", "Speak", self.mode == Mode::Speak, cx, |this, window, cx| {
            this.open_speak(window, cx);
        });
        glass_group(&self.look)
            .absolute()
            .top(px(self.status_top + INSET + GROUP_HEIGHT + ISLAND_GAP))
            .left(px(self.col_x() + INSET))
            .right(px(self.col_x() + INSET))
            .h(px(44.))
            .p(px(5.))
            .flex()
            .items_center()
            .gap(px(5.))
            .child(scenario_pill)
            .child(div().flex_none().flex().items_center().gap(px(4.)).child(tab_chat).child(tab_speak))
            .child(self.pill_button(
                "kotoba-level",
                self.settings.level.clone(),
                false,
                cx,
                |this, _window, cx| this.level_cycle(cx),
            ))
    }

    fn message_teacher(&self, msg: &TeacherMsg, max_w: f32, cx: &mut Context<Self>) -> Div {
        let mut card = island(&self.look).max_w(px(max_w)).p(px(14.)).flex().flex_col().gap(px(7.));
        card = card.child(
            div()
                .flex()
                .items_center()
                .gap(px(6.))
                .child(
                    div()
                        .size(px(20.))
                        .rounded_full()
                        .bg(self.accent())
                        .flex()
                        .items_center()
                        .justify_center()
                        .text_size(px(11.))
                        .font_weight(FontWeight::SEMIBOLD)
                        .text_color(self.on_accent())
                        .child(self.pack_glyph.clone()),
                )
                .child(div().text_size(px(11.5)).text_color(self.secondary()).child("Kotoba")),
        );
        let reply_is_jp = mostly_japanese(&msg.reply);
        let reply_is_target = reply_is_jp || (self.settings.pack != "ja" && !msg.translation.is_empty());
        if !msg.reply.is_empty() {
            card = card.child(
                div()
                    .text_size(px(if reply_is_target { 19.0 } else { 15.5 }))
                    .font_weight(if reply_is_target { FontWeight::SEMIBOLD } else { FontWeight::NORMAL })
                    .line_height(relative(1.45))
                    .text_color(self.ink())
                    .child(msg.reply.clone()),
            );
        }
        if !msg.reading.is_empty() && reply_is_target {
            card = card.child(div().text_size(px(13.)).line_height(relative(1.4)).text_color(self.secondary()).child(msg.reading.clone()));
        }
        if !msg.translation.is_empty() {
            card = card.child(
                div()
                    .text_size(px(14.))
                    .line_height(relative(1.4))
                    .text_color(self.secondary())
                    .child(msg.translation.clone()),
            );
        }
        for c in &msg.corrections {
            card = card.child(
                div()
                    .flex()
                    .flex_col()
                    .gap(px(3.))
                    .p(px(10.))
                    .rounded(px(12.))
                    .bg(color(self.look.palette.foreground, 0.06))
                    .child(
                        div()
                            .text_size(px(13.))
                            .line_height(relative(1.35))
                            .text_color(self.error_color())
                            .child(format!("✗ {}", c.you_said)),
                    )
                    .child(
                        div()
                            .text_size(px(14.))
                            .font_weight(FontWeight::MEDIUM)
                            .line_height(relative(1.35))
                            .text_color(self.good_color())
                            .child(format!("✓ {}", c.better)),
                    )
                    .child(
                        div()
                            .text_size(px(13.))
                            .line_height(relative(1.4))
                            .text_color(self.secondary())
                            .child(c.why.clone()),
                    ),
            );
        }
        if !msg.tip.is_empty() {
            card = card.child(
                div()
                    .flex()
                    .items_start()
                    .gap(px(7.))
                    .child(
                        div()
                            .flex_none()
                            .mt(px(1.))
                            .px(px(6.))
                            .py(px(2.))
                            .rounded(px(6.))
                            .bg(color(self.look.accent, 0.18))
                            .text_size(px(10.))
                            .font_weight(FontWeight::BOLD)
                            .text_color(self.accent_text())
                            .child("TIP"),
                    )
                    .child(
                        div()
                            .flex_1()
                            .min_w(px(0.))
                            .text_size(px(13.))
                            .line_height(relative(1.4))
                            .text_color(self.secondary())
                            .child(msg.tip.clone()),
                    ),
            );
        }
        let audio = msg.audio_wav_b64.clone();
        let has_audio = !audio.is_empty();
        let can_practice = reply_is_target
            && msg.reply.chars().count() <= if self.settings.pack == "ja" { 80 } else { 140 };
        let reply = msg.reply.clone();
        let reading = msg.reading.clone();
        let romaji = msg.romaji.clone();
        let mut actions = div().flex().items_center().gap(px(6.)).pt(px(2.)).flex_wrap();
        if !audio.is_empty() {
            actions = actions.child(
                div()
                    .id("kotoba-replay")
                    .h(px(32.))
                    .px(px(10.))
                    .rounded_full()
                    .flex()
                    .items_center()
                    .gap(px(5.))
                    .bg(control_fill(&self.look))
                    .text_size(px(12.5))
                    .font_weight(FontWeight::MEDIUM)
                    .text_color(self.accent_text())
                    .cursor_pointer()
                    .on_click(cx.listener(move |this, _: &gpui::ClickEvent, _window, cx| {
                        if let Err(e) = this.play_b64(&audio) {
                            this.items.push(ChatItem::Error(e));
                        }
                        cx.notify();
                    }))
                    .child(icon(Icon::Speaker, px(15.), self.accent_text()))
                    .child("Hear it"),
            );
        }
        if can_practice {
            actions = actions.child(
                div()
                    .id("kotoba-practice")
                    .h(px(32.))
                    .px(px(10.))
                    .rounded_full()
                    .flex()
                    .items_center()
                    .gap(px(5.))
                    .bg(control_fill(&self.look))
                    .text_size(px(12.5))
                    .font_weight(FontWeight::MEDIUM)
                    .text_color(self.accent_text())
                    .cursor_pointer()
                    .on_click(cx.listener(move |this, _: &gpui::ClickEvent, window, cx| {
                        this.practice_from_chat(reply.clone(), reading.clone(), romaji.clone(), window, cx);
                    }))
                    .child(icon(Icon::Mic, px(15.), self.accent_text()))
                    .child("Practice speaking"),
            );
        }
        if has_audio || can_practice {
            card = card.child(actions);
        }
        div().w_full().flex().justify_start().child(card)
    }

    fn user_bubble(&self, text: &str, max_w: f32) -> Div {
        div()
            .max_w(px(max_w))
            .px(px(14.))
            .py(px(10.))
            .rounded(px(18.))
            .bg(self.accent())
            .text_size(px(16.))
            .line_height(relative(1.4))
            .text_color(self.on_accent())
            .child(text.to_owned())
    }

    fn message_user(&self, text: &str, max_w: f32) -> Div {
        div().w_full().flex().justify_end().child(self.user_bubble(text, max_w))
    }

    fn sound_check(&self, text: String, report: &PronResult, max_w: f32, cx: &mut Context<Self>) -> Div {
        let score = report.score.unwrap_or(0);
        let (score_color, _) = self.score_band(score);
        let mut card = island(&self.look).max_w(px(max_w)).p(px(11.)).flex().flex_col().gap(px(6.));
        card = card.child(
            div()
                .flex()
                .items_center()
                .gap(px(8.))
                .child(icon(Icon::Speaker, px(14.), self.accent_text()))
                .child(div().text_size(px(12.)).font_weight(FontWeight::SEMIBOLD).text_color(self.secondary()).child("SOUND CHECK"))
                .child(
                    div()
                        .px(px(7.))
                        .py(px(1.))
                        .rounded_full()
                        .bg(score_color.opacity(0.16))
                        .text_size(px(12.))
                        .font_weight(FontWeight::BOLD)
                        .text_color(score_color)
                        .child(format!("{score}")),
                ),
        );
        for issue in report.issues.iter().take(2) {
            card = card.child(
                div()
                    .flex()
                    .flex_col()
                    .gap(px(1.))
                    .child(
                        div()
                            .flex()
                            .items_center()
                            .gap(px(6.))
                            .child(
                                div()
                                    .text_size(px(15.))
                                    .font_weight(FontWeight::SEMIBOLD)
                                    .child(if issue.kana.is_empty() { display_issue_kind(&issue.kind) } else { issue.kana.clone() }),
                            )
                            .child(
                                div()
                                    .text_size(px(10.5))
                                    .font_weight(FontWeight::BOLD)
                                    .text_color(if issue.severity == "high" { self.error_color() } else { self.warn_color() })
                                    .child(display_issue_kind(&issue.kind)),
                            ),
                    )
                    .child(div().text_size(px(12.5)).line_height(relative(1.35)).text_color(self.secondary()).child(issue.hint.clone())),
            );
        }
        let report_clone = report.clone();
        card.child(
            div()
                .id("kotoba-open-drill")
                .h(px(32.))
                .px(px(11.))
                .rounded_full()
                .flex()
                .items_center()
                .gap(px(5.))
                .bg(color(self.look.accent, 0.18))
                .text_size(px(12.5))
                .font_weight(FontWeight::MEDIUM)
                .text_color(self.accent_text())
                .cursor_pointer()
                .on_click(cx.listener(move |this, _: &gpui::ClickEvent, window, cx| {
                    this.use_voice_report_for_drill(text.clone(), report_clone.clone(), window, cx);
                }))
                .child(icon(Icon::Mic, px(14.), self.accent_text()))
                .child("Open in Speak"),
        )
    }

    fn message_voice(&self, text: &str, report: &Option<PronResult>, max_w: f32, cx: &mut Context<Self>) -> Div {
        let mut col = div().flex().flex_col().items_end().gap(px(6.)).max_w(px(max_w)).child(self.user_bubble(text, max_w));
        if let Some(report) = report {
            if !report.issues.is_empty() {
                col = col.child(self.sound_check(text.to_owned(), report, max_w, cx));
            }
        }
        div().w_full().flex().justify_end().child(col)
    }

    fn message_error(&self, text: &str) -> Div {
        div().w_full().flex().justify_center().child(
            island(&self.look)
                .max_w(px(360.))
                .px(px(12.))
                .py(px(9.))
                .flex()
                .items_center()
                .gap(px(7.))
                .child(icon(Icon::Alert, px(16.), self.error_color()))
                .child(div().text_size(px(13.)).line_height(relative(1.35)).text_color(self.error_color()).child(text.to_owned())),
        )
    }

    fn pending_bubble(&self, label: &str) -> Div {
        let card = island(&self.look).px(px(14.)).py(px(11.)).flex().items_center().gap(px(8.)).child(
            div()
                .size(px(18.))
                .rounded_full()
                .border(px(2.))
                .border_color(color(self.look.accent, 0.5)),
        )
        .child(div().text_size(px(13.5)).text_color(self.secondary()).child(label.to_owned()));
        div().w_full().flex().justify_start().child(card)
    }

    fn render_chat(&self, content_w: f32, content_h: f32, cx: &mut Context<Self>) -> Stateful<Div> {
        let max_w = (content_w * 0.86).clamp(220.0, 560.0);
        let mut list = div().w_full().flex().flex_col().gap(px(10.)).py(px(4.));
        for item in &self.items {
            let el: AnyElement = match item {
                ChatItem::User(text) => self.message_user(text, max_w).into_any_element(),
                ChatItem::UserVoice { text, report } => self.message_voice(text, report, max_w, cx).into_any_element(),
                ChatItem::Teacher(msg) => self.message_teacher(msg, max_w, cx).into_any_element(),
                ChatItem::Error(text) => self.message_error(text).into_any_element(),
            };
            list = list.child(el);
        }
        if let Some(label) = self.pending {
            list = list.child(self.pending_bubble(label));
        }
        div()
            .id("kotoba-chat-scroll")
            .absolute()
            .left(px(self.col_x() + INSET))
            .right(px(self.col_x() + INSET))
            .top(px(self.status_top + INSET + GROUP_HEIGHT + ISLAND_GAP + 44.0 + ISLAND_GAP))
            .h(px(content_h))
            .overflow_y_scroll()
            .track_scroll(&self.scroll)
            .child(div().w_full().px(px(4.)).child(list))
    }

    fn score_band(&self, score: i64) -> (Hsla, &'static str) {
        if score >= 85 {
            (self.good_color(), "Clear and natural")
        } else if score >= 70 {
            (self.warn_color(), "Close — a little polish")
        } else {
            (self.error_color(), "Needs another pass")
        }
    }

    fn render_wordmark(&self) -> Div {
        div()
            .w_full()
            .flex()
            .flex_col()
            .items_center()
            .gap(px(4.))
            .child(
                div()
                    .size(px(58.))
                    .rounded_full()
                    .bg(self.accent())
                    .flex()
                    .items_center()
                    .justify_center()
                    .text_size(px(28.))
                    .font_weight(FontWeight::SEMIBOLD)
                    .text_color(self.on_accent())
                    .child(self.pack_glyph.clone()),
            )
            .child(div().text_size(px(24.)).font_weight(FontWeight::SEMIBOLD).child("Kotoba"))
            .child(
                div()
                    .text_size(px(14.))
                    .text_color(self.secondary())
                    .text_align(gpui::TextAlign::Center)
                    .child(self.pack_tagline.clone()),
            )
    }

    fn render_chat_empty_welcome(&self, max_w: f32, cx: &mut Context<Self>) -> Div {
        let mut col = div().w_full().flex().flex_col().items_center().gap(px(12.)).pt(px(14.));
        col = col.child(self.render_wordmark());
        let pills = [
            ("kotoba-welcome-roleplay", "Pick a roleplay"),
            ("kotoba-welcome-free", "Free chat"),
            ("kotoba-welcome-speak", "Pronunciation drill"),
        ];
        let mut row = div().flex().items_center().justify_center().gap(px(6.)).flex_wrap();
        row = row.child(self.pill_button(pills[0].0, pills[0].1, true, cx, |this, window, cx| {
            if this.recording.is_some() {
                return;
            }
            this.cancel_recording();
            this.overlay = Some(Overlay::Scenarios);
            window.focus(&this.focus_handle, cx);
            cx.notify();
        }));
        row = row.child(self.pill_button(pills[1].0, pills[1].1, false, cx, |this, window, cx| {
            this.start_free_chat(window, cx);
        }));
        row = row.child(self.pill_button(pills[2].0, pills[2].1, false, cx, |this, window, cx| {
            this.open_speak(window, cx);
        }));
        col = col.child(row);
        let mut prompts = div().w_full().flex().flex_col().gap(px(6.));
        for (i, prompt) in self.pack_welcome.iter().enumerate() {
            let prompt = prompt.clone();
            let send_prompt = prompt.clone();
            prompts = prompts.child(
                div()
                    .id(("kotoba-welcome-prompt", i))
                    .w_full()
                    .px(px(13.))
                    .py(px(10.))
                    .rounded(px(13.))
                    .bg(color(self.look.palette.foreground, 0.06))
                    .text_size(px(13.5))
                    .line_height(relative(1.35))
                    .text_color(self.ink())
                    .cursor_pointer()
                    .on_click(cx.listener(move |this, _: &gpui::ClickEvent, window, cx| {
                        if this.recording.is_some() {
                            return;
                        }
                        if this.mode != Mode::Chat {
                            this.mode = Mode::Chat;
                            window.focus(&this.focus_handle, cx);
                        }
                        this.send_text(send_prompt.clone(), cx);
                    }))
                    .child(prompt),
            );
        }
        col.child(div().w_full().max_w(px(max_w)).flex().flex_col().gap(px(6.)).child(prompts))
    }

    fn render_speak(&self, content_w: f32, content_h: f32, cx: &mut Context<Self>) -> Stateful<Div> {
        let max_w = (content_w * 0.94).clamp(240.0, 640.0);
        let recording_here = self.recording.is_some() && self.record_mode == Some(Mode::Speak);
        let mut col = div().w_full().flex().flex_col().items_center().gap(px(10.)).py(px(4.)).pb(px(18.));

        // Target card
        let mut target_card = island(&self.look).w_full().max_w(px(max_w)).p(px(15.)).flex().flex_col().gap(px(8.));
        target_card = target_card.child(
            div()
                .flex()
                .items_center()
                .justify_between()
                .gap(px(8.))
                .child(
                    div()
                        .px(px(8.))
                        .py(px(3.))
                        .rounded_full()
                        .bg(color(self.look.accent, 0.16))
                        .text_size(px(10.5))
                        .font_weight(FontWeight::BOLD)
                        .text_color(self.accent_text())
                        .child("READ ALOUD"),
                )
                .child(
                    div()
                        .flex()
                        .items_center()
                        .gap(px(5.))
                        .child(self.pill_button("kotoba-next-phrase", "Another", false, cx, |this, _window, cx| {
                            this.next_phrase(cx);
                        }))
                        .child(self.pill_button(
                            "kotoba-hear-phrase",
                            if self.tts_pending { "Loading…" } else { "Hear it" },
                            false,
                            cx,
                            |this, _window, cx| this.play_tts_phrase(cx),
                        )),
                ),
        );
        target_card = target_card.child(
            div()
                .text_size(px(22.))
                .font_weight(FontWeight::SEMIBOLD)
                .line_height(relative(1.4))
                .text_color(self.ink())
                .child(self.pron_target.clone()),
        );
        if !self.pron_reading.is_empty() {
            target_card = target_card.child(div().text_size(px(14.)).text_color(self.secondary()).child(self.pron_reading.clone()));
        }
        if !self.pron_romaji.is_empty() {
            target_card = target_card.child(div().text_size(px(13.)).text_color(self.secondary()).child(self.pron_romaji.clone()));
        }
        col = col.child(target_card);

        if let Some(err) = &self.speak_error {
            col = col.child(
                island(&self.look)
                    .w_full()
                    .max_w(px(max_w))
                    .p(px(12.))
                    .flex()
                    .items_center()
                    .gap(px(8.))
                    .child(icon(Icon::Alert, px(17.), self.error_color()))
                    .child(div().flex_1().text_size(px(13.5)).line_height(relative(1.35)).text_color(self.error_color()).child(err.clone())),
            );
        }

        if self.pron_pending {
            col = col.child(
                island(&self.look)
                    .w_full()
                    .max_w(px(max_w))
                    .p(px(18.))
                    .flex()
                    .items_center()
                    .gap(px(12.))
                    .child(icon(Icon::Progress, px(22.), self.accent_text()))
                    .child(
                        div()
                            .flex()
                            .flex_col()
                            .gap(px(2.))
                            .child(div().text_size(px(15.)).font_weight(FontWeight::SEMIBOLD).child("Listening closely…"))
                            .child(div().text_size(px(13.)).text_color(self.secondary()).child("Checking your sounds, timing and rhythm.")),
                    ),
            );
        } else if recording_here {
            col = col.child(self.speak_mic(true, cx));
            col = col.child(
                div()
                    .text_size(px(14.))
                    .font_weight(FontWeight::MEDIUM)
                    .text_color(self.error_color())
                    .child("Listening… tap the mic again to stop"),
            );
        } else if let Some(res) = &self.pron_result {
            let score = res.score.unwrap_or(0);
            let (band, label) = self.score_band(score);
            // score + coach
            let mut score_card = island(&self.look).w_full().max_w(px(max_w)).p(px(15.)).flex().flex_col().gap(px(9.));
            score_card = score_card.child(
                div()
                    .flex()
                    .items_center()
                    .gap(px(12.))
                    .child(
                        div()
                            .size(px(68.))
                            .flex_none()
                            .rounded_full()
                            .border(px(5.))
                            .border_color(band)
                            .flex()
                            .items_center()
                            .justify_center()
                            .text_size(px(25.))
                            .font_weight(FontWeight::BOLD)
                            .text_color(band)
                            .child(format!("{score}")),
                    )
                    .child(
                        div()
                            .flex()
                            .flex_col()
                            .gap(px(3.))
                            .child(div().text_size(px(17.)).font_weight(FontWeight::SEMIBOLD).text_color(band).child(label))
                            .child(
                                div()
                                    .text_size(px(12.5))
                                    .text_color(self.secondary())
                                    .child(format!(
                                        "{} · {:.1} {}/s · {} pause{}",
                                        if res.heard.trim().is_empty() { "no speech recognized" } else { res.heard.trim() },
                                        res.fluency.mora_per_second,
                                        self.pack_unit,
                                        res.fluency.pause_count,
                                        if res.fluency.pause_count == 1 { "" } else { "s" }
                                    )),
                            ),
                    ),
            );
            let coach = if res.coach_reply.trim().is_empty() {
                res.issues
                    .first()
                    .map(|i| i.hint.clone())
                    .unwrap_or_else(|| "Nice work. That sounded clear — keep the same rhythm and try a longer sentence next.".to_owned())
            } else {
                res.coach_reply.clone()
            };
            score_card = score_card.child(div().w_full().h(px(1.)).bg(color(self.look.palette.foreground, 0.08)));
            score_card = score_card.child(div().text_size(px(14.5)).line_height(relative(1.45)).child(coach));
            if !res.coach_tip.trim().is_empty() {
                score_card = score_card.child(
                    div()
                        .flex()
                        .items_start()
                        .gap(px(7.))
                        .child(
                            div()
                                .flex_none()
                                .mt(px(1.))
                                .px(px(6.))
                                .py(px(2.))
                                .rounded(px(6.))
                                .bg(color(self.look.accent, 0.18))
                                .text_size(px(10.))
                                .font_weight(FontWeight::BOLD)
                                .text_color(self.accent_text())
                                .child("NEXT"),
                        )
                        .child(
                            div()
                                .flex_1()
                                .min_w(px(0.))
                                .text_size(px(13.))
                                .line_height(relative(1.4))
                                .text_color(self.secondary())
                                .child(res.coach_tip.clone()),
                        ),
                );
            }
            score_card = score_card.child(
                div()
                    .flex()
                    .items_center()
                    .gap(px(6.))
                    .pt(px(2.))
                    .child(self.pill_button(
                        "kotoba-retry",
                        "Try again",
                        true,
                        cx,
                        |this, _window, cx| this.toggle_recording(Mode::Speak, cx),
                    ))
                    .child(self.pill_button("kotoba-listen-target", "Hear the target", false, cx, |this, _window, cx| {
                        this.play_tts_phrase(cx)
                    })),
            );
            col = col.child(score_card);

            // Mora strip
            if !res.mora.is_empty() {
                let mut mora_box = island(&self.look).w_full().max_w(px(max_w)).p(px(13.)).flex().flex_col().gap(px(8.));
                mora_box = mora_box.child(
                    div()
                        .text_size(px(11.5))
                        .font_weight(FontWeight::SEMIBOLD)
                        .text_color(self.secondary())
                        .child("MORA BY MORA"),
                );
                let mut strip = div().flex().flex_wrap().gap(px(5.));
                for m in &res.mora {
                    let s = m.score.unwrap_or(m.kana_score);
                    let (tone, _) = self.score_band(s);
                    let flagged = m.issue.is_some();
                    let mut cell = div()
                        .flex()
                        .flex_col()
                        .items_center()
                        .gap(px(0.))
                        .px(px(7.))
                        .py(px(5.))
                        .min_w(px(38.))
                        .rounded(px(10.))
                        .bg(tone.opacity(0.16));
                    if flagged {
                        cell = cell.border(px(1.)).border_color(tone);
                    }
                    let sub = if m.flags.iter().any(|f| f == "sokuon") {
                        "っ".to_owned()
                    } else if m.romaji.is_empty() || m.romaji == m.kana {
                        String::new()
                    } else {
                        m.romaji.clone()
                    };
                    strip = strip.child(
                        cell.child(div().text_size(px(16.)).font_weight(FontWeight::SEMIBOLD).text_color(self.ink()).child(m.kana.clone()))
                            .child(div().text_size(px(10.)).text_color(self.secondary()).child(sub)),
                    );
                }
                col = col.child(mora_box.child(strip));
            }

            // Issues
            for issue in &res.issues {
                let tone = match issue.severity.as_str() {
                    "high" => self.error_color(),
                    "medium" => self.warn_color(),
                    _ => self.accent_text(),
                };
                let mut icard = island(&self.look).w_full().max_w(px(max_w)).p(px(13.)).flex().flex_col().gap(px(5.));
                let head = div()
                    .flex()
                    .items_center()
                    .gap(px(7.))
                    .flex_wrap()
                    .child(
                        div()
                            .px(px(7.))
                            .py(px(2.))
                            .rounded(px(7.))
                            .bg(tone.opacity(0.16))
                            .text_size(px(10.5))
                            .font_weight(FontWeight::BOLD)
                            .text_color(tone)
                            .child(display_issue_kind(&issue.kind)),
                    );
                let head = if !issue.kana.is_empty() {
                    head.child(div().text_size(px(17.)).font_weight(FontWeight::SEMIBOLD).child(issue.kana.clone()))
                } else {
                    head
                };
                icard = icard.child(head);
                icard = icard.child(div().text_size(px(13.5)).line_height(relative(1.42)).text_color(self.ink()).child(issue.hint.clone()));
                if let (Some(obs), Some(exp)) = (issue.observed_ms, issue.expected_ms) {
                    icard = icard.child(
                        div()
                            .text_size(px(12.))
                            .text_color(self.secondary())
                            .child(format!("measured {obs} ms · aim for about {exp} ms")),
                    );
                }
                col = col.child(icard);
            }

            // Fluency footer
            let mut frow = div().flex().items_center().justify_center().gap(px(6.)).flex_wrap();
            frow = frow
                .child(self.stat_chip(format!("{} ms", res.fluency.duration_ms)))
                .child(self.stat_chip(format!("{:.1} {}/s", res.fluency.mora_per_second, self.pack_unit)));
            if res.fluency.base_mora_ms > 0 {
                frow = frow.child(self.stat_chip(format!("{} ≈ {} ms", self.pack_unit, res.fluency.base_mora_ms)));
            }
            if res.fluency.longest_pause_ms > 0 {
                frow = frow.child(self.stat_chip(format!("longest pause {} ms", res.fluency.longest_pause_ms)));
            }
            col = col.child(frow);
        } else {
            col = col.child(self.speak_mic(false, cx));
            col = col.child(
                div()
                    .text_size(px(14.))
                    .font_weight(FontWeight::MEDIUM)
                    .text_color(self.secondary())
                    .child("Tap the mic, read the sentence aloud, then tap again."),
            );
            col = col.child(
                div()
                    .max_w(px(max_w))
                    .text_size(px(12.5))
                    .line_height(relative(1.4))
                    .text_color(self.secondary())
                    .text_align(gpui::TextAlign::Center)
                    .child(self.pack_speak_note.clone()),
            );
        }
        div()
            .id("kotoba-speak-scroll")
            .absolute()
            .left(px(self.col_x() + INSET))
            .right(px(self.col_x() + INSET))
            .top(px(self.status_top + INSET + GROUP_HEIGHT + ISLAND_GAP + 44.0 + ISLAND_GAP))
            .h(px(content_h))
            .overflow_y_scroll()
            .track_scroll(&self.speak_scroll)
            .child(div().w_full().flex().justify_center().px(px(4.)).child(col))
    }

    fn stat_chip(&self, label: String) -> Div {
        chip(&self.look).text_color(self.secondary()).child(label)
    }

    fn speak_mic(&self, recording: bool, cx: &mut Context<Self>) -> Div {
        let bg = if recording { self.danger() } else { self.accent() };
        let fg = if recording { solid(0xFFFFFF) } else { self.on_accent() };
        let ring = if recording { color(0xD2453B, 0.20) } else { color(self.look.accent, 0.16) };
        div().flex().justify_center().py(px(6.)).child(
            div()
                .id("kotoba-speak-mic")
                .size(px(108.))
                .rounded_full()
                .flex()
                .items_center()
                .justify_center()
                .bg(ring)
                .cursor_pointer()
                .on_click(cx.listener(|this, _: &gpui::ClickEvent, _window, cx| this.toggle_recording(Mode::Speak, cx)))
                .child(
                    div()
                        .size(px(88.))
                        .rounded_full()
                        .bg(bg)
                        .flex()
                        .items_center()
                        .justify_center()
                        .child(icon(Icon::Mic, px(38.), fg)),
                ),
        )
    }

    fn composer(&self, cx: &mut Context<Self>) -> Div {
        let recording = self.recording.is_some();
        let can_send = !self.input.read(cx).text().trim().is_empty() && self.pending.is_none() && !recording;
        let send_bg = if can_send { self.accent() } else { control_fill(&self.look) };
        let send_fg = if can_send { self.on_accent() } else { self.secondary() };
        let field = div()
            .flex_1()
            .min_w(px(0.))
            .h(px(56.))
            .px(px(12.))
            .flex()
            .items_center()
            .rounded(px(18.))
            .bg(control_fill(&self.look))
            .text_color(self.ink())
            .child(self.input.clone());
        let mic_bg = if recording { self.danger() } else { control_fill(&self.look) };
        let mic_fg = if recording { solid(0xFFFFFF) } else { self.ink() };
        glass_group(&self.look)
            .absolute()
            .left(px(self.col_x() + INSET))
            .right(px(self.col_x() + INSET))
            .bottom(px(GESTURE_INSET + INSET))
            .h(px(COMPOSER_H))
            .px(px(7.))
            .flex()
            .items_center()
            .gap(px(6.))
            .child(field)
            .child(self.icon_button("kotoba-mic", Icon::Mic, 48.0, 22.0, mic_bg, mic_fg, cx, |this, _window, cx| {
                this.toggle_recording(Mode::Chat, cx)
            }))
            .child(self.icon_button("kotoba-send", Icon::Send, 48.0, 21.0, send_bg, send_fg, cx, |this, window, cx| {
                this.submit_composer(window, cx)
            }))
    }

    fn listening_banner(&self) -> Div {
        div()
            .absolute()
            .left(px(0.))
            .right(px(0.))
            .bottom(px(GESTURE_INSET + INSET + COMPOSER_H + 8.0))
            .flex()
            .justify_center()
            .child(
                chip(&self.look)
                    .bg(color(0xD2453B, 0.92))
                    .text_color(solid(0xFFFFFF))
                    .text_size(px(12.5))
                    .font_weight(FontWeight::MEDIUM)
                    .child("● Listening… tap the mic to stop"),
            )
    }

    // ---------------------------------------------------------------- sheets

    fn scenario_sheet(&self, vw: f32, vh: f32, cx: &mut Context<Self>) -> Option<Stateful<Div>> {
        if self.overlay != Some(Overlay::Scenarios) {
            return None;
        }
        let sheet_h = (vh * 0.78).clamp(320.0, 760.0);
        let level = self.scenario_level.clone();
        let mut levels: Vec<String> = vec!["All".to_owned()];
        levels.extend(self.pack_levels.iter().cloned());
        let mut level_row = div().flex().items_center().gap(px(6.)).flex_wrap();
        for lv in levels {
            let active = (lv == "All" && level == "All") || level == lv;
            let lv_s = lv.clone();
            let pill = self.pill_button(
                format!("kotoba-lv-{}", lv.to_lowercase()),
                lv,
                active,
                cx,
                move |this, _window, cx| {
                    this.scenario_level = if lv_s == "All" { "All".to_owned() } else { lv_s.clone() };
                    this.sheet_scroll = ScrollHandle::new();
                    cx.notify();
                },
            );
            level_row = level_row.child(pill);
        }
        let mut list = div().id("kotoba-scenario-scroll").flex_1().min_h(px(0.)).overflow_y_scroll().track_scroll(&self.sheet_scroll).flex().flex_col().gap(px(6.)).pr(px(2.));

        // Free chat row
        list = list.child(
            div()
                .id("kotoba-sc-free")
                .w_full()
                .flex()
                .items_center()
                .gap(px(10.))
                .p(px(12.))
                .rounded(px(14.))
                .bg(if self.scenario.is_none() { color(self.look.accent, 0.16) } else { control_fill(&self.look) })
                .cursor_pointer()
                .on_click(cx.listener(|this, _: &gpui::ClickEvent, window, cx| this.start_free_chat(window, cx)))
                .child(
                    div()
                        .size(px(36.))
                        .rounded_full()
                        .bg(color(self.look.accent, 0.2))
                        .flex()
                        .items_center()
                        .justify_center()
                        .child(icon(Icon::Message, px(18.), self.accent_text())),
                )
                .child(
                    div()
                        .flex_1()
                        .min_w(px(0.))
                        .flex()
                        .flex_col()
                        .child(div().text_size(px(15.)).font_weight(FontWeight::SEMIBOLD).child("Free chat"))
                        .child(div().text_size(px(12.)).text_color(self.secondary()).truncate().child(self.pack_free_hint.clone())),
                )
                .child(chip(&self.look).child("Any level")),
        );

        let items: Vec<Scenario> = self
            .scenarios
            .iter()
            .filter(|s| level == "All" || s.level == level)
            .cloned()
            .collect();
        if items.is_empty() {
            list = list.child(
                div().w_full().py(px(24.)).flex().flex_col().items_center().gap(px(6.)).child(
                    div().text_size(px(14.)).text_color(self.secondary()).child(if self.scenarios.is_empty() {
                        "Couldn't load scenarios. Check the server URL in Settings."
                    } else {
                        "No scenarios at this level yet."
                    }),
                ),
            );
        }
        for sc in items {
            let level_s = sc.level.clone();
            let title = sc.display_title();
            let subtitle = format!("{} · {}", sc.en, sc.role_hint());
            let sc_id = sc.id;
            let sc_for_click = sc.clone();
            list = list.child(
                div()
                    .id(("kotoba-sc", sc_id))
                    .w_full()
                    .flex()
                    .items_center()
                    .gap(px(10.))
                    .p(px(12.))
                    .rounded(px(14.))
                    .bg(control_fill(&self.look))
                    .cursor_pointer()
                    .on_click(cx.listener(move |this, _: &gpui::ClickEvent, window, cx| {
                        this.choose_scenario(sc_for_click.clone(), window, cx);
                    }))
                    .child(
                        div()
                            .flex_1()
                            .min_w(px(0.))
                            .flex()
                            .flex_col()
                            .gap(px(2.))
                            .child(div().text_size(px(15.5)).font_weight(FontWeight::SEMIBOLD).text_color(self.ink()).child(title))
                            .child(div().text_size(px(12.)).text_color(self.secondary()).truncate().child(subtitle)),
                    )
                    .child(chip(&self.look).child(level_s)),
            );
        }

        let sheet = modal_sheet(&self.look)
            .id("kotoba-scenario-sheet")
            .h(px(sheet_h))
            .px(px(14.))
            .pt(px(14.))
            .pb(px(GESTURE_INSET + INSET))
            .flex()
            .flex_col()
            .gap(px(10.))
            .on_click(|_, _, cx| cx.stop_propagation())
            .child(self.sheet_grabber())
            .child(self.sheet_header("Choose a roleplay", "Kotoba plays the other role and corrects you in character.", Some(self.sheet_close(cx))))
            .child(level_row)
            .child(list);
        let _ = vw;
        Some(self.sheet_layer(sheet, vw, cx))
    }

    fn settings_sheet(&self, vw: f32, vh: f32, cx: &mut Context<Self>) -> Option<Stateful<Div>> {
        if self.overlay != Some(Overlay::Settings) {
            return None;
        }
        let sheet_h = (vh * 0.76).clamp(360.0, 700.0);
        let mut col = div().flex().flex_col().gap(px(10.));
        col = col.child(self.sheet_grabber());
        col = col.child(self.sheet_header("Settings", "Kotoba runs against your own local server.", Some(self.sheet_close(cx))));

        col = col.child(
            div()
                .flex()
                .flex_col()
                .gap(px(5.))
                .child(div().text_size(px(12.5)).font_weight(FontWeight::SEMIBOLD).text_color(self.secondary()).child("SERVER URL"))
                .child(
                    div()
                        .h(px(46.))
                        .px(px(12.))
                        .rounded(px(14.))
                        .bg(control_fill(&self.look))
                        .text_color(self.ink())
                        .flex()
                        .items_center()
                        .child(self.settings_input.clone()),
                )
                .child(
                    div()
                        .text_size(px(12.))
                        .line_height(relative(1.4))
                        .text_color(self.secondary())
                        .child("Desktop: http://127.0.0.1:8765 · phone: http://<desktop-ip>:8765"),
                ),
        );
        if let Some(err) = &self.settings_error {
            col = col.child(div().text_size(px(13.)).text_color(self.error_color()).child(err.clone()));
        }

        if !self.packs.is_empty() {
            let packs = self.packs.clone();
            let mut row = div().flex().items_center().gap(px(6.)).flex_wrap();
            for p in packs {
                let label = if p.native_name.is_empty() || p.native_name == p.name {
                    p.name.clone()
                } else {
                    format!("{} · {}", p.name, p.native_name)
                };
                let pack_id = p.id.clone();
                row = row.child(self.pill_button(
                    format!("kotoba-pack-{}", p.id),
                    label,
                    self.settings.pack == p.id,
                    cx,
                    move |this, _window, cx| {
                        this.select_pack(pack_id.clone(), cx);
                    },
                ));
            }
            col = col.child(
                div()
                    .flex()
                    .flex_col()
                    .gap(px(6.))
                    .child(div().text_size(px(12.5)).font_weight(FontWeight::SEMIBOLD).text_color(self.secondary()).child("LANGUAGE PACK"))
                    .child(row),
            );
        }

        col = col.child(
            div()
                .flex()
                .flex_col()
                .gap(px(6.))
                .child(div().text_size(px(12.5)).font_weight(FontWeight::SEMIBOLD).text_color(self.secondary()).child("TEACHER VOICE"))
                .child({
                    let mut row = div().flex().items_center().gap(px(6.)).flex_wrap();
                    let voices = self.pack_voices.clone();
                    for (id, name) in voices {
                        let v = id.clone();
                        let label = if name.is_empty() { id.clone() } else { name };
                        row = row.child(self.pill_button(
                            format!("kotoba-voice-{}", id),
                            label,
                            self.settings.voice == id,
                            cx,
                            move |this, _window, cx| {
                                this.settings.voice = v.clone();
                                save_settings(&this.settings);
                                cx.notify();
                            },
                        ));
                    }
                    row
                }),
        );

        col = col.child(
            div()
                .w_full()
                .flex()
                .items_center()
                .justify_between()
                .gap(px(10.))
                .p(px(12.))
                .rounded(px(14.))
                .bg(control_fill(&self.look))
                .child(
                    div()
                        .flex_1()
                        .flex()
                        .flex_col()
                        .gap(px(2.))
                        .child(div().text_size(px(14.5)).font_weight(FontWeight::SEMIBOLD).child("Autoplay teacher's voice"))
                        .child(div().text_size(px(12.)).text_color(self.secondary()).child(format!("Speak {} replies aloud as they arrive.", self.pack_name))),
                )
                .child(self.pill_button(
                    "kotoba-autoplay",
                    if self.settings.autoplay { "On" } else { "Off" },
                    self.settings.autoplay,
                    cx,
                    |this, _window, cx| {
                        this.settings.autoplay = !this.settings.autoplay;
                        save_settings(&this.settings);
                        cx.notify();
                    },
                )),
        );

        col = col.child(
            div()
                .text_size(px(12.))
                .line_height(relative(1.4))
                .text_color(self.secondary())
                .child(format!(
                    "Level chip cycles {}. Roleplays can be filtered by level in the scenario sheet.",
                    self.pack_levels.join(" → ")
                )),
        );
        col = col.child(div().flex_1());
        col = col.child(
            div()
                .w_full()
                .flex()
                .items_center()
                .gap(px(8.))
                .child(self.pill_button("kotoba-settings-save", "Save server", true, cx, |this, window, cx| {
                    this.save_server_url(window, cx)
                }))
                .child(self.pill_button("kotoba-settings-close", "Close", false, cx, |this, window, cx| {
                    this.close_overlay(window, cx)
                })),
        );

        let sheet = modal_sheet(&self.look)
            .id("kotoba-settings-sheet")
            .h(px(sheet_h))
            .px(px(16.))
            .pt(px(14.))
            .pb(px(GESTURE_INSET + INSET))
            .flex()
            .flex_col()
            .gap(px(12.))
            .on_click(|_, _, cx| cx.stop_propagation())
            .child(col);
        Some(self.sheet_layer(sheet, vw, cx))
    }

    fn sheet_grabber(&self) -> Div {
        div().w_full().flex().justify_center().child(
            div().w(px(36.)).h(px(4.)).rounded_full().bg(color(self.look.palette.foreground, 0.22)),
        )
    }

    fn sheet_close(&self, cx: &mut Context<Self>) -> AnyElement {
        div()
            .id("kotoba-sheet-close")
            .size(px(40.))
            .flex_none()
            .rounded_full()
            .flex()
            .items_center()
            .justify_center()
            .bg(control_fill(&self.look))
            .cursor_pointer()
            .on_click(cx.listener(|this, _: &gpui::ClickEvent, window, cx| this.close_overlay(window, cx)))
            .child(icon(Icon::Close, px(18.), self.ink()))
            .into_any_element()
    }

    fn sheet_header(&self, title: &'static str, subtitle: &'static str, close_slot: Option<AnyElement>) -> Div {
        let mut row = div()
            .w_full()
            .flex()
            .items_center()
            .gap(px(8.))
            .child(
                div()
                    .flex_1()
                    .min_w(px(0.))
                    .flex()
                    .flex_col()
                    .gap(px(1.))
                    .child(div().text_size(px(19.)).font_weight(FontWeight::SEMIBOLD).child(title))
                    .child(div().text_size(px(12.)).text_color(self.secondary()).child(subtitle)),
            );
        if let Some(slot) = close_slot {
            row = row.child(slot);
        }
        row
    }

    fn sheet_layer(&self, sheet_state: Stateful<Div>, vw: f32, _cx: &mut Context<Self>) -> Stateful<Div> {
        let layer = modal_layer(motion::DIM_ALPHA).id("kotoba-layer").flex().flex_col().justify_end().items_center();
        div()
            .id("kotoba-modal")
            .absolute()
            .inset_0()
            .child(layer.child(sheet_state.w(px(vw.min(720.0)))))
    }

    // ---------------------------------------------------------------- render
}

impl Scenario {
    fn role_hint(&self) -> String {
        if self.tutor_role.is_empty() {
            self.register.clone()
        } else {
            format!("you play {}", self.learner_role)
        }
    }
}

impl Render for Kotoba {
    fn render(&mut self, window: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        let viewport = window.viewport_size();
        let vw = f32::from(viewport.width);
        let vh = f32::from(viewport.height);
        self.viewport = (vw, vh);
        let top_of_content = self.status_top + INSET + GROUP_HEIGHT + ISLAND_GAP + 44.0 + ISLAND_GAP;
        let content_w = (vw.min(720.0) - 2.0 * INSET).max(120.0);
        let content_h_chat = (vh - top_of_content - (GESTURE_INSET + INSET + COMPOSER_H + ISLAND_GAP)).max(120.0);
        let content_h_speak = (vh - top_of_content - (GESTURE_INSET + INSET + 8.0)).max(160.0);

        let content: AnyElement = match self.mode {
            Mode::Chat => {
                if self.items.is_empty() && self.pending.is_none() {
                    // Welcome occupies the chat viewport.
                    let max_w = (content_w * 0.86).clamp(220.0, 560.0);
                    let welcome = div().w_full().flex().flex_col().justify_center().py(px(10.)).px(px(6.)).child(self.render_chat_empty_welcome(max_w, cx));
                    div()
                        .id("kotoba-chat-scroll")
                        .absolute()
                        .left(px(self.col_x() + INSET))
                        .right(px(self.col_x() + INSET))
                        .top(px(top_of_content))
                        .h(px(content_h_chat))
                        .overflow_y_scroll()
                        .track_scroll(&self.scroll)
                        .child(welcome)
                        .into_any_element()
                } else {
                    self.render_chat(content_w, content_h_chat, cx).into_any_element()
                }
            }
            Mode::Speak => self.render_speak(content_w, content_h_speak, cx).into_any_element(),
        };

        let mut root = div()
            .id("kotoba-root")
            .size_full()
            .relative()
            .key_context("Kotoba")
            .track_focus(&self.focus_handle)
            .on_action(cx.listener(|this, _: &Back, window, cx| {
                if this.overlay.is_some() {
                    this.close_overlay(window, cx);
                } else if this.recording.is_some() {
                    this.cancel_recording();
                    cx.notify();
                }
            }))
            .bg(backing(&self.look))
            .font(self.font.clone())
            .text_color(self.ink())
            .child(content)
            .child(self.top_bar(cx))
            .child(self.chip_strip(cx));

        if self.mode == Mode::Chat {
            root = root.child(self.composer(cx));
            if self.recording.is_some() && self.record_mode == Some(Mode::Chat) {
                root = root.child(self.listening_banner());
            }
        }
        if let Some(sheet) = self.scenario_sheet(vw, vh, cx) {
            root = root.child(sheet);
        }
        if let Some(sheet) = self.settings_sheet(vw, vh, cx) {
            root = root.child(sheet);
        }
        root
    }
}

fn window_options(cx: &App, fullscreen: bool) -> WindowOptions {
    let bounds = gpui::Bounds::centered(None, size(px(540.), px(1100.)), cx);
    WindowOptions {
        window_bounds: Some(if fullscreen { WindowBounds::Fullscreen(bounds) } else { WindowBounds::Windowed(bounds) }),
        window_background: WindowBackgroundAppearance::Transparent,
        titlebar: Some(gpui::TitlebarOptions { title: Some("Kotoba".into()), ..Default::default() }),
        app_id: Some("io.github.coffeecode3d.Kotoba".into()),
        ..Default::default()
    }
}

fn main() {
    let fullscreen = std::env::args().skip(1).any(|arg| arg == "--fullscreen");
    application()
        .with_assets(denial_look_gpui::Assets)
        .run(move |cx: &mut App| {
            denial_look_gpui::zoom_app(denial_look::Surface::Window);
            cx.bind_keys([KeyBinding::new("back", Back, None), KeyBinding::new("escape", Back, None)]);
            denial_look_gpui::input::bind_keys(cx);
            let opened = cx.open_window(window_options(cx, fullscreen), |window, cx| cx.new(|cx| Kotoba::new(window, cx)));
            opened.detach();
            cx.on_window_closed(|cx, _| cx.quit()).detach();
            cx.activate(true);
        });
}
