//! Shared data types, client actions, and XDG settings persistence.

use std::collections::BTreeMap;
use std::path::PathBuf;

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct Scenario {
    #[serde(default)]
    pub id: usize,
    #[serde(default)]
    pub title_ja: String,
    #[serde(default)]
    pub en: String,
    #[serde(default)]
    pub level: String,
    #[serde(default)]
    pub register: String,
    #[serde(default)]
    pub tutor_role: String,
    #[serde(default)]
    pub learner_role: String,
    #[serde(default)]
    pub goal: String,
}

impl Scenario {
    pub fn to_api(&self) -> Value {
        json!({
            "id": self.id,
            "title_ja": self.title_ja,
            "en": self.en,
            "level": self.level,
            "register": self.register,
            "tutor_role": self.tutor_role,
            "learner_role": self.learner_role,
            "goal": self.goal,
        })
    }

    pub fn role_hint(&self) -> String {
        if self.tutor_role.is_empty() {
            self.register.clone()
        } else {
            format!("you play {}", self.learner_role)
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct Correction {
    #[serde(default)]
    pub you_said: String,
    #[serde(default)]
    pub better: String,
    #[serde(default)]
    pub why: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct ToolEvent {
    #[serde(default)]
    pub tool: String,
    #[serde(default)]
    pub label: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct TeacherMsg {
    #[serde(default)]
    pub reply: String,
    #[serde(default)]
    pub translation: String,
    #[serde(default)]
    pub corrections: Vec<Correction>,
    #[serde(default)]
    pub tip: String,
    #[serde(default)]
    pub reading: String,
    #[serde(default)]
    pub romaji: String,
    #[serde(default)]
    pub assistant_json: String,
    #[serde(default)]
    pub audio_wav_b64: String,
    #[serde(default)]
    pub audio_ms: i64,
    #[serde(default)]
    pub tool_events: Vec<ToolEvent>,
    #[serde(default)]
    pub actions: Vec<Value>,
    #[serde(default)]
    pub session_id: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub enum ChatItem {
    User(String),
    UserVoice { text: String, report: Option<PronResult> },
    Teacher(TeacherMsg),
    Error(String),
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct PronIssue {
    #[serde(rename = "type", default)]
    pub kind: String,
    #[serde(default)]
    pub severity: String,
    #[serde(default)]
    pub kana: String,
    #[serde(default)]
    pub romaji: String,
    #[serde(default)]
    pub hint: String,
    #[serde(default)]
    pub observed_ms: Option<i64>,
    #[serde(default)]
    pub expected_ms: Option<i64>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct PronMora {
    #[serde(default)]
    pub kana: String,
    #[serde(default)]
    pub romaji: String,
    #[serde(default)]
    pub score: Option<i64>,
    #[serde(default)]
    pub kana_score: i64,
    #[serde(default)]
    pub flags: Vec<String>,
    #[serde(default)]
    pub issue: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct Fluency {
    #[serde(default)]
    pub duration_ms: i64,
    #[serde(default)]
    pub speech_ms: i64,
    #[serde(default)]
    pub mora_per_second: f64,
    #[serde(default)]
    pub pause_count: i64,
    #[serde(default)]
    pub longest_pause_ms: i64,
    #[serde(default)]
    pub base_mora_ms: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct PronResult {
    #[serde(default)]
    pub score: Option<i64>,
    #[serde(default)]
    pub target: Option<String>,
    #[serde(default)]
    pub kana: String,
    #[serde(default)]
    pub heard: String,
    #[serde(default)]
    pub mora: Vec<PronMora>,
    #[serde(default)]
    pub issues: Vec<PronIssue>,
    #[serde(default)]
    pub fluency: Fluency,
    #[serde(default)]
    pub target_reading: String,
    #[serde(default)]
    pub target_romaji: String,
    #[serde(default)]
    pub coach_reply: String,
    #[serde(default)]
    pub coach_tip: String,
}

// ---------------------------------------------------------------------------
// Sessions, Vocab, Progress, LLM Config, Practice models
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct SessionSummary {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub mode: String,
    #[serde(default)]
    pub scenario_id: Option<usize>,
    #[serde(default)]
    pub scenario: Option<Scenario>,
    #[serde(default)]
    pub message_count: usize,
    #[serde(default)]
    pub created_at: String,
    #[serde(default)]
    pub updated_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct SessionMessage {
    #[serde(default)]
    pub id: i64,
    #[serde(default)]
    pub role: String,
    #[serde(default)]
    pub content: Value,
    #[serde(default)]
    pub tool_badges: Vec<ToolEvent>,
    #[serde(default)]
    pub pronunciation: Option<PronResult>,
    #[serde(default)]
    pub created_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct SessionDetail {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub mode: String,
    #[serde(default)]
    pub scenario_id: Option<usize>,
    #[serde(default)]
    pub scenario: Option<Scenario>,
    #[serde(default)]
    pub created_at: String,
    #[serde(default)]
    pub updated_at: String,
    #[serde(default)]
    pub messages: Vec<SessionMessage>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct VocabCard {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub word: String,
    #[serde(default)]
    pub reading: String,
    #[serde(default)]
    pub romaji: String,
    #[serde(default)]
    pub meaning: String,
    #[serde(default)]
    pub example: String,
    #[serde(default)]
    pub example_reading: String,
    #[serde(default)]
    pub level: String,
    #[serde(default)]
    pub tags: Vec<String>,
    #[serde(default)]
    pub notes: String,
    #[serde(default)]
    pub ease: f64,
    #[serde(default)]
    pub interval_days: f64,
    #[serde(default)]
    pub reps: i64,
    #[serde(default)]
    pub lapses: i64,
    #[serde(default)]
    pub due_at: String,
    #[serde(default)]
    pub last_reviewed_at: String,
    #[serde(default)]
    pub status: String,
    #[serde(default)]
    pub created_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct VocabCounts {
    #[serde(default)]
    pub total: usize,
    #[serde(default)]
    pub new: usize,
    #[serde(default)]
    pub due: usize,
    #[serde(default)]
    pub learning: usize,
    #[serde(default)]
    pub mastered: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct ErrorPattern {
    #[serde(default)]
    pub id: i64,
    #[serde(default)]
    pub category: String,
    #[serde(default)]
    pub pattern: String,
    #[serde(default)]
    pub severity: String,
    #[serde(default)]
    pub count: i64,
    #[serde(default)]
    pub last_example: String,
    #[serde(default)]
    pub note: String,
    #[serde(default)]
    pub resolved: bool,
    #[serde(default)]
    pub first_seen_at: String,
    #[serde(default)]
    pub last_seen_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct LearnerProgress {
    #[serde(default)]
    pub level: String,
    #[serde(default)]
    pub default_voice: String,
    #[serde(default)]
    pub updated_at: String,
    #[serde(default)]
    pub vocab: VocabCounts,
    #[serde(default)]
    pub active_errors: Vec<ErrorPattern>,
    #[serde(default)]
    pub resolved_error_count: usize,
    #[serde(default)]
    pub errors: Vec<ErrorPattern>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct LlmPreset {
    #[serde(default)]
    pub label: String,
    #[serde(default)]
    pub base_url: String,
    #[serde(default)]
    pub model: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct LlmConfig {
    #[serde(default)]
    pub preset: String,
    #[serde(default)]
    pub base_url: String,
    #[serde(default)]
    pub model: String,
    #[serde(default)]
    pub api_key: String,
    #[serde(default)]
    pub has_api_key: bool,
    #[serde(default)]
    pub updated_at: String,
    #[serde(default)]
    pub presets: BTreeMap<String, LlmPreset>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct PackSummary {
    #[serde(default)]
    pub code: String,
    #[serde(default)]
    pub native_name: String,
    #[serde(default)]
    pub english_name: String,
    #[serde(default)]
    pub script: String,
    #[serde(default)]
    pub rtl: bool,
    #[serde(default)]
    pub tiers: Vec<String>,
    #[serde(default)]
    pub default_tier: String,
    #[serde(default)]
    pub tts_voices: Vec<String>,
    #[serde(default)]
    pub whisper_lang: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct PacksResponse {
    #[serde(default)]
    pub source_lang: String,
    #[serde(default)]
    pub target_lang: String,
    #[serde(default)]
    pub packs: Vec<PackSummary>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct TtsBackendMeta {
    #[serde(default)]
    pub label: String,
    #[serde(default)]
    pub languages: Vec<String>,
    #[serde(default)]
    pub default_url: String,
    #[serde(default)]
    pub default_model: String,
    #[serde(default)]
    pub default_voice: String,
    #[serde(default)]
    pub notes: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct TtsConfig {
    #[serde(default)]
    pub backend: String,
    #[serde(default)]
    pub base_url: String,
    #[serde(default)]
    pub model: String,
    #[serde(default)]
    pub voice: String,
    #[serde(default)]
    pub api_key: String,
    #[serde(default)]
    pub has_api_key: bool,
    #[serde(default)]
    pub backends: BTreeMap<String, TtsBackendMeta>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct PairNote {
    #[serde(default)]
    pub id: i64,
    #[serde(default)]
    pub pair_key: String,
    #[serde(default)]
    pub category: String,
    #[serde(default)]
    pub note: String,
    #[serde(default)]
    pub source: String,
    #[serde(default)]
    pub updated_at: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct PairNotesResponse {
    #[serde(default)]
    pub pair_key: String,
    #[serde(default)]
    pub notes: Vec<PairNote>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct SavePairNoteRequest {
    #[serde(default)]
    pub category: String,
    #[serde(default)]
    pub note: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub note_id: Option<i64>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct SavePairNoteResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub note: PairNote,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct MinimalPairSide {
    #[serde(default)]
    pub text: String,
    #[serde(default)]
    pub reading: Option<String>,
    #[serde(default)]
    pub ipa: Option<String>,
    #[serde(default)]
    pub gloss: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct MinimalPair {
    #[serde(default)]
    pub id: Option<String>,
    #[serde(default)]
    pub pattern: String,
    #[serde(default)]
    pub a: MinimalPairSide,
    #[serde(default)]
    pub b: MinimalPairSide,
    #[serde(default)]
    pub contrast_note: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct MinimalPairsResponse {
    #[serde(default)]
    pub pack: String,
    #[serde(default)]
    pub minimal_pairs: Vec<MinimalPair>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq)]
pub struct PackVocabItem {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub rank: Option<i64>,
    #[serde(default)]
    pub word: String,
    #[serde(default)]
    pub reading: String,
    #[serde(default)]
    pub meaning: String,
    #[serde(default)]
    pub pos: Option<String>,
    #[serde(default)]
    pub tier: String,
    #[serde(default)]
    pub example: Option<String>,
    #[serde(default)]
    pub example_reading: Option<String>,
    #[serde(default)]
    pub zipf: Option<f64>,
    #[serde(default)]
    pub curated: Option<bool>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq)]
pub struct PackVocabResponse {
    #[serde(default)]
    pub pack: String,
    #[serde(default)]
    pub total: usize,
    #[serde(default)]
    pub items: Vec<PackVocabItem>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct ReadingPassage {
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub passage: String,
    #[serde(default)]
    pub reading: String,
    #[serde(default)]
    pub translation: String,
    #[serde(default)]
    pub target_vocab: Vec<String>,
    #[serde(default)]
    pub focus: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct ReadingHighlight {
    #[serde(default)]
    pub segment: String,
    #[serde(default)]
    pub issue: String,
    #[serde(default)]
    pub cue: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct TranslationPrompt {
    #[serde(default)]
    pub direction: String,
    #[serde(default)]
    pub source_text: String,
    #[serde(default)]
    pub reference_translation: String,
    #[serde(default)]
    pub target_vocab: Vec<String>,
    #[serde(default)]
    pub listening_only: bool,
    #[serde(default)]
    pub audio_wav_b64: String,
    #[serde(default)]
    pub audio_ms: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct TranslationGrade {
    #[serde(default)]
    pub accuracy: i64,
    #[serde(default)]
    pub naturalness: i64,
    #[serde(default)]
    pub missing_nuances: Vec<String>,
    #[serde(default)]
    pub better_translation: String,
}

// ---------------------------------------------------------------------------
// Navigation & UI Enums
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TabMode {
    Chat,
    Practice,
    Vocab,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PracticeSubMode {
    Pronunciation,
    Reading,
    Translator,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Overlay {
    Scenarios,
    Sessions,
    Progress,
    Settings,
}

// ---------------------------------------------------------------------------
// Typed Client Actions parsed from server `actions`
// ---------------------------------------------------------------------------

#[derive(Debug, Clone)]
pub enum ClientAction {
    StartDrill {
        drill_type: String,
        targets: Vec<String>,
        reading: String,
        romaji: String,
        reps: usize,
        focus: String,
        title: String,
        passage: String,
        translation: String,
        direction: String,
        listening_only: bool,
        items: Vec<TranslationPrompt>,
        target_vocab: Vec<String>,
    },
    StartScenario {
        scenario: Scenario,
    },
    StartFreeTalk {
        topic: String,
    },
    SetLevel {
        level: String,
    },
    PlayAudio {
        text: String,
        voice: String,
        speed: f32,
        audio_wav_b64: String,
        audio_ms: i64,
    },
    AdvanceDrillItem {
        target: String,
        reading: String,
        romaji: String,
        focus_hint: String,
    },
    RepeatDrillItem {
        slow_speed: f32,
        cue: String,
    },
    SetReadingPassage(ReadingPassage),
    HighlightReadingSegment(ReadingHighlight),
    NextTranslationPrompt(TranslationPrompt),
    GradeTranslation(TranslationGrade),
    NextVocabCard {
        word: String,
        prompt_style: String,
        card: Option<VocabCard>,
    },
    EndDrill {
        summary: String,
    },
}

fn str_field(v: &Value, key: &str) -> String {
    v.get(key).and_then(|x| x.as_str()).unwrap_or("").to_owned()
}

fn str_vec_field(v: &Value, key: &str) -> Vec<String> {
    v.get(key)
        .and_then(|x| x.as_array())
        .map(|arr| {
            arr.iter()
                .filter_map(|item| item.as_str().map(str::to_owned))
                .collect()
        })
        .unwrap_or_default()
}

impl ClientAction {
    pub fn from_value(v: &Value) -> Option<Self> {
        let kind = v.get("type")?.as_str()?;
        match kind {
            "start_drill" => {
                let items: Vec<TranslationPrompt> = v
                    .get("items")
                    .and_then(|x| serde_json::from_value(x.clone()).ok())
                    .unwrap_or_default();
                Some(Self::StartDrill {
                    drill_type: str_field(v, "drill_type"),
                    targets: str_vec_field(v, "targets"),
                    reading: str_field(v, "reading"),
                    romaji: str_field(v, "romaji"),
                    reps: v.get("reps").and_then(|x| x.as_u64()).unwrap_or(3) as usize,
                    focus: str_field(v, "focus"),
                    title: str_field(v, "title"),
                    passage: str_field(v, "passage"),
                    translation: str_field(v, "translation"),
                    direction: {
                        let d = str_field(v, "direction");
                        if d.is_empty() { "en_to_ja".to_owned() } else { d }
                    },
                    listening_only: v.get("listening_only").and_then(|x| x.as_bool()).unwrap_or(false),
                    items,
                    target_vocab: str_vec_field(v, "target_vocab"),
                })
            }
            "start_scenario" => {
                let scenario: Scenario = serde_json::from_value(v.get("scenario")?.clone()).ok()?;
                Some(Self::StartScenario { scenario })
            }
            "start_free_talk" => Some(Self::StartFreeTalk {
                topic: str_field(v, "topic"),
            }),
            "set_level" => {
                let level = str_field(v, "level");
                if level.is_empty() { None } else { Some(Self::SetLevel { level }) }
            }
            "play_audio" => Some(Self::PlayAudio {
                text: str_field(v, "text"),
                voice: str_field(v, "voice"),
                speed: v.get("speed").and_then(|x| x.as_f64()).unwrap_or(0.90) as f32,
                audio_wav_b64: str_field(v, "audio_wav_b64"),
                audio_ms: v.get("audio_ms").and_then(|x| x.as_i64()).unwrap_or(0),
            }),
            "advance_drill_item" => Some(Self::AdvanceDrillItem {
                target: str_field(v, "target"),
                reading: str_field(v, "reading"),
                romaji: str_field(v, "romaji"),
                focus_hint: str_field(v, "focus_hint"),
            }),
            "repeat_drill_item" => Some(Self::RepeatDrillItem {
                slow_speed: v.get("slow_speed").and_then(|x| x.as_f64()).unwrap_or(0.80) as f32,
                cue: str_field(v, "cue"),
            }),
            "set_reading_passage" => Some(Self::SetReadingPassage(ReadingPassage {
                title: str_field(v, "title"),
                passage: str_field(v, "passage"),
                reading: str_field(v, "reading"),
                translation: str_field(v, "translation"),
                target_vocab: str_vec_field(v, "target_vocab"),
                focus: str_field(v, "focus"),
            })),
            "highlight_reading_segment" => Some(Self::HighlightReadingSegment(ReadingHighlight {
                segment: str_field(v, "segment"),
                issue: str_field(v, "issue"),
                cue: str_field(v, "cue"),
            })),
            "next_translation_prompt" => Some(Self::NextTranslationPrompt(TranslationPrompt {
                direction: {
                    let d = str_field(v, "direction");
                    if d.is_empty() { "en_to_ja".to_owned() } else { d }
                },
                source_text: str_field(v, "source_text"),
                reference_translation: str_field(v, "reference_translation"),
                target_vocab: str_vec_field(v, "target_vocab"),
                listening_only: v.get("listening_only").and_then(|x| x.as_bool()).unwrap_or(false),
                audio_wav_b64: str_field(v, "audio_wav_b64"),
                audio_ms: v.get("audio_ms").and_then(|x| x.as_i64()).unwrap_or(0),
            })),
            "grade_translation" => Some(Self::GradeTranslation(TranslationGrade {
                accuracy: v.get("accuracy").and_then(|x| x.as_i64()).unwrap_or(0),
                naturalness: v.get("naturalness").and_then(|x| x.as_i64()).unwrap_or(0),
                missing_nuances: str_vec_field(v, "missing_nuances"),
                better_translation: str_field(v, "better_translation"),
            })),
            "next_vocab_card" => {
                let card = v
                    .get("card")
                    .filter(|c| c.is_object())
                    .and_then(|c| serde_json::from_value::<VocabCard>(c.clone()).ok());
                Some(Self::NextVocabCard {
                    word: str_field(v, "word"),
                    prompt_style: str_field(v, "prompt_style"),
                    card,
                })
            }
            "end_drill" => Some(Self::EndDrill {
                summary: str_field(v, "summary"),
            }),
            _ => None,
        }
    }

    pub fn parse_all(values: &[Value]) -> Vec<Self> {
        values.iter().filter_map(Self::from_value).collect()
    }
}

// ---------------------------------------------------------------------------
// Settings & XDG persistence
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Settings {
    #[serde(default = "default_server")]
    pub server_url: String,
    #[serde(default = "default_voice")]
    pub voice: String,
    #[serde(default = "default_true")]
    pub autoplay: bool,
    #[serde(default = "default_level")]
    pub level: String,
    #[serde(default)]
    pub api_token: String,
}

pub fn default_server() -> String {
    std::env::var("KOTOBA_SERVER").unwrap_or_else(|_| "http://127.0.0.1:8765".to_owned())
}

pub fn default_voice() -> String {
    "jf_alpha".to_owned()
}

pub fn default_true() -> bool {
    true
}

pub fn default_level() -> String {
    "N5".to_owned()
}

impl Default for Settings {
    fn default() -> Self {
        Self {
            server_url: default_server(),
            voice: default_voice(),
            autoplay: true,
            level: default_level(),
            api_token: std::env::var("KOTOBA_API_TOKEN").unwrap_or_default(),
        }
    }
}

pub fn settings_path() -> PathBuf {
    let base = std::env::var_os("XDG_CONFIG_HOME")
        .map(PathBuf::from)
        .or_else(|| std::env::var_os("HOME").map(|h| PathBuf::from(h).join(".config")))
        .unwrap_or_else(|| PathBuf::from("."));
    base.join("kotoba/settings.json")
}

pub fn history_path() -> PathBuf {
    settings_path().with_file_name("history.json")
}

pub fn load_history() -> Vec<ChatItem> {
    std::fs::read(history_path())
        .ok()
        .and_then(|b| serde_json::from_slice(&b).ok())
        .unwrap_or_default()
}

pub fn save_history(items: &[ChatItem]) -> Result<(), String> {
    let path = history_path();
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).map_err(|e| format!("Can't create history folder: {e}"))?;
    }
    let json = serde_json::to_vec(items).map_err(|e| format!("Can't encode history: {e}"))?;
    std::fs::write(path, json).map_err(|e| format!("Can't save history: {e}"))
}

pub fn load_settings() -> Settings {
    std::fs::read(settings_path())
        .ok()
        .and_then(|b| serde_json::from_slice(&b).ok())
        .unwrap_or_default()
}

pub fn save_settings(s: &Settings) -> Result<(), String> {
    let path = settings_path();
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).map_err(|e| format!("Can't create settings folder: {e}"))?;
    }
    let json = serde_json::to_vec_pretty(s).map_err(|e| format!("Can't encode settings: {e}"))?;
    std::fs::write(path, json).map_err(|e| format!("Can't save settings: {e}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn deserialize_packs_response_and_tts_config() {
        let packs_json = json!({
            "source_lang": "en",
            "target_lang": "ja",
            "packs": [
                {
                    "code": "ja",
                    "native_name": "日本語",
                    "english_name": "Japanese",
                    "script": "japanese",
                    "rtl": false,
                    "tiers": ["N5", "N4", "N3", "N2", "N1"],
                    "default_tier": "N5",
                    "tts_voices": ["jf_alpha", "jm_kumo"],
                    "whisper_lang": "ja"
                },
                {
                    "code": "ar",
                    "native_name": "العربية",
                    "english_name": "Arabic",
                    "script": "arabic",
                    "rtl": true,
                    "tiers": ["A1", "A2", "B1", "B2"],
                    "default_tier": "A1",
                    "tts_voices": ["ar_voice"],
                    "whisper_lang": "ar"
                }
            ]
        });
        let parsed_packs: PacksResponse = serde_json::from_value(packs_json).unwrap();
        assert_eq!(parsed_packs.source_lang, "en");
        assert_eq!(parsed_packs.target_lang, "ja");
        assert_eq!(parsed_packs.packs.len(), 2);
        assert_eq!(parsed_packs.packs[0].code, "ja");
        assert_eq!(parsed_packs.packs[0].tiers, vec!["N5", "N4", "N3", "N2", "N1"]);
        assert_eq!(parsed_packs.packs[0].tts_voices, vec!["jf_alpha", "jm_kumo"]);
        assert!(!parsed_packs.packs[0].rtl);
        assert!(parsed_packs.packs[1].rtl);
        assert_eq!(parsed_packs.packs[1].whisper_lang, "ar");

        let tts_json = json!({
            "backend": "qwen3_tts",
            "base_url": "http://127.0.0.1:8880/v1",
            "model": "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice",
            "voice": "Vivian",
            "api_key": "sk-***",
            "has_api_key": true,
            "backends": {
                "kokoro": {
                    "label": "Kokoro-82M (Local)",
                    "languages": ["ja", "en"],
                    "default_url": "",
                    "default_model": "hexgrad/Kokoro-82M",
                    "default_voice": "jf_alpha",
                    "notes": "Fast local TTS."
                },
                "qwen3_tts": {
                    "label": "Qwen3-TTS",
                    "languages": ["ja", "en", "zh"],
                    "default_url": "http://127.0.0.1:8880/v1",
                    "default_model": "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice",
                    "default_voice": "Vivian",
                    "notes": "High naturalness."
                }
            }
        });
        let parsed_tts: TtsConfig = serde_json::from_value(tts_json).unwrap();
        assert_eq!(parsed_tts.backend, "qwen3_tts");
        assert_eq!(parsed_tts.base_url, "http://127.0.0.1:8880/v1");
        assert_eq!(parsed_tts.voice, "Vivian");
        assert!(parsed_tts.has_api_key);
        assert_eq!(parsed_tts.backends.len(), 2);
        assert_eq!(parsed_tts.backends["kokoro"].default_voice, "jf_alpha");
        assert_eq!(parsed_tts.backends["qwen3_tts"].languages, vec!["ja", "en", "zh"]);
    }

    #[test]
    fn deserialize_pair_notes_minimal_pairs_and_pack_vocab() {
        let notes_json = json!({
            "pair_key": "en->ja",
            "notes": [
                {
                    "id": 42,
                    "pair_key": "en->ja",
                    "category": "pronunciation_cue",
                    "note": "Keep long vowels twice as long as short vowels.",
                    "source": "tutor",
                    "updated_at": "2026-01-10T12:00:00Z"
                },
                {
                    "id": 43,
                    "pair_key": "en->ja",
                    "category": "custom",
                    "note": "Practice polite keigo phrases before work.",
                    "source": "user",
                    "updated_at": null
                }
            ]
        });
        let parsed_notes: PairNotesResponse = serde_json::from_value(notes_json).unwrap();
        assert_eq!(parsed_notes.pair_key, "en->ja");
        assert_eq!(parsed_notes.notes.len(), 2);
        assert_eq!(parsed_notes.notes[0].id, 42);
        assert_eq!(parsed_notes.notes[0].category, "pronunciation_cue");
        assert_eq!(parsed_notes.notes[0].source, "tutor");
        assert_eq!(
            parsed_notes.notes[0].updated_at.as_deref(),
            Some("2026-01-10T12:00:00Z")
        );
        assert_eq!(parsed_notes.notes[1].source, "user");
        assert!(parsed_notes.notes[1].updated_at.is_none());

        let mp_json = json!({
            "pack": "ja",
            "minimal_pairs": [
                {
                    "id": "ja-mp-1",
                    "pattern": "long_vowel",
                    "a": {
                        "text": "おばさん",
                        "reading": "おばさん",
                        "ipa": "obasaɴ",
                        "gloss": "aunt"
                    },
                    "b": {
                        "text": "おばあさん",
                        "reading": "おばあさん",
                        "ipa": "obaːsaɴ",
                        "gloss": "grandmother"
                    },
                    "contrast_note": "Hold the 'a' for two morae."
                }
            ]
        });
        let parsed_mp: MinimalPairsResponse = serde_json::from_value(mp_json).unwrap();
        assert_eq!(parsed_mp.pack, "ja");
        assert_eq!(parsed_mp.minimal_pairs.len(), 1);
        assert_eq!(parsed_mp.minimal_pairs[0].id.as_deref(), Some("ja-mp-1"));
        assert_eq!(parsed_mp.minimal_pairs[0].pattern, "long_vowel");
        assert_eq!(parsed_mp.minimal_pairs[0].a.text, "おばさん");
        assert_eq!(parsed_mp.minimal_pairs[0].b.text, "おばあさん");
        assert_eq!(parsed_mp.minimal_pairs[0].b.gloss.as_deref(), Some("grandmother"));
        assert_eq!(
            parsed_mp.minimal_pairs[0].contrast_note.as_deref(),
            Some("Hold the 'a' for two morae.")
        );

        let vocab_json = json!({
            "pack": "ja",
            "total": 1200,
            "items": [
                {
                    "id": "ja-v-1",
                    "rank": 1,
                    "word": "する",
                    "reading": "する",
                    "meaning": "to do",
                    "pos": "verb",
                    "tier": "N5",
                    "example": "毎日勉強する。",
                    "example_reading": "まいにちべんきょうする。",
                    "zipf": 6.42,
                    "curated": true
                }
            ]
        });
        let parsed_vocab: PackVocabResponse = serde_json::from_value(vocab_json).unwrap();
        assert_eq!(parsed_vocab.pack, "ja");
        assert_eq!(parsed_vocab.total, 1200);
        assert_eq!(parsed_vocab.items.len(), 1);
        assert_eq!(parsed_vocab.items[0].rank, Some(1));
        assert_eq!(parsed_vocab.items[0].word, "する");
        assert_eq!(parsed_vocab.items[0].tier, "N5");
        assert_eq!(parsed_vocab.items[0].zipf, Some(6.42));
        assert_eq!(parsed_vocab.items[0].curated, Some(true));
    }
}
