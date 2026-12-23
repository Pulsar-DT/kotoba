//! Pure helpers shared by clients and unit tests.

use serde_json::{Value, json};

use crate::content::JLPT_LEVELS;
use crate::models::{ChatItem, PronResult, SessionDetail, TeacherMsg};

pub fn as_str(v: &Value, key: &str) -> String {
    v.get(key).and_then(|x| x.as_str()).unwrap_or("").to_owned()
}

pub fn pron_from_report(report: &Value) -> Option<PronResult> {
    if !report.is_object() {
        return None;
    }
    serde_json::from_value::<PronResult>(report.clone()).ok()
}

pub fn teacher_from_value(v: &Value) -> TeacherMsg {
    let mut msg: TeacherMsg = serde_json::from_value(v.clone()).unwrap_or_default();
    if msg.assistant_json.is_empty() {
        msg.assistant_json = compact_teacher_json(&msg);
    }
    msg
}

pub fn compact_teacher_json(m: &TeacherMsg) -> String {
    let corrections: Vec<Value> = m
        .corrections
        .iter()
        .map(|c| json!({"you_said": c.you_said, "better": c.better, "why": c.why}))
        .collect();
    json!({
        "reply": m.reply,
        "translation": m.translation,
        "corrections": corrections,
        "tip": m.tip
    })
    .to_string()
}

pub fn greeting() -> TeacherMsg {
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

pub fn mostly_japanese(text: &str) -> bool {
    let jp = text
        .chars()
        .filter(|c| matches!(*c as u32, 0x3040..=0x30ff | 0x3400..=0x4dbf | 0x4e00..=0x9fff))
        .count();
    let latin = text.chars().filter(|c| c.is_ascii_alphabetic()).count();
    jp >= 2 && latin <= jp
}

pub fn display_issue_kind(kind: &str) -> String {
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

pub fn next_jlpt_level(current: &str) -> &'static str {
    let upper = current.trim().to_uppercase();
    let idx = JLPT_LEVELS.iter().position(|&l| l == upper).unwrap_or(0);
    JLPT_LEVELS[(idx + 1) % JLPT_LEVELS.len()]
}

pub fn session_detail_to_chat_items(detail: &SessionDetail) -> Vec<ChatItem> {
    let mut items = Vec::with_capacity(detail.messages.len());
    for m in &detail.messages {
        if m.role == "user" {
            let text = m
                .content
                .as_str()
                .map(str::to_owned)
                .unwrap_or_else(|| m.content.to_string());
            if let Some(pron) = m.pronunciation.clone() {
                items.push(ChatItem::UserVoice { text, report: Some(pron) });
            } else {
                items.push(ChatItem::User(text));
            }
        } else if m.role == "assistant" {
            let mut msg = if m.content.is_object() {
                teacher_from_value(&m.content)
            } else {
                let text = m.content.as_str().unwrap_or("").to_owned();
                TeacherMsg { reply: text, ..Default::default() }
            };
            if msg.tool_events.is_empty() && !m.tool_badges.is_empty() {
                msg.tool_events = m.tool_badges.clone();
            }
            items.push(ChatItem::Teacher(msg));
        }
    }
    items
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::{ClientAction, SessionMessage, ToolEvent};
    use crate::state::{PronunciationState, ReadingState, TranslatorState, VocabState};

    #[test]
    fn mostly_japanese_detects_kana_and_kanji() {
        assert!(mostly_japanese("こんにちは"));
        assert!(mostly_japanese("日本語を勉強しています。"));
        assert!(!mostly_japanese("Hello"));
        assert!(!mostly_japanese("a"));
    }

    #[test]
    fn display_issue_kind_is_human_readable() {
        assert_eq!(display_issue_kind("long_vowel"), "LONG VOWEL");
        assert_eq!(display_issue_kind("sokuon"), "SMALL っ");
        assert_eq!(display_issue_kind("unknown_kind"), "UNKNOWN KIND");
    }

    #[test]
    fn compact_teacher_json_omits_server_fields() {
        let msg = TeacherMsg {
            reply: "はい".into(),
            translation: "Yes".into(),
            tip: "".into(),
            ..Default::default()
        };
        let v: Value = serde_json::from_str(&compact_teacher_json(&msg)).unwrap();
        assert_eq!(v["reply"], "はい");
        assert!(v.get("reading").is_none());
        assert!(v.get("audio_wav_b64").is_none());
    }

    #[test]
    fn next_jlpt_level_cycles_n5_to_n1() {
        assert_eq!(next_jlpt_level("N5"), "N4");
        assert_eq!(next_jlpt_level("N4"), "N3");
        assert_eq!(next_jlpt_level("N3"), "N2");
        assert_eq!(next_jlpt_level("N2"), "N1");
        assert_eq!(next_jlpt_level("N1"), "N5");
        assert_eq!(next_jlpt_level("unknown"), "N4");
    }

    #[test]
    fn parse_client_actions_covers_all_variants() {
        let raw = vec![
            json!({"type": "start_drill", "drill_type": "pronunciation", "targets": ["おばあさん", "おじいさん"], "reading": "おばあさん", "romaji": "obāsan", "reps": 3, "focus": "long vowel"}),
            json!({"type": "start_scenario", "scenario": {"id": 2, "title_ja": "カフェで", "en": "At a cafe", "level": "N5", "register": "polite"}}),
            json!({"type": "start_free_talk", "topic": "travel"}),
            json!({"type": "set_level", "level": "N3"}),
            json!({"type": "play_audio", "text": "こんにちは", "voice": "jf_alpha", "speed": 0.85, "audio_wav_b64": "AAAA", "audio_ms": 420}),
            json!({"type": "advance_drill_item", "target": "がっこう", "reading": "がっこう", "romaji": "gakkō", "focus_hint": "hold っ"}),
            json!({"type": "repeat_drill_item", "slow_speed": 0.75, "cue": "Pause cleanly before k"}),
            json!({"type": "set_reading_passage", "title": "朝の散歩", "passage": "朝、公園を歩きます。", "reading": "あさ、こうえんをあるきます。", "translation": "In the morning, I walk in the park.", "target_vocab": ["公園"], "focus": "pace"}),
            json!({"type": "highlight_reading_segment", "segment": "公園を", "issue": "long vowel", "cue": "Stretch こう"}),
            json!({"type": "next_translation_prompt", "direction": "en_to_ja", "source_text": "I want coffee.", "reference_translation": "コーヒーが飲みたいです。", "listening_only": true}),
            json!({"type": "grade_translation", "accuracy": 90, "naturalness": 85, "missing_nuances": ["politeness"], "better_translation": "コーヒーをいただきたいです。"}),
            json!({"type": "next_vocab_card", "word": "食べる", "prompt_style": "produce_ja"}),
            json!({"type": "end_drill", "summary": "Great job!"}),
            json!({"type": "unknown_future_action"}),
        ];

        let parsed = ClientAction::parse_all(&raw);
        assert_eq!(parsed.len(), 13);

        let mut pron = PronunciationState::default();
        assert!(pron.apply_action(&parsed[0]));
        assert_eq!(pron.target, "おばあさん");
        assert_eq!(pron.queue.len(), 2);
        assert!(pron.apply_action(&parsed[5]));
        assert_eq!(pron.target, "がっこう");
        assert!(pron.apply_action(&parsed[6]));
        assert_eq!(pron.repeat_cue, "Pause cleanly before k");

        let mut reading = ReadingState::default();
        assert!(reading.apply_action(&parsed[7]));
        assert_eq!(reading.passage.as_ref().unwrap().title, "朝の散歩");
        assert!(reading.apply_action(&parsed[8]));
        assert_eq!(reading.highlight.as_ref().unwrap().segment, "公園を");

        let mut trans = TranslatorState::default();
        assert!(trans.apply_action(&parsed[9]));
        assert!(trans.listening_only);
        assert_eq!(trans.prompt.as_ref().unwrap().source_text, "I want coffee.");
        assert!(trans.apply_action(&parsed[10]));
        assert_eq!(trans.grade.as_ref().unwrap().accuracy, 90);

        let mut vocab = VocabState::default();
        assert!(vocab.apply_action(&parsed[11]));
        assert!(vocab.review_mode);
        assert_eq!(vocab.prompt_style, "produce_ja");
    }

    #[test]
    fn session_detail_converts_to_chat_items() {
        let detail = SessionDetail {
            id: "s-1".into(),
            title: "Free chat".into(),
            messages: vec![
                SessionMessage {
                    id: 1,
                    role: "user".into(),
                    content: json!("こんにちは"),
                    ..Default::default()
                },
                SessionMessage {
                    id: 2,
                    role: "assistant".into(),
                    content: json!({"reply": "こんにちは！", "translation": "Hello!"}),
                    tool_badges: vec![ToolEvent {
                        tool: "add_vocab".into(),
                        label: "Added こんにちは".into(),
                    }],
                    ..Default::default()
                },
            ],
            ..Default::default()
        };
        let items = session_detail_to_chat_items(&detail);
        assert_eq!(items.len(), 2);
        match &items[1] {
            ChatItem::Teacher(t) => {
                assert_eq!(t.reply, "こんにちは！");
                assert_eq!(t.tool_events.len(), 1);
            }
            _ => panic!("expected Teacher item"),
        }
    }
}
