//! Recording and playback through PipeWire's pw-record / pw-play (both ship on
//! Denial phones and on the desktop). Falls back to parec / mpv when needed.

use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::time::{SystemTime, UNIX_EPOCH};

use kotoba_client::api;

fn stamp() -> u128 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0)
}

fn run_dir() -> PathBuf {
    std::env::var_os("XDG_RUNTIME_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|| std::env::temp_dir())
}

pub struct Recording {
    child: Child,
    path: PathBuf,
}

impl Recording {
    pub fn start() -> Result<Self, String> {
        let dir = run_dir().join("kotoba");
        std::fs::create_dir_all(&dir).map_err(|e| format!("Can't create recording folder: {e}"))?;
        let path = dir.join(format!("rec-{}.wav", stamp()));
        let _ = std::fs::remove_file(&path);

        let child = Command::new("pw-record")
            .args(["--rate", "16000", "--channels", "1", "--format", "s16"])
            .arg(&path)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn();

        let child = match child {
            Ok(c) => c,
            Err(_) => {
                // parec writes raw PCM, not WAV; use ffmpeg to wrap it if we ever get here.
                return Err("Could not start pw-record. Install PipeWire's pw-record to use the microphone.".into());
            }
        };
        Ok(Self { child, path })
    }

    /// Stop recording, waiting for pw-record to finish the WAV header.
    pub fn stop(mut self) -> Result<Vec<u8>, String> {
        unsafe {
            libc::kill(self.child.id() as i32, libc::SIGINT);
        }
        let deadline = std::time::Instant::now() + std::time::Duration::from_millis(900);
        loop {
            match self.child.try_wait() {
                Ok(Some(_)) => break,
                Ok(None) if std::time::Instant::now() < deadline => {
                    std::thread::sleep(std::time::Duration::from_millis(20));
                }
                _ => {
                    let _ = self.child.kill();
                    let _ = self.child.wait();
                    break;
                }
            }
        }
        let bytes = std::fs::read(&self.path).map_err(|e| format!("Recording failed: {e}"))?;
        let _ = std::fs::remove_file(&self.path);
        if bytes.len() < 2048 {
            return Err("That recording was too short. Tap the mic, speak, then tap again.".into());
        }
        Ok(bytes)
    }
}

impl Drop for Recording {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
        let _ = std::fs::remove_file(&self.path);
    }
}

/// Play WAV bytes. Stops any previous playback first. Returns the player child.
pub fn play_wav(bytes: Vec<u8>, previous: Option<Child>) -> Result<Child, String> {
    if let Some(mut old) = previous {
        let _ = old.kill();
        let _ = old.wait();
    }
    let dir = run_dir().join("kotoba");
    let _ = std::fs::create_dir_all(&dir);
    let path = dir.join(format!("play-{}.wav", stamp()));
    std::fs::write(&path, bytes).map_err(|e| format!("Could not save audio: {e}"))?;

    let spawned = Command::new("pw-play")
        .arg(&path)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .or_else(|_| {
            Command::new("mpv")
                .args(["--no-video", "--really-quiet", "--no-terminal"])
                .arg(&path)
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .spawn()
        });
    match spawned {
        Ok(child) => Ok(child),
        Err(e) => Err(format!("No audio player found (pw-play or mpv): {e}")),
    }
}

pub fn play_b64(b64: &str, previous: Option<Child>) -> Result<Child, String> {
    let bytes = api::decode_b64(b64).ok_or_else(|| "Teacher audio was not valid base64.".to_owned())?;
    play_wav(bytes, previous)
}
