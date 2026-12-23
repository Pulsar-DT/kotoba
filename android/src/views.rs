//! Modular Dioxus mobile views and modal sheets for Kotoba.

use dioxus::prelude::*;
use kotoba_client::content::{LLM_PRESET_ORDER, TTS_BACKEND_ORDER, WELCOME_PROMPTS};
use kotoba_client::helpers::{display_issue_kind, mostly_japanese};
use kotoba_client::models::{
    ChatItem, Overlay, PracticeSubMode, PronMora, PronResult, Scenario, TabMode, save_settings,
};

use crate::state::{AppState, RecordingTarget, VocabSubTab};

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
                        state.overlay.set(Some(Overlay::Sessions));
                    },
                    "Sessions"
                }
                button {
                    class: "icon-btn",
                    onclick: move |_| {
                        state.refresh_progress();
                        state.refresh_pair_notes();
                        state.overlay.set(Some(Overlay::Progress));
                    },
                    "Progress"
                }
                button {
                    class: "icon-btn",
                    onclick: move |_| {
                        state.refresh_llm_config();
                        state.refresh_packs();
                        state.refresh_tts_config();
                        state.overlay.set(Some(Overlay::Settings));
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
                onclick: move |_| state.tab.set(TabMode::Practice),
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
            div { class: "chat-banner",
                div { class: "flex-1",
                    div { class: "section-title", "Active Mode" }
                    div { "{banner_label}" }
                }
                button {
                    class: "btn btn-sm",
                    onclick: move |_| {
                        state.refresh_scenarios();
                        state.overlay.set(Some(Overlay::Scenarios));
                    },
                    "Scenarios"
                }
                button {
                    class: "btn btn-sm",
                    onclick: move |_| state.create_session("Free chat".to_owned(), None),
                    "New"
                }
            }

            div { class: "row space-between",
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
                            let audio_b64 = msg.audio_wav_b64.clone();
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
                                    div { class: "row",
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
                    onclick: move |_| state.practice_sub.set(PracticeSubMode::Reading),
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

    rsx! {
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

fn render_pron_result(result: &PronResult) -> Element {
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
            if !result.mora.is_empty() {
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
            textarea {
                class: "textarea",
                placeholder: "Or paste custom Japanese text to read aloud...",
                value: "{custom}",
                oninput: move |e| state.reading_custom_input.set(e.value()),
            }
            if !custom.trim().is_empty() {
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

        if let Some(err) = &r.error {
            div { class: "error-banner", "{err}" }
        }

        if let Some(p) = &r.passage {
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
                div { class: "row",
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
                        class: if recording { "btn btn-recording flex-1" } else { "btn btn-primary flex-1" },
                        disabled: r.pending,
                        onclick: move |_| state.toggle_record(RecordingTarget::Reading),
                        if recording { "Stop & Evaluate" } else if r.pending { "Evaluating..." } else { "Read Aloud" }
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
                                onclick: move |_| state.start_vocab_review(),
                                "Review ({v.counts.due})"
                            }
                        }
                    } else {
                        div {
                            div { class: "section-title", "Pack Frequency Vocab ({target_lang.to_uppercase()})" }
                            div { class: "muted", "{pack_total} matching words" }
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
                                        state.refresh_pack_vocab();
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
                                    state.refresh_pack_vocab();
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

                if let Some(err) = &v.error {
                    div { class: "error-banner", "{err}" }
                }

                if vocab_sub == VocabSubTab::Pack {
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
// Modal Sheets (Sessions, Scenarios, Progress, Settings)
// ---------------------------------------------------------------------------

#[component]
pub fn ModalSheet(mut state: AppState) -> Element {
    let Some(ov) = *state.overlay.read() else {
        return rsx! {};
    };

    let title = match ov {
        Overlay::Sessions => "Sessions",
        Overlay::Scenarios => "Roleplay Scenarios",
        Overlay::Progress => "Learner Progress",
        Overlay::Settings => "Settings",
    };

    rsx! {
        div {
            class: "modal-backdrop",
            onclick: move |_| state.overlay.set(None),
            div {
                class: "modal-sheet",
                onclick: move |e| e.stop_propagation(),
                div { class: "modal-header",
                    span { class: "modal-title", "{title}" }
                    button {
                        class: "btn btn-sm",
                        onclick: move |_| state.overlay.set(None),
                        "Close"
                    }
                }
                div { class: "modal-body",
                    match ov {
                        Overlay::Sessions => rsx! { SessionsModal { state } },
                        Overlay::Scenarios => rsx! { ScenariosModal { state } },
                        Overlay::Progress => rsx! { ProgressModal { state } },
                        Overlay::Settings => rsx! { SettingsModal { state } },
                    }
                }
            }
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
                                    state.overlay.set(None);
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

    rsx! {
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
