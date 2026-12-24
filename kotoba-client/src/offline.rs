//! Offline SRS card cache and pending review queue backed by a local JSON file.

use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

use serde::{Deserialize, Serialize};

use crate::api::ApiClient;
use crate::models::{VocabCard, settings_path};

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct QueuedReview {
    #[serde(default)]
    pub vocab_id: i64,
    #[serde(default)]
    pub card_key: String,
    #[serde(default)]
    pub rating: String,
    #[serde(default)]
    pub queued_at_ms: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
struct OfflineSrsData {
    #[serde(default)]
    cached_cards: Vec<VocabCard>,
    #[serde(default)]
    pending_reviews: Vec<QueuedReview>,
}

/// JSON-backed offline SRS card cache and review queue.
#[derive(Debug, Clone)]
pub struct OfflineSrsStore {
    path: PathBuf,
    data: OfflineSrsData,
}

fn now_epoch_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

impl OfflineSrsStore {
    /// Default location in the user's Kotoba config/data directory.
    pub fn default_path() -> PathBuf {
        settings_path().with_file_name("offline_srs.json")
    }

    /// Open (or initialize) the store at the default config path.
    pub fn open_default() -> Self {
        Self::new(Self::default_path())
    }

    /// Open (or initialize) the store at a specific file path (useful for tests).
    pub fn new(path: impl Into<PathBuf>) -> Self {
        let path = path.into();
        let data = std::fs::read(&path)
            .ok()
            .and_then(|bytes| serde_json::from_slice::<OfflineSrsData>(&bytes).ok())
            .unwrap_or_default();
        Self { path, data }
    }

    pub fn open(path: impl Into<PathBuf>) -> Self {
        Self::new(path)
    }

    pub fn path(&self) -> &Path {
        &self.path
    }

    fn persist(&self) -> Result<(), String> {
        if let Some(parent) = self.path.parent()
            && !parent.as_os_str().is_empty()
        {
            std::fs::create_dir_all(parent)
                .map_err(|e| format!("Could not create offline SRS folder: {e}"))?;
        }
        let bytes = serde_json::to_vec_pretty(&self.data)
            .map_err(|e| format!("Could not serialize offline SRS store: {e}"))?;
        std::fs::write(&self.path, bytes)
            .map_err(|e| format!("Could not write offline SRS store: {e}"))
    }

    /// Replace the cached cards snapshot and persist to disk.
    pub fn cache_cards(&mut self, cards: &[VocabCard]) -> Result<(), String> {
        self.data.cached_cards = cards.to_vec();
        self.persist()
    }

    /// Return the cached cards snapshot.
    pub fn load_cached_cards(&self) -> Vec<VocabCard> {
        self.data.cached_cards.clone()
    }

    /// Enqueue an offline SRS review by numeric vocab ID and persist to disk.
    pub fn queue_review(&mut self, vocab_id: i64, rating: &str) -> Result<(), String> {
        let clean_rating = rating.trim().to_ascii_lowercase();
        self.data.pending_reviews.push(QueuedReview {
            vocab_id,
            card_key: vocab_id.to_string(),
            rating: clean_rating,
            queued_at_ms: now_epoch_ms(),
        });
        self.persist()
    }

    /// Enqueue an offline SRS review by string card ID or word key and persist to disk.
    pub fn queue_review_key(
        &mut self,
        card_key: impl Into<String>,
        rating: &str,
    ) -> Result<(), String> {
        let key = card_key.into().trim().to_owned();
        let vocab_id = key.parse::<i64>().unwrap_or(0);
        let clean_rating = rating.trim().to_ascii_lowercase();
        self.data.pending_reviews.push(QueuedReview {
            vocab_id,
            card_key: key,
            rating: clean_rating,
            queued_at_ms: now_epoch_ms(),
        });
        self.persist()
    }

    /// Number of reviews waiting to be flushed to the server.
    pub fn pending_count(&self) -> usize {
        self.data.pending_reviews.len()
    }

    /// Inspect queued reviews.
    pub fn pending_reviews(&self) -> &[QueuedReview] {
        &self.data.pending_reviews
    }

    /// Flush queued reviews to the Kotoba server.
    /// Removes succeeded reviews, keeps failed ones, persists state, and returns the count flushed.
    pub fn flush_to_server(&mut self, api: &ApiClient) -> usize {
        if self.data.pending_reviews.is_empty() {
            return 0;
        }
        let mut remaining = Vec::with_capacity(self.data.pending_reviews.len());
        let mut flushed = 0usize;

        for item in self.data.pending_reviews.drain(..) {
            let key = if item.card_key.is_empty() {
                item.vocab_id.to_string()
            } else {
                item.card_key.clone()
            };
            if api.review_vocab(&key, &item.rating).is_ok() {
                flushed += 1;
            } else {
                remaining.push(item);
            }
        }

        self.data.pending_reviews = remaining;
        let _ = self.persist();
        flushed
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{Read, Write};
    use std::net::TcpListener;
    use std::thread;

    fn temp_store_path(name: &str) -> PathBuf {
        let mut p = std::env::temp_dir();
        p.push(format!(
            "kotoba_offline_test_{}_{}_{}.json",
            name,
            std::process::id(),
            now_epoch_ms()
        ));
        p
    }

    #[test]
    fn cache_cards_and_queue_reviews_persist_across_reloads() {
        let path = temp_store_path("persist");
        let _ = std::fs::remove_file(&path);

        let mut store = OfflineSrsStore::new(&path);
        assert_eq!(store.pending_count(), 0);
        assert!(store.load_cached_cards().is_empty());

        let cards = vec![
            VocabCard {
                id: "v-1".to_owned(),
                word: "食べる".to_owned(),
                reading: "たべる".to_owned(),
                meaning: "to eat".to_owned(),
                level: "N5".to_owned(),
                ..Default::default()
            },
            VocabCard {
                id: "v-2".to_owned(),
                word: "飲む".to_owned(),
                reading: "のむ".to_owned(),
                meaning: "to drink".to_owned(),
                level: "N5".to_owned(),
                ..Default::default()
            },
        ];
        store.cache_cards(&cards).unwrap();
        store.queue_review(101, "good").unwrap();
        store.queue_review_key("v-2", "hard").unwrap();
        assert_eq!(store.pending_count(), 2);

        // Reload from disk in a fresh instance
        let reloaded = OfflineSrsStore::open(&path);
        let loaded_cards = reloaded.load_cached_cards();
        assert_eq!(loaded_cards.len(), 2);
        assert_eq!(loaded_cards[0].word, "食べる");
        assert_eq!(loaded_cards[1].word, "飲む");
        assert_eq!(reloaded.pending_count(), 2);
        assert_eq!(reloaded.pending_reviews()[0].vocab_id, 101);
        assert_eq!(reloaded.pending_reviews()[0].card_key, "101");
        assert_eq!(reloaded.pending_reviews()[0].rating, "good");
        assert_eq!(reloaded.pending_reviews()[1].card_key, "v-2");
        assert_eq!(reloaded.pending_reviews()[1].rating, "hard");

        let _ = std::fs::remove_file(&path);
    }

    #[test]
    fn flush_to_server_removes_succeeded_and_keeps_failed() {
        let path = temp_store_path("flush");
        let _ = std::fs::remove_file(&path);

        // Spin up a tiny mock HTTP server that accepts card "101" and rejects "202"
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let addr = listener.local_addr().unwrap();
        let handle = thread::spawn(move || {
            for _ in 0..2 {
                let (mut stream, _) = listener.accept().unwrap();
                let mut raw = Vec::new();
                let mut chunk = [0u8; 1024];
                let mut expected_total: Option<usize> = None;
                loop {
                    let n = stream.read(&mut chunk).unwrap_or(0);
                    if n == 0 {
                        break;
                    }
                    raw.extend_from_slice(&chunk[..n]);
                    if expected_total.is_none()
                        && let Some(pos) = raw.windows(4).position(|w| w == b"\r\n\r\n")
                    {
                        let hdr = String::from_utf8_lossy(&raw[..pos]);
                        let cl = hdr
                            .lines()
                            .find_map(|line| {
                                let (k, v) = line.split_once(':')?;
                                if k.eq_ignore_ascii_case("content-length") {
                                    v.trim().parse::<usize>().ok()
                                } else {
                                    None
                                }
                            })
                            .unwrap_or(0);
                        expected_total = Some(pos + 4 + cl);
                    }
                    if let Some(tot) = expected_total
                        && raw.len() >= tot
                    {
                        break;
                    }
                }
                let req_str = String::from_utf8_lossy(&raw);
                let resp = if req_str.contains("\"101\"") {
                    "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 11\r\nConnection: close\r\n\r\n{\"ok\":true}"
                } else {
                    "HTTP/1.1 500 Internal Server Error\r\nContent-Type: application/json\r\nContent-Length: 23\r\nConnection: close\r\n\r\n{\"detail\":\"temp error\"}"
                };
                let _ = stream.write_all(resp.as_bytes());
                let _ = stream.flush();
            }
        });

        let mut store = OfflineSrsStore::new(&path);
        store.queue_review(101, "good").unwrap();
        store.queue_review(202, "again").unwrap();
        assert_eq!(store.pending_count(), 2);

        let api = ApiClient::new(format!("http://{addr}"), None);
        let flushed = store.flush_to_server(&api);
        handle.join().unwrap();

        assert_eq!(flushed, 1);
        assert_eq!(store.pending_count(), 1);
        assert_eq!(store.pending_reviews()[0].vocab_id, 202);
        assert_eq!(store.pending_reviews()[0].rating, "again");

        // Verify persisted state also has only the failed item
        let reloaded = OfflineSrsStore::open(&path);
        assert_eq!(reloaded.pending_count(), 1);
        assert_eq!(reloaded.pending_reviews()[0].vocab_id, 202);

        let _ = std::fs::remove_file(&path);
    }
}
