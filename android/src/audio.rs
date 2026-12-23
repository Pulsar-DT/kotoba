//! Pure-Rust audio capture via `cpal` (Oboe on Android, ALSA/Pulse on Linux)
//! producing 16 kHz 16-bit mono WAV bytes in memory, plus WAV data-URL helpers
//! for WebView `<audio>` playback.

use std::sync::{Arc, Mutex, mpsc};
use std::thread;

use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use cpal::{SampleFormat, Stream, StreamConfig};
use kotoba_client::api::encode_b64;

const TARGET_SAMPLE_RATE: u32 = 16_000;

enum RecorderCmd {
    Start(mpsc::Sender<Result<(), String>>),
    Stop(mpsc::Sender<Result<Vec<u8>, String>>),
}

/// Thread-safe handle to a background `cpal` audio recorder.
///
/// Keeping `cpal::Stream` confined to a dedicated thread makes `AudioRecorder`
/// `Send + Sync + Clone` across all targets (Android/Oboe and Linux desktop).
#[derive(Clone)]
pub struct AudioRecorder {
    tx: Arc<Mutex<mpsc::Sender<RecorderCmd>>>,
}

impl Default for AudioRecorder {
    fn default() -> Self {
        Self::new()
    }
}

impl AudioRecorder {
    pub fn new() -> Self {
        let (tx, rx) = mpsc::channel::<RecorderCmd>();
        thread::spawn(move || recorder_loop(rx));
        Self {
            tx: Arc::new(Mutex::new(tx)),
        }
    }

    pub fn start(&self) -> Result<(), String> {
        let (reply_tx, reply_rx) = mpsc::channel();
        self.tx
            .lock()
            .map_err(|_| "Recorder lock poisoned".to_owned())?
            .send(RecorderCmd::Start(reply_tx))
            .map_err(|_| "Audio recorder thread stopped".to_owned())?;
        reply_rx
            .recv()
            .map_err(|_| "No response from audio recorder".to_owned())?
    }

    pub fn stop(&self) -> Result<Vec<u8>, String> {
        let (reply_tx, reply_rx) = mpsc::channel();
        self.tx
            .lock()
            .map_err(|_| "Recorder lock poisoned".to_owned())?
            .send(RecorderCmd::Stop(reply_tx))
            .map_err(|_| "Audio recorder thread stopped".to_owned())?;
        reply_rx
            .recv()
            .map_err(|_| "No response from audio recorder".to_owned())?
    }
}

struct ActiveCapture {
    _stream: Stream,
    samples: Arc<Mutex<Vec<f32>>>,
    source_rate: u32,
}

fn recorder_loop(rx: mpsc::Receiver<RecorderCmd>) {
    let mut active: Option<ActiveCapture> = None;

    while let Ok(cmd) = rx.recv() {
        match cmd {
            RecorderCmd::Start(reply) => {
                // Drop any previous capture cleanly.
                active = None;
                match start_capture() {
                    Ok(cap) => {
                        active = Some(cap);
                        let _ = reply.send(Ok(()));
                    }
                    Err(e) => {
                        let _ = reply.send(Err(e));
                    }
                }
            }
            RecorderCmd::Stop(reply) => {
                let Some(cap) = active.take() else {
                    let _ = reply.send(Err("Recorder is not active.".to_owned()));
                    continue;
                };
                // Drop stream before draining buffer so callback stops writing.
                let ActiveCapture {
                    _stream,
                    samples,
                    source_rate,
                } = cap;
                drop(_stream);

                let mono = samples.lock().map(|g| g.clone()).unwrap_or_default();
                if mono.is_empty() {
                    let _ = reply.send(Err("No audio captured — check microphone permission.".to_owned()));
                    continue;
                }
                let resampled = resample_linear(&mono, source_rate, TARGET_SAMPLE_RATE);
                let wav = encode_wav_16khz_mono(&resampled);
                let _ = reply.send(Ok(wav));
            }
        }
    }
}

fn start_capture() -> Result<ActiveCapture, String> {
    let host = cpal::default_host();
    let device = host
        .default_input_device()
        .ok_or_else(|| "No microphone input device found.".to_owned())?;
    let supported = device
        .default_input_config()
        .map_err(|e| format!("Could not query microphone config: {e}"))?;

    let sample_format = supported.sample_format();
    let config: StreamConfig = supported.into();
    let channels = config.channels.max(1) as usize;
    let source_rate = config.sample_rate.0.max(8_000);
    let samples: Arc<Mutex<Vec<f32>>> = Arc::new(Mutex::new(Vec::with_capacity(source_rate as usize * 5)));
    let buf_clone = samples.clone();

    let err_fn = |err| {
        eprintln!("cpal input stream error: {err}");
    };

    let stream = match sample_format {
        SampleFormat::F32 => device
            .build_input_stream(
                &config,
                move |data: &[f32], _| {
                    if let Ok(mut guard) = buf_clone.lock() {
                        push_downmixed_f32(&mut guard, data, channels);
                    }
                },
                err_fn,
                None,
            )
            .map_err(|e| format!("Failed to open F32 mic stream: {e}"))?,
        SampleFormat::I16 => device
            .build_input_stream(
                &config,
                move |data: &[i16], _| {
                    if let Ok(mut guard) = buf_clone.lock() {
                        for frame in data.chunks(channels) {
                            let sum: f32 = frame.iter().map(|&s| s as f32 / 32768.0).sum();
                            guard.push(sum / frame.len().max(1) as f32);
                        }
                    }
                },
                err_fn,
                None,
            )
            .map_err(|e| format!("Failed to open I16 mic stream: {e}"))?,
        SampleFormat::U16 => device
            .build_input_stream(
                &config,
                move |data: &[u16], _| {
                    if let Ok(mut guard) = buf_clone.lock() {
                        for frame in data.chunks(channels) {
                            let sum: f32 = frame
                                .iter()
                                .map(|&s| (s as f32 - 32768.0) / 32768.0)
                                .sum();
                            guard.push(sum / frame.len().max(1) as f32);
                        }
                    }
                },
                err_fn,
                None,
            )
            .map_err(|e| format!("Failed to open U16 mic stream: {e}"))?,
        other => return Err(format!("Unsupported microphone sample format: {other:?}")),
    };

    stream
        .play()
        .map_err(|e| format!("Failed to start microphone stream: {e}"))?;

    Ok(ActiveCapture {
        _stream: stream,
        samples,
        source_rate,
    })
}

fn push_downmixed_f32(dst: &mut Vec<f32>, data: &[f32], channels: usize) {
    if channels <= 1 {
        dst.extend_from_slice(data);
        return;
    }
    for frame in data.chunks(channels) {
        let sum: f32 = frame.iter().copied().sum();
        dst.push(sum / frame.len().max(1) as f32);
    }
}

fn resample_linear(input: &[f32], src_rate: u32, dst_rate: u32) -> Vec<f32> {
    if src_rate == dst_rate || input.len() < 2 {
        return input.to_vec();
    }
    let ratio = src_rate as f64 / dst_rate as f64;
    let out_len = ((input.len() as f64) / ratio).round().max(1.0) as usize;
    let mut out = Vec::with_capacity(out_len);
    for i in 0..out_len {
        let pos = i as f64 * ratio;
        let idx = pos.floor() as usize;
        let frac = (pos - idx as f64) as f32;
        let s0 = input[idx.min(input.len() - 1)];
        let s1 = input[(idx + 1).min(input.len() - 1)];
        out.push(s0 + (s1 - s0) * frac);
    }
    out
}

fn encode_wav_16khz_mono(samples: &[f32]) -> Vec<u8> {
    let num_channels: u16 = 1;
    let bits_per_sample: u16 = 16;
    let byte_rate: u32 = TARGET_SAMPLE_RATE * num_channels as u32 * (bits_per_sample as u32 / 8);
    let block_align: u16 = num_channels * (bits_per_sample / 8);
    let data_bytes: u32 = (samples.len() * 2) as u32;
    let riff_chunk_size: u32 = 36 + data_bytes;

    let mut out = Vec::with_capacity(44 + data_bytes as usize);
    out.extend_from_slice(b"RIFF");
    out.extend_from_slice(&riff_chunk_size.to_le_bytes());
    out.extend_from_slice(b"WAVE");
    out.extend_from_slice(b"fmt ");
    out.extend_from_slice(&16u32.to_le_bytes());
    out.extend_from_slice(&1u16.to_le_bytes()); // PCM
    out.extend_from_slice(&num_channels.to_le_bytes());
    out.extend_from_slice(&TARGET_SAMPLE_RATE.to_le_bytes());
    out.extend_from_slice(&byte_rate.to_le_bytes());
    out.extend_from_slice(&block_align.to_le_bytes());
    out.extend_from_slice(&bits_per_sample.to_le_bytes());
    out.extend_from_slice(b"data");
    out.extend_from_slice(&data_bytes.to_le_bytes());

    for &s in samples {
        let clamped = s.clamp(-1.0, 1.0);
        let pcm = (clamped * 32767.0) as i16;
        out.extend_from_slice(&pcm.to_le_bytes());
    }
    out
}

/// Convert base64-encoded WAV audio into a `data:audio/wav;base64,...` URL
/// suitable for `<audio src="...">` playback in WebView.
pub fn wav_data_url(b64: &str) -> String {
    format!("data:audio/wav;base64,{}", b64.trim())
}

/// Convert raw WAV bytes into a `data:audio/wav;base64,...` URL.
pub fn wav_bytes_to_data_url(bytes: &[u8]) -> String {
    wav_data_url(&encode_b64(bytes))
}
