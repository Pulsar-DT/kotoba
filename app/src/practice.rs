//! Practice tab: Pronunciation Drill, Reading Aloud, and Live Translator.

use denial_look::INSET;
use denial_look_gpui::{Icon, chip, color, control_fill, icon, island, solid};
use gpui::{Context, Div, FontWeight, Stateful, div, prelude::*, px, relative};
use kotoba_client::helpers::display_issue_kind;
use kotoba_client::models::{PracticeSubMode, PronResult, ReadingPassage};

use crate::{Kotoba, LookupSource, RecordTarget};

impl Kotoba {
    pub(crate) fn render_practice(
        &self,
        top_y: f32,
        content_w: f32,
        content_h: f32,
        cx: &mut Context<Self>,
    ) -> Stateful<Div> {
        let max_w = (content_w * 0.96).clamp(240.0, 660.0);
        let mut col = div()
            .w_full()
            .flex()
            .flex_col()
            .items_center()
            .gap(px(10.))
            .py(px(4.))
            .pb(px(20.));

        // Sub-mode switcher: Pronunciation | Reading | Translator
        let sub_bar = div()
            .w_full()
            .max_w(px(max_w))
            .flex()
            .items_center()
            .justify_center()
            .gap(px(6.))
            .flex_wrap()
            .child(self.pill_button(
                "kotoba-sub-pron",
                "Pronunciation",
                self.practice_sub == PracticeSubMode::Pronunciation,
                cx,
                |this, window, cx| this.open_practice(PracticeSubMode::Pronunciation, window, cx),
            ))
            .child(self.pill_button(
                "kotoba-sub-reading",
                "Reading",
                self.practice_sub == PracticeSubMode::Reading,
                cx,
                |this, window, cx| this.open_practice(PracticeSubMode::Reading, window, cx),
            ))
            .child(self.pill_button(
                "kotoba-sub-translator",
                "Translator",
                self.practice_sub == PracticeSubMode::Translator,
                cx,
                |this, window, cx| this.open_practice(PracticeSubMode::Translator, window, cx),
            ));
        col = col.child(sub_bar);

        match self.practice_sub {
            PracticeSubMode::Pronunciation => col = self.append_pronunciation(col, max_w, cx),
            PracticeSubMode::Reading => col = self.append_reading(col, max_w, cx),
            PracticeSubMode::Translator => col = self.append_translator(col, max_w, cx),
        }

        div()
            .id("kotoba-practice-scroll")
            .absolute()
            .left(px(self.col_x() + INSET))
            .right(px(self.col_x() + INSET))
            .top(px(top_y))
            .h(px(content_h))
            .overflow_y_scroll()
            .track_scroll(&self.practice_scroll)
            .child(div().w_full().flex().justify_center().px(px(4.)).child(col))
    }

    fn practice_mic(&self, id: &'static str, target: RecordTarget, recording: bool, cx: &mut Context<Self>) -> Div {
        let bg = if recording { self.danger() } else { self.accent() };
        let fg = if recording { solid(0xFFFFFF) } else { self.on_accent() };
        let ring = if recording {
            color(0xD2453B, 0.20)
        } else {
            color(self.look.accent, 0.16)
        };
        div().flex().justify_center().py(px(6.)).child(
            div()
                .id(id)
                .size(px(104.))
                .rounded_full()
                .flex()
                .items_center()
                .justify_center()
                .bg(ring)
                .cursor_pointer()
                .on_click(cx.listener(move |this, _: &gpui::ClickEvent, _window, cx| {
                    this.toggle_recording(target, cx)
                }))
                .child(
                    div()
                        .size(px(84.))
                        .rounded_full()
                        .bg(bg)
                        .flex()
                        .items_center()
                        .justify_center()
                        .child(icon(Icon::Mic, px(36.), fg)),
                ),
        )
    }

    // --------------------------------------------------- Pronunciation Drill

    fn append_pronunciation(&self, mut col: Div, max_w: f32, cx: &mut Context<Self>) -> Div {
        let recording_here =
            self.recording.is_some() && self.record_target == Some(RecordTarget::Pronunciation);

        // Target card
        let mut target_card = island(&self.look)
            .w_full()
            .max_w(px(max_w))
            .p(px(15.))
            .flex()
            .flex_col()
            .gap(px(8.));

        let queue_label = if !self.pron.queue.is_empty() {
            format!("DRILL {}/{}", self.pron.queue_index + 1, self.pron.queue.len())
        } else {
            "READ ALOUD".to_owned()
        };

        target_card = target_card.child(
            div()
                .flex()
                .items_center()
                .justify_between()
                .gap(px(8.))
                .flex_wrap()
                .child(
                    div()
                        .px(px(8.))
                        .py(px(3.))
                        .rounded_full()
                        .bg(color(self.look.accent, 0.16))
                        .text_size(px(10.5))
                        .font_weight(FontWeight::BOLD)
                        .text_color(self.accent_text())
                        .child(queue_label),
                )
                .child(
                    div()
                        .flex()
                        .items_center()
                        .gap(px(5.))
                        .child(self.pill_button("kotoba-next-phrase", "Another", false, cx, |this, _, cx| {
                            if this.recording.is_none() && !this.pron.pending {
                                this.pron.next_item();
                                cx.notify();
                            }
                        }))
                        .child(self.pill_button(
                            "kotoba-hear-phrase",
                            if self.tts_pending { "Loading…" } else { "Hear it" },
                            false,
                            cx,
                            |this, _, cx| {
                                let t = this.pron.target.clone();
                                let spd = this.pron.slow_speed;
                                this.play_tts_text(t, spd, "ja", cx);
                            },
                        )),
                ),
        );

        target_card = target_card.child(
            div()
                .text_size(px(22.))
                .font_weight(FontWeight::SEMIBOLD)
                .line_height(relative(1.4))
                .text_color(self.ink())
                .child(self.pron.target.clone()),
        );
        if !self.pron.reading.is_empty() {
            target_card = target_card.child(
                div()
                    .text_size(px(14.))
                    .text_color(self.secondary())
                    .child(self.pron.reading.clone()),
            );
        }
        if !self.pron.romaji.is_empty() {
            target_card = target_card.child(
                div()
                    .text_size(px(13.))
                    .text_color(self.secondary())
                    .child(self.pron.romaji.clone()),
            );
        }
        if !self.pron.focus_hint.is_empty() {
            target_card = target_card.child(
                div()
                    .px(px(10.))
                    .py(px(6.))
                    .rounded(px(10.))
                    .bg(color(self.look.accent, 0.12))
                    .text_size(px(12.5))
                    .text_color(self.accent_text())
                    .child(format!("Focus: {}", self.pron.focus_hint)),
            );
        }
        if !self.pron.repeat_cue.is_empty() {
            target_card = target_card.child(
                div()
                    .px(px(10.))
                    .py(px(6.))
                    .rounded(px(10.))
                    .bg(self.warn_color().opacity(0.16))
                    .text_size(px(12.5))
                    .text_color(self.warn_color())
                    .child(format!("Retry cue: {}", self.pron.repeat_cue)),
            );
        }

        // Custom target input row
        target_card = target_card.child(
            div()
                .flex()
                .items_center()
                .gap(px(6.))
                .pt(px(4.))
                .child(
                    div()
                        .flex_1()
                        .min_w(px(0.))
                        .h(px(44.))
                        .px(px(10.))
                        .rounded(px(12.))
                        .bg(control_fill(&self.look))
                        .flex()
                        .items_center()
                        .text_color(self.ink())
                        .child(self.pron_custom_input.clone()),
                )
                .child(self.pill_button("kotoba-pron-use-custom", "Use", false, cx, |this, _, cx| {
                    this.apply_custom_pron_target(cx);
                })),
        );

        col = col.child(target_card);

        // Top Weak Sounds card
        if !self.weak_phonemes.is_empty() {
            let mut wp_box = island(&self.look)
                .w_full()
                .max_w(px(max_w))
                .p(px(12.))
                .flex()
                .flex_col()
                .gap(px(8.))
                .child(
                    div()
                        .flex()
                        .items_center()
                        .justify_between()
                        .child(
                            div()
                                .text_size(px(11.5))
                                .font_weight(FontWeight::BOLD)
                                .text_color(self.warn_color())
                                .child("TOP WEAK SOUNDS"),
                        )
                        .child(
                            div()
                                .text_size(px(11.))
                                .text_color(self.secondary())
                                .child("Tap to focus next drill"),
                        ),
                );
            let mut wp_row = div().flex().flex_wrap().gap(px(6.));
            for (idx, wp) in self.weak_phonemes.iter().take(6).enumerate() {
                let err_pct = (wp.error_rate * 100.0).round() as i64;
                let phoneme_label = wp.phoneme.clone();
                let focus_msg = format!("Focus on sound /{} / ({}% error rate)", wp.phoneme, err_pct);
                wp_row = wp_row.child(self.pill_button(
                    ("kotoba-weak-ph", idx),
                    format!("{} · {}% err", phoneme_label, err_pct),
                    self.pron.focus_hint.contains(&wp.phoneme),
                    cx,
                    move |this, _, cx| {
                        this.pron.focus_hint = focus_msg.clone();
                        cx.notify();
                    },
                ));
            }
            wp_box = wp_box.child(wp_row);
            col = col.child(wp_box);
        }

        // Compact Minimal Pairs drill strip (up to 6 pairs) + HVPT Quiz button
        if !self.minimal_pairs.is_empty() {
            let mut mp_box = island(&self.look)
                .w_full()
                .max_w(px(max_w))
                .p(px(12.))
                .flex()
                .flex_col()
                .gap(px(8.))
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
                                .text_color(self.secondary())
                                .child("MINIMAL PAIRS · TAP TO DRILL CONTRASTS"),
                        )
                        .child(self.pill_button(
                            "kotoba-hvpt-start",
                            if self.hvpt_loading { "Loading…" } else { "HVPT Quiz" },
                            self.hvpt_quiz.is_some(),
                            cx,
                            |this, _, cx| this.start_hvpt_quiz(cx),
                        )),
                );

            let mut pairs_wrap = div().flex().flex_wrap().gap(px(6.));
            for (idx, mp) in self.minimal_pairs.iter().take(6).enumerate() {
                let a_text = mp.a.text.clone();
                let a_reading = mp.a.reading.clone().unwrap_or_default();
                let a_label = match &mp.a.gloss {
                    Some(g) if !g.is_empty() => format!("{} ({g})", mp.a.text),
                    _ => mp.a.text.clone(),
                };
                let b_text = mp.b.text.clone();
                let b_reading = mp.b.reading.clone().unwrap_or_default();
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
                let a_active = self.pron.target == mp.a.text;
                let b_active = self.pron.target == mp.b.text;

                pairs_wrap = pairs_wrap.child(
                    div()
                        .flex()
                        .items_center()
                        .gap(px(4.))
                        .p(px(4.))
                        .rounded(px(12.))
                        .bg(color(self.look.palette.foreground, 0.05))
                        .child(self.pill_button(
                            ("kotoba-mp-a", idx),
                            a_label,
                            a_active,
                            cx,
                            move |this, _, cx| {
                                this.pron.set_target(a_text.clone(), a_reading.clone(), String::new());
                                this.pron.focus_hint = focus_a.clone();
                                cx.notify();
                            },
                        ))
                        .child(
                            div()
                                .text_size(px(11.))
                                .text_color(self.secondary())
                                .child("vs"),
                        )
                        .child(self.pill_button(
                            ("kotoba-mp-b", idx),
                            b_label,
                            b_active,
                            cx,
                            move |this, _, cx| {
                                this.pron.set_target(b_text.clone(), b_reading.clone(), String::new());
                                this.pron.focus_hint = focus_b.clone();
                                cx.notify();
                            },
                        )),
                );
            }
            mp_box = mp_box.child(pairs_wrap);
            col = col.child(mp_box);
        }

        if let Some(err) = &self.hvpt_error {
            col = col.child(self.practice_error_card(max_w, err));
        }

        if let Some(quiz) = &self.hvpt_quiz {
            let a_label = match &quiz.a.gloss {
                Some(g) if !g.is_empty() => format!("A: {} ({g})", quiz.a.text),
                _ => format!("A: {}", quiz.a.text),
            };
            let b_label = match &quiz.b.gloss {
                Some(g) if !g.is_empty() => format!("B: {} ({g})", quiz.b.text),
                _ => format!("B: {}", quiz.b.text),
            };
            let correct_side_obj = if quiz.correct_side == "b" { &quiz.b } else { &quiz.a };
            let replay_b64 = quiz.audio_wav_b64.clone();
            let replay_text = correct_side_obj.text.clone();
            let replay_speed = if quiz.speed > 0.0 { quiz.speed } else { 0.95 };
            let speak_text = correct_side_obj.text.clone();
            let speak_reading = correct_side_obj.reading.clone().unwrap_or_default();
            let speak_focus = if !quiz.contrast_note.is_empty() {
                quiz.contrast_note.clone()
            } else {
                quiz.pattern.replace('_', " ")
            };
            let picked = self.hvpt_picked.clone();
            let is_a_picked = picked.as_deref() == Some("a");
            let is_b_picked = picked.as_deref() == Some("b");

            let mut qcard = island(&self.look)
                .w_full()
                .max_w(px(max_w))
                .p(px(13.))
                .flex()
                .flex_col()
                .gap(px(8.))
                .child(
                    div()
                        .flex()
                        .items_center()
                        .justify_between()
                        .gap(px(6.))
                        .flex_wrap()
                        .child(
                            div()
                                .text_size(px(11.5))
                                .font_weight(FontWeight::BOLD)
                                .text_color(self.accent_text())
                                .child(format!(
                                    "HVPT PERCEPTION QUIZ · {}",
                                    quiz.pattern.replace('_', " ").to_uppercase()
                                )),
                        )
                        .child(
                            div()
                                .flex()
                                .items_center()
                                .gap(px(5.))
                                .child(self.pill_button(
                                    "kotoba-hvpt-replay",
                                    "Replay",
                                    false,
                                    cx,
                                    move |this, _, cx| {
                                        if !replay_b64.is_empty() {
                                            let _ = this.play_b64(&replay_b64);
                                        } else {
                                            this.play_tts_text(replay_text.clone(), replay_speed, "ja", cx);
                                        }
                                    },
                                ))
                                .child(self.pill_button(
                                    "kotoba-hvpt-next",
                                    "Next",
                                    false,
                                    cx,
                                    |this, _, cx| this.start_hvpt_quiz(cx),
                                )),
                        ),
                )
                .child(
                    div()
                        .text_size(px(13.))
                        .text_color(self.secondary())
                        .child("Listen and pick which word you heard:"),
                )
                .child(
                    div()
                        .flex()
                        .items_center()
                        .gap(px(8.))
                        .flex_wrap()
                        .child(self.pill_button(
                            "kotoba-hvpt-pick-a",
                            a_label,
                            is_a_picked,
                            cx,
                            |this, _, cx| {
                                this.hvpt_picked = Some("a".to_owned());
                                cx.notify();
                            },
                        ))
                        .child(self.pill_button(
                            "kotoba-hvpt-pick-b",
                            b_label,
                            is_b_picked,
                            cx,
                            |this, _, cx| {
                                this.hvpt_picked = Some("b".to_owned());
                                cx.notify();
                            },
                        )),
                );

            if let Some(choice) = &picked {
                let right = choice == &quiz.correct_side;
                let tone = if right { self.good_color() } else { self.error_color() };
                let verdict = if right {
                    format!("Correct! It was {}.", correct_side_obj.text)
                } else {
                    format!(
                        "Not quite — it was {} ({}).",
                        quiz.correct_side.to_uppercase(),
                        correct_side_obj.text
                    )
                };
                qcard = qcard.child(
                    div()
                        .px(px(10.))
                        .py(px(7.))
                        .rounded(px(10.))
                        .bg(tone.opacity(0.16))
                        .text_size(px(13.5))
                        .font_weight(FontWeight::SEMIBOLD)
                        .text_color(tone)
                        .child(verdict),
                );
                if !quiz.contrast_note.is_empty() {
                    qcard = qcard.child(
                        div()
                            .text_size(px(13.))
                            .text_color(self.secondary())
                            .child(quiz.contrast_note.clone()),
                    );
                }
                qcard = qcard.child(
                    div().flex().items_center().gap(px(6.)).child(self.pill_button(
                        "kotoba-hvpt-speak-it",
                        "Speak It",
                        true,
                        cx,
                        move |this, _, cx| {
                            this.pron.set_target(
                                speak_text.clone(),
                                speak_reading.clone(),
                                String::new(),
                            );
                            this.pron.focus_hint = speak_focus.clone();
                            cx.notify();
                        },
                    )),
                );
            }

            col = col.child(qcard);
        }

        if let Some(err) = &self.pron.error {
            col = col.child(self.practice_error_card(max_w, err));
        }

        if self.pron.pending {
            col = col.child(self.practice_loading_card(
                max_w,
                "Listening closely…",
                "Checking your sounds, timing, and rhythm.",
            ));
        } else if recording_here {
            col = col.child(self.practice_mic("kotoba-pron-mic", RecordTarget::Pronunciation, true, cx));
            col = col.child(
                div()
                    .text_size(px(14.))
                    .font_weight(FontWeight::MEDIUM)
                    .text_color(self.error_color())
                    .child("Listening… tap the mic again to stop"),
            );
        } else if let Some(res) = &self.pron.result {
            let score = res.score.unwrap_or(0);
            let (band, label) = self.score_band(score);
            let mut score_card = island(&self.look)
                .w_full()
                .max_w(px(max_w))
                .p(px(15.))
                .flex()
                .flex_col()
                .gap(px(9.));
            score_card = score_card.child(
                div()
                    .flex()
                    .items_center()
                    .gap(px(12.))
                    .child(
                        div()
                            .size(px(66.))
                            .flex_none()
                            .rounded_full()
                            .border(px(5.))
                            .border_color(band)
                            .flex()
                            .items_center()
                            .justify_center()
                            .text_size(px(24.))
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
                                        "{} · {:.1} mora/s · {} pause{}",
                                        if res.heard.trim().is_empty() { "no speech recognized" } else { res.heard.trim() },
                                        res.fluency.mora_per_second,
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
                    .unwrap_or_else(|| "Clear pronunciation — keep the same rhythm!".to_owned())
            } else {
                res.coach_reply.clone()
            };
            score_card = score_card
                .child(div().w_full().h(px(1.)).bg(color(self.look.palette.foreground, 0.08)))
                .child(div().text_size(px(14.5)).line_height(relative(1.45)).child(coach));
            if !res.coach_tip.trim().is_empty() {
                score_card = score_card.child(
                    div()
                        .text_size(px(13.))
                        .text_color(self.secondary())
                        .child(format!("Tip: {}", res.coach_tip)),
                );
            }
            score_card = score_card.child(
                div()
                    .flex()
                    .items_center()
                    .gap(px(6.))
                    .flex_wrap()
                    .pt(px(2.))
                    .child(self.pill_button("kotoba-pron-retry", "Try again", true, cx, |this, _, cx| {
                        this.toggle_recording(RecordTarget::Pronunciation, cx)
                    }))
                    .child(self.pill_button("kotoba-pron-hear", "Hear target", false, cx, |this, _, cx| {
                        let t = this.pron.target.clone();
                        let spd = this.pron.slow_speed;
                        this.play_tts_text(t, spd, "ja", cx);
                    }))
                    .when(self.last_pron_audio_b64.is_some(), |el| {
                        el.child(self.pill_button(
                            "kotoba-pron-compare-pitch",
                            if self.pitch_compare_loading {
                                "Comparing…"
                            } else {
                                "Compare Pitch"
                            },
                            self.pitch_compare.is_some(),
                            cx,
                            |this, _, cx| this.run_pitch_compare(cx),
                        ))
                    }),
            );
            col = col.child(score_card);

            if let Some(err) = &self.pitch_compare_error {
                col = col.child(self.practice_error_card(max_w, err));
            }

            if let Some(pc) = &self.pitch_compare {
                col = col.child(self.render_pitch_contour_card(pc, max_w));
            }

            // Acoustic Phoneme & Timing Visualizer
            if let Some(viz) = self.render_phoneme_visualizer(res, max_w) {
                col = col.child(viz);
            }

            // Mora strip
            if !res.mora.is_empty() {
                let mut mora_box = island(&self.look)
                    .w_full()
                    .max_w(px(max_w))
                    .p(px(13.))
                    .flex()
                    .flex_col()
                    .gap(px(8.))
                    .child(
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
                    let mut cell = div()
                        .flex()
                        .flex_col()
                        .items_center()
                        .px(px(7.))
                        .py(px(5.))
                        .min_w(px(38.))
                        .rounded(px(10.))
                        .bg(tone.opacity(0.16));
                    if m.issue.is_some() {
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
                        cell.child(div().text_size(px(16.)).font_weight(FontWeight::SEMIBOLD).child(m.kana.clone()))
                            .child(div().text_size(px(10.)).text_color(self.secondary()).child(sub)),
                    );
                }
                mora_box = mora_box.child(strip);
                col = col.child(mora_box);
            }

            // Issue cards
            for issue in &res.issues {
                let tone = match issue.severity.as_str() {
                    "high" => self.error_color(),
                    "medium" => self.warn_color(),
                    _ => self.accent_text(),
                };
                let mut icard = island(&self.look)
                    .w_full()
                    .max_w(px(max_w))
                    .p(px(13.))
                    .flex()
                    .flex_col()
                    .gap(px(5.));
                let mut head = div().flex().items_center().gap(px(7.)).flex_wrap().child(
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
                if !issue.kana.is_empty() {
                    head = head.child(div().text_size(px(17.)).font_weight(FontWeight::SEMIBOLD).child(issue.kana.clone()));
                }
                icard = icard
                    .child(head)
                    .child(div().text_size(px(13.5)).line_height(relative(1.42)).child(issue.hint.clone()));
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
                .child(self.stat_chip(format!("{:.1} mora/s", res.fluency.mora_per_second)))
                .child(self.stat_chip(format!("mora ≈ {} ms", res.fluency.base_mora_ms)));
            if res.fluency.longest_pause_ms > 0 {
                frow = frow.child(self.stat_chip(format!("longest pause {} ms", res.fluency.longest_pause_ms)));
            }
            col = col.child(frow);
        } else {
            col = col.child(self.practice_mic("kotoba-pron-mic", RecordTarget::Pronunciation, false, cx));
            col = col.child(
                div()
                    .text_size(px(14.))
                    .text_color(self.secondary())
                    .child("Tap the mic, read the sentence aloud, then tap again."),
            );
        }

        col
    }

    // --------------------------------------------------- Reading Aloud

    fn append_reading(&self, mut col: Div, max_w: f32, cx: &mut Context<Self>) -> Div {
        let recording_here =
            self.recording.is_some() && self.record_target == Some(RecordTarget::Reading);

        // Controls card: Generate + Custom text input
        let ctrl = island(&self.look)
            .w_full()
            .max_w(px(max_w))
            .p(px(14.))
            .flex()
            .flex_col()
            .gap(px(8.))
            .child(
                div()
                    .flex()
                    .items_center()
                    .justify_between()
                    .gap(px(6.))
                    .flex_wrap()
                    .child(self.pill_button(
                        "kotoba-reading-gen",
                        if self.reading.generating { "Generating…" } else { "Generate passage" },
                        true,
                        cx,
                        |this, _, cx| this.generate_reading_passage(String::new(), cx),
                    ))
                    .child(
                        div()
                            .flex()
                            .items_center()
                            .gap(px(5.))
                            .child(self.pill_button(
                                "kotoba-reading-furi",
                                if self.reading.show_furigana { "Furigana: On" } else { "Furigana: Off" },
                                self.reading.show_furigana,
                                cx,
                                |this, _, cx| {
                                    this.reading.show_furigana = !this.reading.show_furigana;
                                    cx.notify();
                                },
                            ))
                            .child(self.pill_button(
                                "kotoba-reading-trans",
                                if self.reading.show_translation { "EN: On" } else { "EN: Off" },
                                self.reading.show_translation,
                                cx,
                                |this, _, cx| {
                                    this.reading.show_translation = !this.reading.show_translation;
                                    cx.notify();
                                },
                            )),
                    ),
            )
            .child(
                div()
                    .flex()
                    .items_center()
                    .gap(px(6.))
                    .child(
                        div()
                            .flex_1()
                            .min_w(px(0.))
                            .h(px(46.))
                            .px(px(10.))
                            .rounded(px(12.))
                            .bg(control_fill(&self.look))
                            .flex()
                            .items_center()
                            .text_color(self.ink())
                            .child(self.reading_custom_input.clone()),
                    )
                    .child(self.pill_button("kotoba-reading-use-custom", "Use text", false, cx, |this, _, cx| {
                        let txt = this.reading_custom_input.read(cx).text().trim().to_owned();
                        if !txt.is_empty() {
                            this.reading_custom_input.update(cx, |f, cx| f.clear(cx));
                            this.generate_reading_passage(txt, cx);
                        }
                    }))
                    .child(self.pill_button(
                        "kotoba-reading-analyze-immersion",
                        if self.immersion_loading { "Analyzing…" } else { "Analyze Text (% Known)" },
                        false,
                        cx,
                        |this, _, cx| {
                            let mut txt = this.reading_custom_input.read(cx).text().trim().to_owned();
                            if txt.is_empty() {
                                if let Some(p) = &this.reading.passage {
                                    txt = p.passage.clone();
                                }
                            }
                            if !txt.is_empty() {
                                this.analyze_immersion_text(txt, cx);
                            }
                        },
                    )),
            );
        col = col.child(ctrl);

        if let Some(err) = &self.immersion_error {
            col = col.child(self.practice_error_card(max_w, err));
        }

        if let Some(imm) = &self.immersion_result {
            let pct = imm.known_pct.clamp(0.0, 100.0);
            let new_words = (imm.total_words - imm.known_words - imm.in_deck_words).max(0);
            let src_for_read = self.immersion_source_text.clone();
            let src_for_shadow = self.immersion_source_text.clone();
            let bar_color = if pct >= 85.0 {
                self.good_color()
            } else if pct >= 60.0 {
                self.warn_color()
            } else {
                self.accent()
            };

            let mut icard = island(&self.look)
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
                                .child("IMMERSION · COMPREHENSIBLE INPUT"),
                        )
                        .child(
                            chip(&self.look)
                                .bg(bar_color.opacity(0.18))
                                .text_color(bar_color)
                                .child(format!(
                                    "{:.0}% known · {} in deck · {} new",
                                    pct, imm.in_deck_words, new_words
                                )),
                        ),
                )
                .child(
                    div()
                        .w_full()
                        .h(px(8.))
                        .rounded_full()
                        .bg(color(self.look.palette.foreground, 0.1))
                        .child(
                            div()
                                .h(px(8.))
                                .w(px(((max_w - 28.0) * (pct as f32 / 100.0)).max(6.0)))
                                .rounded_full()
                                .bg(bar_color),
                        ),
                )
                .child(
                    div()
                        .flex()
                        .items_center()
                        .gap(px(6.))
                        .flex_wrap()
                        .child(self.pill_button(
                            "kotoba-immersion-read-aloud",
                            "Read Aloud",
                            true,
                            cx,
                            move |this, _, cx| {
                                if !src_for_read.is_empty() {
                                    this.reading.set_passage(ReadingPassage {
                                        title: "Imported Text".to_owned(),
                                        passage: src_for_read.clone(),
                                        ..Default::default()
                                    });
                                    cx.notify();
                                }
                            },
                        ))
                        .child(self.pill_button(
                            "kotoba-immersion-shadow",
                            "Shadow",
                            false,
                            cx,
                            move |this, _, cx| {
                                if !src_for_shadow.is_empty() {
                                    this.reading.set_passage(ReadingPassage {
                                        title: "Shadowing Text".to_owned(),
                                        passage: src_for_shadow.clone(),
                                        ..Default::default()
                                    });
                                    let lang = this.target_lang.clone();
                                    this.play_tts_text(src_for_shadow.clone(), 0.88, &lang, cx);
                                }
                            },
                        ))
                        .child(self.pill_button(
                            "kotoba-immersion-save-lib",
                            if self.library_saving { "Saving…" } else { "Save to Library" },
                            false,
                            cx,
                            |this, _, cx| this.save_immersion_to_library(cx),
                        )),
                );

            if !imm.recommended_vocab.is_empty() {
                icard = icard.child(
                    div()
                        .pt(px(2.))
                        .text_size(px(11.))
                        .font_weight(FontWeight::BOLD)
                        .text_color(self.secondary())
                        .child(format!(
                            "i+1 RECOMMENDED UNKNOWN WORDS ({})",
                            imm.recommended_vocab.len()
                        )),
                );
                for (i, item) in imm.recommended_vocab.iter().take(8).enumerate() {
                    let item_add = item.clone();
                    let already_added = self.pack_vocab_added.contains(&item.word)
                        || self.vocab.cards.iter().any(|c| c.word == item.word);
                    icard = icard.child(
                        div()
                            .p(px(9.))
                            .rounded(px(11.))
                            .bg(control_fill(&self.look))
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
                                    .child(
                                        div()
                                            .flex()
                                            .items_baseline()
                                            .gap(px(6.))
                                            .child(
                                                div()
                                                    .text_size(px(15.))
                                                    .font_weight(FontWeight::SEMIBOLD)
                                                    .child(item.word.clone()),
                                            )
                                            .child(
                                                div()
                                                    .text_size(px(12.))
                                                    .text_color(self.secondary())
                                                    .child(item.reading.clone()),
                                            ),
                                    )
                                    .child(
                                        div()
                                            .text_size(px(12.5))
                                            .text_color(self.secondary())
                                            .child(item.meaning.clone()),
                                    ),
                            )
                            .child(self.pill_button(
                                ("kotoba-imm-add", i),
                                if already_added { "Added" } else { "+ Deck" },
                                !already_added,
                                cx,
                                move |this, _, cx| {
                                    if !already_added {
                                        this.add_pack_vocab_to_deck(item_add.clone(), cx);
                                    }
                                },
                            )),
                    );
                }
            }

            col = col.child(icard);
        }

        if let Some(err) = &self.reading.error {
            col = col.child(self.practice_error_card(max_w, err));
        }

        if let Some(p) = &self.reading.passage {
            let mut pcard = island(&self.look)
                .w_full()
                .max_w(px(max_w))
                .p(px(15.))
                .flex()
                .flex_col()
                .gap(px(8.))
                .child(
                    div()
                        .flex()
                        .items_center()
                        .justify_between()
                        .gap(px(8.))
                        .child(div().text_size(px(16.)).font_weight(FontWeight::SEMIBOLD).child(p.title.clone()))
                        .child(
                            div()
                                .flex()
                                .items_center()
                                .gap(px(5.))
                                .child(self.pill_button(
                                    "kotoba-reading-lookup",
                                    "Lookup Words",
                                    self.lookup_source == Some(LookupSource::Reading),
                                    cx,
                                    |this, _, cx| {
                                        if let Some(p) = &this.reading.passage {
                                            let txt = p.passage.clone();
                                            this.lookup_words(LookupSource::Reading, txt, cx);
                                        }
                                    },
                                ))
                                .child(self.pill_button(
                                    "kotoba-reading-hear",
                                    if self.tts_pending { "Loading…" } else { "Hear it" },
                                    false,
                                    cx,
                                    |this, _, cx| {
                                        if let Some(p) = &this.reading.passage {
                                            let lang = this.target_lang.clone();
                                            this.play_tts_text(p.passage.clone(), 0.90, &lang, cx);
                                        }
                                    },
                                )),
                        ),
                )
                .child(
                    div()
                        .text_size(px(19.))
                        .line_height(relative(1.55))
                        .text_color(self.ink())
                        .child(p.passage.clone()),
                );
            if self.lookup_source == Some(LookupSource::Reading) {
                pcard = pcard.child(self.render_word_lookup_panel("reading-tok", cx));
            }
            if self.reading.show_furigana && !p.reading.is_empty() {
                pcard = pcard.child(
                    div()
                        .text_size(px(13.5))
                        .line_height(relative(1.45))
                        .text_color(self.secondary())
                        .child(p.reading.clone()),
                );
            }
            if self.reading.show_translation && !p.translation.is_empty() {
                pcard = pcard.child(
                    div()
                        .text_size(px(13.5))
                        .line_height(relative(1.45))
                        .text_color(self.accent_text())
                        .child(p.translation.clone()),
                );
            }
            col = col.child(pcard);

            // Highlighted segment cue
            if let Some(h) = &self.reading.highlight {
                col = col.child(
                    island(&self.look)
                        .w_full()
                        .max_w(px(max_w))
                        .p(px(13.))
                        .flex()
                        .flex_col()
                        .gap(px(4.))
                        .child(
                            div()
                                .text_size(px(11.5))
                                .font_weight(FontWeight::BOLD)
                                .text_color(self.warn_color())
                                .child(format!("FOCUS SEGMENT · {}", h.issue.to_uppercase())),
                        )
                        .child(div().text_size(px(17.)).font_weight(FontWeight::SEMIBOLD).child(h.segment.clone()))
                        .child(div().text_size(px(13.5)).text_color(self.secondary()).child(h.cue.clone())),
                );
            }

            if self.reading.pending {
                col = col.child(self.practice_loading_card(
                    max_w,
                    "Evaluating your reading…",
                    "Checking fluency, pacing, and pronunciation.",
                ));
            } else {
                col = col.child(self.practice_mic("kotoba-reading-mic", RecordTarget::Reading, recording_here, cx));
                col = col.child(
                    div()
                        .text_size(px(13.5))
                        .text_color(if recording_here { self.error_color() } else { self.secondary() })
                        .child(if recording_here {
                            "Recording passage… tap again when finished"
                        } else {
                            "Tap the mic and read the passage aloud"
                        }),
                );
            }

            // Evaluation feedback
            if !self.reading.coach_reply.is_empty() || self.reading.pronunciation.is_some() {
                let mut fcard = island(&self.look)
                    .w_full()
                    .max_w(px(max_w))
                    .p(px(14.))
                    .flex()
                    .flex_col()
                    .gap(px(8.));
                if let Some(pr) = &self.reading.pronunciation {
                    let score = pr.score.unwrap_or(0);
                    let (band, label) = self.score_band(score);
                    fcard = fcard.child(
                        div()
                            .flex()
                            .items_center()
                            .gap(px(10.))
                            .child(
                                div()
                                    .px(px(10.))
                                    .py(px(4.))
                                    .rounded_full()
                                    .bg(band.opacity(0.18))
                                    .text_size(px(16.))
                                    .font_weight(FontWeight::BOLD)
                                    .text_color(band)
                                    .child(format!("{score}")),
                            )
                            .child(div().text_size(px(14.)).font_weight(FontWeight::SEMIBOLD).text_color(band).child(label))
                            .child(self.stat_chip(format!("{:.1} mora/s", pr.fluency.mora_per_second)))
                            .child(self.stat_chip(format!("{} pauses", pr.fluency.pause_count))),
                    );
                }
                if !self.reading.coach_reply.is_empty() {
                    fcard = fcard.child(
                        div()
                            .text_size(px(14.))
                            .line_height(relative(1.45))
                            .child(self.reading.coach_reply.clone()),
                    );
                }
                if !self.reading.coach_tip.is_empty() {
                    fcard = fcard.child(
                        div()
                            .text_size(px(13.))
                            .text_color(self.secondary())
                            .child(format!("Tip: {}", self.reading.coach_tip)),
                    );
                }
                col = col.child(fcard);
                if let Some(pr) = &self.reading.pronunciation {
                    if let Some(viz) = self.render_phoneme_visualizer(pr, max_w) {
                        col = col.child(viz);
                    }
                }
            }
        } else {
            col = col.child(
                div()
                    .max_w(px(max_w))
                    .py(px(20.))
                    .text_size(px(14.))
                    .text_color(self.secondary())
                    .text_align(gpui::TextAlign::Center)
                    .child("Tap \"Generate passage\" for a level-matched reading text, or paste your own Japanese text above."),
            );
        }

        // Generate i+1 Story + Saved Immersion Library + Subtitle Miner (.srt / .vtt)
        let mut story_card = island(&self.look)
            .w_full()
            .max_w(px(max_w))
            .p(px(13.))
            .flex()
            .flex_col()
            .gap(px(8.))
            .child(
                div()
                    .text_size(px(11.5))
                    .font_weight(FontWeight::BOLD)
                    .text_color(self.accent_text())
                    .child("GENERATE i+1 STORY"),
            )
            .child(
                div()
                    .flex()
                    .items_center()
                    .gap(px(6.))
                    .child(
                        div()
                            .flex_1()
                            .min_w(px(0.))
                            .h(px(44.))
                            .px(px(10.))
                            .rounded(px(12.))
                            .bg(control_fill(&self.look))
                            .flex()
                            .items_center()
                            .text_color(self.ink())
                            .child(self.story_topic_input.clone()),
                    )
                    .child(self.pill_button(
                        "kotoba-gen-i1-story",
                        if self.story_generating { "Writing…" } else { "Generate i+1 Story" },
                        true,
                        cx,
                        |this, _, cx| this.generate_i_plus_one_story(cx),
                    )),
            );
        if let Some(status) = &self.library_status {
            story_card = story_card.child(
                div()
                    .text_size(px(12.))
                    .text_color(self.good_color())
                    .child(status.clone()),
            );
        }
        col = col.child(story_card);

        // Saved Library list
        let mut lib_card = island(&self.look)
            .w_full()
            .max_w(px(max_w))
            .p(px(13.))
            .flex()
            .flex_col()
            .gap(px(7.))
            .child(
                div()
                    .flex()
                    .items_center()
                    .justify_between()
                    .child(
                        div()
                            .text_size(px(11.5))
                            .font_weight(FontWeight::BOLD)
                            .text_color(self.secondary())
                            .child(format!("SAVED LIBRARY ({})", self.library_items.len())),
                    )
                    .child(self.pill_button(
                        "kotoba-lib-refresh",
                        if self.library_loading { "Loading…" } else { "Refresh" },
                        false,
                        cx,
                        |this, _, cx| this.refresh_library(cx),
                    )),
            );
        if self.library_items.is_empty() {
            lib_card = lib_card.child(
                div()
                    .text_size(px(12.5))
                    .text_color(self.secondary())
                    .child("No saved articles or stories yet. Analyze text or generate an i+1 story above."),
            );
        } else {
            for (idx, item) in self.library_items.iter().take(10).enumerate() {
                let open_id = item.id.clone();
                let del_id = item.id.clone();
                lib_card = lib_card.child(
                    div()
                        .w_full()
                        .flex()
                        .items_center()
                        .gap(px(6.))
                        .child(
                            div()
                                .id(("kotoba-lib-open", idx))
                                .flex_1()
                                .min_w(px(0.))
                                .p(px(9.))
                                .rounded(px(11.))
                                .bg(control_fill(&self.look))
                                .cursor_pointer()
                                .on_click(cx.listener(move |this, _: &gpui::ClickEvent, _window, cx| {
                                    this.open_library_item(open_id.clone(), cx);
                                }))
                                .flex()
                                .items_center()
                                .justify_between()
                                .gap(px(8.))
                                .child(
                                    div()
                                        .flex_1()
                                        .min_w(px(0.))
                                        .flex()
                                        .flex_col()
                                        .gap(px(1.))
                                        .child(
                                            div()
                                                .text_size(px(13.5))
                                                .font_weight(FontWeight::SEMIBOLD)
                                                .truncate()
                                                .child(item.title.clone()),
                                        )
                                        .child(
                                            div()
                                                .text_size(px(11.5))
                                                .text_color(self.secondary())
                                                .child(format!(
                                                    "{} · {:.0}% known · {} words",
                                                    item.source_type, item.known_pct, item.word_count
                                                )),
                                        ),
                                ),
                        )
                        .child(self.icon_button(
                            ("kotoba-lib-del", idx),
                            Icon::Delete,
                            38.0,
                            15.0,
                            control_fill(&self.look),
                            self.error_color(),
                            cx,
                            move |this, _, cx| this.delete_library_item(del_id.clone(), cx),
                        )),
                );
            }
        }
        col = col.child(lib_card);

        // Subtitle Miner (.srt / .vtt)
        let mut sub_card = island(&self.look)
            .w_full()
            .max_w(px(max_w))
            .p(px(13.))
            .flex()
            .flex_col()
            .gap(px(8.))
            .child(
                div()
                    .text_size(px(11.5))
                    .font_weight(FontWeight::BOLD)
                    .text_color(self.accent_text())
                    .child("MINE SUBTITLES (.SRT / .VTT)"),
            )
            .child(
                div()
                    .min_h(px(64.))
                    .px(px(10.))
                    .py(px(8.))
                    .rounded(px(12.))
                    .bg(control_fill(&self.look))
                    .flex()
                    .items_center()
                    .text_color(self.ink())
                    .child(self.subtitle_input.clone()),
            )
            .child(
                div()
                    .flex()
                    .items_center()
                    .justify_end()
                    .child(self.pill_button(
                        "kotoba-mine-subs-btn",
                        if self.subtitle_mining { "Mining…" } else { "Mine Subtitles" },
                        true,
                        cx,
                        |this, _, cx| this.mine_subtitles_from_input(cx),
                    )),
            );
        if let Some(err) = &self.subtitle_error {
            sub_card = sub_card.child(
                div()
                    .text_size(px(12.5))
                    .text_color(self.error_color())
                    .child(err.clone()),
            );
        }
        if let Some(res) = &self.subtitle_result {
            sub_card = sub_card.child(
                div()
                    .flex()
                    .items_center()
                    .gap(px(6.))
                    .flex_wrap()
                    .child(self.stat_chip(format!("{} cues", res.total_cues)))
                    .child(self.stat_chip(format!("{} i+1", res.i_plus_one_count)))
                    .child(self.stat_chip(format!("{:.0}% known", res.known_pct))),
            );
            for (idx, cand) in res.candidates.iter().take(10).enumerate() {
                let key = if !cand.lemma.is_empty() {
                    cand.lemma.clone()
                } else {
                    cand.target_word.clone()
                };
                let added = self.subtitle_added.contains(&key);
                let cand_add = cand.clone();
                sub_card = sub_card.child(
                    div()
                        .p(px(9.))
                        .rounded(px(11.))
                        .bg(control_fill(&self.look))
                        .flex()
                        .items_center()
                        .gap(px(8.))
                        .child(
                            div()
                                .flex_1()
                                .min_w(px(0.))
                                .flex()
                                .flex_col()
                                .gap(px(2.))
                                .child(
                                    div()
                                        .flex()
                                        .items_baseline()
                                        .gap(px(6.))
                                        .flex_wrap()
                                        .child(
                                            div()
                                                .text_size(px(14.5))
                                                .font_weight(FontWeight::SEMIBOLD)
                                                .child(key.clone()),
                                        )
                                        .child(
                                            div()
                                                .text_size(px(12.))
                                                .text_color(self.secondary())
                                                .child(cand.reading.clone()),
                                        )
                                        .child(
                                            div()
                                                .text_size(px(12.))
                                                .text_color(self.accent_text())
                                                .child(cand.meaning.clone()),
                                        ),
                                )
                                .child(
                                    div()
                                        .text_size(px(12.5))
                                        .line_height(relative(1.35))
                                        .text_color(self.ink())
                                        .child(cand.sentence.clone()),
                                ),
                        )
                        .child(self.pill_button(
                            ("kotoba-sub-cand-add", idx),
                            if added { "Added" } else { "+ Deck" },
                            !added,
                            cx,
                            move |this, _, cx| {
                                if !added {
                                    this.add_subtitle_candidate_to_deck(cand_add.clone(), cx);
                                }
                            },
                        )),
                );
            }
        }
        col = col.child(sub_card);

        col
    }

    // --------------------------------------------------- Live Translator

    fn append_translator(&self, mut col: Div, max_w: f32, cx: &mut Context<Self>) -> Div {
        let recording_here =
            self.recording.is_some() && self.record_target == Some(RecordTarget::Translator);
        let dir_label = if self.translator.direction == "en_to_ja" {
            "EN → JA"
        } else {
            "JA → EN"
        };
        let mode_label = if self.translator.listening_only {
            "Listening Interpreter"
        } else {
            "Sight Translation"
        };

        let controls = island(&self.look)
            .w_full()
            .max_w(px(max_w))
            .p(px(13.))
            .flex()
            .items_center()
            .justify_between()
            .gap(px(6.))
            .flex_wrap()
            .child(
                div()
                    .flex()
                    .items_center()
                    .gap(px(5.))
                    .child(self.pill_button("kotoba-trans-dir", dir_label, false, cx, |this, _, cx| {
                        this.translator.toggle_direction();
                        cx.notify();
                    }))
                    .child(self.pill_button(
                        "kotoba-trans-listen",
                        mode_label,
                        self.translator.listening_only,
                        cx,
                        |this, _, cx| {
                            this.translator.toggle_listening_only();
                            cx.notify();
                        },
                    )),
            )
            .child(self.pill_button(
                "kotoba-trans-new",
                if self.translator.generating { "Loading…" } else { "New prompt" },
                true,
                cx,
                |this, _, cx| this.generate_translation_prompt(cx),
            ));
        col = col.child(controls);

        if let Some(err) = &self.translator.error {
            col = col.child(self.practice_error_card(max_w, err));
        }

        if let Some(p) = &self.translator.prompt {
            let mut pcard = island(&self.look)
                .w_full()
                .max_w(px(max_w))
                .p(px(15.))
                .flex()
                .flex_col()
                .gap(px(9.))
                .child(
                    div()
                        .flex()
                        .items_center()
                        .justify_between()
                        .child(
                            div()
                                .text_size(px(11.5))
                                .font_weight(FontWeight::BOLD)
                                .text_color(self.accent_text())
                                .child(format!("TRANSLATE ({dir_label})")),
                        )
                        .child(self.pill_button("kotoba-trans-play", "Play prompt", false, cx, |this, _, cx| {
                            if let Some(p) = &this.translator.prompt {
                                if !p.audio_wav_b64.is_empty() {
                                    let b64 = p.audio_wav_b64.clone();
                                    let _ = this.play_b64(&b64);
                                    cx.notify();
                                } else {
                                    let lang = if this.translator.direction == "en_to_ja" { "en" } else { "ja" };
                                    this.play_tts_text(p.source_text.clone(), 0.92, lang, cx);
                                }
                            }
                        })),
                );
            if self.translator.listening_only {
                pcard = pcard.child(
                    div()
                        .py(px(12.))
                        .text_size(px(15.))
                        .text_color(self.secondary())
                        .text_align(gpui::TextAlign::Center)
                        .child("Listening Interpreter mode — tap \"Play prompt\" and translate by ear."),
                );
            } else {
                pcard = pcard.child(
                    div()
                        .text_size(px(20.))
                        .font_weight(FontWeight::SEMIBOLD)
                        .line_height(relative(1.45))
                        .child(p.source_text.clone()),
                );
            }
            col = col.child(pcard);

            if self.translator.pending {
                col = col.child(self.practice_loading_card(
                    max_w,
                    "Grading translation…",
                    "Scoring accuracy, naturalness, and nuance.",
                ));
            } else {
                col = col.child(self.practice_mic("kotoba-trans-mic", RecordTarget::Translator, recording_here, cx));
                col = col.child(
                    div()
                        .text_size(px(13.5))
                        .text_color(if recording_here { self.error_color() } else { self.secondary() })
                        .child(if recording_here {
                            "Listening… tap again to submit your translation"
                        } else {
                            "Tap the mic and speak your translation"
                        }),
                );
            }

            // Scorecard
            if let Some(g) = &self.translator.grade {
                let (acc_c, _) = self.score_band(g.accuracy);
                let (nat_c, _) = self.score_band(g.naturalness);
                let mut scard = island(&self.look)
                    .w_full()
                    .max_w(px(max_w))
                    .p(px(15.))
                    .flex()
                    .flex_col()
                    .gap(px(8.))
                    .child(
                        div()
                            .flex()
                            .items_center()
                            .gap(px(10.))
                            .flex_wrap()
                            .child(
                                div()
                                    .px(px(10.))
                                    .py(px(5.))
                                    .rounded_full()
                                    .bg(acc_c.opacity(0.18))
                                    .text_size(px(13.5))
                                    .font_weight(FontWeight::BOLD)
                                    .text_color(acc_c)
                                    .child(format!("Accuracy: {}", g.accuracy)),
                            )
                            .child(
                                div()
                                    .px(px(10.))
                                    .py(px(5.))
                                    .rounded_full()
                                    .bg(nat_c.opacity(0.18))
                                    .text_size(px(13.5))
                                    .font_weight(FontWeight::BOLD)
                                    .text_color(nat_c)
                                    .child(format!("Naturalness: {}", g.naturalness)),
                            ),
                    );
                if !self.translator.transcript.is_empty() {
                    scard = scard.child(
                        div()
                            .text_size(px(13.))
                            .text_color(self.secondary())
                            .child(format!("You said: {}", self.translator.transcript)),
                    );
                }
                if !g.better_translation.is_empty() {
                    scard = scard.child(
                        div()
                            .p(px(10.))
                            .rounded(px(12.))
                            .bg(color(self.look.accent, 0.14))
                            .flex()
                            .flex_col()
                            .gap(px(2.))
                            .child(div().text_size(px(11.)).font_weight(FontWeight::BOLD).text_color(self.accent_text()).child("BETTER TRANSLATION"))
                            .child(div().text_size(px(16.)).font_weight(FontWeight::SEMIBOLD).child(g.better_translation.clone())),
                    );
                }
                if !g.missing_nuances.is_empty() {
                    scard = scard.child(
                        div()
                            .text_size(px(13.))
                            .text_color(self.warn_color())
                            .child(format!("Nuances: {}", g.missing_nuances.join(" · "))),
                    );
                }
                if !self.translator.coach_reply.is_empty() {
                    scard = scard.child(
                        div()
                            .text_size(px(13.5))
                            .line_height(relative(1.4))
                            .child(self.translator.coach_reply.clone()),
                    );
                }
                col = col.child(scard);
            } else if !self.translator.coach_reply.is_empty() {
                col = col.child(
                    island(&self.look)
                        .w_full()
                        .max_w(px(max_w))
                        .p(px(14.))
                        .child(div().text_size(px(14.)).child(self.translator.coach_reply.clone())),
                );
            }
        } else {
            col = col.child(
                div()
                    .max_w(px(max_w))
                    .py(px(20.))
                    .text_size(px(14.))
                    .text_color(self.secondary())
                    .text_align(gpui::TextAlign::Center)
                    .child("Tap \"New prompt\" to start a Live Translator round."),
            );
        }

        col
    }

    fn render_pitch_contour_card(
        &self,
        pc: &kotoba_client::models::PitchCompareResponse,
        max_w: f32,
    ) -> Div {
        let score_i = pc.score.round() as i64;
        let (band, _) = self.score_band(score_i);

        // Downsample contours to at most 28 columns so it fits phone & desktop cleanly
        let len = pc.ref_contour.len().max(pc.user_contour.len());
        let cols = len.min(28).max(1);
        let mut ref_vals = Vec::with_capacity(cols);
        let mut usr_vals = Vec::with_capacity(cols);
        let mut min_f0 = f32::MAX;
        let mut max_f0 = f32::MIN;
        for c in 0..cols {
            let idx = if len == 0 { 0 } else { c * len / cols };
            let r = pc.ref_contour.get(idx).copied().flatten();
            let u = pc.user_contour.get(idx).copied().flatten();
            if let Some(v) = r {
                min_f0 = min_f0.min(v);
                max_f0 = max_f0.max(v);
            }
            if let Some(v) = u {
                min_f0 = min_f0.min(v);
                max_f0 = max_f0.max(v);
            }
            ref_vals.push(r);
            usr_vals.push(u);
        }
        let span = (max_f0 - min_f0).max(20.0);

        let mut chart = div()
            .w_full()
            .h(px(74.))
            .px(px(6.))
            .py(px(6.))
            .rounded(px(11.))
            .bg(color(self.look.palette.foreground, 0.05))
            .flex()
            .items_end()
            .justify_between()
            .gap(px(2.));

        for i in 0..cols {
            let rh = ref_vals[i]
                .map(|v| (((v - min_f0) / span) * 52.0 + 8.0).clamp(6.0, 60.0))
                .unwrap_or(2.0);
            let uh = usr_vals[i]
                .map(|v| (((v - min_f0) / span) * 52.0 + 8.0).clamp(6.0, 60.0))
                .unwrap_or(2.0);
            chart = chart.child(
                div()
                    .flex_1()
                    .h_full()
                    .flex()
                    .items_end()
                    .justify_center()
                    .gap(px(1.))
                    .child(
                        div()
                            .w(px(4.))
                            .h(px(rh))
                            .rounded_full()
                            .bg(if ref_vals[i].is_some() {
                                self.accent()
                            } else {
                                color(self.look.palette.foreground, 0.08)
                            }),
                    )
                    .child(
                        div()
                            .w(px(4.))
                            .h(px(uh))
                            .rounded_full()
                            .bg(if usr_vals[i].is_some() {
                                self.good_color()
                            } else {
                                color(self.look.palette.foreground, 0.08)
                            }),
                    ),
            );
        }

        let mut card = island(&self.look)
            .w_full()
            .max_w(px(max_w))
            .p(px(13.))
            .flex()
            .flex_col()
            .gap(px(8.))
            .child(
                div()
                    .flex()
                    .items_center()
                    .justify_between()
                    .gap(px(6.))
                    .flex_wrap()
                    .child(
                        div()
                            .text_size(px(11.5))
                            .font_weight(FontWeight::BOLD)
                            .text_color(self.accent_text())
                            .child("PITCH CONTOUR SHADOWING"),
                    )
                    .child(
                        div()
                            .flex()
                            .items_center()
                            .gap(px(6.))
                            .child(
                                chip(&self.look)
                                    .bg(band.opacity(0.18))
                                    .text_color(band)
                                    .child(format!("Score: {score_i}/100")),
                            )
                            .child(self.stat_chip(format!("Pace: {:.2}x", pc.pace_ratio))),
                    ),
            )
            .child(
                div()
                    .flex()
                    .items_center()
                    .gap(px(10.))
                    .child(div().text_size(px(10.5)).text_color(self.accent_text()).child("■ Reference"))
                    .child(div().text_size(px(10.5)).text_color(self.good_color()).child("■ You"))
                    .child(
                        div()
                            .text_size(px(10.5))
                            .text_color(self.secondary())
                            .child(format!("{}ms vs {}ms", pc.ref_duration_ms, pc.user_duration_ms)),
                    ),
            )
            .child(chart);

        if !pc.feedback.is_empty() {
            card = card.child(
                div()
                    .text_size(px(13.))
                    .line_height(relative(1.4))
                    .text_color(self.ink())
                    .child(pc.feedback.clone()),
            );
        }

        card
    }

    fn render_phoneme_visualizer(&self, res: &PronResult, max_w: f32) -> Option<Div> {
        let bars = res.phoneme_bars();
        if bars.is_empty() {
            return None;
        }
        let max_dur = bars
            .iter()
            .filter_map(|b| b.duration_ms)
            .fold(120.0_f64, f64::max)
            .max(1.0);

        let mut row = div().flex().flex_wrap().items_end().gap(px(6.));
        for bar in &bars {
            let tone = match bar.status.as_str() {
                "good" => self.good_color(),
                "warn" => self.warn_color(),
                "error" => self.error_color(),
                _ => {
                    if bar.confidence >= 0.80 {
                        self.good_color()
                    } else if bar.confidence >= 0.60 {
                        self.warn_color()
                    } else {
                        self.error_color()
                    }
                }
            };
            let conf_pct = (bar.confidence * 100.0).round() as i64;
            let dur_ms = bar.duration_ms.unwrap_or(0.0);
            let bar_w = if dur_ms > 0.0 {
                ((dur_ms / max_dur) as f32 * 52.0).clamp(14.0, 56.0)
            } else {
                20.0
            };

            let mut pill = div()
                .flex()
                .flex_col()
                .items_center()
                .gap(px(3.))
                .px(px(8.))
                .py(px(6.))
                .min_w(px(46.))
                .rounded(px(11.))
                .bg(tone.opacity(0.15))
                .border(px(1.))
                .border_color(tone.opacity(0.45))
                .child(
                    div()
                        .text_size(px(14.))
                        .font_weight(FontWeight::SEMIBOLD)
                        .text_color(tone)
                        .child(bar.phoneme.clone()),
                );

            if !bar.expected.is_empty() && bar.expected != bar.phoneme {
                pill = pill.child(
                    div()
                        .text_size(px(10.))
                        .text_color(self.secondary())
                        .child(bar.expected.clone()),
                );
            }

            pill = pill
                .child(
                    div()
                        .text_size(px(10.))
                        .font_weight(FontWeight::BOLD)
                        .text_color(tone)
                        .child(format!("{conf_pct}%")),
                )
                .child(
                    div()
                        .w(px(bar_w))
                        .h(px(5.))
                        .rounded_full()
                        .bg(tone.opacity(0.85)),
                );

            if dur_ms > 0.0 {
                pill = pill.child(
                    div()
                        .text_size(px(9.5))
                        .text_color(self.secondary())
                        .child(format!("{:.0}ms", dur_ms)),
                );
            }

            row = row.child(pill);
        }

        Some(
            island(&self.look)
                .w_full()
                .max_w(px(max_w))
                .p(px(13.))
                .flex()
                .flex_col()
                .gap(px(8.))
                .child(
                    div()
                        .flex()
                        .items_center()
                        .justify_between()
                        .gap(px(6.))
                        .flex_wrap()
                        .child(
                            div()
                                .text_size(px(11.5))
                                .font_weight(FontWeight::BOLD)
                                .text_color(self.secondary())
                                .child("ACOUSTIC PHONEME & TIMING"),
                        )
                        .child(
                            div()
                                .flex()
                                .items_center()
                                .gap(px(6.))
                                .child(div().text_size(px(10.)).text_color(self.good_color()).child("● Clear"))
                                .child(div().text_size(px(10.)).text_color(self.warn_color()).child("● Close"))
                                .child(div().text_size(px(10.)).text_color(self.error_color()).child("● Fix")),
                        ),
                )
                .child(row),
        )
    }

    fn practice_error_card(&self, max_w: f32, err: &str) -> Div {
        island(&self.look)
            .w_full()
            .max_w(px(max_w))
            .p(px(12.))
            .flex()
            .items_center()
            .gap(px(8.))
            .child(icon(Icon::Alert, px(17.), self.error_color()))
            .child(
                div()
                    .flex_1()
                    .text_size(px(13.5))
                    .line_height(relative(1.35))
                    .text_color(self.error_color())
                    .child(err.to_owned()),
            )
    }

    fn practice_loading_card(&self, max_w: f32, title: &'static str, subtitle: &'static str) -> Div {
        island(&self.look)
            .w_full()
            .max_w(px(max_w))
            .p(px(16.))
            .flex()
            .items_center()
            .gap(px(12.))
            .child(icon(Icon::Progress, px(22.), self.accent_text()))
            .child(
                div()
                    .flex()
                    .flex_col()
                    .gap(px(2.))
                    .child(div().text_size(px(15.)).font_weight(FontWeight::SEMIBOLD).child(title))
                    .child(div().text_size(px(13.)).text_color(self.secondary()).child(subtitle)),
            )
    }
}
