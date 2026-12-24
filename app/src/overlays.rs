//! Modal sheets: Scenarios, Sessions, Progress, and Settings (Server + Bearer + BYO-LLM).

use denial_look::INSET;
use denial_look::mobile::GESTURE_INSET;
use denial_look_gpui::{Icon, chip, color, control_fill, icon, modal_sheet};
use gpui::{Context, FontWeight, ScrollHandle, Stateful, div, prelude::*, px, relative};
use kotoba_client::content::{JLPT_LEVELS, LLM_PRESET_ORDER, TTS_BACKEND_ORDER};
use kotoba_client::models::{Scenario, save_settings};

use crate::{Kotoba, Overlay, ProgressSubTab};

impl Kotoba {
    // --------------------------------------------------- Scenarios sheet

    pub(crate) fn scenario_sheet(&self, vw: f32, vh: f32, cx: &mut Context<Self>) -> Option<Stateful<gpui::Div>> {
        if self.overlay != Some(Overlay::Scenarios) {
            return None;
        }
        let sheet_h = (vh * 0.78).clamp(340.0, 760.0);
        let level = self.scenario_level.clone();
        let mut levels = vec!["All".to_owned()];
        levels.extend(self.active_tiers());
        let mut level_row = div().flex().items_center().gap(px(5.)).flex_wrap();
        for (i, lv) in levels.iter().enumerate() {
            let active = level == *lv;
            let lv_s = lv.clone();
            level_row = level_row.child(self.pill_button(
                ("kotoba-sc-lv", i),
                lv.clone(),
                active,
                cx,
                move |this, _, cx| {
                    this.scenario_level = lv_s.clone();
                    this.sheet_scroll = ScrollHandle::new();
                    cx.notify();
                },
            ));
        }

        let mut list = div()
            .id("kotoba-scenario-scroll")
            .flex_1()
            .min_h(px(0.))
            .overflow_y_scroll()
            .track_scroll(&self.sheet_scroll)
            .flex()
            .flex_col()
            .gap(px(6.))
            .pr(px(2.));

        list = list.child(
            div()
                .id("kotoba-sc-free")
                .w_full()
                .min_h(px(54.))
                .flex()
                .items_center()
                .gap(px(10.))
                .p(px(12.))
                .rounded(px(14.))
                .bg(if self.scenario.is_none() {
                    color(self.look.accent, 0.16)
                } else {
                    control_fill(&self.look)
                })
                .cursor_pointer()
                .on_click(cx.listener(|this, _: &gpui::ClickEvent, window, cx| this.start_free_chat(window, cx)))
                .child(
                    div()
                        .size(px(36.))
                        .rounded_full()
                        .bg(color(self.look.accent, 0.2))
                        .flex()
                        .items_center()
                        .justify_center()
                        .child(icon(Icon::Message, px(18.), self.accent_text())),
                )
                .child(
                    div()
                        .flex_1()
                        .min_w(px(0.))
                        .flex()
                        .flex_col()
                        .child(div().text_size(px(15.)).font_weight(FontWeight::SEMIBOLD).child("Free chat"))
                        .child(div().text_size(px(12.)).text_color(self.secondary()).truncate().child("Ask anything or talk in Japanese")),
                )
                .child(chip(&self.look).child("Any level")),
        );

        let items: Vec<Scenario> = self
            .scenarios
            .iter()
            .filter(|s| level == "All" || s.level == level)
            .cloned()
            .collect();
        if items.is_empty() {
            let mut empty = div().w_full().py(px(24.)).flex().flex_col().items_center().gap(px(8.));
            if let Some(err) = &self.scenario_error {
                empty = empty
                    .child(div().text_size(px(13.)).text_color(self.error_color()).child(err.clone()))
                    .child(self.pill_button("kotoba-scenario-retry", "Retry", true, cx, |this, _, cx| {
                        this.refresh_scenarios(cx);
                    }));
            } else {
                empty = empty.child(div().text_size(px(14.)).text_color(self.secondary()).child("No scenarios at this level."));
            }
            list = list.child(empty);
        }
        for sc in items {
            let level_s = sc.level.clone();
            let title = sc.title_ja.clone();
            let subtitle = format!("{} · {}", sc.en, sc.role_hint());
            let sc_id = sc.id;
            let sc_for_click = sc.clone();
            list = list.child(
                div()
                    .id(("kotoba-sc", sc_id))
                    .w_full()
                    .min_h(px(54.))
                    .flex()
                    .items_center()
                    .gap(px(10.))
                    .p(px(12.))
                    .rounded(px(14.))
                    .bg(control_fill(&self.look))
                    .cursor_pointer()
                    .on_click(cx.listener(move |this, _: &gpui::ClickEvent, window, cx| {
                        this.choose_scenario(sc_for_click.clone(), window, cx);
                    }))
                    .child(
                        div()
                            .flex_1()
                            .min_w(px(0.))
                            .flex()
                            .flex_col()
                            .gap(px(2.))
                            .child(div().text_size(px(15.5)).font_weight(FontWeight::SEMIBOLD).child(title))
                            .child(div().text_size(px(12.)).text_color(self.secondary()).truncate().child(subtitle)),
                    )
                    .child(chip(&self.look).child(level_s)),
            );
        }

        let sheet = modal_sheet(&self.look)
            .id("kotoba-scenario-sheet")
            .h(px(sheet_h))
            .px(px(14.))
            .pt(px(14.))
            .pb(px(GESTURE_INSET + INSET))
            .flex()
            .flex_col()
            .gap(px(10.))
            .on_click(|_, _, cx| cx.stop_propagation())
            .child(self.sheet_grabber())
            .child(self.sheet_header("Choose a roleplay", "Kotoba plays the other role and corrects you in character.", Some(self.sheet_close(cx))))
            .child(level_row)
            .child(list);
        Some(self.sheet_layer(sheet, vw))
    }

    // --------------------------------------------------- Sessions sheet

    pub(crate) fn sessions_sheet(&self, vw: f32, vh: f32, cx: &mut Context<Self>) -> Option<Stateful<gpui::Div>> {
        if self.overlay != Some(Overlay::Sessions) {
            return None;
        }
        let sheet_h = (vh * 0.76).clamp(340.0, 740.0);
        let mut list = div()
            .id("kotoba-sessions-scroll")
            .flex_1()
            .min_h(px(0.))
            .overflow_y_scroll()
            .track_scroll(&self.sheet_scroll)
            .flex()
            .flex_col()
            .gap(px(7.))
            .pr(px(2.));

        if let Some(err) = &self.sessions_error {
            list = list.child(div().text_size(px(13.)).text_color(self.error_color()).child(err.clone()));
        }
        if self.sessions_loading {
            list = list.child(div().py(px(16.)).text_size(px(13.5)).text_color(self.secondary()).child("Loading sessions…"));
        } else if self.sessions.is_empty() {
            list = list.child(div().py(px(16.)).text_size(px(13.5)).text_color(self.secondary()).child("No saved sessions yet. Start chatting or tap New Chat."));
        } else {
            for (i, s) in self.sessions.iter().enumerate() {
                let active = self.session_id.as_deref() == Some(s.id.as_str());
                let sid_open = s.id.clone();
                let sid_del = s.id.clone();
                list = list.child(
                    div()
                        .w_full()
                        .flex()
                        .items_center()
                        .gap(px(6.))
                        .child(
                            div()
                                .id(("kotoba-sess-open", i))
                                .flex_1()
                                .min_w(px(0.))
                                .min_h(px(52.))
                                .p(px(12.))
                                .rounded(px(14.))
                                .bg(if active {
                                    color(self.look.accent, 0.18)
                                } else {
                                    control_fill(&self.look)
                                })
                                .flex()
                                .items_center()
                                .justify_between()
                                .gap(px(8.))
                                .cursor_pointer()
                                .on_click(cx.listener(move |this, _: &gpui::ClickEvent, window, cx| {
                                    this.load_session(sid_open.clone(), window, cx);
                                }))
                                .child(
                                    div()
                                        .flex_1()
                                        .min_w(px(0.))
                                        .flex()
                                        .flex_col()
                                        .gap(px(2.))
                                        .child(div().text_size(px(15.)).font_weight(FontWeight::SEMIBOLD).truncate().child(s.title.clone()))
                                        .child(div().text_size(px(12.)).text_color(self.secondary()).child(format!("{} messages · {}", s.message_count, s.mode))),
                                ),
                        )
                        .child(self.icon_button(
                            ("kotoba-sess-del", i),
                            Icon::Delete,
                            44.0,
                            18.0,
                            control_fill(&self.look),
                            self.error_color(),
                            cx,
                            move |this, _, cx| this.delete_session(sid_del.clone(), cx),
                        )),
                );
            }
        }

        let sheet = modal_sheet(&self.look)
            .id("kotoba-sessions-sheet")
            .h(px(sheet_h))
            .px(px(14.))
            .pt(px(14.))
            .pb(px(GESTURE_INSET + INSET))
            .flex()
            .flex_col()
            .gap(px(10.))
            .on_click(|_, _, cx| cx.stop_propagation())
            .child(self.sheet_grabber())
            .child(self.sheet_header("Sessions", "Switch, create, or delete synced server chats.", Some(self.sheet_close(cx))))
            .child(
                div()
                    .flex()
                    .items_center()
                    .gap(px(6.))
                    .child(self.pill_button("kotoba-sess-new", "New chat", true, cx, |this, window, cx| {
                        this.start_free_chat(window, cx)
                    }))
                    .child(self.pill_button("kotoba-sess-refresh", "Refresh", false, cx, |this, _, cx| {
                        this.refresh_sessions(cx)
                    })),
            )
            .child(list);
        Some(self.sheet_layer(sheet, vw))
    }

    // --------------------------------------------------- Progress sheet

    pub(crate) fn progress_sheet(&self, vw: f32, vh: f32, cx: &mut Context<Self>) -> Option<Stateful<gpui::Div>> {
        if self.overlay != Some(Overlay::Progress) {
            return None;
        }
        let sheet_h = (vh * 0.82).clamp(380.0, 800.0);

        // Sub-tab pill bar: Overview | Unit Path | Script | Mistakes | Journal
        let sub_tabs = div()
            .flex()
            .items_center()
            .gap(px(5.))
            .flex_wrap()
            .child(self.pill_button(
                "kotoba-prog-tab-overview",
                "Overview",
                self.progress_tab == ProgressSubTab::Overview,
                cx,
                |this, _, cx| {
                    this.progress_tab = ProgressSubTab::Overview;
                    this.sheet_scroll = ScrollHandle::new();
                    cx.notify();
                },
            ))
            .child(self.pill_button(
                "kotoba-prog-tab-units",
                "Unit Path",
                self.progress_tab == ProgressSubTab::Units,
                cx,
                |this, _, cx| {
                    this.progress_tab = ProgressSubTab::Units;
                    this.sheet_scroll = ScrollHandle::new();
                    this.refresh_curriculum_units(cx);
                },
            ))
            .child(self.pill_button(
                "kotoba-prog-tab-script",
                "Script",
                self.progress_tab == ProgressSubTab::Script,
                cx,
                |this, _, cx| {
                    this.progress_tab = ProgressSubTab::Script;
                    this.sheet_scroll = ScrollHandle::new();
                    this.refresh_script_deck(cx);
                },
            ))
            .child(self.pill_button(
                "kotoba-prog-tab-mistakes",
                "Mistakes",
                self.progress_tab == ProgressSubTab::Mistakes,
                cx,
                |this, _, cx| {
                    this.progress_tab = ProgressSubTab::Mistakes;
                    this.sheet_scroll = ScrollHandle::new();
                    this.refresh_mistakes(cx);
                },
            ))
            .child(self.pill_button(
                "kotoba-prog-tab-journal",
                "Journal",
                self.progress_tab == ProgressSubTab::Journal,
                cx,
                |this, _, cx| {
                    this.progress_tab = ProgressSubTab::Journal;
                    this.sheet_scroll = ScrollHandle::new();
                    this.refresh_journal(cx);
                },
            ));

        let mut body = div()
            .id("kotoba-progress-scroll")
            .flex_1()
            .min_h(px(0.))
            .overflow_y_scroll()
            .track_scroll(&self.sheet_scroll)
            .flex()
            .flex_col()
            .gap(px(10.))
            .pr(px(2.));

        if self.progress_tab == ProgressSubTab::Units {
            body = self.append_progress_units(body, cx);
            let sheet = modal_sheet(&self.look)
                .id("kotoba-progress-sheet")
                .h(px(sheet_h))
                .px(px(14.))
                .pt(px(14.))
                .pb(px(GESTURE_INSET + INSET))
                .flex()
                .flex_col()
                .gap(px(10.))
                .on_click(|_, _, cx| cx.stop_propagation())
                .child(self.sheet_grabber())
                .child(self.sheet_header("Learner Progress", "Guided Unit Path, Script, Mistakes & Journal.", Some(self.sheet_close(cx))))
                .child(sub_tabs)
                .child(body);
            return Some(self.sheet_layer(sheet, vw));
        }
        if self.progress_tab == ProgressSubTab::Script {
            body = self.append_progress_script(body, cx);
            let sheet = modal_sheet(&self.look)
                .id("kotoba-progress-sheet")
                .h(px(sheet_h))
                .px(px(14.))
                .pt(px(14.))
                .pb(px(GESTURE_INSET + INSET))
                .flex()
                .flex_col()
                .gap(px(10.))
                .on_click(|_, _, cx| cx.stop_propagation())
                .child(self.sheet_grabber())
                .child(self.sheet_header("Learner Progress", "Script & Alphabet Trainer.", Some(self.sheet_close(cx))))
                .child(sub_tabs)
                .child(body);
            return Some(self.sheet_layer(sheet, vw));
        }
        if self.progress_tab == ProgressSubTab::Mistakes {
            body = self.append_progress_mistakes(body, cx);
            let sheet = modal_sheet(&self.look)
                .id("kotoba-progress-sheet")
                .h(px(sheet_h))
                .px(px(14.))
                .pt(px(14.))
                .pb(px(GESTURE_INSET + INSET))
                .flex()
                .flex_col()
                .gap(px(10.))
                .on_click(|_, _, cx| cx.stop_propagation())
                .child(self.sheet_grabber())
                .child(self.sheet_header("Learner Progress", "Mistake Notebook & Natural Phrasing.", Some(self.sheet_close(cx))))
                .child(sub_tabs)
                .child(body);
            return Some(self.sheet_layer(sheet, vw));
        }
        if self.progress_tab == ProgressSubTab::Journal {
            body = self.append_progress_journal(body, cx);
            let sheet = modal_sheet(&self.look)
                .id("kotoba-progress-sheet")
                .h(px(sheet_h))
                .px(px(14.))
                .pt(px(14.))
                .pb(px(GESTURE_INSET + INSET))
                .flex()
                .flex_col()
                .gap(px(10.))
                .on_click(|_, _, cx| cx.stop_propagation())
                .child(self.sheet_grabber())
                .child(self.sheet_header("Learner Progress", "Writing & Journal Coach.", Some(self.sheet_close(cx))))
                .child(sub_tabs)
                .child(body);
            return Some(self.sheet_layer(sheet, vw));
        }

        if let Some(err) = &self.progress_error {
            body = body.child(div().text_size(px(13.)).text_color(self.error_color()).child(err.clone()));
        }

        // Catch Up with AI card
        let mut catchup_card = div()
            .p(px(12.))
            .rounded(px(14.))
            .bg(control_fill(&self.look))
            .flex()
            .flex_col()
            .gap(px(8.))
            .child(
                div()
                    .flex()
                    .flex_col()
                    .gap(px(2.))
                    .child(
                        div()
                            .text_size(px(12.))
                            .font_weight(FontWeight::BOLD)
                            .text_color(self.accent_text())
                            .child("CATCH UP WITH AI"),
                    )
                    .child(
                        div()
                            .text_size(px(12.))
                            .text_color(self.secondary())
                            .line_height(relative(1.35))
                            .child("Paste your study background to calibrate level, known vocab, weak spots, and notes."),
                    ),
            )
            .child(
                div()
                    .min_h(px(58.))
                    .px(px(10.))
                    .py(px(8.))
                    .rounded(px(12.))
                    .bg(color(self.look.palette.foreground, 0.05))
                    .flex()
                    .items_center()
                    .text_color(self.ink())
                    .child(self.catchup_input.clone()),
            )
            .child(
                div()
                    .flex()
                    .items_center()
                    .justify_end()
                    .child(self.pill_button(
                        "kotoba-catchup-run",
                        if self.catchup_pending {
                            "Calibrating…"
                        } else {
                            "Calibrate"
                        },
                        true,
                        cx,
                        |this, _, cx| this.run_catchup_progress(cx),
                    )),
            );

        if let Some(err) = &self.catchup_error {
            catchup_card = catchup_card.child(
                div()
                    .text_size(px(12.5))
                    .text_color(self.error_color())
                    .child(err.clone()),
            );
        }

        if let Some(res) = &self.catchup_result {
            let mut result_box = div()
                .p(px(10.))
                .rounded(px(12.))
                .bg(color(self.look.accent, 0.12))
                .flex()
                .flex_col()
                .gap(px(6.));

            let mut badges = div().flex().items_center().gap(px(5.)).flex_wrap();
            let mut has_badges = false;
            if !res.level.is_empty() {
                has_badges = true;
                badges = badges.child(chip(&self.look).child(format!("Level: {}", res.level)));
            }
            for ev in &res.tool_events {
                has_badges = true;
                let label = if ev.label.is_empty() {
                    ev.tool.clone()
                } else {
                    ev.label.clone()
                };
                badges = badges.child(chip(&self.look).child(label));
            }
            if has_badges {
                result_box = result_box.child(badges);
            }

            if !res.summary.reply.is_empty() {
                result_box = result_box.child(
                    div()
                        .text_size(px(13.))
                        .line_height(relative(1.4))
                        .text_color(self.ink())
                        .child(res.summary.reply.clone()),
                );
            }
            if !res.summary.tip.is_empty() {
                result_box = result_box.child(
                    div()
                        .text_size(px(12.))
                        .line_height(relative(1.35))
                        .text_color(self.secondary())
                        .child(res.summary.tip.clone()),
                );
            }
            catchup_card = catchup_card.child(result_box);
        }

        body = body.child(catchup_card);
        if self.progress_loading {
            body = body.child(div().py(px(16.)).text_size(px(13.5)).text_color(self.secondary()).child("Loading learner progress…"));
        } else if let Some(p) = &self.progress {
            // Level & Vocab summary
            body = body.child(
                div()
                    .p(px(12.))
                    .rounded(px(14.))
                    .bg(control_fill(&self.look))
                    .flex()
                    .items_center()
                    .justify_between()
                    .gap(px(8.))
                    .child(
                        div()
                            .flex()
                            .flex_col()
                            .gap(px(2.))
                            .child(div().text_size(px(12.)).text_color(self.secondary()).child("TARGET JLPT LEVEL"))
                            .child(div().text_size(px(20.)).font_weight(FontWeight::BOLD).child(p.level.clone())),
                    )
                    .child(self.pill_button("kotoba-prog-cycle-lvl", "Cycle level", false, cx, |this, _, cx| {
                        this.level_cycle(cx);
                        this.refresh_progress(cx);
                    })),
            );

            body = body.child(
                div()
                    .flex()
                    .items_center()
                    .gap(px(6.))
                    .flex_wrap()
                    .child(self.stat_chip(format!("Total vocab: {}", p.vocab.total)))
                    .child(self.stat_chip(format!("Due: {}", p.vocab.due + p.vocab.new)))
                    .child(self.stat_chip(format!("Learning: {}", p.vocab.learning)))
                    .child(self.stat_chip(format!("Mastered: {}", p.vocab.mastered))),
            );

            let active: Vec<_> = p.errors.iter().filter(|e| !e.resolved).collect();
            let resolved: Vec<_> = p.errors.iter().filter(|e| e.resolved).collect();

            body = body.child(
                div()
                    .text_size(px(12.))
                    .font_weight(FontWeight::BOLD)
                    .text_color(self.secondary())
                    .child(format!("ACTIVE WEAK SPOTS ({})", active.len())),
            );
            if active.is_empty() {
                body = body.child(div().text_size(px(13.5)).text_color(self.secondary()).child("No active error patterns tracked yet."));
            } else {
                for (i, ep) in active.iter().enumerate() {
                    let pat = ep.pattern.clone();
                    body = body.child(
                        div()
                            .p(px(12.))
                            .rounded(px(14.))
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
                                            .items_center()
                                            .gap(px(6.))
                                            .child(div().text_size(px(14.5)).font_weight(FontWeight::SEMIBOLD).child(ep.pattern.replace('_', " ")))
                                            .child(chip(&self.look).child(format!("{} · x{}", ep.category, ep.count))),
                                    )
                                    .child(div().text_size(px(12.5)).text_color(self.secondary()).child(if ep.note.is_empty() {
                                        ep.last_example.clone()
                                    } else {
                                        ep.note.clone()
                                    })),
                            )
                            .child(self.pill_button(("kotoba-resolve-err", i), "Resolve", false, cx, move |this, _, cx| {
                                this.resolve_error_pattern(pat.clone(), cx);
                            })),
                    );
                }
            }

            if !resolved.is_empty() {
                body = body.child(
                    div()
                        .pt(px(4.))
                        .text_size(px(12.))
                        .font_weight(FontWeight::BOLD)
                        .text_color(self.good_color())
                        .child(format!("RESOLVED ({})", resolved.len())),
                );
                for ep in resolved {
                    body = body.child(
                        div()
                            .p(px(10.))
                            .rounded(px(12.))
                            .bg(self.good_color().opacity(0.12))
                            .flex()
                            .items_center()
                            .justify_between()
                            .child(div().text_size(px(13.5)).child(ep.pattern.replace('_', " ")))
                            .child(div().text_size(px(11.5)).text_color(self.secondary()).child(ep.category.clone())),
                    );
                }
            }
        }

        // Grammar & Can-Do Milestones section
        body = body.child(
            div()
                .pt(px(6.))
                .text_size(px(12.))
                .font_weight(FontWeight::BOLD)
                .text_color(self.secondary())
                .child(format!(
                    "GRAMMAR & CAN-DO MILESTONES ({})",
                    self.grammar_milestones.len()
                )),
        );
        if let Some(err) = &self.grammar_error {
            body = body.child(
                div()
                    .text_size(px(12.5))
                    .text_color(self.error_color())
                    .child(err.clone()),
            );
        }
        if self.grammar_loading {
            body = body.child(
                div()
                    .py(px(8.))
                    .text_size(px(13.))
                    .text_color(self.secondary())
                    .child("Loading grammar milestones…"),
            );
        } else if self.grammar_milestones.is_empty() {
            body = body.child(
                div()
                    .text_size(px(13.))
                    .text_color(self.secondary())
                    .child("No grammar milestones available for this language pair yet."),
            );
        } else {
            let mut tiers_seen: Vec<String> = Vec::new();
            for gm in &self.grammar_milestones {
                let t = if gm.tier.is_empty() {
                    "Core".to_owned()
                } else {
                    gm.tier.clone()
                };
                if !tiers_seen.contains(&t) {
                    tiers_seen.push(t);
                }
            }
            let mut gm_idx = 0usize;
            for tier_group in tiers_seen {
                body = body.child(
                    div()
                        .pt(px(2.))
                        .flex()
                        .items_center()
                        .gap(px(6.))
                        .child(
                            chip(&self.look)
                                .bg(color(self.look.accent, 0.16))
                                .text_color(self.accent_text())
                                .child(tier_group.clone()),
                        ),
                );
                for gm in self.grammar_milestones.iter().filter(|m| {
                    let t = if m.tier.is_empty() { "Core" } else { m.tier.as_str() };
                    t == tier_group
                }) {
                    let status = if gm.status.is_empty() {
                        "unseen".to_owned()
                    } else {
                        gm.status.clone()
                    };
                    let (status_bg, status_fg) = match status.as_str() {
                        "mastered" => (self.good_color().opacity(0.18), self.good_color()),
                        "practicing" => (self.warn_color().opacity(0.18), self.warn_color()),
                        _ => (color(self.look.palette.foreground, 0.08), self.secondary()),
                    };
                    let btn_label = match status.as_str() {
                        "unseen" => "Mark Practicing",
                        "practicing" => "Mark Mastered",
                        _ => "Reset",
                    };
                    let pid = gm.pattern_id.clone();
                    let cur_status = status.clone();
                    let tier_str = gm.tier.clone();

                    let mut info_col = div()
                        .flex_1()
                        .min_w(px(0.))
                        .flex()
                        .flex_col()
                        .gap(px(3.))
                        .child(
                            div()
                                .flex()
                                .items_center()
                                .gap(px(6.))
                                .flex_wrap()
                                .child(
                                    div()
                                        .text_size(px(14.5))
                                        .font_weight(FontWeight::SEMIBOLD)
                                        .child(if gm.title.is_empty() {
                                            gm.pattern_id.clone()
                                        } else {
                                            gm.title.clone()
                                        }),
                                )
                                .child(
                                    div()
                                        .px(px(7.))
                                        .py(px(2.))
                                        .rounded_full()
                                        .bg(status_bg)
                                        .text_size(px(11.))
                                        .font_weight(FontWeight::BOLD)
                                        .text_color(status_fg)
                                        .child(status.clone()),
                                ),
                        );
                    if !gm.description.is_empty() {
                        info_col = info_col.child(
                            div()
                                .text_size(px(12.5))
                                .line_height(relative(1.35))
                                .text_color(self.secondary())
                                .child(gm.description.clone()),
                        );
                    }
                    if !gm.example.is_empty() {
                        info_col = info_col.child(
                            div()
                                .text_size(px(12.5))
                                .text_color(self.ink())
                                .child(gm.example.clone()),
                        );
                    }

                    body = body.child(
                        div()
                            .p(px(11.))
                            .rounded(px(13.))
                            .bg(control_fill(&self.look))
                            .flex()
                            .items_center()
                            .gap(px(8.))
                            .child(info_col)
                            .child(self.pill_button(
                                ("kotoba-gm-toggle", gm_idx),
                                btn_label,
                                status == "unseen",
                                cx,
                                move |this, _, cx| {
                                    this.cycle_grammar_milestone(
                                        pid.clone(),
                                        cur_status.clone(),
                                        tier_str.clone(),
                                        cx,
                                    );
                                },
                            )),
                    );
                    gm_idx += 1;
                }
            }
        }

        // Living Pair Notes section
        body = body.child(
            div()
                .pt(px(6.))
                .text_size(px(12.))
                .font_weight(FontWeight::BOLD)
                .text_color(self.secondary())
                .child(format!(
                    "LIVING PAIR NOTES ({} → {}, {})",
                    self.source_lang.to_uppercase(),
                    self.target_lang.to_uppercase(),
                    self.pair_notes.len()
                )),
        );

        // Quick-add input row for personal pair notes
        body = body.child(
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
                        .child(self.pair_note_input.clone()),
                )
                .child(self.pill_button(
                    "kotoba-pair-note-add",
                    if self.pair_note_saving { "Saving…" } else { "Add note" },
                    true,
                    cx,
                    |this, _, cx| this.save_pair_note_from_input(cx),
                )),
        );

        if self.pair_notes_loading {
            body = body.child(
                div()
                    .py(px(8.))
                    .text_size(px(13.))
                    .text_color(self.secondary())
                    .child("Loading pair notes…"),
            );
        } else if self.pair_notes.is_empty() {
            body = body.child(
                div()
                    .text_size(px(13.))
                    .text_color(self.secondary())
                    .child("No living notes for this language pair yet. Add one above or chat with your tutor."),
            );
        } else {
            for (i, pn) in self.pair_notes.iter().enumerate() {
                let note_id = pn.id;
                let cat_label = pn.category.replace('_', " ");
                let src_label = if pn.source.is_empty() {
                    "tutor".to_owned()
                } else {
                    pn.source.clone()
                };
                body = body.child(
                    div()
                        .p(px(11.))
                        .rounded(px(13.))
                        .bg(control_fill(&self.look))
                        .flex()
                        .items_start()
                        .gap(px(8.))
                        .child(
                            div()
                                .flex_1()
                                .min_w(px(0.))
                                .flex()
                                .flex_col()
                                .gap(px(4.))
                                .child(
                                    div()
                                        .flex()
                                        .items_center()
                                        .gap(px(6.))
                                        .flex_wrap()
                                        .child(chip(&self.look).child(cat_label))
                                        .child(
                                            div()
                                                .text_size(px(11.))
                                                .text_color(self.secondary())
                                                .child(src_label),
                                        ),
                                )
                                .child(
                                    div()
                                        .text_size(px(13.5))
                                        .line_height(relative(1.4))
                                        .text_color(self.ink())
                                        .child(pn.note.clone()),
                                ),
                        )
                        .child(self.icon_button(
                            ("kotoba-pair-note-del", i),
                            Icon::Delete,
                            40.0,
                            16.0,
                            color(self.look.palette.foreground, 0.06),
                            self.error_color(),
                            cx,
                            move |this, _, cx| this.delete_pair_note(note_id, cx),
                        )),
                );
            }
        }

        let sheet = modal_sheet(&self.look)
            .id("kotoba-progress-sheet")
            .h(px(sheet_h))
            .px(px(14.))
            .pt(px(14.))
            .pb(px(GESTURE_INSET + INSET))
            .flex()
            .flex_col()
            .gap(px(10.))
            .on_click(|_, _, cx| cx.stop_propagation())
            .child(self.sheet_grabber())
            .child(self.sheet_header("Learner Progress", "JLPT level, SRS stats, and pronunciation/grammar weak spots.", Some(self.sheet_close(cx))))
            .child(sub_tabs)
            .child(body);
        Some(self.sheet_layer(sheet, vw))
    }

    fn append_progress_units(&self, mut body: Stateful<gpui::Div>, cx: &mut Context<Self>) -> Stateful<gpui::Div> {
        if let Some(err) = &self.curriculum_error {
            body = body.child(div().text_size(px(13.)).text_color(self.error_color()).child(err.clone()));
        }
        if self.curriculum_loading {
            return body.child(div().py(px(14.)).text_size(px(13.5)).text_color(self.secondary()).child("Loading guided unit path…"));
        }
        if self.curriculum_units.is_empty() {
            return body.child(
                div()
                    .py(px(14.))
                    .flex()
                    .flex_col()
                    .gap(px(8.))
                    .child(div().text_size(px(13.5)).text_color(self.secondary()).child("No curriculum units loaded yet."))
                    .child(self.pill_button("kotoba-units-reload", "Reload Units", true, cx, |this, _, cx| {
                        this.refresh_curriculum_units(cx);
                    })),
            );
        }
        for u in &self.curriculum_units {
            let pct = u.progress_pct.clamp(0.0, 100.0);
            let known_v = u.vocab.iter().filter(|v| v.known).count();
            let mastered_g = u.grammar.iter().filter(|g| g.status == "mastered").count();
            let status_color = if u.unlocked { self.good_color() } else { self.secondary() };
            let mut ucard = div()
                .p(px(12.))
                .rounded(px(14.))
                .bg(control_fill(&self.look))
                .flex()
                .flex_col()
                .gap(px(7.))
                .child(
                    div()
                        .flex()
                        .items_center()
                        .justify_between()
                        .gap(px(6.))
                        .flex_wrap()
                        .child(
                            div()
                                .flex()
                                .items_center()
                                .gap(px(6.))
                                .child(
                                    div()
                                        .text_size(px(14.5))
                                        .font_weight(FontWeight::SEMIBOLD)
                                        .child(format!("Unit {}: {}", u.unit_number, u.title)),
                                )
                                .child(chip(&self.look).child(u.tier.clone())),
                        )
                        .child(
                            div()
                                .px(px(8.))
                                .py(px(2.))
                                .rounded_full()
                                .bg(status_color.opacity(0.18))
                                .text_size(px(11.))
                                .font_weight(FontWeight::BOLD)
                                .text_color(status_color)
                                .child(if u.unlocked {
                                    format!("Unlocked · {:.0}%", pct)
                                } else {
                                    "Locked".to_owned()
                                }),
                        ),
                );
            if !u.subtitle.is_empty() {
                ucard = ucard.child(
                    div()
                        .text_size(px(12.5))
                        .text_color(self.secondary())
                        .child(u.subtitle.clone()),
                );
            }
            // Progress bar
            ucard = ucard
                .child(
                    div()
                        .w_full()
                        .h(px(7.))
                        .rounded_full()
                        .bg(color(self.look.palette.foreground, 0.1))
                        .child(
                            div()
                                .h(px(7.))
                                .w(gpui::relative(pct / 100.0))
                                .rounded_full()
                                .bg(if u.unlocked { self.accent() } else { self.secondary() }),
                        ),
                )
                .child(
                    div()
                        .flex()
                        .items_center()
                        .gap(px(6.))
                        .flex_wrap()
                        .child(self.stat_chip(format!("Vocab: {}/{}", known_v, u.vocab.len())))
                        .child(self.stat_chip(format!("Grammar: {}/{}", mastered_g, u.grammar.len())))
                        .when_some(u.boss_scenario.clone(), |el, boss| {
                            el.child(chip(&self.look).child(format!("Boss: {}", boss.title)))
                        }),
                );
            body = body.child(ucard);
        }
        body
    }

    fn append_progress_script(&self, mut body: Stateful<gpui::Div>, cx: &mut Context<Self>) -> Stateful<gpui::Div> {
        if let Some(err) = &self.script_error {
            body = body.child(div().text_size(px(13.)).text_color(self.error_color()).child(err.clone()));
        }

        // Top action row
        body = body.child(
            div()
                .flex()
                .items_center()
                .justify_between()
                .gap(px(8.))
                .flex_wrap()
                .child(
                    div()
                        .text_size(px(12.5))
                        .font_weight(FontWeight::BOLD)
                        .text_color(self.secondary())
                        .child(
                            self.script_deck
                                .as_ref()
                                .map(|d| format!("{} ({} chars)", d.script_name, d.items.len()))
                                .unwrap_or_else(|| "SCRIPT TRAINER".to_owned()),
                        ),
                )
                .child(self.pill_button(
                    "kotoba-script-quiz-start",
                    if self.script_quiz.is_some() { "New Quiz" } else { "Start 4-Choice Quiz" },
                    true,
                    cx,
                    |this, _, cx| this.start_script_quiz(cx),
                )),
        );

        // Interactive 4-choice Script Quiz
        if let Some(quiz) = &self.script_quiz {
            if let Some(q) = quiz.questions.get(self.script_quiz_index) {
                let total = quiz.questions.len();
                let mut qcard = div()
                    .p(px(14.))
                    .rounded(px(14.))
                    .bg(color(self.look.accent, 0.10))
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
                            .child(
                                div()
                                    .text_size(px(11.5))
                                    .font_weight(FontWeight::BOLD)
                                    .text_color(self.accent_text())
                                    .child(format!("QUESTION {} / {}", self.script_quiz_index + 1, total)),
                            )
                            .child(self.stat_chip(format!("Score: {}", self.script_quiz_score))),
                    )
                    .child(
                        div()
                            .text_size(px(40.))
                            .font_weight(FontWeight::BOLD)
                            .child(q.char_str.clone()),
                    )
                    .child(
                        div()
                            .text_size(px(13.))
                            .text_color(self.secondary())
                            .child(q.prompt.clone()),
                    );

                let mut opts = div().flex().items_center().justify_center().gap(px(8.)).flex_wrap();
                for (i, opt) in q.options.iter().enumerate() {
                    let opt_val = opt.clone();
                    let is_picked = self.script_quiz_picked.as_deref() == Some(opt.as_str());
                    let is_right = opt == &q.answer;
                    let highlight = if self.script_quiz_picked.is_some() {
                        is_right
                    } else {
                        is_picked
                    };
                    opts = opts.child(self.pill_button(
                        ("kotoba-script-opt", i),
                        opt.clone(),
                        highlight,
                        cx,
                        move |this, _, cx| this.answer_script_quiz(opt_val.clone(), cx),
                    ));
                }
                qcard = qcard.child(opts);

                if let Some(picked) = &self.script_quiz_picked {
                    let right = picked == &q.answer;
                    let tone = if right { self.good_color() } else { self.error_color() };
                    qcard = qcard
                        .child(
                            div()
                                .text_size(px(13.))
                                .font_weight(FontWeight::SEMIBOLD)
                                .text_color(tone)
                                .child(if right {
                                    format!("Correct! {} = {} ({})", q.char_str, q.answer, q.example)
                                } else {
                                    format!("Answer: {} = {} ({})", q.char_str, q.answer, q.example)
                                }),
                        )
                        .child(self.pill_button(
                            "kotoba-script-next",
                            if self.script_quiz_index + 1 < total {
                                "Next Question"
                            } else {
                                "Finish Quiz"
                            },
                            true,
                            cx,
                            |this, _, cx| {
                                this.script_quiz_index += 1;
                                this.script_quiz_picked = None;
                                cx.notify();
                            },
                        ));
                }
                body = body.child(qcard);
            } else {
                body = body.child(
                    div()
                        .p(px(14.))
                        .rounded(px(14.))
                        .bg(self.good_color().opacity(0.14))
                        .flex()
                        .items_center()
                        .justify_between()
                        .child(
                            div()
                                .text_size(px(14.))
                                .font_weight(FontWeight::SEMIBOLD)
                                .text_color(self.good_color())
                                .child(format!(
                                    "Quiz complete! Score: {}/{}",
                                    self.script_quiz_score,
                                    quiz.questions.len()
                                )),
                        )
                        .child(self.pill_button("kotoba-script-quiz-again", "Play Again", true, cx, |this, _, cx| {
                            this.start_script_quiz(cx);
                        })),
                );
            }
        }

        if self.script_loading && self.script_deck.is_none() {
            return body.child(div().py(px(12.)).text_size(px(13.)).text_color(self.secondary()).child("Loading script deck…"));
        }

        if let Some(deck) = &self.script_deck {
            let mut grid = div().flex().flex_wrap().gap(px(6.));
            for item in &deck.items {
                let tone = if item.mastered {
                    self.good_color()
                } else {
                    self.ink()
                };
                let bg = if item.mastered {
                    self.good_color().opacity(0.16)
                } else {
                    control_fill(&self.look)
                };
                grid = grid.child(
                    div()
                        .min_w(px(58.))
                        .p(px(8.))
                        .rounded(px(11.))
                        .bg(bg)
                        .flex()
                        .flex_col()
                        .items_center()
                        .gap(px(2.))
                        .child(div().text_size(px(20.)).font_weight(FontWeight::BOLD).text_color(tone).child(item.char_str.clone()))
                        .child(div().text_size(px(11.5)).text_color(self.secondary()).child(item.romanization.clone())),
                );
            }
            body = body.child(grid);
        }

        body
    }

    fn append_progress_mistakes(&self, mut body: Stateful<gpui::Div>, cx: &mut Context<Self>) -> Stateful<gpui::Div> {
        if let Some(err) = &self.mistakes_error {
            body = body.child(div().text_size(px(13.)).text_color(self.error_color()).child(err.clone()));
        }
        if self.mistakes_loading {
            return body.child(div().py(px(12.)).text_size(px(13.)).text_color(self.secondary()).child("Loading mistake notebook…"));
        }
        if self.mistakes.is_empty() {
            return body.child(
                div()
                    .py(px(16.))
                    .text_size(px(13.5))
                    .text_color(self.secondary())
                    .child("No mistakes logged yet. Corrections from chat and journal reviews will appear here."),
            );
        }
        for (idx, m) in self.mistakes.iter().enumerate() {
            let mid_toggle = m.id.clone();
            let mid_del = m.id.clone();
            let mut mcard = div()
                .p(px(12.))
                .rounded(px(13.))
                .bg(if m.mastered {
                    self.good_color().opacity(0.10)
                } else {
                    control_fill(&self.look)
                })
                .flex()
                .flex_col()
                .gap(px(6.))
                .child(
                    div()
                        .flex()
                        .items_center()
                        .justify_between()
                        .gap(px(6.))
                        .flex_wrap()
                        .child(
                            div()
                                .flex()
                                .items_center()
                                .gap(px(6.))
                                .child(chip(&self.look).child(if m.category.is_empty() {
                                    "phrasing".to_owned()
                                } else {
                                    m.category.clone()
                                }))
                                .when(m.mastered, |el| {
                                    el.child(
                                        div()
                                            .text_size(px(11.))
                                            .font_weight(FontWeight::BOLD)
                                            .text_color(self.good_color())
                                            .child("Mastered"),
                                    )
                                }),
                        )
                        .child(
                            div()
                                .flex()
                                .items_center()
                                .gap(px(5.))
                                .child(self.pill_button(
                                    ("kotoba-mistake-toggle", idx),
                                    if m.mastered { "Unmark" } else { "Mastered" },
                                    !m.mastered,
                                    cx,
                                    move |this, _, cx| this.toggle_mistake_mastered(mid_toggle.clone(), cx),
                                ))
                                .child(self.icon_button(
                                    ("kotoba-mistake-del", idx),
                                    Icon::Delete,
                                    36.0,
                                    15.0,
                                    color(self.look.palette.foreground, 0.06),
                                    self.error_color(),
                                    cx,
                                    move |this, _, cx| this.delete_mistake_item(mid_del.clone(), cx),
                                )),
                        ),
                )
                .child(
                    div()
                        .text_size(px(13.5))
                        .text_color(self.error_color())
                        .child(format!("You said: {}", m.user_said)),
                )
                .child(
                    div()
                        .text_size(px(14.5))
                        .font_weight(FontWeight::SEMIBOLD)
                        .text_color(self.good_color())
                        .child(format!("→ {}", m.natural_phrasing)),
                );
            if !m.explanation.is_empty() {
                mcard = mcard.child(
                    div()
                        .text_size(px(12.5))
                        .line_height(relative(1.38))
                        .text_color(self.secondary())
                        .child(m.explanation.clone()),
                );
            }
            body = body.child(mcard);
        }
        body
    }

    fn append_progress_journal(&self, mut body: Stateful<gpui::Div>, cx: &mut Context<Self>) -> Stateful<gpui::Div> {
        if let Some(err) = &self.journal_error {
            body = body.child(div().text_size(px(13.)).text_color(self.error_color()).child(err.clone()));
        }

        // Composer card
        body = body.child(
            div()
                .p(px(12.))
                .rounded(px(14.))
                .bg(control_fill(&self.look))
                .flex()
                .flex_col()
                .gap(px(8.))
                .child(
                    div()
                        .text_size(px(11.5))
                        .font_weight(FontWeight::BOLD)
                        .text_color(self.accent_text())
                        .child("WRITING / JOURNAL COACH"),
                )
                .child(
                    div()
                        .h(px(40.))
                        .px(px(10.))
                        .rounded(px(11.))
                        .bg(color(self.look.palette.foreground, 0.05))
                        .flex()
                        .items_center()
                        .text_color(self.ink())
                        .child(self.journal_prompt_input.clone()),
                )
                .child(
                    div()
                        .min_h(px(72.))
                        .px(px(10.))
                        .py(px(8.))
                        .rounded(px(11.))
                        .bg(color(self.look.palette.foreground, 0.05))
                        .flex()
                        .items_center()
                        .text_color(self.ink())
                        .child(self.journal_text_input.clone()),
                )
                .child(
                    div()
                        .flex()
                        .items_center()
                        .justify_end()
                        .child(self.pill_button(
                            "kotoba-journal-check-btn",
                            if self.journal_checking { "Checking…" } else { "Check Writing" },
                            true,
                            cx,
                            |this, _, cx| this.submit_journal_check(cx),
                        )),
                ),
        );

        if let Some(latest) = &self.journal_latest {
            let summary = latest
                .feedback
                .get("summary")
                .or_else(|| latest.feedback.get("tip"))
                .and_then(|v| v.as_str())
                .unwrap_or("");
            let mut lcard = div()
                .p(px(12.))
                .rounded(px(14.))
                .bg(color(self.look.accent, 0.12))
                .flex()
                .flex_col()
                .gap(px(5.))
                .child(
                    div()
                        .text_size(px(11.5))
                        .font_weight(FontWeight::BOLD)
                        .text_color(self.accent_text())
                        .child("NATURAL REWRITE"),
                )
                .child(
                    div()
                        .text_size(px(14.5))
                        .font_weight(FontWeight::SEMIBOLD)
                        .line_height(relative(1.45))
                        .child(latest.corrected_text.clone()),
                );
            if !summary.is_empty() {
                lcard = lcard.child(
                    div()
                        .text_size(px(12.5))
                        .text_color(self.secondary())
                        .child(summary.to_owned()),
                );
            }
            body = body.child(lcard);
        }

        body = body.child(
            div()
                .pt(px(4.))
                .text_size(px(11.5))
                .font_weight(FontWeight::BOLD)
                .text_color(self.secondary())
                .child(format!("PAST JOURNAL ENTRIES ({})", self.journal_entries.len())),
        );
        if self.journal_loading {
            body = body.child(div().text_size(px(13.)).text_color(self.secondary()).child("Loading journal entries…"));
        } else if self.journal_entries.is_empty() {
            body = body.child(div().text_size(px(13.)).text_color(self.secondary()).child("No journal entries yet."));
        } else {
            for entry in &self.journal_entries {
                body = body.child(
                    div()
                        .p(px(11.))
                        .rounded(px(13.))
                        .bg(control_fill(&self.look))
                        .flex()
                        .flex_col()
                        .gap(px(4.))
                        .child(div().text_size(px(11.5)).text_color(self.secondary()).child(entry.prompt.clone()))
                        .child(div().text_size(px(13.5)).text_color(self.ink()).child(entry.user_text.clone()))
                        .when(!entry.corrected_text.is_empty(), |el| {
                            el.child(
                                div()
                                    .text_size(px(13.5))
                                    .font_weight(FontWeight::SEMIBOLD)
                                    .text_color(self.good_color())
                                    .child(format!("→ {}", entry.corrected_text)),
                            )
                        }),
                );
            }
        }
        body
    }

    // --------------------------------------------------- Settings sheet

    pub(crate) fn settings_sheet(&self, vw: f32, vh: f32, cx: &mut Context<Self>) -> Option<Stateful<gpui::Div>> {
        if self.overlay != Some(Overlay::Settings) {
            return None;
        }
        let sheet_h = (vh * 0.84).clamp(400.0, 820.0);
        let mut body = div()
            .id("kotoba-settings-scroll")
            .flex_1()
            .min_h(px(0.))
            .overflow_y_scroll()
            .track_scroll(&self.sheet_scroll)
            .flex()
            .flex_col()
            .gap(px(12.))
            .pr(px(2.));

        if let Some(err) = &self.settings_error {
            body = body.child(div().text_size(px(13.)).text_color(self.error_color()).child(err.clone()));
        }
        if let Some(ok) = &self.settings_status {
            body = body.child(div().text_size(px(13.)).text_color(self.good_color()).child(ok.clone()));
        }

        // Multi-User Account Login / Register & Admin Panel
        let mut auth_card = div()
            .p(px(12.))
            .rounded(px(14.))
            .bg(control_fill(&self.look))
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
                            .text_size(px(12.))
                            .font_weight(FontWeight::BOLD)
                            .text_color(self.accent_text())
                            .child("ACCOUNT & SYNC"),
                    )
                    .child(self.pill_button(
                        "kotoba-auth-refresh",
                        if self.auth_loading { "Checking…" } else { "Refresh" },
                        false,
                        cx,
                        |this, _, cx| this.refresh_auth_status(cx),
                    )),
            );

        if let Some(err) = &self.auth_error {
            auth_card = auth_card.child(div().text_size(px(12.5)).text_color(self.error_color()).child(err.clone()));
        }
        if let Some(msg) = &self.auth_notice {
            auth_card = auth_card.child(div().text_size(px(12.5)).text_color(self.good_color()).child(msg.clone()));
        }

        if let Some(st) = &self.auth_status {
            if st.authenticated {
                if let Some(user) = &st.user {
                    let user_row = div()
                        .flex()
                        .items_center()
                        .justify_between()
                        .gap(px(8.))
                        .flex_wrap()
                        .child(
                            div()
                                .flex()
                                .items_center()
                                .gap(px(6.))
                                .child(
                                    div()
                                        .text_size(px(15.))
                                        .font_weight(FontWeight::SEMIBOLD)
                                        .child(format!("@{}", user.username)),
                                )
                                .when(user.is_admin, |el| {
                                    el.child(
                                        chip(&self.look)
                                            .bg(color(self.look.accent, 0.2))
                                            .text_color(self.accent_text())
                                            .child("Admin"),
                                    )
                                }),
                        )
                        .child(self.pill_button(
                            "kotoba-auth-signout",
                            if self.auth_pending { "Signing out…" } else { "Sign Out" },
                            false,
                            cx,
                            |this, _, cx| this.auth_sign_out(cx),
                        ));
                    auth_card = auth_card.child(user_row);

                    // Admin Controls
                    if user.is_admin {
                        let modes = [
                            ("open", "Open"),
                            ("invite", "Invite Only"),
                            ("closed", "Closed"),
                        ];
                        let mut mode_row = div().flex().items_center().gap(px(5.)).flex_wrap();
                        for (i, (mid, label)) in modes.iter().enumerate() {
                            let m_val = (*mid).to_owned();
                            let active = st.signup_mode == *mid;
                            mode_row = mode_row.child(self.pill_button(
                                ("kotoba-admin-signup-mode", i),
                                *label,
                                active,
                                cx,
                                move |this, _, cx| this.auth_set_signup_mode(m_val.clone(), cx),
                            ));
                        }
                        let mut admin_box = div()
                            .p(px(10.))
                            .rounded(px(12.))
                            .bg(color(self.look.palette.foreground, 0.05))
                            .flex()
                            .flex_col()
                            .gap(px(7.))
                            .child(
                                div()
                                    .text_size(px(11.))
                                    .font_weight(FontWeight::BOLD)
                                    .text_color(self.secondary())
                                    .child("ADMIN CONTROLS · SIGNUP MODE"),
                            )
                            .child(mode_row)
                            .child(
                                div()
                                    .flex()
                                    .items_center()
                                    .justify_between()
                                    .gap(px(6.))
                                    .child(
                                        div()
                                            .text_size(px(11.))
                                            .font_weight(FontWeight::BOLD)
                                            .text_color(self.secondary())
                                            .child(format!("ACTIVE INVITES ({})", self.auth_invites.len())),
                                    )
                                    .child(self.pill_button(
                                        "kotoba-admin-create-invite",
                                        "Create Invite Code",
                                        true,
                                        cx,
                                        |this, _, cx| this.auth_create_invite(cx),
                                    )),
                            );

                        for (idx, inv) in self.auth_invites.iter().enumerate() {
                            let code_del = inv.code.clone();
                            admin_box = admin_box.child(
                                div()
                                    .p(px(8.))
                                    .rounded(px(10.))
                                    .bg(control_fill(&self.look))
                                    .flex()
                                    .items_center()
                                    .justify_between()
                                    .gap(px(6.))
                                    .child(
                                        div()
                                            .flex()
                                            .flex_col()
                                            .gap(px(1.))
                                            .child(
                                                div()
                                                    .text_size(px(13.))
                                                    .font_weight(FontWeight::SEMIBOLD)
                                                    .child(inv.code.clone()),
                                            )
                                            .child(
                                                div()
                                                    .text_size(px(11.))
                                                    .text_color(self.secondary())
                                                    .child(format!("Uses: {}/{}", inv.uses, inv.max_uses)),
                                            ),
                                    )
                                    .child(self.icon_button(
                                        ("kotoba-admin-del-invite", idx),
                                        Icon::Delete,
                                        34.0,
                                        14.0,
                                        color(self.look.palette.foreground, 0.06),
                                        self.error_color(),
                                        cx,
                                        move |this, _, cx| this.auth_delete_invite(code_del.clone(), cx),
                                    )),
                            );
                        }
                        auth_card = auth_card.child(admin_box);
                    }
                }
            } else {
                let show_invite = st.signup_mode == "invite";
                auth_card = auth_card
                    .child(
                        div()
                            .h(px(42.))
                            .px(px(10.))
                            .rounded(px(11.))
                            .bg(color(self.look.palette.foreground, 0.05))
                            .flex()
                            .items_center()
                            .child(self.auth_username_input.clone()),
                    )
                    .child(
                        div()
                            .h(px(42.))
                            .px(px(10.))
                            .rounded(px(11.))
                            .bg(color(self.look.palette.foreground, 0.05))
                            .flex()
                            .items_center()
                            .child(self.auth_password_input.clone()),
                    )
                    .when(show_invite, |el| {
                        el.child(
                            div()
                                .h(px(42.))
                                .px(px(10.))
                                .rounded(px(11.))
                                .bg(color(self.look.palette.foreground, 0.05))
                                .flex()
                                .items_center()
                                .child(self.auth_invite_input.clone()),
                        )
                    })
                    .child(
                        div()
                            .flex()
                            .items_center()
                            .gap(px(6.))
                            .flex_wrap()
                            .child(self.pill_button(
                                "kotoba-auth-signin",
                                if self.auth_pending { "Signing in…" } else { "Sign In" },
                                true,
                                cx,
                                |this, _, cx| this.auth_sign_in(cx),
                            ))
                            .child(self.pill_button(
                                "kotoba-auth-register",
                                "Register",
                                false,
                                cx,
                                |this, _, cx| this.auth_register(cx),
                            )),
                    );
            }
        } else {
            auth_card = auth_card.child(
                div()
                    .text_size(px(12.5))
                    .text_color(self.secondary())
                    .child("Connect to the Kotoba server to check account status."),
            );
        }
        body = body.child(auth_card);

        // Server URL + API Bearer Token
        body = body.child(
            div()
                .flex()
                .flex_col()
                .gap(px(6.))
                .child(div().text_size(px(12.)).font_weight(FontWeight::BOLD).text_color(self.secondary()).child("SERVER URL"))
                .child(
                    div()
                        .h(px(44.))
                        .px(px(12.))
                        .rounded(px(12.))
                        .bg(control_fill(&self.look))
                        .flex()
                        .items_center()
                        .child(self.settings_url_input.clone()),
                )
                .child(div().text_size(px(12.)).font_weight(FontWeight::BOLD).text_color(self.secondary()).child("API BEARER TOKEN (OPTIONAL)"))
                .child(
                    div()
                        .h(px(44.))
                        .px(px(12.))
                        .rounded(px(12.))
                        .bg(control_fill(&self.look))
                        .flex()
                        .items_center()
                        .child(self.settings_token_input.clone()),
                )
                .child(self.pill_button("kotoba-settings-save-srv", "Save server & token", true, cx, |this, window, cx| {
                    this.save_server_settings(window, cx)
                })),
        );

        // BYO-LLM configuration
        let mut preset_row = div().flex().items_center().gap(px(5.)).flex_wrap();
        for (i, (id, label)) in LLM_PRESET_ORDER.iter().enumerate() {
            let pid = (*id).to_owned();
            let active = self.llm_preset == *id;
            preset_row = preset_row.child(self.pill_button(
                ("kotoba-llm-preset", i),
                *label,
                active,
                cx,
                move |this, _, cx| {
                    this.llm_preset = pid.clone();
                    if let Some(p) = this.llm_config.presets.get(&pid).cloned() {
                        if !p.base_url.is_empty() {
                            this.llm_url_input.update(cx, |f, cx| f.set_text(p.base_url, cx));
                        }
                        if !p.model.is_empty() {
                            this.llm_model_input.update(cx, |f, cx| f.set_text(p.model, cx));
                        }
                    }
                    cx.notify();
                },
            ));
        }

        body = body.child(
            div()
                .flex()
                .flex_col()
                .gap(px(6.))
                .child(div().text_size(px(12.)).font_weight(FontWeight::BOLD).text_color(self.secondary()).child("LLM PROVIDER (BYO-LLM)"))
                .child(preset_row)
                .child(
                    div()
                        .h(px(44.))
                        .px(px(12.))
                        .rounded(px(12.))
                        .bg(control_fill(&self.look))
                        .flex()
                        .items_center()
                        .child(self.llm_url_input.clone()),
                )
                .child(
                    div()
                        .h(px(44.))
                        .px(px(12.))
                        .rounded(px(12.))
                        .bg(control_fill(&self.look))
                        .flex()
                        .items_center()
                        .child(self.llm_model_input.clone()),
                )
                .child(
                    div()
                        .h(px(44.))
                        .px(px(12.))
                        .rounded(px(12.))
                        .bg(control_fill(&self.look))
                        .flex()
                        .items_center()
                        .child(self.llm_key_input.clone()),
                )
                .child(self.pill_button(
                    "kotoba-llm-save",
                    if self.llm_saving { "Saving…" } else { "Save LLM config" },
                    false,
                    cx,
                    |this, _, cx| this.save_llm_config(cx),
                )),
        );

        // LEARNING LANGUAGE PAIR
        let mut src_row = div().flex().items_center().gap(px(5.)).flex_wrap();
        let mut tgt_row = div().flex().items_center().gap(px(5.)).flex_wrap();
        for (i, pack) in self.packs.iter().enumerate() {
            let src_code = pack.code.clone();
            let tgt_code = pack.code.clone();
            let src_label = if pack.english_name.is_empty() {
                pack.code.to_uppercase()
            } else {
                format!("{} ({})", pack.english_name, pack.code)
            };
            let tgt_label = if pack.native_name.is_empty() {
                pack.english_name.clone()
            } else {
                format!("{} · {}", pack.native_name, pack.english_name)
            };
            let src_active = self.source_lang == pack.code;
            let tgt_active = self.target_lang == pack.code;
            src_row = src_row.child(self.pill_button(
                ("kotoba-lang-src", i),
                src_label,
                src_active,
                cx,
                move |this, _, cx| {
                    let cur_tgt = this.target_lang.clone();
                    this.set_language_pair(src_code.clone(), cur_tgt, cx);
                },
            ));
            tgt_row = tgt_row.child(self.pill_button(
                ("kotoba-lang-tgt", i),
                tgt_label,
                tgt_active,
                cx,
                move |this, _, cx| {
                    let cur_src = this.source_lang.clone();
                    this.set_language_pair(cur_src, tgt_code.clone(), cx);
                },
            ));
        }
        let mut pair_section = div()
            .flex()
            .flex_col()
            .gap(px(6.))
            .child(div().text_size(px(12.)).font_weight(FontWeight::BOLD).text_color(self.secondary()).child("LEARNING LANGUAGE PAIR"));
        if self.packs.is_empty() {
            pair_section = pair_section.child(
                div()
                    .text_size(px(12.5))
                    .text_color(self.secondary())
                    .child("Connect to the server to load available language packs."),
            );
        } else {
            pair_section = pair_section
                .child(div().text_size(px(11.5)).text_color(self.secondary()).child(format!(
                    "Native / Source ({}) → Learning / Target ({})",
                    self.source_lang.to_uppercase(),
                    self.target_lang.to_uppercase()
                )))
                .child(div().text_size(px(11.)).font_weight(FontWeight::SEMIBOLD).text_color(self.secondary()).child("SOURCE"))
                .child(src_row)
                .child(div().text_size(px(11.)).font_weight(FontWeight::SEMIBOLD).text_color(self.secondary()).child("TARGET"))
                .child(tgt_row);
        }
        body = body.child(pair_section);

        // TTS BACKEND
        let mut tts_backend_row = div().flex().items_center().gap(px(5.)).flex_wrap();
        for (i, (id, label)) in TTS_BACKEND_ORDER.iter().enumerate() {
            let bid = (*id).to_owned();
            let active = self.tts_backend == *id;
            tts_backend_row = tts_backend_row.child(self.pill_button(
                ("kotoba-tts-backend", i),
                *label,
                active,
                cx,
                move |this, _, cx| {
                    this.tts_backend = bid.clone();
                    if let Some(meta) = this.tts_config.backends.get(&bid).cloned() {
                        this.tts_url_input.update(cx, |f, cx| f.set_text(meta.default_url, cx));
                        if !meta.default_model.is_empty() {
                            this.tts_model_input.update(cx, |f, cx| f.set_text(meta.default_model, cx));
                        }
                        if !meta.default_voice.is_empty() {
                            this.tts_config.voice = meta.default_voice;
                        }
                    }
                    cx.notify();
                },
            ));
        }
        let mut tts_section = div()
            .flex()
            .flex_col()
            .gap(px(6.))
            .child(div().text_size(px(12.)).font_weight(FontWeight::BOLD).text_color(self.secondary()).child("TTS BACKEND"))
            .child(tts_backend_row);
        if let Some(meta) = self.tts_config.backends.get(&self.tts_backend) {
            if !meta.notes.is_empty() {
                tts_section = tts_section.child(
                    div()
                        .text_size(px(12.))
                        .text_color(self.secondary())
                        .line_height(relative(1.3))
                        .child(meta.notes.clone()),
                );
            }
        }
        tts_section = tts_section
            .child(div().text_size(px(11.)).font_weight(FontWeight::SEMIBOLD).text_color(self.secondary()).child("TTS URL"))
            .child(
                div()
                    .h(px(44.))
                    .px(px(12.))
                    .rounded(px(12.))
                    .bg(control_fill(&self.look))
                    .flex()
                    .items_center()
                    .child(self.tts_url_input.clone()),
            )
            .child(div().text_size(px(11.)).font_weight(FontWeight::SEMIBOLD).text_color(self.secondary()).child("TTS MODEL"))
            .child(
                div()
                    .h(px(44.))
                    .px(px(12.))
                    .rounded(px(12.))
                    .bg(control_fill(&self.look))
                    .flex()
                    .items_center()
                    .child(self.tts_model_input.clone()),
            )
            .child(div().text_size(px(11.)).font_weight(FontWeight::SEMIBOLD).text_color(self.secondary()).child("TTS API KEY"))
            .child(
                div()
                    .h(px(44.))
                    .px(px(12.))
                    .rounded(px(12.))
                    .bg(control_fill(&self.look))
                    .flex()
                    .items_center()
                    .child(self.tts_key_input.clone()),
            )
            .child(self.pill_button(
                "kotoba-tts-save",
                if self.tts_saving { "Saving…" } else { "Save TTS config" },
                false,
                cx,
                |this, _, cx| this.save_tts_config(cx),
            ));
        body = body.child(tts_section);

        // Voice picker
        let mut voice_row = div().flex().items_center().gap(px(5.)).flex_wrap();
        for (i, (id, name)) in self.active_voices().into_iter().enumerate() {
            let v = id.clone();
            voice_row = voice_row.child(self.pill_button(
                ("kotoba-voice", i),
                name,
                self.settings.voice == id,
                cx,
                move |this, _, cx| {
                    this.settings.voice = v.clone();
                    this.tts_config.voice = v.clone();
                    let _ = save_settings(&this.settings);
                    cx.notify();
                },
            ));
        }
        body = body.child(
            div()
                .flex()
                .flex_col()
                .gap(px(6.))
                .child(div().text_size(px(12.)).font_weight(FontWeight::BOLD).text_color(self.secondary()).child("TEACHER VOICE"))
                .child(voice_row),
        );

        // Autoplay toggle
        body = body.child(
            div()
                .w_full()
                .flex()
                .items_center()
                .justify_between()
                .gap(px(10.))
                .p(px(12.))
                .rounded(px(14.))
                .bg(control_fill(&self.look))
                .child(
                    div()
                        .flex_1()
                        .flex()
                        .flex_col()
                        .gap(px(2.))
                        .child(div().text_size(px(14.5)).font_weight(FontWeight::SEMIBOLD).child("Autoplay teacher's voice"))
                        .child(div().text_size(px(12.)).text_color(self.secondary()).line_height(relative(1.35)).child("Speak Japanese replies aloud as they arrive.")),
                )
                .child(self.pill_button(
                    "kotoba-autoplay",
                    if self.settings.autoplay { "On" } else { "Off" },
                    self.settings.autoplay,
                    cx,
                    |this, _, cx| {
                        this.settings.autoplay = !this.settings.autoplay;
                        let _ = save_settings(&this.settings);
                        cx.notify();
                    },
                )),
        );

        // Full Backup (.zip)
        let mut backup_card = div()
            .w_full()
            .flex()
            .flex_col()
            .gap(px(6.))
            .p(px(12.))
            .rounded(px(14.))
            .bg(control_fill(&self.look))
            .child(
                div()
                    .flex()
                    .items_center()
                    .justify_between()
                    .gap(px(10.))
                    .child(
                        div()
                            .flex_1()
                            .flex()
                            .flex_col()
                            .gap(px(2.))
                            .child(div().text_size(px(14.5)).font_weight(FontWeight::SEMIBOLD).child("Local Backup (.zip)"))
                            .child(div().text_size(px(12.)).text_color(self.secondary()).line_height(relative(1.35)).child("Export your profile, vocab, sessions, and library to ~/kotoba-backup.zip.")),
                    )
                    .child(self.pill_button(
                        "kotoba-backup-export",
                        if self.backup_exporting { "Exporting…" } else { "Export Backup (.zip)" },
                        false,
                        cx,
                        |this, _, cx| this.export_backup_zip(cx),
                    )),
            );
        if let Some(status) = &self.backup_status {
            backup_card = backup_card.child(
                div()
                    .text_size(px(12.5))
                    .text_color(self.good_color())
                    .child(status.clone()),
            );
        }
        body = body.child(backup_card);

        // Reopen Onboarding / Setup wizard
        body = body.child(
            div()
                .w_full()
                .flex()
                .items_center()
                .justify_between()
                .gap(px(10.))
                .p(px(12.))
                .rounded(px(14.))
                .bg(control_fill(&self.look))
                .child(
                    div()
                        .flex_1()
                        .flex()
                        .flex_col()
                        .gap(px(2.))
                        .child(div().text_size(px(14.5)).font_weight(FontWeight::SEMIBOLD).child("Setup & Onboarding"))
                        .child(div().text_size(px(12.)).text_color(self.secondary()).line_height(relative(1.35)).child("Pick languages, proficiency tier, or run AI Catch Up.")),
                )
                .child(self.pill_button(
                    "kotoba-reopen-onboarding",
                    "Open Setup",
                    false,
                    cx,
                    |this, window, cx| this.open_onboarding(window, cx),
                )),
        );

        let sheet = modal_sheet(&self.look)
            .id("kotoba-settings-sheet")
            .h(px(sheet_h))
            .px(px(16.))
            .pt(px(14.))
            .pb(px(GESTURE_INSET + INSET))
            .flex()
            .flex_col()
            .gap(px(10.))
            .on_click(|_, _, cx| cx.stop_propagation())
            .child(self.sheet_grabber())
            .child(self.sheet_header("Settings", "Server connection, Bearer auth, BYO-LLM, and voice.", Some(self.sheet_close(cx))))
            .child(body);
        Some(self.sheet_layer(sheet, vw))
    }

    // --------------------------------------------------- First-Run Onboarding sheet

    pub(crate) fn onboarding_sheet(&self, vw: f32, vh: f32, cx: &mut Context<Self>) -> Option<Stateful<gpui::Div>> {
        if self.overlay != Some(Overlay::Onboarding) {
            return None;
        }
        let sheet_h = (vh * 0.84).clamp(420.0, 820.0);
        let mut body = div()
            .id("kotoba-onboarding-scroll")
            .flex_1()
            .min_h(px(0.))
            .overflow_y_scroll()
            .track_scroll(&self.sheet_scroll)
            .flex()
            .flex_col()
            .gap(px(12.))
            .pr(px(2.));

        if let Some(err) = &self.onboarding_error {
            body = body.child(
                div()
                    .text_size(px(13.))
                    .text_color(self.error_color())
                    .child(err.clone()),
            );
        }

        // Source Language (L1) & Target Language (L2)
        let mut src_row = div().flex().items_center().gap(px(5.)).flex_wrap();
        let mut tgt_row = div().flex().items_center().gap(px(5.)).flex_wrap();
        if self.packs.is_empty() {
            src_row = src_row.child(self.stat_chip(format!("Source: {}", self.onboarding_source.to_uppercase())));
            tgt_row = tgt_row.child(self.stat_chip(format!("Target: {}", self.onboarding_target.to_uppercase())));
        } else {
            for (i, pack) in self.packs.iter().enumerate() {
                let src_code = pack.code.clone();
                let tgt_code = pack.code.clone();
                let default_tier = pack.default_tier.clone();
                let first_tier = pack.tiers.first().cloned().unwrap_or_default();
                let src_label = if pack.english_name.is_empty() {
                    pack.code.to_uppercase()
                } else {
                    format!("{} ({})", pack.english_name, pack.code)
                };
                let tgt_label = if pack.native_name.is_empty() {
                    pack.english_name.clone()
                } else {
                    format!("{} · {}", pack.native_name, pack.english_name)
                };
                src_row = src_row.child(self.pill_button(
                    ("kotoba-ob-src", i),
                    src_label,
                    self.onboarding_source == pack.code,
                    cx,
                    move |this, _, cx| {
                        this.onboarding_source = src_code.clone();
                        cx.notify();
                    },
                ));
                tgt_row = tgt_row.child(self.pill_button(
                    ("kotoba-ob-tgt", i),
                    tgt_label,
                    self.onboarding_target == pack.code,
                    cx,
                    move |this, _, cx| {
                        this.onboarding_target = tgt_code.clone();
                        if !default_tier.is_empty() {
                            this.onboarding_level = default_tier.clone();
                        } else if !first_tier.is_empty() {
                            this.onboarding_level = first_tier.clone();
                        }
                        cx.notify();
                    },
                ));
            }
        }

        body = body
            .child(
                div()
                    .flex()
                    .flex_col()
                    .gap(px(6.))
                    .child(div().text_size(px(12.)).font_weight(FontWeight::BOLD).text_color(self.secondary()).child("1. YOUR NATIVE LANGUAGE (L1)"))
                    .child(src_row),
            )
            .child(
                div()
                    .flex()
                    .flex_col()
                    .gap(px(6.))
                    .child(div().text_size(px(12.)).font_weight(FontWeight::BOLD).text_color(self.secondary()).child("2. LANGUAGE YOU ARE LEARNING (L2)"))
                    .child(tgt_row),
            );

        // Proficiency Tier picker
        let tiers: Vec<String> = self
            .packs
            .iter()
            .find(|p| p.code == self.onboarding_target)
            .filter(|p| !p.tiers.is_empty())
            .map(|p| p.tiers.clone())
            .unwrap_or_else(|| JLPT_LEVELS.iter().map(|s| (*s).to_owned()).collect());
        let mut tier_row = div().flex().items_center().gap(px(5.)).flex_wrap();
        for (i, t) in tiers.iter().enumerate() {
            let t_val = t.clone();
            tier_row = tier_row.child(self.pill_button(
                ("kotoba-ob-tier", i),
                t.clone(),
                self.onboarding_level.eq_ignore_ascii_case(t),
                cx,
                move |this, _, cx| {
                    this.onboarding_level = t_val.clone();
                    cx.notify();
                },
            ));
        }

        body = body.child(
            div()
                .flex()
                .flex_col()
                .gap(px(6.))
                .child(div().text_size(px(12.)).font_weight(FontWeight::BOLD).text_color(self.secondary()).child("3. STARTING PROFICIENCY TIER"))
                .child(tier_row),
        );

        // Catch Up with AI optional background
        body = body.child(
            div()
                .p(px(12.))
                .rounded(px(14.))
                .bg(control_fill(&self.look))
                .flex()
                .flex_col()
                .gap(px(8.))
                .child(
                    div()
                        .text_size(px(12.))
                        .font_weight(FontWeight::BOLD)
                        .text_color(self.accent_text())
                        .child("4. CATCH UP WITH AI (OPTIONAL)"),
                )
                .child(
                    div()
                        .text_size(px(12.))
                        .text_color(self.secondary())
                        .line_height(relative(1.35))
                        .child("Already studied before? Paste your background (e.g. textbooks, exams, weak spots) to auto-calibrate."),
                )
                .child(
                    div()
                        .min_h(px(58.))
                        .px(px(10.))
                        .py(px(8.))
                        .rounded(px(12.))
                        .bg(color(self.look.palette.foreground, 0.05))
                        .flex()
                        .items_center()
                        .text_color(self.ink())
                        .child(self.onboarding_catchup_input.clone()),
                )
                .child(
                    div()
                        .flex()
                        .items_center()
                        .justify_between()
                        .gap(px(8.))
                        .child(
                            div()
                                .text_size(px(12.5))
                                .text_color(self.secondary())
                                .child("Seed starter vocab deck"),
                        )
                        .child(self.pill_button(
                            "kotoba-ob-seed",
                            if self.onboarding_seed_starter { "Yes" } else { "No" },
                            self.onboarding_seed_starter,
                            cx,
                            |this, _, cx| {
                                this.onboarding_seed_starter = !this.onboarding_seed_starter;
                                cx.notify();
                            },
                        )),
                ),
        );

        // Start Learning CTA
        body = body.child(
            div()
                .pt(px(4.))
                .flex()
                .items_center()
                .justify_end()
                .gap(px(8.))
                .child(self.pill_button(
                    "kotoba-ob-start",
                    if self.onboarding_pending {
                        "Setting up…"
                    } else {
                        "Start Learning"
                    },
                    true,
                    cx,
                    |this, window, cx| this.complete_onboarding(window, cx),
                )),
        );

        let sheet = modal_sheet(&self.look)
            .id("kotoba-onboarding-sheet")
            .h(px(sheet_h))
            .px(px(16.))
            .pt(px(14.))
            .pb(px(GESTURE_INSET + INSET))
            .flex()
            .flex_col()
            .gap(px(10.))
            .on_click(|_, _, cx| cx.stop_propagation())
            .child(self.sheet_grabber())
            .child(self.sheet_header(
                "Welcome to Kotoba",
                "Choose your language pair and starting level to personalize your tutor.",
                Some(self.sheet_close(cx)),
            ))
            .child(body);
        Some(self.sheet_layer(sheet, vw))
    }
}
