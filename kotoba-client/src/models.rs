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

pub type TeacherReply = TeacherMsg;

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct ChatRequest {
    #[serde(default)]
    pub messages: Vec<Value>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub scenario: Option<Value>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub session_id: Option<String>,
    #[serde(default)]
    pub mode: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub active_drill_summary: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub feedback_mode: Option<String>,
    #[serde(default)]
    pub speak: bool,
    #[serde(default)]
    pub voice: String,
    #[serde(default)]
    pub temperature: f32,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct SpeechChatRequest {
    #[serde(default)]
    pub audio_b64: String,
    #[serde(default)]
    pub messages: Vec<Value>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub scenario: Option<Value>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub session_id: Option<String>,
    #[serde(default)]
    pub mode: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub active_drill_summary: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub feedback_mode: Option<String>,
    #[serde(default)]
    pub speak: bool,
    #[serde(default)]
    pub voice: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub target: Option<String>,
    #[serde(default)]
    pub level: String,
    #[serde(default)]
    pub temperature: f32,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct SessionDebriefResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub session_id: String,
    #[serde(default)]
    pub debrief: TeacherReply,
    #[serde(default)]
    pub tool_events: Vec<ToolEvent>,
    #[serde(default)]
    pub actions: Vec<Value>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq)]
pub struct HvptQuizResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub pack: String,
    #[serde(default)]
    pub pattern: String,
    #[serde(default)]
    pub correct_side: String,
    #[serde(default)]
    pub voice: String,
    #[serde(default)]
    pub speed: f32,
    #[serde(default)]
    pub audio_wav_b64: String,
    #[serde(default)]
    pub audio_ms: u32,
    #[serde(default)]
    pub tts_error: String,
    #[serde(default)]
    pub a: MinimalPairSide,
    #[serde(default)]
    pub b: MinimalPairSide,
    #[serde(default)]
    pub contrast_note: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct ClozeCardResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub card_id: String,
    #[serde(default)]
    pub word: String,
    #[serde(default)]
    pub reading: String,
    #[serde(default)]
    pub meaning: String,
    #[serde(default)]
    pub level: String,
    #[serde(default)]
    pub prompt_sentence: String,
    #[serde(default)]
    pub full_sentence: String,
    #[serde(default)]
    pub answer: String,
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

pub type ProgressResponse = LearnerProgress;

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct CatchUpRequest {
    #[serde(default)]
    pub background: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct CatchUpResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub summary: TeacherReply,
    #[serde(default)]
    pub level: String,
    #[serde(default)]
    pub tool_events: Vec<ToolEvent>,
    #[serde(default)]
    pub actions: Vec<Value>,
    #[serde(default)]
    pub profile: Option<ProgressResponse>,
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
    std::env::var("KOTOBA_SERVER").unwrap_or_else(|_| "http://127.0.0.1:18472".to_owned())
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

    #[test]
    fn deserialize_sla_debrief_hvpt_and_cloze() {
        let debrief_json = json!({
            "ok": true,
            "session_id": "sess-123",
            "debrief": {
                "reply": "Great flow! You kept the conversation moving naturally.",
                "corrections": [
                    {
                        "you_said": "駅に行きますました",
                        "better": "駅に行きました",
                        "why": "Use past polite ました instead of combining ます and ました."
                    }
                ],
                "tip": "Try a 2-minute past-tense verb drill next."
            },
            "tool_events": [
                { "tool": "log_error", "label": "Logged weak spot" }
            ],
            "actions": [
                { "type": "end_drill", "summary": "Debrief complete" }
            ]
        });
        let debrief: SessionDebriefResponse = serde_json::from_value(debrief_json).unwrap();
        assert!(debrief.ok);
        assert_eq!(debrief.session_id, "sess-123");
        assert!(debrief.debrief.reply.contains("Great flow"));
        assert_eq!(debrief.debrief.corrections.len(), 1);
        assert_eq!(debrief.debrief.corrections[0].better, "駅に行きました");
        assert_eq!(debrief.tool_events.len(), 1);
        assert_eq!(debrief.actions.len(), 1);

        let hvpt_json = json!({
            "ok": true,
            "pack": "ja",
            "pattern": "long_vowel",
            "correct_side": "b",
            "voice": "jf_alpha",
            "speed": 0.85,
            "audio_wav_b64": "UklGRg==",
            "audio_ms": 620,
            "tts_error": "",
            "a": { "text": "おばさん", "reading": "おばさん", "gloss": "aunt" },
            "b": { "text": "おばあさん", "reading": "おばあさん", "gloss": "grandmother" },
            "contrast_note": "Hold the long vowel for two morae."
        });
        let hvpt: HvptQuizResponse = serde_json::from_value(hvpt_json).unwrap();
        assert!(hvpt.ok);
        assert_eq!(hvpt.pack, "ja");
        assert_eq!(hvpt.pattern, "long_vowel");
        assert_eq!(hvpt.correct_side, "b");
        assert_eq!(hvpt.audio_ms, 620);
        assert_eq!(hvpt.a.text, "おばさん");
        assert_eq!(hvpt.b.text, "おばあさん");
        assert_eq!(hvpt.contrast_note, "Hold the long vowel for two morae.");

        let cloze_json = json!({
            "ok": true,
            "card_id": "v-42",
            "word": "勉強",
            "reading": "べんきょう",
            "meaning": "study",
            "level": "N5",
            "prompt_sentence": "毎日日本語を____します。",
            "full_sentence": "毎日日本語を勉強します。",
            "answer": "勉強"
        });
        let cloze: ClozeCardResponse = serde_json::from_value(cloze_json).unwrap();
        assert!(cloze.ok);
        assert_eq!(cloze.card_id, "v-42");
        assert_eq!(cloze.word, "勉強");
        assert_eq!(cloze.prompt_sentence, "毎日日本語を____します。");
        assert_eq!(cloze.answer, "勉強");

        let req = ChatRequest {
            feedback_mode: Some("flow".to_owned()),
            ..Default::default()
        };
        let req_val = serde_json::to_value(&req).unwrap();
        assert_eq!(req_val["feedback_mode"], "flow");

        let req_none = SpeechChatRequest::default();
        let req_none_val = serde_json::to_value(&req_none).unwrap();
        assert!(req_none_val.get("feedback_mode").is_none());
    }

    #[test]
    fn deserialize_catchup_response() {
        let req = CatchUpRequest {
            background: "Passed N4, finished Genki II, struggle with keigo".to_owned(),
        };
        let req_val = serde_json::to_value(&req).unwrap();
        assert_eq!(
            req_val["background"],
            "Passed N4, finished Genki II, struggle with keigo"
        );

        let catchup_json = json!({
            "ok": true,
            "summary": {
                "reply": "Calibrated your level to N3 and marked N5–N4 core vocab as known.",
                "tip": "Let's start with polite keigo roleplays."
            },
            "level": "N3",
            "tool_events": [
                { "tool": "set_level", "label": "Level → N3" },
                { "tool": "mark_known_up_to_tier", "label": "Marked N4 known" },
                { "tool": "log_error", "label": "Logged keigo" }
            ],
            "actions": [
                { "type": "set_level", "level": "N3" }
            ],
            "profile": {
                "level": "N3",
                "default_voice": "jf_alpha",
                "vocab": {
                    "total": 120,
                    "new": 0,
                    "due": 5,
                    "learning": 10,
                    "mastered": 105
                },
                "errors": [
                    {
                        "id": 7,
                        "category": "grammar",
                        "pattern": "keigo",
                        "count": 1,
                        "resolved": false
                    }
                ]
            }
        });
        let parsed: CatchUpResponse = serde_json::from_value(catchup_json).unwrap();
        assert!(parsed.ok);
        assert_eq!(parsed.level, "N3");
        assert!(parsed.summary.reply.contains("Calibrated"));
        assert_eq!(parsed.summary.tip, "Let's start with polite keigo roleplays.");
        assert_eq!(parsed.tool_events.len(), 3);
        assert_eq!(parsed.tool_events[0].tool, "set_level");
        assert_eq!(parsed.actions.len(), 1);
        let prof = parsed.profile.expect("profile should be present");
        assert_eq!(prof.level, "N3");
        assert_eq!(prof.vocab.mastered, 105);
        assert_eq!(prof.errors.len(), 1);
        assert_eq!(prof.errors[0].pattern, "keigo");
    }
}
