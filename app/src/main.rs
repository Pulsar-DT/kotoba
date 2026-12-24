//! Kotoba — a local Japanese tutor for Denial phones and the desktop.
//!
//! Touch-first GPUI client powered by `kotoba-client`:
//! - Server-synced multi-session Chat with inline tool badges & auto-executed client actions
//! - Practice tab: Pronunciation Drill, Reading Aloud, Live Translator
//! - Vocab tab: searchable SRS deck & spaced-repetition review
//! - Overlays: Scenarios, Sessions, Progress (weak spots), Settings (Server, Bearer token, BYO-LLM)

mod audio;
mod overlays;
mod practice;
mod vocab;

use std::process::Child;

use denial_look::mobile::{GESTURE_INSET, GROUP_HEIGHT, ISLAND_GAP};
use denial_look::{Appearance, INSET, Look, SettingsWatch, motion};
use denial_look_gpui::input::{Submitted, TextInput};
use denial_look_gpui::{
    Icon, backing, chip, color, control_fill, glass_group, icon, island, modal_layer, solid,
};
use gpui::{
    AnyElement, App, AsyncApp, Context, Div, Entity, FocusHandle, Focusable, Font, FontWeight,
    Hsla, KeyBinding, Render, ScrollEvent, ScrollHandle, SharedString, Stateful, Subscription,
    Task, WeakEntity, Window, WindowBackgroundAppearance, WindowBounds, WindowOptions, actions,
    div, prelude::*, px, relative, size,
};
use gpui_platform::application;
use kotoba_client::api::{KotobaClient, encode_b64};
use kotoba_client::content::{JLPT_LEVELS, VOICES, WELCOME_PROMPTS};
use kotoba_client::helpers::{
    as_str, compact_teacher_json, display_issue_kind, greeting, mostly_japanese,
    pron_from_report, session_detail_to_chat_items, teacher_from_value,
};
use kotoba_client::models::{
    AuthStatusResponse, CatchUpResponse, ChatItem, ChatRequest, ClientAction, ClozeCardResponse,
    CurriculumUnit, DailyPlan, DictionaryStatus, GrammarMilestone, HvptQuizResponse,
    ImmersionResponse, InviteCode, JournalEntry, LearnerProgress, LibraryItemSummary, LlmConfig,
    MinimalPair, MistakeItem, OnboardingRequest, PackSummary, PackVocabItem, PairNote,
    PitchCompareResponse, PracticeSubMode, PronResult, ReadingPassage, SavePairNoteRequest,
    Scenario, ScriptDeckResponse, ScriptQuizResponse, SessionDetail, SessionSummary, Settings,
    SpeechChatRequest, SrsStudyCard, SubtitleCandidate, SubtitleMineResponse, TabMode, TeacherMsg,
    TokenSpan, TranslationGrade, TranslationPrompt, TtsConfig, VocabCard, VocabCounts,
    WeakPhoneme, load_history, load_settings, save_history, save_settings,
};
use kotoba_client::offline::OfflineSrsStore;
use kotoba_client::state::{PronunciationState, ReadingState, TranslatorState, VocabState};
use serde_json::{Value, json};

actions!(kotoba, [Back]);

pub(crate) const COMPOSER_H: f32 = 72.0;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum Overlay {
    Scenarios,
    Sessions,
    Progress,
    Settings,
    Onboarding,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum LookupSource {
    Chat(usize),
    Reading,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum RecordTarget {
    Chat,
    Pronunciation,
    Reading,
    Translator,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum VocabSubTab {
    Deck,
    Pack,
    Cloze,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum ProgressSubTab {
    Overview,
    Units,
    Script,
    Mistakes,
    Journal,
}

pub struct Kotoba {
    pub(crate) look: Look,
    pub(crate) font: Font,
    pub(crate) focus_handle: FocusHandle,
    pub(crate) status_top: f32,
    pub(crate) viewport: (f32, f32),

    pub(crate) settings: Settings,
    pub(crate) scenarios: Vec<Scenario>,
    pub(crate) scenario: Option<Scenario>,
    pub(crate) scenario_level: String,

    pub(crate) tab: TabMode,
    pub(crate) practice_sub: PracticeSubMode,
    pub(crate) overlay: Option<Overlay>,

    // Chat & Sessions
    pub(crate) sessions: Vec<SessionSummary>,
    pub(crate) session_id: Option<String>,
    pub(crate) session_title: String,
    pub(crate) sessions_loading: bool,
    pub(crate) sessions_error: Option<String>,
    pub(crate) items: Vec<ChatItem>,
    pub(crate) feedback_mode: String,
    pub(crate) hands_free_mic: bool,
    pub(crate) pending_voice_b64: Option<String>,
    pub(crate) debrief_pending: bool,
    pub(crate) pending: Option<&'static str>,
    pub(crate) input: Entity<TextInput>,
    pub(crate) auto_scroll: bool,

    // Daily Plan & Onboarding
    pub(crate) daily_plan: Option<DailyPlan>,
    pub(crate) daily_plan_loading: bool,
    pub(crate) onboarding_checked: bool,
    pub(crate) onboarding_source: String,
    pub(crate) onboarding_target: String,
    pub(crate) onboarding_level: String,
    pub(crate) onboarding_seed_starter: bool,
    pub(crate) onboarding_catchup_input: Entity<TextInput>,
    pub(crate) onboarding_pending: bool,
    pub(crate) onboarding_error: Option<String>,

    // Tap-any-word inline lookup
    pub(crate) lookup_source: Option<LookupSource>,
    pub(crate) lookup_context_text: String,
    pub(crate) lookup_tokens: Vec<TokenSpan>,
    pub(crate) lookup_loading: bool,
    pub(crate) lookup_error: Option<String>,
    pub(crate) lookup_selected: Option<usize>,
    pub(crate) lookup_added_words: Vec<String>,

    // Practice & Vocab states
    pub(crate) pron: PronunciationState,
    pub(crate) pron_custom_input: Entity<TextInput>,
    pub(crate) weak_phonemes: Vec<WeakPhoneme>,
    pub(crate) weak_phonemes_loading: bool,
    pub(crate) last_pron_audio_b64: Option<String>,
    pub(crate) pitch_compare: Option<PitchCompareResponse>,
    pub(crate) pitch_compare_loading: bool,
    pub(crate) pitch_compare_error: Option<String>,
    pub(crate) minimal_pairs: Vec<MinimalPair>,
    pub(crate) minimal_pairs_loading: bool,
    pub(crate) hvpt_quiz: Option<HvptQuizResponse>,
    pub(crate) hvpt_loading: bool,
    pub(crate) hvpt_error: Option<String>,
    pub(crate) hvpt_picked: Option<String>,
    pub(crate) reading: ReadingState,
    pub(crate) reading_custom_input: Entity<TextInput>,
    pub(crate) immersion_result: Option<ImmersionResponse>,
    pub(crate) immersion_source_text: String,
    pub(crate) immersion_loading: bool,
    pub(crate) immersion_error: Option<String>,
    pub(crate) library_items: Vec<LibraryItemSummary>,
    pub(crate) library_loading: bool,
    pub(crate) library_saving: bool,
    pub(crate) library_status: Option<String>,
    pub(crate) story_topic_input: Entity<TextInput>,
    pub(crate) story_generating: bool,
    pub(crate) subtitle_input: Entity<TextInput>,
    pub(crate) subtitle_mining: bool,
    pub(crate) subtitle_result: Option<SubtitleMineResponse>,
    pub(crate) subtitle_error: Option<String>,
    pub(crate) subtitle_added: Vec<String>,
    pub(crate) translator: TranslatorState,
    pub(crate) vocab: VocabState,
    pub(crate) srs_mode: String,
    pub(crate) srs_queue: Vec<SrsStudyCard>,
    pub(crate) srs_index: usize,
    pub(crate) srs_reveal: bool,
    pub(crate) vocab_search_input: Entity<TextInput>,
    pub(crate) vocab_sub: VocabSubTab,
    pub(crate) dict_scope: String,
    pub(crate) dict_results: Vec<PackVocabItem>,
    pub(crate) dict_search_loading: bool,
    pub(crate) dict_search_error: Option<String>,
    pub(crate) dictionaries: Vec<DictionaryStatus>,
    pub(crate) dictionaries_loading: bool,
    pub(crate) dict_action_lang: Option<String>,
    pub(crate) dict_status_msg: Option<String>,
    pub(crate) pack_vocab: Vec<PackVocabItem>,
    pub(crate) pack_vocab_total: usize,
    pub(crate) pack_vocab_loading: bool,
    pub(crate) pack_vocab_added: Vec<String>,
    pub(crate) cloze_card: Option<ClozeCardResponse>,
    pub(crate) cloze_loading: bool,
    pub(crate) cloze_error: Option<String>,
    pub(crate) cloze_revealed: bool,
    pub(crate) offline_srs: OfflineSrsStore,
    pub(crate) vocab_import_open: bool,
    pub(crate) vocab_import_input: Entity<TextInput>,
    pub(crate) vocab_import_pending: bool,
    pub(crate) vocab_import_status: Option<String>,
    pub(crate) vocab_export_pending: bool,
    pub(crate) vocab_export_status: Option<String>,

    // Progress & Settings overlays
    pub(crate) progress_tab: ProgressSubTab,
    pub(crate) progress: Option<LearnerProgress>,
    pub(crate) progress_loading: bool,
    pub(crate) progress_error: Option<String>,
    pub(crate) grammar_milestones: Vec<GrammarMilestone>,
    pub(crate) grammar_loading: bool,
    pub(crate) grammar_error: Option<String>,
    pub(crate) curriculum_units: Vec<CurriculumUnit>,
    pub(crate) curriculum_loading: bool,
    pub(crate) curriculum_error: Option<String>,
    pub(crate) script_deck: Option<ScriptDeckResponse>,
    pub(crate) script_loading: bool,
    pub(crate) script_error: Option<String>,
    pub(crate) script_quiz: Option<ScriptQuizResponse>,
    pub(crate) script_quiz_index: usize,
    pub(crate) script_quiz_picked: Option<String>,
    pub(crate) script_quiz_score: usize,
    pub(crate) mistakes: Vec<MistakeItem>,
    pub(crate) mistakes_loading: bool,
    pub(crate) mistakes_error: Option<String>,
    pub(crate) journal_entries: Vec<JournalEntry>,
    pub(crate) journal_loading: bool,
    pub(crate) journal_checking: bool,
    pub(crate) journal_error: Option<String>,
    pub(crate) journal_latest: Option<JournalEntry>,
    pub(crate) journal_prompt_input: Entity<TextInput>,
    pub(crate) journal_text_input: Entity<TextInput>,
    pub(crate) catchup_input: Entity<TextInput>,
    pub(crate) catchup_pending: bool,
    pub(crate) catchup_error: Option<String>,
    pub(crate) catchup_result: Option<CatchUpResponse>,
    pub(crate) pair_notes: Vec<PairNote>,
    pub(crate) pair_notes_loading: bool,
    pub(crate) pair_note_input: Entity<TextInput>,
    pub(crate) pair_note_saving: bool,

    // Multi-user Auth & Admin
    pub(crate) auth_status: Option<AuthStatusResponse>,
    pub(crate) auth_loading: bool,
    pub(crate) auth_pending: bool,
    pub(crate) auth_error: Option<String>,
    pub(crate) auth_notice: Option<String>,
    pub(crate) auth_username_input: Entity<TextInput>,
    pub(crate) auth_password_input: Entity<TextInput>,
    pub(crate) auth_invite_input: Entity<TextInput>,
    pub(crate) auth_invites: Vec<InviteCode>,
    pub(crate) auth_invites_loading: bool,

    // Backup
    pub(crate) backup_exporting: bool,
    pub(crate) backup_status: Option<String>,

    pub(crate) settings_url_input: Entity<TextInput>,
    pub(crate) settings_token_input: Entity<TextInput>,
    pub(crate) settings_error: Option<String>,
    pub(crate) settings_status: Option<String>,

    pub(crate) llm_config: LlmConfig,
    pub(crate) llm_preset: String,
    pub(crate) llm_url_input: Entity<TextInput>,
    pub(crate) llm_model_input: Entity<TextInput>,
    pub(crate) llm_key_input: Entity<TextInput>,
    pub(crate) llm_saving: bool,

    pub(crate) packs: Vec<PackSummary>,
    pub(crate) source_lang: String,
    pub(crate) target_lang: String,
    pub(crate) pair_saving: bool,

    pub(crate) tts_config: TtsConfig,
    pub(crate) tts_backend: String,
    pub(crate) tts_url_input: Entity<TextInput>,
    pub(crate) tts_model_input: Entity<TextInput>,
    pub(crate) tts_key_input: Entity<TextInput>,
    pub(crate) tts_saving: bool,

    pub(crate) scenario_error: Option<String>,

    // Scroll handles
    pub(crate) scroll: ScrollHandle,
    pub(crate) sheet_scroll: ScrollHandle,
    pub(crate) practice_scroll: ScrollHandle,
    pub(crate) vocab_scroll: ScrollHandle,

    // Audio
    pub(crate) recording: Option<audio::Recording>,
    pub(crate) record_target: Option<RecordTarget>,
    pub(crate) player: Option<Child>,
    pub(crate) tts_pending: bool,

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
        let (status_top, insets) =
            denial_look_gpui::under_status_bar(window, cx, |this: &mut Self| &mut this.status_top);
        let settings = load_settings();

        let input = cx.new(|cx| {
            let mut input = TextInput::new("Type in Japanese or English…", &look, 2, cx);
            input.set_text_size(16.0, cx);
            input
        });
        let pron_custom_input = cx.new(|cx| TextInput::new("Custom Japanese phrase…", &look, 1, cx));
        let reading_custom_input =
            cx.new(|cx| TextInput::new("Paste Japanese text to read aloud…", &look, 2, cx));
        let vocab_search_input = cx.new(|cx| TextInput::new("Search word, reading, or meaning…", &look, 1, cx));
        let settings_url_input = cx.new(|cx| {
            let mut field = TextInput::new("http://127.0.0.1:18472", &look, 1, cx);
            field.set_text(settings.server_url.clone(), cx);
            field
        });
        let settings_token_input = cx.new(|cx| {
            let mut field = TextInput::new("Optional Bearer token", &look, 1, cx);
            field.set_text(settings.api_token.clone(), cx);
            field
        });
        let llm_url_input = cx.new(|cx| TextInput::new("http://127.0.0.1:8088/v1", &look, 1, cx));
        let llm_model_input = cx.new(|cx| TextInput::new("kotoba", &look, 1, cx));
        let llm_key_input = cx.new(|cx| TextInput::new("Optional LLM API key", &look, 1, cx));
        let tts_url_input = cx.new(|cx| TextInput::new("TTS URL (optional for local)", &look, 1, cx));
        let tts_model_input = cx.new(|cx| TextInput::new("TTS model", &look, 1, cx));
        let tts_key_input = cx.new(|cx| TextInput::new("Optional TTS API key", &look, 1, cx));
        let pair_note_input =
            cx.new(|cx| TextInput::new("Add a personal note for this language pair…", &look, 1, cx));
        let catchup_input = cx.new(|cx| {
            TextInput::new(
                "e.g. Passed N4, finished Genki II, struggle with keigo…",
                &look,
                2,
                cx,
            )
        });
        let onboarding_catchup_input = cx.new(|cx| {
            TextInput::new(
                "Optional: paste study background for Catch Up with AI…",
                &look,
                2,
                cx,
            )
        });
        let vocab_import_input = cx.new(|cx| {
            TextInput::new(
                "Paste CSV/TSV lines: word,reading,meaning,example,level",
                &look,
                3,
                cx,
            )
        });
        let story_topic_input =
            cx.new(|cx| TextInput::new("Topic for i+1 story (optional, e.g. cafe, travel)…", &look, 1, cx));
        let subtitle_input = cx.new(|cx| {
            TextInput::new("Paste .srt or .vtt subtitles to mine i+1 sentences…", &look, 3, cx)
        });
        let journal_prompt_input = cx.new(|cx| {
            let mut f = TextInput::new("Journal prompt (e.g. What did you do today?)", &look, 1, cx);
            f.set_text("Write 2-3 sentences about your day.".to_owned(), cx);
            f
        });
        let journal_text_input =
            cx.new(|cx| TextInput::new("Write your journal entry in your target language…", &look, 3, cx));
        let auth_username_input = cx.new(|cx| TextInput::new("Username", &look, 1, cx));
        let auth_password_input = cx.new(|cx| TextInput::new("Password", &look, 1, cx));
        let auth_invite_input = cx.new(|cx| TextInput::new("Invite code (if required)", &look, 1, cx));

        let sub_chat = cx.subscribe_in(&input, window, |this, _, _: &Submitted, window, cx| {
            this.submit_composer(window, cx);
        });
        let sub_pron =
            cx.subscribe_in(&pron_custom_input, window, |this, _, _: &Submitted, _window, cx| {
                this.apply_custom_pron_target(cx);
            });
        let sub_vocab =
            cx.subscribe_in(&vocab_search_input, window, |this, _, _: &Submitted, _window, cx| {
                match this.vocab_sub {
                    VocabSubTab::Pack => this.search_dictionary_or_pack(cx),
                    VocabSubTab::Deck => this.refresh_vocab(cx),
                    VocabSubTab::Cloze => this.fetch_cloze_card(cx),
                }
            });
        let sub_pair_note =
            cx.subscribe_in(&pair_note_input, window, |this, _, _: &Submitted, _window, cx| {
                this.save_pair_note_from_input(cx);
            });
        let sub_catchup =
            cx.subscribe_in(&catchup_input, window, |this, _, _: &Submitted, _window, cx| {
                this.run_catchup_progress(cx);
            });

        let mut subs: Vec<Subscription> = insets.into_iter().collect();
        subs.push(sub_chat);
        subs.push(sub_pron);
        subs.push(sub_vocab);
        subs.push(sub_pair_note);
        subs.push(sub_catchup);

        let initial_level = settings.level.clone();
        let mut view = Self {
            look,
            font,
            focus_handle: cx.focus_handle(),
            status_top,
            viewport: (540.0, 1100.0),
            scenario_level: settings.level.clone(),
            settings,
            scenarios: Vec::new(),
            scenario: None,
            tab: TabMode::Chat,
            practice_sub: PracticeSubMode::Pronunciation,
            overlay: None,
            sessions: Vec::new(),
            session_id: None,
            session_title: "Free chat".to_owned(),
            sessions_loading: false,
            sessions_error: None,
            items: load_history(),
            feedback_mode: "coach".to_owned(),
            hands_free_mic: true,
            pending_voice_b64: None,
            debrief_pending: false,
            pending: None,
            input,
            auto_scroll: true,
            daily_plan: None,
            daily_plan_loading: false,
            onboarding_checked: false,
            onboarding_source: "en".to_owned(),
            onboarding_target: "ja".to_owned(),
            onboarding_level: initial_level,
            onboarding_seed_starter: true,
            onboarding_catchup_input,
            onboarding_pending: false,
            onboarding_error: None,
            lookup_source: None,
            lookup_context_text: String::new(),
            lookup_tokens: Vec::new(),
            lookup_loading: false,
            lookup_error: None,
            lookup_selected: None,
            lookup_added_words: Vec::new(),
            pron: PronunciationState::default(),
            pron_custom_input,
            weak_phonemes: Vec::new(),
            weak_phonemes_loading: false,
            last_pron_audio_b64: None,
            pitch_compare: None,
            pitch_compare_loading: false,
            pitch_compare_error: None,
            minimal_pairs: Vec::new(),
            minimal_pairs_loading: false,
            hvpt_quiz: None,
            hvpt_loading: false,
            hvpt_error: None,
            hvpt_picked: None,
            reading: ReadingState::default(),
            reading_custom_input,
            immersion_result: None,
            immersion_source_text: String::new(),
            immersion_loading: false,
            immersion_error: None,
            library_items: Vec::new(),
            library_loading: false,
            library_saving: false,
            library_status: None,
            story_topic_input,
            story_generating: false,
            subtitle_input,
            subtitle_mining: false,
            subtitle_result: None,
            subtitle_error: None,
            subtitle_added: Vec::new(),
            translator: TranslatorState::default(),
            vocab: VocabState::default(),
            srs_mode: "recognition".to_owned(),
            srs_queue: Vec::new(),
            srs_index: 0,
            srs_reveal: false,
            vocab_search_input,
            vocab_sub: VocabSubTab::Deck,
            dict_scope: "both".to_owned(),
            dict_results: Vec::new(),
            dict_search_loading: false,
            dict_search_error: None,
            dictionaries: Vec::new(),
            dictionaries_loading: false,
            dict_action_lang: None,
            dict_status_msg: None,
            pack_vocab: Vec::new(),
            pack_vocab_total: 0,
            pack_vocab_loading: false,
            pack_vocab_added: Vec::new(),
            cloze_card: None,
            cloze_loading: false,
            cloze_error: None,
            cloze_revealed: false,
            offline_srs: OfflineSrsStore::open_default(),
            vocab_import_open: false,
            vocab_import_input,
            vocab_import_pending: false,
            vocab_import_status: None,
            vocab_export_pending: false,
            vocab_export_status: None,
            progress_tab: ProgressSubTab::Overview,
            progress: None,
            progress_loading: false,
            progress_error: None,
            grammar_milestones: Vec::new(),
            grammar_loading: false,
            grammar_error: None,
            curriculum_units: Vec::new(),
            curriculum_loading: false,
            curriculum_error: None,
            script_deck: None,
            script_loading: false,
            script_error: None,
            script_quiz: None,
            script_quiz_index: 0,
            script_quiz_picked: None,
            script_quiz_score: 0,
            mistakes: Vec::new(),
            mistakes_loading: false,
            mistakes_error: None,
            journal_entries: Vec::new(),
            journal_loading: false,
            journal_checking: false,
            journal_error: None,
            journal_latest: None,
            journal_prompt_input,
            journal_text_input,
            catchup_input,
            catchup_pending: false,
            catchup_error: None,
            catchup_result: None,
            pair_notes: Vec::new(),
            pair_notes_loading: false,
            pair_note_input,
            pair_note_saving: false,
            auth_status: None,
            auth_loading: false,
            auth_pending: false,
            auth_error: None,
            auth_notice: None,
            auth_username_input,
            auth_password_input,
            auth_invite_input,
            auth_invites: Vec::new(),
            auth_invites_loading: false,
            backup_exporting: false,
            backup_status: None,
            settings_url_input,
            settings_token_input,
            settings_error: None,
            settings_status: None,
            llm_config: LlmConfig::default(),
            llm_preset: "local_llama".to_owned(),
            llm_url_input,
            llm_model_input,
            llm_key_input,
            llm_saving: false,
            packs: Vec::new(),
            source_lang: "en".to_owned(),
            target_lang: "ja".to_owned(),
            pair_saving: false,
            tts_config: TtsConfig::default(),
            tts_backend: "kokoro".to_owned(),
            tts_url_input,
            tts_model_input,
            tts_key_input,
            tts_saving: false,
            scenario_error: None,
            scroll: ScrollHandle::new(),
            sheet_scroll: ScrollHandle::new(),
            practice_scroll: ScrollHandle::new(),
            vocab_scroll: ScrollHandle::new(),
            recording: None,
            record_target: None,
            player: None,
            tts_pending: false,
            _settings: cx.spawn(async move |this, cx| Self::follow_settings(this, cx).await),
            _subs: subs,
        };
        view.refresh_auth_status(cx);
        view.refresh_packs(cx);
        view.refresh_tts_config(cx);
        view.refresh_scenarios(cx);
        view.refresh_sessions(cx);
        view.refresh_vocab(cx);
        view.refresh_dictionaries(cx);
        view.refresh_minimal_pairs(cx);
        view.refresh_daily_plan(cx);
        if let Ok(tab_env) = std::env::var("KOTOBA_INITIAL_TAB") {
            match tab_env.trim().to_ascii_lowercase().as_str() {
                "practice" => {
                    view.tab = TabMode::Practice;
                }
                "vocab" => {
                    view.tab = TabMode::Vocab;
                    view.refresh_pack_vocab(cx);
                }
                _ => {}
            }
        }
        if let Ok(ov_env) = std::env::var("KOTOBA_INITIAL_OVERLAY") {
            match ov_env.trim().to_ascii_lowercase().as_str() {
                "scenarios" => view.overlay = Some(Overlay::Scenarios),
                "progress" => {
                    view.overlay = Some(Overlay::Progress);
                    view.refresh_progress(cx);
                    view.refresh_pair_notes(cx);
                    view.refresh_grammar_milestones(cx);
                }
                "settings" => {
                    view.overlay = Some(Overlay::Settings);
                    view.refresh_llm_config(cx);
                }
                "sessions" => view.overlay = Some(Overlay::Sessions),
                "onboarding" => view.overlay = Some(Overlay::Onboarding),
                _ => {}
            }
        }
        window.focus(&view.focus_handle, cx);
        view
    }

    async fn follow_settings(this: WeakEntity<Self>, cx: &mut AsyncApp) {
        let mut watch = match SettingsWatch::new() {
            Ok(w) => w,
            Err(e) => {
                let _ = this.update(cx, |view, cx| {
                    view.settings_error = Some(format!("Can't watch settings: {e}"));
                    cx.notify();
                });
                return;
            }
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
                    let look_ref = &view.look;
                    view.input.update(cx, |i, cx| i.restyle(look_ref, cx));
                    view.pron_custom_input.update(cx, |i, cx| i.restyle(look_ref, cx));
                    view.reading_custom_input.update(cx, |i, cx| i.restyle(look_ref, cx));
                    view.vocab_search_input.update(cx, |i, cx| i.restyle(look_ref, cx));
                    view.settings_url_input.update(cx, |i, cx| i.restyle(look_ref, cx));
                    view.settings_token_input.update(cx, |i, cx| i.restyle(look_ref, cx));
                    view.llm_url_input.update(cx, |i, cx| i.restyle(look_ref, cx));
                    view.llm_model_input.update(cx, |i, cx| i.restyle(look_ref, cx));
                    view.llm_key_input.update(cx, |i, cx| i.restyle(look_ref, cx));
                    view.tts_url_input.update(cx, |i, cx| i.restyle(look_ref, cx));
                    view.tts_model_input.update(cx, |i, cx| i.restyle(look_ref, cx));
                    view.tts_key_input.update(cx, |i, cx| i.restyle(look_ref, cx));
                    view.pair_note_input.update(cx, |i, cx| i.restyle(look_ref, cx));
                    view.catchup_input.update(cx, |i, cx| i.restyle(look_ref, cx));
                    view.onboarding_catchup_input.update(cx, |i, cx| i.restyle(look_ref, cx));
                    view.vocab_import_input.update(cx, |i, cx| i.restyle(look_ref, cx));
                    cx.notify();
                })
                .is_err()
            {
                return;
            }
        }
    }

    // --------------------------------------------------------- theme helpers

    pub(crate) fn ink(&self) -> Hsla {
        solid(self.look.palette.foreground)
    }
    pub(crate) fn secondary(&self) -> Hsla {
        solid(self.look.palette.secondary)
    }
    pub(crate) fn accent(&self) -> Hsla {
        solid(self.look.accent)
    }
    pub(crate) fn on_accent(&self) -> Hsla {
        solid(self.look.on_accent)
    }
    pub(crate) fn accent_text(&self) -> Hsla {
        solid(self.look.accent_text)
    }
    pub(crate) fn error_color(&self) -> Hsla {
        solid(self.look.palette.error)
    }
    pub(crate) fn good_color(&self) -> Hsla {
        match self.look.appearance {
            Appearance::Dark => solid(0x6FD08C),
            Appearance::Light => solid(0x1E7B45),
        }
    }
    pub(crate) fn warn_color(&self) -> Hsla {
        match self.look.appearance {
            Appearance::Dark => solid(0xF0B64A),
            Appearance::Light => solid(0xA56500),
        }
    }
    pub(crate) fn danger(&self) -> Hsla {
        solid(0xD2453B)
    }

    pub(crate) fn client(&self) -> KotobaClient {
        let token = if self.settings.api_token.trim().is_empty() {
            None
        } else {
            Some(self.settings.api_token.clone())
        };
        KotobaClient::new(&self.settings.server_url, token)
    }

    pub(crate) fn col_x(&self) -> f32 {
        let w = self.viewport.0;
        ((w - w.min(720.0)) / 2.0).max(0.0)
    }

    pub(crate) fn scroll_if_bottom(&mut self) {
        if self.auto_scroll {
            self.scroll.scroll_to_bottom();
        }
    }

    pub(crate) fn score_band(&self, score: i64) -> (Hsla, &'static str) {
        if score >= 85 {
            (self.good_color(), "Clear and natural")
        } else if score >= 70 {
            (self.warn_color(), "Close — a little polish")
        } else {
            (self.error_color(), "Needs another pass")
        }
    }

    // -------------------------------------------------------- audio helpers

    pub(crate) fn play_b64(&mut self, b64: &str) -> Result<(), String> {
        let child = audio::play_b64(b64, self.player.take())?;
        self.player = Some(child);
        Ok(())
    }

    pub(crate) fn play_tts_text(&mut self, text: String, speed: f32, language: &str, cx: &mut Context<Self>) {
        if self.tts_pending || text.trim().is_empty() {
            return;
        }
        self.tts_pending = true;
        cx.notify();
        let client = self.client();
        let voice = self.settings.voice.clone();
        let payload = json!({
            "text": text,
            "voice": voice,
            "speed": speed,
            "language": language,
        });
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.post_bytes("/api/tts", &payload, 90) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.tts_pending = false;
                match result {
                    Ok(bytes) => {
                        if let Err(e) = audio::play_wav(bytes, this.player.take()).map(|c| this.player = Some(c)) {
                            this.report_active_error(e);
                        }
                    }
                    Err(e) => this.report_active_error(format!("Could not play audio: {e}")),
                }
                cx.notify();
            });
        })
        .detach();
    }

    fn report_active_error(&mut self, err: String) {
        match self.tab {
            TabMode::Chat => {
                self.items.push(ChatItem::Error(err));
                self.scroll_if_bottom();
            }
            TabMode::Practice => match self.practice_sub {
                PracticeSubMode::Pronunciation => self.pron.error = Some(err),
                PracticeSubMode::Reading => self.reading.error = Some(err),
                PracticeSubMode::Translator => self.translator.error = Some(err),
            },
            TabMode::Vocab => self.vocab.error = Some(err),
        }
    }

    // --------------------------------------------------- client action exec

    pub(crate) fn execute_actions(&mut self, raw_actions: &[Value], cx: &mut Context<Self>) {
        let parsed = ClientAction::parse_all(raw_actions);
        for action in parsed {
            match &action {
                ClientAction::StartDrill { drill_type, .. } => match drill_type.as_str() {
                    "pronunciation" => {
                        self.pron.apply_action(&action);
                        self.tab = TabMode::Practice;
                        self.practice_sub = PracticeSubMode::Pronunciation;
                    }
                    "reading" => {
                        self.reading.apply_action(&action);
                        self.tab = TabMode::Practice;
                        self.practice_sub = PracticeSubMode::Reading;
                    }
                    "translation" => {
                        self.translator.apply_action(&action);
                        self.tab = TabMode::Practice;
                        self.practice_sub = PracticeSubMode::Translator;
                    }
                    "vocab_review" => {
                        self.vocab.apply_action(&action);
                        self.tab = TabMode::Vocab;
                        self.start_vocab_review_from_server(cx);
                    }
                    _ => {}
                },
                ClientAction::StartScenario { scenario } => {
                    self.scenario = Some(scenario.clone());
                    self.session_title = if scenario.title_ja.is_empty() {
                        scenario.en.clone()
                    } else {
                        scenario.title_ja.clone()
                    };
                    self.tab = TabMode::Chat;
                }
                ClientAction::StartFreeTalk { topic } => {
                    self.scenario = None;
                    self.session_title = if topic.is_empty() {
                        "Free chat".to_owned()
                    } else {
                        topic.clone()
                    };
                    self.tab = TabMode::Chat;
                }
                ClientAction::SetLevel { level } => {
                    self.settings.level = level.clone();
                    self.scenario_level = level.clone();
                    let _ = save_settings(&self.settings);
                }
                ClientAction::PlayAudio {
                    text,
                    speed,
                    audio_wav_b64,
                    ..
                } => {
                    if !audio_wav_b64.is_empty() {
                        let _ = self.play_b64(audio_wav_b64);
                    } else if !text.is_empty() {
                        self.play_tts_text(text.clone(), *speed, "ja", cx);
                    }
                }
                ClientAction::AdvanceDrillItem { .. } | ClientAction::RepeatDrillItem { .. } => {
                    self.pron.apply_action(&action);
                }
                ClientAction::SetReadingPassage(_) | ClientAction::HighlightReadingSegment(_) => {
                    self.reading.apply_action(&action);
                    self.tab = TabMode::Practice;
                    self.practice_sub = PracticeSubMode::Reading;
                }
                ClientAction::NextTranslationPrompt(_) | ClientAction::GradeTranslation(_) => {
                    self.translator.apply_action(&action);
                    self.tab = TabMode::Practice;
                    self.practice_sub = PracticeSubMode::Translator;
                }
                ClientAction::NextVocabCard { .. } => {
                    self.vocab.apply_action(&action);
                    self.tab = TabMode::Vocab;
                }
                ClientAction::EndDrill { summary } => {
                    self.tab = TabMode::Chat;
                    if !summary.is_empty() {
                        let msg = TeacherMsg {
                            reply: summary.clone(),
                            ..Default::default()
                        };
                        self.items.push(ChatItem::Teacher(msg));
                        self.scroll_if_bottom();
                    }
                }
            }
        }
    }

    // --------------------------------------------------- networking: core

    pub(crate) fn refresh_scenarios(&mut self, cx: &mut Context<Self>) {
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.get_json("/api/scenarios", 8) })
                .await;
            let _ = this.update(cx, |this, cx| {
                match result {
                    Ok(v) => {
                        this.scenarios = v
                            .get("scenarios")
                            .cloned()
                            .and_then(|x| serde_json::from_value(x).ok())
                            .unwrap_or_default();
                        this.scenario_error = None;
                    }
                    Err(e) => this.scenario_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn refresh_sessions(&mut self, cx: &mut Context<Self>) {
        self.sessions_loading = true;
        self.sessions_error = None;
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.get_json("/api/sessions?limit=40", 10) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.sessions_loading = false;
                match result {
                    Ok(v) => {
                        this.sessions = v
                            .get("sessions")
                            .cloned()
                            .and_then(|x| serde_json::from_value(x).ok())
                            .unwrap_or_default();
                    }
                    Err(e) => this.sessions_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn load_session(&mut self, sid: String, window: &mut Window, cx: &mut Context<Self>) {
        if self.pending.is_some() || self.recording.is_some() {
            return;
        }
        self.overlay = None;
        self.tab = TabMode::Chat;
        self.pending = Some("Loading session…");
        window.focus(&self.focus_handle, cx);
        cx.notify();
        let client = self.client();
        let path = format!("/api/sessions/{sid}");
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.get_json(&path, 15) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.pending = None;
                match result {
                    Ok(v) => {
                        if let Ok(detail) = serde_json::from_value::<SessionDetail>(v) {
                            this.session_id = Some(detail.id.clone());
                            this.session_title = detail.title.clone();
                            this.scenario = detail.scenario.clone();
                            this.items = session_detail_to_chat_items(&detail);
                            this.auto_scroll = true;
                            this.scroll_if_bottom();
                        }
                    }
                    Err(e) => this.items.push(ChatItem::Error(e)),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn create_new_session(
        &mut self,
        title: String,
        scenario: Option<Scenario>,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) {
        if self.pending.is_some() || self.recording.is_some() {
            return;
        }
        self.overlay = None;
        self.tab = TabMode::Chat;
        self.scenario = scenario.clone();
        self.session_title = title.clone();
        self.items = if scenario.is_none() {
            vec![ChatItem::Teacher(greeting())]
        } else {
            Vec::new()
        };
        window.focus(&self.focus_handle, cx);
        cx.notify();

        let client = self.client();
        let payload = json!({
            "title": title,
            "mode": "chat",
            "scenario": scenario.as_ref().map(|s| s.to_api()),
        });
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.post_json("/api/sessions", &payload, 10) })
                .await;
            let _ = this.update(cx, |this, cx| {
                if let Ok(v) = result {
                    let sid = as_str(&v, "id");
                    if !sid.is_empty() {
                        this.session_id = Some(sid);
                    }
                    this.refresh_sessions(cx);
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn delete_session(&mut self, sid: String, cx: &mut Context<Self>) {
        let client = self.client();
        let path = format!("/api/sessions/{sid}");
        let sid_clone = sid.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.delete_json(&path, 10) })
                .await;
            let _ = this.update(cx, |this, cx| {
                match result {
                    Ok(_) => {
                        this.sessions.retain(|s| s.id != sid_clone);
                        if this.session_id.as_deref() == Some(sid_clone.as_str()) {
                            this.session_id = None;
                            this.scenario = None;
                            this.session_title = "Free chat".to_owned();
                            this.items.clear();
                        }
                    }
                    Err(e) => this.sessions_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn refresh_progress(&mut self, cx: &mut Context<Self>) {
        self.progress_loading = true;
        self.progress_error = None;
        cx.notify();
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.get_json("/api/progress", 10) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.progress_loading = false;
                match result {
                    Ok(v) => match serde_json::from_value::<LearnerProgress>(v) {
                        Ok(p) => {
                            if !p.level.is_empty() {
                                this.settings.level = p.level.clone();
                            }
                            this.vocab.counts = p.vocab.clone();
                            this.progress = Some(p);
                        }
                        Err(e) => this.progress_error = Some(format!("Bad progress payload: {e}")),
                    },
                    Err(e) => this.progress_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn resolve_error_pattern(&mut self, pattern: String, cx: &mut Context<Self>) {
        let client = self.client();
        let path = format!("/api/progress/errors/{pattern}/resolve");
        let payload = json!({"note": "Resolved by learner"});
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.post_json(&path, &payload, 10) })
                .await;
            let _ = this.update(cx, |this, cx| {
                match result {
                    Ok(_) => this.refresh_progress(cx),
                    Err(e) => this.progress_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn run_catchup_progress(&mut self, cx: &mut Context<Self>) {
        if self.catchup_pending {
            return;
        }
        let background = self.catchup_input.read(cx).text().trim().to_owned();
        if background.is_empty() {
            return;
        }
        self.catchup_pending = true;
        self.catchup_error = None;
        cx.notify();
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.catchup_progress(&background) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.catchup_pending = false;
                match result {
                    Ok(resp) => {
                        if !resp.level.is_empty() {
                            this.settings.level = resp.level.clone();
                            this.scenario_level = resp.level.clone();
                            let _ = save_settings(&this.settings);
                        }
                        if let Some(profile) = resp.profile.clone() {
                            this.vocab.counts = profile.vocab.clone();
                            this.progress = Some(profile);
                        }
                        this.catchup_result = Some(resp);
                        this.catchup_input.update(cx, |f, cx| f.clear(cx));
                        this.refresh_progress(cx);
                        this.refresh_pair_notes(cx);
                        this.refresh_vocab(cx);
                    }
                    Err(e) => this.catchup_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn refresh_pair_notes(&mut self, cx: &mut Context<Self>) {
        self.pair_notes_loading = true;
        cx.notify();
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.get_pair_notes() })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.pair_notes_loading = false;
                match result {
                    Ok(resp) => this.pair_notes = resp.notes,
                    Err(e) => this.progress_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn save_pair_note_from_input(&mut self, cx: &mut Context<Self>) {
        if self.pair_note_saving {
            return;
        }
        let text = self.pair_note_input.read(cx).text().trim().to_owned();
        if text.is_empty() {
            return;
        }
        self.pair_note_saving = true;
        self.progress_error = None;
        self.pair_note_input.update(cx, |f, cx| f.clear(cx));
        cx.notify();
        let client = self.client();
        let req = SavePairNoteRequest {
            category: "custom".to_owned(),
            note: text,
            note_id: None,
        };
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.save_pair_note(&req) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.pair_note_saving = false;
                match result {
                    Ok(_) => this.refresh_pair_notes(cx),
                    Err(e) => this.progress_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn delete_pair_note(&mut self, note_id: i64, cx: &mut Context<Self>) {
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.delete_pair_note(note_id) })
                .await;
            let _ = this.update(cx, |this, cx| {
                match result {
                    Ok(()) => this.pair_notes.retain(|n| n.id != note_id),
                    Err(e) => this.progress_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn refresh_minimal_pairs(&mut self, cx: &mut Context<Self>) {
        self.minimal_pairs_loading = true;
        let client = self.client();
        let pack_code = self.target_lang.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.get_minimal_pairs(&pack_code, None) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.minimal_pairs_loading = false;
                if let Ok(resp) = result {
                    this.minimal_pairs = resp.minimal_pairs;
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn refresh_pack_vocab(&mut self, cx: &mut Context<Self>) {
        self.pack_vocab_loading = true;
        self.vocab.error = None;
        let q_raw = self.vocab_search_input.read(cx).text().trim().to_owned();
        cx.notify();
        let client = self.client();
        let pack_code = self.target_lang.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move {
                    let q_opt = if q_raw.is_empty() { None } else { Some(q_raw.as_str()) };
                    client.get_pack_vocab(&pack_code, q_opt, None, 40)
                })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.pack_vocab_loading = false;
                match result {
                    Ok(resp) => {
                        this.pack_vocab = resp.items;
                        this.pack_vocab_total = resp.total;
                    }
                    Err(e) => this.vocab.error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn add_pack_vocab_to_deck(&mut self, item: PackVocabItem, cx: &mut Context<Self>) {
        let client = self.client();
        let word_mark = item.word.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move {
                    client.add_vocab(
                        &item.word,
                        &item.reading,
                        &item.meaning,
                        item.example.as_deref().unwrap_or(""),
                        if item.tier.is_empty() { None } else { Some(item.tier.as_str()) },
                    )
                })
                .await;
            let _ = this.update(cx, |this, cx| {
                match result {
                    Ok(_) => {
                        if !this.pack_vocab_added.contains(&word_mark) {
                            this.pack_vocab_added.push(word_mark);
                        }
                        this.refresh_vocab(cx);
                    }
                    Err(e) => this.vocab.error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn refresh_llm_config(&mut self, cx: &mut Context<Self>) {
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.get_json("/api/config/llm", 10) })
                .await;
            let _ = this.update(cx, |this, cx| {
                if let Ok(v) = result {
                    if let Ok(cfg) = serde_json::from_value::<LlmConfig>(v) {
                        this.llm_preset = cfg.preset.clone();
                        let url = cfg.base_url.clone();
                        let model = cfg.model.clone();
                        let key = cfg.api_key.clone();
                        this.llm_config = cfg;
                        this.llm_url_input.update(cx, |f, cx| f.set_text(url, cx));
                        this.llm_model_input.update(cx, |f, cx| f.set_text(model, cx));
                        this.llm_key_input.update(cx, |f, cx| f.set_text(key, cx));
                    }
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn save_llm_config(&mut self, cx: &mut Context<Self>) {
        if self.llm_saving {
            return;
        }
        self.llm_saving = true;
        self.settings_error = None;
        self.settings_status = None;
        cx.notify();
        let client = self.client();
        let payload = json!({
            "preset": self.llm_preset,
            "base_url": self.llm_url_input.read(cx).text().trim(),
            "model": self.llm_model_input.read(cx).text().trim(),
            "api_key": self.llm_key_input.read(cx).text().trim(),
        });
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.put_json("/api/config/llm", &payload, 15) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.llm_saving = false;
                match result {
                    Ok(v) => {
                        if let Ok(cfg) = serde_json::from_value::<LlmConfig>(v) {
                            this.llm_config = cfg;
                        }
                        this.settings_status = Some("LLM settings saved.".into());
                    }
                    Err(e) => this.settings_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn active_pack(&self) -> Option<&PackSummary> {
        self.packs.iter().find(|p| p.code == self.target_lang)
    }

    pub(crate) fn active_tiers(&self) -> Vec<String> {
        if let Some(pack) = self.active_pack() {
            if !pack.tiers.is_empty() {
                return pack.tiers.clone();
            }
        }
        JLPT_LEVELS.iter().map(|s| (*s).to_owned()).collect()
    }

    pub(crate) fn active_voices(&self) -> Vec<(String, String)> {
        if let Some(pack) = self.active_pack() {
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

    pub(crate) fn refresh_packs(&mut self, cx: &mut Context<Self>) {
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx.background_spawn(async move { client.get_packs() }).await;
            let _ = this.update(cx, |this, cx| {
                if let Ok(resp) = result {
                    if !resp.source_lang.is_empty() {
                        this.source_lang = resp.source_lang;
                    }
                    if !resp.target_lang.is_empty() {
                        this.target_lang = resp.target_lang;
                    }
                    this.packs = resp.packs;
                    this.refresh_minimal_pairs(cx);
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn set_language_pair(
        &mut self,
        source_lang: String,
        target_lang: String,
        cx: &mut Context<Self>,
    ) {
        if self.pair_saving {
            return;
        }
        self.pair_saving = true;
        self.settings_error = None;
        self.settings_status = None;
        cx.notify();
        let client = self.client();
        let src = source_lang.clone();
        let tgt = target_lang.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.set_pair(&src, &tgt) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.pair_saving = false;
                match result {
                    Ok(v) => {
                        let new_src = as_str(&v, "source_lang");
                        let new_tgt = as_str(&v, "target_lang");
                        this.source_lang = if new_src.is_empty() { source_lang } else { new_src };
                        this.target_lang = if new_tgt.is_empty() { target_lang } else { new_tgt };
                        let new_level = as_str(&v, "level");
                        if !new_level.is_empty() {
                            this.settings.level = new_level.clone();
                            this.scenario_level = new_level;
                        }
                        let new_voice = as_str(&v, "default_voice");
                        if !new_voice.is_empty() {
                            this.settings.voice = new_voice;
                        }
                        let _ = save_settings(&this.settings);
                        this.settings_status = Some(format!(
                            "Language pair set to {} → {}.",
                            this.source_lang.to_uppercase(),
                            this.target_lang.to_uppercase()
                        ));
                        this.refresh_scenarios(cx);
                        this.refresh_sessions(cx);
                        this.refresh_vocab(cx);
                        this.refresh_progress(cx);
                        this.refresh_pair_notes(cx);
                        this.refresh_minimal_pairs(cx);
                        this.pack_vocab_added.clear();
                        if this.vocab_sub == VocabSubTab::Pack {
                            this.refresh_pack_vocab(cx);
                        }
                    }
                    Err(e) => this.settings_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn refresh_tts_config(&mut self, cx: &mut Context<Self>) {
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.get_tts_config() })
                .await;
            let _ = this.update(cx, |this, cx| {
                if let Ok(cfg) = result {
                    this.tts_backend = if cfg.backend.is_empty() {
                        "kokoro".to_owned()
                    } else {
                        cfg.backend.clone()
                    };
                    let url = cfg.base_url.clone();
                    let model = cfg.model.clone();
                    let key = cfg.api_key.clone();
                    this.tts_config = cfg;
                    this.tts_url_input.update(cx, |f, cx| f.set_text(url, cx));
                    this.tts_model_input.update(cx, |f, cx| f.set_text(model, cx));
                    this.tts_key_input.update(cx, |f, cx| f.set_text(key, cx));
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn save_tts_config(&mut self, cx: &mut Context<Self>) {
        if self.tts_saving {
            return;
        }
        self.tts_saving = true;
        self.settings_error = None;
        self.settings_status = None;
        cx.notify();
        let client = self.client();
        let backend = self.tts_backend.clone();
        let base_url = self.tts_url_input.read(cx).text().trim().to_owned();
        let model = self.tts_model_input.read(cx).text().trim().to_owned();
        let voice = if self.tts_config.voice.trim().is_empty() {
            self.settings.voice.clone()
        } else {
            self.tts_config.voice.clone()
        };
        let key_raw = self.tts_key_input.read(cx).text().trim().to_owned();
        let api_key = if key_raw.is_empty() {
            None
        } else {
            Some(key_raw)
        };
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move {
                    client.update_tts_config(&backend, &base_url, &model, &voice, api_key.as_deref())
                })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.tts_saving = false;
                match result {
                    Ok(cfg) => {
                        if !cfg.backend.is_empty() {
                            this.tts_backend = cfg.backend.clone();
                        }
                        this.tts_config = cfg;
                        this.settings_status = Some("TTS settings saved.".into());
                    }
                    Err(e) => this.settings_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn level_cycle(&mut self, cx: &mut Context<Self>) {
        if self.recording.is_some() {
            return;
        }
        let tiers = self.active_tiers();
        let cur = self.settings.level.trim().to_uppercase();
        let idx = tiers
            .iter()
            .position(|l| l.to_uppercase() == cur)
            .unwrap_or(0);
        let next = tiers[(idx + 1) % tiers.len()].clone();
        self.settings.level = next.clone();
        self.scenario_level = next.clone();
        if let Err(e) = save_settings(&self.settings) {
            self.settings_error = Some(e);
        }
        let client = self.client();
        let payload = json!({"level": next});
        cx.spawn(async move |_this, cx| {
            let _ = cx
                .background_spawn(async move { client.post_json("/api/progress/level", &payload, 8) })
                .await;
        })
        .detach();
        cx.notify();
    }

    // --------------------------------------------------- chat networking

    fn persist_history(&self) {
        let mut items = self.items.clone();
        if items.len() > 200 {
            items.drain(..items.len() - 200);
        }
        let _ = save_history(&items);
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
        let req = ChatRequest {
            messages: self.history_payload(extra_user),
            scenario: self.scenario.as_ref().map(|s| s.to_api()),
            session_id: Some(self.session_id.as_deref().unwrap_or("default").to_owned()),
            mode: "chat".to_owned(),
            active_drill_summary: None,
            feedback_mode: Some(self.feedback_mode.clone()),
            speak: self.settings.autoplay,
            voice: self.settings.voice.clone(),
            temperature: 0.55,
        };
        serde_json::to_value(&req).unwrap_or_else(|_| json!({}))
    }

    pub(crate) fn request_session_debrief(&mut self, cx: &mut Context<Self>) {
        if self.debrief_pending || self.pending.is_some() || self.recording.is_some() {
            return;
        }
        let sid = self.session_id.as_deref().unwrap_or("default").to_owned();
        self.debrief_pending = true;
        self.pending = Some("Preparing session debrief…");
        self.auto_scroll = true;
        self.scroll_if_bottom();
        cx.notify();
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.session_debrief(&sid) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.debrief_pending = false;
                this.pending = None;
                match result {
                    Ok(resp) => {
                        let mut msg = resp.debrief;
                        if msg.tool_events.is_empty() && !resp.tool_events.is_empty() {
                            msg.tool_events = resp.tool_events;
                        }
                        if msg.assistant_json.is_empty() {
                            msg.assistant_json = compact_teacher_json(&msg);
                        }
                        this.items.push(ChatItem::Teacher(msg));
                        this.persist_history();
                        if !resp.actions.is_empty() {
                            this.execute_actions(&resp.actions, cx);
                        }
                    }
                    Err(e) => this.items.push(ChatItem::Error(e)),
                }
                this.scroll_if_bottom();
                cx.notify();
            });
        })
        .detach();
    }

    fn spawn_chat(&mut self, payload: Value, pending_label: &'static str, cx: &mut Context<Self>) {
        self.pending = Some(pending_label);
        self.auto_scroll = true;
        self.scroll_if_bottom();
        cx.notify();
        let client = self.client();
        let autoplay = self.settings.autoplay;
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.post_json("/api/chat", &payload, 180) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.pending = None;
                match result {
                    Ok(v) => {
                        let msg = teacher_from_value(&v);
                        if !msg.session_id.is_empty() {
                            this.session_id = Some(msg.session_id.clone());
                        }
                        if autoplay && !msg.audio_wav_b64.is_empty() {
                            if let Err(e) = this.play_b64(&msg.audio_wav_b64) {
                                this.items.push(ChatItem::Error(e));
                            }
                        }
                        let raw_actions = msg.actions.clone();
                        this.items.push(ChatItem::Teacher(msg));
                        this.persist_history();
                        if !raw_actions.is_empty() {
                            this.execute_actions(&raw_actions, cx);
                        }
                        this.refresh_sessions(cx);
                    }
                    Err(e) => this.items.push(ChatItem::Error(e)),
                }
                this.scroll_if_bottom();
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn send_text(&mut self, text: String, cx: &mut Context<Self>) {
        if text.trim().is_empty() || self.pending.is_some() || self.recording.is_some() {
            return;
        }
        self.tab = TabMode::Chat;
        self.items.push(ChatItem::User(text.trim().to_owned()));
        let payload = self.chat_payload(None);
        self.spawn_chat(payload, "Kotoba is thinking…", cx);
    }

    fn submit_composer(&mut self, _window: &mut Window, cx: &mut Context<Self>) {
        if self.tab != TabMode::Chat || self.pending.is_some() || self.recording.is_some() {
            return;
        }
        let text = self.input.read(cx).text().trim().to_owned();
        if text.is_empty() {
            return;
        }
        self.input.update(cx, |input, cx| input.clear(cx));
        self.send_text(text, cx);
    }

    pub(crate) fn choose_scenario(
        &mut self,
        scenario: Scenario,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) {
        if self.pending.is_some() || self.recording.is_some() {
            return;
        }
        self.overlay = None;
        self.session_title = if scenario.title_ja.is_empty() {
            scenario.en.clone()
        } else {
            scenario.title_ja.clone()
        };
        self.scenario = Some(scenario);
        self.session_id = None;
        self.tab = TabMode::Chat;
        self.items.clear();
        window.focus(&self.focus_handle, cx);
        let payload = self.chat_payload(Some(
            "Let's start the roleplay now. Greet me in character with one short question.",
        ));
        self.spawn_chat(payload, "Setting the scene…", cx);
    }

    pub(crate) fn start_free_chat(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        self.create_new_session("Free chat".to_owned(), None, window, cx);
    }

    // ------------------------------------------------------------ recording

    pub(crate) fn toggle_recording(&mut self, target: RecordTarget, cx: &mut Context<Self>) {
        if self.recording.is_some() {
            self.stop_recording(cx);
            return;
        }
        if self.pending.is_some() || self.pron.pending || self.reading.pending || self.translator.pending {
            return;
        }
        match target {
            RecordTarget::Pronunciation => {
                self.pron.error = None;
                self.pron.result = None;
            }
            RecordTarget::Reading => {
                self.reading.error = None;
            }
            RecordTarget::Translator => {
                self.translator.error = None;
            }
            RecordTarget::Chat => {}
        }
        match audio::Recording::start() {
            Ok(rec) => {
                self.recording = Some(rec);
                self.record_target = Some(target);
                if let Some(mut old) = self.player.take() {
                    let _ = old.kill();
                    let _ = old.wait();
                }
                cx.notify();
            }
            Err(e) => {
                self.report_active_error(e);
                cx.notify();
            }
        }
    }

    pub(crate) fn cancel_recording(&mut self) {
        if let Some(rec) = self.recording.take() {
            drop(rec);
        }
        self.record_target = None;
    }

    fn stop_recording(&mut self, cx: &mut Context<Self>) {
        let Some(rec) = self.recording.take() else {
            return;
        };
        let target = self.record_target.take().unwrap_or(RecordTarget::Chat);
        cx.spawn(async move |this, cx| {
            let result = cx.background_spawn(async move { rec.stop() }).await;
            let _ = this.update(cx, |this, cx| match result {
                Err(e) => {
                    this.report_active_error(e);
                    cx.notify();
                }
                Ok(bytes) => {
                    let b64 = encode_b64(&bytes);
                    match target {
                        RecordTarget::Chat => {
                            if this.hands_free_mic {
                                this.pending_voice_b64 = None;
                                this.send_voice_chat(b64, cx);
                            } else {
                                this.pending_voice_b64 = Some(b64);
                                cx.notify();
                            }
                        }
                        RecordTarget::Pronunciation => this.send_pronounce(b64, cx),
                        RecordTarget::Reading => this.send_reading_eval(b64, cx),
                        RecordTarget::Translator => this.send_translate_eval(b64, cx),
                    }
                }
            });
        })
        .detach();
    }

    pub(crate) fn send_pending_voice(&mut self, cx: &mut Context<Self>) {
        if let Some(b64) = self.pending_voice_b64.take() {
            self.send_voice_chat(b64, cx);
        }
    }

    fn send_voice_chat(&mut self, audio_b64: String, cx: &mut Context<Self>) {
        self.pending = Some("Listening and thinking…");
        self.scroll_if_bottom();
        cx.notify();
        let client = self.client();
        let req = SpeechChatRequest {
            audio_b64,
            messages: self.history_payload(None),
            scenario: self.scenario.as_ref().map(|s| s.to_api()),
            session_id: Some(self.session_id.as_deref().unwrap_or("default").to_owned()),
            mode: "chat".to_owned(),
            active_drill_summary: None,
            feedback_mode: Some(self.feedback_mode.clone()),
            speak: self.settings.autoplay,
            voice: self.settings.voice.clone(),
            target: None,
            level: self.settings.level.clone(),
            temperature: 0.55,
        };
        let payload = serde_json::to_value(&req).unwrap_or_else(|_| json!({}));
        let autoplay = self.settings.autoplay;
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.post_json("/api/speech/chat", &payload, 180) })
                .await;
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
                            let sid = as_str(&v, "session_id");
                            if !sid.is_empty() {
                                this.session_id = Some(sid);
                            }
                            let transcript = as_str(&v, "transcript");
                            let report = v
                                .get("pronunciation")
                                .and_then(pron_from_report)
                                .filter(|r| !r.issues.is_empty());
                            this.items.push(ChatItem::UserVoice {
                                text: transcript,
                                report,
                            });
                            if let Some(t) = v.get("teacher") {
                                let msg = teacher_from_value(t);
                                if autoplay && !msg.audio_wav_b64.is_empty() {
                                    if let Err(e) = this.play_b64(&msg.audio_wav_b64) {
                                        this.items.push(ChatItem::Error(e));
                                    }
                                }
                                let raw_actions = msg.actions.clone();
                                this.items.push(ChatItem::Teacher(msg));
                                this.persist_history();
                                if !raw_actions.is_empty() {
                                    this.execute_actions(&raw_actions, cx);
                                }
                            }
                            this.refresh_sessions(cx);
                        }
                    }
                    Err(e) => this.items.push(ChatItem::Error(e)),
                }
                this.scroll_if_bottom();
                cx.notify();
            });
        })
        .detach();
    }

    // --------------------------------------------------- practice networking

    pub(crate) fn apply_custom_pron_target(&mut self, cx: &mut Context<Self>) {
        let text = self.pron_custom_input.read(cx).text().trim().to_owned();
        if text.is_empty() {
            return;
        }
        self.pron.set_target(text, String::new(), String::new());
        self.pron_custom_input.update(cx, |f, cx| f.clear(cx));
        cx.notify();
    }

    fn send_pronounce(&mut self, audio_b64: String, cx: &mut Context<Self>) {
        let target = self.pron.target.clone();
        if target.trim().is_empty() {
            return;
        }
        self.pron.pending = true;
        self.pron.result = None;
        self.pron.error = None;
        self.last_pron_audio_b64 = Some(audio_b64.clone());
        self.pitch_compare = None;
        self.pitch_compare_error = None;
        cx.notify();
        let client = self.client();
        let payload = json!({
            "audio_b64": audio_b64,
            "target": target,
            "voice": self.settings.voice,
            "active_drill_summary": self.pron.focus_hint,
        });
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.post_json("/api/pronounce", &payload, 180) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.pron.pending = false;
                match result {
                    Ok(v) => {
                        if let Some(mut report) = v.get("pronunciation").and_then(pron_from_report) {
                            report.target_reading = as_str(&v, "target_reading");
                            report.target_romaji = as_str(&v, "target_romaji");
                            if let Some(t) = v.get("teacher") {
                                report.coach_reply = as_str(t, "reply");
                                report.coach_tip = as_str(t, "tip");
                            }
                            if !report.target_reading.is_empty() && this.pron.reading.is_empty() {
                                this.pron.reading = report.target_reading.clone();
                            }
                            if !report.target_romaji.is_empty() && this.pron.romaji.is_empty() {
                                this.pron.romaji = report.target_romaji.clone();
                            }
                            this.pron.result = Some(report);
                            this.refresh_weak_phonemes(cx);
                        } else {
                            this.pron.error =
                                Some("Unexpected pronunciation response from server.".into());
                        }
                        if let Some(arr) = v.get("actions").and_then(|a| a.as_array()) {
                            this.execute_actions(arr, cx);
                        }
                    }
                    Err(e) => this.pron.error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn generate_reading_passage(&mut self, custom_text: String, cx: &mut Context<Self>) {
        if self.reading.generating || self.reading.pending {
            return;
        }
        self.reading.generating = true;
        self.reading.error = None;
        cx.notify();
        let client = self.client();
        let payload = json!({
            "level": self.settings.level,
            "topic": "",
            "custom_text": custom_text,
        });
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move {
                    client.post_json("/api/reading/generate", &payload, 120)
                })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.reading.generating = false;
                match result {
                    Ok(v) => {
                        if let Ok(p) = serde_json::from_value::<ReadingPassage>(v) {
                            if !p.passage.is_empty() {
                                this.reading.set_passage(p);
                            } else {
                                this.reading.error = Some("Server returned an empty passage.".into());
                            }
                        }
                    }
                    Err(e) => this.reading.error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    fn send_reading_eval(&mut self, audio_b64: String, cx: &mut Context<Self>) {
        let Some(p) = self.reading.passage.clone() else {
            return;
        };
        self.reading.pending = true;
        self.reading.error = None;
        cx.notify();
        let client = self.client();
        let payload = json!({
            "audio_b64": audio_b64,
            "title": p.title,
            "passage": p.passage,
            "target_vocab": p.target_vocab,
            "voice": self.settings.voice,
        });
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move {
                    client.post_json("/api/reading/evaluate", &payload, 180)
                })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.reading.pending = false;
                match result {
                    Ok(v) => {
                        this.reading.transcript = as_str(&v, "transcript");
                        this.reading.pronunciation =
                            v.get("pronunciation").and_then(pron_from_report);
                        if let Some(t) = v.get("teacher") {
                            this.reading.coach_reply = as_str(t, "reply");
                            this.reading.coach_tip = as_str(t, "tip");
                        }
                        if let Some(arr) = v.get("actions").and_then(|a| a.as_array()) {
                            this.execute_actions(arr, cx);
                        }
                    }
                    Err(e) => this.reading.error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn generate_translation_prompt(&mut self, cx: &mut Context<Self>) {
        if self.translator.generating || self.translator.pending {
            return;
        }
        self.translator.generating = true;
        self.translator.error = None;
        cx.notify();
        let client = self.client();
        let payload = json!({
            "direction": self.translator.direction,
            "level": self.settings.level,
            "listening_only": self.translator.listening_only,
            "voice": self.settings.voice,
        });
        let autoplay = self.settings.autoplay || self.translator.listening_only;
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move {
                    client.post_json("/api/translate/generate", &payload, 120)
                })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.translator.generating = false;
                match result {
                    Ok(v) => {
                        if let Ok(prompt) = serde_json::from_value::<TranslationPrompt>(v) {
                            let audio = prompt.audio_wav_b64.clone();
                            this.translator.set_prompt(prompt);
                            if autoplay && !audio.is_empty() {
                                let _ = this.play_b64(&audio);
                            }
                        }
                    }
                    Err(e) => this.translator.error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    fn send_translate_eval(&mut self, audio_b64: String, cx: &mut Context<Self>) {
        let Some(p) = self.translator.prompt.clone() else {
            return;
        };
        self.translator.pending = true;
        self.translator.error = None;
        cx.notify();
        let client = self.client();
        let payload = json!({
            "audio_b64": audio_b64,
            "direction": self.translator.direction,
            "source_text": p.source_text,
            "reference_translation": p.reference_translation,
            "target_vocab": p.target_vocab,
            "voice": self.settings.voice,
        });
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move {
                    client.post_json("/api/translate/evaluate", &payload, 180)
                })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.translator.pending = false;
                match result {
                    Ok(v) => {
                        let ok = v.get("ok").and_then(|x| x.as_bool()).unwrap_or(false);
                        if !ok {
                            this.translator.error = Some(as_str(&v, "message"));
                        } else {
                            this.translator.transcript = as_str(&v, "transcript");
                            this.translator.grade = v
                                .get("grade")
                                .and_then(|g| serde_json::from_value::<TranslationGrade>(g.clone()).ok());
                            this.translator.pronunciation =
                                v.get("pronunciation").and_then(pron_from_report);
                            if let Some(t) = v.get("teacher") {
                                this.translator.coach_reply = as_str(t, "reply");
                                this.translator.coach_tip = as_str(t, "tip");
                            }
                            if let Some(arr) = v.get("actions").and_then(|a| a.as_array()) {
                                this.execute_actions(arr, cx);
                            }
                        }
                    }
                    Err(e) => this.translator.error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    // --------------------------------------------------- vocab networking

    pub(crate) fn flush_offline_srs(&mut self, cx: &mut Context<Self>) {
        if self.offline_srs.pending_count() == 0 {
            return;
        }
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let flushed = cx
                .background_spawn(async move {
                    let mut store = OfflineSrsStore::open_default();
                    store.flush_to_server(&client)
                })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.offline_srs = OfflineSrsStore::open_default();
                if flushed > 0 {
                    this.vocab_export_status = Some(format!("Synced {flushed} offline review(s)."));
                    this.refresh_vocab(cx);
                    this.refresh_daily_plan(cx);
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn refresh_vocab(&mut self, cx: &mut Context<Self>) {
        self.vocab.loading = true;
        self.vocab.error = None;
        self.vocab.search_query = self.vocab_search_input.read(cx).text().trim().to_owned();
        cx.notify();
        let client = self.client();
        let filter_status = self.vocab.filter_status.clone();
        let search_query = self.vocab.search_query.clone();
        let mut path = format!("/api/vocab?limit=100&status={filter_status}");
        if !search_query.is_empty() {
            let q = search_query.replace(' ', "%20");
            path.push_str(&format!("&q={q}"));
        }
        cx.spawn(async move |this, cx| {
            let (flushed, result) = cx
                .background_spawn(async move {
                    let mut store = OfflineSrsStore::open_default();
                    let flushed = if store.pending_count() > 0 {
                        store.flush_to_server(&client)
                    } else {
                        0
                    };
                    let res = client.get_json(&path, 15);
                    (flushed, res)
                })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.vocab.loading = false;
                this.offline_srs = OfflineSrsStore::open_default();
                if flushed > 0 {
                    this.vocab_export_status = Some(format!("Synced {flushed} offline review(s)."));
                }
                match result {
                    Ok(v) => {
                        this.vocab.cards = v
                            .get("words")
                            .cloned()
                            .and_then(|w| serde_json::from_value::<Vec<VocabCard>>(w).ok())
                            .unwrap_or_default();
                        if let Some(c) = v.get("counts").cloned() {
                            if let Ok(counts) = serde_json::from_value::<VocabCounts>(c) {
                                this.vocab.counts = counts;
                            }
                        }
                        if filter_status == "all" && search_query.is_empty() && !this.vocab.cards.is_empty() {
                            let _ = this.offline_srs.cache_cards(&this.vocab.cards);
                        }
                    }
                    Err(e) => {
                        let cached = this.offline_srs.load_cached_cards();
                        if !cached.is_empty() {
                            this.vocab.cards = cached;
                            this.vocab.error = Some(format!("Offline — showing cached deck ({e})"));
                        } else {
                            this.vocab.error = Some(e);
                        }
                    }
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn start_vocab_review_from_server(&mut self, cx: &mut Context<Self>) {
        self.vocab.loading = true;
        self.vocab.error = None;
        self.srs_reveal = false;
        cx.notify();
        let client = self.client();
        let mode = self.srs_mode.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.get_srs_queue(&mode, 20) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.vocab.loading = false;
                match result {
                    Ok(resp) => {
                        if resp.cards.is_empty() {
                            this.vocab.review_mode = false;
                            this.srs_queue.clear();
                            this.srs_index = 0;
                            this.vocab.error = Some("No cards due right now! Great work.".into());
                        } else {
                            this.srs_queue = resp.cards;
                            this.srs_index = 0;
                            this.srs_reveal = false;
                            this.vocab.review_mode = true;
                            if this.srs_mode == "listening" {
                                if let Some(first) = this.srs_queue.first().cloned() {
                                    if !first.audio_b64.is_empty() {
                                        let _ = this.play_b64(&first.audio_b64);
                                    } else {
                                        let lang = this.target_lang.clone();
                                        this.play_tts_text(first.word, 0.88, &lang, cx);
                                    }
                                }
                            }
                        }
                    }
                    Err(e) => {
                        let cached = this.offline_srs.load_cached_cards();
                        if !cached.is_empty() {
                            this.srs_queue = cached
                                .into_iter()
                                .map(|c| SrsStudyCard {
                                    id: c.id,
                                    word: c.word,
                                    reading: c.reading,
                                    romaji: c.romaji,
                                    meaning: c.meaning,
                                    example: c.example.clone(),
                                    context_sentence: c.example,
                                    context_source: "offline".to_owned(),
                                    cloze_sentence: String::new(),
                                    audio_b64: String::new(),
                                    level: c.level,
                                    mode: this.srs_mode.clone(),
                                })
                                .collect();
                            this.srs_index = 0;
                            this.srs_reveal = false;
                            this.vocab.review_mode = true;
                            this.vocab.error = Some("Offline review — grades will sync when reconnected.".into());
                        } else {
                            this.vocab.error = Some(e);
                        }
                    }
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn submit_vocab_grade(&mut self, grade: &'static str, cx: &mut Context<Self>) {
        let Some(card) = self.srs_queue.get(self.srs_index).cloned() else {
            return;
        };
        let client = self.client();
        let card_key = if !card.word.is_empty() {
            card.word.clone()
        } else {
            card.id.clone()
        };
        let payload = json!({"word": card_key, "grade": grade});
        self.srs_index += 1;
        self.srs_reveal = false;
        if self.srs_mode == "listening" {
            if let Some(next) = self.srs_queue.get(self.srs_index).cloned() {
                if !next.audio_b64.is_empty() {
                    let _ = self.play_b64(&next.audio_b64);
                } else {
                    let lang = self.target_lang.clone();
                    self.play_tts_text(next.word, 0.88, &lang, cx);
                }
            }
        }
        cx.notify();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.post_json("/api/vocab/review", &payload, 10) })
                .await;
            let _ = this.update(cx, |this, cx| {
                match result {
                    Ok(v) => {
                        if let Some(c) = v.get("counts").cloned() {
                            if let Ok(counts) = serde_json::from_value::<VocabCounts>(c) {
                                this.vocab.counts = counts;
                            }
                        }
                    }
                    Err(_) => {
                        let _ = this.offline_srs.queue_review_key(&card_key, grade);
                    }
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn import_vocab_csv_from_input(&mut self, cx: &mut Context<Self>) {
        if self.vocab_import_pending {
            return;
        }
        let csv_text = self.vocab_import_input.read(cx).text().trim().to_owned();
        if csv_text.is_empty() {
            return;
        }
        self.vocab_import_pending = true;
        self.vocab_import_status = None;
        self.vocab.error = None;
        cx.notify();
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.import_vocab_csv(&csv_text) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.vocab_import_pending = false;
                match result {
                    Ok(resp) => {
                        this.vocab_import_status = Some(format!(
                            "Imported {} · Skipped {} · Total {}",
                            resp.imported, resp.skipped, resp.total
                        ));
                        this.vocab_import_input.update(cx, |f, cx| f.clear(cx));
                        this.refresh_vocab(cx);
                        this.refresh_daily_plan(cx);
                    }
                    Err(e) => this.vocab.error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn export_vocab_csv_to_file(&mut self, cx: &mut Context<Self>) {
        if self.vocab_export_pending {
            return;
        }
        self.vocab_export_pending = true;
        self.vocab_export_status = None;
        self.vocab.error = None;
        cx.notify();
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move {
                    let csv = client.export_vocab_csv()?;
                    let base = std::env::var_os("XDG_DATA_HOME")
                        .map(std::path::PathBuf::from)
                        .or_else(|| {
                            std::env::var_os("HOME")
                                .map(|h| std::path::PathBuf::from(h).join(".local/share"))
                        })
                        .unwrap_or_else(|| std::path::PathBuf::from("."));
                    let dir = base.join("kotoba");
                    std::fs::create_dir_all(&dir)
                        .map_err(|e| format!("Could not create export folder: {e}"))?;
                    let out_path = dir.join("vocab-export.csv");
                    std::fs::write(&out_path, csv.as_bytes())
                        .map_err(|e| format!("Could not write CSV export: {e}"))?;
                    Ok::<String, String>(out_path.display().to_string())
                })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.vocab_export_pending = false;
                match result {
                    Ok(path_str) => {
                        this.vocab_export_status = Some(format!("Exported CSV to {path_str}"));
                    }
                    Err(e) => this.vocab.error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    // --------------------------------------------------- daily plan & onboarding

    pub(crate) fn refresh_daily_plan(&mut self, cx: &mut Context<Self>) {
        self.daily_plan_loading = true;
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.get_daily_plan() })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.daily_plan_loading = false;
                if let Ok(plan) = result {
                    let should_onboard = !plan.onboarding_completed && !this.onboarding_checked;
                    this.daily_plan = Some(plan);
                    if should_onboard {
                        this.onboarding_checked = true;
                        if this.overlay.is_none() {
                            this.onboarding_source = this.source_lang.clone();
                            this.onboarding_target = this.target_lang.clone();
                            this.onboarding_level = this.settings.level.clone();
                            this.overlay = Some(Overlay::Onboarding);
                        }
                    } else {
                        this.onboarding_checked = true;
                    }
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn open_onboarding(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        self.cancel_recording();
        self.onboarding_source = self.source_lang.clone();
        self.onboarding_target = self.target_lang.clone();
        self.onboarding_level = self.settings.level.clone();
        self.onboarding_error = None;
        self.overlay = Some(Overlay::Onboarding);
        self.sheet_scroll = ScrollHandle::new();
        if self.packs.is_empty() {
            self.refresh_packs(cx);
        }
        window.focus(&self.focus_handle, cx);
        cx.notify();
    }

    pub(crate) fn complete_onboarding(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        if self.onboarding_pending {
            return;
        }
        self.onboarding_pending = true;
        self.onboarding_error = None;
        cx.notify();
        let catchup_raw = self.onboarding_catchup_input.read(cx).text().trim().to_owned();
        let req = OnboardingRequest {
            source_lang: self.onboarding_source.clone(),
            target_lang: self.onboarding_target.clone(),
            level: self.onboarding_level.clone(),
            catchup_text: if catchup_raw.is_empty() {
                None
            } else {
                Some(catchup_raw)
            },
            seed_starter: self.onboarding_seed_starter,
        };
        let client = self.client();
        window.focus(&self.focus_handle, cx);
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.complete_onboarding(&req) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.onboarding_pending = false;
                match result {
                    Ok(resp) => {
                        if !resp.source_lang.is_empty() {
                            this.source_lang = resp.source_lang;
                        } else {
                            this.source_lang = this.onboarding_source.clone();
                        }
                        if !resp.target_lang.is_empty() {
                            this.target_lang = resp.target_lang;
                        } else {
                            this.target_lang = this.onboarding_target.clone();
                        }
                        if !resp.level.is_empty() {
                            this.settings.level = resp.level.clone();
                            this.scenario_level = resp.level;
                        } else {
                            this.settings.level = this.onboarding_level.clone();
                            this.scenario_level = this.onboarding_level.clone();
                        }
                        let _ = save_settings(&this.settings);
                        this.onboarding_catchup_input.update(cx, |f, cx| f.clear(cx));
                        this.overlay = None;
                        this.refresh_packs(cx);
                        this.refresh_scenarios(cx);
                        this.refresh_sessions(cx);
                        this.refresh_vocab(cx);
                        this.refresh_progress(cx);
                        this.refresh_daily_plan(cx);
                    }
                    Err(e) => this.onboarding_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    // --------------------------------------------------- tap-any-word lookup

    pub(crate) fn lookup_words(&mut self, source: LookupSource, text: String, cx: &mut Context<Self>) {
        if self.lookup_source == Some(source) && !self.lookup_loading {
            self.lookup_source = None;
            self.lookup_selected = None;
            cx.notify();
            return;
        }
        if text.trim().is_empty() {
            return;
        }
        self.lookup_source = Some(source);
        self.lookup_context_text = text.clone();
        self.lookup_loading = true;
        self.lookup_error = None;
        self.lookup_tokens.clear();
        self.lookup_selected = None;
        cx.notify();
        let client = self.client();
        let lang = self.target_lang.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.tokenize(&text, Some(&lang)) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.lookup_loading = false;
                match result {
                    Ok(resp) => {
                        this.lookup_tokens = resp.tokens;
                    }
                    Err(e) => this.lookup_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn add_token_to_deck(&mut self, tok: TokenSpan, cx: &mut Context<Self>) {
        let word = if !tok.lemma.is_empty() {
            tok.lemma.clone()
        } else {
            tok.surface.clone()
        };
        if word.trim().is_empty() {
            return;
        }
        let client = self.client();
        let mark = word.clone();
        let surface_mark = tok.surface.clone();
        let context_sentence = self.lookup_context_text.trim().to_owned();
        let context_source = match self.lookup_source {
            Some(LookupSource::Reading) => "reading",
            _ => "chat",
        }
        .to_owned();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move {
                    client.add_vocab_with_context(
                        &word,
                        &tok.reading,
                        &tok.meaning,
                        &context_sentence,
                        &context_source,
                    )
                })
                .await;
            let _ = this.update(cx, |this, cx| {
                match result {
                    Ok(_) => {
                        if !this.lookup_added_words.contains(&mark) {
                            this.lookup_added_words.push(mark);
                        }
                        if !this.lookup_added_words.contains(&surface_mark) {
                            this.lookup_added_words.push(surface_mark.clone());
                        }
                        for t in &mut this.lookup_tokens {
                            if t.surface == surface_mark {
                                t.in_deck = true;
                            }
                        }
                        this.refresh_vocab(cx);
                    }
                    Err(e) => this.lookup_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    // --------------------------------------------------- grammar milestones

    pub(crate) fn refresh_grammar_milestones(&mut self, cx: &mut Context<Self>) {
        self.grammar_loading = true;
        self.grammar_error = None;
        cx.notify();
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.get_grammar_milestones() })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.grammar_loading = false;
                match result {
                    Ok(resp) => this.grammar_milestones = resp.milestones,
                    Err(e) => this.grammar_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn cycle_grammar_milestone(
        &mut self,
        pattern_id: String,
        current_status: String,
        tier: String,
        cx: &mut Context<Self>,
    ) {
        let next_status = match current_status.as_str() {
            "unseen" => "practicing",
            "practicing" => "mastered",
            _ => "unseen",
        }
        .to_owned();
        let client = self.client();
        let pid = pattern_id.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move {
                    client.update_grammar_milestone(&pid, &next_status, &tier)
                })
                .await;
            let _ = this.update(cx, |this, cx| {
                match result {
                    Ok(updated) => {
                        if let Some(slot) = this
                            .grammar_milestones
                            .iter_mut()
                            .find(|m| m.pattern_id == pattern_id)
                        {
                            *slot = updated;
                        } else {
                            this.refresh_grammar_milestones(cx);
                        }
                    }
                    Err(e) => this.grammar_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    // --------------------------------------------------- immersion analysis

    pub(crate) fn analyze_immersion_text(&mut self, text: String, cx: &mut Context<Self>) {
        if self.immersion_loading || text.trim().is_empty() {
            return;
        }
        self.immersion_loading = true;
        self.immersion_error = None;
        self.immersion_source_text = text.clone();
        cx.notify();
        let client = self.client();
        let lang = self.target_lang.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.analyze_immersion(&text, Some(&lang)) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.immersion_loading = false;
                match result {
                    Ok(resp) => this.immersion_result = Some(resp),
                    Err(e) => this.immersion_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn start_hvpt_quiz(&mut self, cx: &mut Context<Self>) {
        if self.hvpt_loading {
            return;
        }
        self.hvpt_loading = true;
        self.hvpt_error = None;
        self.hvpt_picked = None;
        cx.notify();
        let client = self.client();
        let pack = self.target_lang.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.hvpt_quiz(Some(&pack), None, true) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.hvpt_loading = false;
                match result {
                    Ok(quiz) => {
                        if !quiz.audio_wav_b64.is_empty() {
                            let _ = this.play_b64(&quiz.audio_wav_b64);
                        }
                        this.hvpt_quiz = Some(quiz);
                    }
                    Err(e) => this.hvpt_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn fetch_cloze_card(&mut self, cx: &mut Context<Self>) {
        if self.cloze_loading {
            return;
        }
        self.cloze_loading = true;
        self.cloze_error = None;
        self.cloze_revealed = false;
        cx.notify();
        let client = self.client();
        let pack = self.target_lang.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.cloze_card(Some(&pack), None) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.cloze_loading = false;
                match result {
                    Ok(card) => this.cloze_card = Some(card),
                    Err(e) => this.cloze_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn grade_cloze_card(&mut self, word: String, grade: &'static str, cx: &mut Context<Self>) {
        let client = self.client();
        let payload = json!({"word": word, "grade": grade});
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.post_json("/api/vocab/review", &payload, 10) })
                .await;
            let _ = this.update(cx, |this, cx| {
                match result {
                    Ok(v) => {
                        if let Some(c) = v.get("counts").cloned() {
                            if let Ok(counts) = serde_json::from_value::<VocabCounts>(c) {
                                this.vocab.counts = counts;
                            }
                        }
                    }
                    Err(e) => this.cloze_error = Some(e),
                }
                this.fetch_cloze_card(cx);
            });
        })
        .detach();
    }

    // --------------------------------------------------- v0.0.5 auth & admin

    pub(crate) fn refresh_auth_status(&mut self, cx: &mut Context<Self>) {
        self.auth_loading = true;
        self.auth_error = None;
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.auth_status() })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.auth_loading = false;
                match result {
                    Ok(status) => {
                        let is_admin = status.user.as_ref().map(|u| u.is_admin).unwrap_or(false);
                        this.auth_status = Some(status);
                        if is_admin {
                            this.refresh_auth_invites(cx);
                        } else {
                            this.auth_invites.clear();
                        }
                    }
                    Err(e) => this.auth_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn auth_sign_in(&mut self, cx: &mut Context<Self>) {
        if self.auth_pending {
            return;
        }
        let username = self.auth_username_input.read(cx).text().trim().to_owned();
        let password = self.auth_password_input.read(cx).text().to_owned();
        if username.is_empty() || password.is_empty() {
            self.auth_error = Some("Enter both username and password.".into());
            cx.notify();
            return;
        }
        self.auth_pending = true;
        self.auth_error = None;
        self.auth_notice = None;
        cx.notify();
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.auth_login(&username, &password, "kotoba-gpui") })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.auth_pending = false;
                match result {
                    Ok(resp) => {
                        this.settings.api_token = resp.token.clone();
                        let _ = save_settings(&this.settings);
                        this.settings_token_input
                            .update(cx, |f, cx| f.set_text(resp.token, cx));
                        this.auth_password_input.update(cx, |f, cx| f.clear(cx));
                        this.auth_notice = Some(format!("Signed in as {}.", resp.user.username));
                        this.refresh_auth_status(cx);
                        this.refresh_sessions(cx);
                        this.refresh_vocab(cx);
                        this.refresh_progress(cx);
                        this.refresh_daily_plan(cx);
                    }
                    Err(e) => this.auth_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn auth_register(&mut self, cx: &mut Context<Self>) {
        if self.auth_pending {
            return;
        }
        let username = self.auth_username_input.read(cx).text().trim().to_owned();
        let password = self.auth_password_input.read(cx).text().to_owned();
        let invite = self.auth_invite_input.read(cx).text().trim().to_owned();
        if username.is_empty() || password.is_empty() {
            self.auth_error = Some("Enter a username and password to register.".into());
            cx.notify();
            return;
        }
        self.auth_pending = true;
        self.auth_error = None;
        self.auth_notice = None;
        cx.notify();
        let client = self.client();
        let display_name = username.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move {
                    client.auth_register(&username, &password, &display_name, &invite, "kotoba-gpui")
                })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.auth_pending = false;
                match result {
                    Ok(resp) => {
                        this.settings.api_token = resp.token.clone();
                        let _ = save_settings(&this.settings);
                        this.settings_token_input
                            .update(cx, |f, cx| f.set_text(resp.token, cx));
                        this.auth_password_input.update(cx, |f, cx| f.clear(cx));
                        this.auth_invite_input.update(cx, |f, cx| f.clear(cx));
                        this.auth_notice =
                            Some(format!("Registered and signed in as {}.", resp.user.username));
                        this.refresh_auth_status(cx);
                        this.refresh_sessions(cx);
                        this.refresh_vocab(cx);
                        this.refresh_progress(cx);
                        this.refresh_daily_plan(cx);
                    }
                    Err(e) => this.auth_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn auth_sign_out(&mut self, cx: &mut Context<Self>) {
        if self.auth_pending {
            return;
        }
        self.auth_pending = true;
        self.auth_error = None;
        self.auth_notice = None;
        cx.notify();
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let _ = cx
                .background_spawn(async move { client.auth_logout() })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.auth_pending = false;
                this.settings.api_token.clear();
                let _ = save_settings(&this.settings);
                this.settings_token_input.update(cx, |f, cx| f.clear(cx));
                this.auth_invites.clear();
                this.auth_notice = Some("Signed out.".into());
                this.refresh_auth_status(cx);
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn auth_set_signup_mode(&mut self, mode: String, cx: &mut Context<Self>) {
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.auth_set_signup_mode(&mode) })
                .await;
            let _ = this.update(cx, |this, cx| {
                match result {
                    Ok(new_mode) => {
                        if let Some(st) = &mut this.auth_status {
                            st.signup_mode = new_mode.clone();
                        }
                        this.auth_notice = Some(format!("Signup mode set to {new_mode}."));
                    }
                    Err(e) => this.auth_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn refresh_auth_invites(&mut self, cx: &mut Context<Self>) {
        self.auth_invites_loading = true;
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.auth_list_invites() })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.auth_invites_loading = false;
                if let Ok(resp) = result {
                    this.auth_invites = resp.invites;
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn auth_create_invite(&mut self, cx: &mut Context<Self>) {
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.auth_create_invite(5, 7) })
                .await;
            let _ = this.update(cx, |this, cx| {
                match result {
                    Ok(inv) => {
                        this.auth_notice = Some(format!("Created invite code: {}", inv.code));
                        this.refresh_auth_invites(cx);
                    }
                    Err(e) => this.auth_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn auth_delete_invite(&mut self, code: String, cx: &mut Context<Self>) {
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.auth_delete_invite(&code) })
                .await;
            let _ = this.update(cx, |this, cx| {
                match result {
                    Ok(()) => this.refresh_auth_invites(cx),
                    Err(e) => this.auth_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    // --------------------------------------------------- v0.0.5 two-tier dictionaries

    pub(crate) fn refresh_dictionaries(&mut self, cx: &mut Context<Self>) {
        self.dictionaries_loading = true;
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.list_dictionaries() })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.dictionaries_loading = false;
                if let Ok(resp) = result {
                    this.dictionaries = resp.dictionaries;
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn install_full_dictionary(&mut self, lang: String, cx: &mut Context<Self>) {
        if self.dict_action_lang.is_some() {
            return;
        }
        self.dict_action_lang = Some(lang.clone());
        self.dict_status_msg = Some(format!("Installing full {} dictionary…", lang.to_uppercase()));
        cx.notify();
        let client = self.client();
        let lang_req = lang.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.install_full_dictionary(&lang_req) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.dict_action_lang = None;
                match result {
                    Ok(_) => {
                        this.dict_status_msg =
                            Some(format!("Full {} dictionary install started/ready.", lang.to_uppercase()));
                        this.refresh_dictionaries(cx);
                    }
                    Err(e) => this.dict_status_msg = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn delete_full_dictionary(&mut self, lang: String, cx: &mut Context<Self>) {
        if self.dict_action_lang.is_some() {
            return;
        }
        self.dict_action_lang = Some(lang.clone());
        cx.notify();
        let client = self.client();
        let lang_req = lang.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.delete_full_dictionary(&lang_req) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.dict_action_lang = None;
                match result {
                    Ok(()) => {
                        this.dict_status_msg =
                            Some(format!("Removed full {} dictionary.", lang.to_uppercase()));
                        this.refresh_dictionaries(cx);
                    }
                    Err(e) => this.dict_status_msg = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn search_dictionary_or_pack(&mut self, cx: &mut Context<Self>) {
        let query = self.vocab_search_input.read(cx).text().trim().to_owned();
        if query.is_empty() {
            self.dict_results.clear();
            self.dict_search_error = None;
            self.refresh_pack_vocab(cx);
            return;
        }
        self.dict_search_loading = true;
        self.dict_search_error = None;
        cx.notify();
        let client = self.client();
        let lang = self.target_lang.clone();
        let scope = self.dict_scope.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.search_dictionary_scoped(&query, &lang, &scope) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.dict_search_loading = false;
                match result {
                    Ok(v) => {
                        let arr = v
                            .get("results")
                            .or_else(|| v.get("entries"))
                            .or_else(|| v.get("items"))
                            .and_then(|x| x.as_array())
                            .cloned()
                            .unwrap_or_default();
                        this.dict_results = arr
                            .into_iter()
                            .enumerate()
                            .map(|(idx, item)| {
                                let word = as_str(&item, "word");
                                let lemma = as_str(&item, "lemma");
                                let reading = as_str(&item, "reading");
                                let meaning = {
                                    let m = as_str(&item, "meaning");
                                    if !m.is_empty() {
                                        m
                                    } else if let Some(glosses) = item.get("glosses").and_then(|g| g.as_array()) {
                                        glosses
                                            .iter()
                                            .filter_map(|g| g.as_str())
                                            .collect::<Vec<_>>()
                                            .join("; ")
                                    } else {
                                        as_str(&item, "gloss")
                                    }
                                };
                                let tier = {
                                    let t = as_str(&item, "tier");
                                    if !t.is_empty() {
                                        t
                                    } else {
                                        as_str(&item, "source")
                                    }
                                };
                                PackVocabItem {
                                    id: format!("dict-{idx}"),
                                    rank: item.get("rank").and_then(|r| r.as_i64()),
                                    word: if !word.is_empty() { word } else { lemma },
                                    reading,
                                    meaning,
                                    pos: item.get("pos").and_then(|p| p.as_str()).map(str::to_owned),
                                    tier,
                                    example: item.get("example").and_then(|e| e.as_str()).map(str::to_owned),
                                    example_reading: None,
                                    zipf: None,
                                    curated: None,
                                }
                            })
                            .filter(|x| !x.word.is_empty())
                            .collect();
                    }
                    Err(e) => this.dict_search_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    // --------------------------------------------------- v0.0.5 weak phonemes & pitch contour

    pub(crate) fn refresh_weak_phonemes(&mut self, cx: &mut Context<Self>) {
        self.weak_phonemes_loading = true;
        let client = self.client();
        let lang = self.target_lang.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.get_weak_phonemes(Some(&lang)) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.weak_phonemes_loading = false;
                if let Ok(resp) = result {
                    this.weak_phonemes = resp.weak_phonemes;
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn run_pitch_compare(&mut self, cx: &mut Context<Self>) {
        if self.pitch_compare_loading {
            return;
        }
        let Some(audio_b64) = self.last_pron_audio_b64.clone() else {
            self.pitch_compare_error = Some("Record a shadow attempt first.".into());
            cx.notify();
            return;
        };
        let target = self.pron.target.clone();
        if target.trim().is_empty() {
            return;
        }
        self.pitch_compare_loading = true;
        self.pitch_compare_error = None;
        cx.notify();
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.compare_shadowing(&target, &audio_b64) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.pitch_compare_loading = false;
                match result {
                    Ok(resp) => this.pitch_compare = Some(resp),
                    Err(e) => this.pitch_compare_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    // --------------------------------------------------- v0.0.5 library, i+1 story & subtitles

    pub(crate) fn refresh_library(&mut self, cx: &mut Context<Self>) {
        self.library_loading = true;
        let client = self.client();
        let lang = self.target_lang.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.list_library(Some(&lang)) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.library_loading = false;
                if let Ok(resp) = result {
                    this.library_items = resp.items;
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn save_immersion_to_library(&mut self, cx: &mut Context<Self>) {
        if self.library_saving {
            return;
        }
        let text = if !self.immersion_source_text.trim().is_empty() {
            self.immersion_source_text.clone()
        } else if let Some(p) = &self.reading.passage {
            p.passage.clone()
        } else {
            return;
        };
        let title: String = text.chars().take(28).collect::<String>().trim().to_owned();
        let title = if title.is_empty() {
            "Saved Reading".to_owned()
        } else {
            title
        };
        self.library_saving = true;
        self.library_status = None;
        cx.notify();
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.save_library_item(&title, &text, "article") })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.library_saving = false;
                match result {
                    Ok(item) => {
                        this.library_status = Some(format!("Saved \"{}\" to library.", item.title));
                        this.refresh_library(cx);
                    }
                    Err(e) => this.immersion_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn open_library_item(&mut self, item_id: String, cx: &mut Context<Self>) {
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.get_library_item(&item_id) })
                .await;
            let _ = this.update(cx, |this, cx| {
                match result {
                    Ok(v) => {
                        let item = v.get("item").unwrap_or(&v);
                        let title = as_str(item, "title");
                        let text = as_str(item, "text");
                        if !text.is_empty() {
                            this.reading.set_passage(ReadingPassage {
                                title: if title.is_empty() { "Library Item".to_owned() } else { title },
                                passage: text.clone(),
                                ..Default::default()
                            });
                            this.analyze_immersion_text(text, cx);
                        }
                    }
                    Err(e) => this.immersion_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn delete_library_item(&mut self, item_id: String, cx: &mut Context<Self>) {
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.delete_library_item(&item_id) })
                .await;
            let _ = this.update(cx, |this, cx| {
                match result {
                    Ok(()) => this.refresh_library(cx),
                    Err(e) => this.immersion_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn generate_i_plus_one_story(&mut self, cx: &mut Context<Self>) {
        if self.story_generating {
            return;
        }
        let topic = self.story_topic_input.read(cx).text().trim().to_owned();
        self.story_generating = true;
        self.immersion_error = None;
        self.library_status = None;
        cx.notify();
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.generate_i_plus_one_story(&topic, true) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.story_generating = false;
                match result {
                    Ok(v) => {
                        let story = v.get("story").unwrap_or(&v);
                        let title = {
                            let t = as_str(story, "title");
                            if t.is_empty() { "i+1 Story".to_owned() } else { t }
                        };
                        let text = {
                            let t = as_str(story, "text");
                            if !t.is_empty() { t } else { as_str(story, "passage") }
                        };
                        let reading = as_str(story, "reading");
                        let translation = as_str(story, "translation");
                        if !text.is_empty() {
                            this.reading.set_passage(ReadingPassage {
                                title: title.clone(),
                                passage: text.clone(),
                                reading,
                                translation,
                                ..Default::default()
                            });
                            this.immersion_source_text = text;
                            this.library_status = Some(format!("Generated & saved \"{title}\"."));
                            this.refresh_library(cx);
                        }
                    }
                    Err(e) => this.immersion_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn mine_subtitles_from_input(&mut self, cx: &mut Context<Self>) {
        if self.subtitle_mining {
            return;
        }
        let raw = self.subtitle_input.read(cx).text().trim().to_owned();
        if raw.is_empty() {
            return;
        }
        self.subtitle_mining = true;
        self.subtitle_error = None;
        cx.notify();
        let client = self.client();
        let lang = self.target_lang.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.mine_subtitles(&raw, Some(&lang)) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.subtitle_mining = false;
                match result {
                    Ok(resp) => this.subtitle_result = Some(resp),
                    Err(e) => this.subtitle_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn add_subtitle_candidate_to_deck(
        &mut self,
        cand: SubtitleCandidate,
        cx: &mut Context<Self>,
    ) {
        let word = if !cand.lemma.is_empty() {
            cand.lemma.clone()
        } else {
            cand.target_word.clone()
        };
        if word.trim().is_empty() {
            return;
        }
        let client = self.client();
        let mark = word.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move {
                    client.add_vocab_with_context(
                        &word,
                        &cand.reading,
                        &cand.meaning,
                        &cand.sentence,
                        "subtitle",
                    )
                })
                .await;
            let _ = this.update(cx, |this, cx| {
                match result {
                    Ok(_) => {
                        if !this.subtitle_added.contains(&mark) {
                            this.subtitle_added.push(mark);
                        }
                        this.refresh_vocab(cx);
                    }
                    Err(e) => this.subtitle_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    // --------------------------------------------------- v0.0.5 unit path, script, mistakes, journal & backup

    pub(crate) fn refresh_curriculum_units(&mut self, cx: &mut Context<Self>) {
        self.curriculum_loading = true;
        self.curriculum_error = None;
        cx.notify();
        let client = self.client();
        let lang = self.target_lang.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.get_curriculum_units(Some(&lang)) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.curriculum_loading = false;
                match result {
                    Ok(resp) => this.curriculum_units = resp.units,
                    Err(e) => this.curriculum_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn refresh_script_deck(&mut self, cx: &mut Context<Self>) {
        self.script_loading = true;
        self.script_error = None;
        cx.notify();
        let client = self.client();
        let lang = self.target_lang.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.get_script_deck(Some(&lang), None) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.script_loading = false;
                match result {
                    Ok(deck) => this.script_deck = Some(deck),
                    Err(e) => this.script_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn start_script_quiz(&mut self, cx: &mut Context<Self>) {
        self.script_loading = true;
        self.script_error = None;
        self.script_quiz_index = 0;
        self.script_quiz_picked = None;
        self.script_quiz_score = 0;
        cx.notify();
        let client = self.client();
        let lang = self.target_lang.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.get_script_quiz(Some(&lang), None, 8) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.script_loading = false;
                match result {
                    Ok(quiz) => this.script_quiz = Some(quiz),
                    Err(e) => this.script_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn answer_script_quiz(&mut self, option: String, cx: &mut Context<Self>) {
        let Some(quiz) = &self.script_quiz else {
            return;
        };
        let Some(q) = quiz.questions.get(self.script_quiz_index) else {
            return;
        };
        if self.script_quiz_picked.is_some() {
            return;
        }
        let is_correct = option == q.answer;
        if is_correct {
            self.script_quiz_score += 1;
        }
        self.script_quiz_picked = Some(option);
        let ch = q.char_str.clone();
        let lang = self.target_lang.clone();
        let client = self.client();
        cx.notify();
        cx.spawn(async move |this, cx| {
            let _ = cx
                .background_spawn(async move {
                    client.submit_script_answer(Some(&lang), &ch, is_correct)
                })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.refresh_script_deck(cx);
            });
        })
        .detach();
    }

    pub(crate) fn refresh_mistakes(&mut self, cx: &mut Context<Self>) {
        self.mistakes_loading = true;
        self.mistakes_error = None;
        cx.notify();
        let client = self.client();
        let lang = self.target_lang.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.list_mistakes(Some(&lang)) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.mistakes_loading = false;
                match result {
                    Ok(resp) => this.mistakes = resp.mistakes,
                    Err(e) => this.mistakes_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn toggle_mistake_mastered(&mut self, mistake_id: String, cx: &mut Context<Self>) {
        let client = self.client();
        let mid = mistake_id.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.toggle_mistake(&mid) })
                .await;
            let _ = this.update(cx, |this, cx| {
                match result {
                    Ok(updated) => {
                        if let Some(slot) = this.mistakes.iter_mut().find(|m| m.id == mistake_id) {
                            *slot = updated;
                        } else {
                            this.refresh_mistakes(cx);
                        }
                    }
                    Err(e) => this.mistakes_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn delete_mistake_item(&mut self, mistake_id: String, cx: &mut Context<Self>) {
        let client = self.client();
        let mid = mistake_id.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.delete_mistake(&mid) })
                .await;
            let _ = this.update(cx, |this, cx| {
                match result {
                    Ok(()) => this.mistakes.retain(|m| m.id != mistake_id),
                    Err(e) => this.mistakes_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn refresh_journal(&mut self, cx: &mut Context<Self>) {
        self.journal_loading = true;
        self.journal_error = None;
        cx.notify();
        let client = self.client();
        let lang = self.target_lang.clone();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.list_journal(Some(&lang)) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.journal_loading = false;
                match result {
                    Ok(resp) => this.journal_entries = resp.entries,
                    Err(e) => this.journal_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn submit_journal_check(&mut self, cx: &mut Context<Self>) {
        if self.journal_checking {
            return;
        }
        let prompt = self.journal_prompt_input.read(cx).text().trim().to_owned();
        let user_text = self.journal_text_input.read(cx).text().trim().to_owned();
        if user_text.is_empty() {
            self.journal_error = Some("Write a few sentences first.".into());
            cx.notify();
            return;
        }
        self.journal_checking = true;
        self.journal_error = None;
        cx.notify();
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move { client.check_journal(&prompt, &user_text) })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.journal_checking = false;
                match result {
                    Ok(entry) => {
                        this.journal_latest = Some(entry);
                        this.journal_text_input.update(cx, |f, cx| f.clear(cx));
                        this.refresh_journal(cx);
                    }
                    Err(e) => this.journal_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub(crate) fn export_backup_zip(&mut self, cx: &mut Context<Self>) {
        if self.backup_exporting {
            return;
        }
        self.backup_exporting = true;
        self.backup_status = None;
        self.settings_error = None;
        cx.notify();
        let client = self.client();
        cx.spawn(async move |this, cx| {
            let result = cx
                .background_spawn(async move {
                    let bytes = client.export_backup_bytes()?;
                    let home = std::env::var_os("HOME")
                        .map(std::path::PathBuf::from)
                        .unwrap_or_else(|| std::path::PathBuf::from("."));
                    let out_path = home.join("kotoba-backup.zip");
                    std::fs::write(&out_path, &bytes)
                        .map_err(|e| format!("Could not write backup zip: {e}"))?;
                    Ok::<String, String>(out_path.display().to_string())
                })
                .await;
            let _ = this.update(cx, |this, cx| {
                this.backup_exporting = false;
                match result {
                    Ok(path) => this.backup_status = Some(format!("Saved backup to {path}")),
                    Err(e) => this.settings_error = Some(e),
                }
                cx.notify();
            });
        })
        .detach();
    }

    // --------------------------------------------------- navigation helpers

    pub(crate) fn open_practice(&mut self, sub: PracticeSubMode, window: &mut Window, cx: &mut Context<Self>) {
        if self.recording.is_some() {
            return;
        }
        self.tab = TabMode::Practice;
        self.practice_sub = sub;
        self.overlay = None;
        if sub == PracticeSubMode::Pronunciation {
            if self.minimal_pairs.is_empty() && !self.minimal_pairs_loading {
                self.refresh_minimal_pairs(cx);
            }
            if !self.weak_phonemes_loading {
                self.refresh_weak_phonemes(cx);
            }
        } else if sub == PracticeSubMode::Reading && !self.library_loading {
            self.refresh_library(cx);
        }
        window.focus(&self.focus_handle, cx);
        cx.notify();
    }

    pub(crate) fn open_vocab(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        if self.recording.is_some() {
            return;
        }
        self.tab = TabMode::Vocab;
        self.overlay = None;
        self.refresh_vocab(cx);
        self.refresh_dictionaries(cx);
        window.focus(&self.focus_handle, cx);
        cx.notify();
    }

    pub(crate) fn practice_from_chat(
        &mut self,
        text: String,
        reading: String,
        romaji: String,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) {
        if self.recording.is_some() || self.pending.is_some() {
            return;
        }
        self.pron.set_target(text, reading, romaji);
        self.open_practice(PracticeSubMode::Pronunciation, window, cx);
    }

    pub(crate) fn use_voice_report_for_drill(
        &mut self,
        text: String,
        report: PronResult,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) {
        if self.recording.is_some() {
            return;
        }
        self.pron.reading = report.kana.clone();
        self.pron.romaji.clear();
        self.pron.target = text;
        self.pron.result = Some(report);
        self.pron.error = None;
        self.open_practice(PracticeSubMode::Pronunciation, window, cx);
    }

    pub(crate) fn open_settings(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        self.cancel_recording();
        self.overlay = Some(Overlay::Settings);
        self.settings_error = None;
        self.settings_status = None;
        let url = self.settings.server_url.clone();
        let tok = self.settings.api_token.clone();
        self.settings_url_input.update(cx, |f, cx| f.set_text(url, cx));
        self.settings_token_input.update(cx, |f, cx| f.set_text(tok, cx));
        self.refresh_auth_status(cx);
        self.refresh_dictionaries(cx);
        self.refresh_llm_config(cx);
        self.refresh_packs(cx);
        self.refresh_tts_config(cx);
        let handle = self.settings_url_input.read(cx).focus_handle(cx);
        window.focus(&handle, cx);
        cx.notify();
    }

    pub(crate) fn save_server_settings(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        let raw = self
            .settings_url_input
            .read(cx)
            .text()
            .trim()
            .trim_end_matches('/')
            .to_owned();
        if !(raw.starts_with("http://") || raw.starts_with("https://")) || raw.len() < 10 {
            self.settings_error = Some("Use a full address like http://127.0.0.1:18472".into());
            cx.notify();
            return;
        }
        self.settings.server_url = raw;
        self.settings.api_token = self.settings_token_input.read(cx).text().trim().to_owned();
        if let Err(e) = save_settings(&self.settings) {
            self.settings_error = Some(e);
            cx.notify();
            return;
        }
        self.settings_error = None;
        self.settings_status = Some("Server settings saved.".into());
        self.refresh_scenarios(cx);
        self.refresh_sessions(cx);
        self.refresh_vocab(cx);
        self.refresh_llm_config(cx);
        self.refresh_packs(cx);
        self.refresh_tts_config(cx);
        window.focus(&self.focus_handle, cx);
        cx.notify();
    }

    pub(crate) fn close_overlay(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        self.overlay = None;
        window.focus(&self.focus_handle, cx);
        cx.notify();
    }

    // --------------------------------------------------- shared UI helpers

    pub(crate) fn pill_button<F>(
        &self,
        id: impl Into<gpui::ElementId>,
        label: impl Into<SharedString>,
        active: bool,
        cx: &mut Context<Self>,
        f: F,
    ) -> Stateful<Div>
    where
        F: Fn(&mut Self, &mut Window, &mut Context<Self>) + 'static,
    {
        let label = label.into();
        let (bg, fg) = if active {
            (self.accent(), self.on_accent())
        } else {
            (control_fill(&self.look), self.ink())
        };
        div()
            .id(id.into())
            .h(px(44.))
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

    pub(crate) fn icon_button<F>(
        &self,
        id: impl Into<gpui::ElementId>,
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
            .id(id.into())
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

    pub(crate) fn stat_chip(&self, label: String) -> Div {
        chip(&self.look).text_color(self.secondary()).child(label)
    }

    pub(crate) fn sheet_grabber(&self) -> Div {
        div().w_full().flex().justify_center().child(
            div()
                .w(px(36.))
                .h(px(4.))
                .rounded_full()
                .bg(color(self.look.palette.foreground, 0.22)),
        )
    }

    pub(crate) fn sheet_close(&self, cx: &mut Context<Self>) -> AnyElement {
        div()
            .id("kotoba-sheet-close")
            .size(px(44.))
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

    pub(crate) fn sheet_header(
        &self,
        title: &'static str,
        subtitle: &'static str,
        close_slot: Option<AnyElement>,
    ) -> Div {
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

    pub(crate) fn sheet_layer(&self, sheet_state: Stateful<Div>, vw: f32) -> Stateful<Div> {
        let layer = modal_layer(motion::DIM_ALPHA)
            .id("kotoba-layer")
            .flex()
            .flex_col()
            .justify_end()
            .items_center();
        div()
            .id("kotoba-modal")
            .absolute()
            .inset_0()
            .child(layer.child(sheet_state.w(px(vw.min(720.0)))))
    }

    // --------------------------------------------------- top bar & mode strip

    fn top_bar(&self, cx: &mut Context<Self>) -> Div {
        let subtitle = match self.tab {
            TabMode::Chat => match &self.scenario {
                Some(sc) => format!("{} · {} · {}", sc.en, sc.level, sc.register),
                None => format!("{} · JLPT {}", self.session_title, self.settings.level),
            },
            TabMode::Practice => match self.practice_sub {
                PracticeSubMode::Pronunciation => "Practice · Pronunciation drill".to_owned(),
                PracticeSubMode::Reading => "Practice · Reading aloud".to_owned(),
                PracticeSubMode::Translator => "Practice · Live translator".to_owned(),
            },
            TabMode::Vocab => format!(
                "Vocab · {} total · {} due",
                self.vocab.counts.total,
                self.vocab.counts.due + self.vocab.counts.new
            ),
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
            .gap(px(6.))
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
                    .child("こ"),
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
                "kotoba-sessions-btn",
                Icon::Recent,
                44.0,
                19.0,
                control_fill(&self.look),
                self.ink(),
                cx,
                |this, window, cx| {
                    this.cancel_recording();
                    this.overlay = Some(Overlay::Sessions);
                    this.sheet_scroll = ScrollHandle::new();
                    this.refresh_sessions(cx);
                    window.focus(&this.focus_handle, cx);
                    cx.notify();
                },
            ))
            .child(self.icon_button(
                "kotoba-progress-btn",
                Icon::Progress,
                44.0,
                19.0,
                control_fill(&self.look),
                self.ink(),
                cx,
                |this, window, cx| {
                    this.cancel_recording();
                    this.overlay = Some(Overlay::Progress);
                    this.sheet_scroll = ScrollHandle::new();
                    this.refresh_progress(cx);
                    this.refresh_pair_notes(cx);
                    this.refresh_grammar_milestones(cx);
                    window.focus(&this.focus_handle, cx);
                    cx.notify();
                },
            ))
            .child(self.icon_button(
                "kotoba-settings-btn",
                Icon::Settings,
                44.0,
                19.0,
                control_fill(&self.look),
                self.ink(),
                cx,
                |this, window, cx| this.open_settings(window, cx),
            ))
    }

    fn mode_strip(&self, cx: &mut Context<Self>) -> Div {
        let due_count = self.vocab.counts.due + self.vocab.counts.new;
        let vocab_label = if due_count > 0 {
            format!("Vocab ({due_count})")
        } else {
            "Vocab".to_owned()
        };

        let tab_chat = self.pill_button("kotoba-tab-chat", "Chat", self.tab == TabMode::Chat, cx, |this, window, cx| {
            if this.recording.is_some() {
                return;
            }
            this.tab = TabMode::Chat;
            this.overlay = None;
            window.focus(&this.focus_handle, cx);
            cx.notify();
        });
        let tab_practice = self.pill_button(
            "kotoba-tab-practice",
            "Practice",
            self.tab == TabMode::Practice,
            cx,
            |this, window, cx| this.open_practice(this.practice_sub, window, cx),
        );
        let tab_vocab = self.pill_button(
            "kotoba-tab-vocab",
            vocab_label,
            self.tab == TabMode::Vocab,
            cx,
            |this, window, cx| this.open_vocab(window, cx),
        );
        let scenarios_btn = self.icon_button(
            "kotoba-scenarios-btn",
            Icon::Message,
            44.0,
            18.0,
            if self.scenario.is_some() {
                color(self.look.accent, 0.2)
            } else {
                control_fill(&self.look)
            },
            if self.scenario.is_some() {
                self.accent_text()
            } else {
                self.ink()
            },
            cx,
            |this, window, cx| {
                if this.recording.is_some() {
                    return;
                }
                this.overlay = Some(Overlay::Scenarios);
                this.sheet_scroll = ScrollHandle::new();
                window.focus(&this.focus_handle, cx);
                cx.notify();
            },
        );
        let level_pill = self.pill_button(
            "kotoba-level-pill",
            self.settings.level.clone(),
            false,
            cx,
            |this, _window, cx| this.level_cycle(cx),
        );

        glass_group(&self.look)
            .absolute()
            .top(px(self.status_top + INSET + GROUP_HEIGHT + ISLAND_GAP))
            .left(px(self.col_x() + INSET))
            .right(px(self.col_x() + INSET))
            .h(px(52.))
            .p(px(4.))
            .flex()
            .items_center()
            .justify_between()
            .gap(px(5.))
            .child(
                div()
                    .flex()
                    .items_center()
                    .gap(px(4.))
                    .child(tab_chat)
                    .child(tab_practice)
                    .child(tab_vocab),
            )
            .child(
                div()
                    .flex()
                    .items_center()
                    .gap(px(4.))
                    .child(scenarios_btn)
                    .child(level_pill),
            )
    }

    // --------------------------------------------------- word lookup panel

    pub(crate) fn render_word_lookup_panel(&self, id_prefix: &'static str, cx: &mut Context<Self>) -> Div {
        let mut panel = div()
            .w_full()
            .mt(px(4.))
            .p(px(10.))
            .rounded(px(12.))
            .bg(color(self.look.palette.foreground, 0.05))
            .flex()
            .flex_col()
            .gap(px(8.));

        panel = panel.child(
            div()
                .flex()
                .items_center()
                .justify_between()
                .gap(px(6.))
                .flex_wrap()
                .child(
                    div()
                        .text_size(px(11.))
                        .font_weight(FontWeight::BOLD)
                        .text_color(self.secondary())
                        .child("TAP ANY WORD TO LOOK UP"),
                )
                .child(
                    div()
                        .flex()
                        .items_center()
                        .gap(px(6.))
                        .child(
                            div()
                                .text_size(px(10.5))
                                .text_color(self.good_color())
                                .child("● Known"),
                        )
                        .child(
                            div()
                                .text_size(px(10.5))
                                .text_color(self.warn_color())
                                .child("● In deck"),
                        )
                        .child(
                            div()
                                .text_size(px(10.5))
                                .text_color(self.accent_text())
                                .child("● New"),
                        ),
                ),
        );

        if self.lookup_loading {
            return panel.child(
                div()
                    .text_size(px(12.5))
                    .text_color(self.secondary())
                    .child("Tokenizing…"),
            );
        }
        if let Some(err) = &self.lookup_error {
            return panel.child(
                div()
                    .text_size(px(12.5))
                    .text_color(self.error_color())
                    .child(err.clone()),
            );
        }
        if self.lookup_tokens.is_empty() {
            return panel.child(
                div()
                    .text_size(px(12.5))
                    .text_color(self.secondary())
                    .child("No tokens found."),
            );
        }

        let mut chips_row = div().flex().items_center().gap(px(5.)).flex_wrap();
        for (i, tok) in self.lookup_tokens.iter().enumerate() {
            if tok.is_punct {
                chips_row = chips_row.child(
                    div()
                        .text_size(px(13.5))
                        .text_color(self.secondary())
                        .child(tok.surface.clone()),
                );
                continue;
            }
            let in_deck = tok.in_deck
                || self.lookup_added_words.contains(&tok.surface)
                || (!tok.lemma.is_empty() && self.lookup_added_words.contains(&tok.lemma));
            let (bg, fg) = if tok.known {
                (self.good_color().opacity(0.16), self.good_color())
            } else if in_deck {
                (self.warn_color().opacity(0.18), self.warn_color())
            } else {
                (color(self.look.accent, 0.16), self.accent_text())
            };
            let selected = self.lookup_selected == Some(i);
            let mut chip_btn = div()
                .id((id_prefix, i))
                .px(px(8.))
                .py(px(4.))
                .rounded(px(9.))
                .bg(bg)
                .text_size(px(14.))
                .font_weight(FontWeight::MEDIUM)
                .text_color(fg)
                .cursor_pointer()
                .on_click(cx.listener(move |this, _: &gpui::ClickEvent, _window, cx| {
                    this.lookup_selected = if this.lookup_selected == Some(i) {
                        None
                    } else {
                        Some(i)
                    };
                    cx.notify();
                }))
                .child(tok.surface.clone());
            if selected {
                chip_btn = chip_btn.border(px(1.5)).border_color(fg);
            }
            chips_row = chips_row.child(chip_btn);
        }
        panel = panel.child(chips_row);

        if let Some(sel_idx) = self.lookup_selected {
            if let Some(tok) = self.lookup_tokens.get(sel_idx) {
                let in_deck = tok.in_deck
                    || self.lookup_added_words.contains(&tok.surface)
                    || (!tok.lemma.is_empty() && self.lookup_added_words.contains(&tok.lemma));
                let hear_text = tok.surface.clone();
                let tok_for_add = tok.clone();
                let mut pop = div()
                    .w_full()
                    .p(px(10.))
                    .rounded(px(11.))
                    .bg(control_fill(&self.look))
                    .flex()
                    .flex_col()
                    .gap(px(5.));

                let mut head = div().flex().items_baseline().gap(px(7.)).flex_wrap().child(
                    div()
                        .text_size(px(17.))
                        .font_weight(FontWeight::BOLD)
                        .text_color(self.ink())
                        .child(tok.surface.clone()),
                );
                if !tok.reading.is_empty() && tok.reading != tok.surface {
                    head = head.child(
                        div()
                            .text_size(px(13.))
                            .text_color(self.secondary())
                            .child(tok.reading.clone()),
                    );
                }
                if !tok.ipa.is_empty() {
                    head = head.child(
                        div()
                            .text_size(px(12.))
                            .text_color(self.secondary())
                            .child(format!("/{}/", tok.ipa)),
                    );
                }
                if !tok.pos.is_empty() {
                    head = head.child(chip(&self.look).child(tok.pos.clone()));
                }
                if !tok.tier.is_empty() {
                    head = head.child(chip(&self.look).child(tok.tier.clone()));
                }
                pop = pop.child(head);

                if !tok.meaning.is_empty() {
                    pop = pop.child(
                        div()
                            .text_size(px(13.5))
                            .line_height(relative(1.35))
                            .text_color(self.ink())
                            .child(tok.meaning.clone()),
                    );
                }

                pop = pop.child(
                    div()
                        .flex()
                        .items_center()
                        .gap(px(6.))
                        .pt(px(2.))
                        .child(self.pill_button(
                            (id_prefix, 10_000 + sel_idx),
                            "Hear",
                            false,
                            cx,
                            move |this, _, cx| {
                                let lang = this.target_lang.clone();
                                this.play_tts_text(hear_text.clone(), 0.88, &lang, cx);
                            },
                        ))
                        .child(self.pill_button(
                            (id_prefix, 20_000 + sel_idx),
                            if in_deck { "In Deck" } else { "+ Deck" },
                            !in_deck,
                            cx,
                            move |this, _, cx| {
                                if !in_deck {
                                    this.add_token_to_deck(tok_for_add.clone(), cx);
                                }
                            },
                        )),
                );
                panel = panel.child(pop);
            }
        }

        panel
    }

    // --------------------------------------------------- chat rendering

    fn message_teacher(&self, idx: usize, msg: &TeacherMsg, max_w: f32, cx: &mut Context<Self>) -> Div {
        let mut card = island(&self.look)
            .max_w(px(max_w))
            .p(px(14.))
            .flex()
            .flex_col()
            .gap(px(7.));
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
                        .child("こ"),
                )
                .child(div().text_size(px(11.5)).text_color(self.secondary()).child("Kotoba")),
        );

        // Inline tool_events badges
        if !msg.tool_events.is_empty() {
            let mut badges = div().flex().items_center().gap(px(5.)).flex_wrap();
            for ev in &msg.tool_events {
                if ev.label.is_empty() {
                    continue;
                }
                badges = badges.child(
                    div()
                        .px(px(8.))
                        .py(px(2.))
                        .rounded_full()
                        .bg(color(self.look.accent, 0.16))
                        .text_size(px(11.))
                        .font_weight(FontWeight::MEDIUM)
                        .text_color(self.accent_text())
                        .child(ev.label.clone()),
                );
            }
            card = card.child(badges);
        }

        let reply_is_jp = mostly_japanese(&msg.reply);
        if !msg.reply.is_empty() {
            card = card.child(
                div()
                    .text_size(px(if reply_is_jp { 19.0 } else { 15.5 }))
                    .font_weight(if reply_is_jp {
                        FontWeight::SEMIBOLD
                    } else {
                        FontWeight::NORMAL
                    })
                    .line_height(relative(1.45))
                    .text_color(self.ink())
                    .child(msg.reply.clone()),
            );
        }
        if !msg.reading.is_empty() && reply_is_jp {
            card = card.child(
                div()
                    .text_size(px(13.))
                    .line_height(relative(1.4))
                    .text_color(self.secondary())
                    .child(msg.reading.clone()),
            );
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
        let can_hear = !audio.is_empty() || (reply_is_jp && !msg.reply.trim().is_empty());
        let can_practice = reply_is_jp && msg.reply.chars().count() <= 80;
        let can_lookup = !msg.reply.trim().is_empty();
        let reply = msg.reply.clone();
        let reading = msg.reading.clone();
        let romaji = msg.romaji.clone();
        let mut actions_row = div().flex().items_center().gap(px(6.)).pt(px(2.)).flex_wrap();
        if can_hear {
            let reply_for_tts = reply.clone();
            let reply_for_slow = reply.clone();
            actions_row = actions_row
                .child(
                    div()
                        .id(("kotoba-replay", idx))
                        .h(px(36.))
                        .px(px(11.))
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
                            if !audio.is_empty() {
                                if let Err(e) = this.play_b64(&audio) {
                                    this.items.push(ChatItem::Error(e));
                                }
                                cx.notify();
                            } else {
                                let lang = this.target_lang.clone();
                                this.play_tts_text(reply_for_tts.clone(), 1.0, &lang, cx);
                            }
                        }))
                        .child(icon(Icon::Speaker, px(15.), self.accent_text()))
                        .child("Hear"),
                )
                .child(
                    div()
                        .id(("kotoba-replay-slow", idx))
                        .h(px(36.))
                        .px(px(10.))
                        .rounded_full()
                        .flex()
                        .items_center()
                        .gap(px(4.))
                        .bg(control_fill(&self.look))
                        .text_size(px(12.))
                        .font_weight(FontWeight::MEDIUM)
                        .text_color(self.secondary())
                        .cursor_pointer()
                        .on_click(cx.listener(move |this, _: &gpui::ClickEvent, _window, cx| {
                            let lang = this.target_lang.clone();
                            this.play_tts_text(reply_for_slow.clone(), 0.75, &lang, cx);
                        }))
                        .child("0.75×"),
                );
        }
        if can_lookup {
            let reply_for_lookup = reply.clone();
            let active_lookup = self.lookup_source == Some(LookupSource::Chat(idx));
            actions_row = actions_row.child(
                div()
                    .id(("kotoba-lookup", idx))
                    .h(px(36.))
                    .px(px(10.))
                    .rounded_full()
                    .flex()
                    .items_center()
                    .gap(px(4.))
                    .bg(if active_lookup {
                        color(self.look.accent, 0.2)
                    } else {
                        control_fill(&self.look)
                    })
                    .text_size(px(12.))
                    .font_weight(FontWeight::MEDIUM)
                    .text_color(if active_lookup {
                        self.accent_text()
                    } else {
                        self.ink()
                    })
                    .cursor_pointer()
                    .on_click(cx.listener(move |this, _: &gpui::ClickEvent, _window, cx| {
                        this.lookup_words(LookupSource::Chat(idx), reply_for_lookup.clone(), cx);
                    }))
                    .child("Lookup Words"),
            );
        }
        if can_practice {
            actions_row = actions_row.child(
                div()
                    .id(("kotoba-practice", idx))
                    .h(px(36.))
                    .px(px(11.))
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
        if can_hear || can_practice || can_lookup {
            card = card.child(actions_row);
        }
        if self.lookup_source == Some(LookupSource::Chat(idx)) {
            card = card.child(self.render_word_lookup_panel("chat-tok", cx));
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

    fn sound_check(&self, idx: usize, text: String, report: &PronResult, max_w: f32, cx: &mut Context<Self>) -> Div {
        let score = report.score.unwrap_or(0);
        let (score_color, _) = self.score_band(score);
        let mut card = island(&self.look).max_w(px(max_w)).p(px(11.)).flex().flex_col().gap(px(6.));
        card = card.child(
            div()
                .flex()
                .items_center()
                .gap(px(8.))
                .child(icon(Icon::Speaker, px(14.), self.accent_text()))
                .child(
                    div()
                        .text_size(px(12.))
                        .font_weight(FontWeight::SEMIBOLD)
                        .text_color(self.secondary())
                        .child("SOUND CHECK"),
                )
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
                                    .child(if issue.kana.is_empty() {
                                        display_issue_kind(&issue.kind)
                                    } else {
                                        issue.kana.clone()
                                    }),
                            )
                            .child(
                                div()
                                    .text_size(px(10.5))
                                    .font_weight(FontWeight::BOLD)
                                    .text_color(if issue.severity == "high" {
                                        self.error_color()
                                    } else {
                                        self.warn_color()
                                    })
                                    .child(display_issue_kind(&issue.kind)),
                            ),
                    )
                    .child(
                        div()
                            .text_size(px(12.5))
                            .line_height(relative(1.35))
                            .text_color(self.secondary())
                            .child(issue.hint.clone()),
                    ),
            );
        }
        let report_clone = report.clone();
        card.child(
            div()
                .id(("kotoba-open-drill", idx))
                .h(px(36.))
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
                .child("Open in Practice"),
        )
    }

    fn message_voice(&self, idx: usize, text: &str, report: &Option<PronResult>, max_w: f32, cx: &mut Context<Self>) -> Div {
        let mut col = div()
            .flex()
            .flex_col()
            .items_end()
            .gap(px(6.))
            .max_w(px(max_w))
            .child(self.user_bubble(text, max_w));
        if let Some(report) = report {
            if !report.issues.is_empty() {
                col = col.child(self.sound_check(idx, text.to_owned(), report, max_w, cx));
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
                .child(
                    div()
                        .text_size(px(13.))
                        .line_height(relative(1.35))
                        .text_color(self.error_color())
                        .child(text.to_owned()),
                ),
        )
    }

    fn pending_bubble(&self, label: &str) -> Div {
        let card = island(&self.look)
            .px(px(14.))
            .py(px(11.))
            .flex()
            .items_center()
            .gap(px(8.))
            .child(
                div()
                    .size(px(18.))
                    .rounded_full()
                    .border(px(2.))
                    .border_color(color(self.look.accent, 0.5)),
            )
            .child(div().text_size(px(13.5)).text_color(self.secondary()).child(label.to_owned()));
        div().w_full().flex().justify_start().child(card)
    }

    fn render_daily_session_card(&self, max_w: f32, cx: &mut Context<Self>) -> Option<Div> {
        let plan = self.daily_plan.as_ref()?;
        let mins = if plan.estimated_minutes > 0 {
            plan.estimated_minutes
        } else {
            10
        };
        let streak_badge = format!(
            "🔥 {} day streak · {}m today",
            plan.streak.streak_days, plan.streak.today_minutes
        );
        let due_count = plan.due_vocab_count;
        let weak_spot = plan.top_weak_spot.clone();
        let suggested_scenario = plan.suggested_scenario.clone();

        let mut card = island(&self.look)
            .w_full()
            .max_w(px(max_w))
            .p(px(14.))
            .flex()
            .flex_col()
            .gap(px(9.))
            .child(
                div()
                    .flex()
                    .items_center()
                    .justify_between()
                    .gap(px(8.))
                    .flex_wrap()
                    .child(
                        div()
                            .text_size(px(11.5))
                            .font_weight(FontWeight::BOLD)
                            .text_color(self.accent_text())
                            .child(format!("TODAY'S {mins}-MIN SESSION")),
                    )
                    .child(
                        chip(&self.look)
                            .bg(color(self.look.accent, 0.16))
                            .text_color(self.accent_text())
                            .child(streak_badge),
                    ),
            );

        let mut meta_row = div()
            .flex()
            .items_center()
            .gap(px(6.))
            .flex_wrap()
            .child(self.stat_chip(format!("{due_count} due FSRS reviews")));
        if let Some(ws) = &weak_spot {
            meta_row = meta_row.child(
                chip(&self.look)
                    .bg(self.warn_color().opacity(0.16))
                    .text_color(self.warn_color())
                    .child(format!("Weak spot: {}", ws.pattern.replace('_', " "))),
            );
        }
        if let Some(gm) = &plan.suggested_grammar {
            if !gm.title.is_empty() {
                meta_row = meta_row.child(self.stat_chip(format!("Grammar: {}", gm.title)));
            }
        }
        card = card.child(meta_row);

        let ws_for_btn = weak_spot.clone();
        let sc_for_btn = suggested_scenario.clone();
        let roleplay_label = suggested_scenario
            .as_ref()
            .map(|s| {
                if !s.en.is_empty() {
                    format!("Quick Roleplay: {}", s.en)
                } else {
                    "Quick Roleplay".to_owned()
                }
            })
            .unwrap_or_else(|| "Quick Roleplay".to_owned());

        card = card.child(
            div()
                .flex()
                .items_center()
                .gap(px(6.))
                .flex_wrap()
                .child(self.pill_button(
                    "kotoba-daily-review",
                    if due_count > 0 {
                        format!("Review Due ({due_count})")
                    } else {
                        "Review Due".to_owned()
                    },
                    due_count > 0,
                    cx,
                    |this, window, cx| {
                        this.open_vocab(window, cx);
                        this.start_vocab_review_from_server(cx);
                    },
                ))
                .child(self.pill_button(
                    "kotoba-daily-drill",
                    "Drill Weak Spot",
                    false,
                    cx,
                    move |this, window, cx| {
                        if let Some(ws) = &ws_for_btn {
                            this.pron.focus_hint = if !ws.note.is_empty() {
                                ws.note.clone()
                            } else {
                                ws.pattern.replace('_', " ")
                            };
                            if !ws.last_example.is_empty() {
                                this.pron.set_target(
                                    ws.last_example.clone(),
                                    String::new(),
                                    String::new(),
                                );
                            }
                        }
                        this.open_practice(PracticeSubMode::Pronunciation, window, cx);
                        this.start_hvpt_quiz(cx);
                    },
                ))
                .child(self.pill_button(
                    "kotoba-daily-roleplay",
                    roleplay_label,
                    false,
                    cx,
                    move |this, window, cx| {
                        if let Some(sc) = sc_for_btn.clone() {
                            this.choose_scenario(sc, window, cx);
                        } else {
                            this.overlay = Some(Overlay::Scenarios);
                            window.focus(&this.focus_handle, cx);
                            cx.notify();
                        }
                    },
                )),
        );

        Some(card)
    }

    fn render_chat_empty_welcome(&self, max_w: f32, cx: &mut Context<Self>) -> Div {
        let mut col = div().w_full().flex().flex_col().items_center().gap(px(12.)).pt(px(8.));
        if let Some(session_card) = self.render_daily_session_card(max_w, cx) {
            col = col.child(session_card);
        }
        col = col.child(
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
                        .child("こ"),
                )
                .child(div().text_size(px(24.)).font_weight(FontWeight::SEMIBOLD).child("Kotoba"))
                .child(
                    div()
                        .text_size(px(14.))
                        .text_color(self.secondary())
                        .text_align(gpui::TextAlign::Center)
                        .child("Your local Japanese tutor. Chat, practice pronunciation & reading, translate live, and review SRS vocab."),
                ),
        );
        let row = div()
            .flex()
            .items_center()
            .justify_center()
            .gap(px(6.))
            .flex_wrap()
            .child(self.pill_button("kotoba-welcome-roleplay", "Pick a roleplay", true, cx, |this, window, cx| {
                if this.recording.is_some() {
                    return;
                }
                this.overlay = Some(Overlay::Scenarios);
                window.focus(&this.focus_handle, cx);
                cx.notify();
            }))
            .child(self.pill_button("kotoba-welcome-free", "Free chat", false, cx, |this, window, cx| {
                this.start_free_chat(window, cx);
            }))
            .child(self.pill_button("kotoba-welcome-practice", "Practice", false, cx, |this, window, cx| {
                this.open_practice(PracticeSubMode::Pronunciation, window, cx);
            }));
        col = col.child(row);
        let mut prompts = div().w_full().flex().flex_col().gap(px(6.));
        for (i, p) in WELCOME_PROMPTS.iter().enumerate() {
            let prompt = *p;
            prompts = prompts.child(
                div()
                    .id(("kotoba-welcome-prompt", i))
                    .w_full()
                    .min_h(px(44.))
                    .px(px(13.))
                    .py(px(10.))
                    .rounded(px(13.))
                    .bg(color(self.look.palette.foreground, 0.06))
                    .flex()
                    .items_center()
                    .text_size(px(13.5))
                    .line_height(relative(1.35))
                    .text_color(self.ink())
                    .cursor_pointer()
                    .on_click(cx.listener(move |this, _: &gpui::ClickEvent, _window, cx| {
                        this.send_text(prompt.to_owned(), cx);
                    }))
                    .child(prompt),
            );
        }
        col.child(div().w_full().max_w(px(max_w)).flex().flex_col().gap(px(6.)).child(prompts))
    }

    fn render_chat(&self, top_y: f32, content_w: f32, content_h: f32, cx: &mut Context<Self>) -> Stateful<Div> {
        let max_w = (content_w * 0.86).clamp(220.0, 560.0);
        let has_messages = self
            .items
            .iter()
            .any(|it| matches!(it, ChatItem::User(_) | ChatItem::UserVoice { .. }));

        let mut toolbar = div()
            .w_full()
            .flex()
            .items_center()
            .justify_between()
            .gap(px(6.))
            .flex_wrap()
            .px(px(4.))
            .pt(px(2.))
            .pb(px(4.))
            .child(
                div()
                    .flex()
                    .items_center()
                    .gap(px(4.))
                    .child(self.pill_button(
                        "kotoba-mode-coach",
                        "Coach",
                        self.feedback_mode != "flow",
                        cx,
                        |this, _, cx| {
                            this.feedback_mode = "coach".to_owned();
                            cx.notify();
                        },
                    ))
                    .child(self.pill_button(
                        "kotoba-mode-flow",
                        "Flow",
                        self.feedback_mode == "flow",
                        cx,
                        |this, _, cx| {
                            this.feedback_mode = "flow".to_owned();
                            cx.notify();
                        },
                    ))
                    .child(self.pill_button(
                        "kotoba-chat-autoplay",
                        if self.settings.autoplay { "Auto-play" } else { "Muted" },
                        self.settings.autoplay,
                        cx,
                        |this, _, cx| {
                            this.settings.autoplay = !this.settings.autoplay;
                            let _ = save_settings(&this.settings);
                            cx.notify();
                        },
                    ))
                    .child(self.pill_button(
                        "kotoba-chat-handsfree",
                        if self.hands_free_mic { "Auto-send" } else { "Manual mic" },
                        self.hands_free_mic,
                        cx,
                        |this, _, cx| {
                            this.hands_free_mic = !this.hands_free_mic;
                            cx.notify();
                        },
                    )),
            );

        if has_messages {
            toolbar = toolbar.child(self.pill_button(
                "kotoba-chat-debrief",
                if self.debrief_pending { "Debriefing…" } else { "Debrief" },
                self.feedback_mode == "flow",
                cx,
                |this, _, cx| this.request_session_debrief(cx),
            ));
        }

        let body: AnyElement = if self.items.is_empty() && self.pending.is_none() {
            div()
                .w_full()
                .flex()
                .flex_col()
                .justify_center()
                .py(px(6.))
                .px(px(6.))
                .child(toolbar)
                .child(self.render_chat_empty_welcome(max_w, cx))
                .into_any_element()
        } else {
            let mut list = div().w_full().flex().flex_col().gap(px(10.)).py(px(4.)).child(toolbar);
            for (idx, item) in self.items.iter().enumerate() {
                let el: AnyElement = match item {
                    ChatItem::User(text) => div()
                        .w_full()
                        .flex()
                        .justify_end()
                        .child(self.user_bubble(text, max_w))
                        .into_any_element(),
                    ChatItem::UserVoice { text, report } => {
                        self.message_voice(idx, text, report, max_w, cx).into_any_element()
                    }
                    ChatItem::Teacher(msg) => self.message_teacher(idx, msg, max_w, cx).into_any_element(),
                    ChatItem::Error(text) => self.message_error(text).into_any_element(),
                };
                list = list.child(el);
            }
            if let Some(label) = self.pending {
                list = list.child(self.pending_bubble(label));
            }
            div().w_full().px(px(4.)).child(list).into_any_element()
        };

        div()
            .id("kotoba-chat-scroll")
            .absolute()
            .left(px(self.col_x() + INSET))
            .right(px(self.col_x() + INSET))
            .top(px(top_y))
            .h(px(content_h))
            .overflow_y_scroll()
            .on_scroll({
                let weak = cx.weak_entity();
                move |event: &ScrollEvent, _window, cx| {
                    let up = match event.delta {
                        gpui::ScrollDelta::Pixels(p) => p.y < px(0.0),
                        gpui::ScrollDelta::Lines(l) => l.y < 0.0,
                    };
                    if up {
                        if let Some(this) = weak.upgrade() {
                            let _ = this.update(cx, |this, cx| {
                                this.auto_scroll = false;
                                cx.notify();
                            });
                        }
                    }
                }
            })
            .track_scroll(&self.scroll)
            .child(body)
    }

    fn composer(&self, cx: &mut Context<Self>) -> Div {
        let recording = self.recording.is_some();
        let can_send = !self.input.read(cx).text().trim().is_empty() && self.pending.is_none() && !recording;
        let send_bg = if can_send {
            self.accent()
        } else {
            control_fill(&self.look)
        };
        let send_fg = if can_send {
            self.on_accent()
        } else {
            self.secondary()
        };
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
        let mic_bg = if recording {
            self.danger()
        } else {
            control_fill(&self.look)
        };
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
            .child(self.icon_button(
                "kotoba-mic",
                Icon::Mic,
                48.0,
                22.0,
                mic_bg,
                mic_fg,
                cx,
                |this, _window, cx| this.toggle_recording(RecordTarget::Chat, cx),
            ))
            .child(self.icon_button(
                "kotoba-send",
                Icon::Send,
                48.0,
                21.0,
                send_bg,
                send_fg,
                cx,
                |this, window, cx| this.submit_composer(window, cx),
            ))
    }

    fn pending_voice_banner(&self, cx: &mut Context<Self>) -> Div {
        div()
            .absolute()
            .left(px(0.))
            .right(px(0.))
            .bottom(px(GESTURE_INSET + INSET + COMPOSER_H + 8.0))
            .flex()
            .justify_center()
            .child(
                glass_group(&self.look)
                    .px(px(10.))
                    .py(px(6.))
                    .flex()
                    .items_center()
                    .gap(px(8.))
                    .child(
                        div()
                            .text_size(px(12.5))
                            .font_weight(FontWeight::MEDIUM)
                            .text_color(self.ink())
                            .child("Voice clip ready"),
                    )
                    .child(self.pill_button(
                        "kotoba-voice-send-now",
                        "Send",
                        true,
                        cx,
                        |this, _, cx| this.send_pending_voice(cx),
                    ))
                    .child(self.pill_button(
                        "kotoba-voice-discard",
                        "Discard",
                        false,
                        cx,
                        |this, _, cx| {
                            this.pending_voice_b64 = None;
                            cx.notify();
                        },
                    )),
            )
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
}

impl Render for Kotoba {
    fn render(&mut self, window: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        let viewport = window.viewport_size();
        let vw = f32::from(viewport.width);
        let vh = f32::from(viewport.height);
        self.viewport = (vw, vh);

        let top_of_content = self.status_top + INSET + GROUP_HEIGHT + ISLAND_GAP + 52.0 + ISLAND_GAP;
        let content_w = (vw.min(720.0) - 2.0 * INSET).max(120.0);
        let content_h_chat = (vh - top_of_content - (GESTURE_INSET + INSET + COMPOSER_H + ISLAND_GAP)).max(120.0);
        let content_h_full = (vh - top_of_content - (GESTURE_INSET + INSET + 8.0)).max(160.0);

        let content: AnyElement = match self.tab {
            TabMode::Chat => self
                .render_chat(top_of_content, content_w, content_h_chat, cx)
                .into_any_element(),
            TabMode::Practice => self
                .render_practice(top_of_content, content_w, content_h_full, cx)
                .into_any_element(),
            TabMode::Vocab => self
                .render_vocab(top_of_content, content_w, content_h_full, cx)
                .into_any_element(),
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
            .child(self.mode_strip(cx));

        if self.tab == TabMode::Chat {
            root = root.child(self.composer(cx));
            if self.recording.is_some() && self.record_target == Some(RecordTarget::Chat) {
                root = root.child(self.listening_banner());
            } else if self.pending_voice_b64.is_some() {
                root = root.child(self.pending_voice_banner(cx));
            }
        }
        if let Some(sheet) = self.scenario_sheet(vw, vh, cx) {
            root = root.child(sheet);
        }
        if let Some(sheet) = self.sessions_sheet(vw, vh, cx) {
            root = root.child(sheet);
        }
        if let Some(sheet) = self.progress_sheet(vw, vh, cx) {
            root = root.child(sheet);
        }
        if let Some(sheet) = self.settings_sheet(vw, vh, cx) {
            root = root.child(sheet);
        }
        if let Some(sheet) = self.onboarding_sheet(vw, vh, cx) {
            root = root.child(sheet);
        }
        root
    }
}

fn window_options(cx: &App, fullscreen: bool) -> WindowOptions {
    let bounds = gpui::Bounds::centered(None, size(px(540.), px(1100.)), cx);
    WindowOptions {
        window_bounds: Some(if fullscreen {
            WindowBounds::Fullscreen(bounds)
        } else {
            WindowBounds::Windowed(bounds)
        }),
        window_background: WindowBackgroundAppearance::Transparent,
        titlebar: Some(gpui::TitlebarOptions {
            title: Some("Kotoba".into()),
            ..Default::default()
        }),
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
            cx.bind_keys([
                KeyBinding::new("back", Back, None),
                KeyBinding::new("escape", Back, None),
            ]);
            denial_look_gpui::input::bind_keys(cx);
            let opened = cx.open_window(window_options(cx, fullscreen), |window, cx| {
                cx.new(|cx| Kotoba::new(window, cx))
            });
            opened.detach();
            cx.on_window_closed(|cx, _| cx.quit()).detach();
            cx.activate(true);
        });
}
