//! Vocab tab: searchable SRS deck and spaced-repetition flashcard review.

use denial_look::INSET;
use denial_look_gpui::{Icon, chip, color, control_fill, icon, island};
use gpui::{Context, Div, FontWeight, Stateful, div, prelude::*, px, relative};

use crate::{Kotoba, VocabSubTab};

impl Kotoba {
    pub(crate) fn render_vocab(
        &self,
        top_y: f32,
        content_w: f32,
        content_h: f32,
        cx: &mut Context<Self>,
    ) -> Stateful<Div> {
        let max_w = (content_w * 0.96).clamp(240.0, 660.0);
        let due_total = self.vocab.counts.due + self.vocab.counts.new;

        let mut col = div()
            .w_full()
            .flex()
            .flex_col()
            .items_center()
            .gap(px(10.))
            .py(px(4.))
            .pb(px(20.));

        // Summary + mode toggle bar
        let pending_offline = self.offline_srs.pending_count();
        let mut stats_row = div()
            .flex()
            .items_center()
            .gap(px(6.))
            .flex_wrap()
            .child(self.stat_chip(format!("{} total", self.vocab.counts.total)))
            .child(
                chip(&self.look)
                    .bg(color(self.look.accent, 0.2))
                    .text_color(self.accent_text())
                    .child(format!("{due_total} due")),
            )
            .child(self.stat_chip(format!("{} mastered", self.vocab.counts.mastered)));

        if pending_offline > 0 {
            stats_row = stats_row.child(
                div()
                    .id("kotoba-offline-queue-pill")
                    .px(px(10.))
                    .py(px(4.))
                    .rounded_full()
                    .bg(self.warn_color().opacity(0.18))
                    .text_size(px(12.))
                    .font_weight(FontWeight::SEMIBOLD)
                    .text_color(self.warn_color())
                    .cursor_pointer()
                    .on_click(cx.listener(|this, _: &gpui::ClickEvent, _window, cx| {
                        this.flush_offline_srs(cx);
                    }))
                    .child(format!("Offline queue: {pending_offline}")),
            );
        }

        let header = island(&self.look)
            .w_full()
            .max_w(px(max_w))
            .p(px(13.))
            .flex()
            .items_center()
            .justify_between()
            .gap(px(8.))
            .flex_wrap()
            .child(stats_row)
            .child(if self.vocab.review_mode {
                self.pill_button("kotoba-vocab-exit-review", "Back to deck", false, cx, |this, _, cx| {
                    this.vocab.review_mode = false;
                    this.refresh_vocab(cx);
                })
            } else {
                self.pill_button("kotoba-vocab-start-review", "Start SRS review", true, cx, |this, _, cx| {
                    this.start_vocab_review_from_server(cx);
                })
            });
        col = col.child(header);

        if let Some(err) = &self.vocab.error {
            col = col.child(
                island(&self.look)
                    .w_full()
                    .max_w(px(max_w))
                    .p(px(12.))
                    .flex()
                    .items_center()
                    .gap(px(8.))
                    .child(icon(Icon::Alert, px(16.), self.warn_color()))
                    .child(div().flex_1().text_size(px(13.5)).text_color(self.ink()).child(err.clone())),
            );
        }

        if self.vocab.review_mode {
            col = self.append_vocab_review(col, max_w, cx);
        } else {
            // Sub-toggle: My Deck | Pack Vocab | Cloze
            let sub_toggle = div()
                .w_full()
                .max_w(px(max_w))
                .flex()
                .items_center()
                .gap(px(6.))
                .flex_wrap()
                .child(self.pill_button(
                    "kotoba-vocab-tab-deck",
                    "My Deck",
                    self.vocab_sub == VocabSubTab::Deck,
                    cx,
                    |this, _, cx| {
                        this.vocab_sub = VocabSubTab::Deck;
                        this.refresh_vocab(cx);
                    },
                ))
                .child(self.pill_button(
                    "kotoba-vocab-tab-pack",
                    format!("Pack Vocab ({})", self.target_lang.to_uppercase()),
                    self.vocab_sub == VocabSubTab::Pack,
                    cx,
                    |this, _, cx| {
                        this.vocab_sub = VocabSubTab::Pack;
                        this.refresh_pack_vocab(cx);
                    },
                ))
                .child(self.pill_button(
                    "kotoba-vocab-tab-cloze",
                    "Cloze",
                    self.vocab_sub == VocabSubTab::Cloze,
                    cx,
                    |this, _, cx| {
                        this.vocab_sub = VocabSubTab::Cloze;
                        if this.cloze_card.is_none() {
                            this.fetch_cloze_card(cx);
                        } else {
                            cx.notify();
                        }
                    },
                ));
            col = col.child(sub_toggle);

            match self.vocab_sub {
                VocabSubTab::Deck => col = self.append_vocab_deck(col, max_w, cx),
                VocabSubTab::Pack => col = self.append_pack_vocab(col, max_w, cx),
                VocabSubTab::Cloze => col = self.append_vocab_cloze(col, max_w, cx),
            }
        }

        div()
            .id("kotoba-vocab-scroll")
            .absolute()
            .left(px(self.col_x() + INSET))
            .right(px(self.col_x() + INSET))
            .top(px(top_y))
            .h(px(content_h))
            .overflow_y_scroll()
            .track_scroll(&self.vocab_scroll)
            .child(div().w_full().flex().justify_center().px(px(4.)).child(col))
    }

    fn append_vocab_review(&self, mut col: Div, max_w: f32, cx: &mut Context<Self>) -> Div {
        // 4-mode SRS pill selector
        let modes = [
            ("recognition", "Recognition"),
            ("cloze", "Cloze"),
            ("listening", "Listening"),
            ("speaking", "Speaking"),
        ];
        let mut mode_row = div()
            .w_full()
            .max_w(px(max_w))
            .flex()
            .items_center()
            .gap(px(6.))
            .flex_wrap();
        for (idx, (id, label)) in modes.iter().enumerate() {
            let active = self.srs_mode == *id;
            let mode_val = (*id).to_owned();
            mode_row = mode_row.child(self.pill_button(
                ("kotoba-srs-mode", idx),
                *label,
                active,
                cx,
                move |this, _, cx| {
                    this.srs_mode = mode_val.clone();
                    this.start_vocab_review_from_server(cx);
                },
            ));
        }
        col = col.child(mode_row);

        let Some(card) = self.srs_queue.get(self.srs_index) else {
            return col.child(
                island(&self.look)
                    .w_full()
                    .max_w(px(max_w))
                    .p(px(20.))
                    .flex()
                    .flex_col()
                    .items_center()
                    .gap(px(10.))
                    .child(div().text_size(px(18.)).font_weight(FontWeight::SEMIBOLD).child("All caught up!"))
                    .child(div().text_size(px(13.5)).text_color(self.secondary()).child("No more due cards in this session."))
                    .child(self.pill_button("kotoba-vocab-done-back", "Return to deck", true, cx, |this, _, cx| {
                        this.vocab.review_mode = false;
                        this.refresh_vocab(cx);
                    })),
            );
        };

        let progress = format!("CARD {} / {}", self.srs_index + 1, self.srs_queue.len());
        let word_tts = card.word.clone();
        let audio_b64 = card.audio_b64.clone();
        let mode = self.srs_mode.as_str();

        let mut rcard = island(&self.look)
            .w_full()
            .max_w(px(max_w))
            .p(px(18.))
            .flex()
            .flex_col()
            .items_center()
            .gap(px(10.))
            .child(
                div()
                    .w_full()
                    .flex()
                    .items_center()
                    .justify_between()
                    .gap(px(6.))
                    .child(
                        div()
                            .text_size(px(11.5))
                            .font_weight(FontWeight::BOLD)
                            .text_color(self.secondary())
                            .child(format!("{progress} · {}", mode.to_uppercase())),
                    )
                    .child(chip(&self.look).child(if card.level.is_empty() {
                        self.target_lang.to_uppercase()
                    } else {
                        card.level.clone()
                    })),
            );

        // Front of card varies by SRS mode
        match mode {
            "cloze" => {
                let prompt = if !card.cloze_sentence.is_empty() {
                    card.cloze_sentence.clone()
                } else if !card.context_sentence.is_empty() {
                    card.context_sentence.replace(&card.word, "____")
                } else {
                    card.word.clone()
                };
                rcard = rcard
                    .child(
                        div()
                            .pt(px(6.))
                            .text_size(px(21.))
                            .font_weight(FontWeight::SEMIBOLD)
                            .line_height(relative(1.5))
                            .text_align(gpui::TextAlign::Center)
                            .child(prompt),
                    )
                    .child(
                        div()
                            .text_size(px(13.))
                            .text_color(self.secondary())
                            .child(format!("Meaning hint: {}", card.meaning)),
                    );
            }
            "listening" => {
                if !self.srs_reveal {
                    rcard = rcard.child(
                        div()
                            .pt(px(8.))
                            .text_size(px(14.5))
                            .text_color(self.secondary())
                            .text_align(gpui::TextAlign::Center)
                            .child("Listen carefully — text is hidden until reveal."),
                    );
                } else {
                    rcard = rcard.child(
                        div()
                            .pt(px(6.))
                            .text_size(px(28.))
                            .font_weight(FontWeight::BOLD)
                            .child(card.word.clone()),
                    );
                }
                rcard = rcard.child(self.pill_button(
                    "kotoba-vocab-review-replay",
                    "Replay Audio",
                    !self.srs_reveal,
                    cx,
                    move |this, _, cx| {
                        if !audio_b64.is_empty() {
                            let _ = this.play_b64(&audio_b64);
                        } else {
                            let lang = this.target_lang.clone();
                            this.play_tts_text(word_tts.clone(), 0.88, &lang, cx);
                        }
                    },
                ));
            }
            "speaking" => {
                rcard = rcard
                    .child(
                        div()
                            .pt(px(6.))
                            .text_size(px(12.))
                            .font_weight(FontWeight::BOLD)
                            .text_color(self.accent_text())
                            .child("SAY THIS IN YOUR TARGET LANGUAGE"),
                    )
                    .child(
                        div()
                            .text_size(px(22.))
                            .font_weight(FontWeight::SEMIBOLD)
                            .text_align(gpui::TextAlign::Center)
                            .child(card.meaning.clone()),
                    );
            }
            _ => {
                rcard = rcard
                    .child(
                        div()
                            .pt(px(8.))
                            .text_size(px(30.))
                            .font_weight(FontWeight::BOLD)
                            .child(card.word.clone()),
                    )
                    .child(self.pill_button(
                        "kotoba-vocab-review-play",
                        "Hear word",
                        false,
                        cx,
                        move |this, _, cx| {
                            if !audio_b64.is_empty() {
                                let _ = this.play_b64(&audio_b64);
                            } else {
                                let lang = this.target_lang.clone();
                                this.play_tts_text(word_tts.clone(), 0.88, &lang, cx);
                            }
                        },
                    ));
            }
        }

        if self.srs_reveal {
            if mode == "cloze" || mode == "speaking" {
                rcard = rcard.child(
                    div()
                        .text_size(px(26.))
                        .font_weight(FontWeight::BOLD)
                        .text_color(self.good_color())
                        .child(card.word.clone()),
                );
            }
            if !card.reading.is_empty() {
                rcard = rcard.child(div().text_size(px(16.)).text_color(self.secondary()).child(card.reading.clone()));
            }
            if !card.romaji.is_empty() {
                rcard = rcard.child(div().text_size(px(13.)).text_color(self.secondary()).child(card.romaji.clone()));
            }
            rcard = rcard.child(
                div()
                    .text_size(px(18.))
                    .font_weight(FontWeight::SEMIBOLD)
                    .text_color(self.accent_text())
                    .text_align(gpui::TextAlign::Center)
                    .child(card.meaning.clone()),
            );

            let ctx_sent = if !card.context_sentence.is_empty() {
                card.context_sentence.clone()
            } else {
                card.example.clone()
            };
            if !ctx_sent.is_empty() {
                let mut ctx_box = div()
                    .w_full()
                    .p(px(10.))
                    .rounded(px(12.))
                    .bg(color(self.look.palette.foreground, 0.06))
                    .flex()
                    .flex_col()
                    .gap(px(4.));
                if !card.context_source.is_empty() {
                    ctx_box = ctx_box.child(
                        div()
                            .text_size(px(10.5))
                            .font_weight(FontWeight::BOLD)
                            .text_color(self.secondary())
                            .child(format!("CONTEXT · {}", card.context_source.to_uppercase())),
                    );
                }
                ctx_box = ctx_box.child(
                    div()
                        .text_size(px(14.5))
                        .line_height(relative(1.45))
                        .child(ctx_sent),
                );
                rcard = rcard.child(ctx_box);
            }
            let grades = div()
                .w_full()
                .pt(px(6.))
                .flex()
                .items_center()
                .justify_center()
                .gap(px(6.))
                .flex_wrap()
                .child(self.pill_button("kotoba-grade-again", "Again", false, cx, |this, _, cx| {
                    this.submit_vocab_grade("again", cx)
                }))
                .child(self.pill_button("kotoba-grade-hard", "Hard", false, cx, |this, _, cx| {
                    this.submit_vocab_grade("hard", cx)
                }))
                .child(self.pill_button("kotoba-grade-good", "Good", true, cx, |this, _, cx| {
                    this.submit_vocab_grade("good", cx)
                }))
                .child(self.pill_button("kotoba-grade-easy", "Easy", false, cx, |this, _, cx| {
                    this.submit_vocab_grade("easy", cx)
                }));
            rcard = rcard.child(grades);
        } else {
            rcard = rcard.child(
                div().pt(px(8.)).child(self.pill_button(
                    "kotoba-vocab-reveal",
                    "Show answer",
                    true,
                    cx,
                    |this, _, cx| {
                        this.srs_reveal = true;
                        cx.notify();
                    },
                )),
            );
        }

        col = col.child(rcard);
        col
    }

    fn append_vocab_deck(&self, mut col: Div, max_w: f32, cx: &mut Context<Self>) -> Div {
        // Search + status filter bar
        let filters = [("all", "All"), ("due", "Due"), ("learning", "Learning"), ("mastered", "Mastered")];
        let mut frow = div().flex().items_center().gap(px(5.)).flex_wrap();
        for (id, label) in filters {
            let active = self.vocab.filter_status == id;
            let status_val = id.to_owned();
            frow = frow.child(self.pill_button(
                match id {
                    "all" => "kotoba-vf-all",
                    "due" => "kotoba-vf-due",
                    "learning" => "kotoba-vf-learning",
                    _ => "kotoba-vf-mastered",
                },
                label,
                active,
                cx,
                move |this, _, cx| {
                    this.vocab.filter_status = status_val.clone();
                    this.refresh_vocab(cx);
                },
            ));
        }

        let mut search_card = island(&self.look)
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
                            .child(self.vocab_search_input.clone()),
                    )
                    .child(self.icon_button(
                        "kotoba-vocab-search-btn",
                        Icon::Search,
                        44.0,
                        18.0,
                        control_fill(&self.look),
                        self.ink(),
                        cx,
                        |this, _, cx| this.refresh_vocab(cx),
                    )),
            )
            .child(
                div()
                    .flex()
                    .items_center()
                    .justify_between()
                    .gap(px(6.))
                    .flex_wrap()
                    .child(frow)
                    .child(
                        div()
                            .flex()
                            .items_center()
                            .gap(px(5.))
                            .child(self.pill_button(
                                "kotoba-vocab-import-toggle",
                                "Import CSV",
                                self.vocab_import_open,
                                cx,
                                |this, _, cx| {
                                    this.vocab_import_open = !this.vocab_import_open;
                                    cx.notify();
                                },
                            ))
                            .child(self.pill_button(
                                "kotoba-vocab-export-btn",
                                if self.vocab_export_pending { "Exporting…" } else { "Export CSV" },
                                false,
                                cx,
                                |this, _, cx| this.export_vocab_csv_to_file(cx),
                            )),
                    ),
            );

        if let Some(status) = &self.vocab_import_status {
            search_card = search_card.child(
                div()
                    .text_size(px(12.5))
                    .text_color(self.good_color())
                    .child(status.clone()),
            );
        }
        if let Some(status) = &self.vocab_export_status {
            search_card = search_card.child(
                div()
                    .text_size(px(12.5))
                    .text_color(self.good_color())
                    .child(status.clone()),
            );
        }

        if self.vocab_import_open {
            search_card = search_card.child(
                div()
                    .p(px(10.))
                    .rounded(px(12.))
                    .bg(color(self.look.palette.foreground, 0.05))
                    .flex()
                    .flex_col()
                    .gap(px(7.))
                    .child(
                        div()
                            .text_size(px(11.5))
                            .font_weight(FontWeight::BOLD)
                            .text_color(self.secondary())
                            .child("IMPORT ANKI / CSV / TSV LINES"),
                    )
                    .child(
                        div()
                            .min_h(px(72.))
                            .px(px(10.))
                            .py(px(8.))
                            .rounded(px(11.))
                            .bg(control_fill(&self.look))
                            .flex()
                            .items_center()
                            .text_color(self.ink())
                            .child(self.vocab_import_input.clone()),
                    )
                    .child(
                        div()
                            .flex()
                            .items_center()
                            .justify_end()
                            .gap(px(6.))
                            .child(self.pill_button(
                                "kotoba-vocab-import-run",
                                if self.vocab_import_pending { "Importing…" } else { "Import Lines" },
                                true,
                                cx,
                                |this, _, cx| this.import_vocab_csv_from_input(cx),
                            )),
                    ),
            );
        }
        col = col.child(search_card);

        if self.vocab.loading {
            col = col.child(div().py(px(16.)).text_size(px(13.5)).text_color(self.secondary()).child("Loading vocabulary…"));
            return col;
        }
        if self.vocab.cards.is_empty() {
            col = col.child(
                div()
                    .py(px(20.))
                    .text_size(px(14.))
                    .text_color(self.secondary())
                    .child("No vocabulary cards match this filter."),
            );
            return col;
        }

        for (i, card) in self.vocab.cards.iter().enumerate() {
            let word = card.word.clone();
            let card_el = island(&self.look)
                .w_full()
                .max_w(px(max_w))
                .p(px(12.))
                .flex()
                .items_center()
                .gap(px(10.))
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
                                .gap(px(7.))
                                .child(div().text_size(px(17.)).font_weight(FontWeight::SEMIBOLD).child(card.word.clone()))
                                .child(div().text_size(px(12.5)).text_color(self.secondary()).child(card.reading.clone())),
                        )
                        .child(
                            div()
                                .text_size(px(13.5))
                                .line_height(relative(1.35))
                                .text_color(self.ink())
                                .child(card.meaning.clone()),
                        ),
                )
                .child(chip(&self.look).child(format!("{} · {}", card.level, card.status)))
                .child(self.icon_button(
                    ("kotoba-vocab-play", i),
                    Icon::Speaker,
                    44.0,
                    18.0,
                    control_fill(&self.look),
                    self.accent_text(),
                    cx,
                    move |this, _, cx| this.play_tts_text(word.clone(), 0.88, "ja", cx),
                ));
            col = col.child(card_el);
        }

        col
    }

    fn append_pack_vocab(&self, mut col: Div, max_w: f32, cx: &mut Context<Self>) -> Div {
        let scopes = [("both", "Both"), ("common", "Common"), ("full", "Full")];
        let mut scope_row = div().flex().items_center().gap(px(5.)).flex_wrap();
        for (idx, (id, label)) in scopes.iter().enumerate() {
            let active = self.dict_scope == *id;
            let scope_val = (*id).to_owned();
            scope_row = scope_row.child(self.pill_button(
                ("kotoba-dict-scope", idx),
                *label,
                active,
                cx,
                move |this, _, cx| {
                    this.dict_scope = scope_val.clone();
                    this.search_dictionary_or_pack(cx);
                },
            ));
        }

        let query_active = !self.vocab_search_input.read(cx).text().trim().is_empty();
        let search_card = island(&self.look)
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
                            .child(self.vocab_search_input.clone()),
                    )
                    .child(self.icon_button(
                        "kotoba-pack-vocab-search-btn",
                        Icon::Search,
                        44.0,
                        18.0,
                        control_fill(&self.look),
                        self.ink(),
                        cx,
                        |this, _, cx| this.search_dictionary_or_pack(cx),
                    )),
            )
            .child(
                div()
                    .flex()
                    .items_center()
                    .justify_between()
                    .gap(px(6.))
                    .flex_wrap()
                    .child(scope_row)
                    .child(
                        div()
                            .text_size(px(11.5))
                            .text_color(self.secondary())
                            .child(if query_active {
                                format!(
                                    "Dictionary ({}) · {} results",
                                    self.dict_scope,
                                    self.dict_results.len()
                                )
                            } else {
                                format!(
                                    "{} pack vocab ({} entries)",
                                    self.target_lang.to_uppercase(),
                                    self.pack_vocab_total
                                )
                            }),
                    ),
            );
        col = col.child(search_card);

        // Compact Offline Full Dictionaries manager card
        if !self.dictionaries.is_empty() {
            let mut dict_card = island(&self.look)
                .w_full()
                .max_w(px(max_w))
                .p(px(12.))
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
                                .child("OFFLINE FULL DICTIONARIES"),
                        )
                        .child(self.pill_button(
                            "kotoba-dicts-refresh",
                            if self.dictionaries_loading { "Refreshing…" } else { "Refresh" },
                            false,
                            cx,
                            |this, _, cx| this.refresh_dictionaries(cx),
                        )),
                );
            if let Some(msg) = &self.dict_status_msg {
                dict_card = dict_card.child(
                    div()
                        .text_size(px(12.))
                        .text_color(self.accent_text())
                        .child(msg.clone()),
                );
            }
            for (i, d) in self.dictionaries.iter().enumerate() {
                let is_active = d.lang.eq_ignore_ascii_case(&self.target_lang);
                let busy = self.dict_action_lang.as_deref() == Some(d.lang.as_str()) || d.installing;
                let lang_install = d.lang.clone();
                let lang_del = d.lang.clone();
                let stats_text = if d.full_installed {
                    format!("Common: {} · Full: {}", d.common_count, d.full_count)
                } else {
                    format!("Common: {} · Full: not installed", d.common_count)
                };
                let mut row = div()
                    .p(px(8.))
                    .rounded(px(10.))
                    .bg(if is_active {
                        color(self.look.accent, 0.12)
                    } else {
                        control_fill(&self.look)
                    })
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
                                    .flex()
                                    .items_center()
                                    .gap(px(6.))
                                    .child(
                                        div()
                                            .text_size(px(13.5))
                                            .font_weight(FontWeight::SEMIBOLD)
                                            .child(d.lang.to_uppercase()),
                                    )
                                    .when(is_active, |el| el.child(chip(&self.look).child("Active"))),
                            )
                            .child(
                                div()
                                    .text_size(px(11.5))
                                    .text_color(self.secondary())
                                    .child(stats_text),
                            ),
                    );
                if d.full_installed {
                    row = row.child(self.pill_button(
                        ("kotoba-dict-del", i),
                        if busy { "Removing…" } else { "Delete" },
                        false,
                        cx,
                        move |this, _, cx| this.delete_full_dictionary(lang_del.clone(), cx),
                    ));
                } else {
                    row = row.child(self.pill_button(
                        ("kotoba-dict-install", i),
                        if busy { "Installing…" } else { "Install Full" },
                        is_active,
                        cx,
                        move |this, _, cx| this.install_full_dictionary(lang_install.clone(), cx),
                    ));
                }
                dict_card = dict_card.child(row);
            }
            col = col.child(dict_card);
        }

        if let Some(err) = &self.dict_search_error {
            col = col.child(
                island(&self.look)
                    .w_full()
                    .max_w(px(max_w))
                    .p(px(11.))
                    .text_size(px(13.))
                    .text_color(self.error_color())
                    .child(err.clone()),
            );
        }

        if self.dict_search_loading || self.pack_vocab_loading {
            col = col.child(
                div()
                    .py(px(16.))
                    .text_size(px(13.5))
                    .text_color(self.secondary())
                    .child("Searching dictionary…"),
            );
            return col;
        }

        let items: &[kotoba_client::models::PackVocabItem] = if query_active {
            &self.dict_results
        } else {
            &self.pack_vocab
        };

        if items.is_empty() {
            col = col.child(
                div()
                    .py(px(20.))
                    .text_size(px(14.))
                    .text_color(self.secondary())
                    .child("No matching dictionary entries found."),
            );
            return col;
        }

        for (i, item) in items.iter().enumerate() {
            let item_add = item.clone();
            let already_added = self.pack_vocab_added.contains(&item.word)
                || self.vocab.cards.iter().any(|c| c.word == item.word);
            let rank_str = item
                .rank
                .map(|r| format!("#{r}"))
                .unwrap_or_else(|| format!("#{}", i + 1));

            let card_el = island(&self.look)
                .w_full()
                .max_w(px(max_w))
                .p(px(12.))
                .flex()
                .items_center()
                .gap(px(10.))
                .child(
                    div()
                        .min_w(px(36.))
                        .text_size(px(12.))
                        .font_weight(FontWeight::BOLD)
                        .text_color(self.secondary())
                        .child(rank_str),
                )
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
                                .gap(px(7.))
                                .flex_wrap()
                                .child(
                                    div()
                                        .text_size(px(17.))
                                        .font_weight(FontWeight::SEMIBOLD)
                                        .child(item.word.clone()),
                                )
                                .child(
                                    div()
                                        .text_size(px(12.5))
                                        .text_color(self.secondary())
                                        .child(item.reading.clone()),
                                ),
                        )
                        .child(
                            div()
                                .text_size(px(13.5))
                                .line_height(relative(1.35))
                                .text_color(self.ink())
                                .child(item.meaning.clone()),
                        ),
                )
                .child(chip(&self.look).child(item.tier.clone()))
                .child(self.pill_button(
                    ("kotoba-pack-vocab-add", i),
                    if already_added { "Added" } else { "+ Deck" },
                    !already_added,
                    cx,
                    move |this, _, cx| {
                        this.add_pack_vocab_to_deck(item_add.clone(), cx);
                    },
                ));
            col = col.child(card_el);
        }

        col
    }

    fn append_vocab_cloze(&self, mut col: Div, max_w: f32, cx: &mut Context<Self>) -> Div {
        if let Some(err) = &self.cloze_error {
            col = col.child(
                island(&self.look)
                    .w_full()
                    .max_w(px(max_w))
                    .p(px(12.))
                    .flex()
                    .items_center()
                    .gap(px(8.))
                    .child(icon(Icon::Alert, px(16.), self.warn_color()))
                    .child(div().flex_1().text_size(px(13.5)).text_color(self.ink()).child(err.clone())),
            );
        }

        if self.cloze_loading {
            return col.child(
                div()
                    .py(px(18.))
                    .text_size(px(14.))
                    .text_color(self.secondary())
                    .child("Loading cloze card…"),
            );
        }

        let Some(card) = &self.cloze_card else {
            return col.child(
                island(&self.look)
                    .w_full()
                    .max_w(px(max_w))
                    .p(px(18.))
                    .flex()
                    .flex_col()
                    .items_center()
                    .gap(px(10.))
                    .child(
                        div()
                            .text_size(px(14.))
                            .text_color(self.secondary())
                            .child("Fill in the blank using context sentences from your deck or pack."),
                    )
                    .child(self.pill_button(
                        "kotoba-cloze-load",
                        "Start Cloze Drill",
                        true,
                        cx,
                        |this, _, cx| this.fetch_cloze_card(cx),
                    )),
            );
        };

        let in_srs = !card.card_id.is_empty()
            && self
                .vocab
                .cards
                .iter()
                .any(|c| c.id == card.card_id || c.word == card.word);
        let full_tts = card.full_sentence.clone();
        let word_again = card.word.clone();
        let word_good = card.word.clone();

        let mut ccard = island(&self.look)
            .w_full()
            .max_w(px(max_w))
            .p(px(18.))
            .flex()
            .flex_col()
            .gap(px(10.))
            .child(
                div()
                    .flex()
                    .items_center()
                    .justify_between()
                    .gap(px(8.))
                    .child(
                        div()
                            .text_size(px(11.5))
                            .font_weight(FontWeight::BOLD)
                            .text_color(self.secondary())
                            .child("CLOZE IN CONTEXT"),
                    )
                    .child(chip(&self.look).child(card.level.clone())),
            )
            .child(
                div()
                    .text_size(px(21.))
                    .font_weight(FontWeight::SEMIBOLD)
                    .line_height(relative(1.5))
                    .text_color(self.ink())
                    .child(card.prompt_sentence.clone()),
            );

        if !card.meaning.is_empty() {
            ccard = ccard.child(
                div()
                    .px(px(10.))
                    .py(px(6.))
                    .rounded(px(10.))
                    .bg(color(self.look.accent, 0.12))
                    .text_size(px(13.))
                    .text_color(self.accent_text())
                    .child(format!("Hint: {}", card.meaning)),
            );
        }

        if self.cloze_revealed {
            let mut ans_box = div()
                .w_full()
                .p(px(12.))
                .rounded(px(12.))
                .bg(color(self.look.palette.foreground, 0.06))
                .flex()
                .flex_col()
                .gap(px(4.))
                .child(
                    div()
                        .flex()
                        .items_baseline()
                        .gap(px(8.))
                        .flex_wrap()
                        .child(
                            div()
                                .text_size(px(20.))
                                .font_weight(FontWeight::BOLD)
                                .text_color(self.good_color())
                                .child(card.answer.clone()),
                        )
                        .child(
                            div()
                                .text_size(px(13.5))
                                .text_color(self.secondary())
                                .child(card.reading.clone()),
                        ),
                )
                .child(
                    div()
                        .text_size(px(15.5))
                        .line_height(relative(1.45))
                        .text_color(self.ink())
                        .child(card.full_sentence.clone()),
                );
            if !full_tts.is_empty() {
                ans_box = ans_box.child(div().pt(px(4.)).child(self.pill_button(
                    "kotoba-cloze-hear",
                    "Hear sentence",
                    false,
                    cx,
                    move |this, _, cx| this.play_tts_text(full_tts.clone(), 0.90, "ja", cx),
                )));
            }
            ccard = ccard.child(ans_box);

            let mut actions = div()
                .flex()
                .items_center()
                .gap(px(6.))
                .flex_wrap()
                .pt(px(2.));
            if in_srs {
                actions = actions
                    .child(self.pill_button(
                        "kotoba-cloze-again",
                        "Again",
                        false,
                        cx,
                        move |this, _, cx| this.grade_cloze_card(word_again.clone(), "again", cx),
                    ))
                    .child(self.pill_button(
                        "kotoba-cloze-good",
                        "Good",
                        true,
                        cx,
                        move |this, _, cx| this.grade_cloze_card(word_good.clone(), "good", cx),
                    ));
            }
            actions = actions.child(self.pill_button(
                "kotoba-cloze-next",
                "Next Cloze",
                !in_srs,
                cx,
                |this, _, cx| this.fetch_cloze_card(cx),
            ));
            ccard = ccard.child(actions);
        } else {
            ccard = ccard.child(
                div().flex().items_center().gap(px(6.)).child(self.pill_button(
                    "kotoba-cloze-reveal",
                    "Reveal Answer",
                    true,
                    cx,
                    |this, _, cx| {
                        this.cloze_revealed = true;
                        cx.notify();
                    },
                )),
            );
        }

        col.child(ccard)
    }
}
