//! Pure-Rust Dioxus Mobile Android client for Kotoba.

mod audio;
mod state;
mod views;

use dioxus::prelude::*;
use kotoba_client::models::TabMode;

use crate::state::AppState;
use crate::views::{BottomNav, ChatView, ModalSheet, PracticeView, TopBar, VocabView};

const APP_CSS: &str = include_str!("../assets/style.css");

fn main() {
    dioxus::launch(App);
}

#[component]
fn App() -> Element {
    let mut state = AppState::init();

    use_effect(move || {
        state.bootstrap();
    });

    let active_tab = *state.tab.read();
    let notice = state.status_notice.read().clone();
    let audio_play = state.audio_play.read().clone();

    rsx! {
        style { "{APP_CSS}" }

        div { class: "app-shell",
            TopBar { state }

            if let Some(msg) = notice {
                div {
                    class: "info-banner",
                    style: "margin: 8px 12px 0; display: flex; justify-content: space-between; align-items: center; gap: 8px;",
                    span { "{msg}" }
                    button {
                        class: "btn btn-sm",
                        onclick: move |_| state.status_notice.set(None),
                        "Dismiss"
                    }
                }
            }

            match active_tab {
                TabMode::Chat => rsx! { ChatView { state } },
                TabMode::Practice => rsx! { PracticeView { state } },
                TabMode::Vocab => rsx! { VocabView { state } },
            }

            BottomNav { state }
            ModalSheet { state }

            if let Some((nonce, src)) = audio_play {
                audio {
                    key: "audio-{nonce}",
                    class: "audio-hidden",
                    autoplay: true,
                    src: "{src}",
                }
            }
        }
    }
}
