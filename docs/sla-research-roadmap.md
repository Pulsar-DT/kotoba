# SLA Research & Open-Source Roadmap for Kotoba

Synthesized from recent Second Language Acquisition (SLA), Computer-Assisted Pronunciation Training (CAPT), and open-source language-learning architectures.

## Implemented in Kotoba
1. **FSRS-4.5 Memory Model (`server/srs.py`, `server/db.py`):** Replaced SM-2 with DSR (Difficulty / Stability / Retrievability, 90% target retention) with automatic migration for existing cards.
2. **Lemmatized Implicit SRS Credit (`server/srs.py`, `server/db.py`):** Conjugated/inflected forms (e.g., Japanese `食べました` → `食べる`, European plurals/inflections) automatically match and credit their base SRS card.
3. **High-Variability Phonetic Training — HVPT (`POST /api/practice/hvpt/quiz`):** Perception-before-production minimal-pair quiz using randomized pack TTS voices and varied speech rates (`0.85×`, `1.0×`, `1.1×`), grounded in *Uchihara, Karas, & Thomson (2025, SSLA)* and *Hirata* (durational contrasts).
4. **Flow vs. Coach Feedback Mode + Delayed Debrief (`feedback_mode="flow"`, `POST /api/sessions/{id}/debrief`):** Preserves immersion with natural recasts during roleplay and delivers structured post-task feedback afterward (*Susoy, 2026*; *Lyster & Ranta*).
5. **TBLT Micro-Goal Tracking (`complete_scenario_goal` tool):** Allows the tutor to check off concrete pragmatic roleplay goals as the learner accomplishes them.
6. **Cloze-in-Context (`POST /api/practice/cloze`) & Shadowing (`POST /api/practice/shadow`):** Contextual fill-in-the-blank drills from due SRS / pack examples and multi-speed shadowing paired with each pack's `prosody_benchmarks.json` (*Whitworth & Rose, 2025*).
7. **Real-Corpus Frequency Vocabulary (`scripts/build_pack_vocab.py`):** 3,600 real `wordfreq` Zipf-ranked entries across all 12 packs, enriched with offline JMdict + `pykakasi` (Japanese) and `pypinyin` (Mandarin).

## High-Value Next Additions
- **Speaker-Normalized $F_0$ Pitch & Duration Tracks:** Render DTW-normalized pitch curves and timestamped phoneme/mora duration bars directly from `ProsodicIPABackend` (`f0_hz` + `timestamp_ms`) in Pronunciation & Reading Aloud.
- **Kaikki.org (Wiktionary JSONL) & Tatoeba Enrichment:** Extend `scripts/build_pack_vocab.py` to optionally ingest offline Kaikki definitions/IPA and Tatoeba example sentences for all 12 packs.
- **Yomitan `.zip` Dictionary Import & `simplemma`/UniDic Parent Terms:** Support Lute v3-style `Unknown → Learning → Known` comprehension meters (`i+1` percentage) on Reading Aloud passages.
- **Low-Anxiety Mid-Roleplay Rescue:** One-tap Live Translator lookup inside Chat that logs rescued phrases into the post-roleplay debrief and FSRS deck.
