//! Shared Dioxus reactive state, blocking-HTTP bridge, and API action runners.

use std::collections::HashMap;
use std::future::Future;
use std::pin::Pin;
use std::sync::{Arc, Mutex};
use std::task::{Context, Poll, Waker};
use std::thread;

use dioxus::prelude::*;
use kotoba_client::api::{KotobaClient, encode_b64};
use kotoba_client::content::{JLPT_LEVELS, VOICES};
use kotoba_client::helpers::{
    compact_teacher_json, greeting, pron_from_report, session_detail_to_chat_items,
    teacher_from_value,
};
use kotoba_client::models::{
    AuthStatusResponse, CatchUpResponse, ChatItem, ChatRequest, ClientAction, ClozeCardResponse,
    CurriculumUnit, DailyPlan, DictionaryStatus, GrammarMilestone, HvptQuizResponse,
    ImmersionResponse, ImportVocabResponse, InviteCode, JournalEntry, LearnerProgress,
    LibraryItemSummary, LlmConfig, MinimalPair, MistakeItem, OnboardingRequest, PackSummary,
    PackVocabItem, PairNote, PitchCompareResponse, PracticeSubMode, PronResult, ReadingPassage,
    SavePairNoteRequest, Scenario, ScriptDeckResponse, ScriptQuizResponse, SessionDetail,
    SessionSummary, Settings, SpeechChatRequest, SrsStudyCard, SubtitleCandidate,
    SubtitleMineResponse, TabMode, TokenSpan, TranslationGrade, TranslationPrompt, TtsConfig,
    VocabCard, VocabCounts, WeakPhoneme, load_history, load_settings, save_history, save_settings,
};
use kotoba_client::offline::OfflineSrsStore;
use kotoba_client::state::{PronunciationState, ReadingState, TranslatorState, VocabState};
use serde_json::{Value, json};

use crate::audio::{AudioRecorder, wav_bytes_to_data_url, wav_data_url};

/// Modal sheets available in the mobile app.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Modal {
    Scenarios,
    Sessions,
    Progress,
    Settings,
    Onboarding,
}

/// Which screen currently owns an active microphone recording.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RecordingTarget {
    Chat,
    Pronunciation,
    Reading,
    Translator,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum VocabSubTab {
    Deck,
    Pack,
    Cloze,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ProgressSubTab {
    Overview,
    Units,
    Script,
    Mistakes,
    Journal,
}

/// Run a blocking closure on a worker thread and await its result without
/// requiring a specific async runtime crate.
pub fn run_blocking<T, F>(f: F) -> impl Future<Output = T>
where
    T: Send + 'static,
    F: FnOnce() -> T + Send + 'static,
{
    struct Slot<T> {
        value: Option<T>,
        waker: Option<Waker>,
    }

    struct BlockingFuture<T>(Arc<Mutex<Slot<T>>>);

    impl<T> Future for BlockingFuture<T> {
        type Output = T;

        fn poll(self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<Self::Output> {
            let mut guard = self.0.lock().unwrap();
            if let Some(val) = guard.value.take() {
                Poll::Ready(val)
            } else {
                guard.waker = Some(cx.waker().clone());
                Poll::Pending
            }
        }
    }

    let slot = Arc::new(Mutex::new(Slot {
        value: None,
        waker: None,
    }));
    let slot_bg = slot.clone();
    thread::spawn(move || {
        let out = f();
        let mut guard = slot_bg.lock().unwrap();
        guard.value = Some(out);
        if let Some(w) = guard.waker.take() {
            w.wake();
        }
    });
    BlockingFuture(slot)
}

/// Percent-encode a string for URL path segments or query parameters.
pub fn url_encode(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for b in s.bytes() {
        match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => {
                out.push(b as char);
            }
            _ => {
                out.push_str(&format!("%{:02X}", b));
            }
        }
    }
    out
}

#[derive(Clone, Copy, PartialEq)]
pub struct AppState {
    pub tab: Signal<TabMode>,
    pub practice_sub: Signal<PracticeSubMode>,
    pub modal: Signal<Option<Modal>>,
    pub settings: Signal<Settings>,
    pub status_notice: Signal<Option<String>>,
    pub recorder: Signal<AudioRecorder>,
    pub recording_target: Signal<Option<RecordingTarget>>,
    pub audio_play: Signal<Option<(u64, String)>>,
    pub audio_nonce: Signal<u64>,

    // Daily Plan & Onboarding
    pub daily_plan: Signal<Option<DailyPlan>>,
    pub onboarding_checked: Signal<bool>,
    pub onboarding_pending: Signal<bool>,
    pub onboarding_error: Signal<Option<String>>,

    // Chat & Sessions
    pub sessions: Signal<Vec<SessionSummary>>,
    pub active_session_id: Signal<Option<String>>,
    pub active_scenario: Signal<Option<Scenario>>,
    pub scenarios: Signal<Vec<Scenario>>,
    pub chat_items: Signal<Vec<ChatItem>>,
    pub chat_input: Signal<String>,
    pub chat_pending: Signal<bool>,
    pub feedback_mode: Signal<String>,
    pub debrief_pending: Signal<bool>,
    pub chat_tokens: Signal<HashMap<usize, Vec<TokenSpan>>>,
    pub chat_tokens_loading: Signal<Option<usize>>,
    pub selected_token: Signal<Option<(String, TokenSpan)>>,

    // Practice
    pub pron: Signal<PronunciationState>,
    pub pron_custom_input: Signal<String>,
    pub minimal_pairs: Signal<Vec<MinimalPair>>,
    pub hvpt_quiz: Signal<Option<HvptQuizResponse>>,
    pub hvpt_loading: Signal<bool>,
    pub hvpt_error: Signal<Option<String>>,
    pub hvpt_picked: Signal<Option<String>>,
    pub reading: Signal<ReadingState>,
    pub reading_topic_input: Signal<String>,
    pub reading_custom_input: Signal<String>,
    pub reading_tokens: Signal<Vec<TokenSpan>>,
    pub reading_tokens_loading: Signal<bool>,
    pub immersion_result: Signal<Option<ImmersionResponse>>,
    pub immersion_loading: Signal<bool>,
    pub immersion_error: Signal<Option<String>>,
    pub translator: Signal<TranslatorState>,

    // Vocab & Offline SRS & CSV Import
    pub vocab: Signal<VocabState>,
    pub vocab_sub: Signal<VocabSubTab>,
    pub pack_vocab: Signal<Vec<PackVocabItem>>,
    pub pack_vocab_total: Signal<usize>,
    pub pack_vocab_loading: Signal<bool>,
    pub pack_vocab_added: Signal<Vec<String>>,
    pub cloze_card: Signal<Option<ClozeCardResponse>>,
    pub cloze_loading: Signal<bool>,
    pub cloze_error: Signal<Option<String>>,
    pub cloze_revealed: Signal<bool>,
    pub offline_queue_count: Signal<usize>,
    pub offline_syncing: Signal<bool>,
    pub csv_import_open: Signal<bool>,
    pub csv_import_text: Signal<String>,
    pub csv_importing: Signal<bool>,
    pub csv_import_result: Signal<Option<ImportVocabResponse>>,
    pub csv_import_error: Signal<Option<String>>,

    // Progress, Grammar Milestones, Language Packs, LLM & TTS Config
    pub progress: Signal<Option<LearnerProgress>>,
    pub grammar_milestones: Signal<Vec<GrammarMilestone>>,
    pub grammar_milestones_loading: Signal<bool>,
    pub catchup_pending: Signal<bool>,
    pub catchup_error: Signal<Option<String>>,
    pub catchup_result: Signal<Option<CatchUpResponse>>,
    pub pair_notes: Signal<Vec<PairNote>>,
    pub pair_notes_loading: Signal<bool>,
    pub llm_config: Signal<LlmConfig>,
    pub packs: Signal<Vec<PackSummary>>,
    pub source_lang: Signal<String>,
    pub target_lang: Signal<String>,
    pub tts_config: Signal<TtsConfig>,

    // v0.0.5: Multi-User Auth & Admin
    pub auth_status: Signal<Option<AuthStatusResponse>>,
    pub auth_loading: Signal<bool>,
    pub auth_error: Signal<Option<String>>,
    pub auth_invites: Signal<Vec<InviteCode>>,

    // v0.0.5: Two-Tier Dictionaries
    pub dictionaries: Signal<Vec<DictionaryStatus>>,
    pub dictionaries_loading: Signal<bool>,
    pub dict_action_lang: Signal<Option<String>>,
    pub dict_scope: Signal<String>,
    pub dict_search_results: Signal<Vec<Value>>,
    pub dict_search_loading: Signal<bool>,

    // v0.0.5: Multi-Mode SRS Queue
    pub srs_mode: Signal<String>,
    pub srs_queue: Signal<Vec<SrsStudyCard>>,
    pub srs_queue_index: Signal<usize>,
    pub srs_queue_active: Signal<bool>,
    pub srs_queue_reveal: Signal<bool>,
    pub srs_queue_loading: Signal<bool>,
    pub srs_queue_error: Signal<Option<String>>,

    // v0.0.5: Weak Phonemes & Pitch Shadowing
    pub weak_phonemes: Signal<Vec<WeakPhoneme>>,
    pub last_pron_audio_b64: Signal<Option<String>>,
    pub pitch_compare: Signal<Option<PitchCompareResponse>>,
    pub pitch_loading: Signal<bool>,
    pub pitch_error: Signal<Option<String>>,

    // v0.0.5: Immersion Library, Subtitles & i+1 Story
    pub library_items: Signal<Vec<LibraryItemSummary>>,
    pub library_loading: Signal<bool>,
    pub library_saving: Signal<bool>,
    pub story_generating: Signal<bool>,
    pub subtitle_input: Signal<String>,
    pub subtitle_result: Signal<Option<SubtitleMineResponse>>,
    pub subtitle_loading: Signal<bool>,
    pub subtitle_error: Signal<Option<String>>,
    pub subtitle_added: Signal<Vec<String>>,

    // v0.0.5: Progress Sub-Tabs (Units, Script, Mistakes, Journal)
    pub progress_sub: Signal<ProgressSubTab>,
    pub curriculum_units: Signal<Vec<CurriculumUnit>>,
    pub curriculum_loading: Signal<bool>,
    pub script_deck: Signal<Option<ScriptDeckResponse>>,
    pub script_group: Signal<Option<String>>,
    pub script_loading: Signal<bool>,
    pub script_quiz: Signal<Option<ScriptQuizResponse>>,
    pub script_quiz_index: Signal<usize>,
    pub script_quiz_picked: Signal<Option<String>>,
    pub script_quiz_score: Signal<(usize, usize)>,
    pub mistakes: Signal<Vec<MistakeItem>>,
    pub mistakes_loading: Signal<bool>,
    pub journal_entries: Signal<Vec<JournalEntry>>,
    pub journal_loading: Signal<bool>,
    pub journal_checking: Signal<bool>,
    pub journal_error: Signal<Option<String>>,
    pub journal_latest: Signal<Option<JournalEntry>>,
}

impl AppState {
    pub fn init() -> Self {
        let settings = load_settings();
        let mut initial_chat = load_history();
        if initial_chat.is_empty() {
            initial_chat.push(ChatItem::Teacher(greeting()));
        }
        let offline_store = OfflineSrsStore::open_default();
        let initial_offline_count = offline_store.pending_count();
        let mut initial_vocab = VocabState::default();
        initial_vocab.cards = offline_store.load_cached_cards();

        Self {
            tab: use_signal(|| TabMode::Chat),
            practice_sub: use_signal(|| PracticeSubMode::Pronunciation),
            modal: use_signal(|| None),
            settings: use_signal(|| settings),
            status_notice: use_signal(|| None),
            recorder: use_signal(AudioRecorder::new),
            recording_target: use_signal(|| None),
            audio_play: use_signal(|| None),
            audio_nonce: use_signal(|| 0),

            daily_plan: use_signal(|| None),
            onboarding_checked: use_signal(|| false),
            onboarding_pending: use_signal(|| false),
            onboarding_error: use_signal(|| None),

            sessions: use_signal(Vec::new),
            active_session_id: use_signal(|| None),
            active_scenario: use_signal(|| None),
            scenarios: use_signal(Vec::new),
            chat_items: use_signal(|| initial_chat),
            chat_input: use_signal(String::new),
            chat_pending: use_signal(|| false),
            feedback_mode: use_signal(|| "coach".to_owned()),
            debrief_pending: use_signal(|| false),
            chat_tokens: use_signal(HashMap::new),
            chat_tokens_loading: use_signal(|| None),
            selected_token: use_signal(|| None),

            pron: use_signal(PronunciationState::default),
            pron_custom_input: use_signal(String::new),
            minimal_pairs: use_signal(Vec::new),
            hvpt_quiz: use_signal(|| None),
            hvpt_loading: use_signal(|| false),
            hvpt_error: use_signal(|| None),
            hvpt_picked: use_signal(|| None),
            reading: use_signal(ReadingState::default),
            reading_topic_input: use_signal(String::new),
            reading_custom_input: use_signal(String::new),
            reading_tokens: use_signal(Vec::new),
            reading_tokens_loading: use_signal(|| false),
            immersion_result: use_signal(|| None),
            immersion_loading: use_signal(|| false),
            immersion_error: use_signal(|| None),
            translator: use_signal(TranslatorState::default),

            vocab: use_signal(|| initial_vocab),
            vocab_sub: use_signal(|| VocabSubTab::Deck),
            pack_vocab: use_signal(Vec::new),
            pack_vocab_total: use_signal(|| 0),
            pack_vocab_loading: use_signal(|| false),
            pack_vocab_added: use_signal(Vec::new),
            cloze_card: use_signal(|| None),
            cloze_loading: use_signal(|| false),
            cloze_error: use_signal(|| None),
            cloze_revealed: use_signal(|| false),
            offline_queue_count: use_signal(|| initial_offline_count),
            offline_syncing: use_signal(|| false),
            csv_import_open: use_signal(|| false),
            csv_import_text: use_signal(String::new),
            csv_importing: use_signal(|| false),
            csv_import_result: use_signal(|| None),
            csv_import_error: use_signal(|| None),

            progress: use_signal(|| None),
            grammar_milestones: use_signal(Vec::new),
            grammar_milestones_loading: use_signal(|| false),
            catchup_pending: use_signal(|| false),
            catchup_error: use_signal(|| None),
            catchup_result: use_signal(|| None),
            pair_notes: use_signal(Vec::new),
            pair_notes_loading: use_signal(|| false),
            llm_config: use_signal(LlmConfig::default),
            packs: use_signal(Vec::new),
            source_lang: use_signal(|| "en".to_owned()),
            target_lang: use_signal(|| "ja".to_owned()),
            tts_config: use_signal(TtsConfig::default),

            auth_status: use_signal(|| None),
            auth_loading: use_signal(|| false),
            auth_error: use_signal(|| None),
            auth_invites: use_signal(Vec::new),

            dictionaries: use_signal(Vec::new),
            dictionaries_loading: use_signal(|| false),
            dict_action_lang: use_signal(|| None),
            dict_scope: use_signal(|| "both".to_owned()),
            dict_search_results: use_signal(Vec::new),
            dict_search_loading: use_signal(|| false),

            srs_mode: use_signal(|| "recognition".to_owned()),
            srs_queue: use_signal(Vec::new),
            srs_queue_index: use_signal(|| 0),
            srs_queue_active: use_signal(|| false),
            srs_queue_reveal: use_signal(|| false),
            srs_queue_loading: use_signal(|| false),
            srs_queue_error: use_signal(|| None),

            weak_phonemes: use_signal(Vec::new),
            last_pron_audio_b64: use_signal(|| None),
            pitch_compare: use_signal(|| None),
            pitch_loading: use_signal(|| false),
            pitch_error: use_signal(|| None),

            library_items: use_signal(Vec::new),
            library_loading: use_signal(|| false),
            library_saving: use_signal(|| false),
            story_generating: use_signal(|| false),
            subtitle_input: use_signal(String::new),
            subtitle_result: use_signal(|| None),
            subtitle_loading: use_signal(|| false),
            subtitle_error: use_signal(|| None),
            subtitle_added: use_signal(Vec::new),

            progress_sub: use_signal(|| ProgressSubTab::Overview),
            curriculum_units: use_signal(Vec::new),
            curriculum_loading: use_signal(|| false),
            script_deck: use_signal(|| None),
            script_group: use_signal(|| None),
            script_loading: use_signal(|| false),
            script_quiz: use_signal(|| None),
            script_quiz_index: use_signal(|| 0),
            script_quiz_picked: use_signal(|| None),
            script_quiz_score: use_signal(|| (0, 0)),
            mistakes: use_signal(Vec::new),
            mistakes_loading: use_signal(|| false),
            journal_entries: use_signal(Vec::new),
            journal_loading: use_signal(|| false),
            journal_checking: use_signal(|| false),
            journal_error: use_signal(|| None),
            journal_latest: use_signal(|| None),
        }
    }

    pub fn client(&self) -> KotobaClient {
        let s = self.settings.read();
        let token = if s.api_token.trim().is_empty() {
            None
        } else {
            Some(s.api_token.clone())
        };
        KotobaClient::new(s.server_url.clone(), token)
    }

    pub fn play_b64(&mut self, b64: &str) {
        if b64.trim().is_empty() {
            return;
        }
        let next = *self.audio_nonce.read() + 1;
        self.audio_nonce.set(next);
        self.audio_play.set(Some((next, wav_data_url(b64))));
    }

    pub fn play_wav_bytes(&mut self, bytes: &[u8]) {
        if bytes.is_empty() {
            return;
        }
        let next = *self.audio_nonce.read() + 1;
        self.audio_nonce.set(next);
        self.audio_play
            .set(Some((next, wav_bytes_to_data_url(bytes))));
    }

    pub fn play_tts(&mut self, text: String, voice: Option<String>, speed: f32) {
        if text.trim().is_empty() {
            return;
        }
        let mut state = *self;
        let client = self.client();
        let chosen_voice = voice.unwrap_or_else(|| self.settings.read().voice.clone());
        spawn(async move {
            let body = json!({
                "text": text,
                "voice": chosen_voice,
                "speed": speed,
                "language": "auto",
            });
            match run_blocking(move || client.post_bytes("/api/tts", &body, 30)).await {
                Ok(bytes) => state.play_wav_bytes(&bytes),
                Err(e) => state.status_notice.set(Some(e)),
            }
        });
    }

    pub fn bootstrap(&mut self) {
        self.refresh_auth_status();
        self.refresh_config();
        self.refresh_packs();
        self.refresh_dictionaries();
        self.refresh_daily_plan();
        self.refresh_tts_config();
        self.refresh_scenarios();
        self.refresh_sessions(true);
        self.refresh_vocab();
        self.refresh_progress();
        self.refresh_pair_notes();
        self.refresh_minimal_pairs();
        self.refresh_weak_phonemes();
        self.refresh_library();
        self.refresh_llm_config();
    }

    pub fn refresh_daily_plan(&mut self) {
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            if let Ok(plan) = run_blocking(move || client.get_daily_plan()).await {
                if !plan.onboarding_completed && !*state.onboarding_checked.read() {
                    state.onboarding_checked.set(true);
                    state.modal.set(Some(Modal::Onboarding));
                } else if plan.onboarding_completed {
                    state.onboarding_checked.set(true);
                }
                state.daily_plan.set(Some(plan));
            }
        });
    }

    pub fn complete_onboarding(&mut self, req: OnboardingRequest) {
        if *self.onboarding_pending.read() {
            return;
        }
        self.onboarding_pending.set(true);
        self.onboarding_error.set(None);
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            match run_blocking(move || client.complete_onboarding(&req)).await {
                Ok(resp) => {
                    if !resp.source_lang.is_empty() {
                        state.source_lang.set(resp.source_lang.clone());
                    }
                    if !resp.target_lang.is_empty() {
                        state.target_lang.set(resp.target_lang.clone());
                    }
                    if !resp.level.is_empty() {
                        let mut s = state.settings.write();
                        s.level = resp.level.clone();
                        let _ = save_settings(&s);
                    }
                    state.onboarding_checked.set(true);
                    state.modal.set(None);
                    let notice = if !resp.catchup_summary.trim().is_empty() {
                        resp.catchup_summary.clone()
                    } else {
                        format!(
                            "Ready for {} ({}, {} starter words).",
                            resp.target_lang.to_uppercase(),
                            resp.level,
                            resp.seeded_vocab
                        )
                    };
                    state.status_notice.set(Some(notice));
                    state.refresh_daily_plan();
                    state.refresh_scenarios();
                    state.refresh_sessions(false);
                    state.refresh_vocab();
                    state.refresh_progress();
                    state.refresh_pair_notes();
                    state.refresh_minimal_pairs();
                    state.refresh_grammar_milestones();
                }
                Err(e) => state.onboarding_error.set(Some(e)),
            }
            state.onboarding_pending.set(false);
        });
    }

    pub fn toggle_autoplay(&mut self) {
        let mut s = self.settings.write();
        s.autoplay = !s.autoplay;
        let _ = save_settings(&s);
    }

    pub fn tokenize_chat_message(&mut self, idx: usize, text: String) {
        if text.trim().is_empty() {
            return;
        }
        if self.chat_tokens.read().contains_key(&idx) {
            self.chat_tokens.write().remove(&idx);
            let clear_sel = self
                .selected_token
                .read()
                .as_ref()
                .map(|(k, _)| k == &format!("chat-{idx}"))
                .unwrap_or(false);
            if clear_sel {
                self.selected_token.set(None);
            }
            return;
        }
        self.chat_tokens_loading.set(Some(idx));
        let mut state = *self;
        let client = self.client();
        let lang = self.target_lang.read().clone();
        spawn(async move {
            match run_blocking(move || client.tokenize(&text, Some(&lang))).await {
                Ok(resp) => {
                    state.chat_tokens.write().insert(idx, resp.tokens);
                }
                Err(e) => state.status_notice.set(Some(e)),
            }
            if *state.chat_tokens_loading.read() == Some(idx) {
                state.chat_tokens_loading.set(None);
            }
        });
    }

    pub fn tokenize_reading_passage(&mut self, text: String) {
        if text.trim().is_empty() {
            return;
        }
        if !self.reading_tokens.read().is_empty() {
            self.reading_tokens.set(Vec::new());
            let clear_sel = self
                .selected_token
                .read()
                .as_ref()
                .map(|(k, _)| k == "reading")
                .unwrap_or(false);
            if clear_sel {
                self.selected_token.set(None);
            }
            return;
        }
        self.reading_tokens_loading.set(true);
        let mut state = *self;
        let client = self.client();
        let lang = self.target_lang.read().clone();
        spawn(async move {
            match run_blocking(move || client.tokenize(&text, Some(&lang))).await {
                Ok(resp) => state.reading_tokens.set(resp.tokens),
                Err(e) => state.status_notice.set(Some(e)),
            }
            state.reading_tokens_loading.set(false);
        });
    }

    pub fn add_token_to_deck(
        &mut self,
        tok: TokenSpan,
        context_sentence: String,
        context_source: String,
    ) {
        let word = if !tok.lemma.trim().is_empty() {
            tok.lemma.clone()
        } else {
            tok.surface.clone()
        };
        if word.trim().is_empty() {
            return;
        }
        let mut state = *self;
        let client = self.client();
        let surface_match = tok.surface.clone();
        let lemma_match = tok.lemma.clone();
        spawn(async move {
            let res = run_blocking(move || {
                if !context_sentence.trim().is_empty() {
                    client.add_vocab_with_context(
                        &word,
                        &tok.reading,
                        &tok.meaning,
                        context_sentence.trim(),
                        if context_source.trim().is_empty() {
                            "lookup"
                        } else {
                            context_source.trim()
                        },
                    )
                } else {
                    let tier_opt = if tok.tier.trim().is_empty() {
                        None
                    } else {
                        Some(tok.tier.as_str())
                    };
                    client.add_vocab(&word, &tok.reading, &tok.meaning, "", tier_opt)
                }
            })
            .await;
            match res {
                Ok(_) => {
                    for list in state.chat_tokens.write().values_mut() {
                        for t in list.iter_mut() {
                            if t.surface == surface_match
                                || (!lemma_match.is_empty() && t.lemma == lemma_match)
                            {
                                t.in_deck = true;
                            }
                        }
                    }
                    for t in state.reading_tokens.write().iter_mut() {
                        if t.surface == surface_match
                            || (!lemma_match.is_empty() && t.lemma == lemma_match)
                        {
                            t.in_deck = true;
                        }
                    }
                    if let Some((_, sel)) = state.selected_token.write().as_mut() {
                        if sel.surface == surface_match
                            || (!lemma_match.is_empty() && sel.lemma == lemma_match)
                        {
                            sel.in_deck = true;
                        }
                    }
                    state
                        .status_notice
                        .set(Some(format!("Added \"{surface_match}\" to your deck.")));
                    state.refresh_vocab();
                }
                Err(e) => state.status_notice.set(Some(e)),
            }
        });
    }

    pub fn refresh_grammar_milestones(&mut self) {
        self.grammar_milestones_loading.set(true);
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            match run_blocking(move || client.get_grammar_milestones()).await {
                Ok(resp) => state.grammar_milestones.set(resp.milestones),
                Err(e) => state.status_notice.set(Some(e)),
            }
            state.grammar_milestones_loading.set(false);
        });
    }

    pub fn cycle_grammar_milestone(
        &mut self,
        pattern_id: String,
        current_status: String,
        tier: String,
    ) {
        let next_status = match current_status.as_str() {
            "practiced" => "mastered",
            "mastered" => "not_started",
            _ => "practiced",
        };
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            match run_blocking(move || {
                client.update_grammar_milestone(&pattern_id, next_status, &tier)
            })
            .await
            {
                Ok(updated) => {
                    let mut list = state.grammar_milestones.write();
                    if let Some(item) = list.iter_mut().find(|m| m.pattern_id == updated.pattern_id)
                    {
                        item.status = updated.status;
                        item.practice_count = updated.practice_count;
                    }
                }
                Err(e) => state.status_notice.set(Some(e)),
            }
        });
    }

    pub fn analyze_immersion(&mut self, text: String) {
        let trimmed = text.trim().to_owned();
        if trimmed.is_empty() || *self.immersion_loading.read() {
            return;
        }
        self.immersion_loading.set(true);
        self.immersion_error.set(None);
        let mut state = *self;
        let client = self.client();
        let lang = self.target_lang.read().clone();
        spawn(async move {
            match run_blocking(move || client.analyze_immersion(&trimmed, Some(&lang))).await {
                Ok(resp) => state.immersion_result.set(Some(resp)),
                Err(e) => state.immersion_error.set(Some(e)),
            }
            state.immersion_loading.set(false);
        });
    }

    pub fn import_vocab_csv(&mut self, csv_text: String) {
        let trimmed = csv_text.trim().to_owned();
        if trimmed.is_empty() || *self.csv_importing.read() {
            return;
        }
        self.csv_importing.set(true);
        self.csv_import_error.set(None);
        self.csv_import_result.set(None);
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            match run_blocking(move || client.import_vocab_csv(&trimmed)).await {
                Ok(resp) => {
                    state.csv_import_text.set(String::new());
                    state.csv_import_result.set(Some(resp));
                    state.refresh_vocab();
                    state.refresh_daily_plan();
                }
                Err(e) => state.csv_import_error.set(Some(e)),
            }
            state.csv_importing.set(false);
        });
    }

    pub fn sync_offline_srs(&mut self) {
        if *self.offline_syncing.read() {
            return;
        }
        self.offline_syncing.set(true);
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            let (flushed, remaining) = run_blocking(move || {
                let mut store = OfflineSrsStore::open_default();
                let flushed = store.flush_to_server(&client);
                (flushed, store.pending_count())
            })
            .await;
            state.offline_queue_count.set(remaining);
            state.offline_syncing.set(false);
            if flushed > 0 {
                state
                    .status_notice
                    .set(Some(format!("Synced {flushed} offline review(s).")));
                state.refresh_vocab();
                state.refresh_daily_plan();
            } else if remaining > 0 {
                state.status_notice.set(Some(format!(
                    "Still offline — {remaining} review(s) queued locally."
                )));
            }
        });
    }

    pub fn active_tiers(&self) -> Vec<String> {
        let tgt = self.target_lang.read().clone();
        let packs = self.packs.read();
        if let Some(pack) = packs.iter().find(|p| p.code == tgt) {
            if !pack.tiers.is_empty() {
                return pack.tiers.clone();
            }
        }
        JLPT_LEVELS.iter().map(|s| (*s).to_owned()).collect()
    }

    pub fn active_voices(&self) -> Vec<(String, String)> {
        let tgt = self.target_lang.read().clone();
        let packs = self.packs.read();
        if let Some(pack) = packs.iter().find(|p| p.code == tgt) {
            if !pack.tts_voices.is_empty() {
                return pack
                    .tts_voices
                    .iter()
                    .map(|v| {
                        let label = VOICES
                            .iter()
                            .find(|(id, _)| *id == v.as_str())
                            .map(|(_, name)| (*name).to_owned())
                            .unwrap_or_else(|| v.clone());
                        (v.clone(), label)
                    })
                    .collect();
            }
        }
        VOICES
            .iter()
            .map(|(id, name)| ((*id).to_owned(), (*name).to_owned()))
            .collect()
    }

    pub fn refresh_packs(&mut self) {
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            if let Ok(resp) = run_blocking(move || client.get_packs()).await {
                if !resp.source_lang.is_empty() {
                    state.source_lang.set(resp.source_lang);
                }
                if !resp.target_lang.is_empty() {
                    state.target_lang.set(resp.target_lang);
                }
                state.packs.set(resp.packs);
                state.refresh_minimal_pairs();
            }
        });
    }

    pub fn set_language_pair(&mut self, source_lang: String, target_lang: String) {
        let mut state = *self;
        let client = self.client();
        let src = source_lang.clone();
        let tgt = target_lang.clone();
        spawn(async move {
            match run_blocking(move || client.set_pair(&src, &tgt)).await {
                Ok(v) => {
                    let new_src = v
                        .get("source_lang")
                        .and_then(|x| x.as_str())
                        .filter(|s| !s.is_empty())
                        .unwrap_or(&source_lang)
                        .to_owned();
                    let new_tgt = v
                        .get("target_lang")
                        .and_then(|x| x.as_str())
                        .filter(|s| !s.is_empty())
                        .unwrap_or(&target_lang)
                        .to_owned();
                    state.source_lang.set(new_src.clone());
                    state.target_lang.set(new_tgt.clone());
                    {
                        let mut s = state.settings.write();
                        if let Some(lvl) = v.get("level").and_then(|x| x.as_str()).filter(|x| !x.is_empty()) {
                            s.level = lvl.to_owned();
                        }
                        if let Some(vc) = v.get("default_voice").and_then(|x| x.as_str()).filter(|x| !x.is_empty()) {
                            s.voice = vc.to_owned();
                        }
                        let _ = save_settings(&s);
                    }
                    state.status_notice.set(Some(format!(
                        "Language pair set to {} → {}.",
                        new_src.to_uppercase(),
                        new_tgt.to_uppercase()
                    )));
                    state.refresh_scenarios();
                    state.refresh_sessions(false);
                    state.refresh_vocab();
                    state.refresh_progress();
                    state.refresh_pair_notes();
                    state.refresh_minimal_pairs();
                    state.pack_vocab_added.set(Vec::new());
                    if *state.vocab_sub.read() == VocabSubTab::Pack {
                        state.refresh_pack_vocab();
                    }
                }
                Err(e) => state.status_notice.set(Some(e)),
            }
        });
    }

    pub fn refresh_tts_config(&mut self) {
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            if let Ok(cfg) = run_blocking(move || client.get_tts_config()).await {
                state.tts_config.set(cfg);
            }
        });
    }

    pub fn save_tts_config(
        &mut self,
        backend: String,
        base_url: String,
        model: String,
        voice: String,
        api_key: Option<String>,
    ) {
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            match run_blocking(move || {
                client.update_tts_config(&backend, &base_url, &model, &voice, api_key.as_deref())
            })
            .await
            {
                Ok(cfg) => {
                    state.tts_config.set(cfg);
                    state
                        .status_notice
                        .set(Some("TTS configuration saved.".to_owned()));
                }
                Err(e) => state.status_notice.set(Some(e)),
            }
        });
    }

    pub fn refresh_config(&mut self) {
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            if let Ok(v) = run_blocking(move || client.get_json("/api/config", 8)).await {
                if let Some(level) = v.get("level").and_then(|x| x.as_str()) {
                    if !level.is_empty() {
                        state.settings.write().level = level.to_owned();
                    }
                }
            }
        });
    }

    pub fn refresh_scenarios(&mut self) {
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            if let Ok(v) = run_blocking(move || client.get_json("/api/scenarios", 10)).await {
                if let Some(arr) = v.get("scenarios") {
                    if let Ok(list) = serde_json::from_value::<Vec<Scenario>>(arr.clone()) {
                        state.scenarios.set(list);
                    }
                }
            }
        });
    }

    pub fn refresh_sessions(&mut self, load_latest: bool) {
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            if let Ok(v) = run_blocking(move || client.get_json("/api/sessions", 10)).await {
                if let Some(arr) = v.get("sessions") {
                    if let Ok(list) = serde_json::from_value::<Vec<SessionSummary>>(arr.clone()) {
                        let first_id = list.first().map(|s| s.id.clone());
                        state.sessions.set(list);
                        if load_latest && state.active_session_id.read().is_none() {
                            if let Some(id) = first_id {
                                state.load_session(id);
                            }
                        }
                    }
                }
            }
        });
    }

    pub fn load_session(&mut self, session_id: String) {
        let mut state = *self;
        let client = self.client();
        let path = format!("/api/sessions/{}", url_encode(&session_id));
        spawn(async move {
            match run_blocking(move || client.get_json(&path, 12)).await {
                Ok(v) => {
                    if let Ok(detail) = serde_json::from_value::<SessionDetail>(v) {
                        state.active_session_id.set(Some(detail.id.clone()));
                        state.active_scenario.set(detail.scenario.clone());
                        let mut items = session_detail_to_chat_items(&detail);
                        if items.is_empty() {
                            items.push(ChatItem::Teacher(greeting()));
                        }
                        let _ = save_history(&items);
                        state.chat_items.set(items);
                        state.chat_tokens.write().clear();
                        state.selected_token.set(None);
                    }
                }
                Err(e) => state.status_notice.set(Some(e)),
            }
        });
    }

    pub fn create_session(&mut self, title: String, scenario: Option<Scenario>) {
        let mut state = *self;
        let client = self.client();
        let scen_val = scenario.as_ref().map(Scenario::to_api);
        spawn(async move {
            let body = json!({
                "title": title,
                "mode": "chat",
                "scenario": scen_val,
            });
            match run_blocking(move || client.post_json("/api/sessions", &body, 12)).await {
                Ok(v) => {
                    let id = v
                        .get("id")
                        .and_then(|x| x.as_str())
                        .unwrap_or("")
                        .to_owned();
                    if !id.is_empty() {
                        state.active_session_id.set(Some(id));
                    }
                    state.active_scenario.set(scenario);
                    let items = vec![ChatItem::Teacher(greeting())];
                    let _ = save_history(&items);
                    state.chat_items.set(items);
                    state.chat_tokens.write().clear();
                    state.selected_token.set(None);
                    state.modal.set(None);
                    state.tab.set(TabMode::Chat);
                    state.refresh_sessions(false);
                }
                Err(e) => state.status_notice.set(Some(e)),
            }
        });
    }

    pub fn delete_session(&mut self, session_id: String) {
        let mut state = *self;
        let client = self.client();
        let path = format!("/api/sessions/{}", url_encode(&session_id));
        spawn(async move {
            match run_blocking(move || client.delete_json(&path, 10)).await {
                Ok(_) => {
                    if state.active_session_id.read().as_deref() == Some(session_id.as_str()) {
                        state.active_session_id.set(None);
                        state.active_scenario.set(None);
                        state.chat_items.set(vec![ChatItem::Teacher(greeting())]);
                    }
                    state.refresh_sessions(false);
                }
                Err(e) => state.status_notice.set(Some(e)),
            }
        });
    }

    pub fn cycle_level(&mut self) {
        let tiers = self.active_tiers();
        let current = self.settings.read().level.trim().to_uppercase();
        let idx = tiers
            .iter()
            .position(|l| l.to_uppercase() == current)
            .unwrap_or(0);
        let next = tiers[(idx + 1) % tiers.len()].clone();
        self.set_level(next);
    }

    pub fn set_level(&mut self, level: String) {
        let mut state = *self;
        {
            let mut s = state.settings.write();
            s.level = level.clone();
            let _ = save_settings(&s);
        }
        let client = self.client();
        spawn(async move {
            let body = json!({ "level": level });
            match run_blocking(move || client.post_json("/api/progress/level", &body, 10)).await {
                Ok(_) => state.refresh_progress(),
                Err(e) => state.status_notice.set(Some(e)),
            }
        });
    }

    pub fn refresh_progress(&mut self) {
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            if let Ok(v) = run_blocking(move || client.get_json("/api/progress", 10)).await {
                if let Ok(p) = serde_json::from_value::<LearnerProgress>(v) {
                    if !p.level.is_empty() {
                        state.settings.write().level = p.level.clone();
                    }
                    state.vocab.write().counts = p.vocab.clone();
                    state.progress.set(Some(p));
                }
            }
        });
    }

    pub fn resolve_error_pattern(&mut self, pattern: String) {
        let mut state = *self;
        let client = self.client();
        let path = format!("/api/progress/errors/{}/resolve", url_encode(&pattern));
        spawn(async move {
            let body = json!({ "note": "Resolved from mobile app" });
            match run_blocking(move || client.post_json(&path, &body, 10)).await {
                Ok(_) => state.refresh_progress(),
                Err(e) => state.status_notice.set(Some(e)),
            }
        });
    }

    pub fn catchup_progress(&mut self, background: String) {
        let trimmed = background.trim().to_owned();
        if trimmed.is_empty() || *self.catchup_pending.read() {
            return;
        }
        let mut state = *self;
        let client = self.client();
        self.catchup_pending.set(true);
        self.catchup_error.set(None);
        spawn(async move {
            match run_blocking(move || client.catchup_progress(&trimmed)).await {
                Ok(resp) => {
                    if !resp.level.is_empty() {
                        let mut s = state.settings.write();
                        s.level = resp.level.clone();
                        let _ = save_settings(&s);
                    }
                    if let Some(profile) = resp.profile.clone() {
                        state.vocab.write().counts = profile.vocab.clone();
                        state.progress.set(Some(profile));
                    }
                    state.catchup_result.set(Some(resp));
                    state.refresh_progress();
                    state.refresh_pair_notes();
                    state.refresh_vocab();
                }
                Err(e) => state.catchup_error.set(Some(e)),
            }
            state.catchup_pending.set(false);
        });
    }

    pub fn refresh_pair_notes(&mut self) {
        let mut state = *self;
        let client = self.client();
        self.pair_notes_loading.set(true);
        spawn(async move {
            match run_blocking(move || client.get_pair_notes()).await {
                Ok(resp) => state.pair_notes.set(resp.notes),
                Err(e) => state.status_notice.set(Some(e)),
            }
            state.pair_notes_loading.set(false);
        });
    }

    pub fn save_pair_note(&mut self, category: String, note: String) {
        let trimmed = note.trim().to_owned();
        if trimmed.is_empty() {
            return;
        }
        let mut state = *self;
        let client = self.client();
        let req = SavePairNoteRequest {
            category,
            note: trimmed,
            note_id: None,
        };
        spawn(async move {
            match run_blocking(move || client.save_pair_note(&req)).await {
                Ok(_) => state.refresh_pair_notes(),
                Err(e) => state.status_notice.set(Some(e)),
            }
        });
    }

    pub fn delete_pair_note(&mut self, note_id: i64) {
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            match run_blocking(move || client.delete_pair_note(note_id)).await {
                Ok(()) => state.pair_notes.write().retain(|n| n.id != note_id),
                Err(e) => state.status_notice.set(Some(e)),
            }
        });
    }

    pub fn refresh_minimal_pairs(&mut self) {
        let mut state = *self;
        let client = self.client();
        let pack_code = self.target_lang.read().clone();
        spawn(async move {
            if let Ok(resp) = run_blocking(move || client.get_minimal_pairs(&pack_code, None)).await {
                state.minimal_pairs.set(resp.minimal_pairs);
            }
        });
    }

    pub fn refresh_pack_vocab(&mut self) {
        let mut state = *self;
        let client = self.client();
        let pack_code = self.target_lang.read().clone();
        let query = self.vocab.read().search_query.trim().to_owned();
        self.pack_vocab_loading.set(true);
        self.vocab.write().error = None;
        spawn(async move {
            let res = run_blocking(move || {
                let q_opt = if query.is_empty() { None } else { Some(query.as_str()) };
                client.get_pack_vocab(&pack_code, q_opt, None, 40)
            })
            .await;
            match res {
                Ok(resp) => {
                    state.pack_vocab.set(resp.items);
                    state.pack_vocab_total.set(resp.total);
                }
                Err(e) => state.vocab.write().error = Some(e),
            }
            state.pack_vocab_loading.set(false);
        });
    }

    pub fn add_pack_vocab_to_deck(&mut self, item: PackVocabItem) {
        let mut state = *self;
        let client = self.client();
        let word_mark = item.word.clone();
        spawn(async move {
            let res = run_blocking(move || {
                client.add_vocab(
                    &item.word,
                    &item.reading,
                    &item.meaning,
                    item.example.as_deref().unwrap_or(""),
                    if item.tier.is_empty() { None } else { Some(item.tier.as_str()) },
                )
            })
            .await;
            match res {
                Ok(_) => {
                    {
                        let mut added = state.pack_vocab_added.write();
                        if !added.contains(&word_mark) {
                            added.push(word_mark.clone());
                        }
                    }
                    state
                        .status_notice
                        .set(Some(format!("Added \"{word_mark}\" to your deck.")));
                    state.refresh_vocab();
                }
                Err(e) => state.vocab.write().error = Some(e),
            }
        });
    }

    pub fn refresh_llm_config(&mut self) {
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            if let Ok(v) = run_blocking(move || client.get_json("/api/config/llm", 10)).await {
                if let Ok(cfg) = serde_json::from_value::<LlmConfig>(v) {
                    state.llm_config.set(cfg);
                }
            }
        });
    }

    pub fn save_llm_config(
        &mut self,
        preset: String,
        base_url: String,
        model: String,
        api_key: Option<String>,
    ) {
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            let mut body = json!({
                "preset": preset,
                "base_url": base_url,
                "model": model,
            });
            if let Some(k) = api_key.filter(|k| !k.trim().is_empty()) {
                body["api_key"] = json!(k);
            }
            match run_blocking(move || client.put_json("/api/config/llm", &body, 12)).await {
                Ok(v) => {
                    if let Ok(cfg) = serde_json::from_value::<LlmConfig>(v) {
                        state.llm_config.set(cfg);
                    }
                    state
                        .status_notice
                        .set(Some("LLM configuration saved.".to_owned()));
                }
                Err(e) => state.status_notice.set(Some(e)),
            }
        });
    }

    fn chat_history_payload(&self) -> Vec<Value> {
        let items = self.chat_items.read();
        let mut msgs = Vec::new();
        for item in items.iter() {
            match item {
                ChatItem::User(t) | ChatItem::UserVoice { text: t, .. } => {
                    msgs.push(json!({ "role": "user", "content": t }));
                }
                ChatItem::Teacher(m) => {
                    msgs.push(json!({ "role": "assistant", "content": m.assistant_json }));
                }
                ChatItem::Error(_) => {}
            }
        }
        if msgs.len() > 24 {
            msgs.split_off(msgs.len() - 24)
        } else {
            msgs
        }
    }

    pub fn send_chat(&mut self, text: String) {
        let trimmed = text.trim().to_owned();
        if trimmed.is_empty() || *self.chat_pending.read() {
            return;
        }
        self.chat_input.set(String::new());
        self.chat_items.write().push(ChatItem::User(trimmed));
        self.chat_pending.set(true);

        let mut state = *self;
        let client = self.client();
        let messages = self.chat_history_payload();
        let scenario = self.active_scenario.read().as_ref().map(Scenario::to_api);
        let session_id = self.active_session_id.read().clone();
        let settings = self.settings.read().clone();
        let feedback_mode = self.feedback_mode.read().clone();

        spawn(async move {
            let req = ChatRequest {
                messages,
                scenario,
                session_id,
                mode: "chat".to_owned(),
                active_drill_summary: None,
                feedback_mode: Some(feedback_mode),
                speak: settings.autoplay,
                voice: settings.voice.clone(),
                temperature: 0.55,
            };
            let body = serde_json::to_value(&req).unwrap_or_else(|_| json!({}));
            match run_blocking(move || client.post_json("/api/chat", &body, 60)).await {
                Ok(v) => {
                    let msg = teacher_from_value(&v);
                    if !msg.session_id.is_empty() {
                        state.active_session_id.set(Some(msg.session_id.clone()));
                    }
                    let actions = msg.actions.clone();
                    let audio = msg.audio_wav_b64.clone();
                    state.chat_items.write().push(ChatItem::Teacher(msg));
                    let _ = save_history(&state.chat_items.read());
                    if settings.autoplay && !audio.is_empty() {
                        state.play_b64(&audio);
                    }
                    state.apply_actions(&actions);
                    state.refresh_sessions(false);
                    state.refresh_vocab();
                    state.refresh_progress();
                }
                Err(e) => {
                    state.chat_items.write().push(ChatItem::Error(e));
                }
            }
            state.chat_pending.set(false);
        });
    }

    pub fn toggle_record(&mut self, target: RecordingTarget) {
        let current = *self.recording_target.read();
        if current == Some(target) {
            self.stop_record_and_submit(target);
            return;
        }
        if current.is_some() {
            // Stop any other active recording first.
            let _ = self.recorder.read().stop();
            self.recording_target.set(None);
        }
        match self.recorder.read().start() {
            Ok(()) => {
                self.recording_target.set(Some(target));
                self.status_notice.set(None);
            }
            Err(e) => {
                self.status_notice.set(Some(e));
            }
        }
    }

    fn stop_record_and_submit(&mut self, target: RecordingTarget) {
        self.recording_target.set(None);
        let wav = match self.recorder.read().stop() {
            Ok(bytes) => bytes,
            Err(e) => {
                self.status_notice.set(Some(e));
                return;
            }
        };
        let audio_b64 = encode_b64(&wav);
        match target {
            RecordingTarget::Chat => self.submit_speech_chat(audio_b64),
            RecordingTarget::Pronunciation => self.submit_pronunciation(audio_b64),
            RecordingTarget::Reading => self.submit_reading_eval(audio_b64),
            RecordingTarget::Translator => self.submit_translator_eval(audio_b64),
        }
    }

    fn submit_speech_chat(&mut self, audio_b64: String) {
        self.chat_pending.set(true);
        let mut state = *self;
        let client = self.client();
        let messages = self.chat_history_payload();
        let scenario = self.active_scenario.read().as_ref().map(Scenario::to_api);
        let session_id = self.active_session_id.read().clone();
        let settings = self.settings.read().clone();
        let feedback_mode = self.feedback_mode.read().clone();

        spawn(async move {
            let req = SpeechChatRequest {
                audio_b64,
                messages,
                scenario,
                session_id,
                mode: "chat".to_owned(),
                active_drill_summary: None,
                feedback_mode: Some(feedback_mode),
                speak: settings.autoplay,
                voice: settings.voice.clone(),
                target: None,
                level: settings.level.clone(),
                temperature: 0.55,
            };
            let body = serde_json::to_value(&req).unwrap_or_else(|_| json!({}));
            match run_blocking(move || client.post_json("/api/speech/chat", &body, 75)).await {
                Ok(v) => {
                    if !v.get("ok").and_then(|x| x.as_bool()).unwrap_or(false) {
                        let msg = v
                            .get("message")
                            .and_then(|x| x.as_str())
                            .unwrap_or("Didn't catch any speech.")
                            .to_owned();
                        state.status_notice.set(Some(msg));
                        state.chat_pending.set(false);
                        return;
                    }
                    let transcript = v
                        .get("transcript")
                        .and_then(|x| x.as_str())
                        .unwrap_or("")
                        .to_owned();
                    let pron = v.get("pronunciation").and_then(pron_from_report);
                    if !transcript.is_empty() {
                        state.chat_items.write().push(ChatItem::UserVoice {
                            text: transcript,
                            report: pron,
                        });
                    }
                    if let Some(tv) = v.get("teacher") {
                        let msg = teacher_from_value(tv);
                        if !msg.session_id.is_empty() {
                            state.active_session_id.set(Some(msg.session_id.clone()));
                        } else if let Some(sid) = v.get("session_id").and_then(|x| x.as_str()) {
                            if !sid.is_empty() {
                                state.active_session_id.set(Some(sid.to_owned()));
                            }
                        }
                        let audio = msg.audio_wav_b64.clone();
                        let mut actions = msg.actions.clone();
                        if actions.is_empty() {
                            if let Some(arr) = v.get("actions").and_then(|x| x.as_array()) {
                                actions = arr.clone();
                            }
                        }
                        state.chat_items.write().push(ChatItem::Teacher(msg));
                        let _ = save_history(&state.chat_items.read());
                        if settings.autoplay && !audio.is_empty() {
                            state.play_b64(&audio);
                        }
                        state.apply_actions(&actions);
                    }
                    state.refresh_sessions(false);
                    state.refresh_vocab();
                    state.refresh_progress();
                }
                Err(e) => {
                    state.chat_items.write().push(ChatItem::Error(e));
                }
            }
            state.chat_pending.set(false);
        });
    }

    fn submit_pronunciation(&mut self, audio_b64: String) {
        let target = self.pron.read().target.clone();
        if target.trim().is_empty() {
            return;
        }
        self.last_pron_audio_b64.set(Some(audio_b64.clone()));
        self.pitch_compare.set(None);
        self.pitch_error.set(None);
        {
            let mut p = self.pron.write();
            p.pending = true;
            p.error = None;
        }
        let mut state = *self;
        let client = self.client();
        let voice = self.settings.read().voice.clone();
        let focus = self.pron.read().focus_hint.clone();

        spawn(async move {
            let body = json!({
                "audio_b64": audio_b64,
                "target": target,
                "voice": voice,
                "active_drill_summary": focus,
            });
            match run_blocking(move || client.post_json("/api/pronounce", &body, 60)).await {
                Ok(v) => {
                    let mut report = v
                        .get("pronunciation")
                        .and_then(pron_from_report)
                        .unwrap_or_default();
                    if let Some(r) = v.get("target_reading").and_then(|x| x.as_str()) {
                        report.target_reading = r.to_owned();
                    }
                    if let Some(ro) = v.get("target_romaji").and_then(|x| x.as_str()) {
                        report.target_romaji = ro.to_owned();
                    }
                    if let Some(tv) = v.get("teacher") {
                        let t = teacher_from_value(tv);
                        report.coach_reply = t.reply;
                        report.coach_tip = t.tip;
                    }
                    {
                        let mut p = state.pron.write();
                        if !report.target_reading.is_empty() {
                            p.reading = report.target_reading.clone();
                        }
                        if !report.target_romaji.is_empty() {
                            p.romaji = report.target_romaji.clone();
                        }
                        p.result = Some(report);
                        p.pending = false;
                    }
                    if let Some(arr) = v.get("actions").and_then(|x| x.as_array()) {
                        state.apply_actions(arr);
                    }
                    state.refresh_weak_phonemes();
                }
                Err(e) => {
                    let mut p = state.pron.write();
                    p.error = Some(e);
                    p.pending = false;
                }
            }
        });
    }

    pub fn generate_reading(&mut self, custom_text: String) {
        let topic = self.reading_topic_input.read().clone();
        {
            let mut r = self.reading.write();
            r.generating = true;
            r.error = None;
        }
        let mut state = *self;
        let client = self.client();
        let level = self.settings.read().level.clone();

        spawn(async move {
            let body = json!({
                "level": level,
                "topic": topic,
                "custom_text": custom_text,
            });
            match run_blocking(move || client.post_json("/api/reading/generate", &body, 60)).await {
                Ok(v) => {
                    let passage = ReadingPassage {
                        title: v
                            .get("title")
                            .and_then(|x| x.as_str())
                            .unwrap_or("Reading Practice")
                            .to_owned(),
                        passage: v
                            .get("passage")
                            .and_then(|x| x.as_str())
                            .unwrap_or("")
                            .to_owned(),
                        reading: v
                            .get("reading")
                            .and_then(|x| x.as_str())
                            .unwrap_or("")
                            .to_owned(),
                        translation: v
                            .get("translation")
                            .and_then(|x| x.as_str())
                            .unwrap_or("")
                            .to_owned(),
                        target_vocab: v
                            .get("target_vocab")
                            .and_then(|x| serde_json::from_value(x.clone()).ok())
                            .unwrap_or_default(),
                        focus: v
                            .get("focus")
                            .and_then(|x| x.as_str())
                            .unwrap_or("")
                            .to_owned(),
                    };
                    let mut r = state.reading.write();
                    r.set_passage(passage);
                    r.generating = false;
                    state.reading_tokens.set(Vec::new());
                }
                Err(e) => {
                    let mut r = state.reading.write();
                    r.error = Some(e);
                    r.generating = false;
                }
            }
        });
    }

    fn submit_reading_eval(&mut self, audio_b64: String) {
        let Some(passage) = self.reading.read().passage.clone() else {
            return;
        };
        {
            let mut r = self.reading.write();
            r.pending = true;
            r.error = None;
        }
        let mut state = *self;
        let client = self.client();
        let voice = self.settings.read().voice.clone();

        spawn(async move {
            let body = json!({
                "audio_b64": audio_b64,
                "title": passage.title,
                "passage": passage.passage,
                "target_vocab": passage.target_vocab,
                "voice": voice,
            });
            match run_blocking(move || client.post_json("/api/reading/evaluate", &body, 75)).await {
                Ok(v) => {
                    let transcript = v
                        .get("transcript")
                        .and_then(|x| x.as_str())
                        .unwrap_or("")
                        .to_owned();
                    let pron = v.get("pronunciation").and_then(pron_from_report);
                    let teacher = v.get("teacher").map(teacher_from_value).unwrap_or_default();
                    {
                        let mut r = state.reading.write();
                        r.transcript = transcript;
                        r.pronunciation = pron;
                        r.coach_reply = teacher.reply;
                        r.coach_tip = teacher.tip;
                        r.pending = false;
                    }
                    if let Some(arr) = v.get("actions").and_then(|x| x.as_array()) {
                        state.apply_actions(arr);
                    }
                }
                Err(e) => {
                    let mut r = state.reading.write();
                    r.error = Some(e);
                    r.pending = false;
                }
            }
        });
    }

    pub fn generate_translation_prompt(&mut self) {
        let (direction, listening_only) = {
            let mut t = self.translator.write();
            t.generating = true;
            t.error = None;
            (t.direction.clone(), t.listening_only)
        };
        let mut state = *self;
        let client = self.client();
        let settings = self.settings.read().clone();

        spawn(async move {
            let body = json!({
                "direction": direction,
                "level": settings.level,
                "listening_only": listening_only,
                "voice": settings.voice,
            });
            match run_blocking(move || client.post_json("/api/translate/generate", &body, 60)).await
            {
                Ok(v) => {
                    let prompt = TranslationPrompt {
                        direction: v
                            .get("direction")
                            .and_then(|x| x.as_str())
                            .unwrap_or(&direction)
                            .to_owned(),
                        source_text: v
                            .get("source_text")
                            .and_then(|x| x.as_str())
                            .unwrap_or("")
                            .to_owned(),
                        reference_translation: v
                            .get("reference_translation")
                            .and_then(|x| x.as_str())
                            .unwrap_or("")
                            .to_owned(),
                        target_vocab: v
                            .get("target_vocab")
                            .and_then(|x| serde_json::from_value(x.clone()).ok())
                            .unwrap_or_default(),
                        listening_only: v
                            .get("listening_only")
                            .and_then(|x| x.as_bool())
                            .unwrap_or(listening_only),
                        audio_wav_b64: v
                            .get("audio_wav_b64")
                            .and_then(|x| x.as_str())
                            .unwrap_or("")
                            .to_owned(),
                        audio_ms: v.get("audio_ms").and_then(|x| x.as_i64()).unwrap_or(0),
                    };
                    let audio = prompt.audio_wav_b64.clone();
                    {
                        let mut t = state.translator.write();
                        t.set_prompt(prompt);
                        t.generating = false;
                    }
                    if !audio.is_empty() && (listening_only || settings.autoplay) {
                        state.play_b64(&audio);
                    }
                }
                Err(e) => {
                    let mut t = state.translator.write();
                    t.error = Some(e);
                    t.generating = false;
                }
            }
        });
    }

    fn submit_translator_eval(&mut self, audio_b64: String) {
        let Some(prompt) = self.translator.read().prompt.clone() else {
            return;
        };
        {
            let mut t = self.translator.write();
            t.pending = true;
            t.error = None;
        }
        let mut state = *self;
        let client = self.client();
        let voice = self.settings.read().voice.clone();

        spawn(async move {
            let body = json!({
                "audio_b64": audio_b64,
                "direction": prompt.direction,
                "source_text": prompt.source_text,
                "reference_translation": prompt.reference_translation,
                "target_vocab": prompt.target_vocab,
                "voice": voice,
            });
            match run_blocking(move || client.post_json("/api/translate/evaluate", &body, 75)).await
            {
                Ok(v) => {
                    if !v.get("ok").and_then(|x| x.as_bool()).unwrap_or(false) {
                        let msg = v
                            .get("message")
                            .and_then(|x| x.as_str())
                            .unwrap_or("Didn't catch your translation.")
                            .to_owned();
                        let mut t = state.translator.write();
                        t.error = Some(msg);
                        t.pending = false;
                        return;
                    }
                    let transcript = v
                        .get("transcript")
                        .and_then(|x| x.as_str())
                        .unwrap_or("")
                        .to_owned();
                    let pron: Option<PronResult> =
                        v.get("pronunciation").and_then(pron_from_report);
                    let grade: Option<TranslationGrade> = v
                        .get("grade")
                        .filter(|g| g.is_object())
                        .and_then(|g| serde_json::from_value(g.clone()).ok());
                    let teacher = v.get("teacher").map(teacher_from_value).unwrap_or_default();
                    {
                        let mut t = state.translator.write();
                        t.transcript = transcript;
                        t.pronunciation = pron;
                        t.grade = grade;
                        t.coach_reply = teacher.reply;
                        t.coach_tip = teacher.tip;
                        t.pending = false;
                    }
                    if let Some(arr) = v.get("actions").and_then(|x| x.as_array()) {
                        state.apply_actions(arr);
                    }
                }
                Err(e) => {
                    let mut t = state.translator.write();
                    t.error = Some(e);
                    t.pending = false;
                }
            }
        });
    }

    pub fn refresh_vocab(&mut self) {
        let (status, query) = {
            let mut v = self.vocab.write();
            v.loading = true;
            v.error = None;
            (v.filter_status.clone(), v.search_query.clone())
        };
        let mut state = *self;
        let client = self.client();

        let mut params = vec!["limit=120".to_owned()];
        if status != "all" {
            params.push(format!("status={}", url_encode(&status)));
        }
        if !query.trim().is_empty() {
            params.push(format!("q={}", url_encode(query.trim())));
        }
        let path = format!("/api/vocab?{}", params.join("&"));

        spawn(async move {
            let res = run_blocking(move || {
                let mut store = OfflineSrsStore::open_default();
                if store.pending_count() > 0 {
                    let _ = store.flush_to_server(&client);
                }
                let fetched = client.get_json(&path, 12);
                match fetched {
                    Ok(v) => {
                        let cards: Vec<VocabCard> = v
                            .get("words")
                            .and_then(|x| serde_json::from_value(x.clone()).ok())
                            .unwrap_or_default();
                        let counts: VocabCounts = v
                            .get("counts")
                            .and_then(|x| serde_json::from_value(x.clone()).ok())
                            .unwrap_or_default();
                        let _ = store.cache_cards(&cards);
                        Ok((cards, counts, store.pending_count()))
                    }
                    Err(e) => {
                        let cached = store.load_cached_cards();
                        Err((e, cached, store.pending_count()))
                    }
                }
            })
            .await;

            match res {
                Ok((cards, counts, pending)) => {
                    let mut st = state.vocab.write();
                    st.cards = cards;
                    st.counts = counts;
                    st.loading = false;
                    state.offline_queue_count.set(pending);
                }
                Err((e, cached, pending)) => {
                    let mut st = state.vocab.write();
                    if !cached.is_empty() {
                        st.cards = cached;
                        st.error = Some("Offline mode — showing locally cached cards.".to_owned());
                    } else {
                        st.error = Some(e);
                    }
                    st.loading = false;
                    state.offline_queue_count.set(pending);
                }
            }
        });
    }

    pub fn start_vocab_review(&mut self) {
        let mut state = *self;
        let client = self.client();
        self.vocab.write().loading = true;

        spawn(async move {
            let res = run_blocking(move || {
                let store = OfflineSrsStore::open_default();
                match client.get_json("/api/vocab/due?limit=30", 12) {
                    Ok(v) => Ok(v),
                    Err(e) => {
                        let cached = store.load_cached_cards();
                        Err((e, cached))
                    }
                }
            })
            .await;

            match res {
                Ok(v) => {
                    let due: Vec<VocabCard> = v
                        .get("words")
                        .and_then(|x| serde_json::from_value(x.clone()).ok())
                        .unwrap_or_default();
                    let counts: VocabCounts = v
                        .get("counts")
                        .and_then(|x| serde_json::from_value(x.clone()).ok())
                        .unwrap_or_default();
                    let mut st = state.vocab.write();
                    st.counts = counts;
                    st.loading = false;
                    if due.is_empty() {
                        st.error = Some("No cards due right now — nice work!".to_owned());
                    } else {
                        st.start_review(due);
                    }
                }
                Err((e, cached)) => {
                    let mut st = state.vocab.write();
                    st.loading = false;
                    if !cached.is_empty() {
                        st.start_review(cached);
                        state.status_notice.set(Some(
                            "Offline review mode — grades will queue locally.".to_owned(),
                        ));
                    } else {
                        st.error = Some(e);
                    }
                }
            }
        });
    }

    pub fn grade_vocab_card(&mut self, word: String, grade: &'static str) {
        let mut state = *self;
        let client = self.client();
        self.vocab.write().advance_review();

        spawn(async move {
            let res = run_blocking(move || {
                let mut store = OfflineSrsStore::open_default();
                match client.review_vocab(&word, grade) {
                    Ok(v) => {
                        if store.pending_count() > 0 {
                            let _ = store.flush_to_server(&client);
                        }
                        Ok((v, store.pending_count()))
                    }
                    Err(_) => {
                        let _ = store.queue_review_key(&word, grade);
                        Err(store.pending_count())
                    }
                }
            })
            .await;

            match res {
                Ok((v, pending)) => {
                    if let Some(c) = v
                        .get("counts")
                        .and_then(|x| serde_json::from_value::<VocabCounts>(x.clone()).ok())
                    {
                        state.vocab.write().counts = c;
                    }
                    state.offline_queue_count.set(pending);
                    state.refresh_vocab();
                    state.refresh_daily_plan();
                }
                Err(pending) => {
                    state.offline_queue_count.set(pending);
                    state.status_notice.set(Some(format!(
                        "Review queued offline ({pending} pending)."
                    )));
                }
            }
        });
    }

    pub fn request_session_debrief(&mut self) {
        if *self.debrief_pending.read() || *self.chat_pending.read() {
            return;
        }
        let sid = self
            .active_session_id
            .read()
            .clone()
            .unwrap_or_else(|| "default".to_owned());
        self.debrief_pending.set(true);
        self.chat_pending.set(true);

        let mut state = *self;
        let client = self.client();
        spawn(async move {
            match run_blocking(move || client.session_debrief(&sid)).await {
                Ok(resp) => {
                    let mut msg = resp.debrief;
                    if msg.tool_events.is_empty() && !resp.tool_events.is_empty() {
                        msg.tool_events = resp.tool_events;
                    }
                    if msg.assistant_json.is_empty() {
                        msg.assistant_json = compact_teacher_json(&msg);
                    }
                    state.chat_items.write().push(ChatItem::Teacher(msg));
                    let _ = save_history(&state.chat_items.read());
                    if !resp.actions.is_empty() {
                        state.apply_actions(&resp.actions);
                    }
                }
                Err(e) => {
                    state.chat_items.write().push(ChatItem::Error(e));
                }
            }
            state.debrief_pending.set(false);
            state.chat_pending.set(false);
        });
    }

    pub fn start_hvpt_quiz(&mut self) {
        if *self.hvpt_loading.read() {
            return;
        }
        self.hvpt_loading.set(true);
        self.hvpt_error.set(None);
        self.hvpt_picked.set(None);

        let mut state = *self;
        let client = self.client();
        let pack = self.target_lang.read().clone();
        spawn(async move {
            match run_blocking(move || client.hvpt_quiz(Some(&pack), None, true)).await {
                Ok(quiz) => {
                    if !quiz.audio_wav_b64.is_empty() {
                        state.play_b64(&quiz.audio_wav_b64);
                    }
                    state.hvpt_quiz.set(Some(quiz));
                }
                Err(e) => state.hvpt_error.set(Some(e)),
            }
            state.hvpt_loading.set(false);
        });
    }

    pub fn fetch_cloze_card(&mut self) {
        if *self.cloze_loading.read() {
            return;
        }
        self.cloze_loading.set(true);
        self.cloze_error.set(None);
        self.cloze_revealed.set(false);

        let mut state = *self;
        let client = self.client();
        let pack = self.target_lang.read().clone();
        spawn(async move {
            match run_blocking(move || client.cloze_card(Some(&pack), None)).await {
                Ok(card) => state.cloze_card.set(Some(card)),
                Err(e) => state.cloze_error.set(Some(e)),
            }
            state.cloze_loading.set(false);
        });
    }

    pub fn grade_cloze_card(&mut self, word: String, grade: &'static str) {
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            let body = json!({ "word": word, "grade": grade });
            match run_blocking(move || client.post_json("/api/vocab/review", &body, 10)).await {
                Ok(v) => {
                    if let Some(c) = v
                        .get("counts")
                        .and_then(|x| serde_json::from_value::<VocabCounts>(x.clone()).ok())
                    {
                        state.vocab.write().counts = c;
                    }
                }
                Err(e) => state.cloze_error.set(Some(e)),
            }
            state.fetch_cloze_card();
        });
    }

    pub fn apply_actions(&mut self, raw_actions: &[Value]) {
        let actions = ClientAction::parse_all(raw_actions);
        for act in actions {
            match &act {
                ClientAction::StartDrill { drill_type, .. } => match drill_type.as_str() {
                    "pronunciation" => {
                        self.pron.write().apply_action(&act);
                        self.tab.set(TabMode::Practice);
                        self.practice_sub.set(PracticeSubMode::Pronunciation);
                    }
                    "reading" => {
                        self.reading.write().apply_action(&act);
                        self.tab.set(TabMode::Practice);
                        self.practice_sub.set(PracticeSubMode::Reading);
                    }
                    "translation" => {
                        self.translator.write().apply_action(&act);
                        self.tab.set(TabMode::Practice);
                        self.practice_sub.set(PracticeSubMode::Translator);
                    }
                    "vocab_review" => {
                        self.vocab.write().apply_action(&act);
                        self.tab.set(TabMode::Vocab);
                        if self.vocab.read().review_queue.is_empty() {
                            self.start_vocab_review();
                        }
                    }
                    _ => {}
                },
                ClientAction::StartScenario { scenario } => {
                    let title = if scenario.title_ja.is_empty() {
                        scenario.en.clone()
                    } else {
                        scenario.title_ja.clone()
                    };
                    self.create_session(title, Some(scenario.clone()));
                }
                ClientAction::StartFreeTalk { .. } => {
                    self.active_scenario.set(None);
                    self.tab.set(TabMode::Chat);
                }
                ClientAction::SetLevel { level } => {
                    self.set_level(level.clone());
                }
                ClientAction::PlayAudio {
                    text,
                    voice,
                    speed,
                    audio_wav_b64,
                    ..
                } => {
                    if !audio_wav_b64.is_empty() {
                        self.play_b64(audio_wav_b64);
                    } else if !text.is_empty() {
                        let v = if voice.is_empty() {
                            None
                        } else {
                            Some(voice.clone())
                        };
                        self.play_tts(text.clone(), v, *speed);
                    }
                }
                ClientAction::AdvanceDrillItem { .. } | ClientAction::RepeatDrillItem { .. } => {
                    self.pron.write().apply_action(&act);
                }
                ClientAction::SetReadingPassage(_) | ClientAction::HighlightReadingSegment(_) => {
                    self.reading.write().apply_action(&act);
                }
                ClientAction::NextTranslationPrompt(p) => {
                    let audio = p.audio_wav_b64.clone();
                    self.translator.write().apply_action(&act);
                    if !audio.is_empty() {
                        self.play_b64(&audio);
                    }
                }
                ClientAction::GradeTranslation(_) => {
                    self.translator.write().apply_action(&act);
                }
                ClientAction::NextVocabCard { .. } => {
                    self.vocab.write().apply_action(&act);
                    self.tab.set(TabMode::Vocab);
                }
                ClientAction::EndDrill { summary } => {
                    if !summary.is_empty() {
                        self.status_notice.set(Some(summary.clone()));
                    }
                }
            }
        }
    }

    // -----------------------------------------------------------------------
    // v0.0.5: Multi-User Auth & Admin Controls
    // -----------------------------------------------------------------------

    pub fn refresh_auth_status(&mut self) {
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            if let Ok(status) = run_blocking(move || client.auth_status()).await {
                let is_admin = status.authenticated
                    && status.user.as_ref().map(|u| u.is_admin).unwrap_or(false);
                state.auth_status.set(Some(status));
                if is_admin {
                    state.refresh_auth_invites();
                } else {
                    state.auth_invites.set(Vec::new());
                }
            }
        });
    }

    pub fn auth_login(&mut self, username: String, password: String) {
        let user = username.trim().to_owned();
        if user.is_empty() || password.is_empty() || *self.auth_loading.read() {
            return;
        }
        self.auth_loading.set(true);
        self.auth_error.set(None);
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            match run_blocking(move || client.auth_login(&user, &password, "Kotoba Android")).await
            {
                Ok(resp) => {
                    {
                        let mut s = state.settings.write();
                        s.api_token = resp.token.clone();
                        let _ = save_settings(&s);
                    }
                    state
                        .status_notice
                        .set(Some(format!("Signed in as {}.", resp.user.username)));
                    state.bootstrap();
                }
                Err(e) => state.auth_error.set(Some(e)),
            }
            state.auth_loading.set(false);
        });
    }

    pub fn auth_register(&mut self, username: String, password: String, invite_code: String) {
        let user = username.trim().to_owned();
        let inv = invite_code.trim().to_owned();
        if user.is_empty() || password.is_empty() || *self.auth_loading.read() {
            return;
        }
        self.auth_loading.set(true);
        self.auth_error.set(None);
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            match run_blocking(move || {
                client.auth_register(&user, &password, &user, &inv, "Kotoba Android")
            })
            .await
            {
                Ok(resp) => {
                    {
                        let mut s = state.settings.write();
                        s.api_token = resp.token.clone();
                        let _ = save_settings(&s);
                    }
                    state
                        .status_notice
                        .set(Some(format!("Registered and signed in as {}.", resp.user.username)));
                    state.bootstrap();
                }
                Err(e) => state.auth_error.set(Some(e)),
            }
            state.auth_loading.set(false);
        });
    }

    pub fn auth_logout(&mut self) {
        if *self.auth_loading.read() {
            return;
        }
        self.auth_loading.set(true);
        self.auth_error.set(None);
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            let _ = run_blocking(move || client.auth_logout()).await;
            {
                let mut s = state.settings.write();
                s.api_token.clear();
                let _ = save_settings(&s);
            }
            state.auth_invites.set(Vec::new());
            state.status_notice.set(Some("Signed out.".to_owned()));
            state.refresh_auth_status();
            state.auth_loading.set(false);
        });
    }

    pub fn auth_set_signup_mode(&mut self, mode: String) {
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            match run_blocking(move || client.auth_set_signup_mode(&mode)).await {
                Ok(new_mode) => {
                    if let Some(st) = state.auth_status.write().as_mut() {
                        st.signup_mode = new_mode.clone();
                    }
                    state
                        .status_notice
                        .set(Some(format!("Signup mode set to {new_mode}.")));
                }
                Err(e) => state.auth_error.set(Some(e)),
            }
        });
    }

    pub fn refresh_auth_invites(&mut self) {
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            if let Ok(resp) = run_blocking(move || client.auth_list_invites()).await {
                state.auth_invites.set(resp.invites);
            }
        });
    }

    pub fn auth_create_invite(&mut self) {
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            match run_blocking(move || client.auth_create_invite(1, 7)).await {
                Ok(inv) => {
                    state
                        .status_notice
                        .set(Some(format!("Created invite code: {}", inv.code)));
                    state.refresh_auth_invites();
                }
                Err(e) => state.auth_error.set(Some(e)),
            }
        });
    }

    pub fn auth_delete_invite(&mut self, code: String) {
        let mut state = *self;
        let client = self.client();
        let code_rm = code.clone();
        spawn(async move {
            match run_blocking(move || client.auth_delete_invite(&code)).await {
                Ok(()) => {
                    state.auth_invites.write().retain(|i| i.code != code_rm);
                }
                Err(e) => state.auth_error.set(Some(e)),
            }
        });
    }

    // -----------------------------------------------------------------------
    // v0.0.5: Two-Tier Dictionaries
    // -----------------------------------------------------------------------

    pub fn refresh_dictionaries(&mut self) {
        self.dictionaries_loading.set(true);
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            if let Ok(resp) = run_blocking(move || client.list_dictionaries()).await {
                state.dictionaries.set(resp.dictionaries);
            }
            state.dictionaries_loading.set(false);
        });
    }

    pub fn install_full_dictionary(&mut self, lang: String) {
        if self.dict_action_lang.read().is_some() {
            return;
        }
        self.dict_action_lang.set(Some(lang.clone()));
        let mut state = *self;
        let client = self.client();
        let lang_lbl = lang.to_uppercase();
        spawn(async move {
            match run_blocking(move || client.install_full_dictionary(&lang)).await {
                Ok(_) => {
                    state.status_notice.set(Some(format!(
                        "Full dictionary install triggered for {lang_lbl}."
                    )));
                    state.refresh_dictionaries();
                }
                Err(e) => state.status_notice.set(Some(e)),
            }
            state.dict_action_lang.set(None);
        });
    }

    pub fn delete_full_dictionary(&mut self, lang: String) {
        if self.dict_action_lang.read().is_some() {
            return;
        }
        self.dict_action_lang.set(Some(lang.clone()));
        let mut state = *self;
        let client = self.client();
        let lang_lbl = lang.to_uppercase();
        spawn(async move {
            match run_blocking(move || client.delete_full_dictionary(&lang)).await {
                Ok(()) => {
                    state.status_notice.set(Some(format!(
                        "Removed full dictionary for {lang_lbl}."
                    )));
                    state.refresh_dictionaries();
                }
                Err(e) => state.status_notice.set(Some(e)),
            }
            state.dict_action_lang.set(None);
        });
    }

    pub fn search_dictionary_scoped(&mut self, query: String) {
        let q = query.trim().to_owned();
        if q.is_empty() {
            self.dict_search_results.set(Vec::new());
            return;
        }
        self.dict_search_loading.set(true);
        let mut state = *self;
        let client = self.client();
        let lang = self.target_lang.read().clone();
        let scope = self.dict_scope.read().clone();
        spawn(async move {
            match run_blocking(move || client.search_dictionary_scoped(&q, &lang, &scope)).await {
                Ok(v) => {
                    let items = v
                        .get("results")
                        .or_else(|| v.get("entries"))
                        .or_else(|| v.get("items"))
                        .and_then(|x| x.as_array())
                        .cloned()
                        .unwrap_or_default();
                    state.dict_search_results.set(items);
                }
                Err(e) => state.vocab.write().error = Some(e),
            }
            state.dict_search_loading.set(false);
        });
    }

    pub fn add_dict_entry_to_deck(
        &mut self,
        word: String,
        reading: String,
        meaning: String,
        tier: String,
    ) {
        if word.trim().is_empty() {
            return;
        }
        let mut state = *self;
        let client = self.client();
        let word_mark = word.clone();
        spawn(async move {
            let res = run_blocking(move || {
                let tier_opt = if tier.trim().is_empty() {
                    None
                } else {
                    Some(tier.as_str())
                };
                client.add_vocab(&word, &reading, &meaning, "", tier_opt)
            })
            .await;
            match res {
                Ok(_) => {
                    {
                        let mut added = state.pack_vocab_added.write();
                        if !added.contains(&word_mark) {
                            added.push(word_mark.clone());
                        }
                    }
                    state
                        .status_notice
                        .set(Some(format!("Added \"{word_mark}\" to your deck.")));
                    state.refresh_vocab();
                }
                Err(e) => state.vocab.write().error = Some(e),
            }
        });
    }

    // -----------------------------------------------------------------------
    // v0.0.5: Multi-Mode SRS Queue
    // -----------------------------------------------------------------------

    pub fn start_srs_mode_review(&mut self, mode: String) {
        if *self.srs_queue_loading.read() {
            return;
        }
        self.srs_mode.set(mode.clone());
        self.srs_queue_loading.set(true);
        self.srs_queue_error.set(None);
        let mut state = *self;
        let client = self.client();
        let mode_req = mode.clone();
        spawn(async move {
            match run_blocking(move || client.get_srs_queue(&mode_req, 20)).await {
                Ok(resp) => {
                    if resp.cards.is_empty() {
                        state
                            .srs_queue_error
                            .set(Some("No due cards for this SRS mode right now!".to_owned()));
                        state.srs_queue_active.set(false);
                    } else {
                        let first_audio = resp.cards[0].audio_b64.clone();
                        let first_word = resp.cards[0].word.clone();
                        state.srs_queue.set(resp.cards);
                        state.srs_queue_index.set(0);
                        state.srs_queue_reveal.set(false);
                        state.srs_queue_active.set(true);
                        if mode == "listening" {
                            if !first_audio.is_empty() {
                                state.play_b64(&first_audio);
                            } else if !first_word.is_empty() {
                                state.play_tts(first_word, None, 0.90);
                            }
                        }
                    }
                }
                Err(e) => state.srs_queue_error.set(Some(e)),
            }
            state.srs_queue_loading.set(false);
        });
    }

    pub fn grade_srs_study_card(&mut self, word: String, grade: &'static str) {
        let next_idx = *self.srs_queue_index.read() + 1;
        let queue_len = self.srs_queue.read().len();
        let mode = self.srs_mode.read().clone();
        if next_idx >= queue_len {
            self.srs_queue_active.set(false);
            self.srs_queue_index.set(0);
            self.srs_queue_reveal.set(false);
            self.status_notice
                .set(Some("SRS review session complete!".to_owned()));
        } else {
            self.srs_queue_index.set(next_idx);
            self.srs_queue_reveal.set(false);
            if mode == "listening" {
                let next_card = self.srs_queue.read().get(next_idx).cloned();
                if let Some(c) = next_card {
                    if !c.audio_b64.is_empty() {
                        self.play_b64(&c.audio_b64);
                    } else if !c.word.is_empty() {
                        self.play_tts(c.word, None, 0.90);
                    }
                }
            }
        }

        let mut state = *self;
        let client = self.client();
        spawn(async move {
            let res = run_blocking(move || {
                let mut store = OfflineSrsStore::open_default();
                match client.review_vocab(&word, grade) {
                    Ok(v) => {
                        if store.pending_count() > 0 {
                            let _ = store.flush_to_server(&client);
                        }
                        Ok((v, store.pending_count()))
                    }
                    Err(_) => {
                        let _ = store.queue_review_key(&word, grade);
                        Err(store.pending_count())
                    }
                }
            })
            .await;

            match res {
                Ok((v, pending)) => {
                    if let Some(c) = v
                        .get("counts")
                        .and_then(|x| serde_json::from_value::<VocabCounts>(x.clone()).ok())
                    {
                        state.vocab.write().counts = c;
                    }
                    state.offline_queue_count.set(pending);
                    state.refresh_vocab();
                    state.refresh_daily_plan();
                }
                Err(pending) => {
                    state.offline_queue_count.set(pending);
                }
            }
        });
    }

    // -----------------------------------------------------------------------
    // v0.0.5: Weak-Phoneme Tracker & Pitch-Contour Shadowing
    // -----------------------------------------------------------------------

    pub fn refresh_weak_phonemes(&mut self) {
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            if let Ok(resp) = run_blocking(move || client.get_weak_phonemes(None)).await {
                state.weak_phonemes.set(resp.weak_phonemes);
            }
        });
    }

    pub fn compare_pitch_shadowing(&mut self) {
        if *self.pitch_loading.read() {
            return;
        }
        let text = self.pron.read().target.clone();
        let Some(audio_b64) = self.last_pron_audio_b64.read().clone() else {
            self.pitch_error
                .set(Some("Record your voice first to compare pitch contour.".to_owned()));
            return;
        };
        if text.trim().is_empty() {
            return;
        }
        self.pitch_loading.set(true);
        self.pitch_error.set(None);
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            match run_blocking(move || client.compare_shadowing(&text, &audio_b64)).await {
                Ok(resp) => state.pitch_compare.set(Some(resp)),
                Err(e) => state.pitch_error.set(Some(e)),
            }
            state.pitch_loading.set(false);
        });
    }

    // -----------------------------------------------------------------------
    // v0.0.5: Immersion Library, Subtitles & i+1 Story Generator
    // -----------------------------------------------------------------------

    pub fn refresh_library(&mut self) {
        self.library_loading.set(true);
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            if let Ok(resp) = run_blocking(move || client.list_library(None)).await {
                state.library_items.set(resp.items);
            }
            state.library_loading.set(false);
        });
    }

    pub fn save_to_library(&mut self, title: String, text: String, source_type: String) {
        let trimmed = text.trim().to_owned();
        if trimmed.is_empty() || *self.library_saving.read() {
            return;
        }
        let clean_title = if title.trim().is_empty() {
            trimmed.chars().take(28).collect::<String>()
        } else {
            title.trim().to_owned()
        };
        self.library_saving.set(true);
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            match run_blocking(move || client.save_library_item(&clean_title, &trimmed, &source_type))
                .await
            {
                Ok(item) => {
                    state
                        .status_notice
                        .set(Some(format!("Saved \"{}\" to Library.", item.title)));
                    state.refresh_library();
                }
                Err(e) => state.status_notice.set(Some(e)),
            }
            state.library_saving.set(false);
        });
    }

    pub fn open_library_item(&mut self, item_id: String) {
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            match run_blocking(move || client.get_library_item(&item_id)).await {
                Ok(v) => {
                    let item = v.get("item").unwrap_or(&v);
                    let title = item
                        .get("title")
                        .and_then(|x| x.as_str())
                        .unwrap_or("Saved Text")
                        .to_owned();
                    let text = item
                        .get("text")
                        .and_then(|x| x.as_str())
                        .unwrap_or("")
                        .to_owned();
                    if !text.is_empty() {
                        let passage = ReadingPassage {
                            title,
                            passage: text.clone(),
                            reading: String::new(),
                            translation: String::new(),
                            target_vocab: Vec::new(),
                            focus: "Library Text".to_owned(),
                        };
                        state.reading.write().set_passage(passage);
                        state.reading_tokens.set(Vec::new());
                        state.reading_custom_input.set(text);
                    }
                }
                Err(e) => state.status_notice.set(Some(e)),
            }
        });
    }

    pub fn delete_library_item(&mut self, item_id: String) {
        let mut state = *self;
        let client = self.client();
        let rm_id = item_id.clone();
        spawn(async move {
            match run_blocking(move || client.delete_library_item(&item_id)).await {
                Ok(()) => {
                    state.library_items.write().retain(|it| it.id != rm_id);
                }
                Err(e) => state.status_notice.set(Some(e)),
            }
        });
    }

    pub fn generate_i_plus_one_story(&mut self, topic: String) {
        if *self.story_generating.read() {
            return;
        }
        self.story_generating.set(true);
        self.reading.write().error = None;
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            match run_blocking(move || client.generate_i_plus_one_story(&topic, true)).await {
                Ok(v) => {
                    let title = v
                        .get("title")
                        .and_then(|x| x.as_str())
                        .unwrap_or("i+1 Story")
                        .to_owned();
                    let passage_text = v
                        .get("passage")
                        .or_else(|| v.get("story"))
                        .or_else(|| v.get("text"))
                        .and_then(|x| x.as_str())
                        .unwrap_or("")
                        .to_owned();
                    let reading = v
                        .get("reading")
                        .and_then(|x| x.as_str())
                        .unwrap_or("")
                        .to_owned();
                    let translation = v
                        .get("translation")
                        .and_then(|x| x.as_str())
                        .unwrap_or("")
                        .to_owned();
                    let target_vocab: Vec<String> = v
                        .get("target_vocab")
                        .or_else(|| v.get("new_words"))
                        .and_then(|x| serde_json::from_value(x.clone()).ok())
                        .unwrap_or_default();
                    let passage = ReadingPassage {
                        title,
                        passage: passage_text,
                        reading,
                        translation,
                        target_vocab,
                        focus: "i+1 Story".to_owned(),
                    };
                    state.reading.write().set_passage(passage);
                    state.reading_tokens.set(Vec::new());
                    state.refresh_library();
                }
                Err(e) => state.reading.write().error = Some(e),
            }
            state.story_generating.set(false);
        });
    }

    pub fn mine_subtitles(&mut self, raw_text: String) {
        let trimmed = raw_text.trim().to_owned();
        if trimmed.is_empty() || *self.subtitle_loading.read() {
            return;
        }
        self.subtitle_loading.set(true);
        self.subtitle_error.set(None);
        let mut state = *self;
        let client = self.client();
        let lang = self.target_lang.read().clone();
        spawn(async move {
            match run_blocking(move || client.mine_subtitles(&trimmed, Some(&lang))).await {
                Ok(resp) => state.subtitle_result.set(Some(resp)),
                Err(e) => state.subtitle_error.set(Some(e)),
            }
            state.subtitle_loading.set(false);
        });
    }

    pub fn add_subtitle_candidate_to_deck(&mut self, cand: SubtitleCandidate) {
        let word = if !cand.lemma.trim().is_empty() {
            cand.lemma.clone()
        } else {
            cand.target_word.clone()
        };
        if word.trim().is_empty() {
            return;
        }
        let mut state = *self;
        let client = self.client();
        let key_mark = format!("{}:{}", cand.target_word, cand.start_ms);
        let word_lbl = word.clone();
        spawn(async move {
            let res = run_blocking(move || {
                client.add_vocab_with_context(
                    &word,
                    &cand.reading,
                    &cand.meaning,
                    &cand.sentence,
                    "subtitles",
                )
            })
            .await;
            match res {
                Ok(_) => {
                    {
                        let mut added = state.subtitle_added.write();
                        if !added.contains(&key_mark) {
                            added.push(key_mark);
                        }
                    }
                    state
                        .status_notice
                        .set(Some(format!("Mined \"{word_lbl}\" with subtitle context.")));
                    state.refresh_vocab();
                }
                Err(e) => state.subtitle_error.set(Some(e)),
            }
        });
    }

    // -----------------------------------------------------------------------
    // v0.0.5: Guided Unit Path, Script Trainer, Mistakes & Journal
    // -----------------------------------------------------------------------

    pub fn refresh_curriculum_units(&mut self) {
        self.curriculum_loading.set(true);
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            match run_blocking(move || client.get_curriculum_units(None)).await {
                Ok(resp) => state.curriculum_units.set(resp.units),
                Err(e) => state.status_notice.set(Some(e)),
            }
            state.curriculum_loading.set(false);
        });
    }

    pub fn refresh_script_deck(&mut self, group: Option<String>) {
        self.script_group.set(group.clone());
        self.script_loading.set(true);
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            match run_blocking(move || client.get_script_deck(None, group.as_deref())).await {
                Ok(resp) => state.script_deck.set(Some(resp)),
                Err(e) => state.status_notice.set(Some(e)),
            }
            state.script_loading.set(false);
        });
    }

    pub fn start_script_quiz(&mut self) {
        self.script_loading.set(true);
        let mut state = *self;
        let client = self.client();
        let group = self.script_group.read().clone();
        spawn(async move {
            match run_blocking(move || client.get_script_quiz(None, group.as_deref(), 8)).await {
                Ok(resp) => {
                    state.script_quiz_index.set(0);
                    state.script_quiz_picked.set(None);
                    state.script_quiz_score.set((0, 0));
                    state.script_quiz.set(Some(resp));
                }
                Err(e) => state.status_notice.set(Some(e)),
            }
            state.script_loading.set(false);
        });
    }

    pub fn answer_script_quiz(&mut self, ch: String, picked: String, correct_answer: String) {
        if self.script_quiz_picked.read().is_some() {
            return;
        }
        let is_correct = picked == correct_answer;
        self.script_quiz_picked.set(Some(picked));
        {
            let (ok_n, total_n) = *self.script_quiz_score.read();
            self.script_quiz_score
                .set((ok_n + usize::from(is_correct), total_n + 1));
        }
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            let _ = run_blocking(move || client.submit_script_answer(None, &ch, is_correct)).await;
            let grp = state.script_group.read().clone();
            state.refresh_script_deck(grp);
        });
    }

    pub fn refresh_mistakes(&mut self) {
        self.mistakes_loading.set(true);
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            match run_blocking(move || client.list_mistakes(None)).await {
                Ok(resp) => state.mistakes.set(resp.mistakes),
                Err(e) => state.status_notice.set(Some(e)),
            }
            state.mistakes_loading.set(false);
        });
    }

    pub fn toggle_mistake(&mut self, mistake_id: String) {
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            match run_blocking(move || client.toggle_mistake(&mistake_id)).await {
                Ok(updated) => {
                    let mut list = state.mistakes.write();
                    if let Some(m) = list.iter_mut().find(|x| x.id == updated.id) {
                        m.mastered = updated.mastered;
                    }
                }
                Err(e) => state.status_notice.set(Some(e)),
            }
        });
    }

    pub fn delete_mistake(&mut self, mistake_id: String) {
        let mut state = *self;
        let client = self.client();
        let rm_id = mistake_id.clone();
        spawn(async move {
            match run_blocking(move || client.delete_mistake(&mistake_id)).await {
                Ok(()) => {
                    state.mistakes.write().retain(|m| m.id != rm_id);
                }
                Err(e) => state.status_notice.set(Some(e)),
            }
        });
    }

    pub fn refresh_journal(&mut self) {
        self.journal_loading.set(true);
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            match run_blocking(move || client.list_journal(None)).await {
                Ok(resp) => state.journal_entries.set(resp.entries),
                Err(e) => state.status_notice.set(Some(e)),
            }
            state.journal_loading.set(false);
        });
    }

    pub fn check_journal(&mut self, prompt: String, user_text: String) {
        let trimmed = user_text.trim().to_owned();
        if trimmed.is_empty() || *self.journal_checking.read() {
            return;
        }
        self.journal_checking.set(true);
        self.journal_error.set(None);
        let mut state = *self;
        let client = self.client();
        spawn(async move {
            match run_blocking(move || client.check_journal(&prompt, &trimmed)).await {
                Ok(entry) => {
                    state.journal_latest.set(Some(entry));
                    state.refresh_journal();
                }
                Err(e) => state.journal_error.set(Some(e)),
            }
            state.journal_checking.set(false);
        });
    }
}
