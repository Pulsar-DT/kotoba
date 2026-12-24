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
    pub ipa: String,
    #[serde(default)]
    pub score: Option<i64>,
    #[serde(default)]
    pub kana_score: i64,
    #[serde(default)]
    pub start_ms: Option<i64>,
    #[serde(default)]
    pub end_ms: Option<i64>,
    #[serde(default)]
    pub center_ms: Option<i64>,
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

pub type PronunciationReport = PronResult;

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq)]
pub struct PhonemeBar {
    #[serde(default)]
    pub phoneme: String,
    #[serde(default)]
    pub expected: String,
    #[serde(default)]
    pub confidence: f64,
    #[serde(default)]
    pub duration_ms: Option<f64>,
    #[serde(default)]
    pub status: String,
}

impl PronResult {
    /// Extract normalized per-phoneme/mora bars for acoustic heatmaps and F0/mora timing displays.
    pub fn phoneme_bars(&self) -> Vec<PhonemeBar> {
        let base_mora = if self.fluency.base_mora_ms > 0 {
            Some(self.fluency.base_mora_ms as f64)
        } else {
            None
        };
        self.mora
            .iter()
            .map(|m| {
                let phoneme = if !m.ipa.is_empty() {
                    m.ipa.clone()
                } else if !m.kana.is_empty() {
                    m.kana.clone()
                } else {
                    m.romaji.clone()
                };
                let expected = if !m.romaji.is_empty() {
                    m.romaji.clone()
                } else if !m.kana.is_empty() {
                    m.kana.clone()
                } else {
                    phoneme.clone()
                };
                let raw_score = m.score.unwrap_or(m.kana_score).clamp(0, 100);
                let confidence = (raw_score as f64 / 100.0).clamp(0.0, 1.0);
                let duration_ms = match (m.start_ms, m.end_ms) {
                    (Some(s), Some(e)) if e >= s => Some((e - s) as f64),
                    _ => base_mora.map(|b| {
                        if m.flags.iter().any(|f| f == "long") {
                            b * 2.0
                        } else {
                            b
                        }
                    }),
                };
                let status = if m.issue.is_some() || raw_score < 60 {
                    "error".to_owned()
                } else if raw_score < 80 {
                    "warn".to_owned()
                } else {
                    "good".to_owned()
                };
                PhonemeBar {
                    phoneme,
                    expected,
                    confidence,
                    duration_ms,
                    status,
                }
            })
            .collect()
    }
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

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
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

pub type WeakSpot = ErrorPattern;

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
// Tokenization, Daily Plan, Onboarding, Grammar Milestones, Immersion & Import
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct TokenSpan {
    #[serde(default)]
    pub surface: String,
    #[serde(default)]
    pub lemma: String,
    #[serde(default)]
    pub reading: String,
    #[serde(default)]
    pub ipa: String,
    #[serde(default)]
    pub meaning: String,
    #[serde(default)]
    pub pos: String,
    #[serde(default)]
    pub tier: String,
    #[serde(default)]
    pub in_deck: bool,
    #[serde(default)]
    pub known: bool,
    #[serde(default)]
    pub is_punct: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct TokenizeResponse {
    #[serde(default)]
    pub tokens: Vec<TokenSpan>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct StreakStats {
    #[serde(default)]
    pub streak_days: i64,
    #[serde(default)]
    pub today_minutes: i64,
    #[serde(default)]
    pub today_reviews: i64,
    #[serde(default)]
    pub today_turns: i64,
    #[serde(default)]
    pub today_drills: i64,
    #[serde(default)]
    pub active_days_30d: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct GrammarMilestone {
    #[serde(default)]
    pub pattern_id: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub tier: String,
    #[serde(default)]
    pub description: String,
    #[serde(default)]
    pub example: String,
    #[serde(default)]
    pub status: String,
    #[serde(default)]
    pub practice_count: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct GrammarMilestonesResponse {
    #[serde(default)]
    pub pair: String,
    #[serde(default)]
    pub milestones: Vec<GrammarMilestone>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct DailyPlan {
    #[serde(default)]
    pub onboarding_completed: bool,
    #[serde(default)]
    pub streak: StreakStats,
    #[serde(default)]
    pub due_vocab_count: i64,
    #[serde(default)]
    pub top_weak_spot: Option<WeakSpot>,
    #[serde(default)]
    pub suggested_scenario: Option<Scenario>,
    #[serde(default)]
    pub suggested_grammar: Option<GrammarMilestone>,
    #[serde(default)]
    pub estimated_minutes: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct OnboardingRequest {
    #[serde(default)]
    pub source_lang: String,
    #[serde(default)]
    pub target_lang: String,
    #[serde(default)]
    pub level: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub catchup_text: Option<String>,
    #[serde(default)]
    pub seed_starter: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct OnboardingResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub source_lang: String,
    #[serde(default)]
    pub target_lang: String,
    #[serde(default)]
    pub level: String,
    #[serde(default)]
    pub seeded_vocab: i64,
    #[serde(default)]
    pub catchup_summary: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq)]
pub struct ImmersionResponse {
    #[serde(default)]
    pub tokens: Vec<TokenSpan>,
    #[serde(default)]
    pub total_words: i64,
    #[serde(default)]
    pub known_words: i64,
    #[serde(default)]
    pub in_deck_words: i64,
    #[serde(default)]
    pub known_pct: f64,
    #[serde(default)]
    pub recommended_vocab: Vec<PackVocabItem>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct ImportVocabResponse {
    #[serde(default)]
    pub imported: i64,
    #[serde(default)]
    pub skipped: i64,
    #[serde(default)]
    pub total: i64,
}

// ---------------------------------------------------------------------------
// v0.0.5 Models: Auth, Two-Tier Dictionaries, Multi-Mode SRS, Prosody,
// Immersion Library & Subtitles, Curriculum & Script, Mistakes & Journal
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct AuthUser {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub username: String,
    #[serde(default)]
    pub display_name: String,
    #[serde(default)]
    pub is_admin: bool,
    #[serde(default)]
    pub is_active: bool,
    #[serde(default)]
    pub created_at: String,
    #[serde(default)]
    pub last_login_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct AuthStatusResponse {
    #[serde(default)]
    pub auth_enabled: bool,
    #[serde(default)]
    pub has_users: bool,
    #[serde(default)]
    pub signup_mode: String,
    #[serde(default)]
    pub authenticated: bool,
    #[serde(default)]
    pub user: Option<AuthUser>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct AuthTokenResponse {
    #[serde(default)]
    pub token: String,
    #[serde(default)]
    pub expires_at: String,
    #[serde(default)]
    pub user: AuthUser,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct InviteCode {
    #[serde(default)]
    pub code: String,
    #[serde(default)]
    pub created_by: String,
    #[serde(default)]
    pub max_uses: u32,
    #[serde(default)]
    pub uses: u32,
    #[serde(default)]
    pub expires_at: String,
    #[serde(default)]
    pub created_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct AuthInvitesResponse {
    #[serde(default)]
    pub invites: Vec<InviteCode>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct AuthUsersResponse {
    #[serde(default)]
    pub users: Vec<AuthUser>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct DictionaryStatus {
    #[serde(default)]
    pub lang: String,
    #[serde(default)]
    pub common_count: usize,
    #[serde(default)]
    pub full_installed: bool,
    #[serde(default)]
    pub full_count: usize,
    #[serde(default)]
    pub full_forms_count: usize,
    #[serde(default)]
    pub full_size_bytes: u64,
    #[serde(default)]
    pub full_source: String,
    #[serde(default)]
    pub installing: bool,
    #[serde(default)]
    pub install_status: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct DictionariesResponse {
    #[serde(default)]
    pub dictionaries: Vec<DictionaryStatus>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct SrsStudyCard {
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
    pub context_sentence: String,
    #[serde(default)]
    pub context_source: String,
    #[serde(default)]
    pub cloze_sentence: String,
    #[serde(default)]
    pub audio_b64: String,
    #[serde(default)]
    pub level: String,
    #[serde(default)]
    pub mode: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct SrsQueueResponse {
    #[serde(default)]
    pub mode: String,
    #[serde(default)]
    pub cards: Vec<SrsStudyCard>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq)]
pub struct WeakPhoneme {
    #[serde(default)]
    pub phoneme: String,
    #[serde(default)]
    pub attempts: u32,
    #[serde(default)]
    pub errors: u32,
    #[serde(default)]
    pub error_rate: f32,
    #[serde(default)]
    pub avg_confidence: f32,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct WeakPhonemesResponse {
    #[serde(default)]
    pub lang: String,
    #[serde(default)]
    pub weak_phonemes: Vec<WeakPhoneme>,
    #[serde(default)]
    pub drill: Value,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq)]
pub struct PitchCompareResponse {
    #[serde(default)]
    pub score: f32,
    #[serde(default)]
    pub ref_contour: Vec<Option<f32>>,
    #[serde(default)]
    pub user_contour: Vec<Option<f32>>,
    #[serde(default)]
    pub ref_duration_ms: u32,
    #[serde(default)]
    pub user_duration_ms: u32,
    #[serde(default)]
    pub pace_ratio: f32,
    #[serde(default)]
    pub feedback: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq)]
pub struct LibraryItemSummary {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub lang: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub source_type: String,
    #[serde(default)]
    pub known_pct: f32,
    #[serde(default)]
    pub word_count: usize,
    #[serde(default)]
    pub read_progress: f32,
    #[serde(default)]
    pub preview: String,
    #[serde(default)]
    pub created_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq)]
pub struct LibraryItem {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub lang: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub source_type: String,
    #[serde(default)]
    pub text: String,
    #[serde(default)]
    pub known_pct: f32,
    #[serde(default)]
    pub word_count: usize,
    #[serde(default)]
    pub read_progress: f32,
    #[serde(default)]
    pub created_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq)]
pub struct LibraryListResponse {
    #[serde(default)]
    pub items: Vec<LibraryItemSummary>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct SubtitleCandidate {
    #[serde(default)]
    pub start_ms: u64,
    #[serde(default)]
    pub end_ms: u64,
    #[serde(default)]
    pub sentence: String,
    #[serde(default)]
    pub target_word: String,
    #[serde(default)]
    pub lemma: String,
    #[serde(default)]
    pub reading: String,
    #[serde(default)]
    pub ipa: String,
    #[serde(default)]
    pub meaning: String,
    #[serde(default)]
    pub pos: String,
    #[serde(default)]
    pub unknown_count: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq)]
pub struct SubtitleMineResponse {
    #[serde(default)]
    pub total_cues: usize,
    #[serde(default)]
    pub i_plus_one_count: usize,
    #[serde(default)]
    pub known_pct: f32,
    #[serde(default)]
    pub candidates: Vec<SubtitleCandidate>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct UnitVocabItem {
    #[serde(default)]
    pub word: String,
    #[serde(default)]
    pub reading: String,
    #[serde(default)]
    pub meaning: String,
    #[serde(default)]
    pub known: bool,
    #[serde(default)]
    pub in_deck: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct UnitGrammarItem {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub status: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct UnitScenarioRef {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub title: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq)]
pub struct CurriculumUnit {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub unit_number: usize,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub subtitle: String,
    #[serde(default)]
    pub tier: String,
    #[serde(default)]
    pub vocab: Vec<UnitVocabItem>,
    #[serde(default)]
    pub grammar: Vec<UnitGrammarItem>,
    #[serde(default)]
    pub boss_scenario: Option<UnitScenarioRef>,
    #[serde(default)]
    pub progress_pct: f32,
    #[serde(default)]
    pub unlocked: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq)]
pub struct CurriculumUnitsResponse {
    #[serde(default)]
    pub lang: String,
    #[serde(default)]
    pub units: Vec<CurriculumUnit>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct ScriptCharItem {
    #[serde(rename = "char", default)]
    pub char_str: String,
    #[serde(default)]
    pub romanization: String,
    #[serde(default)]
    pub ipa: String,
    #[serde(default)]
    pub group: String,
    #[serde(default)]
    pub example: String,
    #[serde(default)]
    pub example_meaning: String,
    #[serde(default)]
    pub mastered: bool,
    #[serde(default)]
    pub attempts: u32,
    #[serde(default)]
    pub correct: u32,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct ScriptDeckResponse {
    #[serde(default)]
    pub lang: String,
    #[serde(default)]
    pub script_name: String,
    #[serde(default)]
    pub groups: Vec<String>,
    #[serde(default)]
    pub items: Vec<ScriptCharItem>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct ScriptQuizQuestion {
    #[serde(rename = "char", default)]
    pub char_str: String,
    #[serde(default)]
    pub prompt: String,
    #[serde(default)]
    pub answer: String,
    #[serde(default)]
    pub options: Vec<String>,
    #[serde(default)]
    pub ipa: String,
    #[serde(default)]
    pub example: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct ScriptQuizResponse {
    #[serde(default)]
    pub lang: String,
    #[serde(default)]
    pub questions: Vec<ScriptQuizQuestion>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct MistakeItem {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub lang: String,
    #[serde(default)]
    pub session_id: String,
    #[serde(default)]
    pub user_said: String,
    #[serde(default)]
    pub natural_phrasing: String,
    #[serde(default)]
    pub explanation: String,
    #[serde(default)]
    pub category: String,
    #[serde(default)]
    pub mastered: bool,
    #[serde(default)]
    pub created_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct MistakesResponse {
    #[serde(default)]
    pub mistakes: Vec<MistakeItem>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct JournalEntry {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub lang: String,
    #[serde(default)]
    pub prompt: String,
    #[serde(default)]
    pub user_text: String,
    #[serde(default)]
    pub corrected_text: String,
    #[serde(default)]
    pub feedback: Value,
    #[serde(default)]
    pub created_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct JournalListResponse {
    #[serde(default)]
    pub entries: Vec<JournalEntry>,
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

    #[test]
    fn deserialize_viability_upgrade_models_and_phoneme_bars() {
        let tok_json = json!({
            "tokens": [
                {
                    "surface": "食べました",
                    "lemma": "食べる",
                    "reading": "たべました",
                    "ipa": "tabemaɕita",
                    "meaning": "to eat",
                    "pos": "verb",
                    "tier": "N5",
                    "in_deck": true,
                    "known": false,
                    "is_punct": false
                },
                {
                    "surface": "。",
                    "lemma": "。",
                    "reading": "",
                    "ipa": "",
                    "meaning": "",
                    "pos": "punct",
                    "tier": "",
                    "in_deck": false,
                    "known": false,
                    "is_punct": true
                }
            ]
        });
        let tok: TokenizeResponse = serde_json::from_value(tok_json).unwrap();
        assert_eq!(tok.tokens.len(), 2);
        assert_eq!(tok.tokens[0].lemma, "食べる");
        assert!(tok.tokens[0].in_deck);
        assert!(!tok.tokens[0].known);
        assert!(tok.tokens[1].is_punct);

        let plan_json = json!({
            "onboarding_completed": true,
            "streak": {
                "streak_days": 5,
                "today_minutes": 14,
                "today_reviews": 12,
                "today_turns": 6,
                "today_drills": 2,
                "active_days_30d": 18
            },
            "due_vocab_count": 9,
            "top_weak_spot": {
                "id": 3,
                "category": "pronunciation",
                "pattern": "long_vowel",
                "severity": "high",
                "count": 4,
                "resolved": false
            },
            "suggested_scenario": {
                "id": 1,
                "title_ja": "カフェで注文",
                "en": "Ordering at a cafe",
                "level": "N5"
            },
            "suggested_grammar": {
                "pattern_id": "ja-te-form",
                "title": "て-form requests",
                "tier": "N5",
                "description": "Polite requests with 〜てください",
                "example": "少し待ってください。",
                "status": "learning",
                "practice_count": 2
            },
            "estimated_minutes": 10
        });
        let plan: DailyPlan = serde_json::from_value(plan_json).unwrap();
        assert!(plan.onboarding_completed);
        assert_eq!(plan.streak.streak_days, 5);
        assert_eq!(plan.due_vocab_count, 9);
        assert_eq!(plan.top_weak_spot.as_ref().unwrap().pattern, "long_vowel");
        assert_eq!(plan.suggested_scenario.as_ref().unwrap().id, 1);
        assert_eq!(plan.suggested_grammar.as_ref().unwrap().pattern_id, "ja-te-form");
        assert_eq!(plan.estimated_minutes, 10);

        let onb_req = OnboardingRequest {
            source_lang: "en".to_owned(),
            target_lang: "ja".to_owned(),
            level: "N4".to_owned(),
            catchup_text: Some("Finished Genki I".to_owned()),
            seed_starter: true,
        };
        let onb_req_v = serde_json::to_value(&onb_req).unwrap();
        assert_eq!(onb_req_v["target_lang"], "ja");
        assert_eq!(onb_req_v["catchup_text"], "Finished Genki I");
        assert_eq!(onb_req_v["seed_starter"], true);

        let onb_resp: OnboardingResponse = serde_json::from_value(json!({
            "ok": true,
            "source_lang": "en",
            "target_lang": "ja",
            "level": "N4",
            "seeded_vocab": 40,
            "catchup_summary": "Ready at N4!"
        }))
        .unwrap();
        assert!(onb_resp.ok);
        assert_eq!(onb_resp.seeded_vocab, 40);

        let gm_resp: GrammarMilestonesResponse = serde_json::from_value(json!({
            "pair": "en->ja",
            "milestones": [
                {
                    "pattern_id": "ja-wa-ga",
                    "title": "は vs が",
                    "tier": "N5",
                    "description": "Topic vs subject marker",
                    "example": "私は学生です。",
                    "status": "mastered",
                    "practice_count": 7
                }
            ]
        }))
        .unwrap();
        assert_eq!(gm_resp.pair, "en->ja");
        assert_eq!(gm_resp.milestones.len(), 1);
        assert_eq!(gm_resp.milestones[0].status, "mastered");

        let imm: ImmersionResponse = serde_json::from_value(json!({
            "tokens": [],
            "total_words": 20,
            "known_words": 15,
            "in_deck_words": 17,
            "known_pct": 75.0,
            "recommended_vocab": [
                { "id": "ja-1", "word": "図書館", "reading": "としょかん", "meaning": "library", "tier": "N5" }
            ]
        }))
        .unwrap();
        assert_eq!(imm.total_words, 20);
        assert_eq!(imm.known_pct, 75.0);
        assert_eq!(imm.recommended_vocab.len(), 1);

        let imp: ImportVocabResponse = serde_json::from_value(json!({
            "imported": 12,
            "skipped": 3,
            "total": 15
        }))
        .unwrap();
        assert_eq!(imp.imported, 12);
        assert_eq!(imp.skipped, 3);
        assert_eq!(imp.total, 15);

        let report: PronunciationReport = serde_json::from_value(json!({
            "score": 82,
            "mora": [
                { "kana": "お", "romaji": "o", "ipa": "o", "score": 92, "start_ms": 0, "end_ms": 110, "flags": [] },
                { "kana": "ばあ", "romaji": "baa", "ipa": "baː", "score": 52, "start_ms": 110, "end_ms": 230, "flags": ["long"], "issue": "long_vowel" },
                { "kana": "さん", "romaji": "san", "ipa": "saɴ", "score": 74, "flags": [] }
            ],
            "fluency": { "base_mora_ms": 120 }
        }))
        .unwrap();
        let bars = report.phoneme_bars();
        assert_eq!(bars.len(), 3);
        assert_eq!(bars[0].phoneme, "o");
        assert_eq!(bars[0].status, "good");
        assert_eq!(bars[0].duration_ms, Some(110.0));
        assert!((bars[0].confidence - 0.92).abs() < 1e-6);
        assert_eq!(bars[1].status, "error");
        assert_eq!(bars[1].duration_ms, Some(120.0));
        assert_eq!(bars[2].status, "warn");
        assert_eq!(bars[2].duration_ms, Some(120.0));
    }

    #[test]
    fn deserialize_v005_auth_dictionaries_and_curriculum() {
        let auth_json = json!({
            "auth_enabled": true,
            "has_users": true,
            "signup_mode": "invite",
            "authenticated": true,
            "user": {
                "id": "u-1",
                "username": "rain",
                "display_name": "Rain",
                "is_admin": true,
                "is_active": true,
                "created_at": "2026-01-01T00:00:00Z",
                "last_login_at": "2026-01-02T00:00:00Z"
            }
        });
        let auth: AuthStatusResponse = serde_json::from_value(auth_json).unwrap();
        assert!(auth.auth_enabled);
        assert!(auth.has_users);
        assert_eq!(auth.signup_mode, "invite");
        assert!(auth.authenticated);
        let user = auth.user.expect("user should be present");
        assert_eq!(user.username, "rain");
        assert!(user.is_admin);

        let dicts_json = json!({
            "dictionaries": [
                {
                    "lang": "ja",
                    "common_count": 6000,
                    "full_installed": true,
                    "full_count": 210000,
                    "full_forms_count": 450000,
                    "full_size_bytes": 42_000_000,
                    "full_source": "jmdict",
                    "installing": false,
                    "install_status": "installed"
                }
            ]
        });
        let dicts: DictionariesResponse = serde_json::from_value(dicts_json).unwrap();
        assert_eq!(dicts.dictionaries.len(), 1);
        assert_eq!(dicts.dictionaries[0].lang, "ja");
        assert!(dicts.dictionaries[0].full_installed);
        assert_eq!(dicts.dictionaries[0].full_count, 210000);
        assert_eq!(dicts.dictionaries[0].full_forms_count, 450000);

        let units_json = json!({
            "lang": "ja",
            "units": [
                {
                    "id": "ja-unit-1",
                    "unit_number": 1,
                    "title": "Foundations & Core Sounds",
                    "subtitle": "Core greetings and sounds",
                    "tier": "N5",
                    "vocab": [
                        {
                            "word": "こんにちは",
                            "reading": "こんにちは",
                            "meaning": "hello",
                            "known": true,
                            "in_deck": true
                        }
                    ],
                    "grammar": [
                        {
                            "id": "ja-desu",
                            "title": "〜です",
                            "status": "mastered"
                        }
                    ],
                    "boss_scenario": {
                        "id": "1",
                        "title": "カフェで注文"
                    },
                    "progress_pct": 85.5,
                    "unlocked": true
                }
            ]
        });
        let units: CurriculumUnitsResponse = serde_json::from_value(units_json).unwrap();
        assert_eq!(units.lang, "ja");
        assert_eq!(units.units.len(), 1);
        assert_eq!(units.units[0].unit_number, 1);
        assert_eq!(units.units[0].vocab[0].word, "こんにちは");
        assert!(units.units[0].vocab[0].known);
        assert_eq!(units.units[0].grammar[0].status, "mastered");
        assert_eq!(units.units[0].boss_scenario.as_ref().unwrap().id, "1");
        assert!((units.units[0].progress_pct - 85.5).abs() < 1e-4);
        assert!(units.units[0].unlocked);
    }

    #[test]
    fn deserialize_v005_pitch_subtitles_script_and_notebook() {
        let pitch_json = json!({
            "score": 88.5,
            "ref_contour": [null, 180.0, 210.5, 195.0],
            "user_contour": [null, 175.0, 205.0, null],
            "ref_duration_ms": 1200,
            "user_duration_ms": 1320,
            "pace_ratio": 1.1,
            "feedback": "Good pitch drop on the second mora."
        });
        let pitch: PitchCompareResponse = serde_json::from_value(pitch_json).unwrap();
        assert!((pitch.score - 88.5).abs() < 1e-4);
        assert_eq!(pitch.ref_contour.len(), 4);
        assert!(pitch.ref_contour[0].is_none());
        assert_eq!(pitch.ref_contour[1], Some(180.0));
        assert_eq!(pitch.user_duration_ms, 1320);

        let subs_json = json!({
            "total_cues": 120,
            "i_plus_one_count": 14,
            "known_pct": 82.4,
            "candidates": [
                {
                    "start_ms": 1200,
                    "end_ms": 3400,
                    "sentence": "駅で友達を待っています。",
                    "target_word": "待っています",
                    "lemma": "待つ",
                    "reading": "まつ",
                    "ipa": "matsɯ",
                    "meaning": "to wait",
                    "pos": "verb",
                    "unknown_count": 1
                }
            ]
        });
        let subs: SubtitleMineResponse = serde_json::from_value(subs_json).unwrap();
        assert_eq!(subs.total_cues, 120);
        assert_eq!(subs.i_plus_one_count, 14);
        assert_eq!(subs.candidates.len(), 1);
        assert_eq!(subs.candidates[0].lemma, "待つ");
        assert_eq!(subs.candidates[0].unknown_count, 1);

        let script_json = json!({
            "lang": "ja",
            "script_name": "Hiragana",
            "groups": ["vowels", "k-row"],
            "items": [
                {
                    "char": "あ",
                    "romanization": "a",
                    "ipa": "a",
                    "group": "vowels",
                    "example": "あめ",
                    "example_meaning": "rain",
                    "mastered": true,
                    "attempts": 5,
                    "correct": 5
                }
            ]
        });
        let deck: ScriptDeckResponse = serde_json::from_value(script_json).unwrap();
        assert_eq!(deck.items.len(), 1);
        assert_eq!(deck.items[0].char_str, "あ");
        assert!(deck.items[0].mastered);

        let quiz_json = json!({
            "lang": "ja",
            "questions": [
                {
                    "char": "か",
                    "prompt": "What is the romanization of か?",
                    "answer": "ka",
                    "options": ["ka", "ki", "ku", "ke"],
                    "ipa": "ka",
                    "example": "かさ"
                }
            ]
        });
        let quiz: ScriptQuizResponse = serde_json::from_value(quiz_json).unwrap();
        assert_eq!(quiz.questions[0].char_str, "か");
        assert_eq!(quiz.questions[0].options.len(), 4);
    }
}
