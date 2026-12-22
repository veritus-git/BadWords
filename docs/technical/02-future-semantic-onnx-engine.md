<!--
Copyright (c) 2026 Szymon Wolarz
Licensed under the MIT License. See LICENSE file in the project root for full license information.
-->

# Future Architecture Note: Optional Local Semantic Vector Engine (ONNX INT8)

> **Roadmap Status:** Future Standalone Initiative - **explicitly OUTSIDE `ROADMAP_CEMENTING.md`**.
> This document records the live empirical benchmark, target BadWords use cases, and mandatory safety guardrails for a future opt-in local semantic vector module (zero LLM, zero GPU setup, zero cloud calls).

---

## 1. Problem Statement & Motivation

Pure algorithmic alignment (Compare v2.5 + Standalone v6.1) solves ~97-99% of real-world editing alignment cases across all 99 Whisper languages (bidirectional spoken/numeric forms, space-less CJK, split phonetic brand names, adjacent word swaps, WAV acoustic loudness, retakes, and director cues).

The one structural ceiling that no pure string, phonetic, or acoustic algorithm can cross is **zero-lexical-overlap paraphrasing**:

- Script: *"Mozemy rozpoczac edycje natychmiast."*
- Spoken: *"Zacznijmy montowac od razu."*
- Algorithmic overlap: **0%** (zero shared stems, letters, sounds, or digits).

A compact, quantized **multilingual ONNX INT8 sentence-embedding model** provides semantic vector similarity purely on CPU using libraries **already shipped inside BadWords** (`onnxruntime`, `tokenizers`, `numpy`, `huggingface_hub` - **zero new Python dependencies** and **zero LLM/Ollama setup**).

---

## 2. Live Empirical Benchmark (5 Real Models on RPi 5 ARM64 CPU, 4 Threads)

Measured live on `2026-12-22` across 20 real BadWords editing scenarios (Polish, English, German, Ukrainian, Japanese paraphrases, semantic retakes, semantic `Ctrl+F`, shuffled 5-clip storyboard, plus adversarial traps: negation flips, numeric/price errors, same-topic rants, sequential next steps, unrelated digressions).

Desktop x86_64/Apple Silicon CPUs run approximately **2x-4x faster** than the Raspberry Pi 5 CPU baseline below.

| Model (ONNX INT8 + `tokenizer.json`) | License | Download Size | Load / Peak Subprocess RSS | Speed (100 / 300 sents on RPi 5) | Paraphrases (PL / EN / PL+EN / JP) | Shuffled 5-Clip Storyboard | Adversarial Traps (Negation / Price Error / Unrelated) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **`paraphrase-multilingual-mpnet-base-v2`** *(Recommended Winner)* | Apache 2.0 | **281.6 MB** (`265.3 MB` model + `16.3 MB` tok) | `1.35 s` / `~580 MB` (freed on exit) | **`2.75 s` / `8.3 s`** *(~2-4 s on PC)* | **0.79 / 0.77 / 0.87 / 0.70** | **4 / 5** | PL negation `0.28` (good), EN negation `0.69` (trap!), Price `100` vs `500` `0.79` (trap!), Unrelated `0.24` |
| `paraphrase-multilingual-MiniLM-L12-v2` *(Light fallback)* | Apache 2.0 | **128.9 MB** (`112.6 MB` + `16.3 MB`) | `1.04 s` / `~410 MB` | `0.91 s` / `3.2 s` | 0.76 / 0.51 / 0.86 / 0.52 | 3 / 5 | PL negation `0.63`, Price `0.85` (trap!), Unrelated `0.00` (great) |
| `multilingual-e5-small` | MIT | 128.9 MB | `1.05 s` / `~410 MB` | `1.02 s` / `3.0 s` | 0.89 / 0.90 / 0.93 / 0.91 *(compressed range)* | 3 / 5 | **Unsafe:** Negation `0.95-0.96`, Price `0.96`, Unrelated `0.77` |
| `snowflake-arctic-embed-m-v2.0` | Apache 2.0 | 312.8 MB | `1.56 s` / `~640 MB` | `4.72 s` / `14.1 s` | 0.42 / 0.50 / 0.55 / 0.36 | 4 / 5 | **Unsafe:** Negation `0.70-0.80`, Price `0.74` (higher than paraphrases!) |
| `multilingual-MiniLMv2-L6-mnli-xnli` *(NLI Cross-Encoder)* | MIT | 118.7 MB | `0.90 s` / `~413 MB` | `0.50 s` / 20 pairs | Too strict on loose paraphrases (`0.03-0.35`) | 3 / 5 | **Excellent contradiction detector:** PL/EN negations `0.88-0.93` contradiction! |

### Key Benchmark Takeaways
1. **`paraphrase-multilingual-mpnet-base-v2` (INT8, 281.6 MB, Apache 2.0)** is the clear quality winner across Polish, English, mixed PL/EN tech speech, Japanese, semantic `Ctrl+F` (`0.555` vs `0.085` on MiniLM), and 5-clip shuffled Storyboard (`4/5`).
2. **Every bi-encoder embedding model fails catastrophically on numeric/fact errors and often on negations** (`100 PLN` vs `500 PLN` scored `0.79-0.96`). Therefore, a vector model must **NEVER** operate without deterministic algorithmic safety guards.

---

## 3. Target BadWords Use Cases (One Model Powering 5 Features)

1. **Script Compare - Paraphrase & Colloquial Rescue (`src/engine/script_compare.py`):**
   - Runs **ONLY inside leftover unmatched red gaps** after Compare v2.5 locks all deterministic matches.
   - Reclassifies genuine paraphrases (e.g. formal script -> natural spoken phrasing) from red (`bad`) to green (`typo` / paraphrased) while keeping true off-topic digressions (`"poczekaj, kurier dzwoni"`, cosine `0.24`) red.
2. **Standalone Mode (No Script) - Semantic Retake Detection (`src/engine/standalone_analyzer.py`):**
   - Catches presenters who re-record a sentence using completely different wording after a pause (e.g. *"Dzisiaj pokaze wam jak szybko zmontowac film w DaVinci"* -> pause -> *"W tym odcinku zobaczycie jak blyskawicznie pociac material w Resolve"*: `mpnet` `0.66-0.69` vs sequential tutorial steps `0.40`).
   - Gated strictly by temporal proximity, inter-clause pause, voice match, and numeric/negation guards.
3. **Non-Linear Storyboard / Interview Mode (GitHub `#8`):**
   - Combines `mpnet-base-v2` paragraph vectors with corpus-IDF keyword anchors to map shuffled, paraphrased interview clips back to outline topics without requiring a local LLM.
4. **Semantic Transcript Search (`Ctrl+F` in `src/gui/components/search_overlay.py`):**
   - Optional "Meaning" mode in `Ctrl+F` so searching `"cena programu"` jumps directly to *"ile wlasciwie kosztuje licencja BadWords"* (`0.555` vs `0.10-0.20` background).
5. **Topic Drift / Chapter Boundary Detection (Future):**
   - Rolling cosine drop between adjacent sentences highlights off-topic tangents and natural chapter transitions on long-form podcasts.

---

## 4. Mandatory Engineering & Safety Guardrails (Required Before Implementation)

1. **Opt-In On-Demand Download:** Never bloat the base installer. Download `onnx/model_int8.onnx` + `tokenizer.json` on demand via BadWords' existing `model_downloader.py` / Settings UI (exact same UX as Whisper models) with SHA-256 verification.
2. **Isolated Short-Lived Subprocess (`0 MB` Idle RAM):** Run ONNX inference inside a dedicated worker subprocess (just like `script_compare_runner.py` and `asr_v2_runner.py`) so the `~580 MB` runtime heap is released 100% immediately after analysis finishes.
3. **Strict Cascaded Safety Guards (Zero Regressions):**
   - **Pass 1 Immutable:** Never modify or weaken words already confidently aligned by Compare v2.5 or protected by manual colors/locks/edits/`[inaudible]`.
   - **Numeric & Factual Lock:** Extract canonical digits/numbers (via `num2words` normalization) from both candidate spans; ANY mismatch (`100` vs `500`, `2024` vs `2026`, `PySide5` vs `PySide6`) **hard-blocks** semantic rescue.
   - **Negation Asymmetry Guard:** Block semantic rescue when negation polarity differs (or optionally verify high-stakes borderline pairs with a contradiction check).
   - **Same-Topic Rant Guard:** Require proportional length ratio and high cosine margin over neighboring script sentences so an off-script rant mentioning the same product name (`DaVinci Resolve`) is never falsely glued to a script line.
4. **Zero Hardcoded Language Dictionaries:** Keep all preprocessing Unicode- and corpus-driven so the module works uniformly across all 50+ supported languages.
