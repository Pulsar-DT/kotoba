//! Shared renderer-agnostic client crate for Kotoba.
//!
//! Contains HTTP API helpers, data models, static tutor content, pure helpers,
//! and practice/review state machines with zero UI or OS audio dependencies.

pub mod api;
pub mod content;
pub mod helpers;
pub mod models;
pub mod offline;
pub mod state;
