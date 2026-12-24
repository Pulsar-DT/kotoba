//! Blocking HTTP helpers with optional Bearer token authentication.
//!
//! All calls are intended to run on a background executor thread.

use std::time::Duration;

use base64::Engine as _;
use serde_json::{Value, json};

use crate::models::{
    AuthInvitesResponse, AuthStatusResponse, AuthTokenResponse, AuthUsersResponse, CatchUpRequest,
    CatchUpResponse, ClozeCardResponse, CurriculumUnitsResponse, DailyPlan, DictionariesResponse,
    GrammarMilestone, GrammarMilestonesResponse, HvptQuizResponse, ImmersionResponse,
    ImportVocabResponse, InviteCode, JournalEntry, JournalListResponse, LibraryItem,
    LibraryListResponse, MinimalPairsResponse, MistakeItem, MistakesResponse, OnboardingRequest,
    OnboardingResponse, PackVocabResponse, PacksResponse, PairNotesResponse, PitchCompareResponse,
    SavePairNoteRequest, SavePairNoteResponse, ScriptDeckResponse, ScriptQuizResponse,
    SessionDebriefResponse, SrsQueueResponse, SubtitleMineResponse, TokenizeResponse, TtsConfig,
    WeakPhonemesResponse,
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

pub fn get_bytes(url: &str, api_token: Option<&str>, timeout_secs: u64) -> Result<Vec<u8>, String> {
    let req = apply_auth(agent(timeout_secs).get(url), api_token);
    match req.call() {
        Ok(resp) => {
            let mut out = Vec::new();
            std::io::Read::read_to_end(&mut resp.into_reader(), &mut out)
                .map_err(|e| format!("Could not read bytes from server: {e}"))?;
            Ok(out)
        }
        Err(e) => Err(describe(e)),
    }
}

pub fn post_raw_bytes(
    url: &str,
    bytes: &[u8],
    content_type: &str,
    api_token: Option<&str>,
    timeout_secs: u64,
) -> Result<Value, String> {
    let req = apply_auth(
        agent(timeout_secs)
            .post(url)
            .set("Content-Type", content_type),
        api_token,
    );
    match req.send_bytes(bytes) {
        Ok(resp) => resp
            .into_json::<Value>()
            .map_err(|e| format!("Bad response from server: {e}")),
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

    pub fn get_bytes(&self, path: &str, timeout_secs: u64) -> Result<Vec<u8>, String> {
        get_bytes(&self.url(path), self.token(), timeout_secs)
    }

    pub fn post_raw_bytes(
        &self,
        path: &str,
        bytes: &[u8],
        content_type: &str,
        timeout_secs: u64,
    ) -> Result<Value, String> {
        post_raw_bytes(&self.url(path), bytes, content_type, self.token(), timeout_secs)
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

    // ---- Auth & Admin ----

    pub fn auth_status(&self) -> Result<AuthStatusResponse, String> {
        let v = self.get_json("/api/auth/status", 10)?;
        serde_json::from_value(v).map_err(|e| format!("Bad auth status payload: {e}"))
    }

    pub fn auth_register(
        &self,
        username: &str,
        password: &str,
        display_name: &str,
        invite_code: &str,
        device_label: &str,
    ) -> Result<AuthTokenResponse, String> {
        let body = json!({
            "username": username,
            "password": password,
            "display_name": display_name,
            "invite_code": invite_code,
            "device_label": device_label,
        });
        let v = self.post_json("/api/auth/register", &body, 15)?;
        serde_json::from_value(v).map_err(|e| format!("Bad auth register payload: {e}"))
    }

    pub fn auth_login(
        &self,
        username: &str,
        password: &str,
        device_label: &str,
    ) -> Result<AuthTokenResponse, String> {
        let body = json!({
            "username": username,
            "password": password,
            "device_label": device_label,
        });
        let v = self.post_json("/api/auth/login", &body, 15)?;
        serde_json::from_value(v).map_err(|e| format!("Bad auth login payload: {e}"))
    }

    pub fn auth_logout(&self) -> Result<(), String> {
        self.post_json("/api/auth/logout", &json!({}), 10)?;
        Ok(())
    }

    pub fn auth_set_signup_mode(&self, signup_mode: &str) -> Result<String, String> {
        let body = json!({ "signup_mode": signup_mode });
        let v = self.put_json("/api/auth/config", &body, 10)?;
        Ok(v.get("signup_mode")
            .and_then(|s| s.as_str())
            .unwrap_or(signup_mode)
            .to_owned())
    }

    pub fn auth_list_invites(&self) -> Result<AuthInvitesResponse, String> {
        let v = self.get_json("/api/auth/invites", 10)?;
        serde_json::from_value(v).map_err(|e| format!("Bad auth invites payload: {e}"))
    }

    pub fn auth_create_invite(
        &self,
        max_uses: u32,
        expires_days: u32,
    ) -> Result<InviteCode, String> {
        let body = json!({
            "max_uses": max_uses,
            "expires_days": expires_days,
        });
        let v = self.post_json("/api/auth/invites", &body, 10)?;
        if let Some(inv) = v.get("invite") {
            serde_json::from_value(inv.clone())
                .map_err(|e| format!("Bad invite payload: {e}"))
        } else {
            serde_json::from_value(v).map_err(|e| format!("Bad invite payload: {e}"))
        }
    }

    pub fn auth_delete_invite(&self, code: &str) -> Result<(), String> {
        let c = encode_query_component(code);
        let path = format!("/api/auth/invites/{c}");
        self.delete_json(&path, 10)?;
        Ok(())
    }

    pub fn auth_list_users(&self) -> Result<AuthUsersResponse, String> {
        let v = self.get_json("/api/auth/users", 10)?;
        serde_json::from_value(v).map_err(|e| format!("Bad auth users payload: {e}"))
    }

    // ---- Two-Tier Dictionaries ----

    pub fn list_dictionaries(&self) -> Result<DictionariesResponse, String> {
        let v = self.get_json("/api/dictionaries", 12)?;
        serde_json::from_value(v).map_err(|e| format!("Bad dictionaries payload: {e}"))
    }

    pub fn install_full_dictionary(&self, lang: &str) -> Result<Value, String> {
        let l = encode_query_component(lang);
        let path = format!("/api/dictionaries/{l}/install");
        self.post_json(&path, &json!({}), 30)
    }

    pub fn delete_full_dictionary(&self, lang: &str) -> Result<(), String> {
        let l = encode_query_component(lang);
        let path = format!("/api/dictionaries/{l}");
        self.delete_json(&path, 15)?;
        Ok(())
    }

    pub fn search_dictionary_scoped(
        &self,
        query: &str,
        lang: &str,
        scope: &str,
    ) -> Result<Value, String> {
        let path = format!(
            "/api/dictionary/lookup?q={}&lang={}&scope={}",
            encode_query_component(query),
            encode_query_component(lang),
            encode_query_component(scope),
        );
        self.get_json(&path, 15)
    }

    // ---- Context-Rich Sentence Mining & Multi-Mode SRS ----

    pub fn add_vocab_with_context(
        &self,
        word: &str,
        reading: &str,
        meaning: &str,
        context_sentence: &str,
        context_source: &str,
    ) -> Result<Value, String> {
        let body = json!({
            "word": word,
            "reading": reading,
            "meaning": meaning,
            "example": context_sentence,
            "context_sentence": context_sentence,
            "context_source": context_source,
        });
        self.post_json("/api/vocab", &body, 12)
    }

    pub fn get_srs_queue(&self, mode: &str, limit: usize) -> Result<SrsQueueResponse, String> {
        let path = format!(
            "/api/vocab/queue?mode={}&limit={}",
            encode_query_component(mode),
            limit.max(1),
        );
        let v = self.get_json(&path, 15)?;
        serde_json::from_value(v).map_err(|e| format!("Bad SRS queue payload: {e}"))
    }

    // ---- Weak-Phoneme Mastery & Pitch-Contour Shadowing ----

    pub fn get_weak_phonemes(&self, lang: Option<&str>) -> Result<WeakPhonemesResponse, String> {
        let mut path = "/api/pronunciation/weak-phonemes".to_owned();
        if let Some(l) = lang.map(str::trim).filter(|s| !s.is_empty()) {
            path.push_str(&format!("?lang={}", encode_query_component(l)));
        }
        let v = self.get_json(&path, 15)?;
        serde_json::from_value(v).map_err(|e| format!("Bad weak phonemes payload: {e}"))
    }

    pub fn compare_shadowing(
        &self,
        text: &str,
        user_audio_b64: &str,
    ) -> Result<PitchCompareResponse, String> {
        let body = json!({
            "text": text,
            "user_audio_b64": user_audio_b64,
        });
        let v = self.post_json("/api/practice/shadow/compare", &body, 60)?;
        serde_json::from_value(v).map_err(|e| format!("Bad pitch compare payload: {e}"))
    }

    // ---- Immersion Library, Subtitles & i+1 Story Generator ----

    pub fn list_library(&self, lang: Option<&str>) -> Result<LibraryListResponse, String> {
        let mut path = "/api/library".to_owned();
        if let Some(l) = lang.map(str::trim).filter(|s| !s.is_empty()) {
            path.push_str(&format!("?lang={}", encode_query_component(l)));
        }
        let v = self.get_json(&path, 12)?;
        serde_json::from_value(v).map_err(|e| format!("Bad library list payload: {e}"))
    }

    pub fn save_library_item(
        &self,
        title: &str,
        text: &str,
        source_type: &str,
    ) -> Result<LibraryItem, String> {
        let body = json!({
            "title": title,
            "text": text,
            "source_type": source_type,
        });
        let v = self.post_json("/api/library", &body, 20)?;
        if let Some(item) = v.get("item") {
            serde_json::from_value(item.clone())
                .map_err(|e| format!("Bad library item payload: {e}"))
        } else {
            serde_json::from_value(v).map_err(|e| format!("Bad library item payload: {e}"))
        }
    }

    pub fn get_library_item(&self, item_id: &str) -> Result<Value, String> {
        let id = encode_query_component(item_id);
        let path = format!("/api/library/{id}");
        self.get_json(&path, 15)
    }

    pub fn delete_library_item(&self, item_id: &str) -> Result<(), String> {
        let id = encode_query_component(item_id);
        let path = format!("/api/library/{id}");
        self.delete_json(&path, 12)?;
        Ok(())
    }

    pub fn mine_subtitles(
        &self,
        raw_text: &str,
        lang: Option<&str>,
    ) -> Result<SubtitleMineResponse, String> {
        let mut body = json!({ "text": raw_text });
        if let Some(l) = lang.map(str::trim).filter(|s| !s.is_empty()) {
            body["lang"] = json!(l);
        }
        let v = self.post_json("/api/immersion/subtitles", &body, 30)?;
        serde_json::from_value(v).map_err(|e| format!("Bad subtitle mine payload: {e}"))
    }

    pub fn generate_i_plus_one_story(&self, topic: &str, save: bool) -> Result<Value, String> {
        let body = json!({
            "topic": topic,
            "save": save,
        });
        self.post_json("/api/immersion/story", &body, 90)
    }

    // ---- Guided Unit Path & Script / Alphabet Trainer ----

    pub fn get_curriculum_units(
        &self,
        lang: Option<&str>,
    ) -> Result<CurriculumUnitsResponse, String> {
        let mut path = "/api/curriculum/units".to_owned();
        if let Some(l) = lang.map(str::trim).filter(|s| !s.is_empty()) {
            path.push_str(&format!("?lang={}", encode_query_component(l)));
        }
        let v = self.get_json(&path, 15)?;
        serde_json::from_value(v).map_err(|e| format!("Bad curriculum units payload: {e}"))
    }

    pub fn get_script_deck(
        &self,
        lang: Option<&str>,
        group: Option<&str>,
    ) -> Result<ScriptDeckResponse, String> {
        let mut params = Vec::new();
        if let Some(l) = lang.map(str::trim).filter(|s| !s.is_empty()) {
            params.push(format!("lang={}", encode_query_component(l)));
        }
        if let Some(g) = group.map(str::trim).filter(|s| !s.is_empty()) {
            params.push(format!("group={}", encode_query_component(g)));
        }
        let path = if params.is_empty() {
            "/api/script/deck".to_owned()
        } else {
            format!("/api/script/deck?{}", params.join("&"))
        };
        let v = self.get_json(&path, 12)?;
        serde_json::from_value(v).map_err(|e| format!("Bad script deck payload: {e}"))
    }

    pub fn get_script_quiz(
        &self,
        lang: Option<&str>,
        group: Option<&str>,
        count: usize,
    ) -> Result<ScriptQuizResponse, String> {
        let mut params = vec![format!("count={}", count.max(1))];
        if let Some(l) = lang.map(str::trim).filter(|s| !s.is_empty()) {
            params.push(format!("lang={}", encode_query_component(l)));
        }
        if let Some(g) = group.map(str::trim).filter(|s| !s.is_empty()) {
            params.push(format!("group={}", encode_query_component(g)));
        }
        let path = format!("/api/script/quiz?{}", params.join("&"));
        let v = self.get_json(&path, 12)?;
        serde_json::from_value(v).map_err(|e| format!("Bad script quiz payload: {e}"))
    }

    pub fn submit_script_answer(
        &self,
        lang: Option<&str>,
        ch: &str,
        is_correct: bool,
    ) -> Result<Value, String> {
        let mut body = json!({
            "char": ch,
            "is_correct": is_correct,
        });
        if let Some(l) = lang.map(str::trim).filter(|s| !s.is_empty()) {
            body["lang"] = json!(l);
        }
        self.post_json("/api/script/answer", &body, 12)
    }

    // ---- Mistake Notebook & Writing / Journal Coach ----

    pub fn list_mistakes(&self, lang: Option<&str>) -> Result<MistakesResponse, String> {
        let mut path = "/api/mistakes".to_owned();
        if let Some(l) = lang.map(str::trim).filter(|s| !s.is_empty()) {
            path.push_str(&format!("?lang={}", encode_query_component(l)));
        }
        let v = self.get_json(&path, 12)?;
        serde_json::from_value(v).map_err(|e| format!("Bad mistakes payload: {e}"))
    }

    pub fn add_mistake(
        &self,
        user_said: &str,
        natural_phrasing: &str,
        explanation: &str,
        category: &str,
    ) -> Result<MistakeItem, String> {
        let body = json!({
            "user_said": user_said,
            "natural_phrasing": natural_phrasing,
            "explanation": explanation,
            "category": category,
        });
        let v = self.post_json("/api/mistakes", &body, 12)?;
        if let Some(m) = v.get("mistake") {
            serde_json::from_value(m.clone())
                .map_err(|e| format!("Bad mistake item payload: {e}"))
        } else {
            serde_json::from_value(v).map_err(|e| format!("Bad mistake item payload: {e}"))
        }
    }

    pub fn toggle_mistake(&self, mistake_id: &str) -> Result<MistakeItem, String> {
        let id = encode_query_component(mistake_id);
        let path = format!("/api/mistakes/{id}/toggle");
        let v = self.post_json(&path, &json!({}), 12)?;
        if let Some(m) = v.get("mistake") {
            serde_json::from_value(m.clone())
                .map_err(|e| format!("Bad mistake item payload: {e}"))
        } else {
            serde_json::from_value(v).map_err(|e| format!("Bad mistake item payload: {e}"))
        }
    }

    pub fn delete_mistake(&self, mistake_id: &str) -> Result<(), String> {
        let id = encode_query_component(mistake_id);
        let path = format!("/api/mistakes/{id}");
        self.delete_json(&path, 12)?;
        Ok(())
    }

    pub fn list_journal(&self, lang: Option<&str>) -> Result<JournalListResponse, String> {
        let mut path = "/api/journal".to_owned();
        if let Some(l) = lang.map(str::trim).filter(|s| !s.is_empty()) {
            path.push_str(&format!("?lang={}", encode_query_component(l)));
        }
        let v = self.get_json(&path, 12)?;
        serde_json::from_value(v).map_err(|e| format!("Bad journal list payload: {e}"))
    }

    pub fn check_journal(&self, prompt: &str, user_text: &str) -> Result<JournalEntry, String> {
        let body = json!({
            "prompt": prompt,
            "user_text": user_text,
        });
        let v = self.post_json("/api/journal/check", &body, 90)?;
        if let Some(entry) = v.get("entry") {
            serde_json::from_value(entry.clone())
                .map_err(|e| format!("Bad journal entry payload: {e}"))
        } else {
            serde_json::from_value(v).map_err(|e| format!("Bad journal entry payload: {e}"))
        }
    }

    // ---- Full Backup / Restore (.zip) ----

    pub fn export_backup_bytes(&self) -> Result<Vec<u8>, String> {
        self.get_bytes("/api/backup/export", 60)
    }

    pub fn restore_backup_bytes(&self, zip_bytes: &[u8]) -> Result<Value, String> {
        self.post_raw_bytes("/api/backup/restore", zip_bytes, "application/zip", 60)
    }
}
