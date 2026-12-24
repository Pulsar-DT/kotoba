//! Blocking HTTP helpers with optional Bearer token authentication.
//!
//! All calls are intended to run on a background executor thread.

use std::time::Duration;

use base64::Engine as _;
use serde_json::{Value, json};

use crate::models::{
    CatchUpRequest, CatchUpResponse, ClozeCardResponse, DailyPlan, GrammarMilestone,
    GrammarMilestonesResponse, HvptQuizResponse, ImmersionResponse, ImportVocabResponse,
    MinimalPairsResponse, OnboardingRequest, OnboardingResponse, PackVocabResponse, PacksResponse,
    PairNotesResponse, SavePairNoteRequest, SavePairNoteResponse, SessionDebriefResponse,
    TokenizeResponse, TtsConfig,
};

fn encode_query_component(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for b in s.bytes() {
        match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => {
                out.push(b as char);
            }
            _ => {
                out.push_str(&format!("%{:02X}", b));
            }
        }
    }
    out
}

fn agent(secs: u64) -> ureq::Agent {
    ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_secs(4))
        .timeout_read(Duration::from_secs(secs))
        .timeout_write(Duration::from_secs(10))
        .build()
}

fn apply_auth(req: ureq::Request, api_token: Option<&str>) -> ureq::Request {
    match api_token.map(str::trim).filter(|t| !t.is_empty()) {
        Some(token) => req.set("Authorization", &format!("Bearer {token}")),
        None => req,
    }
}

fn describe(err: ureq::Error) -> String {
    match err {
        ureq::Error::Status(code, resp) => {
            let body = resp.into_string().unwrap_or_default();
            let detail = serde_json::from_str::<Value>(&body)
                .ok()
                .and_then(|v| {
                    v.get("detail").and_then(|d| {
                        d.as_str()
                            .map(str::to_owned)
                            .or_else(|| d.get("message").and_then(|m| m.as_str()).map(str::to_owned))
                    })
                })
                .unwrap_or_else(|| body.chars().take(180).collect());
            if code == 401 {
                "Unauthorized — check your API Bearer Token in Settings.".to_owned()
            } else if code == 503 {
                "Kotoba's brain isn't reachable yet. Check the server in Settings.".to_owned()
            } else {
                format!("Server error {code}: {detail}")
            }
        }
        ureq::Error::Transport(t) => format!("Can't reach the Kotoba server: {t}"),
    }
}

pub fn get_json(url: &str, api_token: Option<&str>, timeout_secs: u64) -> Result<Value, String> {
    let req = apply_auth(agent(timeout_secs).get(url), api_token);
    match req.call() {
        Ok(resp) => resp
            .into_json::<Value>()
            .map_err(|e| format!("Bad response from server: {e}")),
        Err(e) => Err(describe(e)),
    }
}

pub fn get_text(url: &str, api_token: Option<&str>, timeout_secs: u64) -> Result<String, String> {
    let req = apply_auth(agent(timeout_secs).get(url), api_token);
    match req.call() {
        Ok(resp) => resp
            .into_string()
            .map_err(|e| format!("Bad text response from server: {e}")),
        Err(e) => Err(describe(e)),
    }
}

pub fn post_json(
    url: &str,
    body: &Value,
    api_token: Option<&str>,
    timeout_secs: u64,
) -> Result<Value, String> {
    let req = apply_auth(
        agent(timeout_secs)
            .post(url)
            .set("Content-Type", "application/json"),
        api_token,
    );
    match req.send_json(body.clone()) {
        Ok(resp) => resp
            .into_json::<Value>()
            .map_err(|e| format!("Bad response from server: {e}")),
        Err(e) => Err(describe(e)),
    }
}

pub fn put_json(
    url: &str,
    body: &Value,
    api_token: Option<&str>,
    timeout_secs: u64,
) -> Result<Value, String> {
    let req = apply_auth(
        agent(timeout_secs)
            .put(url)
            .set("Content-Type", "application/json"),
        api_token,
    );
    match req.send_json(body.clone()) {
        Ok(resp) => resp
            .into_json::<Value>()
            .map_err(|e| format!("Bad response from server: {e}")),
        Err(e) => Err(describe(e)),
    }
}

pub fn delete_json(url: &str, api_token: Option<&str>, timeout_secs: u64) -> Result<Value, String> {
    let req = apply_auth(agent(timeout_secs).delete(url), api_token);
    match req.call() {
        Ok(resp) => resp
            .into_json::<Value>()
            .map_err(|e| format!("Bad response from server: {e}")),
        Err(e) => Err(describe(e)),
    }
}

pub fn post_bytes(
    url: &str,
    body: &Value,
    api_token: Option<&str>,
    timeout_secs: u64,
) -> Result<Vec<u8>, String> {
    let req = apply_auth(
        agent(timeout_secs)
            .post(url)
            .set("Content-Type", "application/json"),
        api_token,
    );
    match req.send_json(body.clone()) {
        Ok(resp) => {
            let mut out = Vec::new();
            std::io::Read::read_to_end(&mut resp.into_reader(), &mut out)
                .map_err(|e| format!("Could not read audio: {e}"))?;
            Ok(out)
        }
        Err(e) => Err(describe(e)),
    }
}

pub fn encode_b64(bytes: &[u8]) -> String {
    base64::engine::general_purpose::STANDARD.encode(bytes)
}

pub fn decode_b64(text: &str) -> Option<Vec<u8>> {
    base64::engine::general_purpose::STANDARD.decode(text).ok()
}

/// Thin HTTP client wrapping `(base_url, api_token)`.
#[derive(Debug, Clone)]
pub struct KotobaClient {
    base_url: String,
    api_token: Option<String>,
}

pub type ApiClient = KotobaClient;

impl KotobaClient {
    pub fn new(base_url: impl Into<String>, api_token: Option<String>) -> Self {
        let base_url = base_url.into().trim().trim_end_matches('/').to_owned();
        let api_token = api_token
            .map(|t| t.trim().to_owned())
            .filter(|t| !t.is_empty());
        Self { base_url, api_token }
    }

    pub fn base_url(&self) -> &str {
        &self.base_url
    }

    pub fn token(&self) -> Option<&str> {
        self.api_token.as_deref()
    }

    pub fn url(&self, path: &str) -> String {
        if path.starts_with('/') {
            format!("{}{}", self.base_url, path)
        } else {
            format!("{}/{}", self.base_url, path)
        }
    }

    pub fn get_json(&self, path: &str, timeout_secs: u64) -> Result<Value, String> {
        get_json(&self.url(path), self.token(), timeout_secs)
    }

    pub fn get_text(&self, path: &str, timeout_secs: u64) -> Result<String, String> {
        get_text(&self.url(path), self.token(), timeout_secs)
    }

    pub fn post_json(&self, path: &str, body: &Value, timeout_secs: u64) -> Result<Value, String> {
        post_json(&self.url(path), body, self.token(), timeout_secs)
    }

    pub fn put_json(&self, path: &str, body: &Value, timeout_secs: u64) -> Result<Value, String> {
        put_json(&self.url(path), body, self.token(), timeout_secs)
    }

    pub fn delete_json(&self, path: &str, timeout_secs: u64) -> Result<Value, String> {
        delete_json(&self.url(path), self.token(), timeout_secs)
    }

    pub fn post_bytes(&self, path: &str, body: &Value, timeout_secs: u64) -> Result<Vec<u8>, String> {
        post_bytes(&self.url(path), body, self.token(), timeout_secs)
    }

    pub fn get_packs(&self) -> Result<PacksResponse, String> {
        let v = self.get_json("/api/packs", 10)?;
        serde_json::from_value(v).map_err(|e| format!("Bad packs payload: {e}"))
    }

    pub fn set_pair(&self, source_lang: &str, target_lang: &str) -> Result<Value, String> {
        let body = json!({
            "source_lang": source_lang,
            "target_lang": target_lang,
        });
        self.post_json("/api/progress/pair", &body, 10)
    }

    pub fn get_tts_config(&self) -> Result<TtsConfig, String> {
        let v = self.get_json("/api/config/tts", 10)?;
        serde_json::from_value(v).map_err(|e| format!("Bad TTS config payload: {e}"))
    }

    pub fn update_tts_config(
        &self,
        backend: &str,
        base_url: &str,
        model: &str,
        voice: &str,
        api_key: Option<&str>,
    ) -> Result<TtsConfig, String> {
        let mut body = json!({
            "backend": backend,
            "base_url": base_url,
            "model": model,
            "voice": voice,
        });
        if let Some(k) = api_key {
            body["api_key"] = json!(k);
        }
        let v = self.put_json("/api/config/tts", &body, 15)?;
        serde_json::from_value(v).map_err(|e| format!("Bad TTS config payload: {e}"))
    }

    pub fn get_pair_notes(&self) -> Result<PairNotesResponse, String> {
        let v = self.get_json("/api/progress/notes", 10)?;
        serde_json::from_value(v).map_err(|e| format!("Bad pair notes payload: {e}"))
    }

    pub fn save_pair_note(&self, req: &SavePairNoteRequest) -> Result<SavePairNoteResponse, String> {
        let body = serde_json::to_value(req).map_err(|e| format!("Bad pair note request: {e}"))?;
        let v = self.post_json("/api/progress/notes", &body, 10)?;
        serde_json::from_value(v).map_err(|e| format!("Bad save pair note payload: {e}"))
    }

    pub fn delete_pair_note(&self, note_id: i64) -> Result<(), String> {
        let path = format!("/api/progress/notes/{note_id}");
        self.delete_json(&path, 10)?;
        Ok(())
    }

    pub fn get_minimal_pairs(
        &self,
        pack_code: &str,
        pattern: Option<&str>,
    ) -> Result<MinimalPairsResponse, String> {
        let code = encode_query_component(pack_code);
        let mut path = format!("/api/packs/{code}/minimal-pairs");
        if let Some(pat) = pattern.map(str::trim).filter(|s| !s.is_empty()) {
            path.push_str(&format!("?pattern={}", encode_query_component(pat)));
        }
        let v = self.get_json(&path, 10)?;
        serde_json::from_value(v).map_err(|e| format!("Bad minimal pairs payload: {e}"))
    }

    pub fn get_pack_vocab(
        &self,
        pack_code: &str,
        q: Option<&str>,
        tier: Option<&str>,
        limit: usize,
    ) -> Result<PackVocabResponse, String> {
        let code = encode_query_component(pack_code);
        let mut params = vec![format!("limit={}", limit.max(1))];
        if let Some(query) = q.map(str::trim).filter(|s| !s.is_empty()) {
            params.push(format!("q={}", encode_query_component(query)));
        }
        if let Some(t) = tier.map(str::trim).filter(|s| !s.is_empty()) {
            params.push(format!("tier={}", encode_query_component(t)));
        }
        let path = format!("/api/packs/{code}/vocab?{}", params.join("&"));
        let v = self.get_json(&path, 12)?;
        serde_json::from_value(v).map_err(|e| format!("Bad pack vocab payload: {e}"))
    }

    pub fn add_vocab(
        &self,
        word: &str,
        reading: &str,
        meaning: &str,
        example: &str,
        level: Option<&str>,
    ) -> Result<Value, String> {
        let mut body = json!({
            "word": word,
            "reading": reading,
            "meaning": meaning,
            "example": example,
        });
        if let Some(lv) = level.map(str::trim).filter(|s| !s.is_empty()) {
            body["level"] = json!(lv);
        }
        self.post_json("/api/vocab", &body, 12)
    }

    pub fn session_debrief(&self, session_id: &str) -> Result<SessionDebriefResponse, String> {
        let sid = encode_query_component(session_id);
        let path = format!("/api/sessions/{sid}/debrief");
        let v = self.post_json(&path, &json!({}), 90)?;
        serde_json::from_value(v).map_err(|e| format!("Bad session debrief payload: {e}"))
    }

    pub fn hvpt_quiz(
        &self,
        pack: Option<&str>,
        pattern: Option<&str>,
        speak: bool,
    ) -> Result<HvptQuizResponse, String> {
        let mut body = json!({ "speak": speak });
        if let Some(p) = pack.map(str::trim).filter(|s| !s.is_empty()) {
            body["pack"] = json!(p);
        }
        if let Some(pat) = pattern.map(str::trim).filter(|s| !s.is_empty()) {
            body["pattern"] = json!(pat);
        }
        let v = self.post_json("/api/practice/hvpt/quiz", &body, 30)?;
        serde_json::from_value(v).map_err(|e| format!("Bad HVPT quiz payload: {e}"))
    }

    pub fn cloze_card(
        &self,
        pack: Option<&str>,
        card_id: Option<&str>,
    ) -> Result<ClozeCardResponse, String> {
        let mut body = json!({});
        if let Some(p) = pack.map(str::trim).filter(|s| !s.is_empty()) {
            body["pack"] = json!(p);
        }
        if let Some(cid) = card_id.map(str::trim).filter(|s| !s.is_empty()) {
            body["card_id"] = json!(cid);
        }
        let v = self.post_json("/api/practice/cloze", &body, 15)?;
        serde_json::from_value(v).map_err(|e| format!("Bad cloze card payload: {e}"))
    }

    pub fn catchup_progress(&self, background: &str) -> Result<CatchUpResponse, String> {
        let req = CatchUpRequest {
            background: background.to_owned(),
        };
        let body = serde_json::to_value(&req).map_err(|e| format!("Bad catch-up request: {e}"))?;
        let v = self.post_json("/api/progress/catchup", &body, 90)?;
        serde_json::from_value(v).map_err(|e| format!("Bad catch-up payload: {e}"))
    }

    pub fn review_vocab(&self, word_or_id: &str, grade: &str) -> Result<Value, String> {
        let body = json!({
            "word": word_or_id,
            "grade": grade,
        });
        self.post_json("/api/vocab/review", &body, 12)
    }

    pub fn get_daily_plan(&self) -> Result<DailyPlan, String> {
        let v = self.get_json("/api/daily-plan", 15)?;
        serde_json::from_value(v).map_err(|e| format!("Bad daily plan payload: {e}"))
    }

    pub fn complete_onboarding(&self, req: &OnboardingRequest) -> Result<OnboardingResponse, String> {
        let body =
            serde_json::to_value(req).map_err(|e| format!("Bad onboarding request: {e}"))?;
        let v = self.post_json("/api/onboarding/complete", &body, 90)?;
        serde_json::from_value(v).map_err(|e| format!("Bad onboarding payload: {e}"))
    }

    pub fn tokenize(&self, text: &str, lang: Option<&str>) -> Result<TokenizeResponse, String> {
        let mut body = json!({ "text": text });
        if let Some(l) = lang.map(str::trim).filter(|s| !s.is_empty()) {
            body["lang"] = json!(l);
        }
        let v = self.post_json("/api/tokenize", &body, 15)?;
        serde_json::from_value(v).map_err(|e| format!("Bad tokenize payload: {e}"))
    }

    pub fn get_grammar_milestones(&self) -> Result<GrammarMilestonesResponse, String> {
        let v = self.get_json("/api/grammar/milestones", 12)?;
        serde_json::from_value(v).map_err(|e| format!("Bad grammar milestones payload: {e}"))
    }

    pub fn update_grammar_milestone(
        &self,
        pattern_id: &str,
        status: &str,
        tier: &str,
    ) -> Result<GrammarMilestone, String> {
        let body = json!({
            "pattern_id": pattern_id,
            "status": status,
            "tier": tier,
        });
        let v = self.post_json("/api/grammar/milestones", &body, 12)?;
        if let Some(m) = v.get("milestone") {
            serde_json::from_value(m.clone())
                .map_err(|e| format!("Bad grammar milestone payload: {e}"))
        } else {
            serde_json::from_value(v).map_err(|e| format!("Bad grammar milestone payload: {e}"))
        }
    }

    pub fn analyze_immersion(
        &self,
        text: &str,
        lang: Option<&str>,
    ) -> Result<ImmersionResponse, String> {
        let mut body = json!({ "text": text });
        if let Some(l) = lang.map(str::trim).filter(|s| !s.is_empty()) {
            body["lang"] = json!(l);
        }
        let v = self.post_json("/api/immersion/analyze", &body, 20)?;
        serde_json::from_value(v).map_err(|e| format!("Bad immersion payload: {e}"))
    }

    pub fn import_vocab_csv(&self, csv_text: &str) -> Result<ImportVocabResponse, String> {
        let body = json!({ "csv": csv_text });
        let v = self.post_json("/api/vocab/import", &body, 30)?;
        serde_json::from_value(v).map_err(|e| format!("Bad vocab import payload: {e}"))
    }

    pub fn export_vocab_csv(&self) -> Result<String, String> {
        self.get_text("/api/vocab/export", 20)
    }
}
