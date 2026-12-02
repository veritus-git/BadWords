<!--
Copyright (c) 2026 Szymon Wolarz
Licensed under the MIT License. See LICENSE file in the project root for full license information.
-->

# Plan Stabilizacji BadWords `4.2.0-beta` -> `4.2.0` Stabilna (`STABILIZATION_420_PLAN.md`)

> **Cel dokumentu:** Dowiezienie stabilnego, szybkiego i w pełni zweryfikowanego wydania **BadWords `4.2.0`** w 11 małych, niezależnych sesjach roboczych (`S0` -> `S1A` -> `S1B` -> `S2` -> `S2B` -> `S3` -> `S4` -> `S5` -> `S6A` -> `S6B` -> `S8`), bez naruszania 4 zacementowanych punktów z `ROADMAP_CEMENTING.md` (Sekcje 2, 4, 6, 7, 8, 9, 10, 11 w `docs/CEMENTED.md`).
>
> **Jak z tego korzystać:** Wybierasz kolejną otwartą sesję (`[ ]`), kopiujesz jej **Mikro-prompt do wklejenia** do świeżej rozmowy z AI i realizujesz tylko ten jeden zakres. Po zakończeniu każdej sesji agent uruchamia testy, sprawdza wizualnie ewentualne zrzuty PNG / maszyny wirtualne (`badwords-win11`, `badwords-linux-kde`), aktualizuje `docs/DEV_STATE.md` oraz odhacza sesję tutaj (`[x]`).
>
> **Ważne o `raport/open/`:** Poszczególne sesje naprawiają przyczyny przypisanych raportów, ale finalne potwierdzenie, uzupełnienie `report.json` i przeniesienie wszystkich 10 raportów (`#007`-`#016`) do `raport/resolved/` domykamy spójnie po weryfikacji (raport można przenieść od razu po pełnym zamknięciu wszystkich jego przyczyn lub zbiorczo podczas walidacji end-to-end w **S8**).

---

## Zatwierdzone decyzje Product Ownera (`CONFIRM`)

1. **Decyzja 1A (Domyślny model AI - zaktualizowana pod `S2B`):** Domyślnym i pobieranym modelem **wszędzie** (`NVIDIA CUDA`, `Apple Silicon MLX`, dedykowany nowoczesny `Vulkan`, a także `CPU`) jest **`large-v3`** (cel: maksymalna i spójna jakość na każdej platformie; użytkownik nadal może ręcznie zmienić model na szybszy w Ustawieniach, a strażnik `LowMemoryError` przed OOM zostaje).
2. **Decyzja 2A (Czyszczenie starych pakietów i modeli - zaktualizowana pod `S2B` Opcja 1):** Instalator i aktualizator usuwają paczki `nvidia-*` / `torch` na komputerach bez NVIDIA; lekką paczkę `faster-whisper` (+ `ctranslate2` + `av<19`, ok. 60 MB, bez `nvidia-*`) zostawiamy i instalujemy również na `VulkanGpu` jako zapasowy silnik CPU (`cpu_fw` przy awarii Vulkana), a usuwamy wyłącznie na `Apple Silicon MLX`. Nieużywane modele `faster-whisper` z dysku (`models/models--Systran--faster-whisper-*`, `models--mobiuslabsgmbh--*`) czyścimy wyłącznie jednorazowo przy migracji ze starego silnika (`< 4.2.0`) na `Apple Silicon MLX` oraz `VulkanGpu` (na `VulkanGpu` po ewentualnej awarii Vulkana model `cpu_fw` jest pobierany leniwie i już nieusuwany przy kolejnych aktualizacjach `4.2.x`; nigdy nie ruszamy modeli na `StandardCpu` ani `.bws`, `settings.json`, `user.json`).
3. **Decyzja 3A (Pre-download modeli - zaktualizowana pod `S2B`):** Podczas instalacji i aktualizacji domyślnie pobierany jest model **`large-v3`** we właściwym formacie dla wykrytej warstwy sprzętowej (`faster-whisper` dla `NvidiaCuda`/`StandardCpu`, pełny `ggml-large-v3.bin` FP16 3,1 GB dla dedykowanego `VulkanGpu`, `mlx-community/whisper-large-v3-mlx` dla `AppleSilicon`) + oba ONNX alignery (`wav2vec2-base` EN ~95 MB + `mms-300m` non-EN ~317 MB) + Silero VAD (~1,25 MB) z widocznym paskiem postępu i rozmiarem, z przyciskiem „Pomiń (pobierz przy pierwszym użyciu)” oraz miękkim ostrzeżeniem przy braku sieci/miejsca (nie przerywa instalacji aplikacji).
4. **Decyzja 4A (Słabe/zintegrowane GPU i parytet jakości - rozszerzona w `S2B`):** Jednolita klasyfikacja sprzętu zarówno w instalatorze/aktualizatorze (`engine.rs`, `setup.py`, `updater.py`, `self_heal.py`), jak i w runtime (`wcpp_backend.py`): stare i zintegrowane GPU (m.in. `AMD Radeon Vega` / APU `Radeon(TM) Graphics`, `AMD Radeon HD`/`R2`-`R9`/stare GCN, `Intel HD`/`UHD`/stare `Iris` non-Arc, renderery programowe oraz iGPU z `<= 8 GB` RAM) są już podczas instalacji traktowane jako `StandardCpu` -> dostają lekki `faster-whisper` CPU (`ctranslate2`, `int8`, zero paczek NVIDIA/CUDA/PyTorch) i nie instalują `whisper.cpp` Vulkan. Nowoczesne dedykowane GPU AMD/Intel (`RX`, `Radeon Pro`, `Intel Arc`) dostają `wcpp_vulkan` z pełnym `ggml-large-v3.bin` (FP16; mniejsze modele `q8_0`) i flagą `-nfa` + automatyczny fallback na CPU przy awarii.
5. **Decyzja 5A (Kanał Beta / Pre-release):** W Ustawieniach przełącznik „Powiadamiaj też o wersjach beta” domyślnie WYŁĄCZONY dla użytkowników stabilnych; jeśli jednak użytkownik już korzysta z wersji `-beta`, program i tak informuje o nowszych betach i o finalnym `4.2.0` (a po przejściu na stabilne `4.2.0` wraca do kanału stabilnego, chyba że włączy przełącznik).
6. **Decyzja 6A (Kolejka renderu DaVinci Resolve):** Usuwać wyłącznie własne tymczasowe zadanie BadWords (`DeleteRenderJob(job_id)`), nigdy nie wywoływać `DeleteAllRenderJobs()` kasującego kolejkę montażysty.
7. **Decyzja 7A (Intel Mac `x86_64`):** Naprawić ścieżkę dla starszych Intel Mac (bezpieczne utrzymanie CPU `faster-whisper` lub kompatybilnej binarki `x86_64`, bez ruszania Apple Silicon MLX).

---

## Checklista postępu stabilizacji (`S0` - `S8`)

- [x] **S0** - Higiena plików kontekstowych agenta (`DEV_STATE.md`, `PO_STANDARDS.md`, korekta statusu Sekcji 12 w `CEMENTED.md`)
- [x] **S1A** - Krytyczne crashe ASR v2, UTF-8/charmap, `.lock`, deadlock `stdout`, nazwy języków, non-ASCII `cwd`, sonda ONNX, procesy zombie *(`#007`, `#010`, `#011`, `#012`)*
- [x] **S1B** - Wydajność CPU (`-t` bez `psutil`, `-nlp`), Vulkan->CPU fallback i stare iGPU (`4A`), domyślny model `large-v3` vs `large-v3-turbo` (`1A`), strumieniowy Silero VAD, 100% ciszy, `O(N^2)`
- [x] **S2** - Responsywność aplikacji (start, ~6 FPS fali -> 60-144 FPS, cache SVG, 10x sortowanie, ukryty podgląd wideo, FLAC cache, atomowe `.npz`), wyśrodkowanie/skalowanie dolnego paska odtwarzania (Video/Timeline na prawo), miękkie `Keep centered` na transkrypcie, CSS `#ObjectName`, `Cmd`/`Option` macOS *(`.npz` z `#008`/`#009`)*
- [x] **S2B** - Parytet jakości ASR v2 między platformami: `cpu_fw` (`faster-whisper` CPU `int8` bez CUDA) na CPU i słabych/zintegrowanych GPU już od instalacji, `ggml-large-v3.bin` (FP16) / `q8_0` + `-nfa`/`-sow` na dedykowanych GPU `wcpp_vulkan`, wszędzie domyślny `large-v3` (`1A`), wątki ONNX pod rdzenie fizyczne, ostrzeżenie CPU-only w Ustawieniach
- [x] **S3** - Edytor tekstu, `Analyze (Standalone & Compare)`, Undo/Redo, kompatybilność `.bws` z `4.1.x` i izolacja sesji
- [x] **S4** - Logika cięcia ciszy (końcówka osi + edge-case sąsiedztwa z ochroną kłódek) i Eksport plikowy (Stereo -> 2x Mono + `.ogg -> .wav` w `QThread`)
- [x] **S5** - DaVinci Resolve: Proxy 360p (prawdziwy preset wideo, `ExportVideo=True`, `DeleteRenderJob` - `6A`) i stabilność mostka Lua (macOS + Windows + Free 21.1+) *(`#008`, `#009`, `#013`)*
- [x] **S6A** - Spójna migracja ASR v2 ze wszystkich 4 ścieżek, VC++ `>= 14.40`, pin `PySide6` na macOS `< 14.4`, czyszczenie starych pakietów/modeli (`2A`), biała lista `setup.py`, pre-download modeli (`3A`) i status modelu w Ustawieniach *(`#007`, `#010`, `#011`, `#012`, `#014`)* - **Zamknięte 2026-12-02 w S8: kompilacja i testy `installer` na Windows `x86_64` potwierdzone w GitHub Actions (`installer_test.yml` run `46885536906` / `build-installer.yml` run `46885536518` PASS), aktualizacja `< 4.2.0 -> 4.2.0` + brak okna Naprawy potwierdzone na żywo w VM `badwords-linux-kde`; na `badwords-win11` port SSH jest otwarty, pozostaje końcowa checklista ręczna PO.**
- [x] **S6B** - Kanał Beta/Pre-release (`5A`), blokada prerelease w GitHub Actions i `sync_website_release.py`, wsparcie Intel Mac (`7A`), sprzątanie martwych resztek
- [x] **S8** - Finalne naprawy (`#015`, `#016`, desync dźwięku z osią czasu, globalne spowolnienia i freeze UI w Ustawieniach/Analizie) i zacementowanie `4.2.0` (256/256 Python, 35/35 Cargo, `# INVARIANT:`, VM `badwords-linux-kde` PASS, `#007`-`#016` przeniesione do `raport/resolved/`, Sekcja 12 `CEMENTED.md`, `release_notes.json`, `CHANGELOG.md`, wersja `4.2.0`)

---

## Mapa wszystkich 10 otwartych raportów (`raport/open/`)

| Raport | Wersja / OS | Skrót przyczyny | Sesja naprawcza | Zamknięcie |
| :--- | :--- | :--- | :--- | :--- |
| **`#007`** | `4.2.0-beta` / Win10 AMD | `charmap` (`0x88`) przy pobieraniu `whisper.cpp` + rejestracja starych DLL NVIDIA bez karty NVIDIA | **S1A** + **S6A** | **S8** |
| **`#008`** | `4.2.0-beta` / macOS M2 | Brak `Ack` mostka na `GetTimelineInfo` (kasowanie `request.lua` + ignorowanie `SavePrefs()==false`) + uszkodzony cache fali `.npz` | **S5** + **S2** | **S8** |
| **`#009`** | `4.2.0-beta` / macOS M2 | Dublowane `GetTimelineInfo` 1 ms po `refresh_context()` + uszkodzony cache `.npz` | **S5** + **S2** | **S8** |
| **`#010`** | `4.2.0-beta` / Win11 Intel | `charmap` (`0x88`) + osierocony `fw_downloader.py` blokujący `.lock` + brak pakietów z v4.1.x instalatora | **S1A** + **S6A** | **S8** |
| **`#011`** | `4.2.0-beta` / Win11 Intel | `0xC0000005` przy pierwszym ładowaniu `onnxruntime` (Silero VAD) przez stare `msvcp140.dll < 14.40` + brak sondy ONNX + abort `0xC0000409` przy zamykaniu | **S1A** + **S6A** | **S8** |
| **`#012`** | `4.2.0-beta` / Win11 Intel | `charmap` (`0x88`) przy pobieraniu `tiny` + okno Naprawy po aktualizacji starym instalatorem | **S1A** + **S6A** | **S8** |
| **`#013`** | `4.1.2` / Win11 NVIDIA | Timeout mostka (`GetDirectAudioInfo`/`GetTimelineStructure`) + crash `export_source_drt` (`NoneType.GetTimelineCount` w trybie Bridge) | **S5** *(poboczne S2)* | **S8** |
| **`#014`** | `4.1.2` / macOS 14.2 arm64 | `PySide6` (Qt 6.10+) skompilowane pod macOS `14.4+` (`_os_sync_wait_on_address`) wysypuje się na starcie na macOS `14.2`; `setup.py` sprawdził tylko `find_spec` zamiast realnego importu; dodatkowo `mac-setup.sh` pobrał `setup.py` z `main` (4.2.0) przy instalacji `4.1.2` | **S6A** (+ **S6B** tag w `.sh`) | **S8** |
| **`#015`** | `4.2.0-beta` / macOS arm64 | Crash startowy w `main.py:302` (`RuntimeError: libshiboken: Please destroy the QApplication singleton before creating a new QApplication instance`) podczas inicjalizacji okna/aplikacji | **S8** | **S8** |
| **`#016`** | `4.2.0-beta` / Win11 AMD64 | `UnicodeDecodeError: 'charmap' codec can't decode byte 0x81` w `audio_engine.py:199` (`extract_and_concat_source_audio` używa `text=True` bez `encoding="utf-8", errors="replace"`) | **S8** | **S8** |

---

## Szczegółowy plan sesji i gotowe mikro-prompty

### S0. Higiena plików kontekstowych agenta (odchudzenie przed pracą roboczą)

- **Cel:** Zredukowanie rozmiaru `docs/DEV_STATE.md` (z 72 KB do ~12-15 KB) przez zarchiwizowanie starej historii kamieni milowych 1-22, oczyszczenie powielonych ścian tekstu w `docs/PO_STANDARDS.md`, skorygowanie statusu Sekcji 12 w `docs/CEMENTED.md` na `BETA (STABILIZATION IN PROGRESS)` oraz utrzymanie `.agents/rules/architecture.md` i `.agents/rules/lessons_and_standards.md` wyraźnie poniżej 4000 znaków - **bez utraty ani jednego `# INVARIANT:`**.
- **Zakres plików:** `docs/DEV_STATE.md`, `docs/archive/DEV_STATE_HISTORY_v4_1.md` (nowy), `docs/PO_STANDARDS.md`, `docs/CEMENTED.md` (wyłącznie status Sekcji 12), kontrola rozmiaru `.agents/rules/*.md`.
- **Ryzyka regresji:** Przypadkowe usunięcie aktywnego niezmiennika lub zasady PO - wymagane sprawdzenie 1:1 przed zapisem.
- **Definition of Done:** `docs/DEV_STATE.md < 18 KB`, `docs/PO_STANDARDS.md` zwięzły i bez powtórzeń z `CEMENTED.md`, Sekcja 12 oznaczona jako `BETA (STABILIZATION IN PROGRESS)`, oba pliki `.agents/rules/*.md < 3900` znaków, zero długich myślników (`-` tylko ASCII), wszystkie testy bez zmian.

**Mikro-prompt do wklejenia (Sesja S0):**
```text
Realizujemy Sesję S0 z docs/STABILIZATION_420_PLAN.md: Higiena plików kontekstowych agenta.

ZASADY:
- Przeczytaj najpierw docs/DEV_STATE.md, docs/PO_STANDARDS.md, docs/CEMENTED.md oraz .agents/rules/architecture.md i .agents/rules/lessons_and_standards.md.
- Opt-out dla tej sesji: NIE twórz devloga na Reddit i NIE przenoś plików z raport/open/ (to sesja wyłącznie dokumentacyjna).
- NIE edytuj żadnego kodu źródłowego ani testów.
- Używaj wyłącznie zwykłego myślnika ASCII `-` (zero długich myślników).

ZAKRES ZMIAN:
1. Przenieś historyczny dziennik kamieni milowych (punkty 1-22 z Sekcji 4 docs/DEV_STATE.md) do nowego pliku docs/archive/DEV_STATE_HISTORY_v4_1.md, a w docs/DEV_STATE.md zostaw zwięzły, czytelny aktualny stan (pozycja na planie stabilizacji S0-S8, skrócona macierz testów, link do archiwum i następne kroki; cel < 18 KB).
2. Odchudź docs/PO_STANDARDS.md ze ścian tekstu powielających treść docs/CEMENTED.md, zachowując 100% aktywnych zasad PO i standardów weryfikacji.
3. W docs/CEMENTED.md zmień status Sekcji 12 z "CEMENTED" na "BETA (STABILIZATION IN PROGRESS - see docs/STABILIZATION_420_PLAN.md)" bez usuwania jej niezmienników.
4. Zweryfikuj przez `wc -c`, że oba pliki .agents/rules/*.md są wyraźnie poniżej 4000 znaków i nie straciły żadnych niezmienników.
5. Odhacz Sesję S0 jako `[x]` w docs/STABILIZATION_420_PLAN.md.
6. Odpowiedz po polsku prostym językiem: ile KB oszczędziliśmy i potwierdź, że żaden `# INVARIANT:` nie został utracony.
```

---

### S1A. Krytyczne crashe ASR v2, UTF-8/charmap, `.lock`, deadlock `stdout`, języki, non-ASCII, sonda ONNX i procesy zombie

- **Cel:** Usunięcie wszystkich twardych awarii pobierania i uruchamiania ASR v2: błędu `charmap`/`0x88` na polskim Windows, osieroconego `fw_downloader.py` blokującego `.lock`, deadlocka potoku `stdout` w `whisper-server.exe`, zwracania pełnych nazw języków (`"english"`/`"polish"`) w trybie Auto, crasha `whisper-server.exe` na ścieżkach non-ASCII (`C:\Users\uczeń\...`), twardego crasha `0xC0000005` przy pierwszym ładowaniu `onnxruntime` (bezpieczna sonda ONNX + czysty fallback na VAD energetyczny i `+133 ms`), brakującego SSL `certifi` w fallbacku HTTPS, literówki `self.ffmpeg_path` oraz osieroconych procesów zombie `whisper-server.exe` i abortu `0xC0000409` przy zamykaniu okna.
- **Zakres plików:** `src/engine/transcription.py`, `src/engine/wcpp_backend.py`, `src/engine/asr_v2.py`, `src/engine/audio_engine.py`, `src/handlers/analysis_worker.py`, `src/gui/main_window.py` (tylko anulowanie/zamykanie `_analysis_worker` w `closeEvent`).
- **Przypisane raporty:** `#007`, `#010`, `#011`, `#012` (część silnikowa).
- **Ryzyka regresji:** Zepsucie `cuda_fw`, `mlx` albo niezmiennika `0.0s` offsetu dla `meta_asr_version == 2`.
- **Definition of Done:** Nowe testy regresyjne w `tests/` (dekodowanie UTF-8/0x88 + sprzątanie procesu potomnego, drenaż `stdout` > 16 KB bez blokady, mapowanie `"english"`/`"polish"` -> `"en"`/`"pl"`, ścieżki non-ASCII przez `cwd`, sonda ONNX z fallbackiem, anulowanie i czyste zabijanie podprocesu), `run_tests.py` PASS, weryfikacja w `badwords-win11` (pobieranie + transkrypcja z polską ścieżką).

**Mikro-prompt do wklejenia (Sesja S1A):**
```text
Realizujemy Sesję S1A z docs/STABILIZATION_420_PLAN.md: Krytyczne crashe ASR v2, UTF-8/charmap, .lock, deadlock stdout, języki, non-ASCII, sonda ONNX i procesy zombie.

ZASADY:
- Przeczytaj docs/DEV_STATE.md, raport/open/ (szczególnie #007, #010, #011, #012 - NIE przenoś ich jeszcze do resolved/, zamkniemy je zbiorczo po S6A w S8, ale opisz ich stan w odpowiedzi) oraz odpowiednie fragmenty wskazanych plików.
- NIE ruszaj wydajności CPU/iGPU z S1B ani instalatora z S6A.
- Używaj wyłącznie `-` (zero długich myślników).

DO WDROŻENIA:
1. `src/engine/transcription.py` (`download_whisper_model_interactive`):
   - Dodaj `encoding="utf-8", errors="replace"` do `subprocess.Popen` i usuń wymuszanie `FakeTTY` / `HF_HUB_DISABLE_PROGRESS_BARS="0"` jeśli generuje surowe znaki blokowe psujące parser; zapewnij czysty, bezpieczny pasek postępu.
   - W `except` / `finally` oraz przy anulowaniu gwarantowanie zamykaj `stdout`, wywołuj `terminate()` -> `wait()` -> `kill()` na `fw_downloader.py`, aby nie zostawał osierocony `pythonw.exe` trzymający `.lock`.
   - Napraw `getattr(self, "ffmpeg_path", ...)` -> `self.ffmpeg_cmd` (w `AudioEngine` pole nazywa się `ffmpeg_cmd`).
2. `src/engine/wcpp_backend.py` i `src/engine/asr_v2.py`:
   - W `WhisperCppServer.start()` dodaj wątek w tle `_drain_stdout` czytający `stdout` do ograniczonego `collections.deque` (koniec deadlocka 4 KB na Windows i 64 KB na Linux) i logujący ogon przy błędzie/timeoucie.
   - Normalizuj pełne nazwy języków z `whisper-server` (`"english"` -> `"en"`, `"polish"` -> `"pl"`, pełna mapa ISO-639-1) zanim trafią do `resolve_aligner_spec`, `expand_digits_and_romanize_for_ctc` i `meta_language`.
   - Fallback HTTPS w `ensure_wcpp_model_file` i `ensure_onnx_aligner_model` ma łapać wszystkie wyjątki HF (nie tylko `ImportError`), używać kontekstu SSL z `certifi.where()` i sprzątać `.part` przy przerwaniu.
   - Uruchamiaj `whisper-server.exe` z `cwd=os.path.dirname(model_path)` i argumentem `-m <sama_nazwa_pliku_ASCII>` (plus bezpieczne `get_short_path` dla ścieżek pomocniczych), aby całkowicie obejść bug `std::codecvt_utf8` w `whisper.cpp` na dyskach Windows bez 8.3 i z polskimi znakami w ścieżce (np. `C:\Users\uczeń\...`). Dodaj `encoding="utf-8", errors="replace"` do wywołań `subprocess.run` dla FFmpeg/ffprobe w `audio_engine.py`.
   - Dodaj szybką, cache'owaną sondę zdrowia `onnxruntime` w krótkim podprocesie przed pierwszym ładowaniem Silero VAD / ONNX alignera (chroni przed natywnym `0xC0000005` z `#011` i pozwala na czysty fallback na `_energy_vad_timestamps` + `+133 ms` + log z informacją o VC++ 2022) oraz wycisz spam tqdm przy `ensure_onnx_aligner_model` w `audio_engine.py`.
   - W `asr_v2.py:654` zabezpiecz ostatni fallback `from faster_whisper.audio import decode_audio` przed `ImportError` na maszynach bez NVIDIA.
3. Procesy zombie i zamykanie:
   - Dodaj realne anulowanie w `AnalysisWorker` + rejestrację/zabijanie aktywnego procesu `fw_runner` i `whisper-server` (w tym Windows Job Object / parent watchdog) oraz czyste zatrzymywanie `_analysis_worker` i `_proxy_worker` w `MainWindow.closeEvent()` (eliminuje abort Qt `0xC0000409` z `#011`).

WERYFIKACJA:
- Dodaj testy regresyjne w `tests/` dla każdego punktu (w tym realny subproces ze znakami UTF-8 `0x88`, drenaż > 16 KB stdout, mapowanie języków, non-ASCII `cwd`, symulowany crash sondy ONNX -> fallback, czyste zabijanie podprocesu).
- Uruchom `python3 run_tests.py`, `python3 -m compileall src`, import GUI offscreen oraz sprawdź działanie na `badwords-win11` (w tym ścieżka z polskim znakiem).
- Zaktualizuj `docs/DEV_STATE.md`, odhacz `S1A` w `docs/STABILIZATION_420_PLAN.md`, zsynchronizuj `/mnt/dump/BadWords FILES/` i przygotuj krótki devlog zgodnie ze skillem `reddit-devlog`.
```

---

### S1B. Wydajność CPU (`-t`/`-nlp`), Vulkan->CPU fallback, stare iGPU (`4A`), domyślny model (`1A`) i długie/ciche nagrania

- **Cel:** Przyspieszenie transkrypcji CPU na procesorach takich jak Intel Core i5-6500 (4c/4t) poprzez naprawę błędu `-t 1` (brak `psutil`), dodanie `-nlp` (usunięcie podwójnego enkodera), automatyczny wybór szybszego `large-v3-turbo` na samym CPU / starym iGPU / `<= 8 GB` RAM (`1A`), blokadę starych integr Intel HD 400-630 + realną sondę Vulkana + retry `wcpp_vulkan -> wcpp_cpu` (`4A`), usunięcie zbędnego `nvidia-smi`, strumieniowe przetwarzanie Silero VAD na 4-godzinnych plikach, bezpieczne dzielenie 100% ciszy i usunięcie kwadratowej złożoności $O(N^2)$ w strumieniowaniu.
- **Zakres plików:** `src/osdoc.py` (wykrywanie fizycznych rdzeni CPU bez `psutil`), `src/engine/wcpp_backend.py`, `src/engine/asr_v2.py`, `src/engine/transcription.py`, `src/engine/audio_engine.py`, `src/config/settings_defaults.py` (jeśli potrzebny helper domyślnego modelu per-sprzęt).
- **Ryzyka regresji:** Zachowanie pełnej jakości `large-v3` na GPU (`CUDA` / `MLX` / nowoczesny `Vulkan` z > 8 GB RAM) i niepsucie ręcznego wyboru modelu przez użytkownika w Ustawieniach.
- **Definition of Done:** Testy regresyjne (4c/4t CPU bez `psutil` -> `threads=4` dla `whisper-server`, obecność `-nlp`, retry `wcpp_vulkan -> wcpp_cpu` + `use_dtw_flag`, czarna lista Intel HD 530, `large-v3` na GPU vs `large-v3-turbo` na CPU/`<=8 GB` RAM, 100% cisza 1h podzielona lub pusta bez OOM, strumieniowy Silero VAD, brak `nvidia-smi` dla `wcpp_vulkan`), `run_tests.py` PASS + gotowy skrypt/komenda krótkiego benchmarku na i5-6500.

**Mikro-prompt do wklejenia (Sesja S1B):**
```text
Realizujemy Sesję S1B z docs/STABILIZATION_420_PLAN.md: Wydajność CPU (-t/-nlp), Vulkan->CPU fallback, stare iGPU (Decyzja 4A), domyślny model pod sprzęt/RAM (Decyzja 1A) oraz stabilność na 100% ciszy i 4h nagraniach.

ZASADY:
- Przeczytaj docs/DEV_STATE.md oraz docs/STABILIZATION_420_PLAN.md (Sekcja S1B i decyzje 1A, 4A).
- Sprawdź raport/open/ (opisz krótko stan otwartych błędów w odpowiedzi, nie przenoś jeszcze do resolved/).
- Używaj wyłącznie `-` (zero długich myślników).

DO WDROŻENIA:
1. Prawdziwa liczba rdzeni fizycznych bez `psutil` (`src/osdoc.py`):
   - Na Windows pobierz fizyczne rdzenie przez Win32 API (`GetLogicalProcessorInformationEx` przez `ctypes`), na Linux przez `/sys/devices/system/cpu/cpu*/topology/core_id`, na macOS przez `sysctl -n hw.physicalcpu` (fallback na logiczne bez dzielenia na ślepo dla małych CPU bez HT).
   - Dla jednoworkerowego `whisper-server` (`wcpp_cpu`/`wcpp_vulkan`) przekazuj pełną efektywną pulę wątków (np. 4 wątki na 4c/4t i5-6500 zamiast `-t 1`!).
2. Koniec podwójnego enkodera (`src/engine/wcpp_backend.py`):
   - Przekazuj `-nlp` (`--no-language-probabilities`) do `whisper-server`, gdy język jest znany (a w trybie Auto wykrywaj tylko gdy trzeba, bez dublowania enkodera na każdym chunku).
3. Stare iGPU + Vulkan->CPU fallback (`Decyzja 4A`):
   - Dodaj bezpieczną czarną listę starych integr (np. Intel HD Graphics 400-630, stare GCN) kierującą od razu na `wcpp_cpu` + krótką, cache'owaną sondę Vulkana.
   - Dodaj automatyczny retry na poziomie runnera w `transcription.py`: gdy `wcpp_vulkan` (lub `mlx`) zakończy się błędem, automatycznie ponów na `wcpp_cpu` (przekazując także `use_dtw_flag` w `asr_v2.py` przy fallbacku w trakcie inferencji).
   - Nie uruchamiaj równoległego `ThreadPoolExecutor` ONNX podczas pracy iGPU (tylko na dedykowanych GPU) i nie wywołuj `nvidia-smi` w `audio_engine.py`, gdy backend != `cuda_fw`.
4. Domyślny model pod sprzęt i niski RAM (`Decyzja 1A`):
   - Dodaj wspólny helper wyboru zalecanego domyślnego modelu (używany gdy użytkownik nie wybrał ręcznie innego modelu i reużywany później przez S6A): `large-v3` na `cuda_fw`, `mlx`, nowoczesnym `wcpp_vulkan` (> 8 GB RAM); `large-v3-turbo` na `wcpp_cpu`, starym iGPU lub przy `<= 8 GB` RAM. Przy krytycznie niskim wolnym RAM przed załadowaniem dużego modelu loguj i wyświetl czytelny komunikat zamiast cichego OOM.
5. Skrajne długości (100% ciszy i 4h nagrania):
   - W `build_silero_vad_chunks` dla 100% ciszy nie zwracaj jednego wielogodzinnego chunka (zwróć pustą listę lub podziel <= 22s).
   - Przetwarzaj `SileroVadOnnx.speech_probs` paczkami bez alokowania całej tablicy `(450000, 576)` (1 GB RAM) naraz oraz usuń ponowne przeliczanie całej listy słów (`O(N^2)`) przy każdym chunku w `audio_engine.py:on_whisper_chunk`.

WERYFIKACJA:
- Dodaj testy regresyjne w `tests/` dla każdego punktu (w tym symulacja 4c/4t CPU bez `psutil`, flagi `-nlp`, czarnej listy Intel HD 530, fallbacku `wcpp_vulkan -> wcpp_cpu`, polityki `large-v3` vs `large-v3-turbo`, 100% ciszy i pamięci Silero VAD).
- Uruchom `python3 run_tests.py`, `python3 -m compileall src`, import GUI offscreen.
- Zaktualizuj `docs/DEV_STATE.md`, odhacz `S1B` w `docs/STABILIZATION_420_PLAN.md`, zsynchronizuj `/mnt/dump/BadWords FILES/` i przygotuj krótki devlog `reddit-devlog`.
```

---

### S2. Responsywność całej aplikacji, płynność osi 60-144 FPS, układ dolnego paska odtwarzania, miękkie `Keep centered` i atomowe `.npz`

- **Cel:** Przywrócenie błyskawicznego startu i płynności 60-144 FPS w całej aplikacji (usunięcie `nvidia-smi` przed splashem, podwójnego 1,5 s timeoutu mostka, 132 ms skanu `QMediaDevices`, 8x `os.fsync` przy starcie, ~6 FPS w `_collect_word_handles`, braku cache ikon SVG, 10x sortowania cięć na klatkę, dekodowania 1080p/4K w CPU przy schowanym podglądzie wideo, lawiny FFmpeg FLAC co 3 s w autozapisie oraz uszkodzonego `.npz`), wyrównanie i prawdziwe wyśrodkowanie dolnego paska odtwarzania w całym zakresie `75%-200%` (przeniesienie przycisków Video i Timeline na prawą stronę doku), uspokojenie zbyt zaborczego `Keep centered` na transkrypcie (spójność z Catch-Playhead, zero wyrywania scrolla i migotania) oraz domknięcie drobnych usterek skalowania/CSS/macOS `Cmd`.
- **Zakres plików:** `src/startup/self_heal.py` (usunięcie bezwarunkowego `nvidia-smi`), `src/api/resolve_handler.py` (guard procesu przed pingiem), `src/gui/main_window.py` (`_bind_prefs`, `_preload_settings`, `_rebuild_segments_and_refresh_editor`, `resizeEvent`, `eventFilter`), `src/gui/components/waveform_timeline.py`, `src/gui/components/audio_preview.py`, `src/gui/components/video_preview.py`, `src/gui/utils.py`, `src/engine/waveform.py`, `src/handlers/autosave_manager.py`, `src/engine/preferences.py`, `src/gui/panels/assembly_panel.py`, `src/gui/widgets/buttons.py`, `src/osdoc.py` (cache `get_ffmpeg_cmd`, brak zbędnego zapisu przy niezmienionych prefach).
- **Przypisane raporty:** Część `.npz` z `#008`/`#009` oraz wielokrotne `save_all_prefs`/FLAC z `#008`/`#013`.
- **Ryzyka regresji:** Naruszenie zacementowanego skalowania `75%-200%` (Sekcja 9), motywu/palety (Sekcja 10), lub synchronizacji karaoke/kłódek na osi.
- **Definition of Done:** Pomiar automatyczny: `_collect_word_handles` na 4500 słowach `< 2 ms/klatkę` (zarówno `Word cuts` ON jak i OFF), `get_vector_pixmap` z cache `< 0,05 ms`, `MainWindow.__init__` `<= 1` zapis dyskowy, testy atomowego `.npz` i miękkiego `Keep centered`; obowiązkowe zrzuty PNG dolnego paska odtwarzania w `75%`, `100%`, `150%`, `200%` i na węższym ekranie `1280x720` obejrzane przez `read_file`; test w `badwords-linux-kde`.

**Mikro-prompt do wklejenia (Sesja S2):**
```text
Realizujemy Sesję S2 z docs/STABILIZATION_420_PLAN.md: Responsywność całej aplikacji, 60-144 FPS na wykresie fali, wyśrodkowanie i skalowanie dolnego paska odtwarzania, miękkie Keep centered na transkrypcie oraz atomowe .npz.

ZASADY:
- Przeczytaj docs/DEV_STATE.md oraz docs/STABILIZATION_420_PLAN.md (Sekcja S2).
- Sprawdź raport/open/ (szczególnie wpisy .npz w #008/#009 oraz logi startowe/FLAC w #008/#013; nie przenoś jeszcze raportów do resolved/).
- Zachowaj wszystkie niezmienniki Sekcji 4, 9, 10 i 11 z docs/CEMENTED.md (neutralna paleta #191919/#151515, zero QToolTip, FS_PX(), brak emoji, wyłącznie `-`).

DO WDROŻENIA:
1. Szybki start:
   - `self_heal.py`: nie uruchamiaj `nvidia-smi` przed `BootSplash`, jeśli nie brakuje pakietów wymagających oceny GPU.
   - `resolve_handler.py` & `main_window.py`: przywróć szybki check działającego procesu Resolve przed startowym pingiem mostka (usuń 3 s pustego czekania przy wyłączonym Resolve).
   - `audio_preview.py`: w trybie `"auto"` używaj `defaultAudioOutput()` bez pełnego `audioOutputs()` na starcie ani przy każdym Play; cache'uj listę urządzeń i odświeżaj ją wyłącznie na sygnale `audioOutputsChanged`.
   - `main_window.py` & `osdoc.py`: zablokuj sygnały podczas `_bind_prefs()`, pomiń zapis jeśli preferencje się nie zmieniły, odłóż budowanie 9 zakładek `SettingsDialog` na moment otwarcia Ustawień (bez ciężkiego preloadu 200 ms po starcie), dodaj cache `get_ffmpeg_cmd()` i usuń odwołania do brakującej rodziny czcionek `"Monospace"`.
2. Płynność 60-144 FPS i dysk w tle:
   - `waveform_timeline.py`: przytnij `_collect_word_handles()` (i pętlę przy `Word cuts` OFF) dokładnie do widocznego okna czasu `[t_start, t_end]` (wyszukiwanie binarne zamiast skanu całego filmu).
   - `gui/utils.py`: dodaj pamięć podręczną (LRU/cache z limitem) w `get_vector_pixmap()` / `render_svg_pixmap()` i renderuj ikony wektorowe w docelowym `config.S(size)` (ostre przy 150%-200%).
   - `audio_preview.py`: cache'uj posortowane przedziały cięć i czas końcowy (odświeżaj przy zmianie segmentów zamiast 10x na klatkę), aktualizuj tekst zegarów/suwaka wyłącznie przy zmianie wartości i użyj wyszukiwania binarnego w `_update_highlight_at_time()`.
   - `video_preview.py`: w `_VideoCanvasWidget._on_frame_changed()` sprawdź `if not self.isVisible(): return` przed `frame.toImage()`.
   - `main_window.py`: usuń podwójne przeliczanie cięć w `_rebuild_segments_and_refresh_editor()`, zbędny `adjustSize()` przy ukrytym doku w `resizeEvent()` i powtarzane importy w `eventFilter()`.
   - `autosave_manager.py` & `preferences.py`: cache'uj zakodowany plik `_bws_preview.flac` dla niezmienionego WAV w trakcie sesji (koniec przekodowywania całego filmu co 3 s!) i dodaj blokadę współbieżności, aby nie nakładały się równoległe wątki zapisu.
   - `waveform.py` & `waveform_timeline.py`: atomowy zapis `.npz` (zapis do otwartego pliku `.tmp` + `os.replace`, z samoleczeniem uszkodzonego pliku) oraz brak uruchamiania drugiego `WaveformWorker`, gdy pierwszy już liczy to samo audio.
3. Wygląd, wyśrodkowanie i skalowanie dolnego paska odtwarzania (`audio_preview.py`):
   - Przenieś przyciski `btn_toggle_video` i `btn_toggle_timeline` z lewej strony na prawą stronę doku (zrównoważenie lewej i prawej sekcji).
   - Popraw układ i politykę rozmiarów (bez sztywnego wypychania środka na węższych ekranach), tak aby blok Play/Pause + pasek postępu był symetrycznie i dokładnie wyśrodkowany w całym zakresie skal `75%-200%` oraz na mniejszych ekranach (np. `1280x720`).
   - Zapisuj `timeline_dock_height` i `timeline_track_height` w jednostkach niezależnych od skali, popraw `config.S(44)` w `waveform_timeline.py`, napraw CSS bez `#ObjectName` w `assembly_panel.py` i wyświetlaj `Cmd`/`Option` na macOS w `buttons.py`/`audio_preview.py`/`waveform_timeline.py`.
4. Miękkie `Keep centered` na transkrypcie (`audio_preview.py`, `transcription_canvas.py` / `main_window.py`):
   - Nie wywołuj `_center_current_word()` na każdym 16 ms tiku, gdy aktywne słowo się nie zmieniło; usuń podwójne przewijanie (`ensureVisible` + natychmiastowe `vbar.setValue` powodujące migotanie!).
   - Dopasuj logikę do Catch-Playhead z osi czasu: ręczne przewinięcie kółkiem myszy lub paskiem natychmiast pauzuje podążanie transkryptu bez wyrywania ekranu użytkownikowi, a podążanie wznawia się miękko po kliknięciu Play, jawnym skoku/kliknięciu słowa, ponownym włączeniu `Keep centered` lub gdy aktywne słowo samo naturalnie wróci w bezpieczną strefę widoku (albo użytkownik wróci scrollem na aktywne słowo).

WERYFIKACJA:
- Napisz testy regresyjne i mikro-benchmark (4500 słów -> `< 2 ms` w `_collect_word_handles`, cache SVG, `<= 1` zapis na starcie, atomowe `.npz`, miękkie `Keep centered` bez walki ze scrollem).
- Wygeneruj zrzuty PNG dolnego doku w `tests/artifacts/` dla skal `75%`, `100%`, `150%`, `200%` oraz szerokości `1280px` i obejrzyj KAŻDY PNG przez `read_file`!
- Uruchom `python3 run_tests.py`, `python3 -m compileall src`, import GUI offscreen oraz sprawdź w `badwords-linux-kde`.
- Zaktualizuj `docs/DEV_STATE.md`, odhacz `S2` w `docs/STABILIZATION_420_PLAN.md`, zsynchronizuj `/mnt/dump/BadWords FILES/` i przygotuj devlog `reddit-devlog` (z angielskimi PNG, bo zmienia się układ dolnego paska!).
```

---

### S2B. Parytet jakości ASR v2 między platformami (`cpu_fw` na CPU i słabych GPU, `ggml-large-v3.bin` FP16 / `q8_0` na dedykowanym Vulkan, wszędzie domyślny `large-v3` i ostrzeżenie CPU-only)

- **Cel:** Zapewnienie jak najbardziej spójnej jakości transkrypcji i Forced Alignmentu między wszystkimi platformami (NVIDIA CUDA, Apple Silicon MLX, dedykowane GPU AMD/Intel Vulkan oraz CPU) bez degradacji jakości z 5-bitowej kwantyzacji `q5_0` i słabych iGPU. Na CPU oraz wszystkich zintegrowanych/starych GPU (w tym `AMD Radeon Vega`, `Radeon HD`/`R2`-`R9`, `Intel HD`/`UHD`/stare `Iris`, iGPU przy `<= 8 GB` RAM) już na etapie instalacji i aktualizacji wybieramy `StandardCpu` z lekkim **`faster-whisper` CPU (`ctranslate2`, `int8`, ZERO `nvidia-*`/CUDA/PyTorch)** zamiast `whisper.cpp`. Na nowoczesnych dedykowanych GPU AMD/Intel (`wcpp_vulkan`) przechodzimy z `q5_0` na pełne **`ggml-large-v3.bin`** (3,1 GB FP16 - na Hugging Face w `ggerganov/whisper.cpp` nie istnieje `ggml-large-v3-q8_0.bin`) oraz `q8_0` dla mniejszych modeli, zachowując spójne flagi dekodowania (`-nf`, `-nth 0.70`, `-lpt -0.85`, `-et 2.60`) + dodając `-nfa` (wyłączenie Flash Attention na Vulkan) i `-sow`. Domyślnym modelem **wszędzie** (także na CPU) staje się `large-v3`, w Ustawieniach pojawia się wyraźna informacja, że tryb CPU-only jest wolny i niezalecany do długich materiałów, a ONNX aligner dostaje wątki dopasowane do rdzeni fizycznych.
- **Zakres plików:** `src/engine/wcpp_backend.py`, `src/engine/asr_v2.py`, `src/engine/transcription.py`, `src/engine/audio_engine.py`, `src/config/settings_defaults.py`, `src/startup/self_heal.py`, `src/startup/env_guard.py`, `installer/src/engine.rs`, `setupfiles/setup.py`, `setupfiles/updater.py`, `src/gui/dialogs/settings_dialog.py`, `src/i18n/*.json` (11 języków), `docs/CEMENTED.md` (Sekcja 12 - nadal `BETA`), `docs/DEV_STATE.md`, `tests/test_s1b_perf_fallback_and_extremes.py`, `tests/test_s2b_asr_parity_and_gpu_routing.py` (nowy).
- **Ryzyka regresji:** Rozjazd klasyfikacji GPU między instalatorem Rust (`engine.rs`), skryptami Python (`setup.py`/`updater.py`/`self_heal.py`) i runtime (`wcpp_backend.py`); przypadkowe zainstalowanie paczek `nvidia-*`/CUDA na komputerach bez NVIDIA; naruszenie parzystości 11 języków `src/i18n/*.json` lub static CRT (`+crt-static`) w Rust; OOM VRAM na dedykowanych kartach 4 GB przy pełnym FP16 `ggml-large-v3.bin`; mylące nazwy kart (`Radeon RX Vega 10/11` to iGPU, `Intel(R) Arc(TM) Graphics` w Core Ultra to iGPU); Linux uznający KAŻDY laptop Intel HD/AMD APU za `VulkanGpu` (sam vendor `0x1002`/`0x8086`); `cpu_fw` używający tylko 33-50% rdzeni przez zbędne workery; aktualizacja testera `4.2.0-beta` bez `faster-whisper` (stary `whisper-server` na dysku).
- **Definition of Done:**
  - Spójna klasyfikacja GPU/iGPU w 4 miejscach (`wcpp_backend.py`, `installer/src/engine.rs`, `setupfiles/setup.py`, `setupfiles/updater.py` + `self_heal.py`): np. `AMD Radeon Vega 8` / `Intel HD 530` / `Radeon R7` / `Radeon HD 6850` -> `StandardCpu` (instaluje lekki `faster-whisper` + `ctranslate2` + `av<19`, ZERO `nvidia-*`, ZERO `whisper-server` Vulkan), natomiast np. `AMD Radeon RX 6700 XT` / `Intel Arc A770` -> `VulkanGpu` (instaluje `whisper-server` Vulkan + pełne `ggml-large-v3.bin` FP16 / `q8_0`).
  - Dedykowane GPU trafia na `VulkanGpu` WYŁĄCZNIE przy `>= 6 GB` VRAM (RX 6500 XT 4GB, RX 6400, RX 570 4GB, Arc A310 -> `StandardCpu`; nieznany VRAM -> `StandardCpu`), a wspólna tablica nazw kart (`Radeon RX Vega 11`, `Radeon 780M`, `Intel(R) Arc(TM) Graphics`, `Intel HD 530`, `Intel UHD 630`, `RX 6500 XT 4GB`, `RX 6600 8GB`, `RX 6700 XT`, `Arc A770 16GB`, `Arc A310 4GB`) daje IDENTYCZNY wynik w Pythonie i w Rust.
  - Linux: klasyfikacja w `engine.rs` i `self_heal.py` opiera się na `vulkaninfo --summary` (`DISCRETE_GPU` + nazwa + VRAM) z awaryjnym `lspci`/`mem_info_vram_total`, a NIE na samym vendorze `0x1002`/`0x8086` ani na obecności plików ICD.
  - Aktualizacja z `4.2.0-beta` na laptopie `StandardCpu` (stary `whisper-server` na dysku, brak `faster-whisper`) DOINSTALOWUJE `faster-whisper` + `av<19`; na `VulkanGpu` instalatory/aktualizatory również zapewniają lekką paczkę `faster-whisper` + `av<19` (bez `nvidia-*` i bez pobierania zapasowego modelu 3 GB na zapas), a `updater.py`/`self_heal.py` nie usuwają `faster-whisper` na `StandardCpu` ani na `VulkanGpu`.
  - Leniwy fallback `wcpp_vulkan` -> `cpu_fw`: gdy Vulkan zawiedzie, aplikacja sprawdza `check_model_exists(..., backend="cpu_fw")` i pobiera model z widocznym statusem + paskiem postępu (z zachowaniem progu `2.2 GB` `LowMemoryError`); przy braku internetu lub błędzie pobierania automatycznie spada na `wcpp_cpu` z posiadanym modelem GGML.
  - `cpu_fw` w ASR v2 działa z `workers = 1` i pełną pulą rdzeni fizycznych minus 1 (test topologii 4c/4t, 6c/12t, 8c/16t).
  - `LowMemoryError` ma progi zależne od backendu dla `large-v3` (`1.2 GB` GPU, `2.2 GB` `cpu_fw`, `3.5 GB` `wcpp_cpu`).
  - `-nfa`/`-sow` dodawane tylko po wykryciu wsparcia w `whisper-server --help` (niewspierana flaga jest pomijana bez błędu startu).
  - `LoopGuard`: `"Dzisiaj pok"` x5 w tempie robota jest wycinany, a ludzki retake x5 z przerwami 1-2 s NIE jest zwijany.
  - Brak jakiegokolwiek `q5_0`/`q5_1` w `WCPP_MODEL_FILES` (`large-v3` -> `ggml-large-v3.bin`, `large-v3-turbo` -> `ggml-large-v3-turbo-q8_0.bin`, `medium` -> `ggml-medium-q8_0.bin`, `small` -> `ggml-small-q8_0.bin`, `base` -> `ggml-base-q8_0.bin`, `tiny` -> `ggml-tiny-q8_0.bin`).
  - W `WhisperCppServer`: zachowane 1:1 flagi parytetu (`-nf`, `-nth 0.70`, `-lpt -0.85`, `-et 2.60`, `temperature=0.0`, `temperature_inc=0.0`), dodane `-nfa` na Vulkan i `-sow` (oraz zweryfikowane `verbose_json` word timestamps).
  - `select_recommended_whisper_model()` zwraca `large-v3` dla każdego backendu i ilości RAM (z zachowaniem `LowMemoryError` i ręcznego wyboru w Ustawieniach).
  - Zlokalizowane w 11 językach ostrzeżenie CPU-only w `Settings -> AI Engine` (zero emoji, ikona SVG, wyłącznie `-`) obejrzane na zrzucie PNG przez `read_file`.
  - Empiryczny test porównawczy na `.dev_workspace/asr_samples/test_pl.ogg` (`cpu_fw` `large-v3` `int8` vs `cuda_fw` `large-v3`) potwierdzający spójną jakość tekstu i Forced Alignmentu.
  - `python3 run_tests.py`, `python3 -m compileall src`, import GUI offscreen, `cd installer && cargo check && cargo test` PASS + weryfikacja w `badwords-win11` VM.

**Mikro-prompt do wklejenia (Sesja S2B):**
```text
Realizujemy Sesję S2B z docs/STABILIZATION_420_PLAN.md: Parytet jakości ASR v2 między platformami (cpu_fw faster-whisper CPU int8 na CPU i słabych/zintegrowanych GPU już od instalacji, ggml-large-v3.bin FP16 / q8_0 + -nfa/-sow na dedykowanych GPU wcpp_vulkan, wszędzie domyślny large-v3, wątki ONNX pod rdzenie fizyczne oraz ostrzeżenie CPU-only w Ustawieniach).

ZASADY:
- Przeczytaj najpierw docs/DEV_STATE.md, docs/STABILIZATION_420_PLAN.md (Sekcja S2B oraz zaktualizowane Decyzje 1A, 2A, 3A, 4A), docs/CEMENTED.md (Sekcja 12) oraz raport/open/ (opisz stan otwartych raportów w odpowiedzi; NIE przenoś ich jeszcze do resolved/).
- KRYTYCZNE O PARYTECIE: NIE zdejmuj flagi `-nf` (`temperature=0.0`, `temperature_inc=0.0`) ani progów `-nth 0.70`, `-lpt -0.85`, `-et 2.60` z `whisper.cpp` - muszą pozostać 1:1 z `faster-whisper` i `mlx-whisper`!
- KRYTYCZNE O HUGGING FACE (`ggerganov/whisper.cpp`): NIE istnieje plik `ggml-large-v3-q8_0.bin`! Zweryfikowana lista na HF to: `ggml-large-v3.bin` (3,1 GB, pełny FP16 - ten sam rozmiar i precyzja co `faster-whisper-large-v3` i `whisper-large-v3-mlx`), `ggml-large-v3-turbo-q8_0.bin` (874 MB), `ggml-medium-q8_0.bin` (823 MB), `ggml-small-q8_0.bin` (265 MB), `ggml-base-q8_0.bin` (82 MB), `ggml-tiny-q8_0.bin` (44 MB).
- Zachowaj wszystkie niezmienniki: ZERO paczek `nvidia-*`/CUDA/PyTorch na komputerach bez NVIDII, 11 języków `src/i18n/*.json` z 100% parzystością kluczy, zero emoji (tylko SVG), wyłącznie zwykły myślnik `-` (zero długich myślników), static CRT (`+crt-static`) w Rust.

DO WDROŻENIA:
1. Jednolita klasyfikacja słabych/zintegrowanych/starych GPU (runtime + WSZYSTKIE ścieżki instalacji/aktualizacji/naprawy):
   - `src/engine/wcpp_backend.py`: rozszerz `is_legacy_vulkan_igpu()` i `probe_vulkan_gpu_info()` tak, aby `wcpp_vulkan` był dozwolony WYŁĄCZNIE na nowoczesnych, dedykowanych GPU AMD/Intel (`deviceType == 2` DISCRETE_GPU lub jawnie rozpoznane dedykowane `RX` / `Radeon Pro` / `Intel Arc`, niebędące na czarnej liście). Wszystkie zintegrowane GPU (`deviceType == 1` INTEGRATED_GPU - w tym `AMD Radeon Vega` / `Radeon(TM) Graphics` APU, `Intel HD` / `UHD` / `Iris` non-Arc), stare dedykowane karty sprzed epoki RX (`Radeon HD`, `R2`-`R9`, stare GCN `Kaveri`..`Oland`), renderery programowe (`llvmpipe`/`lavapipe`/`swiftshader`/`Microsoft Basic Render`) oraz konfiguracje z iGPU / `<= 8 GB` RAM muszą być kierowane od razu na CPU (`available=False`, `is_legacy_igpu=True`).
   - `installer/src/engine.rs` (`detect_vulkan_gpu`, `detect_hardware_tier`, `HardwareTier::required_gb_for`), `setupfiles/setup.py`, `setupfiles/updater.py`, `src/startup/self_heal.py`, `src/startup/env_guard.py`: zaimplementuj DOKŁADNIE TĘ SAMĄ klasyfikację przy instalacji, naprawie i aktualizacji! Jeśli komputer ma słabą/starą kartę AMD/Intel, zintegrowane GPU (np. `AMD Radeon Vega 8`, `Radeon HD 6850`, `Intel HD 530`, `Intel UHD 630`) lub GPU z `< 6 GB` VRAM, instalator ma zaklasyfikować sprzęt jako `StandardCpu`, NIE pobierać `whisper-server` Vulkan i zainstalować lekki stos CPU (`faster-whisper` + `ctranslate2` + `av<19` + wspólne paczki ASR v2). Na `VulkanGpu` instaluj ZARÓWNO `whisper-server` Vulkan, JAK I lekką paczkę `faster-whisper` + `ctranslate2` + `av<19` (ok. 60 MB, pod zapasowy fallback `cpu_fw` - Opcja 1 zatwierdzona przez PO; pre-download i tak pobiera WYŁĄCZNIE `ggml-large-v3.bin`), z TWARDYM ZAKAZEM instalowania `nvidia-cublas*`, `nvidia-cudnn*`, `torch` na jakiejkolwiek maszynie bez NVIDIA!
   - Zaktualizuj szacunki miejsca na dysku (`HardwareTier::required_gb_for` w `engine.rs` i `estimate_repair_download_size` w `self_heal.py`) pod pełny model `large-v3` (3,1 GB) na `VulkanGpu` i `StandardCpu`.
   - DOPRECYZOWANIE 1a - VRAM: pełny `ggml-large-v3.bin` FP16 to 3,1 GB wag, a z wyłączonym Flash Attention (`-nfa`) całość zajmuje ok. 3,8-4,5 GB VRAM (pulpit Windows i DaVinci Resolve zabierają kolejne GB). `VulkanGpu` dostają więc WYŁĄCZNIE dedykowane karty z `>= 6 GB` VRAM. Odczyt VRAM: `vkGetPhysicalDeviceMemoryProperties` (największy heap `DEVICE_LOCAL`) w sondzie `wcpp_backend.py`; w `engine.rs`/`setup.py` na Windows `HardwareInformation.qwMemorySize` z rejestru klasy GPU (NIE 32-bitowe `AdapterRAM`, które ucina do 4 GB) lub `vulkaninfo --summary`; na Linuxie `/sys/class/drm/card*/device/mem_info_vram_total` (AMD) lub `vulkaninfo`. Karty 4 GB (RX 550/560/570 4GB, RX 6400, RX 6500 XT, Arc A310) i karty z NIEZNANYM VRAM -> `StandardCpu` (`cpu_fw`). Bez tego posiadacz karty 4 GB dostałby `whisper-server`, wywaliłby Vulkan na OOM i spadł na `wcpp_cpu`, czyli 3,1 GB FP16 na samym CPU (kilkukrotnie wolniej niż `cpu_fw` `int8`).
   - DOPRECYZOWANIE 1b - pułapki nazw kart (wspólna lista wyjątków w Pythonie i Rust, czarna lista iGPU ma PIERWSZEŃSTWO przed regułą `RX`): `AMD Radeon RX Vega 10`/`RX Vega 11` (APU Ryzen 2400G/3400G/3700U) to iGPU mimo `RX` w nazwie; `AMD Radeon(TM) Graphics`, `Radeon 610M/660M/680M/740M/760M/780M/880M/890M` to iGPU; `Intel(R) Arc(TM) Graphics` BEZ numeru modelu (Core Ultra) to iGPU, a dedykowane Arc rozpoznawaj po `Arc A\d{3}` / `Arc B\d{3}` / `Arc Pro`. Świadoma decyzja: WSZYSTKIE iGPU, także nowe (780M/890M, Arc iGPU), idą na `cpu_fw`; zapisz to w `docs/CEMENTED.md` (Sekcja 12) jako zamierzone, a ewentualne poszerzenie białej listy to osobna przyszła zmiana.
   - DOPRECYZOWANIE 1c - Linux: dziś `engine.rs::detect_vulkan_gpu` i `self_heal.py::_has_vulkan_adapter` patrzą tylko na pliki ICD (`radeon`/`amd`/`intel`) albo vendora `0x1002`/`0x8086` w `/sys/class/drm`, co jest PRAWDĄ na każdym laptopie z Intel HD/UHD lub AMD APU (wszystkie wpadłyby do `VulkanGpu`). Zastąp to `vulkaninfo --summary` (`deviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU` + nazwa + VRAM), a gdy `vulkaninfo` nie ma: `lspci` (nazwa karty) + `mem_info_vram_total`; brak pewności -> `StandardCpu`.
   - DOPRECYZOWANIE 1d - 4 warstwy zamiast 2 stanów (NVIDIA tak/nie) w `setupfiles/updater.py::_resolve_updater_packages`, `setupfiles/setup.py::_check_missing_dependencies`, `src/startup/self_heal.py::ensure_components` i `installer/src/engine.rs`: zarówno na `StandardCpu`, jak i na `VulkanGpu` wymagane są `faster-whisper` + `av<19` (+ `ctranslate2`, bez `nvidia-*`/`torch`), niezależnie od tego, czy na dysku leży stary `whisper-server` (paczki `faster-whisper` NIE instalujemy tylko na `AppleSilicon`). Dziś szybka ścieżka w `self_heal.py` kończy naprawę, gdy `whisper-server` istnieje (tester `4.2.0-beta` z Radeon Vega 8 nie dostałby `faster-whisper`), a `updater.py` na maszynach bez NVIDIA wręcz ODINSTALOWUJE `faster-whisper`/`ctranslate2`. `self_heal.py` pobiera `whisper-server` wyłącznie na `VulkanGpu`, nigdy na `StandardCpu`. Usuwanie starych katalogów `bin/whisper_cpp/` i `models/whisper_cpp/` na `StandardCpu` zostaje w `S6A` (Decyzja 2A) - tu tylko NIE wymagaj ich i NIE kasuj `faster-whisper`.

2. Routing backendów w aplikacji (`src/engine/transcription.py` & `src/engine/asr_v2.py`):
   - W `resolve_transcription_backend()`:
     * NVIDIA (sterownik >= 525 + działające CUDA) -> `('cuda_fw', 'GPU')`
     * Apple Silicon (`arm64` + MLX) -> `('mlx', 'GPU')`
     * Nowoczesne dedykowane GPU AMD/Intel (po przejściu zaostrzonej sondy Vulkana + obecność `whisper-server` z `ggml-vulkan`) -> `('wcpp_vulkan', 'GPU')`
     * CPU-only, słabe/zintegrowane GPU oraz ręczny wybór `Device = CPU` -> preferuj **`('cpu_fw', 'CPU')`** (`faster-whisper` `int8`), a `('wcpp_cpu', 'CPU')` zostaw wyłącznie jako awaryjny fallback gdy `faster-whisper` nie jest zainstalowany, a `whisper-server` jest obecny.
   - W `_retry_on_cpu_fallback()` (w `transcription.py`): gdy `wcpp_vulkan` lub `mlx` (albo `cuda_fw`) zawiedzie w trakcie pracy, ponów na `'cpu_fw'` jeśli `faster-whisper` jest obecny, w przeciwnym razie `'wcpp_cpu'`.
   - W `src/osdoc.py` (`get_optimal_whisper_threading`): sprawdź i dopilnuj, aby `cpu_fw` na CPU korzystał z fizycznych rdzeni wykrytych bez `psutil` (już dodane w S1B) bez zatykania OS/UI ani HT thrashingu.
   - DOPRECYZOWANIE 2a - `cpu_fw` nie może mieć wielu workerów: runner ASR v2 (`build_asr_v2_runner_script`) przetwarza chunki SEKWENCYJNIE (`for c_idx, ... in enumerate(chunks)`), więc dodatkowe workery CTranslate2 nigdy nie pracują równolegle, a tylko trzymają RAM. Dzisiejsze `get_optimal_whisper_threading` daje na CPU 5-8 rdzeni fizycznych 2 workery x `phys//2` wątków (ok. 50% mocy), a na 9+ rdzeni 2-3 workery (ok. 33%). W `run_whisper` dla `backend == "cpu_fw"` wymuś `workers = 1` i `cpu_threads = max(3, min(16, phys - 1))` na `phys >= 4` (1 rdzeń zostaje dla GUI/Resolve; poniżej 4 rdzeni `max(1, phys)`), a `OMP_NUM_THREADS`/`MKL_NUM_THREADS` ustaw na tę samą liczbę. Dotyczy też Intel Mac. Test: zamockowana topologia 4c/4t (i5-6500), 6c/12t, 8c/16t.
   - DOPRECYZOWANIE 2b - Leniwy fallback `wcpp_vulkan` -> `cpu_fw` (zatwierdzona przez PO Opcja 1): na `VulkanGpu` mamy paczkę `faster-whisper`, ale bez zapasowego modelu 3 GB na dysku. Gdy `wcpp_vulkan` zawiedzie i `_retry_on_cpu_fallback` chce przełączyć na `'cpu_fw'`, PRZED uruchomieniem `fw_runner` musi sprawdzić próg RAM `LowMemoryError` (`2.2 GB` dla `cpu_fw`) oraz `self.check_model_exists(model, use_mlx=False, backend="cpu_fw")`. Jeśli modelu CPU brak, uruchom `download_whisper_model_interactive(..., backend="cpu_fw", status_callback=..., progress_callback=...)` ze statusem (zlokalizowanym w 11 językach `src/i18n/*.json`, np. „Pobieranie zapasowego modelu CPU...”) - przekaż `status_callback` do `run_whisper` z `run_analysis_pipeline`. Jeśli pobieranie padnie (brak internetu/miejsca) albo RAM jest poniżej progu, a na dysku jest już model GGML i `whisper-server` oraz wolny RAM spełnia próg `>= 3.5 GB`, bezpiecznie spadnij na `'wcpp_cpu'` zamiast wywalać całą analizę offline.

3. `whisper.cpp` na dedykowanych GPU AMD/Intel (`src/engine/wcpp_backend.py`):
   - Zaktualizuj `WCPP_MODEL_FILES` (zero `q5_0`/`q5_1`):
     * `"large"` / `"large-v3"`: `"ggml-large-v3.bin"` (pełny FP16 3,1 GB)
     * `"large-v3-turbo"` / `"turbo"`: `"ggml-large-v3-turbo-q8_0.bin"` (8-bit, 874 MB)
     * `"medium"`: `"ggml-medium-q8_0.bin"` (8-bit, 823 MB)
     * `"small"`: `"ggml-small-q8_0.bin"` (8-bit, 265 MB)
     * `"base"`: `"ggml-base-q8_0.bin"` (8-bit, 82 MB)
     * `"tiny"`: `"ggml-tiny-q8_0.bin"` (8-bit, 44 MB)
   - W `WhisperCppServer.start()` i `transcribe_chunk()`:
     * ZACHOWAJ bez zmian flagi parytetu: `-bs 1`, `-bo 1`, `-nf`, `-nth 0.70`, `-lpt -0.85`, `-et 2.60`, `temperature=0.0`, `temperature_inc=0.0`, `-nlp` przy znanym języku.
     * DODAJ `-nfa` (`--no-flash-attn`) gdy `self.use_gpu` jest True (eliminuje błędy precyzji i crashe shaderów Flash Attention na sterownikach Vulkan AMD/Intel).
     * DODAJ `-sow` (`--split-on-word`) dla czystszych granic słów w `verbose_json` przed Forced Alignmentem (zweryfikuj, że `whisper-server` v1.8.4 przyjmuje `-nfa` i `-sow` bez błędu startu - jeśli jakakolwiek flaga byłaby niewspierana, obsłuż to bezpiecznie).
     * Zaktualizuj opisy logów (`Whisper.cpp` zamiast mylącego `Whisper.cpp q5` w `transcription.py`).
     * DOPRECYZOWANIE 3a - flagi: `-nfa` jest wspierane przez `whisper-server`, ale `-sow` na pewno jest w `whisper-cli`, a w wybranych wydaniach `whisper-server` może nie być wystawione. Przed użyciem wykryj wsparcie z `whisper-server --help` (jednorazowo na proces, UTF-8, timeout 5 s, cache wyniku) i NIEWSPIERANĄ flagę po prostu pomiń, bez wywalania startu serwera. `-nfa` dodawaj tylko przy `use_gpu`. `-sow` zostaw wyłącznie, jeśli na `.dev_workspace/asr_samples/test_pl.ogg` granice słów z `verbose_json` są co najmniej tak dobre jak bez niego (porównaj ręcznie 10-20 słów).

4. Domyślny model = `large-v3` WSZĘDZIE (`Decyzja 1A` zaktualizowana):
   - W `src/config/settings_defaults.py` (`select_recommended_whisper_model`) oraz fallbacku w `src/engine/asr_v2.py`: zwracaj domyślnie **`"large-v3"`** dla każdego backendu (w tym `cpu_fw`, `wcpp_cpu`, `wcpp_vulkan`, `cuda_fw`, `mlx`, niezależnie od `<= 8 GB` RAM czy `is_legacy_igpu`).
   - Zachowaj ręczny wybór mniejszych modeli (`large-v3-turbo`, `medium`, `small`, `base`, `tiny`) przez użytkownika w Ustawieniach oraz zachowaj strażnik pamięci `LowMemoryError` w `audio_engine.py` przed załadowaniem modelu przy krytycznie niskim wolnym RAM.
   - DOPRECYZOWANIE 4a - progi `LowMemoryError` (`audio_engine.py` ok. L823-838): dziś `min_free_gb = 1.2` (`cuda_fw`) albo `1.5` (reszta), co jest za mało dla `large-v3` na CPU: `cpu_fw` `int8` + ONNX aligner potrzebuje ok. 2,5-3 GB wolnego RAM, `wcpp_cpu` FP16 ok. 3,8-4,2 GB. Rozdziel progi dla `large-v3`: `1.2 GB` dla `cuda_fw`/`wcpp_vulkan`/`mlx`, `2.2 GB` dla `cpu_fw`, `3.5 GB` dla `wcpp_cpu`; dla mniejszych modeli zostaw dotychczasowy próg. Komunikat `msg_low_ram_for_model` ma podpowiadać wybór mniejszego modelu w Ustawieniach. Scenariusz do przetestowania: laptop 8 GB RAM z otwartym Chrome i Resolve (ok. 1,7 GB wolnego) dostaje czytelny komunikat zamiast zamrożenia systemu przez plik wymiany. `LowMemoryError` na `cpu_fw` NIE może powodować spadku na cięższy `wcpp_cpu`.

5. Higiena Forced Alignmentu i `LoopGuard` (`src/engine/asr_v2.py`):
   - W `Wav2Vec2OnnxAligner.__init__`: ustaw `sess_opts.intra_op_num_threads` według liczby **rdzeni fizycznych** (np. `max(1, min(6, phys_cores))` z wykorzystaniem detekcji z `osdoc` / bezpiecznego fallbacku) zamiast `os.cpu_count() - 1` (usuwa przeciążenie SMT/HT, np. 6 wątków na 4 fizycznych rdzeniach Ryzena 3500U).
   - W `detect_hallucination_loop_spans` oraz `sanitize_hallucinations_safe`: dla powtórzeń wielowyrazowych (`n >= 2`) obniż próg bezwarunkowego zwijania/pętli do `>= 5` kolejnych identycznych powtórzeń (np. `"Dzisiaj pok"` x5 nie przechodzi już do transkryptu), zachowując pełną ochronę naturalnych 2x-4x powtórzeń ludzkich (retake'ów).
   - DOPRECYZOWANIE 5a - bezpieczniejszy wariant progu `LoopGuard` (zamiast bezwarunkowego `>= 5`): stan obecny to `min_rapid = 5` + limit tempa `<= 0.20 s/token` (`detect_hallucination_loop_spans`, bezwarunkowo od `7`/`8`) oraz `min_rapid_rep = 5`, `hard_rep = 8` (`sanitize_hallucinations_safe`). Dla fraz wielowyrazowych (`n >= 2`) wdróż: `5` powtórzeń zwijaj tylko gdy średnie tempo `avg_tok_s <= 0.45 s/token` (łapie robotyczne `"Dzisiaj pok"` x5 w jednym oddechu, ale oszczędza człowieka, który 5 razy powoli zaczyna zdanie z przerwami 1-2 s), a bezwarunkowo zwijaj dopiero od `>= 6`. Dla `n == 1` zostaw dzisiejsze progi. Dopasuj OBA miejsca (`detect_hallucination_loop_spans` i `sanitize_hallucinations_safe`) i skalibruj `0.45` na testach: `"Dzisiaj pok"` x5 w ciągu ok. 2 s -> wycięte, ten sam tekst x5 z przerwami po 1,5 s -> zostaje, naturalne retake'i 2x-4x -> zawsze zostają.

6. Jasne ostrzeżenie CPU-only w Ustawieniach (`src/gui/dialogs/settings_dialog.py` + 11 plików `src/i18n/*.json`):
   - W zakładce `AI Engine` (`TAB_AI_ENGINE`) pod wyborem `Device`: gdy wykryty/wybrany tryb to CPU (albo gdy w trybie `Auto` komputer nie ma wspieranego dedykowanego GPU / Apple Silicon), wyświetl czytelny, stonowany baner/wskazówkę z ikoną SVG (ZERO emoji, wyłącznie ASCII `-`), informującą użytkownika, że tryb CPU zachowuje pełną jakość modelu `large-v3`, ale jest znacznie wolniejszy i niezalecany do długich nagrań (z podpowiedzią, że dla szybkości można ręcznie wybrać lżejszy model).
   - Dodaj nowe klucze (baner CPU-only + komunikat statusu pobierania zapasowego modelu CPU przy awarii Vulkana) do WSZYSTKICH 11 plików `src/i18n/*.json` (100% parzystość kluczy).

7. Aktualizacja dokumentacji i niezmienników:
   - Zaktualizuj Sekcję 12 w `docs/CEMENTED.md` (status nadal `BETA (STABILIZATION IN PROGRESS)`): zaktualizuj opis niezmiennika tak, aby odzwierciedlał `cpu_fw` (`faster-whisper` CPU `int8`, zero paczek NVIDIA/CUDA/PyTorch) dla CPU i słabych/zintegrowanych GPU oraz `wcpp_vulkan` (`ggml-large-v3.bin` FP16 / `q8_0` + `-nfa`) wyłącznie dla nowoczesnych dedykowanych GPU AMD/Intel.
   - Zaktualizuj testy z `tests/test_s1b_perf_fallback_and_extremes.py` (dostosuj stare asercje `large-v3-turbo` i `wcpp_cpu` do nowej polityki `S2B`) oraz dodaj nowy plik `tests/test_s2b_asr_parity_and_gpu_routing.py` pokrywający wszystkie 6 punktów + testy Rust w `installer/src/engine.rs` (klasyfikacja `Vega 8`, `Radeon HD 6850`, `Intel HD 530`, `Intel UHD 630` -> `StandardCpu`, vs `AMD Radeon RX 6700 XT`, `Intel Arc A770` -> `VulkanGpu`).

WERYFIKACJA:
- Uruchom empiryczny test porównawczy na `.dev_workspace/asr_samples/test_pl.ogg`: `cpu_fw` (`large-v3`, `int8`) i porównaj wynik z `cuda_fw` (`large-v3`) - zweryfikuj zgodność tekstu (w tym `"DaVinci Resolve 21"`, `"config.yaml"`, `"FCPXML"`, `"23,976"`, `"GTX 1080 Ti"`, `"CTranslate2"`) oraz brak `recovered` lawiny i poprawny Forced Alignment (`mms_fa_onnx_int8`).
- Wygeneruj zrzuty PNG zakładki `Settings -> AI Engine` (wariant z ostrzeżeniem CPU-only oraz wariant bez ostrzeżenia na GPU) w `tests/artifacts/` i obejrzyj KAŻDY PNG przez `read_file`!
- Uruchom: `python3 run_tests.py`, `python3 -m compileall src`, `_BW_AUTO_HEAL_ATTEMPTED=1 PYTHONPATH=src QT_QPA_PLATFORM=offscreen python3 -c "import gui; print('GUI OK')"`, `cd installer && cargo check && cargo test`.
- Zweryfikuj w VM `badwords-win11`, że maszyna bez dedykowanego GPU jest klasyfikowana jako `StandardCpu` i instaluje lekki `faster-whisper` CPU bez `nvidia-*` i bez `whisper-server` Vulkan.
- Zaktualizuj `docs/DEV_STATE.md`, odhacz `S2B` w `docs/STABILIZATION_420_PLAN.md`, zsynchronizuj `/mnt/dump/BadWords FILES/`, przygotuj devlog `reddit-devlog` (z angielskimi PNG, bo dochodzi baner ostrzeżenia CPU w Ustawieniach), wykonaj commit i `git push all main`.
```

---

### S3. Edytor tekstu, `Analyze (Standalone & Compare)`, Undo/Redo, kompatybilność `.bws` z `4.1.x` i izolacja sesji

- **Cel:** Naprawienie regresji `Analyze (Standalone)` (działającego tylko raz do `Ctrl+Z`) i `Analyze (Compare)` (czyszczącego cały transkrypt), odcięcie globalnych skrótów `Ctrl+Z`/`Ctrl+Y`/`Ctrl+S` podczas pisania w `InlineWordEditBox`/scenariuszu/Ustawieniach, czyszczenie stosu Undo przy zmianie projektu/analizy/rozdziału, pełna kompatybilność starych `.bws` z `4.1.x` (zero podwójnego `+133 ms`, ochrona `clips_info`/`proxy_video_path` przy edycji Słowa 0, zachowanie `_is_hallucination`), wyeliminowanie wycieku plików wideo/źródła przy otwieraniu `.bws` po żywej analizie oraz naprawa pułapki spinnera w Szybkiej Ciszy.
- **Zakres plików:** `src/algorithms.py`, `src/gui/main_window.py`, `src/gui/components/transcription_canvas.py`, `src/gui/components/waveform_timeline.py`, `src/gui/components/audio_preview.py`, `src/handlers/undo_manager.py`, `src/engine/preferences.py`.
- **Ryzyka regresji:** Zachowanie priorytetu `manual_status > algo_status`, działanie Gumki (Marker 4) na powtórkach Standalone, ochrona `[inaudible]` oraz działanie Undo/Redo dla wszystkich typów akcji.
- **Definition of Done:** Testy regresyjne dla wielokrotnego Standalone (z Gumką i bez), pełnego Compare (czerwony + niebieski + zielony + brązowy), otwarcia `4.1.x .bws` + Reset granicy/split/delete Słowa 0, `Ctrl+Z` w `InlineWordEditBox`, przełączania Projekt A -> Projekt B + `Ctrl+Z`, Szybkiej Ciszy bez wybranej osi; `run_tests.py` PASS.

**Mikro-prompt do wklejenia (Sesja S3):**
```text
Realizujemy Sesję S3 z docs/STABILIZATION_420_PLAN.md: Edytor tekstu, Analyze (Standalone & Compare), Undo/Redo, kompatybilność .bws z 4.1.x i izolacja sesji.

ZASADY:
- Przeczytaj docs/DEV_STATE.md oraz docs/STABILIZATION_420_PLAN.md (Sekcja S3).
- Sprawdź raport/open/ (opisz stan otwartych raportów w odpowiedzi; nie przenoś jeszcze do resolved/).
- Zachowaj niezmiennik `manual_status > algo_status`, działanie Gumki (Marker 4) i nienaruszalność brązowych `[inaudible]`. Używaj wyłącznie `-`.

DO WDROŻENIA:
1. `Analyze (Compare)` i `Analyze (Standalone)`:
   - `main_window.py` (`_calculate_visual_layer`): dodaj obsługę `elif word_obj.get('algo_status') == 'bad': base = 'bad'` (naprawia czyszczenie czerwonych cięć po Compare!).
   - `algorithms.py` (`_phase_f_retake_detection`, linia ~1241): przekaż `is_auto=True` do `self.mark_range(idx, idx, 'repeat', is_auto=True)` (naprawia czyszczenie niebieskich powtórek po Compare!) oraz wyzeruj `w['overlay_suppressed'] = False` w `CompareEngineBase.__init__` i `mark_range`.
   - `algorithms.py` (`analyze_repeats`): przy ponownym uruchomieniu Standalone czyść poprzednie `w['algo_status'] = None` dla powtórek i pozwól na ponowne oznaczenie słów z `manual_status == 'normal'` (po Gumce) z jednoczesnym poszanowaniem ręcznych kolorów (np. ręczny `bad`/`typo`/własny marker).
2. Undo/Redo i izolacja skrótów:
   - `main_window.py`: wyłączaj globalne skróty (`sc_undo`, `sc_redo`, `sc_redo_y`, `sc_redo_shift_z`, `sc_export`) w `_update_shortcut_enabled_states()`, gdy fokus jest w `InlineWordEditBox`, polu scenariusza, wyszukiwarce lub w oknie Ustawień. Zablokuj skrót `N` poza ekranem edytora, a w `waveform_timeline.py:keyPressEvent` usuń twarde klawisze kolidujące z Ustawieniami.
   - Czyść stosy `undo_manager` przy starcie nowej analizy, Szybkiej Ciszy, wczytywaniu `.bws` i zmianie rozdziału.
   - `waveform_timeline.py`: przy przeciąganiu początku słowa w lewo na `prev_w` (gdy luka > 45 ms) ujmuj także `prev_w` w snapshocie Undo (lub przywracaj go na `Ctrl+Z`).
3. Kompatybilność wsteczna `.bws` z `4.1.x` i kontrakty `words_data[0]`:
   - `transcription_canvas.py`: przy usuwaniu lub podziale Słowa 0 zachowuj oprócz `meta_*` także `clips_info` i `proxy_video_path`; przy podziale kopiuj `manual_edited_start`/`manual_edited_end`/`orig_start`/`orig_end`; przy usuwaniu Słowa 0 ustawiaj `manual_edited_start=True` na kolejnym słowie, aby uniknąć podwójnego `+133 ms`.
   - `waveform_timeline.py`: napraw sprawdzanie `meta_asr_version` na `words_data[0]` zamiast `real_words[0]` (gdy początek pliku to cisza) oraz napraw `reset_boundary_to_original` na starych `.bws` z `4.1.x` (nie porównuj surowego `orig_start` z przesuniętym o `+133 ms` `min_t`).
   - `main_window.py`: w `_get_clean_words_data` nie usuwaj flagi `_is_hallucination`.
4. Izolacja sesji przy otwieraniu `.bws` i Szybkiej Ciszy:
   - `main_window.py` (`_apply_imported_project`): zawsze zeruj poprzednie `engine.current_clips_info`, `engine.current_proxy_video_path`, zatrzymuj działające workery proxy, aktualizuj `self.current_source_type` i czyść `_clips_layout` w `audio_preview` / `waveform_timeline`.
   - `main_window.py` (`_on_fast_silence`): sprawdzaj poprawność wybranej osi PRZED `go_to_page(1)` (lub wracaj na `go_to_page(0)` przy błędzie) i czyść stan poprzedniego projektu jak w `_on_start_analysis`.
   - `waveform_timeline.py` (`reset_view_for_new_session`): czyść również `_clips_layout`, `_prev_zoom_state`, `_pending_lock_edges`, timery kłódek i poprzedniego `WaveformWorker`.

WERYFIKACJA:
- Dodaj testy regresyjne w `tests/` pokrywające wszystkie 4 bloki.
- Uruchom `python3 run_tests.py`, `python3 -m compileall src`, import GUI offscreen.
- Zaktualizuj `docs/DEV_STATE.md`, odhacz `S3` w `docs/STABILIZATION_420_PLAN.md`, zsynchronizuj `/mnt/dump/BadWords FILES/` i przygotuj krótki devlog `reddit-devlog`.
```

---

### S4. Logika cięcia ciszy (końcówka osi + edge-case sąsiedztwa) i Eksport plikowy (Stereo -> 2x Mono + `.ogg -> .wav`)

- **Cel:** Usunięcie nietykalnego ogonka audio na samym końcu nagrania, wdrożenie dociągania początku wycinanego słowa do granicy sąsiedniego wycinanego bloku ciszy (koniec ułamkowej „dziury/zgrzytu” między ciszą a wycinanym słowem, przy pełnej ochronie kłódek), naprawienie zawieszającego się eksportu `.ogg -> .wav` (import `QApplication` + nieblokujący `QThread` w `ExportDialog`) oraz naprawienie eksportu `"Preserve original audio tracks"` dla Stereo (dwie prawdziwe ścieżki mono bez psucia 2.0 Stereo w DaVinci Resolve i przy wyłączonej opcji).
- **Zakres plików:** `src/engine/audio_engine.py`, `src/gui/components/waveform_timeline.py`, `src/gui/main_window.py` (clamp `999999.0` w `_SilenceDetectWorker`), `src/assembler.py`, `src/gui/dialogs/export_dialog.py`.
- **Ryzyka regresji:** Ponowne zepsucie składania 2.0 Stereo w DaVinci Resolve (twardy niezmiennik z `docs/PO_STANDARDS.md`) lub zjedzenie mowy/naruszenie kłódek przy dociąganiu ciszy.
- **Definition of Done:** Testy regresyjne końcówki osi, dociągania ciszy (z kłódką i bez, Cut vs Mark), testy XML obu wariantów (`preserve_audio_tracks=True` -> 2x prawdziwe Mono; `False` oraz Resolve XML -> prawdziwe 2.0 Stereo), realna konwersja FFmpeg `.ogg -> .wav` w `ExportDialog` w `QThread` + obejrzany zrzut PNG `ExportDialog`; krótka polska checklista testu importu XML do DaVinci Resolve dla PO.

**Mikro-prompt do wklejenia (Sesja S4):**
```text
Realizujemy Sesję S4 z docs/STABILIZATION_420_PLAN.md: Logika cięcia ciszy (końcówka osi + edge-case sąsiedztwa) oraz Eksport w trybie plikowym (Stereo -> 2x Mono i naprawa zawieszania .ogg -> .wav).

ZASADY:
- Przeczytaj docs/DEV_STATE.md, .agents/skills/davinci-resolve-current/SKILL.md, docs/PO_STANDARDS.md (niezmiennik 2.0 Stereo XML w Resolve 21!) oraz docs/STABILIZATION_420_PLAN.md (Sekcja S4).
- Sprawdź raport/open/ (opisz krótko stan otwartych raportów w odpowiedzi; nie przenoś jeszcze do resolved/).
- Używaj wyłącznie `-` (zero długich myślników).

DO WDROŻENIA:
1. Nietykalny fragment na samym końcu osi:
   - Zapisuj `words_data[0]['meta_audio_duration'] = float(audio_duration)` w `_build_data_structure()` (i przy inicjalizacji strumieniowania), przekazuj realne `audio_duration_s` z `WaveformTimelineWidget` do `calculate_timeline_structure_with_cuts()` tak, aby `_audio_end_s` obejmował całą długość pliku (z poszanowaniem `audio_end_cap_s`).
   - Clampuj końcowy znacznik `999999.0` z `silencedetect` do `audio_duration` w `_build_data_structure()` i `_SilenceDetectWorker`.
   - Gdy końcowa cisza zaczyna się po ostatnim słowie i kończy tuż przed EOF (w obrębie `pad_s + keep_s` / ~0,15 s), dociągaj jej koniec dokładnie do `audio_end_f` zamiast zostawiać ułamkowy ogonek.
2. Edge-case sąsiedztwa ciszy i wycinanego słowa (`audio_engine.py`):
   - W trybie cięcia ciszy (`silence_cut`, NIE w `silence_mark`), jeśli przed wycinanym blokiem słowa (`_is_auto_cut=True`) leży bezpośrednio wycinany blok ciszy, a między końcem tej ciszy a startem wycinanego słowa znajduje się wyłącznie martwy skrawek końcówki/ciszy (brak mówionych słów w tym przedziale), dociągnij start wycinanego bloku w lewo dokładnie do granicy tej ciszy (skracając poprzedni zachowany klip do tej samej granicy).
   - WARUNEK TWARDY: nigdy nie przesuwaj granic słów oznaczonych `manual_locked_start` lub `manual_edited_start`, nigdy nie ruszaj ręcznie edytowanych/zablokowanych bloków ciszy i zachowuj bufor po końcu poprzedniego słowa (`[Word1.end .. sil.start]`).
3. Naprawa zawieszenia eksportu `.ogg -> .wav` (`export_dialog.py`):
   - Dodaj brakujący import `QApplication` i przenieś `convert_nle_incompatible_clips_to_wav()` + budowanie eksportu do nieblokującego `QThread` (z `try/finally` zawsze przywracającym stan przycisku i wyświetlającym błąd w `CustomMsgBox`).
   - Zastosuj `#ObjectName` (scoped CSS) na kontenerze `w_nle_conv`.
4. Eksport `"Preserve original audio tracks"` (Stereo -> 2x Mono w `assembler.py` & `audio_engine.py`):
   - Zachowaj W 100% NIENARUSZONY tryb 2.0 Stereo (`preserve_audio_tracks=False` oraz montaż wewnątrz DaVinci Resolve!).
   - Dla `preserve_audio_tracks=True`: usuń sprzeczne atrybuty `currentExplodedTrackIndex` / `totalExplodedTrackCount="2"` z torów `premiereTrackType="Mono"`, zdefiniuj poprawne 1-kanałowe źródłowe tory audio dla pojedynczych kanałów i nie krzyżuj `<link>` między A1 i A2 na klipach audio-only. W `probe_media_files()` zapisuj także topologię wielu strumieni audio (`audio_streams`).

WERYFIKACJA:
- Dodaj testy regresyjne w `tests/` dla końcówki osi, sąsiedztwa ciszy (z kłódką i bez), obu trybów Stereo/Mono XML oraz realnego eksportu `.ogg -> .wav` w `ExportDialog` z `QThread`.
- Wygeneruj i obejrzyj przez `read_file` PNG `ExportDialog` z ostrzeżeniem `.ogg`.
- Uruchom `python3 run_tests.py`, `python3 -m compileall src`, import GUI offscreen.
- Zaktualizuj `docs/DEV_STATE.md`, odhacz `S4` w `docs/STABILIZATION_420_PLAN.md`, zsynchronizuj `/mnt/dump/BadWords FILES/`, przygotuj devlog `reddit-devlog` oraz krótką polską checklistę dla PO do testu importu XML (Mono vs Stereo) w DaVinci Resolve.
```

---

### S5. DaVinci Resolve: Proxy 360p i stabilność mostka Lua (macOS + Windows + Free 21.1+)

- **Cel:** Renderowanie podglądu Proxy 360p z DaVinci Resolve zawsze przełącza z `Audio Only` na prawdziwy preset wideo, wymusza `ExportVideo=True` przed wyborem kodeka i nie kasuje własnej kolejki renderu montażysty (`6A`); mostek Lua na macOS i Windows przestaje losowo gubić żądania (`#008`, `#009`, `#013`), `export_source_drt` nie rzuca już błędu `NoneType` w trybie Bridge (`#013`), a zakładka DaVinci i szuflada ścieżek działają bezbłędnie na Free 21.1+.
- **Zakres plików:** `setupfiles/BadWords Bridge.lua`, `src/api/resolve_bridge.py`, `src/api/resolve_handler.py`, `src/engine/audio_engine.py` (`export_source_drt`), `src/gui/main_window.py` (`_TimelineWorker`, `_on_export_project`), `src/gui/dialogs/settings_dialog.py` (`get_resolve_installation_info`), `src/gui/components/track_options_drawer.py`.
- **Przypisane raporty:** `#008`, `#009`, `#013`.
- **Ryzyka regresji:** Zepsucie mostka na Windows/Linux lub natywnego API w Studio / Free `< 21.1` (obowiązkowe przestrzeganie `.agents/skills/davinci-resolve-current/SKILL.md` i niezmienników Sekcji 11).
- **Definition of Done:** Testy na żywo protokołu mostka (nieudane `loadfile`, `SavePrefs()==false`, pojedynczy retry przy utraconym `request.lua`, brak dublowanego `GetTimelineInfo`, `export_source_drt` w Bridge), testy wyboru presetu proxy i `DeleteRenderJob(job_id)` bez kasowania innych zadań; `run_tests.py` PASS + krótka polska checklista testu na żywo w Resolve (szczególnie Proxy po zostawieniu `Audio Only` i macOS Bridge).

**Mikro-prompt do wklejenia (Sesja S5):**
```text
Realizujemy Sesję S5 z docs/STABILIZATION_420_PLAN.md: DaVinci Resolve - Proxy 360p (Decyzja 6A) i stabilność mostka Lua na macOS i Windows (raporty #008, #009, #013).

ZASADY:
- Przeczytaj .agents/skills/davinci-resolve-current/SKILL.md, docs/DEV_STATE.md, docs/CEMENTED.md (Sekcja 11) oraz raport/open/ (#008, #009, #013 - opisz stan w odpowiedzi, przeniesienie po pełnej weryfikacji lub w S8).
- Sprawdź lokalne SDK Resolve (`/opt/resolve/Developer/Scripting/README.txt`) jeśli dostępne.
- Używaj wyłącznie `-` (zero długich myślników).

DO WDROŻENIA:
1. Renderowanie Proxy 360p (zarówno `resolve_handler.py`, jak i `BadWords Bridge.lua`):
   - Zamiast nieistniejącego `LoadRenderPreset("Custom")` pobierz listę `GetRenderPresetList()` i załaduj realny preset wideo (`"Custom Export"`, `"H.264 Master"`, `"H.265 Master"`, `"ProRes"` lub pierwszy preset niebędący audio/XML/AAF).
   - Po załadowaniu presetu ustaw `SetCurrentRenderMode(1)` (Single clip), a następnie jawnie `SetRenderSettings({"ExportVideo": True, "ExportAudio": False})` PRZED `SetCurrentRenderFormatAndCodec(fmt, codec)`.
   - Sprawdzaj wynik `SetRenderSettings` i weryfikuj `GetCurrentRenderFormatAndCodec()`, aby nigdy nie puścić formatu audio (`wav`/`mp3`/`aac`/`flac`). Wyrównaj retry kodeków w ścieżce Native Studio z logiką Bridge.
   - `Decyzja 6A`: zastąp `DeleteAllRenderJobs()` usuwaniem wyłącznie własnego zadania BadWords (`DeleteRenderJob(job_id)`) zarówno przy proxy, jak i przy renderze audio.
2. Stabilność mostka Lua na macOS i Windows (`#008`, `#009`, `#013`):
   - `BadWords Bridge.lua`: usuwaj `request.lua` dopiero po poprawnym odczytaniu tabeli z `loadfile()`/`pcall()` (przy błędzie odczytu zrób do 3 krótkich prób z `bmd.wait(0.02)` zamiast od razu kasować plik!); w `bridge_ack` i `bridge_respond` sprawdzaj wynik logiczny `local saved = fu:SavePrefs()` i ponawiaj, gdy `not saved`; zasiej `math.randomseed` przed generowaniem `bridge_instance_id`.
   - `resolve_bridge.py`: zawęź `_extract_pref_value` do bloku tabeli `BadWordsBridge`; w `call()` dodaj pojedyncze czyste ponowienie żądania, jeśli `request.lua` zniknęło bez odebrania `Ack`.
   - `main_window.py` (`_TimelineWorker`): po udanym `rh.refresh_context()` wykorzystuj od razu świeżo pobrane `rh.bridge_timelines` / `rh.bridge_timeline_name` zamiast wysyłać redundantne drugie `GetTimelineInfo` 1 ms później (`#009`).
3. Pozostałe poprawki Resolve:
   - `audio_engine.py` (`export_source_drt`): sprawdź najpierw `is_free_21_1_or_newer()`, obsłuż bezpiecznie `backend == 'bridge'` oraz brak `self.resolve_handler.project` (zamyka crash `NoneType.GetTimelineCount` z `#013`).
   - `main_window.py` (`_on_export_project`): w trybie plikowym (`source_type == "file"`) nie odpytuj otwartego Resolve o DRT/XML/fingerprint.
   - `settings_dialog.py`: popraw martwe wywołanie `os_doc.get_resolve_edition_info()` -> `os_doc.get_resolve_installation_info()` (naprawia `Resolve: Unknown` w logach wsparcia i zapasową blokadę DRT).
   - `track_options_drawer.py`: uwzględnij `is_free_21_1_or_newer()`, żeby opcje linkowania XML nie były blokowane na Free 21.1+, gdy w configu zostało `"drt"`.

WERYFIKACJA:
- Dodaj testy regresyjne w `tests/` dla wszystkich powyższych mechanizmów (w tym realny plikowy roundtrip `request.lua` <-> `Fusion.prefs`, preset proxy bez `"Custom"`, `DeleteRenderJob`, `export_source_drt` w trybie Bridge).
- Uruchom `python3 run_tests.py`, `python3 -m compileall src`, import GUI offscreen.
- Zaktualizuj `docs/DEV_STATE.md`, odhacz `S5` w `docs/STABILIZATION_420_PLAN.md`, zsynchronizuj `/mnt/dump/BadWords FILES/`, przygotuj krótki devlog `reddit-devlog` oraz polską checklistę testów na żywo w DaVinci Resolve (Proxy po `Audio Only` + macOS/Win Bridge).
```

---

### S6A. Spójna migracja ASR v2 ze wszystkich 4 ścieżek, VC++ `>= 14.40`, pin `PySide6` macOS `< 14.4` (`#014`), czyszczenie starych pakietów/modeli (`2A`), pre-download (`3A`) i status modelu w Ustawieniach

- **Cel:** Pełna spójność wszystkich ścieżek instalacji i aktualizacji (Rust świeży/aktualizacja/naprawa, Python CLI `setup.py`, in-app `updater.py`, `self_heal.py`) dla ASR v2 bez okna Naprawy po starcie, wymuszenie VC++ `>= 14.40` (zamyka przyczynę `#011`), naprawa crasha `PySide6` na macOS `< 14.4` (zamyka `#014`), bezpieczna biała lista i naprawa `repo_root`/`rich` w `setup.py`, sprzątanie starych pakietów CUDA i nieużywanych modeli `faster-whisper` (`2A`), pre-download domyślnego modelu Whisper + obu alignerów ONNX + Silero VAD z przyciskiem „Pomiń” (`3A`) oraz dynamiczny komunikat o wymaganiu internetu przy zmianie modelu w Ustawieniach.
- **Zakres plików:** `installer/src/engine.rs`, `installer/src/main.rs`, `installer/src/os/windows.rs`, `setupfiles/setup.py`, `setupfiles/updater.py`, `src/startup/self_heal.py`, `src/osdoc.py` (nie rejestrować starych ścieżek CUDA na maszynach bez NVIDIA), `src/gui/dialogs/settings_dialog.py`, `src/i18n/*.json` (nowe klucze statusu modelu i przycisku Pomiń w 11 językach).
- **Przypisane raporty:** `#007`, `#010`, `#011`, `#012`, `#014`.
- **Ryzyka regresji:** Uszkodzenie `settings.json`/`user.json`/`.bws` podczas aktualizacji, kompilacja Rust + static CRT (`+crt-static`), parzystość 11 języków `src/i18n/*.json`.
- **Definition of Done:** `cd installer && cargo check && cargo test`, `python3 run_tests.py`, weryfikacja czystej instalacji ORAZ aktualizacji z `4.1.2` w `badwords-win11` i `badwords-linux-kde` (zero okna Naprawy przy pierwszym starcie, modele już pobrane na dysku!), zrzut PNG zakładki AI Engine w Ustawieniach z komunikatem o internecie obejrzany przez `read_file`.

**Mikro-prompt do wklejenia (Sesja S6A):**
```text
Realizujemy Sesję S6A z docs/STABILIZATION_420_PLAN.md: Spójna migracja ASR v2 ze wszystkich 4 ścieżek, VC++ >= 14.40 (#011), pin PySide6 macOS < 14.4 (#014), sprzątanie starych pakietów/modeli (Decyzja 2A), biała lista setup.py, pre-download modeli (Decyzja 3A) oraz status modelu w Ustawieniach.

ZASADY:
- Przeczytaj docs/DEV_STATE.md, docs/STABILIZATION_420_PLAN.md (Sekcja S6A i decyzje 1A, 2A, 3A) oraz raport/open/#014 (i #007, #010, #011, #012 - opisz stan w odpowiedzi, nie przenoś jeszcze lub przenieś dopiero po pełnej weryfikacji w S8).
- NIE ruszaj kanału Beta ani workflow CI (to osobna Sesja S6B).
- Zachowaj wszystkie niezmienniki Sekcji 6, 8, 9, 10 (`+crt-static`, Python 3.8 w `src/startup/`, 11 języków i18n, zero emoji, wyłącznie `-`).

DO WDROŻENIA:
1. Spójna detekcja sprzętu, CUDA, VC++ `>= 14.40` i macOS `< 14.4` (`#011`, `#014`):
   - Ujednolić sprawdzanie sterownika NVIDIA `>= 525` i weryfikację realnego importu `nvidia.cublas`/`nvidia.cudnn` (oraz sprawdzanie kodu zwrotnego `pip` w `installer/src/engine.rs` i poprawę `run_repair`).
   - Windows (`windows.rs`, `setup.py`, `updater.py`): sprawdzaj faktyczną wersję pliku `msvcp140.dll >= 14.40.33810.0` (nie samo istnienie pliku!) i automatycznie aktualizuj `vc_redist.x64.exe` gdy wersja jest starsza (zamyka `#011`).
   - macOS (`engine.rs`, `setup.py`, `updater.py`, `self_heal.py`): na macOS `< 14.4` (Darwin `< 23.4`) pinuj `PySide6` do ostatniej kompatybilnej linii wspierającej macOS 12/13/14.0-14.3 (np. `PySide6<6.9` - zweryfikuj dokładną wersję z metadanymi Qt na PyPI!), a w `setup.py` zastąp `find_spec('PySide6')` realnym `import PySide6.QtCore, PySide6.QtWidgets` z automatycznym zejściem do kompatybilnej wersji przy błędzie `Symbol not found` (zamyka `#014`).
   - `self_heal.py`: dodaj kontekst SSL `certifi`, okno postępu przy pobieraniu `whisper-server` i nie restartuj w pętli przy błędzie pobierania.
   - `osdoc.py`: nie wywołuj `setup_cuda_dll_paths()` na komputerach bez karty NVIDIA (`#007`).
2. Bezpieczeństwo `setup.py` i pełne czyszczenie po starym silniku (`Decyzja 2A` zaktualizowana po `S2B`):
   - W `setup.py` zamień niebezpieczną czarną listę w `option_install_update` i `option_repair` na ścisłą białą listę identyczną z `engine.rs`/`updater.py` (nigdy nie kasuj `BadWords.exe`, `uninstall.exe`, `temp/`, `.bws`, `settings.json`, `user.json`); napraw bug zmiennej `repo_root` blokujący aktualizację `setupfiles/` przy zdalnym pobraniu oraz usuń efekt uboczny `pip install rich` przy imporcie z `updater.py`.
   - Rozwiąż problem migracji starszego instalatora: po rozpakowaniu nowej wersji wywołaj spójny skrypt/krok synchronizacji środowiska ASR v2 (instalujący pełne zależności ASR v2 zgodnie z klasyfikacją sprzętu z `S2B`, usuwający na PC bez NVIDIA paczki `nvidia-*`/`torch`, paczkę `faster-whisper`+`av` usuwający WYŁĄCZNIE na `Apple Silicon MLX`, a na `VulkanGpu` ZOSTAWIAJĄCY paczkę `faster-whisper` pod zapasowy fallback `cpu_fw`; osierocone foldery modeli `faster-whisper` (`models--Systran--faster-whisper-*` / `models--mobiuslabsgmbh--*`) czyść wyłącznie na `Apple Silicon MLX` oraz jednorazowo przy aktualizacji z wersji `< 4.2.0` na `VulkanGpu` - nigdy na `StandardCpu` ani przy zwykłych aktualizacjach `4.2.x`, żeby nie skasować pobranego wcześniej modelu zapasowego!).
3. Pre-download modeli (`Decyzja 3A` + `Decyzja 1A` zaktualizowane po `S2B`) i status w Ustawieniach:
   - Stwórz wspólny pomocnik Pythona (wywoływany z Rust instalatora, `setup.py` i `updater.py` z `PYTHONUTF8=1` i `encoding="utf-8", errors="replace"`): pobiera domyślny model **`large-v3`** we właściwym formacie dla sprzętu (`faster-whisper` na `NvidiaCuda` / `StandardCpu`, pełny `ggml-large-v3.bin` FP16 3,1 GB na dedykowanym `VulkanGpu`, `mlx-community/whisper-large-v3-mlx` na `AppleSilicon`) + oba ONNX alignery (`wav2vec2-base-960h-ONNX` + `mms-300m-1130-forced-aligner-ONNX`) + `silero_vad_v6.onnx`, z atomowym zapisem `.part` -> rename, paskiem postępu, zaktualizowanym szacunkiem wolnego miejsca, przyciskiem „Pomiń (pobierz później)” oraz miękkim ostrzeżeniem przy braku sieci/miejsca.
   - W `settings_dialog.py` (`TAB_AI_ENGINE`): przy otwarciu i każdej zmianie modelu na liście sprawdź lokalnie (`check_model_exists`, bez subprocesów!) czy wybrany model jest na dysku i pokaż czytelny, zlokalizowany w 11 językach status („Pobrany lokalnie” vs „Wymaga połączenia z internetem do pobrania przy kolejnej analizie (~X GB)”).

WERYFIKACJA:
- Dodaj testy Python (`tests/`) i Rust (`installer/src/engine.rs`) dla białej listy `setup.py`, czyszczenia starych modeli, wyboru pinu `PySide6` na macOS `< 14.4`, weryfikacji wersji `msvcp140.dll`, pre-downloadu i statusu modelu w Ustawieniach.
- Wygeneruj i obejrzyj PNG karty AI Engine w Ustawieniach (`read_file`).
- Uruchom `python3 run_tests.py`, `python3 -m compileall src`, import GUI offscreen, `cd installer && cargo check && cargo test`.
- Zweryfikuj w `badwords-win11` i `badwords-linux-kde` świeżą instalację oraz aktualizację z `4.1.2` (zero okna Naprawy przy starcie!).
- Zaktualizuj `docs/DEV_STATE.md`, odhacz `S6A` w `docs/STABILIZATION_420_PLAN.md`, zsynchronizuj `/mnt/dump/BadWords FILES/` i przygotuj devlog `reddit-devlog`.
```

---

### S6B. Kanał Beta/Pre-release (`5A`), GitHub Actions / sync strony, wsparcie Intel Mac (`7A`) i sprzątanie martwych resztek

- **Cel:** Spójna obsługa wersji Beta / Pre-release w instalatorze Rust, Python CLI, skryptach rozruchowych, aplikacji i GitHub Actions (koniec zielonej plakietki `LATEST` na becie, opt-in w Ustawieniach z automatycznym śledzeniem kolejnych bet dla obecnych testerów bety - `5A`, naprawa zdalnych release notes i sortowania `4.2.0-beta.2`, blokada psucia produkcyjnej strony `website/` przez prerelease), przywrócenie działania na starszych Intel Mac (`7A`) oraz posprzątanie martwych pozostałości po starym silniku.
- **Zakres plików:** `installer/src/engine.rs`, `installer/src/main.rs`, `setupfiles/setup.py`, `setupfiles/updater.py`, `setupfiles/windows-setup.ps1`, `setupfiles/linux-setup.sh`, `setupfiles/mac-setup.sh`, `src/gui/dialogs/update_dialog.py`, `src/gui/dialogs/settings_dialog.py`, `src/gui/main_window.py`, `src/config/settings_defaults.py`, `src/startup/self_heal.py`, `src/engine/audio_engine.py`, `src/osdoc.py`, `src/i18n/*.json`, `.github/workflows/build-installer.yml`, `.github/workflows/sync-website.yml`, `scripts/sync_website_release.py`.
- **Przypisane raporty:** Domyka kwestię skryptu `mac-setup.sh` pobierającego `setup.py` z `main` (zaobserwowaną w `#014`).
- **Ryzyka regresji:** Niepoprawne sortowanie tagów przy wydaniu stabilnym `4.2.0` (np. gdyby `4.2.0-beta` porównało się wyżej niż `4.2.0`), rozjechanie 11 języków i18n, nie-ASCII znaki lub BOM w `windows-setup.ps1`.
- **Definition of Done:** Testy kolejności wersji w Pythonie i Rust (`4.1.2 < 4.2.0-beta < 4.2.0-beta.2 < 4.2.0`), testy `UpdateNotifyDialog` w trybie Beta vs Stable + PNG obejrzane przez `read_file`, testy logiki Intel Mac `x86_64` vs Apple Silicon `arm64`, test `sync_website_release.py` odrzucającego prerelease, `run_tests.py` + `cargo check && cargo test` PASS.

**Mikro-prompt do wklejenia (Sesja S6B):**
```text
Realizujemy Sesję S6B z docs/STABILIZATION_420_PLAN.md: Kanał Beta/Pre-release (Decyzja 5A), GitHub Actions i sync strony, wsparcie Intel Mac x86_64 (Decyzja 7A) oraz sprzątanie martwych resztek.

ZASADY:
- Przeczytaj docs/DEV_STATE.md oraz docs/STABILIZATION_420_PLAN.md (Sekcja S6B i decyzje 5A, 7A).
- Pamiętaj: `setupfiles/windows-setup.ps1` musi pozostać czystym ASCII bez BOM! Wszystkie 11 `src/i18n/*.json` muszą mieć 100% parzystość kluczy, zero emoji i wyłącznie `-`.
- Sprawdź raport/open/ i krótko zrelacjonuj stan w odpowiedzi (przeniesienie raportów nastąpi w S8).

DO WDROŻENIA:
1. Obsługa Beta / Pre-release (`Decyzja 5A`, zgodnie z założeniami Punktu 21 a-e):
   - Instalator Rust (`engine.rs`, `main.rs`) i Python CLI (`setup.py`): odczytuj pole `"prerelease"` z API GitHuba (i wykrywaj sufiks `-beta`/`-alpha`/`-rc` na GitLabie); nadawaj wersjom testowym etykietę `BETA`/`PRERELEASE`, a zieloną plakietkę `LATEST` i domyślne zaznaczenie zawsze przypisuj najnowszemu **STABILNEMU** wydaniu.
   - Skrypty rozruchowe (`windows-setup.ps1`, `linux-setup.sh`, `mac-setup.sh`): w ścieżce fallback API filtruj `prerelease == false` i pobieraj `setup.py` z docelowego tagu zamiast na ślepo z `main`.
   - Aplikacja (`settings_defaults.py`, `settings_dialog.py`, `update_dialog.py`, `main_window.py`): dodaj w Ustawieniach przełącznik „Powiadamiaj też o wersjach beta” (domyślnie `False`). Zgodnie z `Decyzja 5A`: gdy użytkownik ma stabilną wersję i przełącznik OFF -> tylko stabilne; gdy ma przełącznik ON LUB aktualnie uruchomioną wersję `-beta` -> sprawdzaj też `/releases` (prerelease), pokazując wyraźną plakietkę `BETA`, ostrzeżenie i link do release notes na GitHubie.
   - Napraw w `update_dialog.py`: czytaj najpierw zdalne release notes z GitHuba dla nowej wersji (zamiast lokalnego starego `release_notes.json`!) oraz zainicjalizuj `self._latest_ver` / `self._current_ver` w `__init__`; przekazuj `--version <target>` do `updater.py` we wszystkich ścieżkach aktualizacji.
   - Napraw `updater.py:parse_version`, aby `4.1.2 < 4.2.0-beta < 4.2.0-beta.2 < 4.2.0` (obecnie `4.2.0-beta.2` parsuje się jako `(4, 2, 2)`!).
2. GitHub Actions i ochrona produkcyjnej strony:
   - `.github/workflows/build-installer.yml`: usuń `created` z wyzwalacza `release`, dodaj `concurrency`, ustawiaj `prerelease: true` w `action-gh-release` dla tagów z `-` (`-beta`/`-rc`/`-alpha`).
   - `.github/workflows/sync-website.yml` & `scripts/sync_website_release.py`: dodaj twardą blokadę dla prerelease / tagów z `-`, aby wersja beta nigdy nie nadpisywała produkcyjnej strony pobierania; dodaj `concurrency`.
3. Wsparcie dla Intel Mac `x86_64` (`Decyzja 7A`):
   - UWAGA po `S2B`: Intel Mac `x86_64` to już zwykły `StandardCpu` z `cpu_fw` (`faster-whisper` `int8`), więc ta sesja tylko WERYFIKUJE detekcję architektury i brak pobierania binarki `arm64` `whisper-server`, bez dokładania nowego silnika.
   - Napraw wykrywanie architektury `arm64` vs `x86_64` na macOS w `engine.rs`, `setup.py`, `updater.py`, `self_heal.py` i `transcription.py`: na Apple Silicon zostaje `mlx-whisper`, natomiast na Intel Mac `x86_64` nie pobieraj binarki `arm64` i nie kasuj jedynego działającego silnika (utrzymaj bezpiecznie CPU `faster-whisper` albo właściwą binarkę `x86_64`, weryfikując w `self_heal.py`).
4. Sprzątanie martwych resztek po starym silniku:
   - Zmień zapomniane domyślne `'medium'` w `src/engine/audio_engine.py:734` na helper domyślnego modelu z S1B (po `S2B` helper zwraca `large-v3` wszędzie, więc sprawdź, że żaden stary `'medium'`/`'large-v3-turbo'` nie został jako fallback), usuń martwe `snap_max` i `mouse_rmb_mode` (z `settings_defaults.py`, `settings_dialog.py`, `osdoc.py`, `src/i18n/*.json`) oraz przetłumacz `sec_sc_timeline` w `fr.json` i `it.json`.

WERYFIKACJA:
- Dodaj testy regresyjne w `tests/` i `installer/src/engine.rs` (sortowanie wersji z betami, wybór `LATEST` na stabilnym, kanał Beta `5A`, zdalne release notes, Intel Mac `x86_64`, blokada prerelease w `sync_website_release.py`, 11-językowa parzystość i18n).
- Wygeneruj i obejrzyj PNG okna `UpdateNotifyDialog` (wariant Beta) oraz opcji w Ustawieniach przez `read_file`.
- Uruchom `python3 run_tests.py`, `python3 -m compileall src`, import GUI offscreen, `cd installer && cargo check && cargo test`.
- Zaktualizuj `docs/DEV_STATE.md`, odhacz `S6B` w `docs/STABILIZATION_420_PLAN.md`, zsynchronizuj `/mnt/dump/BadWords FILES/` i przygotuj devlog `reddit-devlog`.
```

---

### S8. Finalne naprawy (`#015`, `#016`, sync dźwięku, responsywność UI) i zacementowanie `4.2.0`

- **Cel:** Domknięcie dwóch nowych otwartych raportów (`#015` na macOS i `#016` na Win11) oraz dwóch regresji zgłoszonych przez PO przed wydaniem stabilnym (rozjechana synchronizacja dźwięku odtwarzania względem playheada i transkrypcji na Windows oraz globalne spowolnienie aplikacji i freezy UI przy otwieraniu Ustawień i odpalaniu Analizy na różnych urządzeniach), a następnie kompleksowa weryfikacja integracyjna wszystkich zmian z sesji `S0`-`S6B` na żywo i w obu maszynach wirtualnych (`badwords-win11`, `badwords-linux-kde`), uzupełnienie brakujących `# INVARIANT:` i testów regresyjnych, formalne zamknięcie i przeniesienie wszystkich 10 raportów (`#007`-`#016`) z `raport/open/` do `raport/resolved/`, ostateczne zacementowanie Sekcji 12 w `docs/CEMENTED.md`, aktualizacja `src/config/release_notes.json`, `CHANGELOG.md` i podbicie wersji na stabilne `4.2.0`.
- **Zakres plików:** `src/main.py` (`#015`), `src/engine/audio_engine.py` i pozostałe `subprocess(..., text=True)` (`#016`), system odtwarzania/zegara audio vs playhead (`src/gui/`, `src/engine/`), ścieżki blokujące główny wątek GUI przy otwieraniu `SettingsDialog` i starcie `Analizy`, `tests/`, komentarze `# INVARIANT:` w zmienionych modułach, `raport/open/` -> `raport/resolved/`, `docs/CEMENTED.md` (Sekcja 12), `docs/DEV_STATE.md`, `docs/STABILIZATION_420_PLAN.md`, `src/config/app_constants.py`, `installer/Cargo.toml`, `src/config/release_notes.json`, `CHANGELOG.md`.
- **Przypisane raporty:** Naprawa `#015` i `#016` oraz zamknięcie wszystkich 10 raportów: `#007`, `#008`, `#009`, `#010`, `#011`, `#012`, `#013`, `#014`, `#015`, `#016`.
- **Ryzyka regresji:** Wypchnięcie `4.2.0` z desynchronizacją audio względem playheada, freeze'ami GUI na słabszych/innych urządzeniach lub niedopatrzonymi interakcjami między sesjami - dlatego najpierw diagnozujemy i naprawiamy przyczyny (#015, #016, audio sync, UI freeze), a potem robimy pełny przelot end-to-end.
- **Definition of Done:** Naprawione i przetestowane `#015`, `#016`, synchronizacja zegara audio z playheadem i brak blokowania UI (>15 ms) przy otwieraniu Ustawień i odpalaniu Analizy; 100% zielonych testów Python + Cargo + kompilacja + import GUI, czysty przelot w `badwords-win11` i `badwords-linux-kde`, puste `raport/open/` (wszystkie 10 przeniesione z kompletnym `fix_note` do `raport/resolved/`), finalna Sekcja 12 w `docs/CEMENTED.md`, zaktualizowane `release_notes.json` i `CHANGELOG.md`, krótka polska checklista ostatnich testów ręcznych dla PO przed tagiem `4.2.0` oraz gotowy wydaniowy devlog `r/BadWordsApp`.

**Mikro-prompt do wklejenia (Sesja S8):**
```text
Realizujemy finalną Sesję S8 z docs/STABILIZATION_420_PLAN.md: Naprawa otwartych regresji (#015, #016, desync dźwięku, spowolnienia/freezy UI) oraz finalne zacementowanie silnika 4.2.0 i przygotowanie wydania stabilnego.

ZASADY:
- Przeczytaj docs/DEV_STATE.md, docs/STABILIZATION_420_PLAN.md, docs/CEMENTED.md (Sekcja 12) oraz raport/open/2026-12-02_015_* i raport/open/2026-12-02_016_*.
- Zweryfikuj, że poprzednie sesje (poza S6A punkt kontrolny VM/Windows, które zamykasz teraz w S8) mają gotowy kod i testy.
- Używaj wyłącznie `-` (zero długich myślników).

DO WDROŻENIA I WERYFIKACJI:
1. Napraw PRZED wydaniem oba nowe raporty z `raport/open/` (#015 i #016):
   - `#015` (macOS arm64, `main.py:302`): napraw `RuntimeError: libshiboken: Please destroy the QApplication singleton before creating a new QApplication instance.` przy starcie aplikacji (sprawdź BootSplash / ewentualne okna przed `main()` / ponowne użycie lub bezpieczne zamknięcie instancji `QApplication`) i dodaj test regresyjny.
   - `#016` (Win11 AMD64, `src/engine/audio_engine.py:199`): napraw `UnicodeDecodeError: 'charmap' codec can't decode byte 0x81` w `extract_and_concat_source_audio` przez wymuszenie `encoding="utf-8", errors="replace"` ORAZ przeprowadź audyt wszystkich pozostałych wywołań `subprocess.run(..., text=True)` / `Popen(..., text=True)` w `src/`, aby żadne nie korzystało z domyślnego `cp1252` na Windows; dodaj test regresyjny.
2. Zdiagnozuj i napraw całkowity desync dźwięku odtwarzania względem timeline'u i transkrypcji (zgłoszone przez PO na laptopie Windows):
   - Objaw: aktualna pozycja playheada na timeline i podświetlanie słów w transkrypcie wyprzedzają realny dźwięk (to, co wypowiada lektor, słychać dopiero po wyraźnej chwili względem wskaźnika).
   - Sprawdź zegar odtwarzania (`QMediaPlayer` / `QAudioSink` / buforowanie audio / opóźnienie urządzenia wyjściowego Windows lub podglądu FLAC / korekcję zegara playheada i kompensację latencji backendu audio), znajdź dokładną przyczynę rozjazdu i zsynchronizuj ruch playheada oraz podświetlenia z rzeczywistym wyjściem audio; dodaj testy regresyjne.
3. Zdiagnozuj i napraw globalne spowolnienie aplikacji i freezy UI na różnych urządzeniach (zgłoszone przez PO):
   - Objaw: cały program wyraźnie wolniej reaguje na różnych komputerach, a w szczególności otwieranie Ustawień oraz uruchamianie Analizy zawiesza (freezuje) interfejs UI.
   - Zmierz czasy na głównym wątku GUI (>15 ms) przy starcie aplikacji, otwieraniu `SettingsDialog` (np. synchroniczne podprocesy, skanowanie dysku/fontów/urządzeń audio/Resolve, budowanie zakładek, ciężkie QSS) oraz przy kliknięciu `Analyze` (przygotowanie audio/proxy/podprocesów/czyszczenie poprzedniej sesji na wątku głównym, timery/pętle w tle). Przenieś blokujące operacje do wątków roboczych (`QThread`), wyeliminuj zbędne synchroniczne wywołania i potwierdź poprawę czasu reakcji pomiarami oraz testami regresyjnymi.
4. Pełny audyt niezmienników i testów (po poprawkach z pkt 1-3):
   - Upewnij się, że wszystkie kluczowe ustalenia z S1A-S8 mają komentarze `# INVARIANT:` w kodzie oraz testy blokujące regresję w `tests/` i `installer/src/engine.rs` (dokończ również sprawdzenie kompilacji Windows z checklisty S6A: `x86_64-pc-windows-msvc` lub CI/`badwords-win11`).
   - Uruchom: `python3 run_tests.py`, `python3 -m compileall src`, `_BW_AUTO_HEAL_ATTEMPTED=1 PYTHONPATH=src QT_QPA_PLATFORM=offscreen python3 -c "import gui; print('GUI OK')"`, `cd installer && cargo check && cargo test`.
5. Pełny przelot w maszynach wirtualnych (`badwords-win11` i `badwords-linux-kde`):
   - Zweryfikuj świeżą instalację, aktualizację z `4.1.2` -> `4.2.0` (zero okna Naprawy, pre-download modeli), szybkie i nieblokujące otwieranie Ustawień oraz start Analizy, zsynchronizowane odtwarzanie audio względem playheada/transkrypcji, transkrypcję z polską ścieżką, responsywność wykresu fali, `Keep centered`, dolny pasek odtwarzania, Standalone/Compare + Undo, eksport `.ogg -> .wav` i Stereo -> 2x Mono.
   - Zrób przeglądowe zrzuty PNG i obejrzyj każdy przez `read_file` (oraz wyczyść stare nieużywane artefakty >= 2 dni z `tests/artifacts/`).
6. Zamknięcie wszystkich 10 raportów z `raport/open/` (`#007`-`#016`):
   - Dla każdego raportu potwierdź, że przyczyna została naprawiona i przetestowana, zaktualizuj `report.json` (`status="resolved"`, `resolved_at`, `resolved_by="Agent AI"`, precyzyjne `fix_note` z listą plików i testów) oraz przenieś wszystkie foldery z `raport/open/` do `raport/resolved/`.
7. Finalne zacementowanie i metadane `4.2.0`:
   - Zaktualizuj Sekcję 12 w `docs/CEMENTED.md` (status `CEMENTED`, pełna lista plików, niezmienników i testów po stabilizacji) oraz sprawdź limit `< 4000` znaków w `.agents/rules/architecture.md` i `.agents/rules/lessons_and_standards.md`.
   - Zaktualizuj wersję na `4.2.0` (`src/config/app_constants.py`, `installer/Cargo.toml`), przygotuj stabilne `src/config/release_notes.json` i `CHANGELOG.md`, odhacz `S6A` (jeśli VM/Windows zaliczone) i `S8` w `docs/STABILIZATION_420_PLAN.md`, zaktualizuj `docs/DEV_STATE.md`.
   - Zsynchronizuj `/mnt/dump/BadWords FILES/`, przygotuj wydaniowy devlog `r/BadWordsApp` (z angielskimi PNG nowych widoków) oraz krótką polską checklistę ostatnich testów ręcznych (DaVinci Resolve Free 21.1+ / Studio / macOS Bridge / laptop Windows sync audio / i5-6500) przed otagowaniem `4.2.0`.
```
