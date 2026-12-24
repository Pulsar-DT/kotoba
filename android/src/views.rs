//! Modular Dioxus mobile views and modal sheets for Kotoba.

use dioxus::prelude::*;
use kotoba_client::content::{JLPT_LEVELS, LLM_PRESET_ORDER, TTS_BACKEND_ORDER, WELCOME_PROMPTS};
use kotoba_client::helpers::{display_issue_kind, mostly_japanese};
use kotoba_client::models::{
    ChatItem, GrammarMilestone, OnboardingRequest, PitchCompareResponse, PracticeSubMode, PronMora,
    PronResult, Scenario, TabMode, TokenSpan, save_settings,
};

use crate::state::{AppState, Modal, ProgressSubTab, RecordingTarget, VocabSubTab};

#[component]
pub fn TopBar(mut state: AppState) -> Element {
    let level = state.settings.read().level.clone();

    rsx! {
        header { class: "top-bar",
            div { class: "top-bar-left",
                span { class: "brand-title", "ことば" }
                button {
                    class: "icon-btn",
                    onclick: move |_| {
                        state.refresh_sessions(false);
                        state.modal.set(Some(Modal::Sessions));
                    },
                    "Sessions"
                }
                button {
                    class: "icon-btn",
                    onclick: move |_| {
                        state.refresh_progress();
                        state.refresh_grammar_milestones();
                        state.refresh_pair_notes();
                        state.modal.set(Some(Modal::Progress));
                    },
                    "Progress"
                }
                button {
                    class: "icon-btn",
                    onclick: move |_| {
                        state.refresh_auth_status();
                        state.refresh_dictionaries();
                        state.refresh_llm_config();
                        state.refresh_packs();
                        state.refresh_tts_config();
                        state.modal.set(Some(Modal::Settings));
                    },
                    "Settings"
                }
            }
            div { class: "top-bar-right",
                button {
                    class: "level-pill",
                    title: "Tap to cycle JLPT level",
                    onclick: move |_| state.cycle_level(),
                    "{level}"
                }
            }
        }
    }
}

#[component]
pub fn BottomNav(mut state: AppState) -> Element {
    let active = *state.tab.read();
    let due_count = state.vocab.read().counts.due;

    rsx! {
        nav { class: "bottom-nav",
            button {
                class: if active == TabMode::Chat { "nav-tab active" } else { "nav-tab" },
                onclick: move |_| state.tab.set(TabMode::Chat),
                "Chat"
            }
            button {
                class: if active == TabMode::Practice { "nav-tab active" } else { "nav-tab" },
                onclick: move |_| {
                    state.tab.set(TabMode::Practice);
                    state.refresh_weak_phonemes();
                },
                "Practice"
            }
            button {
                class: if active == TabMode::Vocab { "nav-tab active" } else { "nav-tab" },
                onclick: move |_| {
                    state.tab.set(TabMode::Vocab);
                    state.refresh_vocab();
                },
                span { "Vocab" }
                if due_count > 0 {
                    span { class: "badge-count", "{due_count}" }
                }
            }
        }
    }
}

#[component]
pub fn RubyText(text: String, reading: String, class_name: Option<String>) -> Element {
    let cls = class_name.unwrap_or_default();
    let show_ruby = !reading.trim().is_empty()
        && reading.trim() != text.trim()
        && mostly_japanese(&text);

    if show_ruby {
        // Long sentences wrap awkwardly inside a single HTML <ruby> element in WebView;
        // render a clean stacked furigana reading line above sentences and keep inline
        // <ruby> for compact words/vocab cards.
        if text.chars().count() > 8 {
            rsx! {
                div { class: "jp-ruby-block",
                    div { class: "jp-reading", "{reading}" }
                    div { class: "{cls}", "{text}" }
                }
            }
        } else {
            rsx! {
                span { class: "{cls}",
                    ruby { class: "jp-ruby",
                        "{text}"
                        rt { "{reading}" }
                    }
                }
            }
        }
    } else {
        rsx! {
            span { class: "{cls}", "{text}" }
        }
    }
}

fn score_badge_class(score: i64) -> &'static str {
    if score >= 80 {
        "score-badge score-good"
    } else if score >= 60 {
        "score-badge score-mid"
    } else {
        "score-badge score-low"
    }
}

fn mora_chip_class(m: &PronMora) -> &'static str {
    let s = m.score.unwrap_or(m.kana_score);
    if s >= 80 && m.issue.is_none() {
        "mora-chip good"
    } else if s >= 60 {
        "mora-chip mid"
    } else {
        "mora-chip low"
    }
}

#[component]
fn TokenLookupStrip(
    mut state: AppState,
    ctx_key: String,
    tokens: Vec<TokenSpan>,
    context_sentence: String,
    context_source: String,
) -> Element {
    let selected = state.selected_token.read().clone();
    let active_tok = selected.and_then(|(k, t)| if k == ctx_key { Some(t) } else { None });
    let visible_tokens: Vec<TokenSpan> = tokens
        .into_iter()
        .filter(|t| !t.is_punct && !t.surface.trim().is_empty())
        .collect();

    if visible_tokens.is_empty() {
        return rsx! {};
    }

    rsx! {
        div { class: "token-strip",
            for (ti, tok) in visible_tokens.iter().enumerate() {
                {
                    let status_cls = if tok.known {
                        "token-pill known"
                    } else if tok.in_deck {
                        "token-pill in-deck"
                    } else {
                        "token-pill new"
                    };
                    let is_selected = active_tok
                        .as_ref()
                        .map(|a| a.surface == tok.surface && a.reading == tok.reading)
                        .unwrap_or(false);
                    let cls = if is_selected {
                        format!("{status_cls} selected")
                    } else {
                        status_cls.to_owned()
                    };
                    let tok_click = tok.clone();
                    let key_click = ctx_key.clone();
                    rsx! {
                        button {
                            key: "tok-{ctx_key}-{ti}-{tok.surface}",
                            class: "{cls}",
                            onclick: move |_| {
                                state.selected_token.set(Some((key_click.clone(), tok_click.clone())));
                            },
                            "{tok.surface}"
                        }
                    }
                }
            }
        }

        if let Some(tok) = active_tok {
            {
                let hear_text = tok.surface.clone();
                let tok_add = tok.clone();
                let ctx_sent = context_sentence.clone();
                let ctx_src = context_source.clone();
                let status_label = if tok.known {
                    "Known"
                } else if tok.in_deck {
                    "In Deck"
                } else {
                    "New"
                };
                rsx! {
                    div { class: "token-lookup-card",
                        div { class: "row space-between",
                            div { class: "row-wrap",
                                strong { class: "jp-large", "{tok.surface}" }
                                if !tok.reading.is_empty() && tok.reading != tok.surface {
                                    span { class: "muted", "({tok.reading})" }
                                }
                                if !tok.ipa.is_empty() {
                                    span { class: "muted", "/{tok.ipa}/" }
                                }
                            }
                            button {
                                class: "btn btn-sm",
                                onclick: move |_| state.selected_token.set(None),
                                "×"
                            }
                        }
                        div { class: "row-wrap",
                            span { class: "tool-badge", "{status_label}" }
                            if !tok.pos.is_empty() {
                                span { class: "rank-badge", "{tok.pos}" }
                            }
                            if !tok.tier.is_empty() {
                                span { class: "rank-badge", "{tok.tier}" }
                            }
                        }
                        if !tok.meaning.is_empty() {
                            div { "{tok.meaning}" }
                        }
                        div { class: "row",
                            button {
                                class: "btn btn-sm",
                                onclick: move |_| state.play_tts(hear_text.clone(), None, 0.90),
                                "Hear"
                            }
                            button {
                                class: if tok.in_deck { "btn btn-sm btn-good" } else { "btn btn-sm btn-primary" },
                                disabled: tok.in_deck,
                                onclick: move |_| state.add_token_to_deck(
                                    tok_add.clone(),
                                    ctx_sent.clone(),
                                    ctx_src.clone(),
                                ),
                                if tok.in_deck { "In Deck" } else { "+ Deck" }
                            }
                        }
                    }
                }
            }
        }
    }
}

// ---------------------------------------------------------------------------
// Chat View
// ---------------------------------------------------------------------------

#[component]
pub fn ChatView(mut state: AppState) -> Element {
    let items = state.chat_items.read().clone();
    let scenario = state.active_scenario.read().clone();
    let pending = *state.chat_pending.read();
    let debrief_pending = *state.debrief_pending.read();
    let feedback_mode = state.feedback_mode.read().clone();
    let autoplay = state.settings.read().autoplay;
    let daily_plan = state.daily_plan.read().clone();
    let live_due = state.vocab.read().counts.due;
    let chat_tokens = state.chat_tokens.read().clone();
    let chat_tokens_loading = *state.chat_tokens_loading.read();
    let has_user_msgs = items
        .iter()
        .any(|it| matches!(it, ChatItem::User(_) | ChatItem::UserVoice { .. }));
    let recording = *state.recording_target.read() == Some(RecordingTarget::Chat);
    let input_val = state.chat_input.read().clone();

    let banner_label = match &scenario {
        Some(s) => format!(
            "{} — {}",
            if s.title_ja.is_empty() { &s.en } else { &s.title_ja },
            s.role_hint()
        ),
        None => "Free chat".to_owned(),
    };

    rsx! {
        div { class: "main-content",
            if let Some(plan) = daily_plan {
                {
                    let due_display = (plan.due_vocab_count.max(0) as usize).max(live_due);
                    let weak_spot = plan.top_weak_spot.clone();
                    let weak_for_btn = weak_spot.clone();
                    let suggested_sc = plan.suggested_scenario.clone();
                    let est_mins = if plan.estimated_minutes > 0 {
                        plan.estimated_minutes
                    } else {
                        10
                    };
                    rsx! {
                        div { class: "card daily-plan-card",
                            div { class: "row space-between",
                                div { class: "section-title", "Today's {est_mins}-Min Session" }
                                span { class: "streak-badge",
                                    "{plan.streak.streak_days}-day streak · {plan.streak.today_minutes}m today"
                                }
                            }
                            div { class: "row-wrap",
                                span { class: "tool-badge", "{due_display} due vocab" }
                                if let Some(ws) = &weak_spot {
                                    span { class: "rank-badge", "Weak spot: {ws.pattern}" }
                                }
                            }
                            div { class: "daily-actions",
                                button {
                                    class: "btn btn-sm btn-primary",
                                    onclick: move |_| {
                                        state.tab.set(TabMode::Vocab);
                                        state.vocab_sub.set(VocabSubTab::Deck);
                                        state.start_vocab_review();
                                    },
                                    "Review Due"
                                }
                                button {
                                    class: "btn btn-sm",
                                    onclick: move |_| {
                                        if let Some(ws) = &weak_for_btn {
                                            if ws.category == "pronunciation" && !ws.last_example.is_empty() {
                                                let mut p = state.pron.write();
                                                p.set_target(ws.last_example.clone(), String::new(), String::new());
                                                p.focus_hint = ws.pattern.clone();
                                                state.tab.set(TabMode::Practice);
                                                state.practice_sub.set(PracticeSubMode::Pronunciation);
                                            } else {
                                                state.send_chat(format!(
                                                    "Let's do a quick targeted drill on my weak spot: {}",
                                                    ws.pattern
                                                ));
                                            }
                                        } else {
                                            state.tab.set(TabMode::Practice);
                                            state.practice_sub.set(PracticeSubMode::Pronunciation);
                                        }
                                    },
                                    "Drill Weak Spot"
                                }
                                button {
                                    class: "btn btn-sm",
                                    onclick: move |_| {
                                        if let Some(sc) = &suggested_sc {
                                            let title = if sc.title_ja.is_empty() {
                                                sc.en.clone()
                                            } else {
                                                sc.title_ja.clone()
                                            };
                                            state.create_session(title, Some(sc.clone()));
                                        } else {
                                            state.refresh_scenarios();
                                            state.modal.set(Some(Modal::Scenarios));
                                        }
                                    },
                                    "Quick Roleplay"
                                }
                            }
                        }
                    }
                }
            }

            div { class: "chat-banner",
                div { class: "flex-1",
                    div { class: "section-title", "Active Mode" }
                    div { "{banner_label}" }
                }
                button {
                    class: "btn btn-sm",
                    onclick: move |_| {
                        state.refresh_scenarios();
                        state.modal.set(Some(Modal::Scenarios));
                    },
                    "Scenarios"
                }
                button {
                    class: "btn btn-sm",
                    onclick: move |_| state.create_session("Free chat".to_owned(), None),
                    "New"
                }
            }

            div { class: "row-wrap space-between",
                div { class: "feedback-toggle",
                    button {
                        class: if feedback_mode != "flow" { "filter-pill active" } else { "filter-pill" },
                        onclick: move |_| state.feedback_mode.set("coach".to_owned()),
                        "Coach"
                    }
                    button {
                        class: if feedback_mode == "flow" { "filter-pill active" } else { "filter-pill" },
                        onclick: move |_| state.feedback_mode.set("flow".to_owned()),
                        "Flow"
                    }
                    button {
                        class: if autoplay { "filter-pill active" } else { "filter-pill" },
                        onclick: move |_| state.toggle_autoplay(),
                        if autoplay { "Auto-play: On" } else { "Auto-play: Off" }
                    }
                }
                if has_user_msgs {
                    button {
                        class: if feedback_mode == "flow" { "btn btn-sm btn-primary" } else { "btn btn-sm" },
                        disabled: pending || debrief_pending,
                        onclick: move |_| state.request_session_debrief(),
                        if debrief_pending { "Debriefing..." } else { "Debrief" }
                    }
                }
            }

            if items.len() <= 1 {
                div { class: "welcome-chips",
                    div { class: "section-title", "Try asking" }
                    for prompt in WELCOME_PROMPTS {
                        button {
                            class: "welcome-chip",
                            onclick: move |_| state.send_chat(prompt.to_owned()),
                            "{prompt}"
                        }
                    }
                }
            }

            div { class: "chat-list",
                for (idx, item) in items.iter().enumerate() {
                    match item {
                        ChatItem::User(text) => rsx! {
                            div { key: "msg-{idx}", class: "msg-user", "{text}" }
                        },
                        ChatItem::UserVoice { text, report } => {
                            let score = report.as_ref().and_then(|r| r.score);
                            rsx! {
                                div { key: "msg-{idx}", class: "msg-user",
                                    div { "{text}" }
                                    if let Some(sc) = score {
                                        div { class: "row", style: "margin-top: 6px;",
                                            span { class: "badge-count", "Pron {sc}" }
                                        }
                                    }
                                }
                            }
                        }
                        ChatItem::Teacher(msg) => {
                            let reply = msg.reply.clone();
                            let reading = msg.reading.clone();
                            let reply_for_tts = msg.reply.clone();
                            let reply_for_slow = msg.reply.clone();
                            let reply_for_words = msg.reply.clone();
                            let audio_b64 = msg.audio_wav_b64.clone();
                            let msg_tokens = chat_tokens.get(&idx).cloned();
                            let words_open = msg_tokens.is_some();
                            let words_loading = chat_tokens_loading == Some(idx);
                            rsx! {
                                div { key: "msg-{idx}", class: "msg-teacher",
                                    if !msg.tool_events.is_empty() {
                                        div { class: "tool-badges",
                                            for (ti, ev) in msg.tool_events.iter().enumerate() {
                                                span { key: "ev-{ti}", class: "tool-badge",
                                                    if ev.label.is_empty() { "{ev.tool}" } else { "{ev.label}" }
                                                }
                                            }
                                        }
                                    }
                                    RubyText {
                                        text: reply,
                                        reading: reading,
                                        class_name: Some("jp-large".to_owned()),
                                    }
                                    if !msg.translation.is_empty() {
                                        div { class: "muted", "{msg.translation}" }
                                    }
                                    for (ci, c) in msg.corrections.iter().enumerate() {
                                        div { key: "cor-{ci}", class: "correction-box",
                                            div {
                                                strong { "Better: " }
                                                "{c.better}"
                                            }
                                            if !c.you_said.is_empty() {
                                                div { class: "muted", "You said: {c.you_said}" }
                                            }
                                            if !c.why.is_empty() {
                                                div { class: "muted", "{c.why}" }
                                            }
                                        }
                                    }
                                    if !msg.tip.is_empty() {
                                        div { class: "tip-box", "{msg.tip}" }
                                    }
                                    div { class: "row-wrap",
                                        button {
                                            class: "btn btn-sm",
                                            onclick: move |_| {
                                                if !audio_b64.is_empty() {
                                                    state.play_b64(&audio_b64);
                                                } else {
                                                    state.play_tts(reply_for_tts.clone(), None, 0.92);
                                                }
                                            },
                                            "Hear"
                                        }
                                        button {
                                            class: "btn btn-sm",
                                            onclick: move |_| {
                                                state.play_tts(reply_for_slow.clone(), None, 0.75);
                                            },
                                            "0.75× Slow"
                                        }
                                        button {
                                            class: if words_open { "btn btn-sm btn-primary" } else { "btn btn-sm" },
                                            disabled: words_loading,
                                            onclick: move |_| {
                                                state.tokenize_chat_message(idx, reply_for_words.clone());
                                            },
                                            if words_loading { "Words..." } else { "Words" }
                                        }
                                    }
                                    if let Some(tokens) = msg_tokens {
                                        TokenLookupStrip {
                                            state,
                                            ctx_key: format!("chat-{idx}"),
                                            tokens,
                                            context_sentence: msg.reply.clone(),
                                            context_source: "chat".to_owned(),
                                        }
                                    }
                                }
                            }
                        }
                        ChatItem::Error(err) => rsx! {
                            div { key: "msg-{idx}", class: "error-banner", "{err}" }
                        },
                    }
                }

                if pending {
                    div { class: "muted", "Thinking..." }
                }
            }
        }

        div { class: "composer-bar",
            button {
                class: if recording { "btn btn-recording" } else { "btn" },
                disabled: pending,
                onclick: move |_| state.toggle_record(RecordingTarget::Chat),
                if recording { "Stop" } else { "Mic" }
            }
            input {
                class: "input flex-1",
                placeholder: "Type Japanese or English...",
                value: "{input_val}",
                oninput: move |e| state.chat_input.set(e.value()),
                onkeydown: move |e| {
                    if e.key() == Key::Enter {
                        let txt = state.chat_input.read().clone();
                        state.send_chat(txt);
                    }
                },
            }
            button {
                class: "btn btn-primary",
                disabled: pending || input_val.trim().is_empty(),
                onclick: move |_| {
                    let txt = state.chat_input.read().clone();
                    state.send_chat(txt);
                },
                "Send"
            }
        }
    }
}

// ---------------------------------------------------------------------------
// Practice View (Pronunciation | Reading | Translator)
// ---------------------------------------------------------------------------

#[component]
pub fn PracticeView(mut state: AppState) -> Element {
    let sub = *state.practice_sub.read();

    rsx! {
        div { class: "main-content",
            div { class: "sub-tabs",
                button {
                    class: if sub == PracticeSubMode::Pronunciation { "sub-tab active" } else { "sub-tab" },
                    onclick: move |_| state.practice_sub.set(PracticeSubMode::Pronunciation),
                    "Pronunciation"
                }
                button {
                    class: if sub == PracticeSubMode::Reading { "sub-tab active" } else { "sub-tab" },
                    onclick: move |_| {
                        state.practice_sub.set(PracticeSubMode::Reading);
                        state.refresh_library();
                    },
                    "Reading"
                }
                button {
                    class: if sub == PracticeSubMode::Translator { "sub-tab active" } else { "sub-tab" },
                    onclick: move |_| state.practice_sub.set(PracticeSubMode::Translator),
                    "Translator"
                }
            }

            match sub {
                PracticeSubMode::Pronunciation => rsx! { PronunciationView { state } },
                PracticeSubMode::Reading => rsx! { ReadingView { state } },
                PracticeSubMode::Translator => rsx! { TranslatorView { state } },
            }
        }
    }
}

#[component]
fn PronunciationView(mut state: AppState) -> Element {
    let pron = state.pron.read().clone();
    let custom = state.pron_custom_input.read().clone();
    let recording = *state.recording_target.read() == Some(RecordingTarget::Pronunciation);
    let minimal_pairs = state.minimal_pairs.read().clone();
    let hvpt_quiz = state.hvpt_quiz.read().clone();
    let hvpt_loading = *state.hvpt_loading.read();
    let hvpt_error = state.hvpt_error.read().clone();
    let hvpt_picked = state.hvpt_picked.read().clone();
    let weak_phonemes = state.weak_phonemes.read().clone();
    let has_last_audio = state.last_pron_audio_b64.read().is_some();
    let pitch_compare = state.pitch_compare.read().clone();
    let pitch_loading = *state.pitch_loading.read();
    let pitch_error = state.pitch_error.read().clone();

    rsx! {
        if !weak_phonemes.is_empty() {
            div { class: "card",
                div { class: "row space-between",
                    div { class: "section-title", "Top Weak Sounds" }
                    button {
                        class: "btn btn-sm",
                        onclick: move |_| state.refresh_weak_phonemes(),
                        "Refresh"
                    }
                }
                div { class: "weak-phoneme-strip",
                    for (idx, wp) in weak_phonemes.iter().take(8).enumerate() {
                        {
                            let err_pct = (wp.error_rate * 100.0).round() as i64;
                            let chip_cls = if err_pct >= 45 {
                                "weak-phoneme-chip high"
                            } else if err_pct >= 25 {
                                "weak-phoneme-chip mid"
                            } else {
                                "weak-phoneme-chip low"
                            };
                            rsx! {
                                div { key: "wp-{idx}-{wp.phoneme}", class: "{chip_cls}",
                                    span { class: "weak-phoneme-sym", "{wp.phoneme}" }
                                    span { class: "weak-phoneme-rate", "{err_pct}% err · {wp.attempts}×" }
                                }
                            }
                        }
                    }
                }
            }
        }

        div { class: "card",
            div { class: "row",
                input {
                    class: "input flex-1",
                    placeholder: "Custom Japanese target phrase...",
                    value: "{custom}",
                    oninput: move |e| state.pron_custom_input.set(e.value()),
                }
                button {
                    class: "btn",
                    disabled: custom.trim().is_empty(),
                    onclick: move |_| {
                        let txt = state.pron_custom_input.read().trim().to_owned();
                        if !txt.is_empty() {
                            state.pron.write().set_target(txt, String::new(), String::new());
                            state.pron_custom_input.set(String::new());
                        }
                    },
                    "Set"
                }
            }

            if !pron.queue.is_empty() {
                div { class: "muted",
                    "Drill Queue: {pron.queue_index + 1} / {pron.queue.len()}"
                }
            }
            if !pron.focus_hint.is_empty() {
                div { class: "info-banner", "Focus: {pron.focus_hint}" }
            }
            if !pron.repeat_cue.is_empty() {
                div { class: "highlight-cue", "Retry cue: {pron.repeat_cue}" }
            }

            RubyText {
                text: pron.target.clone(),
                reading: pron.reading.clone(),
                class_name: Some("jp-xl".to_owned()),
            }
            if !pron.romaji.is_empty() {
                div { class: "muted", "{pron.romaji}" }
            }

            div { class: "row-wrap",
                button {
                    class: "btn",
                    onclick: move |_| {
                        let p = state.pron.read().clone();
                        state.play_tts(p.target, None, p.slow_speed);
                    },
                    "Hear it"
                }
                button {
                    class: if recording { "btn btn-recording flex-1" } else { "btn btn-primary flex-1" },
                    disabled: pron.pending,
                    onclick: move |_| state.toggle_record(RecordingTarget::Pronunciation),
                    if recording { "Stop & Analyze" } else if pron.pending { "Analyzing..." } else { "Record" }
                }
                button {
                    class: "btn",
                    onclick: move |_| state.pron.write().next_item(),
                    "Next"
                }
            }
            if has_last_audio {
                div { class: "row",
                    button {
                        class: "btn btn-sm btn-primary flex-1",
                        disabled: pitch_loading,
                        onclick: move |_| state.compare_pitch_shadowing(),
                        if pitch_loading { "Comparing Pitch..." } else { "Compare Pitch Contour" }
                    }
                }
            }
        }

        if let Some(err) = &pitch_error {
            div { class: "error-banner", "{err}" }
        }

        if let Some(pc) = &pitch_compare {
            {render_pitch_contour(pc)}
        }

        if !minimal_pairs.is_empty() {
            div { class: "card",
                div { class: "row space-between",
                    div { class: "section-title", "Minimal Pairs · Tap to Drill" }
                    button {
                        class: if hvpt_quiz.is_some() { "btn btn-sm btn-primary" } else { "btn btn-sm" },
                        disabled: hvpt_loading,
                        onclick: move |_| state.start_hvpt_quiz(),
                        if hvpt_loading { "Loading..." } else { "HVPT Quiz" }
                    }
                }
                div { class: "mp-strip",
                    for (idx, mp) in minimal_pairs.iter().take(6).enumerate() {
                        {
                            let a_text = mp.a.text.clone();
                            let a_read = mp.a.reading.clone().unwrap_or_default();
                            let a_label = match &mp.a.gloss {
                                Some(g) if !g.is_empty() => format!("{} ({g})", mp.a.text),
                                _ => mp.a.text.clone(),
                            };
                            let b_text = mp.b.text.clone();
                            let b_read = mp.b.reading.clone().unwrap_or_default();
                            let b_label = match &mp.b.gloss {
                                Some(g) if !g.is_empty() => format!("{} ({g})", mp.b.text),
                                _ => mp.b.text.clone(),
                            };
                            let focus_a = mp
                                .contrast_note
                                .clone()
                                .filter(|s| !s.is_empty())
                                .unwrap_or_else(|| mp.pattern.replace('_', " "));
                            let focus_b = focus_a.clone();
                            let a_active = pron.target == mp.a.text;
                            let b_active = pron.target == mp.b.text;

                            rsx! {
                                div { key: "mp-{idx}", class: "mp-pair",
                                    button {
                                        class: if a_active { "filter-pill active" } else { "filter-pill" },
                                        onclick: move |_| {
                                            let mut p = state.pron.write();
                                            p.set_target(a_text.clone(), a_read.clone(), String::new());
                                            p.focus_hint = focus_a.clone();
                                        },
                                        "{a_label}"
                                    }
                                    span { class: "mp-vs", "vs" }
                                    button {
                                        class: if b_active { "filter-pill active" } else { "filter-pill" },
                                        onclick: move |_| {
                                            let mut p = state.pron.write();
                                            p.set_target(b_text.clone(), b_read.clone(), String::new());
                                            p.focus_hint = focus_b.clone();
                                        },
                                        "{b_label}"
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        if let Some(err) = &hvpt_error {
            div { class: "error-banner", "{err}" }
        }

        if let Some(quiz) = &hvpt_quiz {
            {
                let a_label = match &quiz.a.gloss {
                    Some(g) if !g.is_empty() => format!("A: {} ({g})", quiz.a.text),
                    _ => format!("A: {}", quiz.a.text),
                };
                let b_label = match &quiz.b.gloss {
                    Some(g) if !g.is_empty() => format!("B: {} ({g})", quiz.b.text),
                    _ => format!("B: {}", quiz.b.text),
                };
                let correct_side = if quiz.correct_side == "b" { &quiz.b } else { &quiz.a };
                let replay_b64 = quiz.audio_wav_b64.clone();
                let replay_text = correct_side.text.clone();
                let replay_speed = if quiz.speed > 0.0 { quiz.speed } else { 0.95 };
                let speak_text = correct_side.text.clone();
                let speak_reading = correct_side.reading.clone().unwrap_or_default();
                let speak_focus = if !quiz.contrast_note.is_empty() {
                    quiz.contrast_note.clone()
                } else {
                    quiz.pattern.replace('_', " ")
                };
                let pattern_label = quiz.pattern.replace('_', " ").to_uppercase();

                rsx! {
                    div { class: "card",
                        div { class: "row space-between",
                            div { class: "section-title", "HVPT Quiz · {pattern_label}" }
                            div { class: "row",
                                button {
                                    class: "btn btn-sm",
                                    onclick: move |_| {
                                        if !replay_b64.is_empty() {
                                            state.play_b64(&replay_b64);
                                        } else {
                                            state.play_tts(replay_text.clone(), None, replay_speed);
                                        }
                                    },
                                    "Replay"
                                }
                                button {
                                    class: "btn btn-sm",
                                    disabled: hvpt_loading,
                                    onclick: move |_| state.start_hvpt_quiz(),
                                    "Next"
                                }
                            }
                        }
                        div { class: "muted", "Listen and pick which word you heard:" }
                        div { class: "hvpt-choices",
                            button {
                                class: if hvpt_picked.as_deref() == Some("a") { "btn btn-primary flex-1" } else { "btn flex-1" },
                                onclick: move |_| state.hvpt_picked.set(Some("a".to_owned())),
                                "{a_label}"
                            }
                            button {
                                class: if hvpt_picked.as_deref() == Some("b") { "btn btn-primary flex-1" } else { "btn flex-1" },
                                onclick: move |_| state.hvpt_picked.set(Some("b".to_owned())),
                                "{b_label}"
                            }
                        }
                        if let Some(choice) = &hvpt_picked {
                            {
                                let right = choice == &quiz.correct_side;
                                let verdict_cls = if right { "hvpt-verdict-good" } else { "hvpt-verdict-bad" };
                                let verdict_txt = if right {
                                    format!("Correct! It was {}.", correct_side.text)
                                } else {
                                    format!(
                                        "Not quite — it was {} ({}).",
                                        quiz.correct_side.to_uppercase(),
                                        correct_side.text
                                    )
                                };
                                rsx! {
                                    div { class: "{verdict_cls}", "{verdict_txt}" }
                                    if !quiz.contrast_note.is_empty() {
                                        div { class: "muted", "{quiz.contrast_note}" }
                                    }
                                    div { class: "row",
                                        button {
                                            class: "btn btn-primary",
                                            onclick: move |_| {
                                                let mut p = state.pron.write();
                                                p.set_target(
                                                    speak_text.clone(),
                                                    speak_reading.clone(),
                                                    String::new(),
                                                );
                                                p.focus_hint = speak_focus.clone();
                                            },
                                            "Speak It"
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        if let Some(err) = &pron.error {
            div { class: "error-banner", "{err}" }
        }

        if let Some(res) = &pron.result {
            {render_pron_result(res)}
        }
    }
}

fn render_pitch_contour(pc: &PitchCompareResponse) -> Element {
    let score_i = pc.score.round() as i64;
    let bucket_count = pc.ref_contour.len().max(pc.user_contour.len()).min(36);
    let mut vals: Vec<f32> = Vec::new();
    for v in pc.ref_contour.iter().chain(pc.user_contour.iter()).flatten() {
        if *v > 0.0 {
            vals.push(*v);
        }
    }
    let min_hz = vals.iter().copied().fold(f32::INFINITY, f32::min);
    let max_hz = vals.iter().copied().fold(0.0_f32, f32::max);
    let span = if max_hz > min_hz { max_hz - min_hz } else { 1.0 };

    let sample_at = |arr: &[Option<f32>], idx: usize, total: usize| -> Option<f32> {
        if arr.is_empty() || total == 0 {
            return None;
        }
        let mapped = (idx * arr.len()) / total;
        arr.get(mapped.min(arr.len() - 1)).copied().flatten()
    };

    rsx! {
        div { class: "card",
            div { class: "row space-between",
                div { class: "section-title", "Pitch Contour Shadowing" }
                span { class: "{score_badge_class(score_i)}", "Pitch {score_i}" }
            }
            div { class: "row-wrap",
                span { class: "tool-badge", "Pace {pc.pace_ratio:.2}×" }
                span { class: "muted", "Ref {pc.ref_duration_ms}ms · You {pc.user_duration_ms}ms" }
            }
            if bucket_count > 0 {
                div { class: "pitch-legend",
                    span { class: "pitch-dot ref", "Reference" }
                    span { class: "pitch-dot user", "Your Voice" }
                }
                div { class: "pitch-chart",
                    for i in 0..bucket_count {
                        {
                            let r_h = sample_at(&pc.ref_contour, i, bucket_count)
                                .filter(|v| *v > 0.0)
                                .map(|v| (((v - min_hz) / span).clamp(0.08, 1.0) * 100.0).round() as i32)
                                .unwrap_or(0);
                            let u_h = sample_at(&pc.user_contour, i, bucket_count)
                                .filter(|v| *v > 0.0)
                                .map(|v| (((v - min_hz) / span).clamp(0.08, 1.0) * 100.0).round() as i32)
                                .unwrap_or(0);
                            rsx! {
                                div { key: "pc-{i}", class: "pitch-col",
                                    div {
                                        class: "pitch-bar ref",
                                        style: "height: {r_h}%;",
                                    }
                                    div {
                                        class: "pitch-bar user",
                                        style: "height: {u_h}%;",
                                    }
                                }
                            }
                        }
                    }
                }
            }
            if !pc.feedback.is_empty() {
                div { class: "tip-box", "{pc.feedback}" }
            }
        }
    }
}

fn render_pron_result(result: &PronResult) -> Element {
    let bars = result.phoneme_bars();
    let total_dur: f64 = bars
        .iter()
        .map(|b| b.duration_ms.unwrap_or(100.0).max(30.0))
        .sum::<f64>()
        .max(1.0);

    rsx! {
        div { class: "card",
            div { class: "row space-between",
                div { class: "section-title", "Pronunciation Analysis" }
                if let Some(sc) = result.score {
                    span { class: "{score_badge_class(sc)}", "Score {sc}" }
                }
            }
            if !result.heard.is_empty() {
                div { class: "muted", "Heard: {result.heard}" }
            }
            if !bars.is_empty() {
                div { class: "section-title", "Phoneme Confidence Heatmap" }
                div { class: "mora-strip",
                    for (idx, b) in bars.iter().enumerate() {
                        {
                            let cls = match b.status.as_str() {
                                "good" => "phoneme-chip good",
                                "warn" => "phoneme-chip warn",
                                _ => "phoneme-chip error",
                            };
                            let pct = (b.confidence * 100.0).round() as i64;
                            rsx! {
                                div { key: "ph-{idx}", class: "{cls}",
                                    span { class: "mora-kana", "{b.phoneme}" }
                                    if !b.expected.is_empty() && b.expected != b.phoneme {
                                        span { class: "mora-romaji", "{b.expected}" }
                                    }
                                    span { class: "phoneme-pct", "{pct}%" }
                                }
                            }
                        }
                    }
                }

                div { class: "section-title", "Mora / Phoneme Timing" }
                div { class: "timing-visualizer",
                    for (idx, b) in bars.iter().enumerate() {
                        {
                            let dur = b.duration_ms.unwrap_or(100.0).max(30.0);
                            let width_pct = (dur / total_dur) * 100.0;
                            let cls = match b.status.as_str() {
                                "good" => "timing-bar good",
                                "warn" => "timing-bar warn",
                                _ => "timing-bar error",
                            };
                            let dur_label = b
                                .duration_ms
                                .map(|ms| format!("{}ms", ms.round() as i64))
                                .unwrap_or_default();
                            rsx! {
                                div {
                                    key: "tbar-{idx}",
                                    class: "{cls}",
                                    style: "flex: {width_pct:.2} 1 0;",
                                    span { class: "timing-label", "{b.phoneme}" }
                                    if !dur_label.is_empty() {
                                        span { class: "timing-ms", "{dur_label}" }
                                    }
                                }
                            }
                        }
                    }
                }

                if result.fluency.mora_per_second > 0.0 {
                    div { class: "muted",
                        "Fluency: {result.fluency.mora_per_second:.1} mora/s · {result.fluency.pause_count} pause(s)"
                    }
                }
            } else if !result.mora.is_empty() {
                div { class: "mora-strip",
                    for (idx, m) in result.mora.iter().enumerate() {
                        div { key: "mora-{idx}", class: "{mora_chip_class(m)}",
                            span { class: "mora-kana", "{m.kana}" }
                            span { class: "mora-romaji", "{m.romaji}" }
                        }
                    }
                }
            }
            if !result.issues.is_empty() {
                div { class: "section-title", "Issues" }
                for (idx, iss) in result.issues.iter().enumerate() {
                    div { key: "iss-{idx}", class: "issue-card",
                        div { class: "row space-between",
                            span { class: "issue-kind", "{display_issue_kind(&iss.kind)}" }
                            if !iss.kana.is_empty() {
                                span { class: "muted", "{iss.kana} ({iss.romaji})" }
                            }
                        }
                        if !iss.hint.is_empty() {
                            div { "{iss.hint}" }
                        }
                    }
                }
            }
            if !result.coach_reply.is_empty() {
                div { "{result.coach_reply}" }
            }
            if !result.coach_tip.is_empty() {
                div { class: "tip-box", "{result.coach_tip}" }
            }
        }
    }
}

#[component]
fn ReadingView(mut state: AppState) -> Element {
    let r = state.reading.read().clone();
    let topic = state.reading_topic_input.read().clone();
    let custom = state.reading_custom_input.read().clone();
    let recording = *state.recording_target.read() == Some(RecordingTarget::Reading);
    let reading_tokens = state.reading_tokens.read().clone();
    let reading_tokens_loading = *state.reading_tokens_loading.read();
    let immersion = state.immersion_result.read().clone();
    let immersion_loading = *state.immersion_loading.read();
    let immersion_error = state.immersion_error.read().clone();
    let pack_added = state.pack_vocab_added.read().clone();
    let library_items = state.library_items.read().clone();
    let library_loading = *state.library_loading.read();
    let library_saving = *state.library_saving.read();
    let story_generating = *state.story_generating.read();
    let subtitle_input = state.subtitle_input.read().clone();
    let subtitle_result = state.subtitle_result.read().clone();
    let subtitle_loading = *state.subtitle_loading.read();
    let subtitle_error = state.subtitle_error.read().clone();
    let subtitle_added = state.subtitle_added.read().clone();

    rsx! {
        div { class: "card",
            div { class: "row",
                input {
                    class: "input flex-1",
                    placeholder: "Optional topic (e.g. cafe, travel)...",
                    value: "{topic}",
                    oninput: move |e| state.reading_topic_input.set(e.value()),
                }
                button {
                    class: "btn btn-primary",
                    disabled: r.generating,
                    onclick: move |_| state.generate_reading(String::new()),
                    if r.generating { "Generating..." } else { "Generate" }
                }
            }
            div { class: "row-wrap",
                button {
                    class: "btn btn-sm btn-good flex-1",
                    disabled: story_generating,
                    onclick: move |_| {
                        let t = state.reading_topic_input.read().clone();
                        state.generate_i_plus_one_story(t);
                    },
                    if story_generating { "Writing i+1 Story..." } else { "Generate i+1 Story" }
                }
            }
            textarea {
                class: "textarea",
                placeholder: "Or paste custom text to analyze % known, save to library, or read aloud...",
                value: "{custom}",
                oninput: move |e| state.reading_custom_input.set(e.value()),
            }
            if !custom.trim().is_empty() {
                div { class: "row-wrap",
                    button {
                        class: "btn btn-primary",
                        disabled: immersion_loading,
                        onclick: move |_| {
                            let txt = state.reading_custom_input.read().clone();
                            state.analyze_immersion(txt);
                        },
                        if immersion_loading { "Analyzing..." } else { "Analyze % Known" }
                    }
                    button {
                        class: "btn",
                        disabled: library_saving,
                        onclick: move |_| {
                            let txt = state.reading_custom_input.read().clone();
                            let t = state.reading_topic_input.read().clone();
                            state.save_to_library(t, txt, "paste".to_owned());
                        },
                        if library_saving { "Saving..." } else { "Save to Library" }
                    }
                    button {
                        class: "btn",
                        disabled: r.generating,
                        onclick: move |_| {
                            let txt = state.reading_custom_input.read().clone();
                            state.reading_custom_input.set(String::new());
                            state.generate_reading(txt);
                        },
                        "Use Pasted Text"
                    }
                }
            }
        }

        if let Some(err) = &immersion_error {
            div { class: "error-banner", "{err}" }
        }

        if let Some(imm) = &immersion {
            {
                let pct = imm.known_pct.clamp(0.0, 100.0);
                let pct_round = pct.round() as i64;
                rsx! {
                    div { class: "card",
                        div { class: "row space-between",
                            div { class: "section-title", "Immersion Analysis" }
                            span { class: "score-badge score-good", "{pct_round}% Known" }
                        }
                        div { class: "immersion-bar-track",
                            div {
                                class: "immersion-bar-fill",
                                style: "width: {pct:.1}%;",
                            }
                        }
                        div { class: "muted",
                            "{imm.known_words} / {imm.total_words} known words · {imm.in_deck_words} in deck"
                        }
                        if !imm.recommended_vocab.is_empty() {
                            div { class: "section-title", "i+1 Recommended Unknown Words" }
                            for (idx, item) in imm.recommended_vocab.iter().enumerate() {
                                {
                                    let item_add = item.clone();
                                    let added = pack_added.contains(&item.word);
                                    rsx! {
                                        div { key: "imm-rec-{idx}-{item.word}", class: "card-subtle",
                                            div { class: "row space-between",
                                                div { class: "row-wrap",
                                                    strong { "{item.word}" }
                                                    if !item.reading.is_empty() && item.reading != item.word {
                                                        span { class: "muted", "({item.reading})" }
                                                    }
                                                    if !item.tier.is_empty() {
                                                        span { class: "tool-badge", "{item.tier}" }
                                                    }
                                                }
                                                button {
                                                    class: if added { "btn btn-sm btn-good" } else { "btn btn-sm btn-primary" },
                                                    disabled: added,
                                                    onclick: move |_| state.add_pack_vocab_to_deck(item_add.clone()),
                                                    if added { "Added" } else { "+ Deck" }
                                                }
                                            }
                                            if !item.meaning.is_empty() {
                                                div { class: "muted", "{item.meaning}" }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                        if !custom.trim().is_empty() {
                            button {
                                class: "btn btn-primary",
                                disabled: r.generating,
                                onclick: move |_| {
                                    let txt = state.reading_custom_input.read().clone();
                                    state.generate_reading(txt);
                                },
                                "Read Aloud"
                            }
                        }
                    }
                }
            }
        }

        if let Some(err) = &r.error {
            div { class: "error-banner", "{err}" }
        }

        if let Some(p) = &r.passage {
            {
                let passage_for_words = p.passage.clone();
                let words_open = !reading_tokens.is_empty();
                rsx! {
                    div { class: "card",
                        div { class: "row space-between",
                            strong { "{p.title}" }
                            div { class: "row",
                                button {
                                    class: if r.show_furigana { "filter-pill active" } else { "filter-pill" },
                                    onclick: move |_| {
                                        let cur = state.reading.read().show_furigana;
                                        state.reading.write().show_furigana = !cur;
                                    },
                                    "Furigana"
                                }
                                button {
                                    class: if r.show_translation { "filter-pill active" } else { "filter-pill" },
                                    onclick: move |_| {
                                        let cur = state.reading.read().show_translation;
                                        state.reading.write().show_translation = !cur;
                                    },
                                    "Translation"
                                }
                            }
                        }
                        if !p.focus.is_empty() {
                            div { class: "muted", "Focus: {p.focus}" }
                        }
                        if r.show_furigana {
                            RubyText {
                                text: p.passage.clone(),
                                reading: p.reading.clone(),
                                class_name: Some("jp-large".to_owned()),
                            }
                        } else {
                            div { class: "jp-large", "{p.passage}" }
                        }
                        if r.show_translation && !p.translation.is_empty() {
                            div { class: "card-subtle muted", "{p.translation}" }
                        }
                        if let Some(hl) = &r.highlight {
                            div { class: "highlight-cue",
                                div { strong { "Highlight: {hl.segment}" } }
                                if !hl.issue.is_empty() {
                                    div { class: "muted", "{hl.issue}" }
                                }
                                if !hl.cue.is_empty() {
                                    div { "{hl.cue}" }
                                }
                            }
                        }
                        div { class: "row-wrap",
                            button {
                                class: "btn",
                                onclick: move |_| {
                                    let pass = state.reading.read().passage.clone();
                                    if let Some(pass) = pass {
                                        state.play_tts(pass.passage, None, 0.88);
                                    }
                                },
                                "Hear it"
                            }
                            button {
                                class: if words_open { "btn btn-primary" } else { "btn" },
                                disabled: reading_tokens_loading,
                                onclick: move |_| state.tokenize_reading_passage(passage_for_words.clone()),
                                if reading_tokens_loading { "Words..." } else { "Words" }
                            }
                            button {
                                class: "btn",
                                disabled: library_saving,
                                onclick: move |_| {
                                    let pass = state.reading.read().passage.clone();
                                    if let Some(pass) = pass {
                                        state.save_to_library(pass.title, pass.passage, "reading".to_owned());
                                    }
                                },
                                if library_saving { "Saving..." } else { "Save" }
                            }
                            button {
                                class: if recording { "btn btn-recording flex-1" } else { "btn btn-primary flex-1" },
                                disabled: r.pending,
                                onclick: move |_| state.toggle_record(RecordingTarget::Reading),
                                if recording { "Stop & Evaluate" } else if r.pending { "Evaluating..." } else { "Read Aloud" }
                            }
                        }
                        if !reading_tokens.is_empty() {
                            TokenLookupStrip {
                                state,
                                ctx_key: "reading".to_owned(),
                                tokens: reading_tokens,
                                context_sentence: p.passage.clone(),
                                context_source: "reading".to_owned(),
                            }
                        }
                    }
                }
            }
        }

        if !r.transcript.is_empty() || !r.coach_reply.is_empty() {
            div { class: "card",
                div { class: "row space-between",
                    div { class: "section-title", "Reading Feedback" }
                    if let Some(sc) = r.pronunciation.as_ref().and_then(|pr| pr.score) {
                        span { class: "{score_badge_class(sc)}", "Score {sc}" }
                    }
                }
                if !r.transcript.is_empty() {
                    div { class: "muted", "Heard: {r.transcript}" }
                }
                if !r.coach_reply.is_empty() {
                    div { "{r.coach_reply}" }
                }
                if !r.coach_tip.is_empty() {
                    div { class: "tip-box", "{r.coach_tip}" }
                }
            }
        }

        div { class: "card",
            div { class: "row space-between",
                div { class: "section-title", "Immersion Library ({library_items.len()})" }
                button {
                    class: "btn btn-sm",
                    disabled: library_loading,
                    onclick: move |_| state.refresh_library(),
                    if library_loading { "Loading..." } else { "Refresh" }
                }
            }
            if library_items.is_empty() {
                div { class: "muted", "No saved texts yet. Save a passage or generate an i+1 story." }
            } else {
                for item in library_items {
                    {
                        let open_id = item.id.clone();
                        let del_id = item.id.clone();
                        let pct = item.known_pct.round() as i64;
                        rsx! {
                            div { key: "lib-{item.id}", class: "card-subtle note-item",
                                div { class: "row space-between",
                                    strong { "{item.title}" }
                                    span { class: "tool-badge", "{pct}% known · {item.word_count}w" }
                                }
                                if !item.preview.is_empty() {
                                    div { class: "muted", "{item.preview}" }
                                }
                                div { class: "row",
                                    button {
                                        class: "btn btn-sm btn-primary",
                                        onclick: move |_| state.open_library_item(open_id.clone()),
                                        "Open"
                                    }
                                    button {
                                        class: "btn btn-sm btn-danger",
                                        onclick: move |_| state.delete_library_item(del_id.clone()),
                                        "Del"
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        div { class: "card",
            div { class: "section-title", "Mine Subtitles (.srt / .vtt)" }
            div { class: "muted",
                "Paste .srt or .vtt subtitles to extract i+1 sentences with one unknown word."
            }
            textarea {
                class: "textarea",
                placeholder: "1\n00:00:01,000 --> 00:00:03,500\n駅で友達を待っています。",
                value: "{subtitle_input}",
                oninput: move |e| state.subtitle_input.set(e.value()),
            }
            button {
                class: "btn btn-primary",
                disabled: subtitle_loading || subtitle_input.trim().is_empty(),
                onclick: move |_| {
                    let raw = state.subtitle_input.read().clone();
                    state.mine_subtitles(raw);
                },
                if subtitle_loading { "Mining Subtitles..." } else { "Mine Subtitles" }
            }
            if let Some(err) = &subtitle_error {
                div { class: "error-banner", "{err}" }
            }
            if let Some(sub) = &subtitle_result {
                {
                    let pct = sub.known_pct.round() as i64;
                    rsx! {
                        div { class: "info-banner",
                            "{sub.total_cues} cues · {sub.i_plus_one_count} i+1 candidates · {pct}% known"
                        }
                        for (idx, cand) in sub.candidates.iter().take(25).enumerate() {
                            {
                                let key_mark = format!("{}:{}", cand.target_word, cand.start_ms);
                                let added = subtitle_added.contains(&key_mark);
                                let cand_add = cand.clone();
                                let display_word = if !cand.lemma.is_empty() {
                                    cand.lemma.clone()
                                } else {
                                    cand.target_word.clone()
                                };
                                rsx! {
                                    div { key: "subcand-{idx}-{cand.start_ms}", class: "card-subtle note-item",
                                        div { class: "row space-between",
                                            div { class: "row-wrap",
                                                strong { "{display_word}" }
                                                if !cand.reading.is_empty() && cand.reading != display_word {
                                                    span { class: "muted", "({cand.reading})" }
                                                }
                                                if !cand.pos.is_empty() {
                                                    span { class: "rank-badge", "{cand.pos}" }
                                                }
                                            }
                                            button {
                                                class: if added { "btn btn-sm btn-good" } else { "btn btn-sm btn-primary" },
                                                disabled: added,
                                                onclick: move |_| state.add_subtitle_candidate_to_deck(cand_add.clone()),
                                                if added { "Added" } else { "+ Deck" }
                                            }
                                        }
                                        if !cand.meaning.is_empty() {
                                            div { "{cand.meaning}" }
                                        }
                                        if !cand.sentence.is_empty() {
                                            div { class: "muted", "{cand.sentence}" }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

#[component]
fn TranslatorView(mut state: AppState) -> Element {
    let t = state.translator.read().clone();
    let recording = *state.recording_target.read() == Some(RecordingTarget::Translator);
    let dir_label = if t.direction == "ja_to_en" {
        "JA → EN"
    } else {
        "EN → JA"
    };

    rsx! {
        div { class: "card",
            div { class: "row-wrap space-between",
                button {
                    class: "btn",
                    onclick: move |_| state.translator.write().toggle_direction(),
                    "{dir_label}"
                }
                button {
                    class: if t.listening_only { "filter-pill active" } else { "filter-pill" },
                    onclick: move |_| state.translator.write().toggle_listening_only(),
                    if t.listening_only { "Listening Interpreter" } else { "Sight Translation" }
                }
                button {
                    class: "btn btn-primary",
                    disabled: t.generating,
                    onclick: move |_| state.generate_translation_prompt(),
                    if t.generating { "Loading..." } else { "New Prompt" }
                }
            }
        }

        if let Some(err) = &t.error {
            div { class: "error-banner", "{err}" }
        }

        if let Some(p) = &t.prompt {
            div { class: "card",
                div { class: "section-title",
                    if p.direction == "ja_to_en" { "Translate to English" } else { "Translate to Japanese" }
                }
                if t.listening_only {
                    div { class: "info-banner",
                        "Listening Interpreter Mode — source text is hidden. Tap Play Audio and interpret aloud."
                    }
                } else {
                    div { class: "jp-large", "{p.source_text}" }
                }

                div { class: "row",
                    button {
                        class: "btn",
                        onclick: move |_| {
                            let pr = state.translator.read().prompt.clone();
                            if let Some(pr) = pr {
                                if !pr.audio_wav_b64.is_empty() {
                                    state.play_b64(&pr.audio_wav_b64);
                                } else {
                                    state.play_tts(pr.source_text, None, 0.92);
                                }
                            }
                        },
                        "Play Audio"
                    }
                    button {
                        class: if recording { "btn btn-recording flex-1" } else { "btn btn-primary flex-1" },
                        disabled: t.pending,
                        onclick: move |_| state.toggle_record(RecordingTarget::Translator),
                        if recording { "Stop & Grade" } else if t.pending { "Grading..." } else { "Speak Translation" }
                    }
                }
            }
        }

        if t.grade.is_some() || !t.transcript.is_empty() || !t.coach_reply.is_empty() {
            div { class: "card",
                div { class: "section-title", "Translation Scorecard" }
                if let Some(g) = &t.grade {
                    div { class: "scorecard-grid",
                        div { class: "scorecard-cell",
                            div { class: "scorecard-num", "{g.accuracy}" }
                            div { class: "muted", "Accuracy" }
                        }
                        div { class: "scorecard-cell",
                            div { class: "scorecard-num", "{g.naturalness}" }
                            div { class: "muted", "Naturalness" }
                        }
                    }
                    if !g.better_translation.is_empty() {
                        div { class: "card-subtle",
                            div { class: "section-title", "Better Translation" }
                            div { "{g.better_translation}" }
                        }
                    }
                    if !g.missing_nuances.is_empty() {
                        div { class: "muted",
                            "Missing nuances: {g.missing_nuances.join(\", \")}"
                        }
                    }
                }
                if !t.transcript.is_empty() {
                    div { class: "muted", "You said: {t.transcript}" }
                }
                if let Some(p) = &t.prompt {
                    if !p.reference_translation.is_empty() {
                        div { class: "muted", "Reference: {p.reference_translation}" }
                    }
                }
                if !t.coach_reply.is_empty() {
                    div { "{t.coach_reply}" }
                }
                if !t.coach_tip.is_empty() {
                    div { class: "tip-box", "{t.coach_tip}" }
                }
            }
        }
    }
}

// ---------------------------------------------------------------------------
// Vocab & SRS View
// ---------------------------------------------------------------------------

#[component]
pub fn VocabView(mut state: AppState) -> Element {
    let v = state.vocab.read().clone();
    let srs_mode = state.srs_mode.read().clone();
    let srs_queue_active = *state.srs_queue_active.read();
    let srs_queue = state.srs_queue.read().clone();
    let srs_queue_index = *state.srs_queue_index.read();
    let srs_queue_reveal = *state.srs_queue_reveal.read();
    let srs_queue_loading = *state.srs_queue_loading.read();
    let srs_queue_error = state.srs_queue_error.read().clone();

    if srs_queue_active {
        if let Some(card) = srs_queue.get(srs_queue_index).cloned() {
            let active_mode = if card.mode.is_empty() {
                srs_mode.clone()
            } else {
                card.mode.clone()
            };
            let audio_b64 = card.audio_b64.clone();
            let word_for_audio = card.word.clone();
            let word_again = card.word.clone();
            let word_hard = card.word.clone();
            let word_good = card.word.clone();
            let word_easy = card.word.clone();
            let mode_label = match active_mode.as_str() {
                "cloze" => "Cloze",
                "listening" => "Listening",
                "speaking" => "Speaking",
                _ => "Recognition",
            };
            let cloze_text = if !card.cloze_sentence.is_empty() {
                card.cloze_sentence.clone()
            } else if !card.context_sentence.is_empty() {
                card.context_sentence.clone()
            } else if !card.example.is_empty() {
                card.example.clone()
            } else {
                card.word.clone()
            };
            let ctx_display = if !card.context_sentence.is_empty() {
                card.context_sentence.clone()
            } else {
                card.example.clone()
            };

            return rsx! {
                div { class: "main-content",
                    div { class: "row space-between",
                        div { class: "section-title",
                            "{mode_label} SRS ({srs_queue_index + 1} / {srs_queue.len()})"
                        }
                        button {
                            class: "btn btn-sm",
                            onclick: move |_| state.srs_queue_active.set(false),
                            "Exit Review"
                        }
                    }

                    div { class: "card",
                        if active_mode == "cloze" {
                            div { class: "cloze-prompt", "{cloze_text}" }
                            if !card.meaning.is_empty() {
                                div { class: "info-banner", "Hint: {card.meaning}" }
                            }
                        } else if active_mode == "listening" {
                            div { class: "info-banner",
                                "Listening Mode — tap Play Audio and recall the word and meaning."
                            }
                            button {
                                class: "btn btn-primary",
                                onclick: move |_| {
                                    if !audio_b64.is_empty() {
                                        state.play_b64(&audio_b64);
                                    } else {
                                        state.play_tts(word_for_audio.clone(), None, 0.90);
                                    }
                                },
                                "Play Audio"
                            }
                        } else if active_mode == "speaking" {
                            div { class: "muted", "Say this aloud in your target language:" }
                            div { class: "jp-xl", "{card.meaning}" }
                        } else {
                            div { class: "jp-xl", "{card.word}" }
                            div { class: "row",
                                button {
                                    class: "btn btn-sm",
                                    onclick: move |_| {
                                        if !audio_b64.is_empty() {
                                            state.play_b64(&audio_b64);
                                        } else {
                                            state.play_tts(word_for_audio.clone(), None, 0.90);
                                        }
                                    },
                                    "Hear"
                                }
                                if !card.level.is_empty() {
                                    span { class: "tool-badge", "{card.level}" }
                                }
                            }
                        }

                        if !srs_queue_reveal {
                            button {
                                class: "btn btn-primary",
                                onclick: move |_| state.srs_queue_reveal.set(true),
                                "Reveal Answer"
                            }
                        } else {
                            div { class: "card-subtle",
                                RubyText {
                                    text: card.word.clone(),
                                    reading: card.reading.clone(),
                                    class_name: Some("jp-large".to_owned()),
                                }
                                if !card.romaji.is_empty() {
                                    div { class: "muted", "{card.romaji}" }
                                }
                                div { style: "margin-top: 6px;", strong { "{card.meaning}" } }
                                if !ctx_display.is_empty() {
                                    div { class: "srs-context-box",
                                        if !card.context_source.is_empty() {
                                            span { class: "rank-badge", "{card.context_source}" }
                                        }
                                        div { "{ctx_display}" }
                                    }
                                }
                                div { class: "row", style: "margin-top: 8px;",
                                    button {
                                        class: "btn btn-sm",
                                        onclick: move |_| {
                                            if !card.audio_b64.is_empty() {
                                                state.play_b64(&card.audio_b64);
                                            } else {
                                                state.play_tts(card.word.clone(), None, 0.90);
                                            }
                                        },
                                        "Hear Word"
                                    }
                                }
                            }

                            div { class: "srs-grid",
                                button {
                                    class: "btn btn-danger",
                                    onclick: move |_| state.grade_srs_study_card(word_again.clone(), "again"),
                                    "Again"
                                }
                                button {
                                    class: "btn btn-warn",
                                    onclick: move |_| state.grade_srs_study_card(word_hard.clone(), "hard"),
                                    "Hard"
                                }
                                button {
                                    class: "btn btn-good",
                                    onclick: move |_| state.grade_srs_study_card(word_good.clone(), "good"),
                                    "Good"
                                }
                                button {
                                    class: "btn btn-primary",
                                    onclick: move |_| state.grade_srs_study_card(word_easy.clone(), "easy"),
                                    "Easy"
                                }
                            }
                        }
                    }
                }
            };
        }
    }

    if v.review_mode {
        if let Some(card) = v.current_review_card().cloned() {
            let word_for_audio = card.word.clone();
            let word_again = card.word.clone();
            let word_hard = card.word.clone();
            let word_good = card.word.clone();
            let word_easy = card.word.clone();

            return rsx! {
                div { class: "main-content",
                    div { class: "row space-between",
                        div { class: "section-title",
                            "SRS Review ({v.review_index + 1} / {v.review_queue.len()})"
                        }
                        button {
                            class: "btn btn-sm",
                            onclick: move |_| state.vocab.write().review_mode = false,
                            "Exit Review"
                        }
                    }

                    div { class: "card",
                        if v.prompt_style == "produce_ja" {
                            div { class: "jp-xl", "{card.meaning}" }
                        } else {
                            div { class: "jp-xl", "{card.word}" }
                        }
                        div { class: "row",
                            button {
                                class: "btn btn-sm",
                                onclick: move |_| state.play_tts(word_for_audio.clone(), None, 0.90),
                                "Hear"
                            }
                            if !card.level.is_empty() {
                                span { class: "tool-badge", "{card.level}" }
                            }
                        }

                        if !v.reveal_answer {
                            button {
                                class: "btn btn-primary",
                                onclick: move |_| state.vocab.write().reveal_answer = true,
                                "Reveal Answer"
                            }
                        } else {
                            div { class: "card-subtle",
                                RubyText {
                                    text: card.word.clone(),
                                    reading: card.reading.clone(),
                                    class_name: Some("jp-large".to_owned()),
                                }
                                if !card.romaji.is_empty() {
                                    div { class: "muted", "{card.romaji}" }
                                }
                                div { style: "margin-top: 6px;", strong { "{card.meaning}" } }
                                if !card.example.is_empty() {
                                    div { style: "margin-top: 8px;",
                                        RubyText {
                                            text: card.example.clone(),
                                            reading: card.example_reading.clone(),
                                            class_name: None,
                                        }
                                    }
                                }
                            }

                            div { class: "srs-grid",
                                button {
                                    class: "btn btn-danger",
                                    onclick: move |_| state.grade_vocab_card(word_again.clone(), "again"),
                                    "Again"
                                }
                                button {
                                    class: "btn btn-warn",
                                    onclick: move |_| state.grade_vocab_card(word_hard.clone(), "hard"),
                                    "Hard"
                                }
                                button {
                                    class: "btn btn-good",
                                    onclick: move |_| state.grade_vocab_card(word_good.clone(), "good"),
                                    "Good"
                                }
                                button {
                                    class: "btn btn-primary",
                                    onclick: move |_| state.grade_vocab_card(word_easy.clone(), "easy"),
                                    "Easy"
                                }
                            }
                        }
                    }
                }
            };
        }
    }

    let filters = ["all", "due", "new", "learning", "mastered"];
    let vocab_sub = *state.vocab_sub.read();
    let pack_vocab = state.pack_vocab.read().clone();
    let pack_total = *state.pack_vocab_total.read();
    let pack_loading = *state.pack_vocab_loading.read();
    let pack_added = state.pack_vocab_added.read().clone();
    let target_lang = state.target_lang.read().clone();
    let cloze_card = state.cloze_card.read().clone();
    let cloze_loading = *state.cloze_loading.read();
    let cloze_error = state.cloze_error.read().clone();
    let cloze_revealed = *state.cloze_revealed.read();
    let offline_queue_count = *state.offline_queue_count.read();
    let offline_syncing = *state.offline_syncing.read();
    let csv_import_open = *state.csv_import_open.read();
    let csv_import_text = state.csv_import_text.read().clone();
    let csv_importing = *state.csv_importing.read();
    let csv_import_result = state.csv_import_result.read().clone();
    let csv_import_error = state.csv_import_error.read().clone();
    let dict_scope = state.dict_scope.read().clone();
    let dict_results = state.dict_search_results.read().clone();
    let dict_loading = *state.dict_search_loading.read();
    let srs_modes = [
        ("recognition", "Recognition"),
        ("cloze", "Cloze"),
        ("listening", "Listening"),
        ("speaking", "Speaking"),
    ];
    let dict_scopes = [("both", "Both"), ("common", "Common"), ("full", "Full")];

    rsx! {
        div { class: "main-content",
            div { class: "sub-tabs",
                button {
                    class: if vocab_sub == VocabSubTab::Deck { "sub-tab active" } else { "sub-tab" },
                    onclick: move |_| {
                        state.vocab_sub.set(VocabSubTab::Deck);
                        state.refresh_vocab();
                    },
                    "My Deck"
                }
                button {
                    class: if vocab_sub == VocabSubTab::Pack { "sub-tab active" } else { "sub-tab" },
                    onclick: move |_| {
                        state.vocab_sub.set(VocabSubTab::Pack);
                        state.refresh_pack_vocab();
                    },
                    "Pack ({target_lang.to_uppercase()})"
                }
                button {
                    class: if vocab_sub == VocabSubTab::Cloze { "sub-tab active" } else { "sub-tab" },
                    onclick: move |_| {
                        state.vocab_sub.set(VocabSubTab::Cloze);
                        if state.cloze_card.read().is_none() {
                            state.fetch_cloze_card();
                        }
                    },
                    "Cloze"
                }
            }

            if vocab_sub == VocabSubTab::Cloze {
                if let Some(err) = &cloze_error {
                    div { class: "error-banner", "{err}" }
                }

                if cloze_loading {
                    div { class: "muted", "Loading cloze card..." }
                } else if let Some(card) = &cloze_card {
                    {
                        let in_srs = !card.card_id.is_empty()
                            && v.cards
                                .iter()
                                .any(|c| c.id == card.card_id || c.word == card.word);
                        let full_tts = card.full_sentence.clone();
                        let word_again = card.word.clone();
                        let word_good = card.word.clone();
                        rsx! {
                            div { class: "card",
                                div { class: "row space-between",
                                    div { class: "section-title", "Cloze in Context" }
                                    if !card.level.is_empty() {
                                        span { class: "tool-badge", "{card.level}" }
                                    }
                                }
                                div { class: "cloze-prompt", "{card.prompt_sentence}" }
                                if !card.meaning.is_empty() {
                                    div { class: "info-banner", "Hint: {card.meaning}" }
                                }
                                if !cloze_revealed {
                                    button {
                                        class: "btn btn-primary",
                                        onclick: move |_| state.cloze_revealed.set(true),
                                        "Reveal Answer"
                                    }
                                } else {
                                    div { class: "card-subtle",
                                        div { class: "cloze-answer",
                                            "{card.answer}"
                                            if !card.reading.is_empty() {
                                                span { class: "muted", style: "margin-left: 8px;", "{card.reading}" }
                                            }
                                        }
                                        div { style: "margin-top: 6px;", "{card.full_sentence}" }
                                        if !full_tts.is_empty() {
                                            div { class: "row", style: "margin-top: 8px;",
                                                button {
                                                    class: "btn btn-sm",
                                                    onclick: move |_| state.play_tts(full_tts.clone(), None, 0.90),
                                                    "Hear sentence"
                                                }
                                            }
                                        }
                                    }
                                    div { class: "row-wrap",
                                        if in_srs {
                                            button {
                                                class: "btn btn-danger flex-1",
                                                onclick: move |_| state.grade_cloze_card(word_again.clone(), "again"),
                                                "Again"
                                            }
                                            button {
                                                class: "btn btn-good flex-1",
                                                onclick: move |_| state.grade_cloze_card(word_good.clone(), "good"),
                                                "Good"
                                            }
                                        }
                                        button {
                                            class: if in_srs { "btn flex-1" } else { "btn btn-primary flex-1" },
                                            onclick: move |_| state.fetch_cloze_card(),
                                            "Next Cloze"
                                        }
                                    }
                                }
                            }
                        }
                    }
                } else {
                    div { class: "card",
                        div { class: "muted", "Practice vocabulary in real context sentences." }
                        button {
                            class: "btn btn-primary",
                            onclick: move |_| state.fetch_cloze_card(),
                            "Start Cloze Drill"
                        }
                    }
                }
            } else {
                div { class: "card",
                    if vocab_sub == VocabSubTab::Deck {
                        div { class: "row space-between",
                            div {
                                div { class: "section-title", "Vocabulary Deck" }
                                div { class: "muted",
                                    "{v.counts.total} total • {v.counts.due} due • {v.counts.mastered} mastered"
                                }
                            }
                            button {
                                class: "btn btn-primary",
                                disabled: srs_queue_loading,
                                onclick: move |_| {
                                    let m = state.srs_mode.read().clone();
                                    state.start_srs_mode_review(m);
                                },
                                if srs_queue_loading { "Loading..." } else { "Review ({v.counts.due})" }
                            }
                        }

                        div { class: "pill-row",
                            for (mode_id, mode_lbl) in srs_modes {
                                button {
                                    key: "srsm-{mode_id}",
                                    class: if srs_mode == mode_id { "filter-pill active" } else { "filter-pill" },
                                    onclick: move |_| state.srs_mode.set(mode_id.to_owned()),
                                    "{mode_lbl}"
                                }
                            }
                        }

                        if let Some(err) = &srs_queue_error {
                            div { class: "error-banner", "{err}" }
                        }

                        if offline_queue_count > 0 {
                            div { class: "row space-between offline-bar",
                                span { class: "offline-badge", "Offline queue: {offline_queue_count}" }
                                button {
                                    class: "btn btn-sm btn-primary",
                                    disabled: offline_syncing,
                                    onclick: move |_| state.sync_offline_srs(),
                                    if offline_syncing { "Syncing..." } else { "Sync" }
                                }
                            }
                        }
                    } else {
                        div {
                            div { class: "section-title", "Dictionary & Pack Vocab ({target_lang.to_uppercase()})" }
                            div { class: "muted", "{pack_total} pack words · search scope: {dict_scope}" }
                        }
                        div { class: "pill-row",
                            for (sc_id, sc_lbl) in dict_scopes {
                                button {
                                    key: "dscope-{sc_id}",
                                    class: if dict_scope == sc_id { "filter-pill active" } else { "filter-pill" },
                                    onclick: move |_| {
                                        state.dict_scope.set(sc_id.to_owned());
                                        let q = state.vocab.read().search_query.trim().to_owned();
                                        if !q.is_empty() {
                                            state.search_dictionary_scoped(q);
                                        }
                                    },
                                    "{sc_lbl}"
                                }
                            }
                        }
                    }

                    div { class: "row",
                        input {
                            class: "input flex-1",
                            placeholder: "Search word, reading, meaning...",
                            value: "{v.search_query}",
                            oninput: move |e| state.vocab.write().search_query = e.value(),
                            onkeydown: move |e| {
                                if e.key() == Key::Enter {
                                    if *state.vocab_sub.read() == VocabSubTab::Pack {
                                        let q = state.vocab.read().search_query.trim().to_owned();
                                        if q.is_empty() {
                                            state.dict_search_results.set(Vec::new());
                                            state.refresh_pack_vocab();
                                        } else {
                                            state.search_dictionary_scoped(q);
                                        }
                                    } else {
                                        state.refresh_vocab();
                                    }
                                }
                            },
                        }
                        button {
                            class: "btn",
                            onclick: move |_| {
                                if *state.vocab_sub.read() == VocabSubTab::Pack {
                                    let q = state.vocab.read().search_query.trim().to_owned();
                                    if q.is_empty() {
                                        state.dict_search_results.set(Vec::new());
                                        state.refresh_pack_vocab();
                                    } else {
                                        state.search_dictionary_scoped(q);
                                    }
                                } else {
                                    state.refresh_vocab();
                                }
                            },
                            "Search"
                        }
                    }

                    if vocab_sub == VocabSubTab::Deck {
                        div { class: "pill-row",
                            for f in filters {
                                button {
                                    class: if v.filter_status == f { "filter-pill active" } else { "filter-pill" },
                                    onclick: move |_| {
                                        state.vocab.write().filter_status = f.to_owned();
                                        state.refresh_vocab();
                                    },
                                    "{f}"
                                }
                            }
                        }
                    }
                }

                if vocab_sub == VocabSubTab::Deck {
                    div { class: "card",
                        div { class: "row space-between",
                            div { class: "section-title", "Import CSV / Anki" }
                            button {
                                class: "btn btn-sm",
                                onclick: move |_| {
                                    let cur = *state.csv_import_open.read();
                                    state.csv_import_open.set(!cur);
                                },
                                if csv_import_open { "Hide" } else { "Expand" }
                            }
                        }
                        if csv_import_open {
                            div { class: "muted",
                                "Paste CSV (word,reading,meaning,example,level) or Anki TSV rows."
                            }
                            textarea {
                                class: "textarea",
                                placeholder: "食べる,たべる,to eat,毎日パンを食べる,N5",
                                value: "{csv_import_text}",
                                oninput: move |e| state.csv_import_text.set(e.value()),
                            }
                            div { class: "row space-between",
                                span { class: "muted",
                                    if csv_importing { "Importing..." } else { "" }
                                }
                                button {
                                    class: "btn btn-primary btn-sm",
                                    disabled: csv_importing || csv_import_text.trim().is_empty(),
                                    onclick: move |_| {
                                        let txt = state.csv_import_text.read().clone();
                                        state.import_vocab_csv(txt);
                                    },
                                    if csv_importing { "Importing..." } else { "Import CSV" }
                                }
                            }
                            if let Some(err) = &csv_import_error {
                                div { class: "error-banner", "{err}" }
                            }
                            if let Some(res) = &csv_import_result {
                                div { class: "info-banner",
                                    "Imported {res.imported} · Skipped {res.skipped} · Total {res.total}"
                                }
                            }
                        }
                    }
                }

                if let Some(err) = &v.error {
                    div { class: "error-banner", "{err}" }
                }

                if vocab_sub == VocabSubTab::Pack {
                    if !v.search_query.trim().is_empty() {
                        if dict_loading {
                            div { class: "muted", "Searching {dict_scope} dictionary..." }
                        } else if dict_results.is_empty() {
                            div { class: "muted", "No dictionary matches for \"{v.search_query.trim()}\" in {dict_scope}." }
                        } else {
                            div { class: "section-title", "Dictionary Matches ({dict_results.len()})" }
                            for (idx, entry) in dict_results.iter().take(40).enumerate() {
                                {
                                    let word = entry
                                        .get("word")
                                        .or_else(|| entry.get("lemma"))
                                        .or_else(|| entry.get("surface"))
                                        .and_then(|x| x.as_str())
                                        .unwrap_or("")
                                        .to_owned();
                                    let reading = entry
                                        .get("reading")
                                        .and_then(|x| x.as_str())
                                        .unwrap_or("")
                                        .to_owned();
                                    let meaning = entry
                                        .get("meaning")
                                        .or_else(|| entry.get("gloss"))
                                        .and_then(|x| x.as_str())
                                        .unwrap_or("")
                                        .to_owned();
                                    let tier = entry
                                        .get("tier")
                                        .or_else(|| entry.get("source"))
                                        .and_then(|x| x.as_str())
                                        .unwrap_or("")
                                        .to_owned();
                                    let already_added = pack_added.contains(&word)
                                        || v.cards.iter().any(|c| c.word == word);
                                    let w_add = word.clone();
                                    let r_add = reading.clone();
                                    let m_add = meaning.clone();
                                    let t_add = tier.clone();
                                    rsx! {
                                        div { key: "dict-{idx}-{word}", class: "card",
                                            div { class: "row space-between",
                                                RubyText {
                                                    text: word.clone(),
                                                    reading: reading.clone(),
                                                    class_name: Some("jp-large".to_owned()),
                                                }
                                                div { class: "row",
                                                    if !tier.is_empty() {
                                                        span { class: "tool-badge", "{tier}" }
                                                    }
                                                    button {
                                                        class: if already_added { "btn btn-sm btn-good" } else { "btn btn-sm btn-primary" },
                                                        disabled: already_added,
                                                        onclick: move |_| state.add_dict_entry_to_deck(
                                                            w_add.clone(),
                                                            r_add.clone(),
                                                            m_add.clone(),
                                                            t_add.clone(),
                                                        ),
                                                        if already_added { "Added" } else { "+ Deck" }
                                                    }
                                                }
                                            }
                                            if !meaning.is_empty() {
                                                div { "{meaning}" }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    } else {
                        if pack_loading {
                            div { class: "muted", "Loading pack vocabulary..." }
                        } else if pack_vocab.is_empty() {
                            div { class: "muted", "No pack vocabulary entries found." }
                        }

                        for (idx, item) in pack_vocab.iter().enumerate() {
                            {
                                let item_add = item.clone();
                                let already_added = pack_added.contains(&item.word)
                                    || v.cards.iter().any(|c| c.word == item.word);
                                let rank_str = item
                                    .rank
                                    .map(|r| format!("#{r}"))
                                    .unwrap_or_else(|| format!("#{}", idx + 1));
                                rsx! {
                                    div { key: "pvocab-{idx}-{item.word}", class: "card",
                                        div { class: "row space-between",
                                            div { class: "row",
                                                span { class: "rank-badge", "{rank_str}" }
                                                RubyText {
                                                    text: item.word.clone(),
                                                    reading: item.reading.clone(),
                                                    class_name: Some("jp-large".to_owned()),
                                                }
                                            }
                                            div { class: "row",
                                                if !item.tier.is_empty() {
                                                    span { class: "tool-badge", "{item.tier}" }
                                                }
                                                button {
                                                    class: if already_added { "btn btn-sm btn-good" } else { "btn btn-sm btn-primary" },
                                                    onclick: move |_| state.add_pack_vocab_to_deck(item_add.clone()),
                                                    if already_added { "Added" } else { "+ Deck" }
                                                }
                                            }
                                        }
                                        div { "{item.meaning}" }
                                        if let Some(ex) = &item.example {
                                            if !ex.is_empty() {
                                                div { class: "muted", "{ex}" }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                } else {
                    if v.loading && v.cards.is_empty() {
                        div { class: "muted", "Loading vocabulary..." }
                    }

                    for card in v.cards.iter() {
                        {
                            let word = card.word.clone();
                            let reading = card.reading.clone();
                            let word_tts = card.word.clone();
                            rsx! {
                                div { key: "vocab-{card.id}-{card.word}", class: "card",
                                    div { class: "row space-between",
                                        RubyText {
                                            text: word,
                                            reading: reading,
                                            class_name: Some("jp-large".to_owned()),
                                        }
                                        div { class: "row",
                                            if !card.level.is_empty() {
                                                span { class: "tool-badge", "{card.level}" }
                                            }
                                            button {
                                                class: "btn btn-sm",
                                                onclick: move |_| state.play_tts(word_tts.clone(), None, 0.90),
                                                "Hear"
                                            }
                                        }
                                    }
                                    div { "{card.meaning}" }
                                    if !card.example.is_empty() {
                                        div { class: "muted", "{card.example}" }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

// ---------------------------------------------------------------------------
// Modal Sheets (Sessions, Scenarios, Progress, Settings, Onboarding)
// ---------------------------------------------------------------------------

#[component]
pub fn ModalSheet(mut state: AppState) -> Element {
    let Some(ov) = *state.modal.read() else {
        return rsx! {};
    };

    let title = match ov {
        Modal::Sessions => "Sessions",
        Modal::Scenarios => "Roleplay Scenarios",
        Modal::Progress => "Learner Progress",
        Modal::Settings => "Settings",
        Modal::Onboarding => "Welcome to Kotoba",
    };

    rsx! {
        div {
            class: "modal-backdrop",
            onclick: move |_| state.modal.set(None),
            div {
                class: "modal-sheet",
                onclick: move |e| e.stop_propagation(),
                div { class: "modal-header",
                    span { class: "modal-title", "{title}" }
                    button {
                        class: "btn btn-sm",
                        onclick: move |_| state.modal.set(None),
                        "Close"
                    }
                }
                div { class: "modal-body",
                    match ov {
                        Modal::Sessions => rsx! { SessionsModal { state } },
                        Modal::Scenarios => rsx! { ScenariosModal { state } },
                        Modal::Progress => rsx! { ProgressModal { state } },
                        Modal::Settings => rsx! { SettingsModal { state } },
                        Modal::Onboarding => rsx! { OnboardingModal { state } },
                    }
                }
            }
        }
    }
}

#[component]
fn OnboardingModal(mut state: AppState) -> Element {
    let packs = state.packs.read().clone();
    let init_src = state.source_lang.read().clone();
    let init_tgt = state.target_lang.read().clone();
    let init_lvl = state.settings.read().level.clone();

    let mut selected_src = use_signal(move || {
        if init_src.is_empty() { "en".to_owned() } else { init_src }
    });
    let mut selected_tgt = use_signal(move || {
        if init_tgt.is_empty() { "ja".to_owned() } else { init_tgt }
    });
    let mut selected_tier = use_signal(move || {
        if init_lvl.is_empty() { "N5".to_owned() } else { init_lvl }
    });
    let mut catchup_text = use_signal(String::new);
    let mut seed_starter = use_signal(|| true);

    let pending = *state.onboarding_pending.read();
    let error = state.onboarding_error.read().clone();

    let cur_src = selected_src.read().clone();
    let cur_tgt = selected_tgt.read().clone();
    let cur_tier = selected_tier.read().clone();

    let tiers: Vec<String> = packs
        .iter()
        .find(|p| p.code == cur_tgt)
        .filter(|p| !p.tiers.is_empty())
        .map(|p| p.tiers.clone())
        .unwrap_or_else(|| JLPT_LEVELS.iter().map(|s| (*s).to_owned()).collect());

    rsx! {
        div { class: "card",
            div { class: "section-title", "1. Choose Your Languages" }
            div { class: "muted",
                "Pick your native language (L1) and the language you are learning (L2)."
            }

            label { class: "field-label", "Source Language (L1)" }
            div { class: "pill-row",
                if packs.is_empty() {
                    for code in ["en", "ja", "es", "fr", "de", "zh", "ko"] {
                        button {
                            key: "ob-src-{code}",
                            class: if cur_src == code { "filter-pill active" } else { "filter-pill" },
                            onclick: move |_| selected_src.set(code.to_owned()),
                            "{code.to_uppercase()}"
                        }
                    }
                } else {
                    for pack in packs.iter() {
                        {
                            let code = pack.code.clone();
                            let label = if pack.english_name.is_empty() {
                                pack.code.to_uppercase()
                            } else {
                                format!("{} ({})", pack.english_name, pack.code)
                            };
                            rsx! {
                                button {
                                    key: "ob-src-{pack.code}",
                                    class: if cur_src == pack.code { "filter-pill active" } else { "filter-pill" },
                                    onclick: move |_| selected_src.set(code.clone()),
                                    "{label}"
                                }
                            }
                        }
                    }
                }
            }

            label { class: "field-label", "Target Language (L2)" }
            div { class: "pill-row",
                if packs.is_empty() {
                    for code in ["ja", "es", "fr", "de", "zh", "ko", "en"] {
                        button {
                            key: "ob-tgt-{code}",
                            class: if cur_tgt == code { "filter-pill active" } else { "filter-pill" },
                            onclick: move |_| selected_tgt.set(code.to_owned()),
                            "{code.to_uppercase()}"
                        }
                    }
                } else {
                    for pack in packs.iter() {
                        {
                            let code = pack.code.clone();
                            let def_tier = pack.default_tier.clone();
                            let first_tier = pack.tiers.first().cloned().unwrap_or_default();
                            let label = if pack.native_name.is_empty() {
                                pack.english_name.clone()
                            } else {
                                format!("{} · {}", pack.native_name, pack.english_name)
                            };
                            rsx! {
                                button {
                                    key: "ob-tgt-{pack.code}",
                                    class: if cur_tgt == pack.code { "filter-pill active" } else { "filter-pill" },
                                    onclick: move |_| {
                                        selected_tgt.set(code.clone());
                                        let next_tier = if !def_tier.is_empty() {
                                            def_tier.clone()
                                        } else {
                                            first_tier.clone()
                                        };
                                        if !next_tier.is_empty() {
                                            selected_tier.set(next_tier);
                                        }
                                    },
                                    "{label}"
                                }
                            }
                        }
                    }
                }
            }
        }

        div { class: "card",
            div { class: "section-title", "2. Proficiency Tier" }
            div { class: "pill-row",
                for lvl in tiers {
                    {
                        let lvl_click = lvl.clone();
                        rsx! {
                            button {
                                key: "ob-tier-{lvl}",
                                class: if cur_tier == lvl { "filter-pill active" } else { "filter-pill" },
                                onclick: move |_| selected_tier.set(lvl_click.clone()),
                                "{lvl}"
                            }
                        }
                    }
                }
            }

            div { class: "row space-between",
                span { "Seed starter vocabulary deck" }
                button {
                    class: if *seed_starter.read() { "filter-pill active" } else { "filter-pill" },
                    onclick: move |_| {
                        let cur = *seed_starter.read();
                        seed_starter.set(!cur);
                    },
                    if *seed_starter.read() { "On" } else { "Off" }
                }
            }
        }

        div { class: "card",
            div { class: "section-title", "3. Catch Up with AI (Optional)" }
            div { class: "muted",
                "Already studied before? Tell Kotoba your background so it can calibrate your deck and weak spots."
            }
            textarea {
                class: "textarea catchup-textarea",
                placeholder: "e.g. Finished Genki I, know ~400 words, want to practice casual conversation...",
                value: "{catchup_text}",
                oninput: move |e| catchup_text.set(e.value()),
            }
        }

        if let Some(err) = &error {
            div { class: "error-banner", "{err}" }
        }

        button {
            class: "btn btn-primary",
            disabled: pending,
            onclick: move |_| {
                let bg = catchup_text.read().trim().to_owned();
                let req = OnboardingRequest {
                    source_lang: selected_src.read().clone(),
                    target_lang: selected_tgt.read().clone(),
                    level: selected_tier.read().clone(),
                    catchup_text: if bg.is_empty() { None } else { Some(bg) },
                    seed_starter: *seed_starter.read(),
                };
                state.complete_onboarding(req);
            },
            if pending { "Setting up..." } else { "Start Learning" }
        }
    }
}

#[component]
fn SessionsModal(mut state: AppState) -> Element {
    let sessions = state.sessions.read().clone();
    let active_id = state.active_session_id.read().clone();

    rsx! {
        button {
            class: "btn btn-primary",
            onclick: move |_| state.create_session("Free chat".to_owned(), None),
            "+ New Free Chat"
        }

        if sessions.is_empty() {
            div { class: "muted", "No saved sessions yet." }
        }

        for s in sessions {
            {
                let is_active = active_id.as_deref() == Some(s.id.as_str());
                let sid_open = s.id.clone();
                let sid_del = s.id.clone();
                rsx! {
                    div { key: "sess-{s.id}", class: "card",
                        div { class: "row space-between",
                            div { class: "flex-1",
                                strong { "{s.title}" }
                                div { class: "muted", "{s.mode} • {s.message_count} messages" }
                            }
                            button {
                                class: if is_active { "btn btn-sm btn-good" } else { "btn btn-sm" },
                                onclick: move |_| {
                                    state.load_session(sid_open.clone());
                                    state.modal.set(None);
                                    state.tab.set(TabMode::Chat);
                                },
                                if is_active { "Active" } else { "Open" }
                            }
                            button {
                                class: "btn btn-sm btn-danger",
                                onclick: move |_| state.delete_session(sid_del.clone()),
                                "Del"
                            }
                        }
                    }
                }
            }
        }
    }
}

#[component]
fn ScenariosModal(mut state: AppState) -> Element {
    let mut filter_level = use_signal(|| "All".to_owned());
    let mut query = use_signal(String::new);
    let scenarios = state.scenarios.read().clone();
    let tiers = state.active_tiers();

    let cur_level = filter_level.read().clone();
    let cur_q = query.read().to_lowercase();

    let filtered: Vec<Scenario> = scenarios
        .into_iter()
        .filter(|s| cur_level == "All" || s.level.eq_ignore_ascii_case(&cur_level))
        .filter(|s| {
            cur_q.is_empty()
                || s.title_ja.to_lowercase().contains(&cur_q)
                || s.en.to_lowercase().contains(&cur_q)
                || s.goal.to_lowercase().contains(&cur_q)
        })
        .collect();

    rsx! {
        input {
            class: "input",
            placeholder: "Filter scenarios...",
            value: "{query}",
            oninput: move |e| query.set(e.value()),
        }
        div { class: "pill-row",
            button {
                class: if cur_level == "All" { "filter-pill active" } else { "filter-pill" },
                onclick: move |_| filter_level.set("All".to_owned()),
                "All"
            }
            for lvl in tiers {
                {
                    let lvl_click = lvl.clone();
                    rsx! {
                        button {
                            class: if cur_level == lvl { "filter-pill active" } else { "filter-pill" },
                            onclick: move |_| filter_level.set(lvl_click.clone()),
                            "{lvl}"
                        }
                    }
                }
            }
        }

        button {
            class: "btn",
            onclick: move |_| state.create_session("Free chat".to_owned(), None),
            "Free Talk (No Scenario)"
        }

        for sc in filtered {
            {
                let sc_pick = sc.clone();
                let title = if sc.title_ja.is_empty() {
                    sc.en.clone()
                } else {
                    sc.title_ja.clone()
                };
                rsx! {
                    div { key: "sc-{sc.id}-{sc.en}", class: "card",
                        div { class: "row space-between",
                            strong { "{title}" }
                            span { class: "tool-badge", "{sc.level}" }
                        }
                        div { class: "muted", "{sc.en}" }
                        if !sc.goal.is_empty() {
                            div { class: "muted", "Goal: {sc.goal}" }
                        }
                        button {
                            class: "btn btn-primary btn-sm",
                            onclick: move |_| {
                                let t = if sc_pick.title_ja.is_empty() {
                                    sc_pick.en.clone()
                                } else {
                                    sc_pick.title_ja.clone()
                                };
                                state.create_session(t, Some(sc_pick.clone()));
                            },
                            "Start Roleplay"
                        }
                    }
                }
            }
        }
    }
}

#[component]
fn ProgressModal(mut state: AppState) -> Element {
    let sub = *state.progress_sub.read();

    rsx! {
        div { class: "pill-row",
            button {
                class: if sub == ProgressSubTab::Overview { "filter-pill active" } else { "filter-pill" },
                onclick: move |_| {
                    state.progress_sub.set(ProgressSubTab::Overview);
                    state.refresh_progress();
                    state.refresh_grammar_milestones();
                    state.refresh_pair_notes();
                },
                "Overview"
            }
            button {
                class: if sub == ProgressSubTab::Units { "filter-pill active" } else { "filter-pill" },
                onclick: move |_| {
                    state.progress_sub.set(ProgressSubTab::Units);
                    state.refresh_curriculum_units();
                },
                "Units"
            }
            button {
                class: if sub == ProgressSubTab::Script { "filter-pill active" } else { "filter-pill" },
                onclick: move |_| {
                    state.progress_sub.set(ProgressSubTab::Script);
                    let grp = state.script_group.read().clone();
                    state.refresh_script_deck(grp);
                },
                "Script"
            }
            button {
                class: if sub == ProgressSubTab::Mistakes { "filter-pill active" } else { "filter-pill" },
                onclick: move |_| {
                    state.progress_sub.set(ProgressSubTab::Mistakes);
                    state.refresh_mistakes();
                },
                "Mistakes"
            }
            button {
                class: if sub == ProgressSubTab::Journal { "filter-pill active" } else { "filter-pill" },
                onclick: move |_| {
                    state.progress_sub.set(ProgressSubTab::Journal);
                    state.refresh_journal();
                },
                "Journal"
            }
        }

        match sub {
            ProgressSubTab::Overview => rsx! { ProgressOverviewSection { state } },
            ProgressSubTab::Units => rsx! { ProgressUnitsSection { state } },
            ProgressSubTab::Script => rsx! { ProgressScriptSection { state } },
            ProgressSubTab::Mistakes => rsx! { ProgressMistakesSection { state } },
            ProgressSubTab::Journal => rsx! { ProgressJournalSection { state } },
        }
    }
}

#[component]
fn ProgressUnitsSection(mut state: AppState) -> Element {
    let units = state.curriculum_units.read().clone();
    let loading = *state.curriculum_loading.read();

    rsx! {
        div { class: "row space-between",
            div { class: "section-title", "Guided Unit Path ({units.len()})" }
            button {
                class: "btn btn-sm",
                disabled: loading,
                onclick: move |_| state.refresh_curriculum_units(),
                if loading { "Loading..." } else { "Refresh" }
            }
        }
        if loading && units.is_empty() {
            div { class: "muted", "Loading curriculum units..." }
        } else if units.is_empty() {
            div { class: "muted", "No curriculum units available for this language yet." }
        } else {
            for unit in units {
                {
                    let pct = unit.progress_pct.clamp(0.0, 100.0);
                    let pct_i = pct.round() as i64;
                    let known_vocab = unit.vocab.iter().filter(|v| v.known).count();
                    let mastered_gram = unit
                        .grammar
                        .iter()
                        .filter(|g| g.status == "mastered")
                        .count();
                    let card_cls = if unit.unlocked { "card" } else { "card unit-locked" };
                    rsx! {
                        div { key: "unit-{unit.id}-{unit.unit_number}", class: "{card_cls}",
                            div { class: "row space-between",
                                div { class: "row-wrap",
                                    span { class: "rank-badge", "U{unit.unit_number}" }
                                    strong { "{unit.title}" }
                                }
                                span {
                                    class: if unit.unlocked { "milestone-badge mastered" } else { "milestone-badge not-started" },
                                    if unit.unlocked { "Unlocked" } else { "Locked" }
                                }
                            }
                            if !unit.subtitle.is_empty() {
                                div { class: "muted", "{unit.subtitle}" }
                            }
                            div { class: "immersion-bar-track",
                                div {
                                    class: "immersion-bar-fill",
                                    style: "width: {pct:.1}%;",
                                }
                            }
                            div { class: "row space-between muted",
                                span { "{pct_i}% complete" }
                                span {
                                    if !unit.tier.is_empty() { "{unit.tier} · " } else { "" }
                                    "{known_vocab}/{unit.vocab.len()} vocab · {mastered_gram}/{unit.grammar.len()} grammar"
                                }
                            }
                            if let Some(boss) = &unit.boss_scenario {
                                div { class: "muted", "Boss Roleplay: {boss.title}" }
                            }
                        }
                    }
                }
            }
        }
    }
}

#[component]
fn ProgressScriptSection(mut state: AppState) -> Element {
    let deck = state.script_deck.read().clone();
    let cur_group = state.script_group.read().clone();
    let loading = *state.script_loading.read();
    let quiz = state.script_quiz.read().clone();
    let quiz_idx = *state.script_quiz_index.read();
    let quiz_picked = state.script_quiz_picked.read().clone();
    let (score_ok, score_total) = *state.script_quiz_score.read();

    rsx! {
        div { class: "row space-between",
            div { class: "section-title",
                if let Some(d) = &deck {
                    if d.script_name.is_empty() { "Script Trainer" } else { "{d.script_name} Trainer" }
                } else {
                    "Script / Alphabet Trainer"
                }
            }
            button {
                class: "btn btn-sm btn-primary",
                disabled: loading,
                onclick: move |_| state.start_script_quiz(),
                if loading { "Loading..." } else { "Start Quiz" }
            }
        }

        if let Some(q_resp) = &quiz {
            if let Some(q) = q_resp.questions.get(quiz_idx).cloned() {
                {
                    let total_q = q_resp.questions.len();
                    let is_last = quiz_idx + 1 >= total_q;
                    rsx! {
                        div { class: "card",
                            div { class: "row space-between",
                                div { class: "section-title", "Quiz {quiz_idx + 1} / {total_q} · Score {score_ok}/{score_total}" }
                                button {
                                    class: "btn btn-sm",
                                    onclick: move |_| state.script_quiz.set(None),
                                    "Close Quiz"
                                }
                            }
                            div { class: "script-quiz-char", "{q.char_str}" }
                            if !q.prompt.is_empty() {
                                div { class: "muted", "{q.prompt}" }
                            }
                            div { class: "script-options-grid",
                                for opt in q.options.iter() {
                                    {
                                        let opt_val = opt.clone();
                                        let ch_val = q.char_str.clone();
                                        let ans_val = q.answer.clone();
                                        let btn_cls = match &quiz_picked {
                                            Some(p) if opt == &q.answer => "btn btn-good",
                                            Some(p) if p == opt && opt != &q.answer => "btn btn-danger",
                                            _ => "btn",
                                        };
                                        rsx! {
                                            button {
                                                key: "sqopt-{quiz_idx}-{opt}",
                                                class: "{btn_cls}",
                                                disabled: quiz_picked.is_some(),
                                                onclick: move |_| state.answer_script_quiz(
                                                    ch_val.clone(),
                                                    opt_val.clone(),
                                                    ans_val.clone(),
                                                ),
                                                "{opt}"
                                            }
                                        }
                                    }
                                }
                            }
                            if let Some(picked) = &quiz_picked {
                                {
                                    let right = picked == &q.answer;
                                    let cls = if right { "hvpt-verdict-good" } else { "hvpt-verdict-bad" };
                                    rsx! {
                                        div { class: "{cls}",
                                            if right { "Correct! {q.char_str} = {q.answer}" } else { "Answer: {q.char_str} = {q.answer}" }
                                        }
                                        if !q.example.is_empty() {
                                            div { class: "muted", "Example: {q.example}" }
                                        }
                                        button {
                                            class: "btn btn-primary",
                                            onclick: move |_| {
                                                if is_last {
                                                    state.script_quiz.set(None);
                                                } else {
                                                    state.script_quiz_index.set(quiz_idx + 1);
                                                    state.script_quiz_picked.set(None);
                                                }
                                            },
                                            if is_last { "Finish Quiz" } else { "Next Question" }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        if let Some(d) = &deck {
            if !d.groups.is_empty() {
                div { class: "pill-row",
                    button {
                        class: if cur_group.is_none() { "filter-pill active" } else { "filter-pill" },
                        onclick: move |_| state.refresh_script_deck(None),
                        "All"
                    }
                    for g in d.groups.iter() {
                        {
                            let g_click = g.clone();
                            let active = cur_group.as_deref() == Some(g.as_str());
                            rsx! {
                                button {
                                    key: "sg-{g}",
                                    class: if active { "filter-pill active" } else { "filter-pill" },
                                    onclick: move |_| state.refresh_script_deck(Some(g_click.clone())),
                                    "{g}"
                                }
                            }
                        }
                    }
                }
            }

            if d.items.is_empty() {
                div { class: "muted", "No script characters available for this language." }
            } else {
                div { class: "script-grid",
                    for (idx, item) in d.items.iter().enumerate() {
                        {
                            let cls = if item.mastered {
                                "script-cell mastered"
                            } else {
                                "script-cell"
                            };
                            let speak_ch = item.char_str.clone();
                            rsx! {
                                button {
                                    key: "scell-{idx}-{item.char_str}",
                                    class: "{cls}",
                                    onclick: move |_| state.play_tts(speak_ch.clone(), None, 0.85),
                                    span { class: "script-char", "{item.char_str}" }
                                    span { class: "script-rom", "{item.romanization}" }
                                }
                            }
                        }
                    }
                }
            }
        } else if loading {
            div { class: "muted", "Loading script deck..." }
        } else {
            div { class: "muted", "No script deck loaded." }
        }
    }
}

#[component]
fn ProgressMistakesSection(mut state: AppState) -> Element {
    let mistakes = state.mistakes.read().clone();
    let loading = *state.mistakes_loading.read();

    rsx! {
        div { class: "row space-between",
            div { class: "section-title", "Mistake Notebook ({mistakes.len()})" }
            button {
                class: "btn btn-sm",
                disabled: loading,
                onclick: move |_| state.refresh_mistakes(),
                if loading { "Loading..." } else { "Refresh" }
            }
        }
        if loading && mistakes.is_empty() {
            div { class: "muted", "Loading mistakes..." }
        } else if mistakes.is_empty() {
            div { class: "muted", "No saved mistakes yet. Corrections from chat and journal will appear here." }
        } else {
            for m in mistakes {
                {
                    let toggle_id = m.id.clone();
                    let del_id = m.id.clone();
                    rsx! {
                        div { key: "mist-{m.id}", class: "card",
                            div { class: "row space-between",
                                if !m.category.is_empty() {
                                    span { class: "tool-badge", "{m.category}" }
                                } else {
                                    span { class: "tool-badge", "correction" }
                                }
                                span {
                                    class: if m.mastered { "milestone-badge mastered" } else { "milestone-badge practiced" },
                                    if m.mastered { "Mastered" } else { "Active" }
                                }
                            }
                            div { class: "mistake-diff",
                                div { class: "mistake-bad", "{m.user_said}" }
                                div { class: "mistake-good", "→ {m.natural_phrasing}" }
                            }
                            if !m.explanation.is_empty() {
                                div { class: "muted", "{m.explanation}" }
                            }
                            div { class: "row",
                                button {
                                    class: if m.mastered { "btn btn-sm" } else { "btn btn-sm btn-good" },
                                    onclick: move |_| state.toggle_mistake(toggle_id.clone()),
                                    if m.mastered { "Mark Active" } else { "Mark Mastered" }
                                }
                                button {
                                    class: "btn btn-sm btn-danger",
                                    onclick: move |_| state.delete_mistake(del_id.clone()),
                                    "Del"
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

#[component]
fn ProgressJournalSection(mut state: AppState) -> Element {
    let mut prompt_input = use_signal(String::new);
    let mut text_input = use_signal(String::new);
    let entries = state.journal_entries.read().clone();
    let loading = *state.journal_loading.read();
    let checking = *state.journal_checking.read();
    let error = state.journal_error.read().clone();
    let latest = state.journal_latest.read().clone();

    rsx! {
        div { class: "card",
            div { class: "section-title", "Writing & Journal Coach" }
            input {
                class: "input",
                placeholder: "Optional prompt/topic (e.g. My weekend)...",
                value: "{prompt_input}",
                oninput: move |e| prompt_input.set(e.value()),
            }
            textarea {
                class: "textarea",
                placeholder: "Write a few sentences in your target language...",
                value: "{text_input}",
                oninput: move |e| text_input.set(e.value()),
            }
            button {
                class: "btn btn-primary",
                disabled: checking || text_input.read().trim().is_empty(),
                onclick: move |_| {
                    let p = prompt_input.read().clone();
                    let t = text_input.read().clone();
                    if !t.trim().is_empty() {
                        text_input.set(String::new());
                        state.check_journal(p, t);
                    }
                },
                if checking { "Checking Writing..." } else { "Check Writing" }
            }
            if let Some(err) = &error {
                div { class: "error-banner", "{err}" }
            }
            if let Some(entry) = &latest {
                div { class: "card-subtle note-item",
                    div { class: "section-title", "Corrected Version" }
                    div { class: "mistake-good", "{entry.corrected_text}" }
                    if let Some(summary) = entry
                        .feedback
                        .as_str()
                        .or_else(|| entry.feedback.get("summary").and_then(|x| x.as_str()))
                        .or_else(|| entry.feedback.get("comment").and_then(|x| x.as_str()))
                    {
                        if !summary.is_empty() {
                            div { class: "tip-box", "{summary}" }
                        }
                    }
                }
            }
        }

        div { class: "row space-between",
            div { class: "section-title", "Past Entries ({entries.len()})" }
            button {
                class: "btn btn-sm",
                disabled: loading,
                onclick: move |_| state.refresh_journal(),
                if loading { "Loading..." } else { "Refresh" }
            }
        }
        if entries.is_empty() {
            div { class: "muted", "No journal entries yet." }
        } else {
            for entry in entries {
                div { key: "jentry-{entry.id}", class: "card",
                    if !entry.prompt.is_empty() {
                        div { class: "section-title", "{entry.prompt}" }
                    }
                    div { class: "muted", "You wrote: {entry.user_text}" }
                    if !entry.corrected_text.is_empty() {
                        div { class: "mistake-good", "Corrected: {entry.corrected_text}" }
                    }
                }
            }
        }
    }
}

#[component]
fn ProgressOverviewSection(mut state: AppState) -> Element {
    let prog = state.progress.read().clone();
    let cur_level = state.settings.read().level.clone();
    let tiers = state.active_tiers();
    let pair_notes = state.pair_notes.read().clone();
    let pair_notes_loading = *state.pair_notes_loading.read();
    let src_lang = state.source_lang.read().clone();
    let tgt_lang = state.target_lang.read().clone();
    let mut note_input = use_signal(String::new);
    let mut catchup_input = use_signal(String::new);
    let catchup_pending = *state.catchup_pending.read();
    let catchup_error = state.catchup_error.read().clone();
    let catchup_result = state.catchup_result.read().clone();
    let milestones = state.grammar_milestones.read().clone();
    let milestones_loading = *state.grammar_milestones_loading.read();

    let mut milestone_tiers: Vec<String> = Vec::new();
    for t in &tiers {
        if milestones.iter().any(|m| m.tier.eq_ignore_ascii_case(t)) {
            milestone_tiers.push(t.clone());
        }
    }
    for m in &milestones {
        let t = if m.tier.is_empty() { "General".to_owned() } else { m.tier.clone() };
        if !milestone_tiers.iter().any(|x| x.eq_ignore_ascii_case(&t)) {
            milestone_tiers.push(t);
        }
    }

    rsx! {
        div { class: "card",
            div { class: "section-title", "Target Level" }
            div { class: "pill-row",
                for lvl in tiers {
                    {
                        let lvl_click = lvl.clone();
                        rsx! {
                            button {
                                class: if cur_level == lvl { "filter-pill active" } else { "filter-pill" },
                                onclick: move |_| state.set_level(lvl_click.clone()),
                                "{lvl}"
                            }
                        }
                    }
                }
            }
        }

        div { class: "card",
            div { class: "section-title", "Catch Up with AI" }
            div { class: "muted",
                "Describe your study background to calibrate your level, known vocab, weak spots, and pair notes."
            }
            textarea {
                class: "textarea catchup-textarea",
                placeholder: "e.g. Passed N4, finished Genki II, struggle with keigo...",
                value: "{catchup_input}",
                oninput: move |e| catchup_input.set(e.value()),
            }
            div { class: "row space-between",
                span { class: "muted",
                    if catchup_pending { "Running AI calibration..." } else { "" }
                }
                button {
                    class: "btn btn-primary btn-sm",
                    disabled: catchup_pending || catchup_input.read().trim().is_empty(),
                    onclick: move |_| {
                        let bg = catchup_input.read().trim().to_owned();
                        if !bg.is_empty() {
                            catchup_input.set(String::new());
                            state.catchup_progress(bg);
                        }
                    },
                    if catchup_pending { "Calibrating..." } else { "Calibrate" }
                }
            }
            if let Some(err) = &catchup_error {
                div { class: "error-banner", "{err}" }
            }
            if let Some(res) = &catchup_result {
                div { class: "catchup-result",
                    if !res.level.is_empty() || !res.tool_events.is_empty() {
                        div { class: "tool-badges",
                            if !res.level.is_empty() {
                                span { class: "tool-badge", "Level: {res.level}" }
                            }
                            for (ti, ev) in res.tool_events.iter().enumerate() {
                                span { key: "cu-ev-{ti}", class: "tool-badge",
                                    if ev.label.is_empty() { "{ev.tool}" } else { "{ev.label}" }
                                }
                            }
                        }
                    }
                    if !res.summary.reply.is_empty() {
                        div { "{res.summary.reply}" }
                    }
                    if !res.summary.tip.is_empty() {
                        div { class: "tip-box", "{res.summary.tip}" }
                    }
                }
            }
        }

        if let Some(p) = prog {
            div { class: "card",
                div { class: "section-title", "Vocabulary Stats" }
                div { class: "scorecard-grid",
                    div { class: "scorecard-cell",
                        div { class: "scorecard-num", "{p.vocab.total}" }
                        div { class: "muted", "Total" }
                    }
                    div { class: "scorecard-cell",
                        div { class: "scorecard-num", "{p.vocab.due}" }
                        div { class: "muted", "Due" }
                    }
                    div { class: "scorecard-cell",
                        div { class: "scorecard-num", "{p.vocab.learning}" }
                        div { class: "muted", "Learning" }
                    }
                    div { class: "scorecard-cell",
                        div { class: "scorecard-num", "{p.vocab.mastered}" }
                        div { class: "muted", "Mastered" }
                    }
                }
            }

            div { class: "section-title", "Active Weak Spots" }
            {
                let active: Vec<_> = p.errors.iter().filter(|e| !e.resolved).cloned().collect();
                let resolved: Vec<_> = p.errors.iter().filter(|e| e.resolved).cloned().collect();
                rsx! {
                    if active.is_empty() {
                        div { class: "muted", "No active error patterns logged yet." }
                    }
                    for err in active {
                        {
                            let pat = err.pattern.clone();
                            rsx! {
                                div { key: "err-a-{err.id}-{err.pattern}", class: "card",
                                    div { class: "row space-between",
                                        strong { "{err.pattern}" }
                                        span { class: "tool-badge", "{err.category} ×{err.count}" }
                                    }
                                    if !err.last_example.is_empty() {
                                        div { class: "muted", "Example: {err.last_example}" }
                                    }
                                    if !err.note.is_empty() {
                                        div { class: "muted", "{err.note}" }
                                    }
                                    button {
                                        class: "btn btn-sm btn-good",
                                        onclick: move |_| state.resolve_error_pattern(pat.clone()),
                                        "Mark Resolved"
                                    }
                                }
                            }
                        }
                    }

                    if !resolved.is_empty() {
                        div { class: "section-title", "Resolved ({resolved.len()})" }
                        for err in resolved {
                            div { key: "err-r-{err.id}-{err.pattern}", class: "card-subtle",
                                div { class: "row space-between",
                                    span { "{err.pattern}" }
                                    span { class: "muted", "{err.category}" }
                                }
                            }
                        }
                    }
                }
            }
        } else {
            div { class: "muted", "Loading progress..." }
        }

        div { class: "section-title",
            "Grammar & Can-Do Milestones ({milestones.len()})"
        }
        div { class: "card",
            if milestones_loading {
                div { class: "muted", "Loading grammar milestones..." }
            } else if milestones.is_empty() {
                div { class: "muted", "No grammar milestones available for this language yet." }
            } else {
                for tier_name in milestone_tiers {
                    {
                        let tier_items: Vec<GrammarMilestone> = milestones
                            .iter()
                            .filter(|m| {
                                let mt = if m.tier.is_empty() { "General" } else { m.tier.as_str() };
                                mt.eq_ignore_ascii_case(&tier_name)
                            })
                            .cloned()
                            .collect();
                        rsx! {
                            div { key: "gm-tier-{tier_name}", class: "milestone-tier-group",
                                div { class: "section-title", "{tier_name}" }
                                for gm in tier_items {
                                    {
                                        let pid = gm.pattern_id.clone();
                                        let status = gm.status.clone();
                                        let tier_val = gm.tier.clone();
                                        let (badge_cls, badge_lbl, btn_lbl) = match gm.status.as_str() {
                                            "mastered" => ("milestone-badge mastered", "Mastered", "Reset"),
                                            "practiced" => ("milestone-badge practiced", "Practiced", "Mark Mastered"),
                                            _ => ("milestone-badge not-started", "Not Started", "Mark Practiced"),
                                        };
                                        rsx! {
                                            div { key: "gm-{gm.pattern_id}", class: "card-subtle note-item",
                                                div { class: "row space-between",
                                                    strong { "{gm.title}" }
                                                    span { class: "{badge_cls}", "{badge_lbl}" }
                                                }
                                                if !gm.description.is_empty() {
                                                    div { class: "muted", "{gm.description}" }
                                                }
                                                if !gm.example.is_empty() {
                                                    div { "{gm.example}" }
                                                }
                                                div { class: "row space-between",
                                                    span { class: "muted",
                                                        if gm.practice_count > 0 {
                                                            "Practiced {gm.practice_count}×"
                                                        } else {
                                                            ""
                                                        }
                                                    }
                                                    button {
                                                        class: if gm.status == "practiced" { "btn btn-sm btn-good" } else { "btn btn-sm" },
                                                        onclick: move |_| state.cycle_grammar_milestone(
                                                            pid.clone(),
                                                            status.clone(),
                                                            tier_val.clone(),
                                                        ),
                                                        "{btn_lbl}"
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        div { class: "section-title",
            "Living Pair Notes ({src_lang.to_uppercase()} → {tgt_lang.to_uppercase()}, {pair_notes.len()})"
        }
        div { class: "card",
            div { class: "row",
                input {
                    class: "input flex-1",
                    placeholder: "Add a personal note for this language pair...",
                    value: "{note_input}",
                    oninput: move |e| note_input.set(e.value()),
                    onkeydown: move |e| {
                        if e.key() == Key::Enter {
                            let txt = note_input.read().trim().to_owned();
                            if !txt.is_empty() {
                                note_input.set(String::new());
                                state.save_pair_note("custom".to_owned(), txt);
                            }
                        }
                    },
                }
                button {
                    class: "btn btn-primary btn-sm",
                    disabled: note_input.read().trim().is_empty(),
                    onclick: move |_| {
                        let txt = note_input.read().trim().to_owned();
                        if !txt.is_empty() {
                            note_input.set(String::new());
                            state.save_pair_note("custom".to_owned(), txt);
                        }
                    },
                    "Add"
                }
            }

            if pair_notes_loading {
                div { class: "muted", "Loading pair notes..." }
            } else if pair_notes.is_empty() {
                div { class: "muted", "No living notes for this pair yet." }
            } else {
                for pn in pair_notes {
                    {
                        let note_id = pn.id;
                        let cat_label = pn.category.replace('_', " ");
                        let src_label = if pn.source.is_empty() {
                            "tutor".to_owned()
                        } else {
                            pn.source.clone()
                        };
                        rsx! {
                            div { key: "pnote-{pn.id}", class: "card-subtle note-item",
                                div { class: "row space-between",
                                    div { class: "row",
                                        span { class: "tool-badge", "{cat_label}" }
                                        span { class: "muted", "{src_label}" }
                                    }
                                    button {
                                        class: "btn btn-sm btn-danger",
                                        onclick: move |_| state.delete_pair_note(note_id),
                                        "Del"
                                    }
                                }
                                div { "{pn.note}" }
                            }
                        }
                    }
                }
            }
        }
    }
}

#[component]
fn SettingsModal(mut state: AppState) -> Element {
    let init_s = state.settings.read().clone();
    let init_llm = state.llm_config.read().clone();
    let init_tts = state.tts_config.read().clone();

    let mut server_url = use_signal(move || init_s.server_url);
    let mut api_token = use_signal(move || init_s.api_token);
    let mut voice = use_signal(move || init_s.voice);
    let mut autoplay = use_signal(move || init_s.autoplay);

    let mut llm_preset = use_signal(move || init_llm.preset);
    let mut llm_base_url = use_signal(move || init_llm.base_url);
    let mut llm_model = use_signal(move || init_llm.model);
    let mut llm_api_key = use_signal(String::new);

    let mut tts_backend = use_signal(move || {
        if init_tts.backend.is_empty() {
            "kokoro".to_owned()
        } else {
            init_tts.backend
        }
    });
    let mut tts_base_url = use_signal(move || init_tts.base_url);
    let mut tts_model = use_signal(move || init_tts.model);
    let mut tts_voice = use_signal(move || init_tts.voice);
    let mut tts_api_key = use_signal(String::new);

    let presets_map = state.llm_config.read().presets.clone();
    let has_key = state.llm_config.read().has_api_key;
    let tts_backends_map = state.tts_config.read().backends.clone();
    let tts_has_key = state.tts_config.read().has_api_key;
    let packs = state.packs.read().clone();
    let cur_source_lang = state.source_lang.read().clone();
    let cur_target_lang = state.target_lang.read().clone();
    let voices = state.active_voices();

    let auth_status = state.auth_status.read().clone();
    let auth_loading = *state.auth_loading.read();
    let auth_error = state.auth_error.read().clone();
    let auth_invites = state.auth_invites.read().clone();
    let mut auth_username = use_signal(String::new);
    let mut auth_password = use_signal(String::new);
    let mut auth_invite_input = use_signal(String::new);

    let dictionaries = state.dictionaries.read().clone();
    let dicts_loading = *state.dictionaries_loading.read();
    let dict_action_lang = state.dict_action_lang.read().clone();

    let is_logged_in = auth_status
        .as_ref()
        .map(|a| a.authenticated && a.user.is_some())
        .unwrap_or(false);
    let is_admin = auth_status
        .as_ref()
        .and_then(|a| a.user.as_ref())
        .map(|u| u.is_admin)
        .unwrap_or(false);
    let signup_mode = auth_status
        .as_ref()
        .map(|a| a.signup_mode.clone())
        .unwrap_or_else(|| "open".to_owned());

    rsx! {
        div { class: "card",
            div { class: "row space-between",
                div { class: "section-title", "Account" }
                button {
                    class: "btn btn-sm",
                    onclick: move |_| state.refresh_auth_status(),
                    "Refresh"
                }
            }
            if is_logged_in {
                if let Some(user) = auth_status.as_ref().and_then(|a| a.user.as_ref()) {
                    div { class: "row space-between",
                        div { class: "row-wrap",
                            strong { "{user.username}" }
                            if user.is_admin {
                                span { class: "tool-badge", "Admin" }
                            }
                        }
                        button {
                            class: "btn btn-sm btn-danger",
                            disabled: auth_loading,
                            onclick: move |_| {
                                state.auth_logout();
                                api_token.set(String::new());
                            },
                            if auth_loading { "Signing out..." } else { "Sign Out" }
                        }
                    }
                    div { class: "muted", "Synced with your Kotoba server account." }
                }
            } else {
                div { class: "muted",
                    "Sign in or register to sync your vocabulary, sessions, and progress across devices."
                }
                label { class: "field-label", "Username" }
                input {
                    class: "input",
                    placeholder: "username",
                    value: "{auth_username}",
                    oninput: move |e| auth_username.set(e.value()),
                }
                label { class: "field-label", "Password" }
                input {
                    class: "input",
                    r#type: "password",
                    placeholder: "password",
                    value: "{auth_password}",
                    oninput: move |e| auth_password.set(e.value()),
                }
                if signup_mode == "invite" {
                    label { class: "field-label", "Invite Code" }
                    input {
                        class: "input",
                        placeholder: "Invite code (required to register)",
                        value: "{auth_invite_input}",
                        oninput: move |e| auth_invite_input.set(e.value()),
                    }
                }
                if let Some(err) = &auth_error {
                    div { class: "error-banner", "{err}" }
                }
                div { class: "row",
                    button {
                        class: "btn btn-primary flex-1",
                        disabled: auth_loading || auth_username.read().trim().is_empty() || auth_password.read().is_empty(),
                        onclick: move |_| {
                            let u = auth_username.read().clone();
                            let p = auth_password.read().clone();
                            state.auth_login(u, p);
                            auth_password.set(String::new());
                        },
                        if auth_loading { "Signing in..." } else { "Sign In" }
                    }
                    if signup_mode != "closed" {
                        button {
                            class: "btn flex-1",
                            disabled: auth_loading || auth_username.read().trim().is_empty() || auth_password.read().is_empty(),
                            onclick: move |_| {
                                let u = auth_username.read().clone();
                                let p = auth_password.read().clone();
                                let inv = auth_invite_input.read().clone();
                                state.auth_register(u, p, inv);
                                auth_password.set(String::new());
                            },
                            "Register"
                        }
                    }
                }
            }
        }

        if is_admin {
            div { class: "card",
                div { class: "section-title", "Admin Controls" }
                label { class: "field-label", "Signup Mode" }
                div { class: "pill-row",
                    for (mode_id, mode_lbl) in [("open", "Open"), ("invite", "Invite"), ("closed", "Closed")] {
                        button {
                            key: "smode-{mode_id}",
                            class: if signup_mode == mode_id { "filter-pill active" } else { "filter-pill" },
                            onclick: move |_| state.auth_set_signup_mode(mode_id.to_owned()),
                            "{mode_lbl}"
                        }
                    }
                }
                div { class: "row space-between",
                    span { class: "field-label", "Active Invite Codes ({auth_invites.len()})" }
                    button {
                        class: "btn btn-sm btn-primary",
                        onclick: move |_| state.auth_create_invite(),
                        "+ New Invite Code"
                    }
                }
                if auth_invites.is_empty() {
                    div { class: "muted", "No active invite codes." }
                } else {
                    for inv in auth_invites {
                        {
                            let code_del = inv.code.clone();
                            rsx! {
                                div { key: "inv-{inv.code}", class: "card-subtle row space-between",
                                    div {
                                        strong { "{inv.code}" }
                                        div { class: "muted", "Uses: {inv.uses}/{inv.max_uses}" }
                                    }
                                    button {
                                        class: "btn btn-sm btn-danger",
                                        onclick: move |_| state.auth_delete_invite(code_del.clone()),
                                        "Del"
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        div { class: "card",
            div { class: "row space-between",
                div { class: "section-title", "Full Offline Dictionaries" }
                button {
                    class: "btn btn-sm",
                    disabled: dicts_loading,
                    onclick: move |_| state.refresh_dictionaries(),
                    if dicts_loading { "Loading..." } else { "Refresh" }
                }
            }
            if dictionaries.is_empty() {
                div { class: "muted", "Connect to server to manage two-tier offline dictionaries." }
            } else {
                for dict in dictionaries.iter().filter(|d| d.lang == cur_target_lang).chain(
                    dictionaries.iter().filter(|d| d.lang != cur_target_lang).take(4)
                ) {
                    {
                        let lang_code = dict.lang.clone();
                        let lang_del = dict.lang.clone();
                        let is_active_lang = dict.lang == cur_target_lang;
                        let busy = dict_action_lang.as_deref() == Some(dict.lang.as_str()) || dict.installing;
                        let size_mb = dict.full_size_bytes as f64 / (1024.0 * 1024.0);
                        rsx! {
                            div { key: "dict-st-{dict.lang}", class: "card-subtle note-item",
                                div { class: "row space-between",
                                    div { class: "row-wrap",
                                        strong { "{dict.lang.to_uppercase()}" }
                                        if is_active_lang {
                                            span { class: "tool-badge", "Active" }
                                        }
                                        if dict.full_installed {
                                            span { class: "milestone-badge mastered", "Full Installed" }
                                        }
                                    }
                                    if dict.full_installed {
                                        button {
                                            class: "btn btn-sm btn-danger",
                                            disabled: busy,
                                            onclick: move |_| state.delete_full_dictionary(lang_del.clone()),
                                            if busy { "Working..." } else { "Delete" }
                                        }
                                    } else {
                                        button {
                                            class: "btn btn-sm btn-primary",
                                            disabled: busy,
                                            onclick: move |_| state.install_full_dictionary(lang_code.clone()),
                                            if busy { "Installing..." } else { "Install Full" }
                                        }
                                    }
                                }
                                div { class: "muted",
                                    "Common: {dict.common_count} · Full: {dict.full_count}"
                                    if dict.full_size_bytes > 0 {
                                        " ({size_mb:.1} MB)"
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        div { class: "card",
            div { class: "section-title", "Onboarding & Setup" }
            div { class: "muted",
                "Re-run the first-run setup wizard to change language pair, proficiency tier, or AI calibration."
            }
            button {
                class: "btn",
                onclick: move |_| {
                    state.refresh_packs();
                    state.modal.set(Some(Modal::Onboarding));
                },
                "Open Onboarding Wizard"
            }
        }

        div { class: "card",
            div { class: "section-title", "Server & Audio" }

            label { class: "field-label", "Server URL" }
            input {
                class: "input",
                value: "{server_url}",
                placeholder: "http://192.168.1.10:18472",
                oninput: move |e| server_url.set(e.value()),
            }

            label { class: "field-label", "API Bearer Token (optional)" }
            input {
                class: "input",
                r#type: "password",
                value: "{api_token}",
                placeholder: "Bearer token",
                oninput: move |e| api_token.set(e.value()),
            }

            label { class: "field-label", "Tutor Voice" }
            div { class: "pill-row",
                for (id, label) in voices {
                    {
                        let id_click = id.clone();
                        rsx! {
                            button {
                                class: if *voice.read() == id { "filter-pill active" } else { "filter-pill" },
                                onclick: move |_| voice.set(id_click.clone()),
                                "{label}"
                            }
                        }
                    }
                }
            }

            div { class: "row space-between",
                span { "Autoplay Tutor Audio" }
                button {
                    class: if *autoplay.read() { "filter-pill active" } else { "filter-pill" },
                    onclick: move |_| {
                        let cur = *autoplay.read();
                        autoplay.set(!cur);
                    },
                    if *autoplay.read() { "On" } else { "Off" }
                }
            }

            button {
                class: "btn btn-primary",
                onclick: move |_| {
                    {
                        let mut s = state.settings.write();
                        s.server_url = server_url.read().trim().to_owned();
                        s.api_token = api_token.read().trim().to_owned();
                        s.voice = voice.read().clone();
                        s.autoplay = *autoplay.read();
                        let _ = save_settings(&s);
                    }
                    state.status_notice.set(Some("Connection settings saved.".to_owned()));
                    state.bootstrap();
                },
                "Save Connection Settings"
            }
        }

        div { class: "card",
            div { class: "section-title", "Language Pair" }
            if packs.is_empty() {
                div { class: "muted", "Connect to the server to load language packs." }
            } else {
                div { class: "muted",
                    "Source ({cur_source_lang.to_uppercase()}) → Target ({cur_target_lang.to_uppercase()})"
                }
                label { class: "field-label", "Native / Source Language" }
                div { class: "pill-row",
                    for pack in packs.iter() {
                        {
                            let code = pack.code.clone();
                            let tgt = cur_target_lang.clone();
                            let label = if pack.english_name.is_empty() {
                                pack.code.to_uppercase()
                            } else {
                                format!("{} ({})", pack.english_name, pack.code)
                            };
                            rsx! {
                                button {
                                    key: "src-{pack.code}",
                                    class: if cur_source_lang == pack.code { "filter-pill active" } else { "filter-pill" },
                                    onclick: move |_| state.set_language_pair(code.clone(), tgt.clone()),
                                    "{label}"
                                }
                            }
                        }
                    }
                }

                label { class: "field-label", "Learning / Target Language" }
                div { class: "pill-row",
                    for pack in packs.iter() {
                        {
                            let src = cur_source_lang.clone();
                            let code = pack.code.clone();
                            let label = if pack.native_name.is_empty() {
                                pack.english_name.clone()
                            } else {
                                format!("{} · {}", pack.native_name, pack.english_name)
                            };
                            rsx! {
                                button {
                                    key: "tgt-{pack.code}",
                                    class: if cur_target_lang == pack.code { "filter-pill active" } else { "filter-pill" },
                                    onclick: move |_| state.set_language_pair(src.clone(), code.clone()),
                                    "{label}"
                                }
                            }
                        }
                    }
                }
            }
        }

        div { class: "card",
            div { class: "section-title", "TTS Backend (/api/config/tts)" }

            div { class: "pill-row",
                for (key, label) in TTS_BACKEND_ORDER {
                    {
                        let b_map = tts_backends_map.clone();
                        rsx! {
                            button {
                                class: if *tts_backend.read() == key { "filter-pill active" } else { "filter-pill" },
                                onclick: move |_| {
                                    tts_backend.set(key.to_owned());
                                    if let Some(meta) = b_map.get(key) {
                                        tts_base_url.set(meta.default_url.clone());
                                        if !meta.default_model.is_empty() {
                                            tts_model.set(meta.default_model.clone());
                                        }
                                        if !meta.default_voice.is_empty() {
                                            tts_voice.set(meta.default_voice.clone());
                                        }
                                    }
                                },
                                "{label}"
                            }
                        }
                    }
                }
            }

            if let Some(meta) = tts_backends_map.get(tts_backend.read().as_str()) {
                if !meta.notes.is_empty() {
                    div { class: "muted", "{meta.notes}" }
                }
            }

            label { class: "field-label", "TTS Base URL" }
            input {
                class: "input",
                value: "{tts_base_url}",
                placeholder: "http://127.0.0.1:8880/v1 (blank for local Kokoro)",
                oninput: move |e| tts_base_url.set(e.value()),
            }

            label { class: "field-label", "TTS Model" }
            input {
                class: "input",
                value: "{tts_model}",
                placeholder: "hexgrad/Kokoro-82M",
                oninput: move |e| tts_model.set(e.value()),
            }

            label { class: "field-label", "TTS Voice" }
            input {
                class: "input",
                value: "{tts_voice}",
                placeholder: "jf_alpha",
                oninput: move |e| tts_voice.set(e.value()),
            }

            label { class: "field-label",
                if tts_has_key { "TTS API Key (leave blank to keep existing)" } else { "TTS API Key (optional)" }
            }
            input {
                class: "input",
                r#type: "password",
                value: "{tts_api_key}",
                placeholder: "sk-...",
                oninput: move |e| tts_api_key.set(e.value()),
            }

            button {
                class: "btn btn-primary",
                onclick: move |_| {
                    let key_opt = {
                        let k = tts_api_key.read().trim().to_owned();
                        if k.is_empty() { None } else { Some(k) }
                    };
                    state.save_tts_config(
                        tts_backend.read().clone(),
                        tts_base_url.read().trim().to_owned(),
                        tts_model.read().trim().to_owned(),
                        tts_voice.read().trim().to_owned(),
                        key_opt,
                    );
                    tts_api_key.set(String::new());
                },
                "Save TTS Config"
            }
        }

        div { class: "card",
            div { class: "section-title", "BYO-LLM Backend (/api/config/llm)" }

            div { class: "pill-row",
                for (key, label) in LLM_PRESET_ORDER {
                    {
                        let p_map = presets_map.clone();
                        rsx! {
                            button {
                                class: if *llm_preset.read() == key { "filter-pill active" } else { "filter-pill" },
                                onclick: move |_| {
                                    llm_preset.set(key.to_owned());
                                    if let Some(p) = p_map.get(key) {
                                        if !p.base_url.is_empty() {
                                            llm_base_url.set(p.base_url.clone());
                                        }
                                        if !p.model.is_empty() {
                                            llm_model.set(p.model.clone());
                                        }
                                    }
                                },
                                "{label}"
                            }
                        }
                    }
                }
            }

            label { class: "field-label", "LLM Base URL" }
            input {
                class: "input",
                value: "{llm_base_url}",
                placeholder: "http://127.0.0.1:8088/v1",
                oninput: move |e| llm_base_url.set(e.value()),
            }

            label { class: "field-label", "Model" }
            input {
                class: "input",
                value: "{llm_model}",
                placeholder: "kotoba",
                oninput: move |e| llm_model.set(e.value()),
            }

            label { class: "field-label",
                if has_key { "API Key (leave blank to keep existing)" } else { "API Key" }
            }
            input {
                class: "input",
                r#type: "password",
                value: "{llm_api_key}",
                placeholder: "sk-...",
                oninput: move |e| llm_api_key.set(e.value()),
            }

            button {
                class: "btn btn-primary",
                onclick: move |_| {
                    let key_opt = {
                        let k = llm_api_key.read().trim().to_owned();
                        if k.is_empty() { None } else { Some(k) }
                    };
                    state.save_llm_config(
                        llm_preset.read().clone(),
                        llm_base_url.read().trim().to_owned(),
                        llm_model.read().trim().to_owned(),
                        key_opt,
                    );
                    llm_api_key.set(String::new());
                },
                "Save LLM Config"
            }
        }
    }
}
