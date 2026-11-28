# BadWords ASR v2 & Precision Waveform Editing Blueprint (Temporary Handoff Doc)

> **Created**: 2026-11-28
> **Source Branch**: `exp/asr-engine-lab` (latest local commit `2c534c5` - NOT pushed to remote)
> **Goal**: Ship the validated ASR v2 engine + end-user waveform/transcript precision editing tools to `main` and cement them with automated tests **independently of `ROADMAP_CEMENTING.md`** (we will return to `ROADMAP_CEMENTING.md` afterwards).
> **Note**: Remove this temporary blueprint file once everything below is implemented, cemented into `docs/CEMENTED.md`, and merged to `main`.

---

## 1. Empirical ONNX Forced Aligner Decision (EN vs Multilingual MMS-FA)

Tested head-to-head on `2026-11-28` using official HuggingFace `onnx-community` INT8 ONNX models (`onnxruntime` CPU, zero PyTorch) against real PO recordings (`eng.wav` 260 words / ~2 min, `test_pl.ogg` 151 words):

| Metric | `onnx-community/wav2vec2-base-960h-ONNX` (EN) | `onnx-community/mms-300m-1130-forced-aligner-ONNX` (1,130 langs) | `wav2vec2-large-xlsr-53-polish` (PL) |
| :--- | :--- | :--- | :--- |
| **ONNX File (`onnx/model_quantized.onnx`)** | **95.21 MB** | **317.34 MB** | 317.4 MB |
| **License** | **MIT** (100% commercial-safe) | `CC-BY-NC-4.0` (open-source / non-commercial weights downloaded at runtime from HF) | Apache 2.0 |
| **EN Speed (2 min audio, CPU)** | **4.34 s** | 8.20 s (1.89x slower) | N/A |
| **EN Alignment Reliability (strict guard)** | **257/260 OK, 0 window fallbacks** | 233/260 OK, 25 window fallbacks (without strict abort: 94.6% <= 50ms, med 20.0ms, p90 40.3ms) | N/A |
| **PL Speed (80s audio, CPU)** | N/A | **5.28 s** (1.03x = equal) | 5.14 s |
| **PL Precision vs Dedicated PL** | N/A | **med 20.0 ms (1 frame), bias 0.0 ms, 88.1% <= 30 ms, 88.7% <= 50 ms** | Baseline |

### Recommended Production Strategy (Hybrid)
- **English (`en`)**: Automatically download & use **`onnx-community/wav2vec2-base-960h-ONNX`** (`95.2 MB`, MIT, 1.89x faster, 0 fallbacks, zero romanizer needed).
- **All Other 98 Languages (`pl`, `de`, `es`, `fr`, `it`, `pt`, `nl`, `uk`, `ru`, `ja`, `ko`, `zh`, `ar`, etc.)**: Download **`onnx-community/mms-300m-1130-forced-aligner-ONNX`** (`317.3 MB`, covers 1,130 languages with ONE file) **ON DEMAND** the first time the user selects/detects a non-English language.
  - Pair MMS-FA with pure-Python romanization (e.g. `anyascii` or `uroman` for non-Latin scripts + `ł->l` Polish fix) and multilingual integer-to-words expansion (e.g. `num2words` with graceful fallback).
  - Note for MMS-FA armor calibration: MMS-FA has `<blank>: 0` and lowercase `a-z` + `'` (no `|` delimiter token). Calibrate `is_very_low_conf` slightly lower for MMS-FA (e.g. `avg_prob < 0.04` instead of `0.10`) so valid INT8 Polish/non-EN windows do not prematurely trigger `whisper_fallback`.
  - If the user is offline and the ONNX file is not cached yet, degrade gracefully to Whisper timestamps with automatic **`+133 ms`** bias compensation (never hard-crash!).
  - **CRITICAL**: Remove all hardcoded dev paths (`/home/linux/.gemini/.../scratch/models`) before merging to `main`!

---

## 2. Proven ASR v2 Engine Invariants (Already Implemented on `exp/asr-engine-lab` - DO NOT REGRESS)

Reference implementation lives in `src/engine/experimental_asr.py`, `src/engine/audio_engine.py`, and `src/algorithms.py` on branch `exp/asr-engine-lab` (`2c534c5`).

1. **Raw 16kHz Audio into AI**: Feed raw extracted audio directly into Whisper & ONNX aligner (never FFmpeg `loudnorm`-pumped audio, which boosts room noise/breaths and provokes `"Thank you."` hallucinations). Keep normalized audio strictly for legacy FFmpeg silence visualization if needed.
2. **Zero-Overlap Silero VAD Smart Chunking (`8-22 s`)**:
   - Split strictly at natural Silero VAD speech pauses (`threshold=0.25`, `min_speech=120ms`, `min_silence=250ms`, `pad=200ms`).
   - Merge tiny `< 4.0 s` orphan clusters into neighbors (up to `26.5 s`) so isolated stumbles never hallucinate `"Thank you."`.
   - Strict midpoint boundaries (`keep_s <= mid < keep_e`, `<= 0.20 s` clean silence margin) -> **zero seam duplicates**.
3. **Deterministic Whisper Decoding**:
   - `beam_size=1`, `patience=1.0`, `temperature=0.0`, `condition_on_previous_text=False`, `vad_filter=False`, `no_speech_threshold=0.70`, `log_prob_threshold=-0.85`, `compression_ratio_threshold=2.6`, `no_repeat_ngram_size=0`.
   - 100% deterministic across runs, ~2x faster than `beam=3`, preserves stutters/aborted retakes, and achieves native parity with Apple Silicon `mlx-whisper` (greedy only).
4. **Clean Per-Language Verbatim Prompts + Hotwords v2**:
   - Permanently fix the English `"yyy"` typo in `src/config/analysis_params.py` (`WHISPER_PROMPTS["en"]`).
   - `extract_hotwords_v2`: prioritize hard structural tech tokens FIRST (paths `/etc/netplan`, filenames `50-cloud-init.yaml`, shortcuts `CTRL+K`, alphanumerics `enp3s0`, IP/MAC, CamelCase), require `>= 4` chars for all-caps acronyms (prevents short traps like `TAB`/`IP`/`OK` from triggering loops), never cross newlines (`[ \t]+`).
5. **Multi-Layer Hallucination & Drop Armor**:
   - **`LoopGuard` BEFORE Alignment**: Strip robotic decoding loops (`TAB x74`, `-k x111`) before `wav2vec2` ever sees them so loops never crush real words; attempt 1 clean deterministic recovery without prompt/hotwords; if unrecoverable, leave empty so BadWords renders honest `(...)` inaudible.
   - **`VADGuard` (UPGRADE REQUIRED BEFORE `main`)**: Replace hardcoded `rms_db > -42.0` (`experimental_asr.py:530`) with an **adaptive threshold relative to file speech level** (`max(-58.0, min(-38.0, speech_p85 - 22.0))`) so quiet microphones (`-45 dB`) are protected too. Keep `min_gap_s=2.0` and sparse-chunk `>70%` discard.
   - **`filter_phantom_and_unintelligible_segment`**: Expand phantom phrase table (`"thank you"`, `"thanks for watching"`, `"zdjecia i montaz"`) to cover all major BadWords languages (DE, ES, FR, IT, PT, NL, UK, RU, JA, KO, ZH). Prefer honest `(...)` over hallucinated phrases.
   - **Safe Hallucination Sanitizer**: Never collapse genuine 2x-4x human retakes into `[x4]`.
   - **`dedup_phantom_echo_words`**: Merge Whisper segment-boundary single-word echoes (e.g. `' copy.'` + `' Copy.'` over `0.297 s` with `0 ms` gap and low prob / `dsp_rescued`) without touching real human repetitions.
6. **Preloaded Async Per-Chunk ONNX Alignment + Adaptive Waveform Edge Walker**:
   - Load ONNX session ONCE into CPU RAM (0 MB GPU VRAM).
   - **GPU mode (NVIDIA CUDA / Apple Silicon MLX)**: run per-chunk alignment in a single ordered background `ThreadPoolExecutor(max_workers=1)` while GPU Whisper processes the next chunk -> live UI streaming matches final cuts **1:1** with near-zero overhead.
   - **CPU-only mode (AMD GPU / Intel iGPU / no NVIDIA)**: run per-chunk alignment **synchronously right after each chunk** (never compete with CPU Whisper threads for the same CPU cores / L3 cache) -> still streams aligned chunks live into the UI without thread thrashing!
   - Per-word stretch/squash armor + Window-Level Abort Guard: trust confident CTC (`avg_prob >= 0.12`, calibrated for MMS-FA) even when Whisper drifted `> 1 s`; whenever ANY fallback to Whisper occurs, ALWAYS apply **`+0.133 s`** Whisper bias compensation.
   - **Internal-Silence Valley Guard & Acoustic-Pause CTC Window Split (MUST ADD BEFORE `main`)**:
     - Diagnosed real bug on `TESTOWY VOICEOVER.mov` (`already.` `245.209-245.411s` -> `Even` `245.411-246.393s`): when the end vowel of word A (`/i:/` in `already`) matches the start vowel of word B (`Even`) across a pause inside the same CTC window, Viterbi steals the tail of word A and stretches word B across `600 ms` of dead silence (slipping under `max_ok_dur = 1.15s`).
     - **Fix 1 (`Internal-Silence Guard`)**: Because no single spoken word in any language contains `>= 180 ms` of dead silence in its middle, inspect each CTC word span `[ctc_s, ctc_e]` against the chunk's local adaptive silence mask: if an internal dead-silence valley `>= 180 ms` splits the word into two voiced islands, return the leading voiced island to the previous word (extending `prev.end` cleanly to the silence onset) and snap the current word's `start` to the voiced island AFTER the silence valley!
     - **Fix 2 (Acoustic-Pause CTC Window Split)**: Also split CTC alignment groups at real acoustic silence pauses (`>= 250 ms` on the audio waveform, especially after sentence-ending punctuation `.?!`), so words separated by a pause never share the same CTC window and cannot physically steal adjacent vowels.
   - **Adaptive Waveform Zero-Energy Edge Walker (`_refine_pause_border_edges_waveform`)**:
     - Runs live per chunk on **pause-bordering words ONLY (`gap >= 120 ms`)**.
     - Computes local chunk noise floor + `speech_p85` (2.5 ms RMS + HF >2 kHz energy).
     - Gently walks clipped starts backwards (e.g. `"isn't"` `7.359s -> 7.309s`) and clipped ends forwards (e.g. `"server"` `6.777s -> 6.842s`) to the true local silence floor (max `120 ms`).
     - Leaves continuous mid-sentence words (`gap < 120 ms`) **100% untouched (0.0 ms shift)**.
7. **Remove Legacy `Silence snap`**:
   - Delete legacy `Silence snap` snapping logic from `AudioEngine.calculate_timeline_structure_with_cuts` (and remove the Lab `Silence snap` button) because the adaptive waveform edge walker replaces it cleanly without yanking mid-sentence words onto padded FFmpeg silence edges.
   - Default `offset = 0.0` when CTC-aligned (`meta_exp_align` present); automatic `+0.133 s` compensation ONLY on Whisper fallback words.
8. **CompareEngine Phase G Technical Auto-Correction Preserved (`src/algorithms.py`)**:
   - Technical tokens (`is_tech`: paths, filenames, shortcuts, alphanumerics like `/etc/netplan`, `50-cloud-init.yaml`, `/usr/share/doc/netplan/examples/static.yaml`, `CTRL+K`) are allowed to merge across brief pauses and auto-correct to exact script spelling.
   - Regular non-technical words keep the silence/pause/ellipsis guard so aborted stutters (`ta...` + 1.5s pause + `Type`) stay separate and cuttable.
9. **Apple Silicon `mlx-whisper` Full Parity (`src/engine/transcription.py`)**:
   - Wire `use_mlx_for(device_mode)` into the SAME unified ASR v2 pipeline (Silero VAD + `LoopGuard` + `VADGuard` + phantom filter + `dedup_phantom_echo_words` + async `Wav2Vec2OnnxAligner` + adaptive waveform walker).
   - Map parameters: `temperature=0.0`, `condition_on_previous_text=False`, `no_speech_threshold=0.70`, `logprob_threshold=-0.85`, `compression_ratio_threshold=2.6`, `word_timestamps=True`.
   - Because `mlx_whisper.transcribe()` has no `hotwords=` kwarg, prepend `extract_hotwords_v2` before the verbatim prompt (`f"{hotwords}... {verbatim_prompt}"`), mirroring `faster-whisper`'s internal `get_prompt()` token layout.

---

## 3. Installer, Self-Heal & Model Distribution Upgrades

1. **Zero Dev-File Reliance**: Installer (`installer/src/engine.rs` and `setupfiles/setup.py`) and startup self-heal (`src/startup/`) must actively verify and auto-install every required runtime package on Windows, Linux, and macOS (including Apple Silicon):
   - Verify/install `onnxruntime` explicitly (not relying solely on transitive `faster-whisper` deps, especially on MLX Macs).
   - Verify/install lightweight pure-Python romanization/number packages (`anyascii`, `num2words`) if used for MMS-FA.
2. **In-App Automatic ONNX Aligner Download**:
   - Reuse BadWords' existing `huggingface_hub` download + progress UI (`download_whisper_model_interactive` pattern, Windows symlink-safe `_HF_WIN_NO_SYMLINK_SNIPPET`, `models/aligners/` cache inside `self.models_dir`).
   - Show clear localized status text (`status_downloading_aligner` across all 11 i18n JSONs).
   - Update disk-space estimates in `installer/src/engine.rs` if needed (`+100 MB` EN / `+320 MB` multilingual).

---

## 4. UI Cleanup & New End-User Features (PO Requirements)

### 4A. Remove Temporary Lab Chrome
- Remove the 4-engine experimental selector from `welcome_view.py`.
- Remove the experimental `LabOffsetBar` (`Offset (ms)` slider, `0ms`/`+133ms` presets, `Silence snap` toggle) from `audio_preview.py` (delete `src/gui/components/lab_offset_bar.py`).
- Keep & promote the `Word cuts` visibility toggle into a clean, native end-user control on the waveform toolbar.

### 4B. Hide Model Selector from Welcome Screen -> Move to Settings (`SettingsDialog`)
- Remove `win._combo_model` from `src/gui/views/welcome_view.py` (line ~1666) so the Welcome screen stays clean and distraction-free.
- Default Whisper model is **`large-v3`** (downloaded automatically on first run).
- Place model selection inside **Settings (`SettingsDialog` -> AI / Transcription tab)** with a **clear, plain-language localized explanation & warning** (all 11 i18n JSONs) stating WHY `large-v3` is strongly recommended: BadWords is a precision rough-cut editor (not a subtitle generator), and smaller or turbo models significantly degrade stutter capture and cut accuracy. Allow advanced users to download/switch models only if they have weak hardware.

### 4C. Polish Yellow Word Boundary Lines on Zoomed Waveform (`src/gui/components/waveform_timeline.py`)
- Keep the Fairlight-style yellow vertical word-cut lines + word text pills on zoomed waveform (built in `waveform_timeline.py:921-988`) as a first-class production feature!
- Remove the temporary cyan raw-offset debug ghost lines (`show_raw_ghost`).
- Polish hover state (vertical resize cursor `Qt.SizeHorCursor` when hovering a boundary line, subtle glow/thickening), crisp contrast, high-DPI scaling, and localized toggle button/tooltip.

### 4D. Interactive Manual Boundary Dragging + Per-Timestamp Padlock + 3-Second Auto-Lock Debounce
- **Dragging**: User can grab and drag any word boundary line horizontally on the zoomed waveform to fine-tune cut start/end in real time, with strict clamping so boundaries never cross neighbors (`prev_start + 0.02s <= t <= next_end - 0.02s`), immediate cut/playback recalculation, Undo/Redo support, and full persistence in `.bws` project saves.
- **Per-Timestamp Manual Lock (`manual_locked_start` / `manual_locked_end` + `manual_time_edited`)**:
  - The moment a user drags a timestamp manually, it is marked as manually protected so **NO automatic recalculation** (changing silence threshold/padding/keep-pause sliders, filter toggles, or re-comparing script) can ever overwrite or shift that timestamp!
  - **3-Second Auto-Lock Debounce**:
    - Right after dragging/releasing a boundary, the boundary stays **temporarily unlocked for user dragging** for **3.0 seconds** (showing an unlocked/arming padlock indicator or subtle countdown highlight) so the user can fine-tune/nudge it multiple times without having to unlock it on every tiny move.
    - **3.0 seconds after the last drag release**, it automatically **locks** against accidental user drags and displays a tiny crisp **vector SVG padlock icon** right next to that timestamp on the waveform.
    - While locked, dragging that boundary is blocked; clicking the padlock icon unlocks it again (and re-locks 3 seconds after the next edit, or on manual click).

### 4E. Manual Word Text Editing & Expanding `(...)` Inaudible Blocks
- Allow clicking / right-clicking any word in the transcript to **edit its text** (e.g., fix `"dawiecej"` -> `"DaVinci"` or technical typos) while preserving timestamps, markers, and lock states (plus Undo/Redo + `.bws` save).
- Allow clicking an **`(...)` inaudible** block to type what was actually spoken there and convert it into one or more real, editable, cuttable word tokens with timestamps!

### 4F. Word Splitting (Split One Swallowed/Merged Token into Multiple Words)
- When Whisper/aligner merged multiple spoken words or a stutter under a single token (e.g., `"file"` spanning 2 seconds hiding `"file and it..."`), allow the user to **split that token** into 2+ words (entering the separated words, distributing initial boundaries proportionally or via local waveform energy, and immediately letting the user drag/fine-tune the split boundaries on the waveform).

### 4G. Website, GitHub README & Installer Hardware Requirements Update
- Because **`Whisper large-v3`** (~3.1 GB) + **ONNX Aligner** (`95 MB` EN / `317 MB` non-EN MMS-FA) become the default out-of-the-box setup, update **Minimum & Recommended System Requirements** across:
  - `website/` (landing page + `/download/{windows,mac,linux}`),
  - `README.md` on GitHub,
  - Disk-space calculations in `installer/src/engine.rs` (`~6 GB` CPU/macOS, `~9 GB` NVIDIA CUDA).
- Communicate transparently and clearly:
  - **Recommended (Best Performance)**: Windows/Linux with **NVIDIA GPU (>= 6 GB VRAM, driver >= 525)** OR **macOS Apple Silicon (M1-M5, >= 16 GB Unified Memory)** + **16 GB RAM** + **~9 GB free SSD** (~6 GB on macOS).
  - **Minimum (CPU Mode - incl. AMD / Intel GPUs)**: Works on CPU, but requires a **strong modern 6-8+ core CPU (AVX2)** + **16 GB RAM** (8 GB RAM is tight alongside DaVinci Resolve; users on weak machines can switch to a smaller model in Settings with the clear precision warning) + **~6 GB free SSD**.

### 4H. Parked for a Later Phase (Do NOT Build in This Milestone)
- Acoustic **Breath / Lip-Smack / Click Classifier** as a dedicated cuttable/markable class alongside Silence (keep architecture open for it, implement after ASR v2 + manual editing are shipped and cemented).

---

## 5. Verification, Cementing & Release Checklist (Independent of `ROADMAP_CEMENTING.md`)

1. Write automated regression tests in `tests/test_asr_v2_pipeline.py` and `tests/test_waveform_word_editing.py` covering:
   - Adaptive waveform edge walker (pause-bordering vs mid-sentence untouched, quiet vs noisy floor),
   - Internal-Silence Valley Guard & acoustic-pause CTC split (verify `already.` + 600ms pause + `Even` never steals `already.`'s tail vowel),
   - Adaptive `VADGuard` (quiet `-45 dB` speech recovered), `LoopGuard`, `dedup_phantom_echo_words`, phantom phrase filter,
   - Phase G tech-token merge + non-tech stutter guard,
   - Whisper fallback `+133 ms` compensation + `words_data[0]` metadata contract,
   - MLX runner script generation & parameter parity (`logprob_threshold`, prepended hotwords, greedy `temperature=0.0`),
   - Model selector moved to Settings (hidden from Welcome),
   - Waveform boundary drag + clamping + lock immunity against silence slider changes + 3-second debounce auto-lock + unlock click,
   - Word text edit, `(...)` inaudible expansion, and word splitting + Undo/Redo + `.bws` save/load roundtrip,
   - Offscreen PNG renders inspected visually with `read_file` (Welcome, Settings AI tab, Waveform with yellow lines + padlock icons).
2. Run full verification suite:
   - `python3 run_tests.py`
   - `python3 -m compileall src`
   - `_BW_AUTO_HEAL_ATTEMPTED=1 PYTHONPATH=src QT_QPA_PLATFORM=offscreen python3 -c "import gui; print('GUI OK')"`
   - `cd installer && cargo check && cargo test`
   - Verify Win11 + clean Linux installer/runtime in KVM VMs (`badwords-win11`, `badwords-linux-kde`).
3. Cement into `docs/CEMENTED.md`, update `docs/DEV_STATE.md`, add 3-4 word bullet to `.agents/rules/architecture.md` Sec. 3 (`< 4,000` chars), remove this temporary `docs/ASR_V2_BLUEPRINT.md`, merge to `main`, sync `/mnt/dump/BadWords FILES/`, and push.

---

## 6. Ready-to-Paste Starter Prompt for the Next Fresh Chat

```text
Przeczytaj dokładnie docs/ASR_V2_BLUEPRINT.md, docs/DEV_STATE.md oraz sprawdź aktualny stan brancha `exp/asr-engine-lab` (w szczególności `src/engine/experimental_asr.py`, `src/engine/audio_engine.py`, `src/engine/transcription.py`, `src/algorithms.py`, `src/gui/components/waveform_timeline.py`, `src/gui/views/welcome_view.py`, `src/gui/dialogs/settings_dialog.py`, `installer/src/engine.rs`, `setupfiles/setup.py`).

Chcemy wdrożyć produkcyjnie na `main` i zacementować (NIEZALEŻNIE od ROADMAP_CEMENTING.md):
1. Nowy silnik ASR v2 (ONNX aligner: EN wav2vec2-base-960h-ONNX + reszta języków na żądanie MMS-FA-ONNX, adaptacyjny VADGuard, analiza fali na krawędziach pauz, brak starego Silence snap, pełna parzystość z mlx-whisper, auto-pobieranie ONNX + instalator/self-heal sprawdzający i doinstalowujący wszystkie zależności).
2. Ukrycie wyboru modelu z ekranu powitalnego i przeniesienie go do Ustawień z jasnym opisem (domyślnie large-v3).
3. Dopracowanie żółtych linii granic słów na fali + ręczne przesuwanie granic z kłódką (ochrona przed przeliczeniami + 3s debounce auto-lock) + edycja tekstu słów / rozwijanie (...) + rozbijanie słów na kilka.
4. Aktualizacja minimalnych i zalecanych wymagań sprzętowych oraz miejsca na dysku (domyślny `large-v3` + ONNX aligner, jasno: NVIDIA / Apple Silicon M1-M5 zalecane, AMD/Intel GPU = tryb CPU wymagający mocnego procesora) w `website/`, `README.md` i `installer/src/engine.rs`.

Najpierw wykonaj krótki audyt tylko do odczytu i zaproponuj podział wdrożenia na bezpieczne etapy (najpierw zacementowanie silnika + instalatora, potem funkcje ręcznej edycji na fali/transkrypcie), potwierdzając ze mną ewentualne szczegóły UX przed edycją plików.
```
