<!--
Copyright (c) 2026 Szymon Wolarz
Licensed under the MIT License. See LICENSE file in the project root for full license information.
-->

# Plan wdrożenia BadWords: Workflow AI, Łatka 4.2.3, Generator UI, Dokumentacja i Strona WWW

> **Dokument roboczy dla Product Ownera (tymczasowy - do usunięcia po weryfikacji końcowej).**
> Po zakończeniu wszystkich sesji i weryfikacji przez **Prompt końcowy** ten plik zostanie usunięty z `docs/`, a jego zwięzłe angielskie podsumowanie trafi do `docs/archive/IMPLEMENTATIONS.md`.

## Spis treści

- [Zatwierdzone decyzje PO](#zatwierdzone-decyzje-po)
- [Checklista postępu](#checklista-postępu)
- [Sesja 3: Generator zrzutów i mockupów UI (Notatka 021)](#sesja-3-generator-zrzutów-i-mockupów-ui-notatka-021)
- [Sesja 4: Nowe README i automatyczny sync dokumentacji (Notatka 026 część 1)](#sesja-4-nowe-readme-i-automatyczny-sync-dokumentacji-notatka-026-część-1)
- [Sesja 5: Pełna angielska dokumentacja użytkownika i grafiki (Notatka 026 część 2)](#sesja-5-pełna-angielska-dokumentacja-użytkownika-i-grafiki-notatka-026-część-2)
- [Sesja 6: Interaktywny dashboard przedwydaniowy na localhost (Notatka 024 część 1)](#sesja-6-interaktywny-dashboard-przedwydaniowy-na-localhost-notatka-024-część-1)
- [Sesja 7: Propozycja i wdrożenie redesignu strony WWW (Notatka 024 część 2a)](#sesja-7-propozycja-i-wdrożenie-redesignu-strony-www-notatka-024-część-2a)
- [Sesja 8: Auto-sync strony po wydaniu i recenzja w dashboardzie (Notatka 024 część 2b)](#sesja-8-auto-sync-strony-po-wydaniu-i-recenzja-w-dashboardzie-notatka-024-część-2b)
- [Prompt końcowy: Weryfikacja całości w pierwszym czacie](#prompt-końcowy-weryfikacja-całości-w-pierwszym-czacie)

---

## Zatwierdzone decyzje PO

1. **Workflow AI i skille (`#027`)**: Wdrożono 4 nowe skille (`implementation-planning`, `ui-visual-qa`, `vm-verification`, `release-and-website`), zaktualizowano reguły (`< 4000` znaków), a 5 starych planów 4.2.0/4.2.1 zarchiwizowano po angielsku w `docs/archive/IMPLEMENTATIONS.md` i usunięto z `docs/`.
2. **Publikacja łatki `4.2.3` (`#023` + `#022`)**: Kod dla `#023` i `#022` jest już wdrożony, ale samo **wypuszczenie tagu i wydania `4.2.3` wstrzymujemy do końca wszystkich sesji**, żeby przetestować publikację `4.2.3` już przez nowy interaktywny dashboard na `localhost` (Sesja 6 / Sesja 8).
3. **Formatowanie i historia release notes (`#022`)**: Stare wydania (`4.2.0`-`4.2.2`) pozostają w swoich tagach (okno ładnie je formatuje z istniejących plików `release_notes.json`), natomiast nowy, zwięzły i ludzki styl Markdown (wyłącznie po angielsku) obowiązuje od `4.2.3` w górę.
4. **Materiały do generatora grafik (`#021`)**:
   - Realny angielski projekt z analizy `.ogg` (ze scenariuszem, markerami i ciszą): `.dev_workspace/mockup_assets/demo.bws` (poza gitem). Dzięki temu okno eksportu pokazuje też prawdziwą sekcję konwersji `.ogg -> .wav`.
   - Plik `.dev_workspace/mockup_assets/demo_frame.png.placeholder` zostawiamy nietknięty jako przypomnienie dla PO; dopóki nie pojawi się właściwy obrazek `demo_frame.png` / `.jpg`, generator ma podstawiać sensowną domyślną klatkę wideo w podglądzie.
   - Dwa tryby wyjścia: **RAW** (czysty zrzut bez tła i cienia - do wewnętrznej weryfikacji agenta oraz na stronę WWW, gdzie grafiki dostają własną obwódkę) oraz **Reddit** (PNG z kanałem alfa i leciutkim, miękkim cieniem/fadem wokół krawędzi).
5. **Hosting i automatyczny sync `badwords.dev` (`#026` + `#024`)**:
   - Na Frog VPS (`frog@100.107.9.8`, alias `callfrog`) działa już co 15 minut skrypt `/usr/local/bin/badwords-website-sync.sh` (symlink `/etc/periodic/15min/badwords-website-sync`), który sprawdza ostatni commit w `website/` na gałęzi `main` GitHuba i automatycznie wdraża zawartość `website/` do `/var/www/badwords/` za Nginxem + Cloudflare Tunnel.
   - Oznacza to, że po każdym pushu (lub automatycznym commicie GitHub Action) aktualizującym `website/`, strona `badwords.dev` i `badwords.dev/docs` odświeżają się na żywo maksymalnie w 15 minut. Pamiętaj o podbijaniu `?v=` na zmienianych CSS/JS/obrazkach.
6. **Bramka wydaniowa (`#024`)**: Przed wypchnięciem tagu agent szykuje pełne release notes ze wszystkich kanałów, zmiany strony i świeże screeny, otwiera dashboard na `localhost` i czeka w tle na zatwierdzenie PO; po akceptacji publikujemy commit/tag/release, a GitHub Action po zbudowaniu instalatorów cicho dopisuje rozmiary binariów.
7. **Instalacja w dokumentacji (`#026`)**:
   - Instrukcje komend terminala i bezpośredniego pobierania zostają w `README.md` na GitHubie oraz na podstronie `/download` strony WWW.
   - W zsynchronizowanym poradniku użytkownika (`badwords.dev/docs` + pliki `.md` na GitHubie) zostawiamy zwięzły opis wszystkich **5 opcji instalatora** (`[1]` Install/Update, `[2]` Repair, `[3]` Move, `[4]` Reset, `[5]` Uninstall) z krótkim linkiem do `/download`, oraz dopisujemy **tylko w dokumentacji jako funkcję developerską**, że naciśnięcie klawisza `D` na ekranie wyboru tych 5 opcji otwiera menu pozwalające pobrać i zainstalować **konkretny branch** z repozytorium.

---

## Checklista postępu

- [x] **Sesja 1 (`#027`)** - Nowe skille workflow (`implementation-planning`, `ui-visual-qa`, `vm-verification`, `release-and-website`), reguły `< 4000` znaków, archiwizacja 5 starych planów do `docs/archive/IMPLEMENTATIONS.md`
- [x] **Sesja 2 (`#023` + `#022`)** - Naprawa auto-startu proxy FFmpeg dla pojedynczych plików wideo w trybie File + lokalizacja `Cancel` -> `Anuluj`, customowy Markdown w oknie aktualizacji, przełącznik wersji `< vX.Y.Z >`, pobieranie `release_notes.json` z tagu i zielony link GitHub
- [x] **Sesja 3 (`#021`)** - Nowy, elastyczny generator zrzutów i mockupów UI (`.bws` z `.dev_workspace/mockup_assets/demo.bws`, klatka wideo + fallback, dowolne wymiary i wycinki, RAW vs Reddit alfa+cień)
- [x] **Sesja 4 (`#026` część 1)** - Struktura folderów `.md` na GitHubie, automatyczny generator `website/docs/index.html` + GitHub Action syncu, odświeżone i odchudzone `README.md` z grafikami z `#021`
- [x] **Sesja 5 (`#026` część 2)** - Pełna angielska dokumentacja użytkownika v4.2.x (prosty start + opis każdego elementu aplikacji + 5 opcji instalatora z klawiszem `D`) + komplet świeżych grafik z `#021` + weryfikacja `badwords.dev/docs`
- [x] **Sesja 6 (`#024` część 1)** - Stały, wielokrotnego użytku interaktywny dashboard przedwydaniowy na `localhost` (wszystkie kanały release notes z edycją, uwagi, suwak przed/po, link do podglądu strony, osobny przycisk szybkiego zatwierdzenia, nasłuchiwanie agenta w tle)
- [x] **Sesja 7 (`#024` część 2a)** - Audyt 12 podstron `website/`, propozycja redesignu do akceptacji PO -> po zatwierdzeniu wdrożenie redesignu, sekcji nowości i świeżych grafik RAW -> WebP z `#021`
- [x] **Sesja 8 (`#024` część 2b)** - Rozbudowa automatu synchronizacji po wydaniu, pełna recenzja nowej strony i wydania `4.2.3` w nowym dashboardzie na `localhost` (suwak przed/po), poprawki PO (`Core Modules`, heatmapa, alignment, regex fix) zaaplikowane i zatwierdzone lokalnie (`push` oraz tag/publikacja `4.2.3` celowo wstrzymane do wykonania przez PO po weryfikacji końcowej)

---

## Sesja 3: Generator zrzutów i mockupów UI (Notatka 021)

Skopiuj poniższy prompt do **nowego, czystego czatu**:

````markdown
Realizujemy **Sesję 3** z planu `docs/PLAN_WDROZENIA_423_UX_DOCS_WEB.md` (Notatka `#021`: rozbudowa narzędzia do generowania zrzutów i mockupów UI dla agenta AI).

Najpierw w trybie **read-only** przeczytaj:
1. `docs/DEV_STATE.md`, `docs/PLAN_WDROZENIA_423_UX_DOCS_WEB.md` oraz `raport/notes/2026-12-07_021_ulepszyx_generator_grafik_dodac_zapi/triage.md`
2. Skille `.agents/skills/ui-visual-qa/SKILL.md`, `.agents/skills/reddit-devlog/SKILL.md` oraz `.agents/skills/session-closeout/SKILL.md`
3. Obecny skrypt `.agents/skills/reddit-devlog/scripts/capture_ui.py` oraz `src/engine/preferences.py` (`load_bws`), `src/gui/components/video_preview.py`, `src/gui/main_window.py`, `src/gui/dialogs/export_dialog.py`, `src/gui/dialogs/settings_dialog.py`, `src/gui/dialogs/update_dialog.py`
4. Zawartość lokalnego folderu `.dev_workspace/mockup_assets/` (znajduje się tam realny angielski projekt `demo.bws` z pliku `.ogg`, ze scenariuszem i markerami, oraz pusty plik `demo_frame.png.placeholder` - zostaw ten plik placeholder nietknięty!).

Cel i wymagania (Sesja 3 / `#021`):
1. Zbuduj prosty, bardzo czytelny dla agenta AI, uniwersalny generator zrzutów i mockupów UI (np. w `scripts/capture_ui.py` lub z zachowaniem kompatybilności wrappera w `.agents/skills/reddit-devlog/scripts/capture_ui.py`), używany przez `ui-visual-qa`, `reddit-devlog`, dokumentację (`#026`) oraz stronę WWW (`#024`).
2. **Realne dane z `.bws`**:
   - Domyślnie ładuj `.dev_workspace/mockup_assets/demo.bws` (z fallbackiem na wbudowane dane testowe tylko gdy plik nie istnieje lub użytkownik poda `--mock`).
   - Wczytuj realny `words_data`, prawdziwą falę dźwiękową z `audio/source.flac` (przez realny `WaveformExtractor`/`WaveformPeaks`), realne markery (`auto_cut_colors`), `script_content` (do panelu Script Comparison i widoku Side-by-Side) oraz metadane `.ogg` (aby `ExportDialog` pokazywał realny banner konwersji `.ogg -> .wav`).
3. **Opcjonalna klatka wideo z eleganckim fallbackiem**:
   - Jeśli w `.dev_workspace/mockup_assets/` istnieje realny plik obrazka (`demo_frame.png` / `demo_frame.jpg` / `demo_frame.webp` albo podany przez `--video-frame`), wstaw go do `VideoPreviewWidget`.
   - Jeśli go nie ma (jest tylko pusty `demo_frame.png.placeholder`), automatycznie wygeneruj/podstaw estetyczną, realistyczną, minimalistyczną klatkę zastępczą w proporcjach 16:9 (bez obciachowego "placeholder text", pasującą do ciemnego stylu studia montażowego) - NIE usuwaj ani nie nadpisuj `demo_frame.png.placeholder`.
4. **Elastyczne wymiary, proporcje, stany i wycinki (koniec z ciasnym 720p)**:
   - Pełna kontrola rozmiaru okna (`--width`, `--height`, domyślnie np. `1600x960` lub `1920x1080`, `--scale` 75-200%, `--lang` domyślnie `en`).
   - Możliwość wykonania zrzutu:
     - całego okna w dowolnym stanie (ekran powitalny Resolve/File, przetwarzanie, edytor, widok Side-by-Side, otwarte dowolne panele boczne lewy/prawy, ustawiona pozycja playheada `--playhead`, zoom osi czasu, zaznaczone słowa, dowolna zakładka `SettingsDialog`, `ExportDialog`, `UpdateNotifyDialog`),
     - **wyizolowanego pojedynczego elementu lub obszaru** (`--element <nazwa>`, np. `waveform_timeline`, `video_preview`, `audio_preview`, `transcript`, `sidebar_left`, `sidebar_right`, `top_bar`, `titlebar`, lub dowolny `objectName` widgetu + opcjonalny margines `--pad` albo kadr `--crop x,y,w,h`).
   - Dodaj komendę `--list` wypisującą czytelnie wszystkie dostępne widoki, elementy i stany, aby każdy przyszły agent wiedział dokładnie jak użyć narzędzia bez zgadywania.
5. **Dwa tryby wyjścia (`--mode`)**:
   - `raw` (domyślny do testów UI, inspekcji agenta, dokumentacji i strony WWW): idealnie czysty, ostry zrzut PNG bez żadnego tła, ramki ani cienia.
   - `reddit`: PNG z **kanałem alfa (przezroczyste tło)**, zaokrąglonymi rogami (jeśli pasuje do wycinka) i **leciutkim, miękkim cieniem/fadem** wokół krawędzi, który subtelnie odcina zrzut od jasnego i ciemnego tła na Reddicie.
6. Zaktualizuj instrukcje użycia w `.agents/skills/reddit-devlog/SKILL.md` oraz `.agents/skills/ui-visual-qa/SKILL.md`.

Weryfikacja i zamknięcie:
- Napisz testy w `tests/test_mockup_capture_tool.py` sprawdzające ładowanie realnego `.bws` (lub tymczasowego `.bws` w CI bez `.dev_workspace`), klatkę fallback, tryby `raw` i `reddit` (weryfikacja kanału alfa + miękkiego cienia wokół krawędzi), dowolne wymiary oraz wycinki pojedynczych elementów.
- Wygeneruj zestaw próbnych PNG do `tests/artifacts/` (m.in. pełny edytor 1600x960 RAW, wycinek samej osi czasu w trybie `reddit` z alfa+cieniem, Side-by-Side, `ExportDialog` z `.ogg`) i **obejrzyj KAŻDY PNG przez `read_file`** (popraw ewentualne przycięcia lub wady wizualne).
- Uruchom pełne sprawdzenie (`python3 -u run_tests.py`, `python3 -m compileall src`, offscreen `import gui`).
- Oznacz notatkę `#021` jako `"status": "done"` w `raport/notes/2026-12-07_021_ulepszyx_generator_grafik_dodac_zapi/note.json`, odhacz `[x]` przy Sesji 3 w `docs/PLAN_WDROZENIA_423_UX_DOCS_WEB.md`, zaktualizuj `docs/DEV_STATE.md`, usuń stare artefakty `>= 2 dni` z `tests/artifacts/` i zamknij zgodnie z `session-closeout` (commit + `git push all main`).
- Odpowiedz po polsku bez długich myślników (`-` tylko), z opisem nowych możliwości narzędzia i linkami do wygenerowanych podglądów.
````

---

## Sesja 4: Nowe README i automatyczny sync dokumentacji (Notatka 026 część 1)

Skopiuj poniższy prompt do **nowego, czystego czatu** (po zakończeniu Sesji 3):

````markdown
Realizujemy **Sesję 4** z planu `docs/PLAN_WDROZENIA_423_UX_DOCS_WEB.md` (Notatka `#026` część 1: architektura nowej dokumentacji `.md` na GitHubie, automatyczny generator `website/docs/index.html` + GitHub Action oraz odświeżone `README.md`).

Najpierw w trybie **read-only** przeczytaj:
1. `docs/DEV_STATE.md`, `docs/PLAN_WDROZENIA_423_UX_DOCS_WEB.md`, `docs/PO_STANDARDS.md` oraz `raport/notes/2026-12-08_026_ogarnac_readme_dokumentacje_i_guidy/triage.md` (obejrzyj też `img_1.jpg` i `img_2.jpg` w tym folderze).
2. `README.md`, `docs/USER_GUIDE.md`, `website/docs/index.html`, `website/assets/js/main.js`, `website/assets/css/styles.css`, `.github/workflows/sync-website.yml` oraz nowy generator zrzutów UI z Sesji 3.
3. Skille `.agents/skills/ui-visual-qa/SKILL.md`, `.agents/skills/release-and-website/SKILL.md`, `.agents/skills/session-closeout/SKILL.md`.

Cel i wymagania (Sesja 4 / `#026` cz. 1):
1. **Struktura nowej angielskiej dokumentacji na GitHubie (jedno źródło prawdy)**:
   - Zaprojektuj czystą strukturę w osobnych folderach `.md`, np.:
     - `docs/guide/` (User Guide - priorytet główny, uporządkowane numerowane pliki `.md` w logicznej kolejności pracy: Quickstart, Installer & Setup Options, DaVinci Resolve, Standalone File Mode, AI Models & Hardware, Transcript Editor & Markers, Script Comparison & Side-by-Side, Silence Tuning & Fillers, Waveform & Video Preview, Assembly & Multi-NLE Export, Settings & Shortcuts, Troubleshooting & Support),
     - `docs/technical/` (osobny folder dla dokumentacji technicznej "dla geeków" - na tym etapie tylko lekki, czysty przegląd architektury i przepływu danych, niski priorytet, wyraźnie oddzielony od poradnika użytkownika).
   - Przygotuj `docs/guide/README.md` (spis rozdziałów dla czytelników GitHuba) oraz szkielet wszystkich rozdziałów z frontmatterem/metadanymi (`title`, `slug`, `keywords` pod wyszukiwarkę na `badwords.dev/docs`).
2. **Automatyczny generator `website/docs/index.html` (1:1 sync z zachowaniem wyglądu)**:
   - Napisz skrypt `scripts/build_website_docs.py`, który kompiluje pliki `.md` z `docs/guide/` bezpośrednio do `website/docs/index.html`.
   - **Krytyczne wymaganie wizualne**: zachowaj w 100% obecny ciemny wygląd, lewy panel nawigacji, pasek wyszukiwarki `Search docs` (działający identycznie z `website/assets/js/main.js`!), lightbox obrazków, metatagi SEO/OpenGraph i wersjonowanie `?v=` ze zrzutów `img_1.jpg` / `img_2.jpg`.
   - Automatyczne kopiowanie/konwersja obrazków dokumentacji (do ostrego WebP w `website/assets/img/docs/`) i mapowanie linków względnych między rozdziałami `.md` na kotwice `#slug` na stronie WWW.
   - Pamiętaj o regule z decyzji PO: pełne komendy terminala do instalacji zostają w `README.md` (tylko GitHub) i na `/download`, natomiast w poradniku użytkownika (`docs/guide/` -> `/docs`) zostaje zwięzły opis **5 opcji instalatora** z linkiem do `/download` oraz dopisek developerski o klawiszu `D` (wybór konkretnego brancha na ekranie wyboru 5 opcji).
3. **Automatyczne odświeżanie po zmianach w `.md`**:
   - Dodaj workflow GitHub Actions (np. `.github/workflows/sync-docs.yml`) uruchamiany przy pushu do `docs/guide/**` (oraz `workflow_dispatch`), który odpala `scripts/build_website_docs.py` i commituje zmieniony `website/docs/index.html` + grafiki na `main` (dzięki działającemu co 15 min skryptowi `/usr/local/bin/badwords-website-sync.sh` na Frog VPS zmiany trafią automatycznie na `https://badwords.dev/docs`!).
4. **Odświeżone i odchudzone `README.md`**:
   - Zachowaj dotychczasową estetykę (`repo/banner.svg`, ikony wektorowe z `repo/icons/`, odznaki platform i linki na górze).
   - Złagodź ramkę statusu v4 (usuń stary kontekst 3.2.4/PyAV; uczciwie zaznacz, że v4 jest już znacznie stabilniejsza, choć nadal aktywnie rozwijana i mogą zdarzyć się drobne błędy).
   - **Nie zamieniaj README w sam spis treści!** Zostaw na głównym README najważniejsze podstawy (czym jest BadWords, kluczowe funkcje w zwięzłych punktach, jak działa, sekcję instalacji wyłącznie na GitHubie oraz świeże, ostre zrzuty ekranu wygenerowane narzędziem z Sesji 3 na `demo.bws` w trybie RAW), a długie, przeładowane detale wyprowadź linkami do konkretnych rozdziałów w `docs/guide/`.
   - Pamiętaj: wyłącznie głos solo-deva (`I` / `my`, zero `we`/`our`/`us`), zero długich myślników (`\u2014`/`\u2013`), zero nieaktualnych wzmianek (np. popraw z `q5_0` na realny stan ASR v2: CUDA, Vulkan FP16/`q8_0`, CPU `faster-whisper` `int8`, Apple MLX + ONNX aligner).

Weryfikacja i zamknięcie:
- Napisz testy w `tests/test_docs_sync_builder.py` sprawdzające deterministyczne budowanie `website/docs/index.html` z `docs/guide/*.md`, obecność wyszukiwarki, kotwic, brak długich myślników i brak martwych linków lokalnych w `README.md`.
- Obejrzyj przez `read_file` wszystkie nowe grafiki wygenerowane dla `README.md` (i sprawdź `website/docs/index.html` lokalnie).
- Uruchom `python3 -u run_tests.py`.
- Odhacz `[x]` przy Sesji 4 w `docs/PLAN_WDROZENIA_423_UX_DOCS_WEB.md` (notatkę `#026` zostawiamy jeszcze `"open"` do zakończenia Sesji 5!), zaktualizuj `docs/DEV_STATE.md` i wykonaj `session-closeout` (commit + `git push all main`).
- Odpowiedz po polsku bez długich myślników.
````

---

## Sesja 5: Pełna angielska dokumentacja użytkownika i grafiki (Notatka 026 część 2)

Skopiuj poniższy prompt do **nowego, czystego czatu** (po zakończeniu Sesji 4):

````markdown
Realizujemy **Sesję 5** z planu `docs/PLAN_WDROZENIA_423_UX_DOCS_WEB.md` (Notatka `#026` część 2: napisanie kompletnej, przystępnej angielskiej dokumentacji użytkownika v4.2.x w `docs/guide/`, wygenerowanie kompletu świeżych grafik i wycinków UI narzędziem z `#021` oraz pełna synchronizacja i weryfikacja `badwords.dev/docs`).

Najpierw w trybie **read-only** przeczytaj:
1. `docs/DEV_STATE.md`, `docs/PLAN_WDROZENIA_423_UX_DOCS_WEB.md` oraz `raport/notes/2026-12-08_026_ogarnac_readme_dokumentacje_i_guidy/triage.md`
2. Strukturę `docs/guide/` i skrypt `scripts/build_website_docs.py` z Sesji 4
3. `docs/USER_GUIDE.md` (żeby zachować i przearanżować aktualne pojęcia z 3.2.4, zamiast pisać bez sensu wszystko od zera, ale dokładnie dopasowując każdy szczegół do realnego 4.2.x!)
4. `src/i18n/en.json` oraz kluczowe widoki/panele/dialogi w `src/gui/` (żeby NIE zmyślić żadnej nazwy przycisku, skrótu ani ustawienia - wszystko musi być w 100% zgodne z prawdziwą aplikacją 4.2.x!).
5. Skille `.agents/skills/ui-visual-qa/SKILL.md` oraz `.agents/skills/session-closeout/SKILL.md`.

Cel i wymagania (Sesja 5 / `#026` cz. 2):
1. **Dwupoziomowa, pełna dokumentacja użytkownika po angielsku w `docs/guide/`**:
   - **Niski próg wejścia na początku**: krystalicznie prosty Quickstart krok po kroku dla zwykłego początkującego użytkownika (bez żargonu), jak w 3 minuty zrobić pierwszy rough cut.
   - **Kompletny opis CAŁEJ aplikacji 4.2.x**: każdy ekran, panel boczny, przycisk, kolor markera, zaznaczanie (LMB/RMB, Marquee, Brush, edycja tekstu słów inline, blokowanie krawędzi na osi czasu, edycja bloków ciszy i PPM), Script Comparison i Side-by-Side, Standalone Analysis, Fast Silence, Audio & Video Preview (Skip cuts, Catch-Playhead `Keep centered`, przytrzymanie `C`, 0-150% głośności, progi proxy w trybie File i DaVinci), DaVinci Resolve (Free 21.1+/21.2 Lua Bridge vs Studio, Mac App Store, XML vs DRT), Multi-NLE Export (FCP7 XML Mono vs Stereo, FCPXML, OTIO, EDL, automatyczna konwersja `.ogg -> .wav`), wszystkie zakładki Ustawień i skróty klawiszowe, zarządzanie projektami `.bws` oraz rozwiązywanie problemów.
   - **5 opcji instalatora + ukryta opcja developerska `D`**: w rozdziale o instalatorze opisz przejrzyście opcje `[1]`-`[5]` (z linkiem do `/download`), oraz dodaj krótki blok "Developer tip" o naciśnięciu klawisza `D` na ekranie wyboru 5 opcji, które otwiera wybór konkretnego brancha do pobrania (tylko w dokumentacji, nie w głównym opisie marketingowym).
   - Zachowaj czysty, ludzki angielski (głos solo-deva `I`/`my`, zero `we`/`our`/`us`, zero długich myślników `\u2014`/`\u2013`, zero technicznego żargonu w poradniku użytkownika).
   - Jeśli `docs/USER_GUIDE.md` pozostaje dla kompatybilności starych linków, zamień go na krótkie przekierowanie/spis linkujący do `docs/guide/` (bez nieaktualnego ostrzeżenia 3.2.4).
   - Opcjonalnie przy okazji uzupełnij zwięzły, konkretny plik w `docs/technical/` (architektura, 3 strefy, pipeline ASR v2, przepływ danych i mostek DaVinci Resolve).
2. **Komplet świeżych zrzutów ekranu i wycinków UI z narzędzia `#021` (na `demo.bws`, tryb RAW)**:
   - Wygeneruj ostre, realistyczne angielskie grafiki zarówno całych kluczowych widoków, jak i wyizolowanych elementów (np. ekran powitalny, edytor z transkryptem i markerami, Side-by-Side Script Comparison, panel ciszy + fala dźwiękowa z wycięciami i kłódkami, pasek podglądu audio/wideo, `ExportDialog` z opcją `.ogg -> .wav`, kluczowe zakładki `SettingsDialog`).
   - **Obejrzyj KAŻDY wygenerowany obrazek przez `read_file`** (zero uciętych napisów, zero artefaktów, dobra czytelność).
3. **Synchronizacja i weryfikacja `website/docs/index.html`**:
   - Odpal `python3 scripts/build_website_docs.py` i zweryfikuj wynikowy `website/docs/index.html` (testy z `tests/test_docs_sync_builder.py` + sprawdzenie renderu i wyszukiwarki na lokalnym serwerze / w przeglądarce lub headless renderze, czy ciemny motyw, wyszukiwarka `/` i lightbox działają bez zarzutu).

Weryfikacja i zamknięcie:
- Uruchom `python3 -u run_tests.py`.
- Oznacz notatkę `#026` jako `"status": "done"` w `raport/notes/2026-12-08_026_ogarnac_readme_dokumentacje_i_guidy/note.json`.
- Odhacz `[x]` przy Sesji 5 w `docs/PLAN_WDROZENIA_423_UX_DOCS_WEB.md`, zaktualizuj `docs/DEV_STATE.md` i zamknij zgodnie z `session-closeout` (commit + `git push all main`).
- Odpowiedz po polsku bez długich myślników, podsumowując strukturę nowej dokumentacji i listę zaktualizowanych grafik.
````

---

## Sesja 6: Interaktywny dashboard przedwydaniowy na localhost (Notatka 024 część 1)

Skopiuj poniższy prompt do **nowego, czystego czatu** (po zakończeniu Sesji 5):

````markdown
Realizujemy **Sesję 6** z planu `docs/PLAN_WDROZENIA_423_UX_DOCS_WEB.md` (Notatka `#024` część 1: zbudowanie stałego, wielokrotnego użytku interaktywnego dashboardu przedwydaniowego na `localhost`).

Najpierw w trybie **read-only** przeczytaj:
1. `docs/DEV_STATE.md`, `docs/PLAN_WDROZENIA_423_UX_DOCS_WEB.md` oraz `raport/notes/2026-12-08_024_rozwinac_strone_ulepszyc_integracje/triage.md`
2. Skille `.agents/skills/release-and-website/SKILL.md`, `.agents/skills/ui-visual-qa/SKILL.md` oraz `.agents/skills/session-closeout/SKILL.md`
3. `src/config/release_notes.json`, `CHANGELOG.md`, `scripts/sync_website_release.py` oraz układ `website/`.

Cel i wymagania (Sesja 6 / `#024` cz. 1):
1. **Stały szablon/narzędzie wielokrotnego użytku (zero generowania strony od zera przez AI przy każdym wydaniu)**:
   - Zbuduj czysty, samowystarczalny lokalny serwer + estetyczny ciemny interfejs webowy (w stylu BadWords `#0d0e10`/`#141518`/`#168f4d`, zero zewnętrznych ciężkich frameworków - czysty Python stdlib `http.server` + statyczny HTML/CSS/JS w np. `scripts/release_dashboard/` + punkt wejścia `scripts/release_dashboard.py`).
   - Agent przy każdym wydaniu jedynie przekazuje plik JSON z danymi bieżącego wydania (wersja, teksty kanałów, lista zmienionych sekcji z obrazkami `before`/`after`, ścieżka do podglądu pełnej strony `website/`, opcjonalne dodatkowe karty/sekcje gdyby czegoś wyjątkowo zabrakło w standardowym szablonie).
2. **Wszystkie wymagane funkcje dashboardu PO**:
   - **Wszystkie kanały release notes w jednym miejscu**: pełne treści dla (1) GitHub Release, (2) okna aktualizacji w aplikacji (`release_notes.json` - również z podglądem formatowania), (3) `CHANGELOG.md`, (4) strony WWW / sekcji nowości (plus opcjonalnie szkic posta Reddit z `devlogs/`).
   - **Interaktywna kontrola PO na każdym elemencie**:
     - możliwość **ręcznej edycji każdego tekstu** bezpośrednio na miejscu w dashboardzie (z przyciskiem kopiowania i licznikiem zmian),
     - checkbox / przycisk oznaczania gotowych elementów jako **OK**,
     - pole na **uwagi/poprawki do każdego elementu** (które agent dostanie z powrotem po wysłaniu).
   - **Porównanie "przed i po" z interaktywnym suwakiem**:
     - wycinki poszczególnych zmienionych sekcji strony i grafik (żeby PO nie musiał szukać zmian na całej stronie) wyświetlane z płynnym **suwakiem przed/po** (obsługa myszy i klawiatury, wyraźne etykiety `Before` / `After`), plus osobne checkboxy OK i pole uwag przy każdej sekcji.
   - **Podgląd całej nowej strony WWW**:
     - wbudowany lokalny serwer statyczny pod ścieżką np. `/preview/` (lub osobny port) i widoczny na górze klikalny link na `localhost` otwierający całą nową wersję strony WWW w nowej karcie.
   - **Oddzielne, jednoznaczne przyciski decyzji (zgodnie z ustaleniem PO)**:
     - **Osobny przycisk "Szybkie zatwierdzenie całości"** (publikuj bez zmian - bez konieczności ręcznego odhaczania każdego punktu przy prostych łatkach),
     - **Osobny przycisk "Zapisz moje ręczne poprawki i zatwierdź"** (zapisuje zedytowane przez PO teksty do zwracanego wyniku, aby agent podstawił je do docelowych plików),
     - **Osobny przycisk "Wyślij uwagi do poprawy"** (zwraca agentowi listę uwag i ręcznych korekt bez zatwierdzania publikacji).
3. **Nasłuchiwanie agenta w tle**:
   - Skrypt uruchamia serwer na wolnym porcie `127.0.0.1` (np. domyślnie `8765` z auto-wyborem wolnego portu), wypisuje dokładny klikalny adres `http://127.0.0.1:<port>/` oraz link do podglądu strony, czeka na kliknięcie decyzji przez PO w przeglądarce, zapisuje pełny ustrukturyzowany wynik JSON (np. w `.dev_workspace/release_review_decision.json`), pokazuje w przeglądarce czytelny ekran potwierdzenia i czysto kończy proces z jasnym kodem wyjścia (`0` = zatwierdzono, `2` = poprawki wymagane).
   - Dodaj pomocniczy generator zrzutów sekcji `before` vs `after` strony WWW (np. z użyciem lokalnego headless Chrome/Chromium jeśli dostępny, albo łatwego podawania gotowych PNG).
4. Zaktualizuj `.agents/skills/release-and-website/SKILL.md` o dokładną komendę uruchamiania i obsługi nowego dashboardu.

Weryfikacja i zamknięcie:
- Napisz testy w `tests/test_release_dashboard.py` uruchamiające prawdziwy serwer HTTP na losowym porcie `127.0.0.1:0` i testujące: serwowanie dashboardu, serwowanie `/preview/`, wszystkie 3 akcje decyzji (szybkie zatwierdzenie, zapis ręcznych edycji + zatwierdzenie, wysłanie uwag), zapis JSON oraz obsługę suwaka/danych bez błędów.
- Uruchom lokalnie dashboard z przykładowymi danymi testowymi i zweryfikuj wizualnie wygląd interfejsu (przez zrzut z headless Chrome/Playwright jeśli dostępny lub podgląd HTML + `read_file` PNG).
- Uruchom `python3 -u run_tests.py`.
- Odhacz `[x]` przy Sesji 6 w `docs/PLAN_WDROZENIA_423_UX_DOCS_WEB.md` (notatkę `#024` zostawiamy `"open"` aż do końca Sesji 8!), zaktualizuj `docs/DEV_STATE.md` i wykonaj `session-closeout` (commit + `git push all main`).
- Odpowiedz po polsku bez długich myślników.
````

---

## Sesja 7: Propozycja i wdrożenie redesignu strony WWW (Notatka 024 część 2a)

Skopiuj poniższy prompt do **nowego, czystego czatu** (po zakończeniu Sesji 6):

````markdown
Realizujemy **Sesję 7** z planu `docs/PLAN_WDROZENIA_423_UX_DOCS_WEB.md` (Notatka `#024` część 2a: audyt obecnej angielskiej strony WWW, propozycja redesignu do akceptacji PO, a po akceptacji - wdrożenie redesignu oraz świeżych grafik RAW -> WebP z narzędzia `#021`).

**WAŻNA ZASADA TEJ SESJI (DWUETAPOWA):**
- **ETAP A (NAJPIERW - TYLKO READ-ONLY)**: Zanim zmienisz choć jedną linijkę w `website/`, wykonaj pełny audyt obecnych 12 stron i przedstaw PO konkretną, przejrzystą propozycję redesignu po polsku (co dodać - m.in. sekcję nowości z ostatniego wydania - co wyrzucić, co poprawić, jakie konkretne ujęcia z `#021` gdzie wstawić). **Zatrzymaj się i poczekaj na akceptację/uwagi PO!**
- **ETAP B (PO AKCEPTACJI PO)**: Wdróż zatwierdzony redesign w `website/` i wygeneruj komplet nowych, ostrych grafik.

Najpierw w trybie **read-only** przeczytaj:
1. `docs/DEV_STATE.md`, `docs/PLAN_WDROZENIA_423_UX_DOCS_WEB.md`, `docs/PO_STANDARDS.md` (ZWŁASZCZA sekcję o minimalistycznej estetyce strony WWW: `#0d0e10` graphite, `#141518` cards, `#168f4d` emerald accent, zero "AI SaaS slopu", zero neonowych pigułek, zero rozmycia tekstu przez 3D tilt, 50/50 Terminal vs Direct Download na `/download/*` oraz czysta numeracja `01.`, `02.`, `03.`!)
2. `raport/notes/2026-12-08_024_rozwinac_strone_ulepszyc_integracje/triage.md`
3. Wszystkie kluczowe strony w `website/` (`index.html`, `features/index.html`, `compare/index.html`, `davinci-resolve/index.html`, `download/**/index.html`, `changelog/index.html`, `privacy/index.html`, `assets/css/styles.css`, `assets/js/main.js`) - pamiętaj, że `website/docs/index.html` jest już zarządzane przez generator z `#026` i jego układ z wyszukiwarką ma zostać nienaruszony!
4. Skille `.agents/skills/release-and-website/SKILL.md` i `.agents/skills/session-closeout/SKILL.md`.

Na co zwrócić uwagę w audycie i redesignie:
- Usuń wszelkie nieaktualne informacje techniczne (np. wzmianki o `q5_0` z wczesnej wersji ASR v2 -> aktualny stan: NVIDIA CUDA, AMD/Intel Vulkan FP16/`q8_0`, CPU `faster-whisper` `int8`, Apple Silicon MLX, ONNX forced word alignment, Resolve 21.1.2/21.2 Lua Bridge + Python Bridge fallback, MAS support, lokalne progi proxy, edycja słów i krawędzi na osi czasu).
- Zaproponuj estetyczną, minimalistyczną **sekcję nowości z ostatniego wydania** (z `data-bw-*` znacznikami gotowymi pod automatyczny sync z `release_notes.json` w Sesji 8!).
- Zachowaj przed zmianami zrzuty "Before" (do późniejszego suwaka przed/po w dashboardzie z Sesji 6!).
- Po akceptacji PO: wygeneruj wszystkie wybrane zrzuty UI w trybie **RAW** narzędziem z `#021` (na `demo.bws`), skonwertuj je do ostrego, bezstratnego WebP w `website/assets/img/`, podbij `?v=` na zmienionych zasobach, zachowaj solo-dev głos (`I`/`my`, zero `we`/`our`/`us`) i brak długich myślników (`\u2014`/`\u2013`), oraz obejrzyj każdą nową grafikę przez `read_file`.

Weryfikacja i zamknięcie (po ukończeniu Etapu B):
- Sprawdź wszystkie linki, brak długich myślników, poprawność HTML/JSON-LD i uruchom `python3 -u run_tests.py`.
- Zostaw zrzuty `before` i `after` zmienionych sekcji strony w `.dev_workspace/website_redesign_diff/` gotowe pod Sesję 8!
- Odhacz `[x]` przy Sesji 7 w `docs/PLAN_WDROZENIA_423_UX_DOCS_WEB.md`, zaktualizuj `docs/DEV_STATE.md` i wykonaj `session-closeout` (commit + `git push all main` tylko jeśli PO potwierdzi push przed finalną recenzją, albo na roboczy branch/lokalnie zgodnie z ustaleniem PO w Etapie A).
- Odpowiedz po polsku bez długich myślników.
````

---

## Sesja 8: Auto-sync strony po wydaniu i recenzja w dashboardzie (Notatka 024 część 2b)

Skopiuj poniższy prompt do **nowego, czystego czatu** (po zakończeniu Sesji 7):

````markdown
Realizujemy **Sesję 8** z planu `docs/PLAN_WDROZENIA_423_UX_DOCS_WEB.md` (Notatka `#024` część 2b: dokończenie automatycznej synchronizacji strony po wydaniu, przygotowanie wydania `4.2.3`, pełna recenzja przez interaktywny dashboard na `localhost` z suwakiem przed/po i publikacja po zatwierdzeniu PO).

Najpierw w trybie **read-only** przeczytaj:
1. `docs/DEV_STATE.md`, `docs/PLAN_WDROZENIA_423_UX_DOCS_WEB.md`, `raport/notes/2026-12-08_024_rozwinac_strone_ulepszyc_integracje/triage.md`
2. Skille `.agents/skills/release-and-website/SKILL.md`, `.agents/skills/reddit-devlog/SKILL.md`, `.agents/skills/crash-reports/SKILL.md` oraz `.agents/skills/session-closeout/SKILL.md`
3. `scripts/sync_website_release.py`, `.github/workflows/sync-website.yml`, `scripts/release_dashboard.py`, `src/config/release_notes.json`, `src/config/app_constants.py`, `installer/Cargo.toml`, `CHANGELOG.md`.

Cel i wymagania (Sesja 8 / `#024` cz. 2b + wydanie `4.2.3`):
1. **Rozbudowa automatycznej synchronizacji strony (`scripts/sync_website_release.py` + `.github/workflows/sync-website.yml`)**:
   - Podłącz nową sekcję nowości z ostatniego wydania (z Sesji 7) pod automatyczną aktualizację z `src/config/release_notes.json` (obsługującą zarówno nowy zwięzły format Markdown, jak i listę `changes`).
   - Dodaj czystą obsługę odświeżania screenshotów strony przez generator z `#021` (np. komenda/flaga generująca wszystkie ujęcia strony w trybie RAW -> bezstratny WebP + automatyczne podbicie `?v=` na zmienionych obrazkach).
   - Zachowaj twardą blokadę przeciw publikacji wersji prerelease (`-beta`, `-rc`) na produkcyjną stronę WWW.
2. **Przygotowanie wydania `4.2.3` (przed tagowaniem - bramka PO!)**:
   - Przygotuj zwięzłe, ludzkie, angielskie release notes dla `4.2.3` w nowym formacie (dla aplikacji `src/config/release_notes.json`, GitHub Release, `CHANGELOG.md`, sekcji nowości na stronie WWW oraz szkicu na Reddita w `devlogs/` ze świeżymi grafikami `reddit` z kanałem alfa i delikatnym cieniem z `#021`).
   - Pamiętaj: zero żargonu w notatkach w aplikacji, głos solo-deva (`I`/`my`, nigdy `we`/`our`/`us`), zero długich myślników.
3. **Pełny przegląd w interaktywnym dashboardzie na `localhost` (pierwszy żywy test `#024`!)**:
   - Uruchom `scripts/release_dashboard.py` ze wszystkimi pełnymi tekstami `4.2.3`, porównaniami `Before` / `After` (z suwakiem!) dla zmienionych sekcji i grafik strony z Sesji 7 oraz działającym linkiem do podglądu całej strony na `localhost`.
   - Wstrzymaj publikację i poczekaj w tle na sygnał z dashboardu od PO.
   - Jeśli PO odeśle uwagi lub ręczne edycje tekstów - zastosuj je i pokaż podsumowanie; dopiero po wyraźnym zatwierdzeniu przez PO przejdź do publikacji!
4. **Publikacja `4.2.3` po akceptacji PO**:
   - Zaktualizuj wersję do `4.2.3` (`src/config/app_constants.py`, `installer/Cargo.toml`, `installer/Cargo.lock`, `src/config/release_notes.json`, `CHANGELOG.md`, `docs/DEV_STATE.md`), uruchom `scripts/sync_website_release.py` (z zachowaniem zatwierdzonych tekstów), odpal pełne testy (`python3 -u run_tests.py`, `compileall`, `import gui`, `cd installer && cargo check && cargo test`), zsynchronizuj `/mnt/dump/BadWords FILES/`, wypchnij commit + tag `4.2.3` (`git push all main` i `git push all 4.2.3`) i utwórz GitHub Release `4.2.3`.
   - Zweryfikuj po ~15 min (lub przypomnij PO o automatycznym 15-minutowym syncu na Frog VPS `/usr/local/bin/badwords-website-sync.sh`), że `https://badwords.dev` i `https://badwords.dev/docs` prezentują nową wersję.

Weryfikacja i zamknięcie:
- Oznacz notatkę `#024` jako `"status": "done"` w `raport/notes/2026-12-08_024_rozwinac_strone_ulepszyc_integracje/note.json`.
- Odhacz `[x]` przy Sesji 8 w `docs/PLAN_WDROZENIA_423_UX_DOCS_WEB.md` i wykonaj pełne `session-closeout`.
- Odpowiedz po polsku bez długich myślników i poinformuj PO, że teraz może wkleić **Prompt końcowy** do pierwszego czatu analizującego!
````

---

## Prompt końcowy: Weryfikacja całości w pierwszym czacie

Po zakończeniu Sesji 3-8 wklej poniższy prompt **z powrotem do pierwotnego czatu analizującego** (tego, który zaplanował wszystkie 8 sesji):

````markdown
Wszystkie sesje wdrożeniowe z `docs/PLAN_WDROZENIA_423_UX_DOCS_WEB.md` (Sesje 1-8: `#027`, `#023`, `#022`, `#021`, `#026`, `#024`) zostały wykonane. Przeprowadź teraz pełną **weryfikację końcową** zgodnie ze skillem `.agents/skills/implementation-planning/SKILL.md`:

1. Przeczytaj `docs/PLAN_WDROZENIA_423_UX_DOCS_WEB.md`, `docs/DEV_STATE.md`, ostatnie commity (`git log`) oraz wszystkie 6 powiązanych notatek w `raport/notes/` (`#021`, `#022`, `#023`, `#024`, `#026`, `#027`) i sprawdź `raport/open/`.
2. Zweryfikuj punkt po punkcie spełnienie wszystkich ustaleń PO ze wszystkich 8 sesji:
   - Workflow i skille (`#027`), limity `< 4000` znaków na `.agents/rules/*.md`,
   - Poprawka auto-startu proxy FFmpeg i lokalizacji `Cancel` (`#023`),
   - Formatowanie Markdown, przełącznik wersji `< vX.Y.Z >`, tag-fetched `release_notes.json` i zielony link GitHub (`#022`),
   - Generator mockupów UI na `.dev_workspace/mockup_assets/demo.bws` (nietknięty `demo_frame.png.placeholder`, tryb `raw` i `reddit` alfa+cień, dowolne proporcje i wycinki - `#021`),
   - Nowe `README.md`, angielska dokumentacja użytkownika w `docs/guide/` (w tym 5 opcji instalatora + klawisz `D` jako funkcja developerska), automatyczny sync `website/docs/index.html` i GitHub Action (`#026`),
   - Interaktywny dashboard przedwydaniowy na `localhost` (suwak przed/po, ręczna edycja, uwagi, osobny przycisk szybkiego zatwierdzenia, link do strony) oraz redesign strony WWW i auto-sync (`#024`).
3. Uruchom pełny zestaw testów i kontroli (`python3 -u run_tests.py`, `python3 -m compileall src`, offscreen `import gui`, `cd installer && cargo check && cargo test`), sprawdź brak długich myślników (`\u2014`/`\u2013`), głos solo-deva (`I`/`my`), spójność 11 języków i18n oraz obejrzyj przez `read_file` kluczowe wygenerowane PNG.
4. **Zasada poprawek**:
   - Jeśli znajdziesz drobne lub oczywiste błędy, niedoróbki albo brakujące detale - **napraw je samodzielnie od razu**, uruchom testy ponownie i w odpowiedzi po polsku szczegółowo opisz mi, co było nie tak i jak to naprawiłeś.
   - Jeśli coś znacząco odbiega od naszych ustaleń lub wymaga ważnej decyzji produktowej - zatrzymaj się i zadaj mi ponumerowane pytania.
5. **Sprzątanie i archiwizacja (gdy wszystko jest zweryfikowane i czyste)**:
   - Dopisz zwięzłe, czytelne dla AI **angielskie podsumowanie** tego całego wdrożenia (co, kiedy, kluczowe decyzje, weryfikacja) do `docs/archive/IMPLEMENTATIONS.md`.
   - **Usuń tymczasowy plik roboczy** `docs/PLAN_WDROZENIA_423_UX_DOCS_WEB.md` z folderu `docs/`.
   - Upewnij się, że wszystkie zrealizowane notatki w `raport/notes/` mają `"status": "done"`.
   - Zamknij zadanie zgodnie z `.agents/skills/session-closeout/SKILL.md` (`DEV_STATE.md`, ewentualny sync `BadWords FILES`, commit + `git push all main`).
````
