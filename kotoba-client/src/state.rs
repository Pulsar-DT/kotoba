//! Pure renderer-agnostic practice state structs with ClientAction helpers.

use crate::content::PHRASES;
use crate::models::{
    ClientAction, PronResult, ReadingHighlight, ReadingPassage, TranslationGrade,
    TranslationPrompt, VocabCard, VocabCounts,
};

/// State for the Pronunciation Drill sub-mode.
#[derive(Debug, Clone)]
pub struct PronunciationState {
    pub queue: Vec<(String, String, String)>,
    pub queue_index: usize,
    pub target: String,
    pub reading: String,
    pub romaji: String,
    pub focus_hint: String,
    pub repeat_cue: String,
    pub slow_speed: f32,
    pub result: Option<PronResult>,
    pub error: Option<String>,
    pub pending: bool,
    pub tts_pending: bool,
    pub phrase_index: usize,
}

impl Default for PronunciationState {
    fn default() -> Self {
        let (t, r, ro) = PHRASES[0];
        Self {
            queue: Vec::new(),
            queue_index: 0,
            target: t.to_owned(),
            reading: r.to_owned(),
            romaji: ro.to_owned(),
            focus_hint: String::new(),
            repeat_cue: String::new(),
            slow_speed: 0.85,
            result: None,
            error: None,
            pending: false,
            tts_pending: false,
            phrase_index: 0,
        }
    }
}

impl PronunciationState {
    pub fn set_target(&mut self, target: String, reading: String, romaji: String) {
        self.target = target;
        self.reading = reading;
        self.romaji = romaji;
        self.repeat_cue.clear();
        self.result = None;
        self.error = None;
    }

    pub fn set_queue(
        &mut self,
        targets: Vec<String>,
        first_reading: String,
        first_romaji: String,
        focus: String,
    ) {
        self.queue = targets
            .into_iter()
            .enumerate()
            .map(|(i, t)| {
                if i == 0 {
                    (t, first_reading.clone(), first_romaji.clone())
                } else {
                    (t, String::new(), String::new())
                }
            })
            .collect();
        self.queue_index = 0;
        self.focus_hint = focus;
        self.repeat_cue.clear();
        self.result = None;
        self.error = None;
        if let Some((t, r, ro)) = self.queue.first().cloned() {
            self.target = t;
            self.reading = r;
            self.romaji = ro;
        }
    }

    /// Advance through the active tutor queue if present, otherwise cycle built-in PHRASES.
    pub fn next_item(&mut self) {
        self.result = None;
        self.error = None;
        self.repeat_cue.clear();
        if !self.queue.is_empty() && self.queue_index + 1 < self.queue.len() {
            self.queue_index += 1;
            let (t, r, ro) = self.queue[self.queue_index].clone();
            self.target = t;
            self.reading = r;
            self.romaji = ro;
        } else {
            self.queue.clear();
            self.queue_index = 0;
            self.focus_hint.clear();
            self.phrase_index = (self.phrase_index + 1) % PHRASES.len();
            let (t, r, ro) = PHRASES[self.phrase_index];
            self.target = t.to_owned();
            self.reading = r.to_owned();
            self.romaji = ro.to_owned();
        }
    }

    /// Apply pronunciation-relevant client actions. Returns true if handled.
    pub fn apply_action(&mut self, action: &ClientAction) -> bool {
        match action {
            ClientAction::StartDrill {
                drill_type,
                targets,
                reading,
                romaji,
                focus,
                ..
            } if drill_type == "pronunciation" => {
                if !targets.is_empty() {
                    self.set_queue(
                        targets.clone(),
                        reading.clone(),
                        romaji.clone(),
                        focus.clone(),
                    );
                } else if !focus.is_empty() {
                    self.focus_hint = focus.clone();
                }
                true
            }
            ClientAction::AdvanceDrillItem {
                target,
                reading,
                romaji,
                focus_hint,
            } => {
                if !target.is_empty() {
                    self.set_target(target.clone(), reading.clone(), romaji.clone());
                }
                if !focus_hint.is_empty() {
                    self.focus_hint = focus_hint.clone();
                }
                true
            }
            ClientAction::RepeatDrillItem { slow_speed, cue } => {
                self.slow_speed = *slow_speed;
                self.repeat_cue = cue.clone();
                true
            }
            _ => false,
        }
    }
}

/// State for the Reading Aloud sub-mode.
#[derive(Debug, Clone)]
pub struct ReadingState {
    pub passage: Option<ReadingPassage>,
    pub show_furigana: bool,
    pub show_translation: bool,
    pub highlight: Option<ReadingHighlight>,
    pub transcript: String,
    pub pronunciation: Option<PronResult>,
    pub coach_reply: String,
    pub coach_tip: String,
    pub pending: bool,
    pub generating: bool,
    pub error: Option<String>,
}

impl Default for ReadingState {
    fn default() -> Self {
        Self {
            passage: None,
            show_furigana: true,
            show_translation: false,
            highlight: None,
            transcript: String::new(),
            pronunciation: None,
            coach_reply: String::new(),
            coach_tip: String::new(),
            pending: false,
            generating: false,
            error: None,
        }
    }
}

impl ReadingState {
    pub fn set_passage(&mut self, passage: ReadingPassage) {
        self.passage = Some(passage);
        self.highlight = None;
        self.transcript.clear();
        self.pronunciation = None;
        self.coach_reply.clear();
        self.coach_tip.clear();
        self.error = None;
    }

    pub fn apply_action(&mut self, action: &ClientAction) -> bool {
        match action {
            ClientAction::StartDrill {
                drill_type,
                title,
                passage,
                reading,
                translation,
                target_vocab,
                focus,
                ..
            } if drill_type == "reading" => {
                if !passage.is_empty() {
                    self.set_passage(ReadingPassage {
                        title: if title.is_empty() {
                            "Reading Practice".to_owned()
                        } else {
                            title.clone()
                        },
                        passage: passage.clone(),
                        reading: reading.clone(),
                        translation: translation.clone(),
                        target_vocab: target_vocab.clone(),
                        focus: focus.clone(),
                    });
                }
                true
            }
            ClientAction::SetReadingPassage(p) => {
                self.set_passage(p.clone());
                true
            }
            ClientAction::HighlightReadingSegment(h) => {
                self.highlight = Some(h.clone());
                true
            }
            _ => false,
        }
    }
}

/// State for the Live Translator sub-mode.
#[derive(Debug, Clone)]
pub struct TranslatorState {
    pub direction: String,
    pub listening_only: bool,
    pub prompt: Option<TranslationPrompt>,
    pub queue: Vec<TranslationPrompt>,
    pub queue_index: usize,
    pub transcript: String,
    pub grade: Option<TranslationGrade>,
    pub pronunciation: Option<PronResult>,
    pub coach_reply: String,
    pub coach_tip: String,
    pub pending: bool,
    pub generating: bool,
    pub error: Option<String>,
}

impl Default for TranslatorState {
    fn default() -> Self {
        Self {
            direction: "en_to_ja".to_owned(),
            listening_only: false,
            prompt: None,
            queue: Vec::new(),
            queue_index: 0,
            transcript: String::new(),
            grade: None,
            pronunciation: None,
            coach_reply: String::new(),
            coach_tip: String::new(),
            pending: false,
            generating: false,
            error: None,
        }
    }
}

impl TranslatorState {
    pub fn toggle_direction(&mut self) {
        self.direction = if self.direction == "en_to_ja" {
            "ja_to_en".to_owned()
        } else {
            "en_to_ja".to_owned()
        };
    }

    pub fn toggle_listening_only(&mut self) {
        self.listening_only = !self.listening_only;
        if let Some(p) = &mut self.prompt {
            p.listening_only = self.listening_only;
        }
    }

    pub fn set_prompt(&mut self, mut prompt: TranslationPrompt) {
        if prompt.direction.is_empty() {
            prompt.direction = self.direction.clone();
        } else {
            self.direction = prompt.direction.clone();
        }
        self.listening_only = prompt.listening_only;
        self.prompt = Some(prompt);
        self.transcript.clear();
        self.grade = None;
        self.pronunciation = None;
        self.coach_reply.clear();
        self.coach_tip.clear();
        self.error = None;
    }

    pub fn apply_action(&mut self, action: &ClientAction) -> bool {
        match action {
            ClientAction::StartDrill {
                drill_type,
                direction,
                listening_only,
                items,
                ..
            } if drill_type == "translation" => {
                if !direction.is_empty() {
                    self.direction = direction.clone();
                }
                self.listening_only = *listening_only;
                self.queue = items.clone();
                self.queue_index = 0;
                if let Some(first) = self.queue.first().cloned() {
                    let mut first = first;
                    first.listening_only = *listening_only;
                    if first.direction.is_empty() {
                        first.direction = self.direction.clone();
                    }
                    self.set_prompt(first);
                }
                true
            }
            ClientAction::NextTranslationPrompt(p) => {
                self.set_prompt(p.clone());
                true
            }
            ClientAction::GradeTranslation(g) => {
                self.grade = Some(g.clone());
                true
            }
            _ => false,
        }
    }
}

/// State for the Vocab & SRS Review tab.
#[derive(Debug, Clone)]
pub struct VocabState {
    pub cards: Vec<VocabCard>,
    pub counts: VocabCounts,
    pub filter_status: String,
    pub search_query: String,
    pub review_mode: bool,
    pub review_queue: Vec<VocabCard>,
    pub review_index: usize,
    pub reveal_answer: bool,
    pub prompt_style: String,
    pub loading: bool,
    pub error: Option<String>,
}

impl Default for VocabState {
    fn default() -> Self {
        Self {
            cards: Vec::new(),
            counts: VocabCounts::default(),
            filter_status: "all".to_owned(),
            search_query: String::new(),
            review_mode: false,
            review_queue: Vec::new(),
            review_index: 0,
            reveal_answer: false,
            prompt_style: "meaning".to_owned(),
            loading: false,
            error: None,
        }
    }
}

impl VocabState {
    pub fn current_review_card(&self) -> Option<&VocabCard> {
        self.review_queue.get(self.review_index)
    }

    pub fn start_review(&mut self, due_cards: Vec<VocabCard>) {
        self.review_queue = due_cards;
        self.review_index = 0;
        self.reveal_answer = false;
        self.review_mode = true;
        self.error = None;
    }

    pub fn advance_review(&mut self) {
        self.reveal_answer = false;
        if self.review_index + 1 < self.review_queue.len() {
            self.review_index += 1;
        } else {
            self.review_queue.clear();
            self.review_index = 0;
            self.review_mode = false;
        }
    }

    pub fn apply_action(&mut self, action: &ClientAction) -> bool {
        match action {
            ClientAction::StartDrill { drill_type, .. } if drill_type == "vocab_review" => {
                self.review_mode = true;
                self.reveal_answer = false;
                true
            }
            ClientAction::NextVocabCard {
                word,
                prompt_style,
                card,
            } => {
                self.review_mode = true;
                self.reveal_answer = false;
                if !prompt_style.is_empty() {
                    self.prompt_style = prompt_style.clone();
                }
                if let Some(c) = card.clone() {
                    self.review_queue = vec![c];
                    self.review_index = 0;
                } else if let Some(pos) = self.cards.iter().position(|c| c.word == *word) {
                    self.review_queue = vec![self.cards[pos].clone()];
                    self.review_index = 0;
                }
                true
            }
            _ => false,
        }
    }
}
