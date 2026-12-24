"""Japanese pronunciation assessment for Kotoba.

Signals:
1. Whisper transcript (passed in as `heard`) compared with the expected kana
   reading. Whisper is strong at catching dropped mora and wrong words, but it
   sometimes normalizes an error into the intended kanji, so it is not the only
   signal.
2. Acoustic checks derived from a hiragana wav2vec2 CTC model's forced alignment:
   - mora centers and rhythm (speech rate, uneven mora timing);
   - closure length of every small っ (sokuon) measured from the energy dip
     between the neighbouring mora;
   - duration across long-vowel slots.
3. The CTC model's own kana posterior, used for a "clarity" component and for
   per-mora scores shown in the UI.

Every issue names a concrete mora and only uses evidence actually measured.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

import numpy as np
import pykakasi
import torch
from transformers import AutoTokenizer, Wav2Vec2FeatureExtractor, Wav2Vec2ForCTC

SMALL_KANA = set("ゃゅょぁぃぅぇぉゎ")
ROMAJI = {
    "あ": "a", "い": "i", "う": "u", "え": "e", "お": "o",
    "か": "ka", "き": "ki", "く": "ku", "け": "ke", "こ": "ko",
    "さ": "sa", "し": "shi", "す": "su", "せ": "se", "そ": "so",
    "た": "ta", "ち": "chi", "つ": "tsu", "て": "te", "と": "to",
    "な": "na", "に": "ni", "ぬ": "nu", "ね": "ne", "の": "no",
    "は": "ha", "ひ": "hi", "ふ": "fu", "へ": "he", "ほ": "ho",
    "ま": "ma", "み": "mi", "む": "mu", "め": "me", "も": "mo",
    "や": "ya", "ゆ": "yu", "よ": "yo",
    "ら": "ra", "り": "ri", "る": "ru", "れ": "re", "ろ": "ro",
    "わ": "wa", "を": "o", "ん": "n",
    "が": "ga", "ぎ": "gi", "ぐ": "gu", "げ": "ge", "ご": "go",
    "ざ": "za", "じ": "ji", "ず": "zu", "ぜ": "ze", "ぞ": "zo",
    "だ": "da", "ぢ": "ji", "づ": "zu", "で": "de", "ど": "do",
    "ば": "ba", "び": "bi", "ぶ": "bu", "べ": "be", "ぼ": "bo",
    "ぱ": "pa", "ぴ": "pi", "ぷ": "pu", "ぺ": "pe", "ぽ": "po",
    "ぁ": "a", "ぃ": "i", "ぅ": "u", "ぇ": "e", "ぉ": "o",
    "ゃ": "ya", "ゅ": "yu", "ょ": "yo", "ゎ": "wa", "ゔ": "vu",
    "ー": "ー", "っ": "q",
}
PUNCT_RE = re.compile(r"[\s、。，．！？!?.,・「」『』（）()\[\]【】…—–\-~〜:;：；\"'“”‘’]")


def to_hiragana(text: str) -> str:
    out = []
    for ch in text:
        code = ord(ch)
        if 0x30A1 <= code <= 0x30F6:
            out.append(chr(code - 0x60))
        elif ch == "ヴ":
            out.append("ゔ")
        else:
            out.append(ch)
    return "".join(out)


def romaji_for(mora: str) -> str:
    if mora in ("っ", "ー"):
        return mora
    if len(mora) == 1:
        return ROMAJI.get(mora, mora)
    base, small = mora[0], mora[1]
    r = ROMAJI.get(base, base)
    if r.endswith("i"):
        r = r[:-1]
    sy = {"ゃ": "a", "ゅ": "u", "ょ": "o"}.get(small, ROMAJI.get(small, ""))
    return r + ("y" + sy if sy else "")


@dataclass
class Group:
    kana: str
    tokens: list[int] = field(default_factory=list)
    is_long: bool = False
    is_sokuon: bool = False
    is_hatsuon: bool = False
    center: float = 0.0
    span: tuple[int, int] = (0, 0)
    peak: float = 0.0
    score: float = 0.0
    issues: list[dict] = field(default_factory=list)


def _mora_vowel(mora: str) -> str:
    if mora.endswith("ゃ"):
        return "a"
    if mora.endswith("ゅ"):
        return "u"
    if mora.endswith("ょ"):
        return "o"
    for ch in reversed(romaji_for(mora)):
        if ch in "aiueo":
            return ch
    return ""


def split_moras(kana: str) -> list[dict]:
    groups: list[dict] = []
    for ch in kana:
        if ch in SMALL_KANA and groups and groups[-1]["kana"] not in ("っ", "ん", "ー"):
            groups[-1]["kana"] += ch
            continue
        prev_mora = groups[-1]["kana"] if groups else ""
        prev_vowel = _mora_vowel(prev_mora) if prev_mora and prev_mora not in ("っ", "ん", "ー") else ""
        is_long = False
        if ch == "ー":
            is_long = True
        elif ch == "あ" and prev_vowel == "a":
            is_long = True
        elif ch == "い" and prev_vowel == "e":
            is_long = True
        elif ch == "う" and prev_vowel == "o":
            is_long = True
        elif ch == "え" and prev_vowel == "e":
            is_long = True
        elif ch == "お" and prev_vowel == "o":
            is_long = True
        groups.append({"kana": ch, "is_long": is_long, "is_sokuon": ch == "っ", "is_hatsuon": ch == "ん"})
    return groups


def align(a: list[str], b: list[str]):
    """Levenshtein alignment; returns ops (eq|sub|del|ins, a_item, b_item)."""
    n, m = len(a), len(b)
    dp = np.zeros((n + 1, m + 1), dtype=np.int32)
    dp[:, 0] = np.arange(n + 1)
    dp[0, :] = np.arange(m + 1)
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            dp[i, j] = min(dp[i - 1, j] + 1, dp[i, j - 1] + 1, dp[i - 1, j - 1] + (0 if a[i - 1] == b[j - 1] else 1))
    ops = []
    i, j = n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0 and dp[i, j] == dp[i - 1, j - 1] + (0 if a[i - 1] == b[j - 1] else 1):
            ops.append(("eq" if a[i - 1] == b[j - 1] else "sub", a[i - 1], b[j - 1]))
            i -= 1
            j -= 1
        elif i > 0 and dp[i, j] == dp[i - 1, j] + 1:
            ops.append(("del", a[i - 1], None))
            i -= 1
        else:
            ops.append(("ins", None, b[j - 1]))
            j -= 1
    return ops[::-1]


def heard_map_for(ops, target_len: int) -> dict[int, str | None]:
    out: dict[int, str | None] = {}
    ti = 0
    for op, a_ch, b_ch in ops:
        if op == "eq":
            out[ti] = a_ch
            ti += 1
        elif op == "sub":
            out[ti] = b_ch
            ti += 1
        elif op == "del":
            out[ti] = None
            ti += 1
    return out


def classify(target: str, heard: str | None, is_long_slot: bool, is_sokuon_slot: bool) -> tuple[str, str, str]:
    if heard is None:
        if is_sokuon_slot:
            return "sokuon", "high", "The small っ disappeared. Hold the stop for one full mora before the next consonant."
        if is_long_slot or target == "ー":
            return "long_vowel", "high", "That long vowel was dropped. Hold it for a second mora."
        if target == "ん":
            return "n_sound", "high", "The ん was swallowed. Hum it through the nose for one full mora."
        if target in "らりるれろ":
            return "r_sound", "high", f"The mora {target} was not heard. Tap the tongue once lightly behind the upper teeth."
        return "dropped_mora", "high", f"The mora {target} was dropped or swallowed. Say it clearly."
    if target in "らりるれろ" and heard not in "らりるれろ":
        return ("r_sound", "high",
                f"{target} was heard as {heard}. For ら行, tap the tongue once lightly on the ridge behind your upper teeth, like a soft English 'd', not a hard r or l.")
    if target == "つ" and heard != "つ":
        return "tsu", "high", "つ was not heard clearly. Put the tongue tip on the ridge for a short t, then release into a short u."
    if target == "ふ" and heard != "ふ":
        return "fu", "high", "ふ needs a soft blow through both lips, like blowing out a candle, not an English f or h."
    if target == "ん":
        return "n_sound", "high", "ん was not held clearly. Hum it through the nose for one full mora."
    if is_sokuon_slot:
        return "sokuon", "high", "The small っ was not clear. Hold the stop for a full mora before the next sound."
    if is_long_slot or target == "ー":
        return "long_vowel", "high", f"The long vowel {target} was heard as {heard} or shortened. Hold it for two mora."
    if len(target) > 0 and target[0] in SMALL_KANA:
        return "yoon", "medium", f"The small {target} was not clear; this combination is one mora."
    return "substitution", "medium", f"Target {target} was heard as {heard}. Slow down and shape that sound clearly."


class PronunciationAnalyzer:
    def __init__(self, model_dir: str, device: str | None = None, prefer_gpu: bool = True):
        self.device = device or ("cuda" if (prefer_gpu and torch.cuda.is_available()) else "cpu")
        self.tokenizer = AutoTokenizer.from_pretrained(model_dir)
        self.feature_extractor = Wav2Vec2FeatureExtractor.from_pretrained(model_dir)
        self.model = Wav2Vec2ForCTC.from_pretrained(model_dir).to(self.device).eval()
        self.kks = pykakasi.kakasi()
        self.blank_id = self.tokenizer.pad_token_id
        self.unk_id = self.tokenizer.unk_token_id
        self.vocab = self.tokenizer.get_vocab()

    def kana_reading(self, text: str) -> str:
        if not text:
            return ""
        kana = to_hiragana("".join(p["hira"] for p in self.kks.convert(text)))
        kana = unicodedata.normalize("NFKC", kana)
        kana = PUNCT_RE.sub("", kana)
        return "".join(ch for ch in kana if ch in self.vocab)

    def _infer(self, audio16: np.ndarray) -> np.ndarray:
        inputs = self.feature_extractor(audio16, sampling_rate=16000, return_tensors="pt")
        with torch.inference_mode():
            logits = self.model(inputs.input_values.to(self.device)).logits
        return torch.log_softmax(logits.float(), dim=-1)[0].cpu().numpy()

    def _greedy(self, logp: np.ndarray) -> list[str]:
        ids = logp.argmax(-1)
        out: list[str] = []
        prev = None
        for i in ids.tolist():
            if i != prev and i != self.blank_id and i != self.unk_id:
                tok = self.tokenizer.convert_ids_to_tokens(i)
                if tok and tok not in ("|", "[PAD]", "[UNK]", "<unk>", "<pad>"):
                    out.append(tok)
            prev = i
        return out

    def _forced_align(self, logp: np.ndarray, token_ids: list[int]):
        T = logp.shape[0]
        L = len(token_ids)
        blank = self.blank_id
        ext = [blank]
        for tid in token_ids:
            ext.extend([tid, blank])
        ext = ext[: 2 * L + 1]
        for i in range(1, len(ext), 2):
            if ext[i] == blank:
                ext[i] = token_ids[(i - 1) // 2]
        S = len(ext)
        NEG = -1e30
        dp = np.full((T, S), NEG, dtype=np.float64)
        bp = np.zeros((T, S), dtype=np.int32)
        dp[0, 0] = logp[0, blank]
        if S > 1:
            dp[0, 1] = logp[0, ext[1]]
        ext_arr = np.asarray(ext, dtype=np.int64)
        states = np.arange(S, dtype=np.int32)
        for t in range(1, T):
            prev = dp[t - 1]
            best = prev.copy()
            arg = states.copy()
            cand = np.full(S, NEG)
            cand[1:] = prev[:-1]
            take = cand > best
            best[take] = cand[take]
            arg[take] = states[take] - 1
            if S > 2:
                cand2 = np.full(S, NEG)
                same = np.zeros(S, dtype=bool)
                same[2:] = (ext_arr[2:] != blank) & (ext_arr[2:] == ext_arr[:-2])
                cand2[2:] = np.where(same[2:], NEG, prev[:-2])
                take2 = cand2 > best
                best[take2] = cand2[take2]
                arg[take2] = states[take2] - 2
            dp[t] = best + logp[t, ext_arr]
            bp[t] = arg
        state = S - 1
        if S >= 2 and dp[T - 1, S - 2] > dp[T - 1, S - 1]:
            state = S - 2
        path = np.zeros(T, dtype=np.int32)
        path[T - 1] = state
        for t in range(T - 1, 0, -1):
            path[t - 1] = bp[t, path[t]]
        spans = [[T, -1] for _ in range(L)]
        for t, s in enumerate(path.tolist()):
            if s % 2 == 1:
                i = s // 2
                if i < L:
                    spans[i][0] = min(spans[i][0], t)
                    spans[i][1] = max(spans[i][1], t)
        peaks = []
        for i, tid in enumerate(token_ids):
            a, b = spans[i]
            if b < a:
                at = 0 if i == 0 else min(T - 1, spans[i - 1][1] + 1)
                spans[i] = [at, at]
                peaks.append(0.0)
            else:
                peaks.append(float(np.exp(logp[a : b + 1, tid]).max()))
        return spans, peaks

    @staticmethod
    def _frame_rms(audio: np.ndarray, win: int = 320, hop: int = 160) -> np.ndarray:
        if len(audio) < win:
            return np.zeros(1)
        n = 1 + (len(audio) - win) // hop
        idx = np.arange(win)[None, :] + hop * np.arange(n)[:, None]
        frames = audio[idx]
        return np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)

    @staticmethod
    def _pauses(rms: np.ndarray, voiced: np.ndarray | None = None, min_frames: int = 26):
        v = voiced if voiced is not None else np.zeros(len(rms), dtype=bool)
        idx = np.where(v)[0]
        if len(idx) == 0:
            return 0, 0
        a, b = int(idx[0]), int(idx[-1])
        pauses, run = [], 0
        for i in range(a, b + 1):
            if not v[i]:
                run += 1
            else:
                if run >= min_frames:
                    pauses.append(run * 10)
                run = 0
        return len(pauses), max(pauses) if pauses else 0

    @staticmethod
    def extract_pitch(audio16: np.ndarray, sample_rate: int = 16000, points: int = 48) -> dict:
        from server.prosody import extract_pitch_contour_from_samples

        return extract_pitch_contour_from_samples(audio16, sample_rate=sample_rate, points=points)

    def analyze(self, audio16: np.ndarray, target_text: str | None, heard: str, asr_confidence: float | None = None,
                free_mode: bool = False, include_pitch: bool = False) -> dict:
        audio16 = np.asarray(audio16, dtype=np.float32)
        pitch_contour = self.extract_pitch(audio16, sample_rate=16000) if include_pitch else None
        duration = len(audio16) / 16000.0
        logp = self._infer(audio16)
        T = logp.shape[0]
        frame_sec = duration / max(T, 1)
        greedy = self._greedy(logp)
        greedy_s = "".join(greedy)
        target_kana = self.kana_reading(target_text) if target_text else ""
        asr_kana = self.kana_reading(heard)
        kana = target_kana if target_kana else asr_kana
        if not kana:
            res = {
                "score": None, "target": target_text, "kana": "", "heard": heard, "mora": [],
                "issues": [{"type": "no_speech", "severity": "high", "kana": "", "romaji": "",
                            "hint": "No Japanese speech was detected. Try again a little closer to the microphone.", "start_ms": 0}],
                "fluency": {"duration_ms": int(duration * 1000), "speech_ms": 0, "mora_per_second": 0.0,
                            "pause_count": 0, "longest_pause_ms": 0, "base_mora_ms": 0},
                "asr_confidence": asr_confidence, "greedy_kana": greedy_s, "mode": "free" if free_mode else "target",
            }
            if include_pitch:
                res["pitch_contour"] = pitch_contour
            return res

        token_ids = [self.vocab[ch] for ch in kana]
        spans, peaks = self._forced_align(logp, token_ids)
        raw_groups = split_moras(kana)
        groups: list[Group] = []
        ti = 0
        for g in raw_groups:
            n = len(g["kana"])
            groups.append(Group(kana=g["kana"], tokens=list(range(ti, ti + n)), is_long=g["is_long"],
                                is_sokuon=g["is_sokuon"], is_hatsuon=g["is_hatsuon"]))
            ti += n
        assert ti == len(token_ids)

        for grp in groups:
            a = min(spans[i][0] for i in grp.tokens)
            b = max(spans[i][1] for i in grp.tokens)
            frames = np.arange(a, b + 1)
            w = np.zeros(len(frames), dtype=np.float64)
            for i in grp.tokens:
                w += np.exp(logp[a : b + 1, token_ids[i]])
            center = float((frames * w).sum() / w.sum()) if w.sum() > 1e-9 else (a + b) / 2.0
            grp.center = center * frame_sec
            grp.span = (a, b)
            grp.peak = max(peaks[i] for i in grp.tokens)
            grp.score = round(100.0 * (max(grp.peak, 1e-6) ** 0.38), 1)

        centers = [g.center for g in groups]
        # token -> group and slot flags
        token_group: list[int] = []
        is_long_slot: list[bool] = []
        is_sokuon_slot: list[bool] = []
        for gi, grp in enumerate(groups):
            for _ in grp.tokens:
                token_group.append(gi)
                is_long_slot.append(grp.is_long)
                is_sokuon_slot.append(grp.is_sokuon)

        normal_durs = []
        for j in range(len(groups) - 1):
            if not (groups[j].is_long or groups[j].is_sokuon):
                normal_durs.append((centers[j + 1] - centers[j]) * 1000.0)
        base_ms = float(np.median(normal_durs)) if normal_durs else 130.0
        if normal_durs:
            kept = [x for x in normal_durs if 0.5 * base_ms <= x <= 2.2 * base_ms]
            if len(kept) >= 2:
                base_ms = float(np.median(kept))
        base_ms = float(max(70.0, min(300.0, base_ms)))

        rms = self._frame_rms(audio16)  # 10 ms hop, 320-sample window
        rms_med = float(np.percentile(rms, 90)) if len(rms) else 0.0
        voiced_thr = max(0.006, 0.06 * rms_med)
        voiced = rms > voiced_thr
        pause_count, longest_pause_ms = self._pauses(rms, voiced)
        vidx = np.where(voiced)[0]
        speech_ms = int((int(vidx[-1]) - int(vidx[0]) + 1) * 10) if len(vidx) else 0
        rate = len(groups) / max(speech_ms / 1000.0, 0.2)

        issues: list[dict] = []

        def add_issue(grp: Group | None, typ: str, sev: str, hint: str, **extra):
            if grp is not None and any(x["type"] == typ for x in grp.issues):
                return
            item = {"type": typ, "severity": sev,
                    "kana": grp.kana if grp else "", "romaji": romaji_for(grp.kana) if grp else "",
                    "hint": hint, "start_ms": int(grp.center * 1000) if grp else 0, **extra}
            if grp is not None:
                grp.issues.append(item)
            issues.append(item)

        def acoustic_closure(prev_c: float, next_c: float, sokuon_c: float) -> tuple[float, float]:
            """Longest low-energy closure (ms) and min RMS ratio around a small っ."""
            a = max(0, int((prev_c + 0.12 * base_ms / 1000.0) / 0.010))
            b = min(len(rms) - 1, int((next_c - 0.02) / 0.010))
            if b - a < 4:
                return 0.0, 1.0
            seg = rms[a : b + 1]
            peak = float(np.percentile(seg, 90)) + 1e-6
            low_thr = max(voiced_thr, 0.22 * peak)
            low = seg < low_thr
            best = run = 0
            for x in low:
                run = run + 1 if x else 0
                best = max(best, run)
            ratio = float(seg.min()) / peak
            return best * 10.0, ratio

        asr_ops = align(list(kana), list(asr_kana)) if asr_kana else []
        asr_map = heard_map_for(asr_ops, len(kana))
        asr_ins = sum(1 for op, _, _ in asr_ops if op == "ins")
        asr_known = bool(asr_kana)

        if free_mode:
            # Self-consistency: the CTC kana should agree with the words Whisper heard.
            g_ops = align(list(kana), greedy)
            g_map = heard_map_for(g_ops, len(kana))
            mismatches = 0
            actionable = 0
            for i, ch in enumerate(kana):
                h = g_map.get(i, ch)
                if h == ch or (ch == "は" and h == "わ") or (ch == "へ" and h == "え") or (ch == "を" and h == "お"):
                    continue
                mismatches += 1
                if mismatches <= 3:
                    gi = token_group[i]
                    grp = groups[gi]
                    typ, sev, hint = classify(ch, h, is_long_slot[i], is_sokuon_slot[i])
                    if typ == "dropped_mora" and is_long_slot[i]:
                        typ = "long_vowel"
                    # Free mode is conservative: only surface clear, specific sound mismatches.
                    # CTC blind spots on long vowels / small っ are handled by the dedicated
                    # acoustic checks in Speak mode and do not lower the conversational score.
                    if h is not None and typ in ("r_sound", "tsu", "fu", "substitution", "yoon"):
                        add_issue(grp, typ, "medium", hint, observed=h)
                        actionable += 1
            if mismatches == 0 and asr_confidence is not None and asr_confidence < 0.45:
                add_issue(None, "quiet_or_unclear", "low",
                          "The words were recognized, but the audio was quiet or unclear. Move closer to the microphone and speak a little louder.")
            vals = [g.score for g in groups]
            mean_score = float(np.mean(vals)) if vals else 0.0
            score = int(round(max(0.0, min(100.0, 100.0 - 0.18 * max(0.0, 100.0 - mean_score) - 22.0 * actionable))))
            if rate > 10.5:
                add_issue(None, "pace_fast", "low",
                          f"You spoke at about {rate:.1f} mora per second. Slow down slightly so long vowels and small っ have room.")
            mora_out = []
            est_ms = 1000.0 * len(groups) / max(rate, 0.1) / max(len(groups), 1)
            for grp in groups:
                mora_out.append({
                    "kana": grp.kana, "romaji": romaji_for(grp.kana), "score": None,
                    "kana_score": int(round(grp.score)), "center_ms": int(grp.center * 1000),
                    "start_ms": int(max(0, grp.center * 1000 - est_ms / 2)),
                    "end_ms": int(grp.center * 1000 + est_ms / 2),
                    "flags": [k for k in ("long", "sokuon", "hatsuon") if getattr(grp, "is_" + k)],
                })
            return self._result(score, target_text, kana, heard, mora_out, issues, duration, speech_ms, rate,
                                pause_count, longest_pause_ms, int(base_ms), asr_confidence, greedy_s, "free",
                                pitch_contour=pitch_contour)

        # ---------------- target mode: transcript evidence -----------------
        edit_bad = 0
        if asr_known:
            for i, ch in enumerate(kana):
                h = asr_map.get(i, ch)
                ok = h == ch or (ch == "は" and h == "わ") or (ch == "へ" and h == "え") or (ch == "を" and h == "お")
                if ok:
                    continue
                gi = token_group[i]
                grp = groups[gi]
                typ, sev, hint = classify(ch, h, is_long_slot[i], is_sokuon_slot[i])
                if typ == "dropped_mora" and is_long_slot[i]:
                    typ = "long_vowel"
                add_issue(grp, typ, sev, hint, observed=h if h is not None else "dropped")
                edit_bad += 1
                if h is None or typ in ("long_vowel", "sokuon", "dropped_mora"):
                    grp.score = min(grp.score, 35.0)
            # ASR-only mismatches (deletions etc.) count through asr_map; insertions:
            if asr_ins and asr_ins <= max(2, len(kana) // 3):
                add_issue(None, "extra_sound", "medium",
                          "A few extra sounds were heard between the target mora. Keep the rhythm steady and avoid adding vowels.")
        else:
            # No transcript supplied (unit tests / offline): fall back to the CTC greedy sequence.
            g_ops = align(list(kana), greedy)
            g_map = heard_map_for(g_ops, len(kana))
            for i, ch in enumerate(kana):
                h = g_map.get(i, ch)
                if h == ch:
                    continue
                gi = token_group[i]
                grp = groups[gi]
                typ, sev, hint = classify(ch, h, is_long_slot[i], is_sokuon_slot[i])
                if typ == "dropped_mora" and is_long_slot[i]:
                    typ = "long_vowel"
                add_issue(grp, typ, sev, hint, observed=h if h is not None else "dropped")
                edit_bad += 1
                grp.score = min(grp.score, 35.0)

        # ---------------- target mode: acoustic checks ---------------------
        acoustic_bad = 0
        for gi, grp in enumerate(groups):
            if grp.is_sokuon and 0 < gi < len(groups) - 1:
                closure_ms, min_ratio = acoustic_closure(centers[gi - 1], centers[gi + 1], centers[gi])
                if not any(x["type"] == "sokuon" for x in grp.issues):
                    # Clear っ normally show a closure of roughly 0.9-1.5 base mora.
                    # Below 0.82 base mora the stop is noticeably clipped, even if a
                    # language-model-heavy recognizer guessed the intended word.
                    if closure_ms < 0.82 * base_ms or min_ratio > 0.30:
                        acoustic_bad += 1
                        sev = "high" if closure_ms < 0.45 * base_ms else "medium"
                        add_issue(grp, "sokuon", sev,
                                  f"The small っ had only about {int(closure_ms)} ms of closure; hold the stop for one full mora (about {int(base_ms)} ms).",
                                  observed_ms=int(closure_ms), expected_ms=int(base_ms))
                    else:
                        # acoustic closure confirms っ even when the CTC model missed it
                        grp.score = max(grp.score, 85.0)
            if grp.is_long and not any(x["type"] == "long_vowel" for x in grp.issues):
                if 0 < gi < len(groups) - 1:
                    window_ms = (centers[gi + 1] - centers[gi - 1]) * 1000.0
                else:
                    window_ms = 2.0 * base_ms
                if window_ms < 0.82 * 2.0 * base_ms:
                    acoustic_bad += 1
                    add_issue(grp, "long_vowel", "medium",
                              f"The long vowel {grp.kana} took about {int(window_ms)} ms across; give it two full mora (about {int(base_ms * 1.9)} ms).",
                              observed_ms=int(window_ms), expected_ms=int(base_ms * 1.9))
                else:
                    grp.score = max(grp.score, 85.0)

        # mora timing consistency
        if len(normal_durs) >= 4:
            cv = float(np.std(normal_durs) / max(np.mean(normal_durs), 1e-6))
            if cv > 0.48:
                acoustic_bad += 1
                add_issue(None, "mora_timing", "medium",
                          f"Your mora rhythm was uneven (variation {cv:.2f}). Keep each mora about the same length, around {int(base_ms)} ms.",
                          observed=round(cv, 2))
        if len(groups) >= 5:
            if rate < 3.0:
                add_issue(None, "pace_slow", "low",
                          f"Your speaking rate was about {rate:.1f} mora per second. Aim for 5-8 once the sounds feel comfortable.")
            elif rate > 11.0:
                add_issue(None, "pace_fast", "low",
                          f"You spoke at about {rate:.1f} mora per second. Ease off slightly so っ and long vowels have room.")

        # tts target clarity: per-mora posterior (only mildly affects the score)
        vals = [g.score for g in groups]
        clarity = 0.6 * float(np.mean(vals)) + 0.4 * float(np.min(vals)) if vals else 0.0
        transcript_pen = min(60.0, 22.0 * edit_bad + 5.0 * asr_ins)
        acoustic_pen = min(35.0, 14.0 * acoustic_bad)
        clarity_pen = 0.10 * max(0.0, 100.0 - clarity)
        score = int(round(max(0.0, min(100.0, 100.0 - transcript_pen - acoustic_pen - clarity_pen))))

        # mora cells for UI
        mora_out = []
        for gi, grp in enumerate(groups):
            prev_c = centers[gi - 1] if gi > 0 else centers[gi] - base_ms / 1000.0
            next_c = centers[gi + 1] if gi + 1 < len(groups) else centers[gi] + base_ms / 1000.0
            s_ms = max(0, int(((prev_c + grp.center) / 2.0) * 1000))
            e_ms = max(s_ms + 30, int(((grp.center + next_c) / 2.0) * 1000))
            mora_out.append({
                "kana": grp.kana, "romaji": romaji_for(grp.kana),
                "score": int(round(max(0.0, min(100.0, grp.score)))),
                "kana_score": int(round(grp.score)),
                "center_ms": int(grp.center * 1000), "start_ms": s_ms, "end_ms": e_ms,
                "flags": [k for k in ("long", "sokuon", "hatsuon") if getattr(grp, "is_" + k)],
                "issue": grp.issues[0]["type"] if grp.issues else None,
            })
        return self._result(score, target_text, kana, heard, mora_out, issues, duration, speech_ms, rate,
                            pause_count, longest_pause_ms, int(base_ms), asr_confidence, greedy_s, "target",
                            pitch_contour=pitch_contour)

    @staticmethod
    def _result(score, target_text, kana, heard, mora_out, issues, duration, speech_ms, rate, pause_count,
                longest_pause_ms, base_ms, asr_confidence, greedy_s, mode, pitch_contour=None):
        # de-duplicate and sort: high severity first, then by time
        sev_rank = {"high": 0, "medium": 1, "low": 2}
        seen = set()
        uniq = []
        for it in sorted(issues, key=lambda x: (sev_rank.get(x.get("severity"), 3), x.get("start_ms", 0))):
            key = (it["type"], it.get("kana", ""), it.get("start_ms", 0) // 150)
            if key in seen:
                continue
            seen.add(key)
            uniq.append(it)
        out = {
            "score": score, "target": target_text, "kana": kana, "heard": heard, "mora": mora_out,
            "issues": uniq,
            "fluency": {"duration_ms": int(duration * 1000), "speech_ms": int(speech_ms),
                        "mora_per_second": round(rate, 1), "pause_count": pause_count,
                        "longest_pause_ms": int(longest_pause_ms), "base_mora_ms": int(base_ms)},
            "asr_confidence": asr_confidence, "greedy_kana": greedy_s, "mode": mode,
        }
        if pitch_contour is not None:
            out["pitch_contour"] = pitch_contour
        return out
