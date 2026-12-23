//! Tiny blocking HTTP helpers. All calls run on GPUI's background executor.

use std::time::Duration;

use base64::Engine as _;
use serde_json::Value;

fn agent(secs: u64) -> ureq::Agent {
    ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_secs(4))
        .timeout_read(Duration::from_secs(secs))
        .timeout_write(Duration::from_secs(10))
        .build()
}

fn describe(err: ureq::Error) -> String {
    match err {
        ureq::Error::Status(code, resp) => {
            let body = resp.into_string().unwrap_or_default();
            let detail = serde_json::from_str::<Value>(&body)
                .ok()
                .and_then(|v| v.get("detail").and_then(|d| d.as_str()).map(str::to_owned))
                .unwrap_or_else(|| body.chars().take(160).collect());
            if code == 503 {
                "Kotoba's brain isn't reachable yet. Check the server in Settings.".to_owned()
            } else {
                format!("Server error {code}: {detail}")
            }
        }
        ureq::Error::Transport(t) => format!("Can't reach the Kotoba server: {t}"),
    }
}

pub fn post_json(url: &str, body: &Value, timeout_secs: u64) -> Result<Value, String> {
    match agent(timeout_secs)
        .post(url)
        .set("Content-Type", "application/json")
        .send_json(body.clone())
    {
        Ok(resp) => resp
            .into_json::<Value>()
            .map_err(|e| format!("Bad response from server: {e}")),
        Err(e) => Err(describe(e)),
    }
}

pub fn get_json(url: &str, timeout_secs: u64) -> Result<Value, String> {
    match agent(timeout_secs).get(url).call() {
        Ok(resp) => resp
            .into_json::<Value>()
            .map_err(|e| format!("Bad response from server: {e}")),
        Err(e) => Err(describe(e)),
    }
}

pub fn post_bytes(url: &str, body: &Value, timeout_secs: u64) -> Result<Vec<u8>, String> {
    match agent(timeout_secs)
        .post(url)
        .set("Content-Type", "application/json")
        .send_json(body.clone())
    {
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
