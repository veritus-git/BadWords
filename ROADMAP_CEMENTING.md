# Plan uporządkowania i zacementowania BadWords (`ROADMAP_CEMENTING.md`)

> **Cel dokumentu:** Uporządkowanie, dopracowanie i zabezpieczenie **obecnie istniejących** funkcji BadWords tak, aby działały niezawodnie na Windowsie, Linuksie i macOS oraz nie psuły się przy kolejnych zmianach.
>
> **Jak z tego korzystać:** Wybierasz jeden otwarty punkt (`[ ]`) z klikalnej checklisty poniżej i w nowej rozmowie z AI piszesz po prostu `Zrób Punkt XX z ROADMAP_CEMENTING.md` (albo wklejasz gotowy **Prompt do wklejenia**) i idziesz zrobić herbatę.
> - **Domyślny tryb autonomiczny (`autonomous-delivery`)**: Główny Agent (**Gemini Neon High**) najpierw robi głęboki audyt tylko do odczytu (z uwzględnieniem **aktualnej dokumentacji DaVinci Resolve 21.1+ i ograniczeń wersji Free**), w ~95% przypadków sam podejmuje najbezpieczniejsze decyzje techniczne (pyta Cię w tickecie na Discordzie przez `discord_ask_po` **tylko w ostateczności**), a potem układa plan i przekazuje wdrożenie do subagenta w czystym kontekście (**Gemini Hydrogen Medium/High**).
> - **Chłodna, niezależna weryfikacja**: Po wdrożeniu startuje zupełnie nowy, sceptyczny Weryfikator w czystym kontekście (**Gemini Hydrogen High** dla zwykłego UI/narzędzi lub **Gemini Neon High** dla Strefy Czerwonej/Żółtej, rdzenia, wątków, Resolve i instalatora/updatera) w pętli poprawek (maks. 3 rundy, próg `>= 8.5/10`, zero błędów P0/P1).
> - **Domknięcie i ticket na Discordzie**: Po zaliczeniu weryfikacji agent cementuje moduł (`docs/CEMENTED.md`, `docs/DEV_STATE.md`, krótkie hasło w `.agents/rules/architecture.md` Sekcja 3 `< 4 000` znaków, odhacza `[x]` + `✅ ZAKOŃCZONO` tutaj), zakłada/aktualizuje osobny kanał-ticket na Discordzie z raportem, zrzutami UI i uczciwą listą luk oraz podaje Ci **dokładną checklistę manualną po polsku** (krok po kroku).
> - Gdy podczas rozmowy wskażesz jakąś uwagę albo brakujący krok, agent automatycznie zapisuje tę lekcję w `docs/PO_STANDARDS.md` / `.agents/rules/lessons_and_standards.md`, abyś w kolejnych sesjach nie musiał prosić o to samo.

---

## Postęp prac (Checklista punktów 1-22)

> *Kliknij dowolny punkt z poniższej checklisty, aby przeskoczyć bezpośrednio do jego opisu i archiwalnego promptu (bez przewijania całego dokumentu). Wszystkie 5 etapów i wszystkie 22 punkty (Punkty 1-22) zostały ukończone i zacementowane ✅!*

- [x] [**Punkt 1**](#punkt-1) - Start aplikacji, dobór środowiska Pythona i „samoleczenie” przy uruchomieniu *(✅ ZAKOŃCZONO 2026-11-23 → `docs/CEMENTED.md` Sekcja 6)*
- [x] [**Punkt 2**](#punkt-2) - Rozdzielenie trybu roboczego (DEV) od wersji dla użytkownika oraz porządek w plikach danych *(✅ ZAKOŃCZONO 2026-11-23 → `docs/CEMENTED.md` Sekcja 8)*
- [x] [**Punkt 3**](#punkt-3) - Okno bez ramki, własny pasek tytułu, tryb „Zawsze na wierzchu” i płynność animacji między systemami *(✅ ZAKOŃCZONO 2026-11-23 → `docs/CEMENTED.md` Sekcja 4)*
- [x] [**Punkt 4**](#punkt-4) - Spójność języków, brak emoji i tekstów na sztywno, wygląd paska postępu i skalowanie interfejsu *(✅ ZAKOŃCZONO 2026-11-25 → `docs/CEMENTED.md` Sekcja 10)*
- [x] [**Punkt 5**](#punkt-5) - Wyciąganie dźwięku z wideo/osi, wyszukiwanie FFmpeg i osobny tor wykrywania ciszy P10/P85 *(✅ ZAKOŃCZONO 2026-12-17 -> `docs/CEMENTED.md` Sekcja 13)*
- [x] [**Punkt 6**](#punkt-6) - Wykrywanie sprzętu AI (CUDA / Vulkan / Apple Silicon MLX / CPU) i bezpieczny powrót na procesor *(✅ ZAKOŃCZONO 2026-12-17 -> `docs/CEMENTED.md` Sekcja 14)*
- [x] [**Punkt 7**](#punkt-7) - Pobieranie modeli AI, silnik ASR v2 (`whisper.cpp`/CUDA/MLX + ONNX) i strumieniowanie słów na żywo *(✅ ZAKOŃCZONO 2026-12-17 -> `docs/CEMENTED.md` Sekcja 15)*
- [x] [**Punkt 8**](#punkt-8) - Wykrywanie powtórek, słów-wypełniaczy, fragmentów niezrozumiałych i ochrona ręcznych oznaczeń/kłódek *(✅ ZAKOŃCZONO 2026-12-18 -> `docs/CEMENTED.md` Sekcja 16)*
- [x] [**Punkt 9**](#punkt-9) - Wczytywanie scenariuszy (DOCX/PDF/TXT), porównanie ze scenariuszem i widok obok siebie (Side-by-Side) z ochroną edycji słów *(✅ ZAKOŃCZONO 2026-12-22 -> `docs/CEMENTED.md` Sekcja 17)*
- [x] [**Punkt 10A**](#punkt-10a) - Odchudzenie głównego okna (cz. 1): statystyki cięć, legenda kolorów, podgląd przekreśleń, eksport tekstu i spójność z nową osią NLE *(✅ ZAKOŃCZONO 2026-12-27 -> `docs/CEMENTED.md` Sekcja 18)*
- [x] [**Punkt 10B**](#punkt-10b) - Odchudzenie głównego okna (cz. 2): paski boczne, skróty klawiszowe (w tym oś NLE i edycja słów inline), obsługa zdarzeń i przyciski markerów *(✅ ZAKOŃCZONO 2026-12-27 -> `docs/CEMENTED.md` Sekcja 19)*
- [x] [**Punkt 10C**](#punkt-10c) - Odchudzenie głównego okna (cz. 3): zadania w tle (`whisper-server`, ONNX, proxy, fala), aktualizacje, komunikaty statusu i zamykanie *(✅ ZAKOŃCZONO 2026-12-28 -> `docs/CEMENTED.md` Sekcja 23)*
- [x] [**Punkt 11**](#punkt-11) - Ekran powitalny: przełączanie źródła, kolejka plików lokalnych, wybór ścieżek (Free 21.1+) i Szybka Cisza (bez selektora modelu) *(✅ ZAKOŃCZONO 2026-12-27 -> `docs/CEMENTED.md` Sekcja 20)*
- [x] [**Punkt 12A**](#punkt-12a) - Płótno transkrypcji: zaznaczanie, przekreślenia, wyszukiwarka, edycja inline/podział słów i Cofnij/Ponów *(✅ ZAKOŃCZONO 2026-12-28 -> `docs/CEMENTED.md` Sekcja 21)*
- [x] [**Punkt 12B**](#punkt-12b) - Wydajność edycji i przeliczania cięć na wielogodzinnych nagraniach (zgłoszenie GitHub `#20`) *(✅ ZAKOŃCZONO 2026-12-29 -> `docs/CEMENTED.md` Sekcja 24)*
- [x] [**Punkt 13**](#punkt-13) - Dolny odtwarzacz audio/wideo (`QVideoSink`, seekbar czasu końcowego, hotplug audio), omijanie cięć i głośność *(✅ ZAKOŃCZONO 2026-12-29 -> `docs/CEMENTED.md` Sekcja 25)*
- [x] [**Punkt 14**](#punkt-14) - Oś NLE wykresu fali (kłódki, granice słów, ręczna cisza), podgląd wideo 360p (proxy) i suwaki ciszy na żywo *(✅ ZAKOŃCZONO 2026-12-29 -> `docs/CEMENTED.md` Sekcja 26)*
- [x] [**Punkt 15**](#punkt-15) - Okno Ustawień (AI Engine, urządzenie audio, skróty NLE, kanał Beta) i biblioteka własnych kontrolek interfejsu *(✅ ZAKOŃCZONO 2026-12-28 -> `docs/CEMENTED.md` Sekcja 22)*
- [x] [**Punkt 16**](#punkt-16) - Łączność z DaVinci Resolve, mostek Lua dla Free 21.1+ i praca całkowicie bez Resolve *(✅ ZAKOŃCZONO 2026-12-30 -> `docs/CEMENTED.md` Sekcja 27)*
- [x] [**Punkt 17**](#punkt-17) - Dokładność klatkowa i montaż osi czasu w DaVinci Resolve (XML 2.0 Stereo vs natywny DRT, `0.0s` ASR v2 i nadpisania ciszy) *(✅ ZAKOŃCZONO 2026-12-30 -> `docs/CEMENTED.md` Sekcja 28)*
- [x] [**Punkt 18**](#punkt-18) - Eksport dla innych programów montażowych w trybie niezależnym (XML, FCPXML 1.8, OTIO, EDL, auto-konwersja audio i cięcie pliku FFmpeg) *(✅ ZAKOŃCZONO 2026-12-30 -> `docs/CEMENTED.md` Sekcja 29)*
- [x] [**Punkt 19**](#punkt-19) - Zapis projektu (`.bws` z polami ASR v2 i kłódkami), autozapis, odzyskiwanie po awarii i okno niezapisanych zmian *(✅ ZAKOŃCZONO 2026-12-31 -> `docs/CEMENTED.md` Sekcja 30)*
- [x] [**Punkt 20**](#punkt-20) - Nowoczesny instalator (ASR v2, pre-download, VC++ >= 14.40, macOS Universal2), uruchamiacze i rola awaryjnego `setup.py` *(✅ ZAKOŃCZONO 2026-12-31 -> `docs/CEMENTED.md` Sekcja 31)*
- [x] [**Punkt 21**](#punkt-21) - Jedna, spójna ścieżka aktualizacji aplikacji (dwuetapowa podmiana po zamknięciu, naprawa `#035`, domknięcie Beta/Pre-release) i usunięcie powielonych skryptów *(✅ ZAKOŃCZONO 2026-12-31 -> `docs/CEMENTED.md` Sekcja 32)*
- [x] [**Punkt 22**](#punkt-22) - Telemetria, zgłaszanie błędów z logami oraz automatyczne testy i kontrola wydań CI (z dopięciem testów ASR v2) *(✅ ZAKOŃCZONO 2026-12-31 -> `docs/CEMENTED.md` Sekcja 33)*

---

## Przegląd etapów

1. [**Etap 1 (v4.1): Fundamenty, start aplikacji i spójność systemowa**](#etap-1) - punkty 1-4 *(ukończono: 4/4 ✅)*
2. [**Etap 2 (v4.2): Dźwięk, transkrypcja AI i analiza tekstu**](#etap-2) - punkty 5-9 *(ukończono: 5/5 ✅)*
3. [**Etap 3 (v4.3): Ekran powitalny, edytor, podgląd audio/wideo i okna ustawień**](#etap-3) - punkty 10A-10C, 11, 12A-12B, 13-15 *(ukończono: 9/9 ✅)*
4. [**Etap 4 (v4.4): DaVinci Resolve, montaż osi czasu, eksport i zapis projektów**](#etap-4) - punkty 16-19 *(ukończono: 4/4 ✅)*
5. [**Etap 5 (v4.5): Instalator, aktualizacje, zgłaszanie błędów i sprzątanie**](#etap-5) - punkty 20-22 *(ukończono: 3/3 ✅)*

---

## Powiązane zgłoszenia z GitHuba (stan bieżący)

- **Zamknięte i zacementowane zgłoszenie `#23`** (*błąd analizy po 10 minutach przy 2 długich plikach ~7h na osi czasu w DaVinci Resolve Studio - sztywny 600s timeout na natywnym `render_audio()` przy 64% postępu + brak wieloplikowego Direct Audio FFmpeg*) -> naprawione i zamknięte w notatce `#032` oraz w pełni zacementowane w **Punkcie 16** (`docs/CEMENTED.md` Sekcja 27).
- **Zamknięte i w pełni zacementowane zgłoszenie `#20`** (*lagowanie aplikacji przy filmach trwających ponad 3-5 godzin za każdym razem, gdy słowo jest zaznaczane na czerwono*) -> zamknięte w `4.2.0` i całkowicie wyeliminowane + zacementowane w **Punkcie 12B** (`docs/CEMENTED.md` Sekcja 24).
- **Otwarte zgłoszenie `#8`** (*propozycja nowej dużej funkcji: nieliniowe dopasowanie scenariusza i obsługa pracy z AI przy wywiadach*) → uwzględnione jako kontekst przyszłego rozwoju przy porządkowaniu „pod spodem” w **Punkcie 9** (nie wdrażamy tej nowej funkcji podczas cementowania i nie zamykamy zgłoszenia `#8`).
- **Zamknięte zgłoszenia do weryfikacji, czy nic nie wróciło (`#19`, `#18`, `#7`, `#5`, `#3`)** → wplecione w odpowiednie punkty (`1` [zweryfikowano i zamknięto w Punkcie 1], `6`, `7`, `16`, `20`), aby upewnić się, że dawne poprawki są kompletne i zabezpieczone testami.

---

<a id="etap-1"></a>

## Etap 1 (v4.1): Fundamenty, start aplikacji i spójność systemowa

> Najbardziej kruche elementy, od których zależy to, czy aplikacja w ogóle się uruchomi, nie pomiesza danych roboczych z plikami programu i będzie wyglądać oraz zachowywać się poprawnie na każdym systemie.

---

<a id="punkt-1"></a>

### 1. ✅ [ZAKOŃCZONO 2026-11-23] Start aplikacji, dobór środowiska Pythona i „samoleczenie” przy uruchomieniu

> **Status:** ✅ **ZAKOŃCZONO I ZACEMENTOWANO (2026-11-23)**
> **Co zostało naprawione dla użytkownika:**
> - Ekran powitalny pojawia się natychmiast po kliknięciu ikony (bez czekania na ciężkie ładowanie reszty aplikacji i skanowanie karty graficznej na starcie).
> - Program twardo odcina się od obcych instalacji Pythona / Conda na komputerze, a w razie brakujących składników najpierw pyta użytkownika o zgodę w stylizowanym ciemnym oknie w jego języku.
> - W razie krytycznego błędu startu pokazuje czytelne okno z powodem, ścieżką do logu i opcjonalnym wysyłaniem raportu za zgodą (spójnym z zakładką Kontakt).
> - Ujednolicono uruchamianie z DaVinci Resolve (z zachowaniem zgodności z Resolve Free 21.1+, gdzie skrypt Pythona nie uruchamia się ze środka Resolve, ale nie jest też kasowany) oraz zabezpieczono natywne uruchamiacze na Windowsie, Linuksie i macOS.
> **Gdzie opisano szczegóły i testy:** `docs/CEMENTED.md` (Sekcja 6), `docs/DEV_STATE.md` (Sekcja 4, pkt 8), testy w `tests/test_startup_guard.py`.

<details>
<summary>Archiwalny prompt zrealizowanego punktu 1 (punkt zamknięty - nie uruchamiaj ponownie)</summary>

```text
Przeanalizuj punkt 1 planu cementowania: Start aplikacji, środowisko uruchomieniowe i mechanizm samoleczenia przy starcie.

ZASADY PRACY:
1. W 1. kroku NIE edytuj żadnych plików - wykonaj wyłącznie dogłębną analizę w trybie tylko do odczytu.
2. Przeanalizuj dokładnie te pliki i powiązane z nimi elementy:
   - src/main.py
   - raport/message.txt (znany przypadek błędu zgodności wersji Pythona przy starcie z Resolve)
   - sekcja startu i wykrywania środowiska w src/osdoc.py
   - wywołania uruchamiania z zewnętrznych skryptów w setupfiles/windows/, setupfiles/linux/, setupfiles/macos/
   - zgłoszenie GitHub #18 (sprawdź przez `gh issue view 18`, czy problem błędu uruchamiania ze ścieżkami jest w pełni rozwiązany zarówno przy starcie z pulpitu, jak i z Resolve) oraz otwarte zgłoszenia przez `gh issue list --state open`, czy pojawiło się coś nowego w tym obszarze.
   Sprawdź wyłącznie bezpośrednie powiązania, wywołania i miejsca styku z wymienionymi wyżej plikami w pozostałych częściach projektu (nie czytaj niepowiązanych plików w całości, żeby nie marnować limitów).
3. Sprawdź, czy obecne rozwiązanie jest optymalne i spójne między systemami Windows, Linux i macOS (szczególnie uruchamianie jako samodzielna aplikacja vs uruchamianie ze środka DaVinci Resolve oraz ochrona przed cudzym środowiskiem Pythona / Conda).
4. Przygotuj dla mnie po polsku, całkowicie prostym, nietechnicznym językiem (bez nazw funkcji, klas i bez wklejania kodu), zwięzły raport z dokładnie 3 sekcjami:
   (A) Co w tym miejscu wygląda dziwnie lub podejrzanie (jakie są wbudowane obejścia i „łaty” - czy powinny zostać, czy można je bezpiecznie uprościć)?
   (B) Co obecnie może się psuć albo działać nieoptymalnie z punktu widzenia użytkownika (np. długie uruchamianie, ciche błędy, konflikty między systemowym Pythonem a wbudowanym środowiskiem, niepotrzebne próby naprawy z internetu)?
   (C) Ponumerowana lista krótkich pytań decyzyjnych do mnie (jak dokładnie ma się zachowywać start i awaryjne komunikaty / czego program ma NIE robić bez mojej zgody), żebym mógł krótko odpowiedzieć punkt po punkcie.

Po mojej akceptacji i wdrożeniu zmian pamiętaj o:
- napisaniu testów blokujących regresję (w tests/ i uruchomieniu run_tests.py),
- ewentualnym zamknięciu rozwiązanych powiązanych zgłoszeń na GitHubie przez `gh` (jeśli jakieś otwarte dotyczyły tego punktu),
- wpisaniu pełnej dokumentacji technicznej (działanie, niezmienniki, testy) do docs/CEMENTED.md oraz dopisaniu wyłącznie krótkiego, 3-4 wyrazowego hasła z odesłaniem do docs/CEMENTED.md w .agents/rules/architecture.md (Sekcja 3, z zachowaniem limitu poniżej 4 000 znaków).
```

</details>

---

<a id="punkt-2"></a>

### 2. ✅ [ZAKOŃCZONO 2026-11-23] Rozdzielenie trybu roboczego (DEV) od wersji dla użytkownika oraz porządek w plikach danych

> **Status:** ✅ **ZAKOŃCZONO I ZACEMENTOWANO (2026-11-23)**
> **Co zostało naprawione dla użytkownika:**
> - Wydzielono czysty moduł zarządzania danymi, ścieżkami, atomowym zapisem ustawień, logowaniem i plikami tymczasowymi (`src/config/runtime_data.py`), odciążając `src/osdoc.py`.
> - Wprowadzono atomowy zapis `settings.json` i `user.json` z automatyczną kopią `.bak` i odzyskiwaniem kluczy w razie uszkodzenia pliku (np. po nagłym wyłączeniu prądu) oraz bezpieczny folder zapasowy w stałym profilu użytkownika (`AppData\Local\BadWords`, `~/Library/Application Support/BadWords`, `~/.local/share/BadWords`) zamiast ulotnego katalogu `Temp` przy braku praw zapisu w folderze instalacji.
> - Wyeliminowano podwójne zapisywanie tych samych linijek i błędów w `badwords_debug.log` po uruchomieniu przez natywny uruchamiacz oraz dodano przycinanie pliku logu powyżej 5 MB na starcie (z zachowaniem najnowszych 2,5 MB historii).
> - Zabezpieczono pliki tymczasowe aktywnie otwartego projektu przed skasowaniem podczas wielogodzinnych sesji montażowych (domyślny próg sprzątania starych, nieużywanych plików to 24 godziny, a jednorazowe skrypty pomocnicze znikają od razu po zamknięciu).
> - Dodano automatyczną obsługę kontenerów DaVinci Resolve z Mac App Store (`~/Library/Containers/...`), krótkie ścieżki Windows 8.3 w `BadWords Bridge.lua` dla kont z polskimi znakami, usunięto sztywne ścieżki `/mnt/dump/...` oraz naprawiono odwołania `log_warning` i `osdoc.load_preferences()`.
> **Gdzie opisano szczegóły i testy:** `docs/CEMENTED.md` (Sekcja 2 i Sekcja 8), `docs/DEV_STATE.md` (Sekcja 4, pkt 11), testy w `tests/test_runtime_data_and_isolation.py`.

<details>
<summary>Archiwalny prompt zrealizowanego punktu 2 (punkt zamknięty - nie uruchamiaj ponownie)</summary>

```text
Przeanalizuj punkt 2 planu cementowania: Rozdzielenie trybu deweloperskiego od wersji zainstalowanej oraz zarządzanie plikami danych, zapisami i logami.

ZASADY PRACY:
1. W 1. kroku NIE edytuj żadnych plików - wykonaj wyłącznie analizę w trybie tylko do odczytu.
2. Przeanalizuj dokładnie te pliki i foldery:
   - src/osdoc.py (wykrywanie trybu roboczego, foldery ustawień, zapisów, plików tymczasowych, logowanie, migracja starych ustawień, sprzątanie starych plików)
   - src/config/settings_defaults.py
   - src/engine/preferences.py (w części dotyczącej odczytu i zapisu preferencji)
   - raport/logi_macOS_prawdopodobnie_blad_pobierania_ffmpega.log (zwróć uwagę na powielone wpisy w logach)
   - sprawdź przez `gh issue list --state open`, czy któreś otwarte zgłoszenie dotyczy ścieżek danych lub logów.
   Sprawdź wyłącznie bezpośrednie powiązania, wywołania i miejsca styku z wymienionymi wyżej plikami w pozostałych częściach projektu (nie czytaj niepowiązanych plików w całości, żeby nie marnować limitów).
3. Sprawdź spójność zachowania na Windowsie, Linuksie i macOS (uprawnienia do folderów, długie ścieżki i polskie znaki np. w nazwie użytkownika Windowsa, podwójne zapisywanie wpisów w logu, bezpieczne czyszczenie folderu tymczasowego przy otwartych kilku projektach lub długich sesjach oraz ścieżki wymiany dla aktualnego DaVinci Resolve 21.1+ i wersji z Mac App Store).
4. Przygotuj dla mnie po polsku, prostym językiem bez żargonu i bez kodu, konkretny raport oparty na REALNYCH PRZYPADKACH Z ŻYCIA UŻYTKOWNIKA (zamiast suchych haseł opisz krok po kroku, co użytkownik robi, co dokładnie widzi na ekranie i co mu przestaje działać):
   (A) Co w tym miejscu wygląda dziwnie lub podejrzanie (dla każdego obejścia i starej migracji opisz realny przypadek: jaka katastrofa lub strata danych wydarzyłaby się u użytkownika, gdybyśmy to wyłączyli, i czy da się to bezpiecznie uprościć)?
   (B) Co obecnie może się psuć albo działać nieoptymalnie w oczach użytkownika (konkretne scenariusze krok po kroku: np. użytkownik na Windowsie z polskim nazwiskiem w ścieżce traci ustawienia po aktualizacji, na macOS po błędzie FFmpeg dostaje zdublowane logi nieczytelne dla wsparcia, albo po kilku długich filmach kończy mu się miejsce na dysku bo czyszczenie pomija albo kasuje aktywny projekt)?
   (C) Ponumerowana lista pytań decyzyjnych do mnie - przy każdej opcji opisz wprost, jak dokładnie zmieni się zachowanie widziane przez użytkownika (jak długo trzymamy pliki tymczasowe, czego migracja ma NIE dotykać).

Po mojej akceptacji i wdrożeniu: napisz testy ochronne (w tests/ i uruchom run_tests.py), przetestuj na żywo realny zapis/migrację/czyszczenie w bezpiecznym folderze testowym (nie tylko na makietach), wpisz pełną dokumentację do docs/CEMENTED.md, zaktualizuj docs/DEV_STATE.md, dopisz krótkie 3-4 wyrazowe hasło w .agents/rules/architecture.md (Sekcja 3, limit < 4 000 znaków) oraz odhacz Punkt 2 jako [x] ZAKOŃCZONO w ROADMAP_CEMENTING.md.
```

</details>

---

<a id="punkt-3"></a>

### 3. ✅ [ZAKOŃCZONO 2026-11-24] Okno bez ramki, własny pasek tytułu, tryb „Zawsze na wierzchu” i płynność animacji między systemami

> **Status:** ✅ **ZAKOŃCZONO I ZACEMENTOWANO (2026-11-24)**
> **Co zostało naprawione dla użytkownika:**
> - Naprawiono krytyczne zatrzymanie uruchamiania na Windows 11 przy budowaniu głównego okna (usunięto rekurencyjne wywołanie uchwytu okna w trakcie zdarzeń systemowych Windows, dodano pełne typy 64-bitowe Win32 API oraz czytelne przechwytywanie błędów uruchamiania do dziennika i okna błędu).
> - Wyeliminowano wielominutowe zacięcie instalatora Windows na 96% (`Creating shortcuts...` / `Registering application in OS`), zastępując powolne skanowanie PowerShella po plikach `venv/` natychmiastowym odblokowaniem w Rustcie.
> - Całkowicie usunięto własne, rysowane programowo cienie i przezroczyste marginesy ze wszystkich okien, popupów, ekranu startowego oraz instalatora Linuxa - zastępując je czystą, jednolitą ramką `1 px` (`#101010` na oknach głównych, `#2e2e2e` na dialogach i instalatorze) oraz natywnym cieniem systemowym tam, gdzie system obsługuje go czysto bez marginesów (Windows 11, macOS, Linux X11; na Linux Wayland sama ramka `1 px`).
> - Doprecyzowano wychodzenie z maksymalizacji: główne okno przyciskiem wraca do ostatniego rozmiaru i miejsca, a „zerwaniem” myszką do `70% x 70%` ekranu; okno Ustawień zawsze wraca do swojego małego rozmiaru domyślnego (zarówno przyciskiem, jak i zerwaniem).
> - Naprawiono proporcjonalne ustawianie okna pod kursorem podczas „zrywania” z maksymalizacji (brak przeskoku na lewą krawędź przy chwytaniu prawej strony paska), zachowując pełne rozciąganie z 8 krawędzi, tryb „Zawsze na wierzchu”, natychmiastowe odświeżanie ikony oraz płynne animacje VSync.
> **Gdzie opisano szczegóły i testy:** `docs/CEMENTED.md` (Sekcja 4), `docs/DEV_STATE.md` (Sekcja 4, pkt 13-14), testy i zrzuty w `tests/test_window_titlebar_vsync.py`.

<details>
<summary>Archiwalny prompt zrealizowanego punktu 3 (punkt zamknięty - nie uruchamiaj ponownie)</summary>

```text
Przeanalizuj punkt 3 planu cementowania: Zachowanie okien bez ramki, paska tytułu, ikony aplikacji, trybu „Zawsze na wierzchu” oraz synchronizacji odświeżania ekranu.

ZASADY PRACY:
1. W 1. kroku NIE edytuj żadnych plików - wykonaj wyłącznie analizę w trybie tylko do odczytu.
2. Przeanalizuj dokładnie te pliki:
   - src/gui/components/mixins.py
   - src/gui/components/titlebar.py
   - src/gui/utils.py
   - src/gui/vsync.py
   - metody okna i odświeżania w src/osdoc.py (wymuszanie ciemnego paska, zawsze na wierzchu)
   - fragmenty dotyczące odświeżania ikony, pełnego ekranu i „Zawsze na wierzchu” w src/gui/main_window.py oraz src/gui/dialogs/settings_dialog.py
   Sprawdź wyłącznie bezpośrednie powiązania, wywołania i miejsca styku z wymienionymi wyżej plikami w pozostałych częściach projektu (nie czytaj niepowiązanych plików w całości, żeby nie marnować limitów).
3. Sprawdź spójność między Windows, Linux (X11 i Wayland, KDE/GNOME) oraz macOS (ikona w Docku, skróty okna, brak białego błysku przy otwieraniu, zachowanie na wielu monitorach o różnym skalowaniu i odświeżaniu).
4. Przygotuj dla mnie po polsku, prostym językiem bez żargonu i bez kodu, konkretny raport oparty na REALNYCH PRZYPADKACH Z ŻYCIA UŻYTKOWNIKA (krok po kroku, co widzi i klika człowiek przed ekranem):
   (A) Co wygląda dziwnie lub podejrzanie (dla każdej systemowej sztuczki opisz, jaki konkretny brzydki błąd ekranu pojawiłby się u użytkownika bez niej - np. białe mignięcie, brak przyciągania do krawędzi, brak paska na ekranie)?
   (B) Co obecnie może się psuć albo działać nieoptymalnie w oczach użytkownika (konkretne scenariusze: np. użytkownik przeciąga okno z ekranu laptopa 150% na monitor 100% i okno ucina przyciski, na Linuksie Wayland klika maksymalizację i okno przykrywa pasek zadań, albo włącza „Zawsze na wierzchu” nad DaVinci Resolve i okno i tak chowa się pod spód)?
   (C) Ponumerowana lista pytań decyzyjnych do mnie - przy każdej opcji wyjaśnij dokładnie, jak okno ma się zachować przed oczami użytkownika (na drugim monitorze, po maksymalizacji, na macOS i Linuksie).

Po mojej akceptacji i wdrożeniu: napisz testy i zweryfikuj na żywo działanie prawdziwego okna (rozmiary, kliknięcia, płynność), wygeneruj zrzuty ekranu (PNG) zmienionych okien i sam je obejrzyj przed odpowiedzią, wpisz pełną dokumentację do docs/CEMENTED.md, zaktualizuj docs/DEV_STATE.md, dopisz krótkie 3-4 wyrazowe hasło w .agents/rules/architecture.md (Sekcja 3, limit < 4 000 znaków) oraz odhacz Punkt 3 jako [x] ZAKOŃCZONO w ROADMAP_CEMENTING.md.
```

</details>

---

<a id="punkt-4"></a>

### 4. ✅ [ZAKOŃCZONO 2026-11-25] Spójność języków, brak emoji i tekstów na sztywno, wygląd paska postępu i skalowanie interfejsu

> **Status:** ✅ **ZAKOŃCZONO I ZACEMENTOWANO (2026-11-25)**
> **Co zostało naprawione dla użytkownika:**
> - Wyrównano wszystkie 11 wersji językowych (`631` kluczy na język): przetłumaczono pozostałe teksty po angielsku (w tym 62 wpisy po chińsku), usunięto polskie wstawki w angielskim interfejsie (ekran ładowania AI, podpowiedzi plików, dialog eksportu, napis `WCZYTYWANIE...` na ekranie startowym), usunięto nieaktualne wzmianki o `BadWords 3.0`, długie myślniki oraz 113 martwych kluczy; brakujące tłumaczenia bezpiecznie wracają do angielskiego.
> - Zastąpiono wszystkie emotki i niespójne znaczki znakowe (`🛈`, `🔍`, `⏳`, `✔`, `✕`, `▲`/`▼`, `→`, `▾`) ostrymi ikonami wektorowymi SVG z jednego wspólnego systemu rysowania i zunifikowano dymki `(i)` między oknami.
> - Uodporniono całą aplikację na systemowe jasne motywy Windows, Linux (KDE/GTK) i macOS (jednolita ciemna paleta i zabezpieczenie koloru przesuwanego tekstu przed czarnym napisem na czarnym tle, z zachowaniem natywnych systemowych okien wyboru pliku) oraz usunięto błędy nieobsługiwanych stylów z dolnego odtwarzacza i panelu ścieżek.
> - Usunięto przycinanie rogów i końcówek paska postępu (również przy 1%-3%), ujednolicono pasek naprawczy na uruchamianiu oraz zabezpieczono napisy przetwarzania i okna Eksportu, Aktualizacji i Migracji przed ucinaniem przycisków przy skalowaniu 75%-200% na mniejszych ekranach.
> - Naprawiono w Ustawieniach **Eksport i Import ustawień** (zapis bieżących zmian, walidacja pliku przed zapisem i czytelne potwierdzenie/błąd), **Reset wszystkich ustawień** (czyste zerowanie zgód w `user.json`, kontrolek Zaawansowanych i markerów na ekranie głównym) oraz spójność **Powiadamiania o aktualizacjach i Autoaktualizacji** (powiązanie i przygaszanie przełączników, ręczny przycisk „Sprawdź teraz”, blokada sprawdzania w tle przy wyłączonym powiadamianiu i komunikat o restarcie po cichej autoaktualizacji; samo wyeliminowanie nadpisywania z `setupfiles/updater.py` na działającym Windows pozostaje w **Punkcie 21**).
> - Skrócono stale ładowaną regułę `.agents/rules/lessons_and_standards.md` z 15,6 KB do ok. 3 KB, przenosząc archiwalne wpisy do `docs/PO_STANDARDS.md`.
> **Gdzie opisano szczegóły i testy:** `docs/CEMENTED.md` (Sekcje 9 i 10), `docs/DEV_STATE.md` (Sekcja 4, pkt 16 i 18), testy regresyjne i wizualne PNG w `tests/test_point4_i18n_theme_dialogs.py` oraz `tests/test_visual_progress_bar.py`.

<details>
<summary>Archiwalny prompt zrealizowanego punktu 4 (punkt zamknięty - nie uruchamiaj ponownie)</summary>

```text
Przeanalizuj punkt 4 planu cementowania: Spójność tłumaczeń, usunięcie tekstów i emoji wpisanych na sztywno, odporność kolorów motywu na systemowe style, paski postępu oraz skalowanie ekranu.

ZASADY PRACY:
1. W 1. kroku NIE edytuj żadnych plików - wykonaj wyłącznie analizę w trybie tylko do odczytu.
2. Przeanalizuj dokładnie te obszary:
   - src/i18n/ (mechanizm ładowania i wszystkie pliki językowe)
   - src/config/app_constants.py, src/config/palette.py, src/config/languages.py
   - src/gui/widgets/progress_bar.py i użycie pasków postępu w src/gui/views/processing_view.py oraz src/gui/dialogs/splash_screen.py
   - miejsca z potencjalnym tekstem lub emoji na sztywno w src/gui/dialogs/ (m.in. export_dialog.py, v4_migration_dialog.py, settings_dialog.py), src/gui/main_window.py, src/gui/components/audio_preview.py, src/gui/components/video_preview.py
   - raport/raport.md (zgłoszenia testerów o czarnym tekście na czarnym tle, języku podpowiedzi i przyciętych rogach paska postępu)
   Sprawdź wyłącznie bezpośrednie powiązania, wywołania i miejsca styku z wymienionymi wyżej plikami w pozostałych częściach projektu (nie czytaj niepowiązanych plików w całości, żeby nie marnować limitów).
3. Sprawdź spójność między Windows, Linux (zwłaszcza KDE/GTK narzucające własną paletę) i macOS przy różnych poziomach powiększenia interfejsu (75%-150%).
4. Przygotuj dla mnie po polsku, prostym językiem bez żargonu i bez kodu, konkretny raport oparty na REALNYCH PRZYPADKACH Z ŻYCIA UŻYTKOWNIKA (wskaż konkretne miejsca na ekranach, które widzi użytkownik):
   (A) Co wygląda dziwnie lub podejrzanie (gdzie ominięto system tłumaczeń albo powielono rysowanie ikon i dlaczego ktoś to tak zostawił)?
   (B) Co obecnie psuje doświadczenie użytkownika (konkretne sytuacje z życia i raportów testerów: np. użytkownik wybiera język angielski, najeżdża na ikonkę usuwania pliku lub podpowiedź i nadal czyta tekst po polsku; ma jasny motyw systemu i widzi czarny napis na czarnym przycisku; przy 125%-150% powiększenia ucina mu rogi paska lub widzi systemową emotkę zamiast ikony aplikacji)?
   (C) Ponumerowana lista pytań decyzyjnych do mnie - przy każdej opcji opisz, co dokładnie zobaczy użytkownik (np. jak wygląda ikona zamiast emotki, jak zachowuje się aplikacja przy brakującym tłumaczeniu lub nietypowym skalowaniu).

Po mojej akceptacji i wdrożeniu: uruchom testy regresyjne i wizualne (tests/ + run_tests.py), sprawdź na żywo przełączanie języków i skali (75%-150%) w uruchomionym oknie, wygeneruj zrzuty ekranu wszystkich zmienionych ekranów/pasków i sam je obejrzyj przed odpowiedzią, wpisz pełną dokumentację do docs/CEMENTED.md, zaktualizuj docs/DEV_STATE.md, dopisz krótkie 3-4 wyrazowe hasło w .agents/rules/architecture.md (Sekcja 3, limit < 4 000 znaków) oraz odhacz Punkt 4 jako [x] ZAKOŃCZONO w ROADMAP_CEMENTING.md.
```

</details>

---

<a id="etap-2"></a>

## Etap 2 (v4.2): Dźwięk, transkrypcja AI i analiza tekstu

> Serce sztucznej inteligencji i obliczeń w BadWords: przygotowanie dźwięku, bezpieczne wykorzystanie karty graficznej lub procesora, rozpoznawanie mowy oraz porównywanie ze scenariuszem i wykrywanie powtórek.

---

<a id="punkt-5"></a>

### 5. ✅ [ZAKOŃCZONO 2026-12-17] Wyciąganie dźwięku z wideo/osi, wyszukiwanie FFmpeg i osobny tor wykrywania ciszy P10/P85

> **Status:** ✅ **ZAKOŃCZONO I ZACEMENTOWANO (2026-12-17)**
> **Co zostało naprawione dla użytkownika:**
> - Naprawiono wyszukiwanie FFmpeg/FFprobe na wszystkich 3 systemach: test uruchomienia `-version` działa teraz także na Windowsie (wyłapuje uszkodzone/zablokowane pliki), na macOS dodano skanowanie ścieżek Homebrew/MacPorts niewidocznych przy uruchamianiu z ikony, instalator macOS przestał kopiować kruche binarki Homebrew (używa zweryfikowanego pliku statycznego albo linku symbolicznego), a przy braku FFmpeg program pokazuje instrukcję dopasowaną do systemu (Windows/macOS/Linux).
> - Wdrożono dedykowany, osobny tor wykrywania ciszy `P10/P85` (`src/engine/silence_detector.py`): strumieniowany filtr `highpass 80 Hz` (4. rzędu, wycinający buczenie 50/60 Hz) + automatyczna kalibracja progu **Auto-próg** (domyślnie włączona w panelu Ciszy, Szybkiej Ciszy i Ustawieniach) + histereza 3,5 dB chroniąca ciche spółgłoski + domyślna, bezpieczna offline ochrona cichej mowy przez lokalny Silero VAD. Usunięto zapisywanie tymczasowej kopii `_norm.wav` na dysk i ujednolicono silnik między analizą, Szybką Ciszą i suwakiem w edytorze (błyskawiczne przeliczanie z pamięci bez ingerencji w surowy dźwięk dla ASR v2 i odsłuchu).
> - Dodano wybór ścieżki audio dla plików wielościeżkowych (np. OBS: gra + mikrofon) bezpośrednio na karcie pliku i w kolejce plików (`A1`/`A2`/`Mix`), czytelny komunikat przy pliku całkowicie bez dźwięku oraz automatyczne wstawianie równej ciszy dla niemych przebitek B-roll w kolejce wieloplikowej.
> - Dodano płynny postęp wyciągania dźwięku (`-progress pipe:1`), natychmiastowe przerywanie FFmpeg po kliknięciu Anuluj, bezpieczne escapowanie ścieżek ze spacjami/polskimi znakami/apostrofami oraz uszczelniono szybki skrót Direct Audio w DaVinci Resolve (w tym mostek Lua dla Free 21.1+: kontrola prędkości klipu, efektów audio, wyciszenia i bezpieczny powrót na render Resolve przy plikach wielościeżkowych).
> **Gdzie opisano szczegóły i testy:** `docs/CEMENTED.md` (Sekcja 13), `docs/DEV_STATE.md`, testy regresyjne i na żywo z FFmpeg w `tests/test_point5_ffmpeg_extraction_and_silence_p10_p85.py`.

<details>
<summary>Archiwalny prompt zrealizowanego punktu 5 (punkt zamknięty - nie uruchamiaj ponownie)</summary>

```text
Przeanalizuj punkt 5 planu cementowania (przekalibrowany po ASR v2 i stabilizacji 4.2.0): Wyszukiwanie FFmpeg, wyciąganie dźwięku z klipów oraz osobny tor wykrywania ciszy P10/P85 (bez ingerencji w ASR v2 i odsłuch).

ZASADY PRACY:
1. W 1. kroku NIE edytuj żadnych plików - wykonaj wyłącznie analizę w trybie tylko do odczytu.
2. Przeanalizuj dokładnie te pliki i powiązania:
   - src/engine/audio_extraction.py
   - część przygotowania mediów, łączenia dźwięku i detekcji ciszy w src/engine/audio_engine.py (z uwzględnieniem meta_audio_duration, meta_silence_overrides oraz reguły sąsiedztwa ciszy ze stabilizacji S4)
   - wyszukiwanie narzędzia FFmpeg w src/osdoc.py
   - docs/CEMENTED.md (Sekcja 12 - niezmienniki ASR v2 i osi NLE)
   - raport/logi_macOS_prawdopodobnie_blad_pobierania_ffmpega.log
   Sprawdź wyłącznie bezpośrednie powiązania, wywołania i miejsca styku z wymienionymi wyżej plikami w pozostałych częściach projektu (nie czytaj niepowiązanych plików w całości, żeby nie marnować limitów).
3. Sprawdź, czy rozwiązanie jest optymalne i spójne między Windows, Linux i macOS (różne formaty wideo/audio, ścieżki ze spacjami lub polskimi znakami, bardzo długie nagrania, pliki bez dźwięku albo z kilkoma ścieżkami audio, oraz ścieżki klipów przekazywane z DaVinci Resolve w tym przez mostek Lua w wersji Free 21.1+). Zaprojektuj osobny, bezpieczny tor analizy audio TYLKO dla wykrywania ciszy (pomiar tła pokoju P10 vs aktywnej mowy P85 + highpass 80 Hz + auto-próg / histereza / weryfikacja Silero VAD, bez ślepego podbijania szumu tła i bez ruszania odsłuchu ani ASR v2).
4. Przygotuj dla mnie po polsku, prostym językiem bez żargonu i bez kodu, konkretny raport oparty na REALNYCH PRZYPADKACH Z ŻYCIA UŻYTKOWNIKA:
   (A) Co wygląda dziwnie lub podejrzanie (jakie obejścia siedzą przy szukaniu FFmpeg i wykrywaniu ciszy - co realnie zepsułoby się w nagraniu użytkownika, gdybyśmy je wyjęli)?
   (B) Co obecnie może się psuć w oczach użytkownika (konkretne przypadki: np. użytkownik na macOS wrzuca film i po kliknięciu Analizuj widzi błąd FFmpeg mimo że program go pobierał; wrzuca nagranie ekranu bez ścieżki audio albo grę z 2 ścieżkami audio i transkrypcja analizuje pustkę lub grę zamiast mikrofonu; przy 3-godzinnym pliku czeka bardzo długo bez informacji o etapie)?
   (C) Ponumerowana lista pytań decyzyjnych do mnie - przy każdej opcji opisz jasno, co zobaczy użytkownik i co dostanie na ekranie (komunikat przy braku dźwięku, wybór ścieżki, brak FFmpeg, auto-próg ciszy).

Po mojej akceptacji i wdrożeniu: napisz testy blokujące regresję (tests/ + run_tests.py) oraz przetestuj na żywo prawdziwy przebieg FFmpeg na próbce audio/wideo (nie tylko testy na makietach), wpisz pełną dokumentację do docs/CEMENTED.md, zaktualizuj docs/DEV_STATE.md, dopisz krótkie 3-4 wyrazowe hasło w .agents/rules/architecture.md (Sekcja 3, limit < 4 000 znaków) oraz odhacz Punkt 5 jako [x] ZAKOŃCZONO w ROADMAP_CEMENTING.md.
```

</details>

---

<a id="punkt-6"></a>

### 6. ✅ [ZAKOŃCZONO 2026-12-17] Wykrywanie sprzętu AI (CUDA / Vulkan / Apple Silicon MLX / CPU) i bezpieczny powrót na procesor

> **Status:** ✅ **ZAKOŃCZONO I ZACEMENTOWANO (2026-12-17)**
> **Co zostało naprawione dla użytkownika:**
> - Scalono rozproszone wykrywanie sprzętu AI (`osdoc.py`, `wcpp_backend.py`, `transcription.py`, `asr_v2.py`, `self_heal.py`) w jeden wspólny, lekki moduł (`src/engine/hardware.py`) z pamięcią podręczną i jawnymi limitami czasu (`timeout=5s`), bez wywoływania `nvidia-smi` na macOS i bez dublowania sondy CUDA przy starcie analizy (sprawdzane są teraz jednocześnie `cuBLAS` i `cuDNN`, z potwierdzeniem braku regresji GitHub `#19`).
> - Naprawiono krytyczny błąd sondy Vulkan i ONNX przy uruchamianiu przez natywną ikonę `BadWords.exe` / `BadWords` na czystym Windowsie bez zainstalowanego Pythona w systemie (sondy zawsze używają wbudowanego środowiska `venv` i odrzucają zaślepki Sklepu Microsoft `WindowsApps`), dzięki czemu karty AMD/Intel Vulkan oraz ochrona cichej mowy Silero VAD działają niezawodnie u każdego użytkownika.
> - Naprawiono tryb `CPU` oraz awaryjny powrót na procesor na Macach Apple Silicon (M1-M5) przez bezpieczny tryb `mlx_cpu` korzystający z już pobranego modelu MLX (bez błędu braku `faster-whisper`), naprawiono spójność dla Rosetta 2 oraz wygaszono i pominięto niekompatybilne sprawdzanie `Typu obliczeń` na Apple Silicon i kartach Vulkan.
> - Dodano w **Ustawienia -> Silnik AI** czytelny, jednowierszowy status aktywnego silnika z powodem użycia CPU (np. sterownik NVIDIA `< 525`, zintegrowana grafika, VRAM `< 6 GB`, Rosetta 2), dyskretny pasek ostrzeżenia o nieaktualnym/brakującym pakiecie Microsoft Visual C++ 2015-2022 na Windowsie (gdy ONNX działa w trybie zapasowym), komunikat na pasku statusu podczas awaryjnego przełączenia z GPU na CPU (wszystko w 11 językach, 764 klucze) oraz pełną ochronę wolnego RAM (`LowMemoryError`) także na ścieżce awaryjnego przełączenia przed startem CUDA.
> - Naprawiono szybkie wykrywanie kart AMD/Intel Vulkan w samonaprawie na Windowsie (bez odrzucania karty, gdy sterownik nie zapisał `qwMemorySize` w rejestrze) oraz szybkie pomijanie starych sterowników NVIDIA `< 525` na starcie Linuksa.
> **Gdzie opisano szczegóły i testy:** `docs/CEMENTED.md` (Sekcja 3 i Sekcja 14), `docs/DEV_STATE.md`, testy regresyjne i sondowanie na żywo w `tests/test_point6_hardware_detection_and_fallback.py`.

<details>
<summary>Archiwalny prompt zrealizowanego punktu 6 (punkt zamknięty - nie uruchamiaj ponownie)</summary>

```text
Przeanalizuj punkt 6 planu cementowania (przekalibrowany po ASR v2 i stabilizacji S1A/S1B/S6A): Ujednolicone wykrywanie i weryfikacja sprzętu dla ASR v2 (NVIDIA CUDA, Vulkan GPU, Apple Silicon MLX, Intel Mac, CPU, ONNX) oraz bezpieczne przełączanie awaryjne na procesor.

ZASADY PRACY:
1. W 1. kroku NIE edytuj żadnych plików - wykonaj wyłącznie analizę w trybie tylko do odczytu.
2. Przeanalizuj dokładnie te obszary:
   - sprawdzanie karty graficznej, sterowników, bibliotek i fizycznych rdzeni procesora w src/osdoc.py
   - wykrywanie i fallbacki w src/engine/wcpp_backend.py, src/engine/transcription.py oraz src/startup/self_heal.py
   - testy w tests/test_host_env_fixes.py i tests/test_asr_v2_pipeline.py oraz docs/CEMENTED.md (Sekcja 3 i 12)
   - zamknięte zgłoszenie GitHub #19 (`gh issue view 19`) i otwarte zgłoszenia (`gh issue list --state open`).
   Sprawdź wyłącznie bezpośrednie powiązania, wywołania i miejsca styku z wymienionymi wyżej plikami w pozostałych częściach projektu (nie czytaj niepowiązanych plików w całości, żeby nie marnować limitów).
3. Sprawdź spójność między Windows, Linux i macOS (tryb Auto, ręcznie wymuszone GPU bez karty lub ze starym sterownikiem/iGPU, brak VC++ dla ONNX, niski RAM <= 8 GB, różnice Intel Mac vs Apple Silicon) oraz upewnij się, że PC bez NVIDIA nigdy nie wymaga `faster-whisper`/`ctranslate2`/CUDA.
4. Przygotuj dla mnie po polsku, prostym językiem bez żargonu i bez kodu, konkretny raport oparty na REALNYCH PRZYPADKACH Z ŻYCIA UŻYTKOWNIKA:
   (A) Co w tym obszarze zostało już naprawione w stabilizacji 4.2.0, a gdzie nadal siedzą duplikaty lub kruche obejścia między modułami?
   (B) Co nadal może się psuć lub działać niespójnie w oczach użytkownika (konkretne scenariusze: ręcznie wymuszone GPU na komputerze bez karty, stare iGPU, brak VC++, niski RAM)?
   (C) Ponumerowana lista pytań decyzyjnych do mnie - przy każdej opcji wyjaśnij, co zobaczy użytkownik (np. dyskretne powiadomienie przy fallbacku vs ciche przełączenie na procesor).

Po mojej akceptacji i wdrożeniu: rozbuduj testy w tests/ (uruchom run_tests.py), przetestuj na żywo prawdziwe sondowanie sprzętu i bezpieczny powrót awaryjny na procesor, a jeśli zmienisz okienka/komunikaty ostrzeżeń - wygeneruj i obejrzyj zrzuty ekranu, wpisz pełną dokumentację do docs/CEMENTED.md, zaktualizuj docs/DEV_STATE.md, dopisz krótkie 3-4 wyrazowe hasło w .agents/rules/architecture.md (Sekcja 3, limit < 4 000 znaków) oraz odhacz Punkt 6 jako [x] ZAKOŃCZONO w ROADMAP_CEMENTING.md.
```

</details>

---

<a id="punkt-7"></a>

### 7. ✅ [ZAKOŃCZONO 2026-12-17] Pobieranie modeli AI, silnik ASR v2 i strumieniowanie słów na żywo

> **Status:** ✅ **ZAKOŃCZONO I ZACEMENTOWANO (2026-12-17)**
> **Co zostało naprawione dla użytkownika:**
> - Zastąpiono sklejane w locie skrypty tymczasowe (`fw_downloader.py`, `fw_runner_*.py`, 640-linijkowy generator) dwoma stałymi, czystymi modułami (`src/engine/model_downloader.py`, `src/engine/asr_v2_runner.py`) przyjmującymi bezpieczny plik konfiguracyjny UTF-8 JSON (pełne bezpieczeństwo dla ścieżek z polskimi znakami i wszystkich 6 wariantów backendów: `cuda_fw`, `cpu_fw`, `wcpp_vulkan`, `wcpp_cpu`, `mlx`, `mlx_cpu`), naprawiono wybór domyślnego promptu dla języków innych niż angielski oraz poprawiono skalę paska postępu dla modelu Vulkan FP16 (`3.095 GB`).
> - Dodano przycisk **Anuluj** pod paskiem postępu na ekranie przetwarzania (dla Analizy i Szybkiej Ciszy, ukryty dla importu `.bws` i montażu w Resolve) oraz wektorowy przycisk **`X`** na górnej pigułce statusu podczas transkrypcji na żywo - anulowanie przerywa pobieranie Whispera, alignera ONNX i Silero VAD oraz zamyka całą grupę procesów potomnych (bez sierocych `whisper-server` na Windows/macOS/Linux) i czysto wraca na ekran powitalny.
> - Zdiagnozowano i zamknięto otwarte zgłoszenie `raport/resolved/2026-12-16_033_1b57ba70_macos` (`#033` na macOS Apple Silicon MLX): wyeliminowano wyścig przy zamykaniu okna w trakcie długiej transkrypcji (`closeEvent` najpierw anuluje `AnalysisWorker`, a worker sprawdza także flagę anulowania w silniku) oraz przekazano rzeczywistą treść błędu `FW_ERROR:` z procesu potomnego w przetłumaczonym komunikacie zamiast surowego angielskiego komunikatu bez szczegółów.
> - Rozbito komunikaty błędów pobierania na 3 zrozumiałe kategorie w 11 językach (774 klucze): brak miejsca na dysku, brak uprawnień/blokada antywirusa oraz problem sieci/zapory (odfiltrowane z fałszywych auto-raportów awarii), dodano czytelne okno **„Nie wykryto mowy”** dla nagrań w 100% bez głosu, naprawiono pozycjonowanie i przycinanie błędów na górnej pigułce statusu oraz włączono natychmiastowy start offline (`local_files_only=True`) dla już pobranych modeli Whispera + limity sieciowe `12s` (ONNX) / `10s` (Silero VAD).
> - Zabezpieczono strumieniowanie słów na żywo: podczas napływania słów zablokowano edycję/dzielenie/usuwanie tekstu słów (z czytelną podpowiedzią w menu PPM) przy pełnym zachowaniu kolorowania (niezmiennik Sekcji 11) i skoku do fali, wyeliminowano zbędne przerysowywanie wykresu fali przy każdym fragmencie, naprawiono tytuł trybu Plików i zachowanie ręcznych zmian „Auto-wycinaj” oraz dodano czyszczenie częściowego strumienia po awaryjnym przejściu z GPU na CPU.
> **Gdzie opisano szczegóły i testy:** `docs/CEMENTED.md` (Sekcja 12 i Sekcja 15), `docs/DEV_STATE.md`, testy regresyjne i uruchomienia na żywo w `tests/test_point7_models_asr_runner_streaming.py`.

<details>
<summary>Archiwalny prompt zrealizowanego punktu 7 (punkt zamknięty - nie uruchamiaj ponownie)</summary>

```text
Przeanalizuj punkt 7 planu cementowania (przekalibrowany po ASR v2 i stabilizacji S1A/S1B/S6A): Pobieranie modeli AI (Whisper + ONNX), zastąpienie sklejanych skryptów ASR v2 stałymi modułami oraz strumieniowanie słów na żywo do edytora i osi fali.

ZASADY PRACY:
1. W 1. kroku NIE edytuj żadnych plików - wykonaj wyłącznie analizę w trybie tylko do odczytu.
2. Przeanalizuj dokładnie te pliki:
   - src/engine/transcription.py, src/engine/asr_v2.py, src/engine/wcpp_backend.py
   - src/config/analysis_params.py (domyślne podpowiedzi i ustawienia AI)
   - src/handlers/analysis_worker.py
   - wywołania analizy i strumieniowania w src/engine/audio_engine.py oraz odbiór fragmentów na żywo w src/gui/main_window.py, src/gui/components/transcription_canvas.py i src/gui/components/waveform_timeline.py
   - docs/CEMENTED.md (Sekcja 12) oraz historyczne zgłoszenia GitHub #7, #3 i #19 (`gh issue view 7`, `gh issue view 3`).
   Sprawdź wyłącznie bezpośrednie powiązania, wywołania i miejsca styku z wymienionymi wyżej plikami w pozostałych częściach projektu (nie czytaj niepowiązanych plików w całości, żeby nie marnować limitów).
3. Sprawdź działanie i spójność na Windows, Linux i macOS dla wszystkich 4 backendów (`cuda_fw`, `wcpp_vulkan`, `wcpp_cpu`, `mlx`): przerwanie pobierania lub analizy w połowie, brak sieci, ścieżki z polskimi znakami, czyste sprzątanie procesów i zachowanie ręcznych oznaczeń podczas strumieniowania (niezmiennik Sekcji 11).
4. Przygotuj dla mnie po polsku, prostym językiem bez żargonu i bez kodu, konkretny raport oparty na REALNYCH PRZYPADKACH Z ŻYCIA UŻYTKOWNIKA:
   (A) Co w tym miejscu zostało już załatane w stabilizacji 4.2.0, a jakie kruche pozostałości (np. sklejane w locie skrypty) warto teraz wyprostować?
   (B) Co obecnie może się jeszcze psuć z perspektywy użytkownika (słaby internet, przerwanie w połowie, wielojęzyczne komunikaty błędów, strumieniowanie na żywo)?
   (C) Ponumerowana lista pytań decyzyjnych do mnie - przy każdej opcji opisz, co dokładnie zobaczy i zrobi użytkownik.

Po mojej akceptacji i wdrożeniu: napisz testy blokujące regresję (tests/ + run_tests.py), przetestuj na żywo uruchamianie potoku transkrypcji/anulowania i obsługę błędów sieci, wygeneruj i obejrzyj zrzuty ekranu okien pobierania/błędów, wpisz pełną dokumentację do docs/CEMENTED.md, zaktualizuj docs/DEV_STATE.md, dopisz krótkie 3-4 wyrazowe hasło w .agents/rules/architecture.md (Sekcja 3, limit < 4 000 znaków) oraz odhacz Punkt 7 jako [x] ZAKOŃCZONO w ROADMAP_CEMENTING.md.
```

</details>

---

<a id="punkt-8"></a>

### 8. ✅ [ZAKOŃCZONO 2026-12-18] Wykrywanie powtórek, słów-wypełniaczy, fragmentów niezrozumiałych i ochrona ręcznych oznaczeń/kłódek

> **Status:** ✅ **ZAKOŃCZONO I ZACEMENTOWANO (2026-12-18)**
> **Co zostało naprawione dla użytkownika:**
> - **Nowy silnik Standalone v6.1 PURE - wykrywanie powtórek i zacięć bez scenariusza (Decyzje 1A, 2A, 6A, v6.1 1A/4B):** „Analizuj (Samodzielnie)” zaznacza na niebiesko **wyłącznie wcześniejsze, nieudane podejścia i zacięcia**, zostawiając ostatnie dobre ujęcie białe (gotowe do bezpośredniego auto-wycinania). Zamiast sztywnych list słów i fraz działa teraz uniwersalny, niezależny od języka silnik **Tekst + Fala dźwiękowa** (statystyczna waga słów z danego nagrania, ujednolicanie polskich/obcych znaków i odmian, lokalne dopasowanie sekwencji, lekkie strumieniowe porównanie barwy/głośności fali WAV, ochrona rozmówcy w podcastach 2-osobowych i bezpiecznik chaosu dla zepsutego audio; pełny tryb zapasowy dla starych projektów `.bws` bez WAV). W **Ustawienia -> Edytor i płótno** dodano przełącznik **Czułość wykrywania** (`Ostrożna` / `Zbalansowana` / `Agresywna`) w 11 językach oraz pracę w tle dla nagrań `> 3 000` słów (~1,86 s dla 5,5 godziny mowy bez przycinania okna). Na 8 prawdziwych nagraniach EN+PL wynik skoczył o `+51%` trafionych wpadek przy spadku błędnych cięć dobrych zdań z `34` do `0`.
> - **Auto-wypełniacze i edycja tekstu (Decyzja 5A):** Przełącznik „Auto-wypełniacze” i zapis listy wypełniaczy dotykają teraz wyłącznie słów-wypełniaczy (przestały kasować niebieskie powtórki, zielone literówki, czerwone błędy ze scenariusza i brązowe `(...)`), trwale synchronizują dodane/usunięte słowa również przy interpunkcji drukarskiej (`„yyy”`, `yyy…`, `um-`), zapamiętują stan przełącznika oraz automatycznie zdejmują czerwień wypełniacza po ręcznej poprawie tekstu słowa (np. *„um”* -> *„dom”*).
> - **Halucynacje AI i „Wyczyść wszystkie oznaczenia” (Decyzja 4A):** Halucynacje (`[xN]`) są wykrywane wyłącznie jednym, świadomym tempa silnikiem ASR v2 jako automatyczna czerwień (bez udawania ręcznego malowania), dzięki czemu wygumkowane lub przemalowane halucynacje nie wracają na czerwono po ponownej analizie. „Wyczyść wszystkie oznaczenia” czyści cały transkrypt naprawdę do białego (łącznie z wypełniaczami i halucynacjami) z pełnym Cofnij (`Ctrl+Z`).
> - **Warstwy filtrów, dzielenie zdań, kłódki i `.bws` (Decyzja 3B):** Zachowano przełączanie nakładek brązowych/zielonych z natychmiastowym odświeżaniem przekreśleń cięć, poprawiono dzielenie zdań przy cudzysłowach/nawiasach i znakach CJK (bez ucinania na `...`), zabezpieczono nagrania złożone z samych wypełniaczy i otwieranie `.bws` przed ukryciem pierwszego słowa, a także uszczelniono ochronę kłódek, edycji czasu (również po usunięciu słowa), `words_data[0]` i `propagate_status_change`.
> **Gdzie opisano szczegóły i testy:** `docs/CEMENTED.md` (Sekcja 16), `docs/DEV_STATE.md`, testy w `tests/test_standalone_v6_engine.py`, `tests/test_point8_repeats_fillers_locks.py`, `tests/test_algorithms.py` oraz `tests/test_data_contracts.py`.

<details>
<summary>Archiwalny prompt zrealizowanego punktu 8 (punkt zamknięty - nie uruchamiaj ponownie)</summary>

```text
Przeanalizuj punkt 8 planu cementowania (przekalibrowany po ASR v2 i stabilizacji S3): Czyszczenie halucynacji AI, dzielenie na zdania, samodzielne wykrywanie powtórek i zacięć, automatyczne wypełniacze oraz nienaruszalność ręcznych oznaczeń, Gumki, `[inaudible]` i kłódek słów.

ZASADY PRACY:
1. W 1. kroku NIE edytuj żadnych plików - wykonaj wyłącznie analizę w trybie tylko do odczytu.
2. Przeanalizuj dokładnie te pliki i testy:
   - src/algorithms.py (czyszczenie halucynacji, samodzielna analiza powtórek, reguła pierwszeństwa oznaczeń ręcznych, obsługa Gumki `manual_status='normal'` i ochrona słów z `manual_locked_*`/`manual_time_edited`/`manual_text_edited`)
   - metody budowania struktury słów i analizy w src/engine/audio_engine.py oraz `_calculate_visual_layer` w src/gui/main_window.py
   - testy w tests/test_algorithms.py, tests/test_data_contracts.py i docs/CEMENTED.md (Sekcja 12).
   Sprawdź wyłącznie bezpośrednie powiązania, wywołania i miejsca styku z wymienionymi wyżej plikami w pozostałych częściach projektu (nie czytaj niepowiązanych plików w całości, żeby nie marnować limitów).
3. Sprawdź poprawność działania na skrajnych przypadkach (puste nagrania, brak wykrytej mowy, wielokrotne klikanie Standalone po użyciu Gumki, przełączanie filtrów po ręcznej edycji/kłódce, nieangielskie znaki i interpunkcja).
4. Przygotuj dla mnie po polsku, prostym językiem bez żargonu i bez kodu, konkretny raport oparty na REALNYCH PRZYPADKACH Z ŻYCIA UŻYTKOWNIKA:
   (A) Co wygląda dziwnie lub podejrzanie (gdzie siedzą ukryte zasady kolejności warstw kolorów, Gumki, kłódek i pamięci pierwszego elementu listy - co dokładnie rozjechałoby się na montażu, gdyby ktoś to naruszył)?
   (B) Co obecnie może się psuć z perspektywy montażysty (konkretne przykłady zdań/nagrań)?
   (C) Ponumerowana lista pytań decyzyjnych do mnie - przy każdej opcji podaj konkretny przykład na zdaniu, jak zachowa się tekst po kliknięciu użytkownika i zmianie automatu.

Po mojej akceptacji i wdrożeniu: rozbuduj testy w tests/ (run_tests.py) z prawdziwymi przypadkami zdań/powtórek/kłódek/pustych nagrań, wpisz pełną dokumentację do docs/CEMENTED.md, zaktualizuj docs/DEV_STATE.md, dopisz krótkie 3-4 wyrazowe hasło w .agents/rules/architecture.md (Sekcja 3, limit < 4 000 znaków) oraz odhacz Punkt 8 jako [x] ZAKOŃCZONO w ROADMAP_CEMENTING.md.
```

</details>

---

<a id="punkt-9"></a>

### 9. ✅ [ZAKOŃCZONO 2026-12-22] Wczytywanie scenariuszy (DOCX/PDF/TXT), porównanie ze scenariuszem i widok obok siebie (Side-by-Side)

> **Status:** ✅ **ZAKOŃCZONO I ZACEMENTOWANO (2026-12-22)**
> **Co zostało naprawione dla użytkownika:**
> - **Niezawodny czytnik plików scenariusza (`src/engine/script_reader.py`, Decyzja 4A):** pliki `.docx` zachowują podział na akapity, nie rozrywają słów podzielonych w XML Worda (np. „przepraszam”, „Wrocław”) i pomijają usunięte ślady zmian; pliki `.pdf` normalizują polskie znaki/ligatury (`ﬁlm` -> `film`), sklejają słowa przenoszone myślnikiem na końcu wiersza oraz wykrywają PDF-y zaszyfrowane hasłem i zeskanowane obrazy bez tekstu; pliki `.txt` obsługują UTF-8 (z/bez BOM), UTF-16 oraz polskie kodowanie Windows (CP1250/CP1252/CP1251). Błędne pliki pokazują zrozumiałe okno ostrzeżenia w języku użytkownika bez niszczenia tekstu w polu scenariusza, a wklejanie przez `setPlainText` chroni dopiski typu `<B-roll>` / `<pauza>`.
> - **Wielojęzyczne podpowiedzi trudnych słów i przełącznik ekranu powitalnego (Decyzja 6A):** podpowiedzi dla ASR v2 rozpoznają teraz polskie i międzynarodowe nazwy własne z diakrytykami (`Wrocław`, `Łódź`, `Gdańsk`, `München`, `Élysée`, `Київ`), usunięto martwy duplikat z silnika audio, a wyłączenie przełącznika pracy ze scenariuszem na ekranie powitalnym gwarantuje, że ukryty tekst nie uruchamia po cichu porównania ani nie miesza podpowiedzi (z zachowaniem tekstu w panelu edytora).
> - **Nowy silnik porównania Compare v2 („Signal + Script” - `src/engine/script_compare.py`, `src/engine/script_compare_runner.py`, Decyzje 1A, 2A, 3A, 4A):** zastąpiono stare porównywanie korytarzem sterowanym kotwicami z karami afinicznymi (`O(S*band)` RAM), wielojęzycznym rozwijaniem liczb/lat/ułamków/procentów (`num2words`: `2026`, `50%`, `23,976` -> 100% trafień zamiast 0%), prawdziwą miarą kolejności liter (koniec z fałszywym dopasowaniem anagramów jak `stali`/`listę`), rozróżnieniem homofonów (`morze`/`może` białe) od literówek/odmian (`sprawdź`/`ustawienie` zielone), naprawą myślników jąkania (`-this`) i wielokropków przy liczbach (`1020... 1080`), twardą ochroną krótkich zacięć (`or... or`, `w... w`) oraz dobrych słów przy granicy zdania (`1080 Ti.`, `-this, or when you`), wsparciem fali WAV do rozdzielania nieudanych podejść (niebieskie) od cichych komentarzy pod nosem (czerwone), ochroną kompletnego ujęcia przed urwanym późniejszym oraz odzyskiwaniem przestawionych akapitów (przy zachowaniu `#8` otwartego). Na realnym `demo.bws` liczba krytycznych błędów spadła z **7 do 0** (`104 ms`), a na teście 3000 x 3500 słów z 500-słowną dygresją osiągnięto **100% trafności**. Zastąpiono też tymczasowy skrypt stałym modułem w tle oraz zabezpieczono ręczne kolory, kłódki, edycje inline, `[inaudible]`, halucynacje i metadane `words_data[0]`.
> - **Dopracowany widok Obok siebie (Side-by-Side, Decyzja 3A):** utrwalono indeks dopasowania w zapisach `.bws`, przywrócono zwinięte fragmenty `(...)` z bezstratnym przełącznikiem ich widoczności, naprawiono zawijanie lewej kolumny przy długich znacznikach czasu (zero nachodzenia na środek), dodano klikalne znaczniki czasu `[01:23]` przeskakujące głowicę, odblokowano menu PPM z żywym odświeżaniem wierszy po edycji/usunięciu/Cofnij/Ponów, naprawiono styl przycisku po wpisaniu tekstu oraz zdjęto etykietę `(BETA)` we wszystkich 11 językach (789 kluczy).
> **Gdzie opisano szczegóły i testy:** `docs/CEMENTED.md` (Sekcja 17), `docs/DEV_STATE.md`, testy regresyjne na realnych plikach DOCX/PDF/TXT i widoku Qt w `tests/test_point9_script_compare_and_sbs.py`.

<details>
<summary>Archiwalny prompt zrealizowanego punktu 9 (punkt zamknięty - nie uruchamiaj ponownie)</summary>
```text
Przeanalizuj punkt 9 planu cementowania (przekalibrowany po ASR v2 i stabilizacji S3): Obsługa plików scenariusza (DOCX/PDF/TXT), podpowiedzi trudnych słów dla ASR v2, algorytm porównania ze scenariuszem (z ochroną kłódek, edycji słów i `[inaudible]`) oraz widok porównania obok siebie (Side-by-Side).

ZASADY PRACY:
1. W 1. kroku NIE edytuj żadnych plików - wykonaj wyłącznie analizę w trybie tylko do odczytu.
2. Przeanalizuj dokładnie te obszary:
   - wczytywanie DOCX/PDF, dopasowywanie ze scenariuszem, ochrona ręcznie edytowanych/zablokowanych słów oraz budowanie układu Side-by-Side w src/algorithms.py
   - wyciąganie trudnych słów (hotwords dla ASR v2) i uruchamianie porównania w src/engine/audio_engine.py
   - src/gui/panels/script_panel.py
   - obsługa wczytywania skryptu, uruchamiania analizy porównawczej (`_finalize_analysis_words`) i widoku Side-by-Side w src/gui/main_window.py
   - zobacz też otwarte zgłoszenie GitHub #8 (`gh issue view 8`) wyłącznie jako kontekst przyszłego kierunku rozwoju - NIE wdrażaj teraz funkcji z #8 i NIE zamykaj #8; sprawdź tylko, czy obecne porządki ułatwią jego realizację w przyszłości.
   Sprawdź wyłącznie bezpośrednie powiązania, wywołania i miejsca styku z wymienionymi wyżej plikami w pozostałych częściach projektu (nie czytaj niepowiązanych plików w całości, żeby nie marnować limitów).
3. Sprawdź zachowanie na Windows, Linux i macOS (kodowanie polskich i międzynarodowych znaków w plikach TXT/PDF/DOCX, bardzo duże dokumenty, sytuacja gdy lektor przeczytał fragment w innej kolejności albo zaimprowizował długi blok, zachowanie kłódek i `[inaudible]` oraz Cofnij/Ponów po Compare).
4. Przygotuj dla mnie po polsku, prostym językiem bez żargonu i bez kodu, konkretny raport oparty na REALNYCH PRZYPADKACH Z ŻYCIA UŻYTKOWNIKA:
   (A) Co wygląda dziwnie lub podejrzanie (jakie skróty albo osobne sposoby odpalania analizy scenariusza tu siedzą i dlaczego są - czy ułatwią przyszłe nieliniowe dopasowanie z `#8`)?
   (B) Co obecnie może się psuć w oczach użytkownika (konkretne scenariusze: PDF z polskimi znakami, długa dygresja, duży DOCX, interakcja z ręcznie edytowanymi słowami/kłódkami)?
   (C) Ponumerowana lista pytań decyzyjnych do mnie - przy każdej opcji wyjaśnij, co zobaczy użytkownik w panelu scenariusza i widoku Obok siebie.

Po mojej akceptacji i wdrożeniu: napisz testy regresyjne (tests/ + run_tests.py) na realnych plikach DOCX/PDF/TXT z polskimi znakami, jeśli zmienisz widok Side-by-Side/panel scenariusza - wygeneruj i obejrzyj zrzuty ekranu, wpisz pełną dokumentację do docs/CEMENTED.md, zaktualizuj docs/DEV_STATE.md, dopisz krótkie 3-4 wyrazowe hasło w .agents/rules/architecture.md (Sekcja 3, limit < 4 000 znaków) oraz odhacz Punkt 9 jako [x] ZAKOŃCZONO w ROADMAP_CEMENTING.md.
```

</details>

---

<a id="etap-3"></a>

## Etap 3 (v4.3): Ekran powitalny, edytor, podgląd audio/wideo i okna ustawień

> Warstwa wizualna i codzienna wygoda montażu: bezpieczne odchudzenie głównego okna w 3 małych krokach, stabilny odtwarzacz z podglądem wideo i suwakami ciszy na żywo, szybki edytor tekstu (w tym rozwiązanie problemu zacinania na wielogodzinnych filmach z `#20`) oraz czyste ustawienia.

---

<a id="punkt-10a"></a>

### 10A. ✅ [ZAKOŃCZONO 2026-12-27] Odchudzenie głównego okna (część 1): statystyki cięć, legenda kolorów, podgląd przekreśleń i eksport tekstu

> **Status:** ✅ **ZAKOŃCZONO I ZACEMENTOWANO (2026-12-27)**
> **Co zostało naprawione i uporządkowane dla użytkownika:**
> - Wydzielono cały blok statystyk ciszy, legendy kolorów, podglądu przekreśleń cięć, warstwy wizualnej słów, przełączników kolorów w panelu Montażu (w tym ukrywanie opcji tylko dla Resolve w trybie plikowym), szybkiego wycinania pojedynczym kolorem oraz eksportu/kopiowania czystego tekstu do osobnego modułu `src/gui/controllers/editor_stats_controller.py`, odchudzając `main_window.py` o **636 linii** (z zachowaniem 100% dotychczasowego zachowania i skrótów).
> - Usunięto podwójne zapisywanie ustawień i podwójne przeliczanie osi cięć po kliknięciu „Usuń” w legendzie kolorów (oraz dodano pełną synchronizację przypiętych ulubionych przycisków i ochronę zmian podczas transkrypcji na żywo).
> - Przyspieszono podgląd przekreśleń na długich nagraniach (pojedynczy przebieg po słowach zamiast podwójnego skanowania całej transkrypcji - `42,3 ms` na 40 000 słowach, brak podwójnego przeliczania układu/cięć po zakończeniu Compare/Standalone/Side-by-Side, brak wczytywania ustawień dla każdego pojedynczego słowa w serii podczas malowania myszą) oraz dodano czytelny format `G:MM:SS` w statystykach i legendzie dla materiałów powyżej 1 godziny.
> - Zabezpieczono odświeżanie legendy kolorów przed wyścigiem i błędem po zmianie skali UI lub zamknięciu okna (scalanie szybkich aktualizacji w jedno przerysowanie + odtwarzanie legendy po zmianie skali), naprawiono czyszczenie starych liczników ciszy i kolorów po wyczyszczeniu/opróżnieniu transkrypcji oraz zabezpieczono eksport do `.txt` czytelnym oknem ostrzeżenia przy braku uprawnień/błędzie zapisu i bezpieczną nazwą pliku.
> **Gdzie opisano szczegóły i testy:** `docs/CEMENTED.md` (Sekcja 18), `docs/DEV_STATE.md`, testy regresyjne i wydajnościowe w `tests/test_point10a_stats_legend_preview_export.py`.

<details>
<summary>Archiwalny prompt zrealizowanego punktu 10A (punkt zamknięty - nie uruchamiaj ponownie)</summary>

```text
Zrealizuj autonomicznie (workflow autonomous-delivery) punkt 10A planu cementowania (przekalibrowany po ASR v2, nowej osi NLE i stabilizacji S2/S3): Wydzielenie z głównego okna przeliczania statystyk, legendy kolorów, podglądu przekreśleń cięć i eksportu tekstu (bez zmiany działania dla użytkownika).

TRYB PRACY (domyślny workflow autonomous-delivery):
1. AUDYT (Główny Agent - Gemini Neon High, tylko do odczytu): Przeanalizuj dokładnie tylko ten fragment projektu:
   - metody statystyk, legendy kolorów, podglądu cięć, `_finalize_analysis_words`, `_calculate_visual_layer`, wycinania koloru i eksportu/kopiowania tekstu w src/gui/main_window.py
   - src/gui/panels/colors_panel.py oraz src/gui/panels/assembly_panel.py (z zachowaniem ukrywania opcji Resolve-only w trybie plikowym)
   - styk z nową osią NLE w src/gui/components/waveform_timeline.py (`meta_silence_overrides`, `meta_asr_version == 2`)
   - otwarte zgłoszenie GitHub #20 (`gh issue view 20`) - sprawdź, co w przeliczaniu statystyk i legendy przy każdym kliknięciu słowa nadal dokłada się do lagów na nagraniach 3-5+ godzinnych.
   Sprawdź wyłącznie bezpośrednie powiązania, wywołania i miejsca styku z wymienionymi wyżej elementami w pozostałych częściach projektu (nie czytaj niepowiązanych plików w całości, żeby nie marnować limitów).
2. WERYFIKACJA SYSTEMOWA I KRAWĘDZIOWA: Sprawdź, gdzie statystyki i legenda są wywoływane z zewnątrz (np. panel ciszy, płótno transkrypcji, wykres fali, cofanie zmian, montaż) i jak zachowują się na długich projektach.
3. AUTONOMIA I ESKALACJA: W ~95% standardowych decyzji wybierz samodzielnie najbezpieczniejsze rozwiązanie zgodne z zasadami BadWords i przejdź od razu do wdrożenia. Zatrzymaj się i zapytaj PO (przez narzędzie MCP `discord_ask_po` w otwartym tickecie na Discordzie) TYLKO w ostateczności (ryzyko utraty kompatybilności wstecznej / danych użytkownika, usuwanie działającego obejścia bez zamiennika lub skrajnie różne wizje UX).
4. WDROŻENIE + CHŁODNA WERYFIKACJA (pętla jakości, maks. 3 rundy):
   - Przekaż konkretny plan wdrożeniowy do subagenta w czystym kontekście (`invoke_subagent`, dobierz `Gemini Hydrogen (Medium)` dla prostych zmian lub `Gemini Hydrogen (High)` dla złożonych).
   - Po wdrożeniu ZAWSZE uruchom zupełnie nowego, chłodnego i sceptycznego Weryfikatora w czystym kontekście (model: Gemini Hydrogen (High) (lub Gemini Neon High, jeśli zmiany mocniej dotkną przeliczania cięć w Strefie Żółtej)) - ma szukać regresji i luk, porównywać PRZED vs PO (nie oceniać > 6/10 na pojedynczym pliku demo) i dopuścić zmianę dopiero przy ocenie >= 8.5/10 i zerze błędów P0/P1.
5. DOMKNIĘCIE, CEMENTOWANIE I RAPORT (czat + ticket na Discordzie przez `discord_notify_po`):
- napisz testy dla liczników, legendy i eksportu tekstu (tests/ + run_tests.py + kontrola GUI), zweryfikuj na żywo spójność liczników przy klikaniu i cofaniu zmian, wpisz pełną dokumentację do docs/CEMENTED.md, zaktualizuj docs/DEV_STATE.md, dopisz krótkie 3-4 wyrazowe hasło w .agents/rules/architecture.md (Sekcja 3, limit < 4 000 znaków) oraz odhacz Punkt 10A jako [x] ZAKOŃCZONO w ROADMAP_CEMENTING.md.
- Zakończ chłodnym, realistycznym raportem po polsku (co udowodniono w liczbach, czego NIE dało się przetestować, dokładna checklista manualna krok po kroku dla PO oraz - TYLKO jeśli realnie wzmocni testy - opcjonalna prośba o materiał od PO).
```

</details>

---

<a id="punkt-10b"></a>

### 10B. ✅ [ZAKOŃCZONO 2026-12-27] Odchudzenie głównego okna (część 2): paski boczne, skróty klawiszowe, obsługa zdarzeń i przyciski markerów

> **Status:** ✅ **ZAKOŃCZONO I ZACEMENTOWANO (2026-12-27)**
> **Co zostało naprawione i uporządkowane dla użytkownika:**
> - Wydzielono cały blok pasków bocznych i zapamiętywania ich układu, przełączania ekranów (Powitanie / Przetwarzanie / Edytor), przycisków markerów, wszystkich skrótów klawiszowych (w tym osi NLE i izolacji podczas pisania), obsługi zdarzeń oraz trybu „Zawsze na wierzchu” / maksymalizacji do osobnego modułu `src/gui/controllers/workspace_controller.py`, odchudzając `main_window.py` o kolejne **1 189 linii** (`7 022 -> 5 833` linii, z pełną zgodnością wsteczną).
> - Uszczelniono blokadę skrótów edytora poza ekranem Edytora: na ekranach Powitania i Przetwarzania nie uruchamiają się już przypadkowo skróty wyszukiwarki, odtwarzania, osi NLE, markerów ani Cofnij/Ponów/Eksport, a skrót Ustawień (`Escape`) najpierw zamyka otwartą wyszukiwarkę zamiast otwierać Ustawienia.
> - Naprawiono obsługę `Enter` i `Escape` podczas pisania w polach wieloliniowych scenariusza (`Enter` nie odbiera już fokusu), w wyszukiwarce transkrypcji (`Enter` / `Shift+Enter` pozwalają płynnie przeskakiwać między wynikami, `Escape` zamyka wyszukiwarkę i od razu przywraca skróty edytora nawet po kliknięciu lupki) oraz w `InlineWordEditBox` (kliknięcie krzyżyka `X` anuluje edycję bez przedwczesnego zatwierdzania).
> - Zablokowano migotanie Play/Pauza przy przytrzymaniu spacji, zachowano aktywnie wybrany marker po zamknięciu Ustawień, zablokowano wybór nieaktywnych własnych markerów (zielony/niebieski) skrótem klawiszowym, usunięto ostatnie ukryte znaki emoji z awaryjnych etykiet pasków bocznych oraz naprawiono bezpieczne odpinanie sygnału fokusu przy zamykaniu okna.
> **Gdzie opisano szczegóły i testy:** `docs/CEMENTED.md` (Sekcja 19), `docs/DEV_STATE.md`, testy regresyjne w `tests/test_point10b_workspace_sidebars_shortcuts.py`.

<details>
<summary>Archiwalny prompt zrealizowanego punktu 10B (punkt zamknięty - nie uruchamiaj ponownie)</summary>

```text
Zrealizuj autonomicznie (workflow autonomous-delivery) punkt 10B planu cementowania (przekalibrowany po nowej osi NLE i stabilizacji S2/S3): Wydzielenie z głównego okna zarządzania paskami bocznymi, przełączania ekranów, przycisków markerów i skrótów klawiszowych (w tym skrótów NLE i izolacji podczas pisania w InlineWordEditBox).

TRYB PRACY (domyślny workflow autonomous-delivery):
1. AUDYT (Główny Agent - Gemini Neon High, tylko do odczytu): Przeanalizuj dokładnie tylko ten fragment projektu:
   - metody pasków bocznych, przełączania aktywności, przycisków markerów, skrótów klawiszowych (w tym skrótów osi NLE), filtrowania zdarzeń oraz przełączania stron w src/gui/main_window.py
   - src/gui/panels/main_workspace_panel.py, src/gui/views/editor_view.py, src/gui/views/processing_view.py
   - src/gui/dialogs/overlay.py (styk z globalnym przechwytywaniem kliknięć, InlineWordEditBox i opóźnieniem dymków)
   Sprawdź wyłącznie bezpośrednie powiązania, wywołania i miejsca styku z wymienionymi wyżej elementami w pozostałych częściach projektu (nie czytaj niepowiązanych plików w całości, żeby nie marnować limitów).
2. WERYFIKACJA SYSTEMOWA I KRAWĘDZIOWA: Sprawdź spójność na Windows, Linux i macOS (skróty klawiszowe podczas pisania w InlineWordEditBox, wyszukiwarce, polu scenariusza lub Ustawieniach, brak aktywności skrótów edytora na ekranie powitalnym, zapamiętywanie układu pasków bocznych).
3. AUTONOMIA I ESKALACJA: W ~95% standardowych decyzji wybierz samodzielnie najbezpieczniejsze rozwiązanie zgodne z zasadami BadWords i przejdź od razu do wdrożenia. Zatrzymaj się i zapytaj PO (przez narzędzie MCP `discord_ask_po` w otwartym tickecie na Discordzie) TYLKO w ostateczności (ryzyko utraty kompatybilności wstecznej / danych użytkownika, usuwanie działającego obejścia bez zamiennika lub skrajnie różne wizje UX).
4. WDROŻENIE + CHŁODNA WERYFIKACJA (pętla jakości, maks. 3 rundy):
   - Przekaż konkretny plan wdrożeniowy do subagenta w czystym kontekście (`invoke_subagent`, dobierz `Gemini Hydrogen (Medium)` dla prostych zmian lub `Gemini Hydrogen (High)` dla złożonych).
   - Po wdrożeniu ZAWSZE uruchom zupełnie nowego, chłodnego i sceptycznego Weryfikatora w czystym kontekście (model: Gemini Hydrogen (High)) - ma szukać regresji i luk, porównywać PRZED vs PO (nie oceniać > 6/10 na pojedynczym pliku demo) i dopuścić zmianę dopiero przy ocenie >= 8.5/10 i zerze błędów P0/P1.
5. DOMKNIĘCIE, CEMENTOWANIE I RAPORT (czat + ticket na Discordzie przez `discord_notify_po`):
- napisz testy (tests/ + run_tests.py + kontrola GUI), przetestuj na żywo zdarzenia klawiszy i zapamiętywanie układu paneli w oknie Qt, zrób zrzuty ekranu układu edytora z paskami i sam je obejrzyj, wpisz pełną dokumentację do docs/CEMENTED.md, zaktualizuj docs/DEV_STATE.md, dopisz krótkie 3-4 wyrazowe hasło w .agents/rules/architecture.md (Sekcja 3, limit < 4 000 znaków) oraz odhacz Punkt 10B jako [x] ZAKOŃCZONO w ROADMAP_CEMENTING.md.
- Zakończ chłodnym, realistycznym raportem po polsku (co udowodniono w liczbach, czego NIE dało się przetestować, dokładna checklista manualna krok po kroku dla PO oraz - TYLKO jeśli realnie wzmocni testy - opcjonalna prośba o materiał od PO).
```

</details>

---

<a id="punkt-10c"></a>

### 10C. ✅ [ZAKOŃCZONO 2026-12-28] Odchudzenie głównego okna (część 3): zadania w tle, sprawdzanie aktualizacji, komunikaty statusu i zamykanie

> **Status:** ✅ **ZAKOŃCZONO I ZACEMENTOWANO (2026-12-28)** -> `docs/CEMENTED.md` Sekcja 23
> **Co zostało naprawione i uporządkowane dla użytkownika:**
> - Wydzielono całą obsługę zadań w tle (ASR v2, Szybka Cisza, proxy dla plików i DaVinci Resolve, import `.bws`, przeliczanie ciszy), górną wyspę statusu, sekwencyjne sprawdzenia po starcie oraz bezpieczne zamykanie aplikacji (`closeEvent`) do osobnego modułu `src/gui/controllers/background_lifecycle_controller.py`, odchudzając `main_window.py` z **5 498** do **2 867 linii** (`-2 631` linii).
> - Wyeliminowano krytyczny błąd zamykania wątków (`SIGABRT` / `0xC0000409`) przy kończeniu pracy `AnalysisWorker`/`ProjectImportWorker` (bezpieczne przetrzymywanie kończącego się wątku do pełnego zakończenia `finished`), naprawiono brakujący `import time` przy imporcie `.bws` z przepisem audio, blokadę startu proxy Resolve podczas aktywnej analizy (`_analysis_worker`), wyścig odblokowywania przycisku **Montuj** przez starszy wycofywany render proxy, podwójne kliknięcia/anulowanie przed startem Analizy i Szybkiej Ciszy oraz tłumienie przestarzałych wyników przy szybkim przeciąganiu suwaków ciszy.
> - Uporządkowano górną wyspę statusu (`TopStatusIsland`): znika błąd niewidocznego zielonego komunikatu zakończenia i błędu (np. w Szybkiej Ciszy i na krótkich klipach), skalowana ikona wykrzyknika `!` dla `75%-200%`, czyste zamykanie timerów/animacji przy zmianie skali i wyjściu z programu.
> - Zastąpiono nakładające się okienka startowe ściśle sekwencyjną i odporną na wyjątki kolejką (Telemetria/migracja -> Odzyskiwanie po awarii -> Aktualizacje, z odroczeniem okienka aktualizacji podczas ładowania) oraz uszczelniono `AutoSaveManager.stop()` i kolejność zamykania wszystkich wątków/procesów potomnych (najpierw anulowanie analizy i proxy, potem zatrzymanie procesów i mostka Resolve, zatrzymanie pobierania audio i fali, rozłączenie sygnałów, bezpieczne odpięcie `QMediaPlayer` przed kasowaniem proxy na Windowsie i zapis `.clean_exit`).
> **Gdzie opisano szczegóły i testy:** `docs/CEMENTED.md` (Sekcja 23), `docs/DEV_STATE.md`, testy w `tests/test_point10c_background_lifecycle_and_shutdown.py` (`16/16 PASS` w `2,45 s`) oraz 10 powiązanych modułów (`107/107 PASS` w `22,68 s`), chłodna weryfikacja `Gemini Neon (High)` (`9.4/10 PASS`, Runda 2).

<details>
<summary>Archiwalny prompt zrealizowanego punktu 10C (punkt zamknięty - nie uruchamiaj ponownie)</summary>

```text
Zrealizuj autonomicznie (workflow autonomous-delivery) punkt 10C planu cementowania (przekalibrowany po ASR v2 i stabilizacji S1A/S3/S5): Wydzielenie z głównego okna obsługi zadań w tle (ASR v2, Szybka Cisza, non-blocking proxy Resolve, wczytywanie .bws), górnych komunikatów statusu, uruchamiania sprawdzeń po starcie oraz bezpiecznego zamykania aplikacji.

TRYB PRACY (domyślny workflow autonomous-delivery):
1. AUDYT (Główny Agent - Gemini Neon High, tylko do odczytu): Przeanalizuj dokładnie tylko ten fragment projektu:
   - metody uruchamiania, anulowania i zakończenia analizy, Szybkiej Ciszy, proxy w tle, wczytywania projektu w tle, komunikatów statusu, sprawdzania aktualizacji/telemetrii oraz zamykania (`closeEvent`) w src/gui/main_window.py
   - src/handlers/analysis_worker.py
   - src/gui/components/top_status_island.py
   Sprawdź wyłącznie bezpośrednie powiązania, wywołania i miejsca styku z wymienionymi wyżej elementami w pozostałych częściach projektu (nie czytaj niepowiązanych plików w całości, żeby nie marnować limitów).
2. WERYFIKACJA SYSTEMOWA I KRAWĘDZIOWA: Sprawdź spójność między Windows, Linux i macOS (zamykanie okna podczas trwającej transkrypcji `whisper-server`/ONNX lub budowania podglądu wideo 360p, zdejmowanie blokady edytora po błędzie, kolejność okienek po starcie).
3. AUTONOMIA I ESKALACJA: W ~95% standardowych decyzji wybierz samodzielnie najbezpieczniejsze rozwiązanie zgodne z zasadami BadWords i przejdź od razu do wdrożenia. Zatrzymaj się i zapytaj PO (przez narzędzie MCP `discord_ask_po` w otwartym tickecie na Discordzie) TYLKO w ostateczności (ryzyko utraty kompatybilności wstecznej / danych użytkownika, usuwanie działającego obejścia bez zamiennika lub skrajnie różne wizje UX).
4. WDROŻENIE + CHŁODNA WERYFIKACJA (pętla jakości, maks. 3 rundy):
   - Przekaż konkretny plan wdrożeniowy do subagenta w czystym kontekście (`invoke_subagent`, dobierz `Gemini Hydrogen (Medium)` dla prostych zmian lub `Gemini Hydrogen (High)` dla złożonych).
   - Po wdrożeniu ZAWSZE uruchom zupełnie nowego, chłodnego i sceptycznego Weryfikatora w czystym kontekście (model: Gemini Neon (High) (zarządzanie wątkami, procesami w tle i bezpieczne zamykanie)) - ma szukać regresji i luk, porównywać PRZED vs PO (nie oceniać > 6/10 na pojedynczym pliku demo) i dopuścić zmianę dopiero przy ocenie >= 8.5/10 i zerze błędów P0/P1.
5. DOMKNIĘCIE, CEMENTOWANIE I RAPORT (czat + ticket na Discordzie przez `discord_notify_po`):
- napisz testy (tests/ + run_tests.py + kontrola GUI), przetestuj na żywo cykl startu/anulowania/zamykania wątków w tle oraz wygeneruj i obejrzyj zrzuty ekranu górnej wyspy statusu, wpisz pełną dokumentację do docs/CEMENTED.md, zaktualizuj docs/DEV_STATE.md, dopisz krótkie 3-4 wyrazowe hasło w .agents/rules/architecture.md (Sekcja 3, limit < 4 000 znaków) oraz odhacz Punkt 10C jako [x] ZAKOŃCZONO w ROADMAP_CEMENTING.md.
- Zakończ chłodnym, realistycznym raportem po polsku (co udowodniono w liczbach, czego NIE dało się przetestować, dokładna checklista manualna krok po kroku dla PO oraz - TYLKO jeśli realnie wzmocni testy - opcjonalna prośba o materiał od PO).
```

</details>

---

<a id="punkt-11"></a>

### 11. ✅ [ZAKOŃCZONO 2026-12-27] Ekran powitalny: przełączanie źródła, kolejka plików lokalnych, wybór ścieżek i Szybka Cisza

> **Status:** ✅ **ZAKOŃCZONO I ZACEMENTOWANO (2026-12-27)**
> **Co zostało naprawione i uporządkowane dla użytkownika:**
> - Wydzielono całą obsługę ekranu powitalnego, łączenia z DaVinci Resolve, odświeżania osi i ścieżek, trybu „Dokładniejsza transkrypcja” oraz Szybkiej Ciszy do osobnego kontrolera `src/gui/controllers/welcome_controller.py`, odchudzając `main_window.py` o kolejne **505 linii** (`5 833 -> 5 328` linii, bez przywracania selektora modelu AI na ekranie powitalnym).
> - Naprawiono obcinanie zielonego przycisku **„Wykryj” / „Run Detection”** w Szybkiej Ciszy w trybie samodzielnym z DaVinci Resolve (dynamiczna wysokość kontenera w `75%-200%` skali) oraz zachowanie całej kolejki wielu plików i wybranych ścieżek audio (np. OBS `A1`/`A2`/`Mix`) po zmianie języka lub skalowania UI w Ustawieniach.
> - Zlikwidowano podwójne skanowanie `ffprobe` między kartami Transkryptu i Szybkiej Ciszy (współdzielona pamięć podręczna w `FileDropZone`), wyeliminowano fałszywy czerwony błąd przy upuszczeniu duplikatu pliku oraz odpięto wątek skanowania plików od rodzica Qt, dzięki czemu wolny dysk/nośnik nie wywołuje już awarii przy zamykaniu lub zmianie skali.
> - Uwolniono główny wątek GUI od blokujących zapytań Resolve w szufladzie wyboru ścieżek (`TrackOptionsDrawer`) i po odświeżeniu osi czasu, naprawiono wyścig przy szybkim przełączaniu osi czasu `TL1 -> TL2`, automatyczne dopasowanie wysokości szuflady po dograniu większej liczby ścieżek, chowanie szuflady przy przejściu w tryb Plik oraz wyświetlanie podpowiedzi `tt_linking_requires_xml` na przyciemnionych opcjach łączenia klipów w trybie DRT Studio (z pełnym zachowaniem odblokowania XML na Resolve Free 21.1+).
> - Uporządkowano Szybką Ciszę: bezpieczne ograniczanie wartości progu/marginesu/minimalnej długości, zapisywanie marginesu (`ui_spin_pad`) oraz synchronizacja kontrolek panelu Ciszy po wejściu do Edytora (bez zbędnych sygnałów), a także usunięto ostatnią ikonę tekstową koła zębatego na przycisku Ustawień.
> **Gdzie opisano szczegóły i testy:** `docs/CEMENTED.md` (Sekcja 20), `docs/DEV_STATE.md`, testy regresyjne w `tests/test_point11_welcome_dropzone_drawer_fast_silence.py`.

<details>
<summary>Archiwalny prompt zrealizowanego punktu 11 (punkt zamknięty - nie uruchamiaj ponownie)</summary>

```text
Zrealizuj autonomicznie (workflow autonomous-delivery) punkt 11 planu cementowania (przekalibrowany po usunięciu selektora modelu z Welcome i stabilizacji S3/S5): Ekran powitalny, wybór źródła (Plik lokalny vs Resolve), strefa upuszczania wielu plików, szuflada wyboru ścieżek oraz funkcja Szybka Cisza.

TRYB PRACY (domyślny workflow autonomous-delivery):
1. AUDYT (Główny Agent - Gemini Neon High, tylko do odczytu): Przeanalizuj dokładnie te pliki:
   - src/gui/views/welcome_view.py (bez przywracania selektora modelu AI - niezmiennik Sekcji 12)
   - src/gui/widgets/file_drop_zone.py
   - src/gui/components/track_options_drawer.py
   - obsługa ekranu powitalnego, wyboru osi/ścieżek i Szybkiej Ciszy w src/gui/main_window.py i src/engine/audio_engine.py
   Sprawdź wyłącznie bezpośrednie powiązania, wywołania i miejsca styku z wymienionymi wyżej plikami w pozostałych częściach projektu (nie czytaj niepowiązanych plików w całości, żeby nie marnować limitów).
2. WERYFIKACJA SYSTEMOWA I KRAWĘDZIOWA: Sprawdź spójność między Windows, Linux i macOS (przeciąganie plików, aktualne zasady DaVinci Resolve 21.1+ - wersja Free wyłącznie przez mostek Lua, zachowanie bez zainstalowanego Resolve, ścisła izolacja trybu plikowego, płynność animacji zwijania i rozwijania przy skali 75%-200%).
3. AUTONOMIA I ESKALACJA: W ~95% standardowych decyzji wybierz samodzielnie najbezpieczniejsze rozwiązanie zgodne z zasadami BadWords i przejdź od razu do wdrożenia. Zatrzymaj się i zapytaj PO (przez narzędzie MCP `discord_ask_po` w otwartym tickecie na Discordzie) TYLKO w ostateczności (ryzyko utraty kompatybilności wstecznej / danych użytkownika, usuwanie działającego obejścia bez zamiennika lub skrajnie różne wizje UX).
4. WDROŻENIE + CHŁODNA WERYFIKACJA (pętla jakości, maks. 3 rundy):
   - Przekaż konkretny plan wdrożeniowy do subagenta w czystym kontekście (`invoke_subagent`, dobierz `Gemini Hydrogen (Medium)` dla prostych zmian lub `Gemini Hydrogen (High)` dla złożonych).
   - Po wdrożeniu ZAWSZE uruchom zupełnie nowego, chłodnego i sceptycznego Weryfikatora w czystym kontekście (model: Gemini Hydrogen (High)) - ma szukać regresji i luk, porównywać PRZED vs PO (nie oceniać > 6/10 na pojedynczym pliku demo) i dopuścić zmianę dopiero przy ocenie >= 8.5/10 i zerze błędów P0/P1.
5. DOMKNIĘCIE, CEMENTOWANIE I RAPORT (czat + ticket na Discordzie przez `discord_notify_po`):
- napisz testy (tests/ + run_tests.py), przetestuj na żywo przełączanie trybów i animację szuflady w oknie Qt, wygeneruj zrzuty ekranu obu trybów ekranu powitalnego i szuflady ścieżek i sam je obejrzyj, wpisz pełną dokumentację do docs/CEMENTED.md, zaktualizuj docs/DEV_STATE.md, dopisz krótkie 3-4 wyrazowe hasło w .agents/rules/architecture.md (Sekcja 3, limit < 4 000 znaków) oraz odhacz Punkt 11 jako [x] ZAKOŃCZONO w ROADMAP_CEMENTING.md.
- Zakończ chłodnym, realistycznym raportem po polsku (co udowodniono w liczbach, czego NIE dało się przetestować, dokładna checklista manualna krok po kroku dla PO oraz - TYLKO jeśli realnie wzmocni testy - opcjonalna prośba o materiał od PO).
```

</details>

---

<a id="punkt-12a"></a>

### 12A. ✅ ZAKOŃCZONO - Płótno transkrypcji: zaznaczanie, przekreślenia, wyszukiwarka, edycja inline/podział słów i Cofnij/Ponów

- **Status:** ✅ ZAKOŃCZONO (`2026-12-28` -> `docs/CEMENTED.md` Sekcja 21). Monolit `src/gui/components/transcription_canvas.py` (2 669 linii -> 101 linii) rozbito na 6-plikowy podpakiet `src/gui/components/canvas/` (`helpers`, `layout`, `painter`, `inline_edit`, `interaction`, `__init__`), naprawiono synchronizację przekreśleń/statystyk przy Cofnij/Ponów, ciągłe przekreślenia LTR+RTL bez przechodzenia przez krótkie zachowane słowa (`a`/`I`/`w`/`و`), natychmiastowy fokus wyszukiwarki `Ctrl+F` (bez gubienia znaków przez 300ms i bez zbędnego `QGraphicsOpacityEffect`), brak śmieci pikseli na pustym płótnie, skalowanie marginesów streamingu i dolne przycinanie `InlineWordEditBox` (75%-200%), bezpieczne zaznaczanie tekstu nad ciszą i zablokowane kolory w `MarkerDialog`; zweryfikowano 15 szybkimi testami (`test_point12a_transcript_canvas_search_undo.py`, 2.00s), pełnym pakietem (60/61 OK), 5 zrzutami PNG oraz chłodnym Weryfikatorem QA (`9.4/10 PASS`, 2 rundy).
- **Co obejmuje:** Główny edytor tekstowy transkrypcji: układ ciągły i segmentowy, rysowanie ciągłego przekreślenia na wycinanych słowach, obsługa LPM/PPM (zaznaczanie, menu kontekstowe, dwuklik edycji inline, podział/usuwanie słów), pływająca wyszukiwarka słów w tekście, własne markery oraz historia Cofnij / Ponów.
- **Dlaczego to ważne:** To tutaj użytkownik spędza 90% czasu - każdy drobny błąd przewijania, fokusu lub Undo psuje płynność montażu.
- **Porządki „pod spodem” pod przyszłe funkcje:** **Tak.** Rozdzielenie liczenia pozycji słów, rysowania, obsługi kliknięć i edycji inline w osobnym podpakiecie ułatwi np. etykiety mówców.

**Prompt do wklejenia:**
```text
Zrealizuj autonomicznie (workflow autonomous-delivery) punkt 12A planu cementowania (przekalibrowany po wejściu edycji słów inline i stabilizacji S3): Płótno transkrypcji, tryby zaznaczania myszą, menu PPM < 5px, edycja inline / podział / usuwanie słów, przekreślenia cięć, wyszukiwarka w tekście, własne markery oraz Cofnij/Ponów.

TRYB PRACY (domyślny workflow autonomous-delivery):
1. AUDYT (Główny Agent - Gemini Neon High, tylko do odczytu): Przeanalizuj dokładnie te pliki:
   - src/gui/components/transcription_canvas.py
   - src/gui/components/search_overlay.py (zachowaj zacementowany 300ms debouncing z Sekcji 11)
   - src/handlers/undo_manager.py
   - src/gui/dialogs/marker_dialog.py
   - src/gui/dialogs/overlay.py (globalny filtr kliknięć, InlineWordEditBox i opóźnienie dymków)
   - połączenie edytora z legendą i skrótami w src/gui/main_window.py
   Sprawdź wyłącznie bezpośrednie powiązania, wywołania i miejsca styku z wymienionymi wyżej plikami w pozostałych częściach projektu (nie czytaj niepowiązanych plików w całości, żeby nie marnować limitów).
2. WERYFIKACJA SYSTEMOWA I KRAWĘDZIOWA: Sprawdź spójność na Windows, Linux i macOS (różnice Ctrl vs Cmd, szybkie przewijanie, klikanie podczas strumieniowania na żywo, skalowanie 75%-200% w InlineWordEditBox, spójność Undo po każdej operacji).
3. AUTONOMIA I ESKALACJA: W ~95% standardowych decyzji wybierz samodzielnie najbezpieczniejsze rozwiązanie zgodne z zasadami BadWords i przejdź od razu do wdrożenia. Zatrzymaj się i zapytaj PO (przez narzędzie MCP `discord_ask_po` w otwartym tickecie na Discordzie) TYLKO w ostateczności (ryzyko utraty kompatybilności wstecznej / danych użytkownika, usuwanie działającego obejścia bez zamiennika lub skrajnie różne wizje UX).
4. WDROŻENIE + CHŁODNA WERYFIKACJA (pętla jakości, maks. 3 rundy):
   - Przekaż konkretny plan wdrożeniowy do subagenta w czystym kontekście (`invoke_subagent`, dobierz `Gemini Hydrogen (Medium)` dla prostych zmian lub `Gemini Hydrogen (High)` dla złożonych).
   - Po wdrożeniu ZAWSZE uruchom zupełnie nowego, chłodnego i sceptycznego Weryfikatora w czystym kontekście (model: Gemini Hydrogen (High)) - ma szukać regresji i luk, porównywać PRZED vs PO (nie oceniać > 6/10 na pojedynczym pliku demo) i dopuścić zmianę dopiero przy ocenie >= 8.5/10 i zerze błędów P0/P1.
5. DOMKNIĘCIE, CEMENTOWANIE I RAPORT (czat + ticket na Discordzie przez `discord_notify_po`):
- napisz testy regresyjne (tests/ + run_tests.py), przetestuj na żywo operacje zaznaczania, edycji inline, szukania i Cofnij/Ponów w uruchomionym płótnie Qt, wygeneruj zrzuty ekranu edytora (w tym ramki, przekreśleń, edycji inline, wyszukiwarki i markerów) i sam je obejrzyj, wpisz pełną dokumentację do docs/CEMENTED.md, zaktualizuj docs/DEV_STATE.md, dopisz krótkie 3-4 wyrazowe hasło w .agents/rules/architecture.md (Sekcja 3, limit < 4 000 znaków) oraz odhacz Punkt 12A jako [x] ZAKOŃCZONO w ROADMAP_CEMENTING.md.
- Zakończ chłodnym, realistycznym raportem po polsku (co udowodniono w liczbach, czego NIE dało się przetestować, dokładna checklista manualna krok po kroku dla PO oraz - TYLKO jeśli realnie wzmocni testy - opcjonalna prośba o materiał od PO).
```

---

<a id="punkt-12b"></a>

### 12B. ✅ [ZAKOŃCZONO 2026-12-29] Wydajność edycji i przeliczania cięć na wielogodzinnych nagraniach (zgłoszenie GitHub `#20`)

> **Status:** ✅ **ZAKOŃCZONO I ZACEMENTOWANO (2026-12-29)**
> **Co zostało naprawione dla użytkownika:**
> - Wyeliminowano kwadratowe wąskie gardło w przeliczaniu cięć osi czasu i ciszy (`src/engine/audio_engine.py`): na 5-godzinnym nagraniu (`45 000` słów, `4 499` pauz ciszy) samo przeliczenie cięć spadło na RPi 5 z **`7 711,3 ms` do `136,5 ms` (56,5x szybciej)** przy zachowaniu 100% zgodności co do klatki (41/41 przypadków testowych i prawdziwy projekt `demo.bws` identyczne bit po bicie).
> - Dodano przestrzenne indeksowanie wierszy (Y-buckety) oraz błyskawiczne mapy identyfikatorów słów na płótnie transkrypcji (`src/gui/components/canvas/`): odrysowanie ekranu przy 45 000 słów spadło z **`512,2 ms` do `9,15 ms` (56x szybciej)**, trafianie myszą w słowo z **`52,58 ms` do `0,171 ms` (307x szybciej)**, malowanie pędzlem 10 słów z **`610,6 ms` do `0,61 ms` (1 001x szybciej)**, a pełne kliknięcie słowa na czerwono z odświeżeniem osi fali z **`8 204,5 ms` do `300,2 ms` (27,3x szybciej)**.
> - Zoptymalizowano rysowanie gęstej osi fali (wyszukiwanie binarne widocznego fragmentu + łączenie podpikselowych bloków przy oddaleniu bez psucia kreskowania przy zbliżeniu: **`408,0 ms` -> `25,5 ms`**, **16x szybciej**), przyśpieszono mapowanie czasu końcowego i omijanie cięć w odtwarzaczu (`O(log C)` + podświetlanie karaoke w `O(1)` bez skanowania 45 000 słów), przyśpieszono Cofnij/Ponów i usunięto podwójne kopiowanie rozdziałów w autozapisie (płytka kopia na wątku GUI + czyszczenie kluczy UI w tle + debounce 3s z limitem 15s).
> **Gdzie opisano szczegóły i testy:** `docs/CEMENTED.md` (Sekcja 24), `docs/DEV_STATE.md`, testy wydajnościowe i ekwiwalencji w `tests/test_point12b_multi_hour_performance.py` (`6/6` w `3,37s`), 4 zweryfikowane zrzuty PNG (`p12b_*.png`) oraz niezależna weryfikacja QA (`Gemini Neon High`: `9.2/10 PASS`).

<details>
<summary>Archiwalny prompt zrealizowanego punktu 12B (punkt zamknięty - nie uruchamiaj ponownie)</summary>

```text
Zrealizuj autonomicznie (workflow autonomous-delivery) punkt 12B planu cementowania (przekalibrowany po stabilizacji S2 i wydzieleniu 10A): Wydajność zaznaczania i malowania słów oraz przeliczania podglądu cięć przy wielogodzinnych nagraniach (otwarte zgłoszenie GitHub #20).

TRYB PRACY (domyślny workflow autonomous-delivery):
1. AUDYT (Główny Agent - Gemini Neon High, tylko do odczytu): Najpierw przeczytaj dokładnie zgłoszenie GitHub #20 (`gh issue view 20`), a potem prześledź cały łańcuch zdarzeń od kliknięcia / pomalowania słowa na czerwono aż po koniec odświeżenia ekranu w tych plikach:
   - src/gui/components/transcription_canvas.py (przeliczanie układu i odświeżanie po zmianie koloru słowa)
   - wywołania odświeżania podglądu cięć, statystyk i legendy kolorów w src/gui/main_window.py (lub wydzielonym module z Punktu 10A)
   - src/engine/audio_engine.py (przeliczanie cięć osi czasu wywoływane w trakcie edycji)
   - src/gui/components/waveform_timeline.py oraz src/gui/components/audio_preview.py (uwzględniając optymalizacje z S2)
   - src/handlers/autosave_manager.py (czy przy każdym słowie nie kopiuje się w pamięci dziesiątek tysięcy słów)
   Sprawdź wyłącznie bezpośrednie powiązania, wywołania i miejsca styku w tym łańcuchu reakcji (nie czytaj niepowiązanych plików w całości, żeby nie marnować limitów).
2. WERYFIKACJA SYSTEMOWA I KRAWĘDZIOWA: Zmierz realnie (na żywo w pamięci / oknie Qt na wygenerowanym 5-godzinnym projekcie z ~45 000 słów) czas reakcji dla 1 godziny vs 5 godzin na pojedyncze zaznaczenie i szybkie malowanie myszą.
3. AUTONOMIA I ESKALACJA: W ~95% standardowych decyzji wybierz samodzielnie najbezpieczniejsze rozwiązanie zgodne z zasadami BadWords i przejdź od razu do wdrożenia. Zatrzymaj się i zapytaj PO (przez narzędzie MCP `discord_ask_po` w otwartym tickecie na Discordzie) TYLKO w ostateczności (ryzyko utraty kompatybilności wstecznej / danych użytkownika, usuwanie działającego obejścia bez zamiennika lub skrajnie różne wizje UX).
4. WDROŻENIE + CHŁODNA WERYFIKACJA (pętla jakości, maks. 3 rundy):
   - Przekaż konkretny plan wdrożeniowy do subagenta w czystym kontekście (`invoke_subagent`, dobierz `Gemini Hydrogen (Medium)` dla prostych zmian lub `Gemini Hydrogen (High)` dla złożonych).
   - Po wdrożeniu ZAWSZE uruchom zupełnie nowego, chłodnego i sceptycznego Weryfikatora w czystym kontekście (model: Gemini Neon (High) (krytyczna wydajność na wielogodzinnych nagraniach i przeliczanie cięć w Strefie Żółtej)) - ma szukać regresji i luk, porównywać PRZED vs PO (nie oceniać > 6/10 na pojedynczym pliku demo) i dopuścić zmianę dopiero przy ocenie >= 8.5/10 i zerze błędów P0/P1.
5. DOMKNIĘCIE, CEMENTOWANIE I RAPORT (czat + ticket na Discordzie przez `discord_notify_po`):
- napisz i uruchom realny test wydajnościowy na żywo na zestawie słów odpowiadającym 5 godzinom mowy (zmierz dokładny czas przed i po) oraz uruchom run_tests.py,
- wygeneruj zrzuty ekranu i obejrzyj je samodzielnie, aby potwierdzić, że przekreślenia, legenda i wykres fali odświeżają się bezbłędnie,
- zamknij zgłoszenie #20 na GitHubie przez `gh issue close 20` z krótkim podaniem przyczyny i naprawy,
- wpisz pełną dokumentację do docs/CEMENTED.md, zaktualizuj docs/DEV_STATE.md, dopisz krótkie 3-4 wyrazowe hasło w .agents/rules/architecture.md (Sekcja 3, limit < 4 000 znaków) oraz odhacz Punkt 12B jako [x] ZAKOŃCZONO w ROADMAP_CEMENTING.md.
- Zakończ chłodnym, realistycznym raportem po polsku (co udowodniono w liczbach, czego NIE dało się przetestować, dokładna checklista manualna krok po kroku dla PO oraz - TYLKO jeśli realnie wzmocni testy - opcjonalna prośba o materiał od PO).
```

</details>

---

<a id="punkt-13"></a>

### 13. ✅ [ZAKOŃCZONO 2026-12-29] Dolny odtwarzacz audio/wideo (`QVideoSink`, seekbar czasu końcowego, hotplug audio), omijanie cięć i głośność

> **Status:** ✅ **ZAKOŃCZONO I ZACEMENTOWANO (2026-12-29)**
> **Co zostało naprawione dla użytkownika:**
> - Wydzielono czystą warstwę matematyki czasu i karaoke (`src/gui/components/player/timeline_clock.py`), sterowania głośnością/podbiciem `101-150%`/Linuksowym `pactl` (`audio_routing.py`) oraz kontrolek doku (`dock_controls.py`), odchudzając `audio_preview.py` z `3 744` do `2 880` linii przy 100% wstecznej zgodności.
> - Naprawiono wyciszanie przy szybkim omijaniu cięć (`Skip Cuts`) i przełączaniu słuchawek/głośników w locie: podłączenie nowego urządzenia podczas skoku nie zostawia już użytkownika trwale wyciszonego, ręczne wyciszenie jest respektowane, a podbicie `101-150%` pozostaje aktywne po hotplugu i pauzie/wznawianiu.
> - Poprawiono płynność przewijania i stabilizacji odtwarzania przy `1.5x`, `2.0x` i `3.0x`, ujednolicono limit głośności `150%` i prędkość po przebudowie skali okna, zabezpieczono bezpieczne odzyskiwanie brakującego audio w trybie Plików (bez podmieniania rozjechanego surowego nagrania w trybie DaVinci Resolve gdy program jest wyłączony) oraz naprawiono zaokrąglanie klatkaży ułamkowych (`23.976`, `29.97`, `59.94`) przy natywnym skoku głowicy w DaVinci Resolve.
> **Gdzie opisano szczegóły i testy:** `docs/CEMENTED.md` (Sekcja 25), `docs/DEV_STATE.md`, testy w `tests/test_point13_media_player_and_playback.py` (`10/10`), pełny pakiet (`67/68` modułów, `609/610` testów), 4 zweryfikowane zrzuty PNG (`p13_*.png`) oraz niezależna weryfikacja QA (`Gemini Neon High`: R1 `8.0/10 REJECT` -> R2 **`9/10 PASS`**).

<details>
<summary>Archiwalny prompt zrealizowanego punktu 13 (punkt zamknięty - nie uruchamiaj ponownie)</summary>

- **Status po 4.2.0:** `[WYMAGA ADAPTACJI]` - Odtwarzacz przeszedł pełną przebudowę: styl Spotify z czasem końcowym na seekbarze, czysto-Qt `QVideoSink` + `QPainter` (zamiast natywnego `QVideoWidget`), hotplug `QMediaDevices` i wybór urządzenia wyjściowego, auto-ukrywanie podglądu na audio-only, karaoke 1:1 z `0.0s` ASR v2 i ręcznymi granicami, oraz nowy symetryczny układ doku i miękkie `Keep centered` z Sesji `S2`.
- **Co obejmuje:** Dolny dok odtwarzania: transport Play/Stop/Przewijanie, seekbar czasu końcowego i timecode SMPTE, szybkość odtwarzania, zwijanie/rozszerzanie doku, omijanie cięć w locie (`Skip Cuts`), hotplug urządzeń audio, regulacja głośności oraz dogrywanie brakującego audio z Resolve.
- **Dlaczego to ważne:** Odtwarzacz łączy w sobie multimedia, podgląd wideo, synchronizację z transkryptem i osią NLE - wydzielenie logiki omijania cięć i synchronizacji ze słowami zabezpieczy go przed rozsynchronizowaniem.
- **Porządki „pod spodem” pod przyszłe funkcje:** **Tak.** Warto wydzielić logikę mapowania czasu (surowy <-> końcowy / omijanie cięć) i synchronizację karaoke do osobnego, łatwo testowalnego komponentu.

**Prompt do wklejenia:**
```text
Zrealizuj autonomicznie (workflow autonomous-delivery) punkt 13 planu cementowania (przekalibrowany po przebudowie doku 4.2.0 i stabilizacji S2): Dolny odtwarzacz audio/wideo (QVideoSink, seekbar czasu końcowego, hotplug QMediaDevices, miękkie Keep centered), automatyczne omijanie cięć na żywo, głośność między systemami oraz dogrywanie brakującego audio.

TRYB PRACY (domyślny workflow autonomous-delivery):
1. AUDYT (Główny Agent - Gemini Neon High, tylko do odczytu): Przeanalizuj dokładnie te pliki:
   - src/gui/components/audio_preview.py
   - src/gui/components/video_preview.py (pure-Qt QVideoSink + QPainter)
   - src/gui/widgets/sliders.py
   - przygotowanie pliku audio do podglądu w src/engine/audio_extraction.py
   - powiązania odtwarzacza z edytorem i oknem głównym w src/gui/main_window.py
   - docs/CEMENTED.md (Sekcja 12) i raport/raport.md.
   Sprawdź wyłącznie bezpośrednie powiązania, wywołania i miejsca styku z wymienionymi wyżej plikami w pozostałych częściach projektu (nie czytaj niepowiązanych plików w całości, żeby nie marnować limitów).
2. WERYFIKACJA SYSTEMOWA I KRAWĘDZIOWA: Sprawdź spójność między Windows, Linux i macOS (hotplug słuchawek/głośników, regulacja głośności na Linuksie, płynność przeskoku nad wieloma krótkimi wycięciami bez trzasków, synchronizacja czasu końcowego i karaoke przy 1.5x/2x, skok głowicy na osi DaVinci Resolve przez mostek Lua Free 21.1+ vs Studio, zachowanie symetrii doku w 75%-200%).
3. AUTONOMIA I ESKALACJA: W ~95% standardowych decyzji wybierz samodzielnie najbezpieczniejsze rozwiązanie zgodne z zasadami BadWords i przejdź od razu do wdrożenia. Zatrzymaj się i zapytaj PO (przez narzędzie MCP `discord_ask_po` w otwartym tickecie na Discordzie) TYLKO w ostateczności (ryzyko utraty kompatybilności wstecznej / danych użytkownika, usuwanie działającego obejścia bez zamiennika lub skrajnie różne wizje UX).
4. WDROŻENIE + CHŁODNA WERYFIKACJA (pętla jakości, maks. 3 rundy):
   - Przekaż konkretny plan wdrożeniowy do subagenta w czystym kontekście (`invoke_subagent`, dobierz `Gemini Hydrogen (Medium)` dla prostych zmian lub `Gemini Hydrogen (High)` dla złożonych).
   - Po wdrożeniu ZAWSZE uruchom zupełnie nowego, chłodnego i sceptycznego Weryfikatora w czystym kontekście (model: Gemini Neon (High) (synchronizacja audio/wideo, omijanie cięć i hotplug między systemami)) - ma szukać regresji i luk, porównywać PRZED vs PO (nie oceniać > 6/10 na pojedynczym pliku demo) i dopuścić zmianę dopiero przy ocenie >= 8.5/10 i zerze błędów P0/P1.
5. DOMKNIĘCIE, CEMENTOWANIE I RAPORT (czat + ticket na Discordzie przez `discord_notify_po`):
- napisz testy dla przedziałów pomijania i czasu (tests/ + run_tests.py), przetestuj na żywo sterowanie dolnym odtwarzaczem i logikę omijania cięć, wygeneruj i obejrzyj zrzuty ekranu odtwarzacza (zwinięty/rozwinięty/podgląd wideo), wpisz pełną dokumentację do docs/CEMENTED.md, zaktualizuj docs/DEV_STATE.md, dopisz krótkie 3-4 wyrazowe hasło w .agents/rules/architecture.md (Sekcja 3, limit < 4 000 znaków) oraz odhacz Punkt 13 jako [x] ZAKOŃCZONO w ROADMAP_CEMENTING.md.
- Zakończ chłodnym, realistycznym raportem po polsku (co udowodniono w liczbach, czego NIE dało się przetestować, dokładna checklista manualna krok po kroku dla PO oraz - TYLKO jeśli realnie wzmocni testy - opcjonalna prośba o materiał od PO).
```

</details>

---

<a id="punkt-14"></a>

### 14. ✅ [ZAKOŃCZONO 2026-12-29] Oś NLE wykresu fali, podgląd wideo 360p (proxy) oraz suwaki ciszy na żywo

> **Status:** ✅ **ZAKOŃCZONO I ZACEMENTOWANO (2026-12-29)**
> **Co zostało naprawione dla użytkownika:**
> - Rozbito 4 219-liniowy monolit `waveform_timeline.py` na czysty podpakiet `src/gui/components/waveform/` (`geometry`, `widget`, `painter`, `boundaries`, `interaction`) przy 100% wstecznej zgodności, dodano bezpieczne zamykanie wątków fali także przy czyszczeniu osi (`clear()`), pełne zerowanie buforów po zamknięciu projektu oraz filtr drgnięć myszy `< 1 px`, dzięki któremu przypadkowe kliknięcie w granicę słowa lub ciszy nie przesuwa już cicho znaczników bez historii Cofnij.
> - Przebudowano generowanie wykresu fali (`src/engine/waveform.py`) na strumieniowe czytanie małymi blokami (stałe, niskie zużycie RAM nawet przy wielogodzinnych nagraniach zamiast wczytywania całego WAV do pamięci naraz, natychmiastowe przerywanie przy zmianie pliku i samonaprawa uszkodzonych plików `.npz` przy 100% zgodności wartości z oryginałem).
> - Scentralizowano wybór rozdzielczości i kodeków proxy w jednym miejscu (`src/engine/proxy_presets.py`, przy zachowaniu 100% niezależności czysto-stdlib mostka Pythona dla Resolve), dodano obowiązkowe `-pix_fmt yuv420p` (koniec z czarnym podglądem na plikach 10-bit/HDR), automatyczny powrót ze sprzętowego enkodera na CPU `libx264` przy błędzie, natychmiastowe zabijanie FFmpeg przy kliknięciu Anuluj w połowie klipu (9,6x szybciej, bez ryzyka zakleszczenia) oraz obsługę docelowej rozdzielczości i anulowania podczas łączenia audio z proxy Resolve.
> - Wyeliminowano zapisywanie `settings.json` na dysk przy każdym pikselu przesuwania suwaków w panelu Ciszy (płynne przeliczanie na żywo z pamięci bez zacięć dysku, bezpieczne utrwalanie przy puszczeniu suwaka, przebudowie skali okna i zamknięciu aplikacji, zachowanie jednolitego wygaszenia `#030`) oraz zabezpieczono istniejące cięcia ciszy przed skasowaniem w razie chwilowego błędu wątku detekcji.
> **Gdzie opisano szczegóły i testy:** `docs/CEMENTED.md` (Sekcja 26), `docs/DEV_STATE.md`, testy w `tests/test_point14_waveform_proxy_silence_sliders.py` (`14/14` w `1,29s-2,78s`), pełny pakiet + R2 `86/86 PASS`, 4 zweryfikowane zrzuty PNG (`p14_*.png`) oraz niezależna weryfikacja QA (`Gemini Neon High`: R1 `6.5/10 REJECT` -> R2 **`9.5/10 PASS`**).

<details>
<summary>Archiwalny prompt zrealizowanego punktu 14 (punkt zamknięty - nie uruchamiaj ponownie)</summary>

- **Status po 4.2.0:** `[CZĘŚCIOWO ZROBIONE W STABILIZACJI]` `[WYMAGA ADAPTACJI]` - `waveform_timeline.py` został przebudowany na pełną oś NLE DaVinci 1:1 (przeciągane granice słów, kłódki SVG, ręczne/wyłączone bloki ciszy `meta_silence_overrides`, Catch-Playhead Page Scroll, cache pionowego zoomu). Sesje `S2`/`S4`/`S5` naprawiają płynność fali, końcówkę osi, atomowe `.npz` i proxy 360p z Resolve; Punkt 14 porządkuje i cementuje całość.
- **Co obejmuje:** Pamięć podręczna wykresu fali (`.npz`), rysowanie i interakcja na osi NLE (granice słów, kłódki, bloki ciszy, `Shift+Scroll`/`Alt+Scroll`), generowanie lekkiego wideo 360p w tle (plik lokalny i Resolve) oraz przeliczanie statystyk i cięć ciszy przy przesuwaniu suwaków w panelu Cisza.
- **Dlaczego to ważne:** To serce wizualnego montażu w BadWords - każda niezgodność między falą, blokami ciszy, proxy 360p i obliczeniem cięć natychmiast podważa zaufanie montażysty.
- **Porządki „pod spodem” pod przyszłe funkcje:** **Tak.** Warto rozdzielić czystą warstwę danych/geometrii osi (ponad 3300 linii w `waveform_timeline.py`) od rysowania i obsługi myszy oraz zebrać wybór kodeków proxy w jedno miejsce.

**Prompt do wklejenia:**
```text
Zrealizuj autonomicznie (workflow autonomous-delivery) punkt 14 planu cementowania (przekalibrowany po przebudowie osi NLE i stabilizacji S2/S4/S5): Oś NLE wykresu fali (granice słów, kłódki, ręczne bloki ciszy `meta_silence_overrides`, atomowe `.npz`), podgląd wideo 360p w tle oraz przeliczanie cięć ciszy na żywo przy przesuwaniu suwaków.

TRYB PRACY (domyślny workflow autonomous-delivery):
1. AUDYT (Główny Agent - Gemini Neon High, tylko do odczytu): Przeanalizuj dokładnie te pliki:
   - src/engine/waveform.py
   - src/gui/components/waveform_timeline.py
   - src/gui/panels/silence_panel.py
   - generowanie podglądu wideo 360p i dostrajanie przedziałów ciszy w src/engine/audio_engine.py oraz src/handlers/analysis_worker.py
   - uruchamianie przeliczania ciszy i proxy w tle w src/gui/main_window.py
   - docs/CEMENTED.md (Sekcja 12).
   Sprawdź wyłącznie bezpośrednie powiązania, wywołania i miejsca styku z wymienionymi wyżej plikami w pozostałych częściach projektu (nie czytaj niepowiązanych plików w całości, żeby nie marnować limitów).
2. WERYFIKACJA SYSTEMOWA I KRAWĘDZIOWA: Sprawdź spójność na Windows, Linux i macOS (sprzętowe vs programowe tworzenie wideo 360p, płynność 60-144 FPS przy suwakach ciszy i zoomie, zgodność osi fali z wieloklipową kolejką oraz tworzenie podglądu z osi DaVinci Resolve w tym Free 21.1+ przez mostek Lua bez kasowania cudzej kolejki renderu).
3. AUTONOMIA I ESKALACJA: W ~95% standardowych decyzji wybierz samodzielnie najbezpieczniejsze rozwiązanie zgodne z zasadami BadWords i przejdź od razu do wdrożenia. Zatrzymaj się i zapytaj PO (przez narzędzie MCP `discord_ask_po` w otwartym tickecie na Discordzie) TYLKO w ostateczności (ryzyko utraty kompatybilności wstecznej / danych użytkownika, usuwanie działającego obejścia bez zamiennika lub skrajnie różne wizje UX).
4. WDROŻENIE + CHŁODNA WERYFIKACJA (pętla jakości, maks. 3 rundy):
   - Przekaż konkretny plan wdrożeniowy do subagenta w czystym kontekście (`invoke_subagent`, dobierz `Gemini Hydrogen (Medium)` dla prostych zmian lub `Gemini Hydrogen (High)` dla złożonych).
   - Po wdrożeniu ZAWSZE uruchom zupełnie nowego, chłodnego i sceptycznego Weryfikatora w czystym kontekście (model: Gemini Neon (High) (oś NLE, nadpisania ciszy, proxy i suwaki ciszy na żywo)) - ma szukać regresji i luk, porównywać PRZED vs PO (nie oceniać > 6/10 na pojedynczym pliku demo) i dopuścić zmianę dopiero przy ocenie >= 8.5/10 i zerze błędów P0/P1.
5. DOMKNIĘCIE, CEMENTOWANIE I RAPORT (czat + ticket na Discordzie przez `discord_notify_po`):
- napisz testy regresyjne (tests/ + run_tests.py), przetestuj na żywo generowanie fali/proxy i reakcję suwaków ciszy, zrób zrzuty ekranu wykresu fali oraz panelu ciszy i sam je obejrzyj, wpisz pełną dokumentację do docs/CEMENTED.md, zaktualizuj docs/DEV_STATE.md, dopisz krótkie 3-4 wyrazowe hasło w .agents/rules/architecture.md (Sekcja 3, limit < 4 000 znaków) oraz odhacz Punkt 14 jako [x] ZAKOŃCZONO w ROADMAP_CEMENTING.md.
- Zakończ chłodnym, realistycznym raportem po polsku (co udowodniono w liczbach, czego NIE dało się przetestować, dokładna checklista manualna krok po kroku dla PO oraz - TYLKO jeśli realnie wzmocni testy - opcjonalna prośba o materiał od PO).
```

</details>

---

<a id="punkt-15"></a>

### 15. ✅ [ZAKOŃCZONO 2026-12-28] Okno Ustawień i biblioteka własnych kontrolek interfejsu

> **Status:** ✅ **ZAKOŃCZONO I ZACEMENTOWANO (2026-12-28)**
> **Co zostało naprawione dla użytkownika:**
> - Rozbito gigantyczne pliki `settings_dialog.py` (`6930 -> 1514` linii) na 9 czytelnych modułów zakładek w `src/gui/dialogs/settings_tabs/` oraz `buttons.py` (`3042 -> 969` linii) na osobne moduły `dropdowns.py`, `inputs.py` i `assemble_button.py` (przy 100% wstecznej zgodności importów i zachowaniu wszystkich niezmienników z Sekcji 4, 9, 10 i 11).
> - Naprawiono ucinanie rozwijanych list przy dolnej i prawej krawędzi ekranu oraz między monitorami (wszystkie 5 własnych list rozwijanych odwraca się teraz w górę przy braku miejsca na dole i mieści w obszarze roboczym ekranu, także podczas filtrowania w `SearchableDropdown`, a kliknięcia PPM oraz kliknięcia w nieaktywne kontrolki są bezpiecznie ignorowane).
> - W nagrywaniu skrótów klawiszowych (`ShortcutCaptureButton`) klawisz `Esc` anuluje teraz przechwytywanie zamiast nadpisywać skrót na `Esc`, zachowując nazwy `Cmd`/`Option` na macOS.
> - Ujednolicono płynne przygaszanie nieaktywnych wierszy w całych Ustawieniach (naprawiono przeskok animacji przy szybkim przełączaniu XML/DRT, dodano płynne przygaszanie progu ciszy dB w Silniku AI gdy włączony jest Auto-próg oraz zabezpieczono blokadę DRT na DaVinci Resolve Free 21.1+ przy przeładowaniu preferencji).
> - Zastąpiono systemowe dymki w oknie Ustawień jednolitym ciemnym `IDETooltip` (w tym na zablokowanym DRT), uzupełniono brakujące polskie/wielojęzyczne nazwy opcji w oknie niezapisanych zmian (np. Urządzenie wyjściowe audio, Czułość powtórek) oraz scalono powielony kod uruchamiania aktualizacji z karty wersji w Ustawieniach ze wspólną funkcją w `update_dialog.py`.
> **Gdzie opisano szczegóły i testy:** `docs/CEMENTED.md` (Sekcja 22), `docs/DEV_STATE.md`, testy regresyjne w `tests/test_settings_and_version.py` (`28/28`) oraz 4 zweryfikowane zrzuty PNG (`p15_settings_*.png`).

<details>
<summary>Archiwalny prompt zrealizowanego punktu 15 (punkt zamknięty - nie uruchamiaj ponownie)</summary>

```text
Zrealizuj autonomicznie (workflow autonomous-delivery) punkt 15 planu cementowania (przekalibrowany po 4.2.0 i stabilizacji S2/S5/S6A/S6B): Okno Ustawień (w tym AI Engine ze statusem modelu, Audio Output Device, skróty NLE, kanał Beta) oraz wspólne własne kontrolki interfejsu.

TRYB PRACY (domyślny workflow autonomous-delivery):
1. AUDYT (Główny Agent - Gemini Neon High, tylko do odczytu): Przeanalizuj dokładnie te pliki:
   - src/gui/dialogs/settings_dialog.py i src/gui/dialogs/settings_widgets.py
   - src/gui/widgets/buttons.py, delegates.py, labels.py, language_selector.py, layouts.py, splitters.py
   - docs/CEMENTED.md (Sekcje 4, 9, 10, 11 - niezmienniki QMainWindow, 35px wierszy, Apply-only scale, macOS zamykanie, 180ms wyszukiwarka).
   Sprawdź wyłącznie bezpośrednie powiązania, wywołania i miejsca styku z wymienionymi wyżej plikami w pozostałych częściach projektu (nie czytaj niepowiązanych plików w całości, żeby nie marnować limitów).
2. WERYFIKACJA SYSTEMOWA I KRAWĘDZIOWA: Sprawdź spójność na Windows, Linux i macOS (listy rozwijane w oknach bez ramki, skalowanie 75%-200%, wyszukiwarka ustawień, skróty Cmd/Option na macOS, blokowanie DRT dla Resolve Free 21.1+ oraz brak powielonej logiki aktualizacji/wsparcia).
3. AUTONOMIA I ESKALACJA: W ~95% standardowych decyzji wybierz samodzielnie najbezpieczniejsze rozwiązanie zgodne z zasadami BadWords i przejdź od razu do wdrożenia. Zatrzymaj się i zapytaj PO (przez narzędzie MCP `discord_ask_po` w otwartym tickecie na Discordzie) TYLKO w ostateczności (ryzyko utraty kompatybilności wstecznej / danych użytkownika, usuwanie działającego obejścia bez zamiennika lub skrajnie różne wizje UX).
4. WDROŻENIE + CHŁODNA WERYFIKACJA (pętla jakości, maks. 3 rundy):
   - Przekaż konkretny plan wdrożeniowy do subagenta w czystym kontekście (`invoke_subagent`, dobierz `Gemini Hydrogen (Medium)` dla prostych zmian lub `Gemini Hydrogen (High)` dla złożonych).
   - Po wdrożeniu ZAWSZE uruchom zupełnie nowego, chłodnego i sceptycznego Weryfikatora w czystym kontekście (model: Gemini Hydrogen (High)) - ma szukać regresji i luk, porównywać PRZED vs PO (nie oceniać > 6/10 na pojedynczym pliku demo) i dopuścić zmianę dopiero przy ocenie >= 8.5/10 i zerze błędów P0/P1.
5. DOMKNIĘCIE, CEMENTOWANIE I RAPORT (czat + ticket na Discordzie przez `discord_notify_po`):
- rozbuduj testy w tests/test_settings_and_version.py (uruchom run_tests.py), przetestuj na żywo otwieranie zakładek, wyszukiwarkę, przełącznik XML/DRT i animację przyciemniania, wygeneruj i obejrzyj zrzuty ekranu wszystkich zmienionych zakładek i kontrolek, wpisz pełną dokumentację do docs/CEMENTED.md, zaktualizuj docs/DEV_STATE.md, dopisz krótkie 3-4 wyrazowe hasło w .agents/rules/architecture.md (Sekcja 3, limit < 4 000 znaków) oraz odhacz Punkt 15 jako [x] ZAKOŃCZONO w ROADMAP_CEMENTING.md.
- Zakończ chłodnym, realistycznym raportem po polsku (co udowodniono w liczbach, czego NIE dało się przetestować, dokładna checklista manualna krok po kroku dla PO oraz - TYLKO jeśli realnie wzmocni testy - opcjonalna prośba o materiał od PO).
```

</details>

---

<a id="etap-4"></a>

## Etap 4 (v4.4): DaVinci Resolve, montaż osi czasu, eksport i zapis projektów

> Kluczowe wyjście produktu: niezawodna łączność z każdą wersją DaVinci Resolve, dokładne co do klatki składanie osi czasu i eksport do innych programów, oraz bezpieczne zapisywanie pracy użytkownika.

---

<a id="punkt-16"></a>

### 16. ✅ [ZAKOŃCZONO 2026-12-30] Łączność z DaVinci Resolve, mostek dla darmowej wersji 21.1+ i praca całkowicie bez Resolve

> **Status:** ✅ **ZAKOŃCZONO I ZACEMENTOWANO (2026-12-30)**
> **Co zostało naprawione dla użytkownika:**
> - Rozbito gigantyczny 5 477-linijkowy plik łączności z DaVinci Resolve (`src/api/resolve_handler.py`) na 4 czyste, wyspecjalizowane moduły w pakiecie `src/api/resolve/` (`transport.py`, `rendering.py`, `timeline_ops.py`, `assembly_ops.py`) przy 100% zachowaniu kompatybilności wstecznej i wszystkich istniejących zabezpieczeń.
> - Naprawiono ukryty błąd w wykrywaniu wielościeżkowych nagrań (np. OBS: gra + mikrofon) dla szybkiego trybu Direct Audio (`import subprocess` w `timeline_ops.py`), dzięki czemu BadWords niezawodnie wykrywa pliki z wieloma ścieżkami audio i bezpiecznie przełącza się na render z Resolve zamiast analizować złą ścieżkę.
> - Naprawiono kolejkowanie skoków głowicy i zmiany osi czasu (koniec z mieszaniem kolejności zmiany osi względem skoków i zawieszaniem kolejki przy zamykaniu), dodano czyste zamykanie połączenia i wątku w tle przy zamykaniu aplikacji oraz czyszczenie starych danych projektu po rozłączeniu z Resolve.
> - Naprawiono uruchamianie BadWords ze środka DaVinci Resolve na niestandardowych ścieżkach instalacji (w tym Linux `/home/resolve`), zachowując 100% izolację trybu samodzielnego bez zainstalowanego Resolve (zero prób ładowania bibliotek i zero opóźnień startu).
> - Uszczelniono mostek Lua dla Resolve Free 21.1+ / 21.2+ (poprawne dekodowanie znaków Unicode `\uXXXX` w Lua 5.1, odporny odczyt `Fusion.prefs` z ukośnikami/cudzysłowami, poprawna strona kodowa Windows poza Polską, czysta izolacja folderu `bridge` w trybie DEV) oraz wyrównano instalator Rust (obsługa krótkich ścieżek 8.3 Windowsa z polskimi znakami, ochrona mostka w Mac App Store Studio i wykrywanie `/home/resolve` na Linuksie).
> **Gdzie opisano szczegóły i testy:** `docs/CEMENTED.md` (Sekcja 27), `docs/DEV_STATE.md`, testy regresyjne w `tests/test_point16_resolve_connectivity_and_bridge.py` (`15/15 PASS` w `0.87s`, plus pełny zestaw i weryfikacja `Gemini Neon High` `9.5/10 PASS`).

<details>
<summary>Archiwalny prompt zrealizowanego punktu 16 (punkt zamknięty - nie uruchamiaj ponownie)</summary>

```text
Zrealizuj autonomicznie (workflow autonomous-delivery) punkt 16 planu cementowania (przekalibrowany po stabilizacji S5 i Sekcji 11/12): Wykrywanie i łączność z DaVinci Resolve, mostek Lua dla darmowej wersji 21.1+ oraz pełna izolacja w trybie bez Resolve.

TRYB PRACY (domyślny workflow autonomous-delivery):
1. AUDYT (Główny Agent - Gemini Neon High, tylko do odczytu): Przeanalizuj dokładnie te pliki:
   - src/api/resolve_handler.py
   - src/api/resolve_bridge.py
   - setupfiles/BadWords Bridge.lua
   - wykrywanie i wdrażanie skryptów Resolve w src/osdoc.py oraz sprawdzenie wywołań w installer/src/engine.rs
   - testy odizolowania i mostka w tests/test_host_env_fixes.py, tests/test_macos_bridge_search_fixes.py, tests/test_pre420_resolve_and_ui_fixes.py
   - historyczne zgłoszenie GitHub #5 (`gh issue view 5`) oraz otwarte zgłoszenia (`gh issue list --state open`).
   Sprawdź wyłącznie bezpośrednie powiązania, wywołania i miejsca styku z wymienionymi wyżej plikami w pozostałych częściach projektu (nie czytaj niepowiązanych plików w całości, żeby nie marnować limitów; sprawdź też, czy w src/bridge/ nie zostały jakieś puste/stare ślady).
2. WERYFIKACJA SYSTEMOWA I KRAWĘDZIOWA: Sprawdź OBOWIĄZKOWO aktualną dokumentację oraz najświeższe zmiany DaVinci Resolve (21.1+, 21.2+, 22+ - lokalne README SDK jeśli jest na dysku oraz aktualne informacje z sieci) oraz spójność między Windows, Linux i macOS (brak Python API i zewnętrznego socketa w darmowym Resolve 21.1+, ograniczenia piaskownicy Lua bez io/ffi/require, współdzielona paczka na macOS dla Free/Studio i wersja z Mac App Store, polskie znaki między Lua a Pythonem, jednoczesny dostęp do pliku na Windowsie).
3. AUTONOMIA I ESKALACJA: W ~95% standardowych decyzji wybierz samodzielnie najbezpieczniejsze rozwiązanie zgodne z zasadami BadWords i przejdź od razu do wdrożenia. Zatrzymaj się i zapytaj PO (przez narzędzie MCP `discord_ask_po` w otwartym tickecie na Discordzie) TYLKO w ostateczności (ryzyko utraty kompatybilności wstecznej / danych użytkownika, usuwanie działającego obejścia bez zamiennika lub skrajnie różne wizje UX).
4. WDROŻENIE + CHŁODNA WERYFIKACJA (pętla jakości, maks. 3 rundy):
   - Przekaż konkretny plan wdrożeniowy do subagenta w czystym kontekście (`invoke_subagent`, dobierz `Gemini Hydrogen (Medium)` dla prostych zmian lub `Gemini Hydrogen (High)` dla złożonych).
   - Po wdrożeniu ZAWSZE uruchom zupełnie nowego, chłodnego i sceptycznego Weryfikatora w czystym kontekście (model: Gemini Neon (High) (Strefa Czerwona: mostek DaVinci Resolve Free 21.1+ / Studio / MAS)) - ma szukać regresji i luk, porównywać PRZED vs PO (nie oceniać > 6/10 na pojedynczym pliku demo) i dopuścić zmianę dopiero przy ocenie >= 8.5/10 i zerze błędów P0/P1.
5. DOMKNIĘCIE, CEMENTOWANIE I RAPORT (czat + ticket na Discordzie przez `discord_notify_po`):
- napisz testy symulujące wszystkie tryby (brak Resolve, Free 21.1+, Studio) oraz przetestuj na żywo komunikację mostka (prawdziwy zapis/odczyt pliku request.lua i odpowiedź w stylu Fusion.prefs), wygeneruj i obejrzyj zrzuty ekranu ewentualnych komunikatów połączenia, wpisz pełną dokumentację do docs/CEMENTED.md, zaktualizuj docs/DEV_STATE.md, dopisz krótkie 3-4 wyrazowe hasło w .agents/rules/architecture.md (Sekcja 3, limit < 4 000 znaków) oraz odhacz Punkt 16 jako [x] ZAKOŃCZONO w ROADMAP_CEMENTING.md.
- Zakończ chłodnym, realistycznym raportem po polsku (co udowodniono w liczbach, czego NIE dało się przetestować, dokładna checklista manualna krok po kroku dla PO oraz - TYLKO jeśli realnie wzmocni testy - opcjonalna prośba o materiał od PO).
```

</details>

---

<a id="punkt-17"></a>

### 17. ✅ [ZAKOŃCZONO 2026-12-30] Dokładność klatkowa i montaż osi czasu w DaVinci Resolve (XML 2.0 Stereo vs natywny DRT)

> **Status:** ✅ **ZAKOŃCZONO I ZACEMENTOWANO (2026-12-30)**
> **Co zostało naprawione dla użytkownika:**
> - Zebrano całą matematykę klatek, ułamkowych klatkaży NTSC (`23.976`, `29.97`, `47.952`, `59.94`, `119.88`), kodu czasowego SMPTE (Non-Drop Frame i Drop-Frame `;`), mapowania kolorów Resolve oraz nazw plików wymiany w jednym czystym module (`src/engine/frame_math.py`), usuwając rozjazdy między trybem XML, DRT, wykrywaniem ciszy i odczytem kodu czasowego plików (koniec z błędnym kodem `:24`, błędnym przesunięciem 86 klatek na `01:00:00:00` w 23.976 oraz niepoprawnymi bazami czasu `23`/`29`/`59` w FCP7 XML).
> - Naprawiono utratę 1 klatki synchronizacji na cięciach w trybie DRT przy ułamkowych klatkażach (`MediaFrameRate` zaokrąglane zamiast obcinania) oraz wyszukiwanie właściwej sekwencji w `.drt` dla osi z polskimi znakami i znakami specjalnymi (`&`, `<`, `>`), a tymczasowe pliki wymiany `.drt`/`.xml` mają teraz wyłącznie bezpieczne nazwy ASCII (przy zachowaniu pełnych polskich nazw osi w DaVinci Resolve).
> - Naprawiono montaż przez FCP7 XML dla osi z przejściami (cross-dissolve / crossfade) i klipami ze zmianą prędkości (np. 0.5x / 2x) lub innym klatkażem źródłowym - klipy obok przejść nie znikają już, nie dostają ujemnego punktu wejścia i zachowują proporcje prędkości, a stare przejścia nie psują ponownego importu do Resolve; poprawiono też wykrywanie przesunięcia kodu czasowego na osiach z pustym początkiem.
> - Naprawiono malowanie kolorów klipów po imporcie we wszystkich 3 ścieżkach (Studio Native, Python Bridge i Lua Bridge dla Free 21.1+) - wybranie jednego spójnego punktu odniesienia i zawężenie tolerancji do `+-1` klatki całkowicie wyeliminowało przypadkowe kolorowanie krótkich normalnych klipów stojących obok czerwonego cięcia.
> - Naprawiono rzadkie ucinanie osi czasu przy wybraniu podzbioru ścieżek audio (gdy dwa bardzo krótkie słowa zaokrągliły się do tej samej klatki), pobieranie FPS i klatki startowej właściwej osi (nawet jeśli użytkownik przełączył się w Resolve na inną oś przed kliknięciem Montuj), szybkie przerwanie przy całkowicie pustej osi oraz przekazywanie faktycznej nazwy zaimportowanej osi z mostka.
> **Gdzie opisano szczegóły i testy:** `docs/CEMENTED.md` (Sekcja 28), `docs/DEV_STATE.md`, testy regresyjne w `tests/test_point17_frame_accuracy_and_assembly.py` (`17/17 PASS` w `0.73s`, R1 pełny zestaw `71/72` modułów / `674` testy + R2 weryfikacja `Gemini Neon High` `9.3/10 PASS`).

<details>
<summary>Archiwalny prompt zrealizowanego punktu 17 (punkt zamknięty - nie uruchamiaj ponownie)</summary>

```text
Zrealizuj autonomicznie (workflow autonomous-delivery) punkt 17 planu cementowania (przekalibrowany po ASR v2, 2.0 Stereo XML i stabilizacji S4/S5): Matematyka klatkowa oraz montaż osi czasu w DaVinci Resolve (tryb XML 2.0 Stereo vs tryb DRT, wielościeżkowość, precyzja 0.0s ASR v2 + 4.1.x compat, `meta_silence_overrides`, markery, łączenie audio-wideo i Media Pool).

TRYB PRACY (domyślny workflow autonomous-delivery):
1. AUDYT (Główny Agent - Gemini Neon High, tylko do odczytu): Przeanalizuj dokładnie te pliki i testy:
   - src/assembler.py (część DRT, czyszczenie Media Pool, dokładne wyliczanie klatkaży i metadanych startowych)
   - obliczanie operacji cięć (z `meta_asr_version == 2`, `meta_silence_overrides`, `meta_audio_duration` i regułą sąsiedztwa ciszy) oraz uruchamianie montażu w src/engine/audio_engine.py
   - budowanie i importowanie osi czasu przez XML (`GetTrackSubType` 2.0 Stereo) w src/api/resolve_handler.py
   - src/gui/panels/assembly_panel.py oraz panel legendy i montażu w src/gui/main_window.py
   - testy w tests/test_timeline_cuts.py, tests/test_assembler_xml.py, tests/test_pre420_resolve_and_ui_fixes.py oraz docs/PO_STANDARDS.md (niezmiennik 2.0 Stereo XML w Resolve 21!).
   Sprawdź wyłącznie bezpośrednie powiązania, wywołania i miejsca styku z wymienionymi wyżej plikami w pozostałych częściach projektu (nie czytaj niepowiązanych plików w całości, żeby nie marnować limitów).
2. WERYFIKACJA SYSTEMOWA I KRAWĘDZIOWA: Zweryfikuj aktualną dokumentację DaVinci Resolve 21.1+ / 22+ (wymuszone ominięcie DRT na korzyść XML w darmowym Resolve 21.1+, ograniczenia ImportTimelineFromFile dla DRT vs XML) oraz sprawdź spójność między Windows, Linux i macOS dla skrajnych osi czasu (ułamkowe klatkaże 23.976/29.97/59.94, przesunięcia kodu czasowego np. 01:00:00:00, wiele ścieżek audio i wideo, klipy złożone / napisy / przejścia, polskie znaki w nazwach klipów).
3. AUTONOMIA I ESKALACJA: W ~95% standardowych decyzji wybierz samodzielnie najbezpieczniejsze rozwiązanie zgodne z zasadami BadWords i przejdź od razu do wdrożenia. Zatrzymaj się i zapytaj PO (przez narzędzie MCP `discord_ask_po` w otwartym tickecie na Discordzie) TYLKO w ostateczności (ryzyko utraty kompatybilności wstecznej / danych użytkownika, usuwanie działającego obejścia bez zamiennika lub skrajnie różne wizje UX).
4. WDROŻENIE + CHŁODNA WERYFIKACJA (pętla jakości, maks. 3 rundy):
   - Przekaż konkretny plan wdrożeniowy do subagenta w czystym kontekście (`invoke_subagent`, dobierz `Gemini Hydrogen (Medium)` dla prostych zmian lub `Gemini Hydrogen (High)` dla złożonych).
   - Po wdrożeniu ZAWSZE uruchom zupełnie nowego, chłodnego i sceptycznego Weryfikatora w czystym kontekście (model: Gemini Neon (High) (Strefa Żółta: matematyka klatkowa i montaż XML/DRT w DaVinci Resolve)) - ma szukać regresji i luk, porównywać PRZED vs PO (nie oceniać > 6/10 na pojedynczym pliku demo) i dopuścić zmianę dopiero przy ocenie >= 8.5/10 i zerze błędów P0/P1.
5. DOMKNIĘCIE, CEMENTOWANIE I RAPORT (czat + ticket na Discordzie przez `discord_notify_po`):
- rozbuduj testy dokładności klatkowej i wygenerowanych osi (tests/ + run_tests.py), zweryfikuj na żywo strukturę realnie wygenerowanych plików XML/DRT i przejść na osi czasu, jeśli zmienisz panel montażu - wygeneruj i obejrzyj zrzuty ekranu, wpisz pełną dokumentację do docs/CEMENTED.md, zaktualizuj docs/DEV_STATE.md, dopisz krótkie 3-4 wyrazowe hasło w .agents/rules/architecture.md (Sekcja 3, limit < 4 000 znaków) oraz odhacz Punkt 17 jako [x] ZAKOŃCZONO w ROADMAP_CEMENTING.md.
- Zakończ chłodnym, realistycznym raportem po polsku (co udowodniono w liczbach, czego NIE dało się przetestować, dokładna checklista manualna krok po kroku dla PO oraz - TYLKO jeśli realnie wzmocni testy - opcjonalna prośba o materiał od PO).
```

</details>

---

<a id="punkt-18"></a>

### 18. ✅ [ZAKOŃCZONO 2026-12-30] Eksport dla innych programów montażowych w trybie niezależnym (XML, FCPXML, OTIO, EDL i cięcie pliku FFmpeg)

> **Status:** ✅ **ZAKOŃCZONO I ZACEMENTOWANO (2026-12-30)**
> **Co zostało naprawione dla użytkownika:**
> - Wydzielono całą logikę eksportu w trybie bez DaVinci Resolve (FCP7 XML, OTIO, FCPXML 1.8, EDL, konwersję `.ogg`/`.opus`/`.wma` -> `.wav` oraz bezpośrednie cięcie FFmpeg) do czystego modułu `src/engine/standalone_export.py` (z pełną kompatybilnością wsteczną w `src/assembler.py`) i ujednolicono wspólne wyliczanie klatek oraz ułamkowych klatkaży NTSC (`23.976`, `29.97`, `47.952`, `59.94`, `119.88`) między wszystkimi 5 wyjściami - zawsze wskazując oryginalne pliki źródłowe (nigdy podglądowe proxy 360p).
> - Dodano w oknie **Eksportuj oś czasu** 5. tryb **Bezpośrednie cięcie wideo (.mp4) / Bezpośrednie cięcie audio (.wav)** przez FFmpeg z dokładnością do klatki, obsługą wielu klipów o różnych klatkażach i rozdzielczościach, niemych przebitek B-roll oraz podglądem postępu `%` i możliwością przerwania przyciskiem Anuluj (w 11 językach, 879 kluczy).
> - Naprawiono krytyczne błędy w 4 formatach NLE: rozjazd nagłówka `DROP FRAME` z kodem czasowym w EDL przy `29.97`/`59.94` FPS, awarię `NameError` w eksporcie OTIO przy zainstalowanej bibliotece, powielanie kanałów audio na pustych ścieżkach A3/A4 w wieloklipowym XML (np. OBS 4-kanałowe + lektor 1-kanałowy, podniesiono też limit ścieżek z 8 do 32), obsługę niemych klipów B-roll, brak duplikatów zasobów i pełne luki `<gap>` w FCPXML 1.8 oraz poprawne adresy UNC Windowsa (`\\serwer\udzial`).
> - Dopracowano okno eksportu: usunięto natywny dymek systemowy nakładający się na podpowiedź formatu, zabezpieczono znaki niedozwolone w nazwie pliku (`/`, `:`, `*`, `?`), naprawiono obsługę nieistniejącego folderu docelowego, dodano dynamiczną szerokość przycisku Eksportuj (koniec z ucinaniem napisu `Eksportuj` po polsku) oraz spójne przygaszanie (`0.35`) wyłączonych przełączników, rozdzielczości i banera `.ogg` przy bezpośrednim cięciu.
> **Gdzie opisano szczegóły i testy:** `docs/CEMENTED.md` (Sekcja 29), `docs/DEV_STATE.md`, testy regresyjne i na żywo z FFmpeg w `tests/test_point18_standalone_export_and_cutting.py` (`8/8 PASS` w `1.997s`, R1 pełny zestaw `71/73` modułów / `682/684` testy + R2 weryfikacja `Gemini Neon High` `9.6/10 PASS`).

<details>
<summary>Archiwalny prompt zrealizowanego punktu 18 (punkt zamknięty - nie uruchamiaj ponownie)</summary>

```text
Zrealizuj autonomicznie (workflow autonomous-delivery) punkt 18 planu cementowania (przekalibrowany po stabilizacji S4): Eksport w trybie samodzielnym (FCP7 XML Stereo/Mono, FCPXML 1.8, OTIO BWF, EDL, auto-konwersja .ogg/.opus/.wma -> .wav), bezpośrednie cięcie pliku medialnego oraz okno dialogowe eksportu.

TRYB PRACY (domyślny workflow autonomous-delivery):
1. AUDYT (Główny Agent - Gemini Neon High, tylko do odczytu): Przeanalizuj dokładnie te pliki:
   - src/gui/dialogs/export_dialog.py
   - generatory formatów FCP7 XML, OTIO, FCPXML, EDL, `convert_nle_incompatible_clips_to_wav` oraz bezpośrednie cięcie bezstratne/FFmpeg w src/assembler.py
   - przygotowanie przepisu cięcia i wykonanie w src/engine/audio_engine.py
   - wywołanie okna eksportu i montażu w trybie plikowym w src/gui/main_window.py
   Sprawdź wyłącznie bezpośrednie powiązania, wywołania i miejsca styku z wymienionymi wyżej plikami w pozostałych częściach projektu (nie czytaj niepowiązanych plików w całości, żeby nie marnować limitów).
2. WERYFIKACJA SYSTEMOWA I KRAWĘDZIOWA: Sprawdź spójność między Windows, Linux i macOS oraz zgodność wygenerowanych plików z aktualnym DaVinci Resolve 21.1+, Premiere Pro i Final Cut Pro (ścieżki ze spacjami, polskimi znakami i literami dysków Windowsa, wieloklipowa kolejka o różnych parametrach, przypadek braku biblioteki OTIO, wielostrumieniowe pliki OBS).
3. AUTONOMIA I ESKALACJA: W ~95% standardowych decyzji wybierz samodzielnie najbezpieczniejsze rozwiązanie zgodne z zasadami BadWords i przejdź od razu do wdrożenia. Zatrzymaj się i zapytaj PO (przez narzędzie MCP `discord_ask_po` w otwartym tickecie na Discordzie) TYLKO w ostateczności (ryzyko utraty kompatybilności wstecznej / danych użytkownika, usuwanie działającego obejścia bez zamiennika lub skrajnie różne wizje UX).
4. WDROŻENIE + CHŁODNA WERYFIKACJA (pętla jakości, maks. 3 rundy):
   - Przekaż konkretny plan wdrożeniowy do subagenta w czystym kontekście (`invoke_subagent`, dobierz `Gemini Hydrogen (Medium)` dla prostych zmian lub `Gemini Hydrogen (High)` dla złożonych).
   - Po wdrożeniu ZAWSZE uruchom zupełnie nowego, chłodnego i sceptycznego Weryfikatora w czystym kontekście (model: Gemini Neon (High) (Strefa Żółta: eksport XML/FCPXML/OTIO/EDL i cięcie FFmpeg)) - ma szukać regresji i luk, porównywać PRZED vs PO (nie oceniać > 6/10 na pojedynczym pliku demo) i dopuścić zmianę dopiero przy ocenie >= 8.5/10 i zerze błędów P0/P1.
5. DOMKNIĘCIE, CEMENTOWANIE I RAPORT (czat + ticket na Discordzie przez `discord_notify_po`):
- napisz testy dla wszystkich formatów (XML, FCPXML, OTIO, EDL) w tests/ + run_tests.py, przetestuj na żywo generowanie realnych plików eksportu i cięcie FFmpeg na próbce wideo, wygeneruj i obejrzyj zrzuty ekranu okna eksportu, wpisz pełną dokumentację do docs/CEMENTED.md, zaktualizuj docs/DEV_STATE.md, dopisz krótkie 3-4 wyrazowe hasło w .agents/rules/architecture.md (Sekcja 3, limit < 4 000 znaków) oraz odhacz Punkt 18 jako [x] ZAKOŃCZONO w ROADMAP_CEMENTING.md.
- Zakończ chłodnym, realistycznym raportem po polsku (co udowodniono w liczbach, czego NIE dało się przetestować, dokładna checklista manualna krok po kroku dla PO oraz - TYLKO jeśli realnie wzmocni testy - opcjonalna prośba o materiał od PO).
```

</details>

---

<a id="punkt-19"></a>

### 19. ✅ [ZAKOŃCZONO 2026-12-31] Zapis projektu (`.bws`), autozapis, odzyskiwanie po awarii i okno niezapisanych zmian

> **Status:** ✅ **ZAKOŃCZONO I ZACEMENTOWANO (2026-12-31)**
> **Co zostało naprawione dla użytkownika:**
> - Zebrano cały format zapisu projektu `.bws` v2, śledzenie niezapisanych zmian, odzyskiwanie po awarii oraz przenoszenie mediów między komputerami w jeden czysty, niezależny moduł (`src/engine/bws_project.py`), usuwając ciche błędy mutacji rozdziałów i zapewniając pełną zgodność wsteczną ze starymi plikami z wersji `4.1.x` (bez psujących synchronizację przesunięć i bez niespodziewanego włączania czerwonego cięcia).
> - Wprowadzono bezpieczny atomowy zapis z wymuszonym zrzutem na dysk (`fsync` + `os.replace`, obsługa dużych archiwów `> 2 GB` ZIP64) dla plików `.bws`, `.json`, metadanych autozapisu oraz znacznika czystego wyjścia, dzięki czemu nagły brak prądu nigdy nie uszkodzi istniejącego zapisu; naprawiono też otwieranie projektów z wieloma rozdziałami (dźwięk działa teraz po przełączeniu każdego rozdziału), bezpieczne odrzucanie uszkodzonych plików bez zaśmiecania dysku oraz automatyczne odnajdywanie plików wideo skopiowanych obok `.bws` na innym komputerze (Windows/macOS/Linux).
> - Wzmocniono autozapis i odzyskiwanie po awarii: autozapis uruchamia się teraz od razu po zakończeniu transkrypcji i obejmuje zapasową oś `source.xml` dla darmowego DaVinci Resolve 21.1+, nazwa projektu z trybu lokalnego wyświetla się poprawnie wraz z pełną datą i godziną, kliknięcie **Odrzuć** usuwa stary zapis awaryjny na stałe, uszkodzony plik metadanych nie marnuje poprawnego `recovery.bws`, a sprawdzanie przy starcie nie rozpakowuje ciężkiego projektu w głównym oknie.
> - Dodano pilnowanie niezapisanych zmian projektu przy zamykaniu BadWords (3-przyciskowe okno **Zapisz i wyjdź** / **Wyjdź bez zapisu** / **Anuluj**, które przerywa zamknięcie, jeśli użytkownik anuluje zapis lub zapis się nie powiedzie), automatyczne dopisywanie rozszerzenia `.bws`/`.json` przy eksporcie, przywracanie widoczności paneli bocznych po anulowaniu/błędzie importu projektu oraz dopracowano wygląd okna **Niezapisane Zmiany** w Ustawieniach (czytelne nazwy własnych markerów zamiast surowego zapisu, skracanie długich promptów z podpowiedzią i brak ucinania przycisków przy 150% skali) oraz karty odzyskiwania po awarii (obsługa klawisza `Esc`, 11 języków, 885 kluczy).
> **Gdzie opisano szczegóły i testy:** `docs/CEMENTED.md` (Sekcja 30), `docs/DEV_STATE.md`, testy regresyjne i na żywo z FFmpeg/Qt w `tests/test_point19_bws_autosave_recovery_unsaved.py` (`11/11 PASS` w `1.59s`, R1 pełny zestaw 74 modułów + R2 zestaw 8-modułowy `91/91 PASS` + weryfikacja `Gemini Neon High` `9.3/10 PASS`).

<details>
<summary>Archiwalny prompt zrealizowanego punktu 19 (punkt zamknięty - nie uruchamiaj ponownie)</summary>

```text
Zrealizuj autonomicznie (workflow autonomous-delivery) punkt 19 planu cementowania (przekalibrowany po ASR v2 i stabilizacji S2/S3/S5): Zapis i otwieranie projektów (.bws z nowymi polami ASR v2/kłódek/ciszy oraz pełną kompatybilnością wsteczną 4.1.x), autozapis w tle (z cache FLAC), odzyskiwanie po awarii oraz wykrywanie niezapisanych zmian.

TRYB PRACY (domyślny workflow autonomous-delivery):
1. AUDYT (Główny Agent - Gemini Neon High, tylko do odczytu): Przeanalizuj dokładnie te pliki:
   - src/engine/preferences.py (zapis/odczyt stanu projektu i archiwów .bws)
   - src/handlers/autosave_manager.py
   - src/gui/dialogs/unsaved_changes_dialog.py
   - obsługa eksportu/importu projektu, wątku wczytywania, sprawdzania odzyskiwania po starcie oraz zamykania w src/gui/main_window.py
   Sprawdź wyłącznie bezpośrednie powiązania, wywołania i miejsca styku z wymienionymi wyżej plikami w pozostałych częściach projektu (nie czytaj niepowiązanych plików w całości, żeby nie marnować limitów).
2. WERYFIKACJA SYSTEMOWA I KRAWĘDZIOWA: Sprawdź spójność między Windows, Linux i macOS (duże archiwa `.bws` z osadzonym audio, bezpieczne atomowe zapisywanie żeby awaria prądu w połowie nie zniszczyła starego pliku, przenoszenie `.bws` na inny komputer, działanie w trybie lokalnym vs w Resolve - w tym zapasowe `source.xml` dla darmowego Resolve 21.1+ zamiast DRT).
3. AUTONOMIA I ESKALACJA: W ~95% standardowych decyzji wybierz samodzielnie najbezpieczniejsze rozwiązanie zgodne z zasadami BadWords i przejdź od razu do wdrożenia. Zatrzymaj się i zapytaj PO (przez narzędzie MCP `discord_ask_po` w otwartym tickecie na Discordzie) TYLKO w ostateczności (ryzyko utraty kompatybilności wstecznej / danych użytkownika, usuwanie działającego obejścia bez zamiennika lub skrajnie różne wizje UX).
4. WDROŻENIE + CHŁODNA WERYFIKACJA (pętla jakości, maks. 3 rundy):
   - Przekaż konkretny plan wdrożeniowy do subagenta w czystym kontekście (`invoke_subagent`, dobierz `Gemini Hydrogen (Medium)` dla prostych zmian lub `Gemini Hydrogen (High)` dla złożonych).
   - Po wdrożeniu ZAWSZE uruchom zupełnie nowego, chłodnego i sceptycznego Weryfikatora w czystym kontekście (model: Gemini Neon (High) (format .bws, kompatybilność wsteczna, autozapis i odzyskiwanie po awarii)) - ma szukać regresji i luk, porównywać PRZED vs PO (nie oceniać > 6/10 na pojedynczym pliku demo) i dopuścić zmianę dopiero przy ocenie >= 8.5/10 i zerze błędów P0/P1.
5. DOMKNIĘCIE, CEMENTOWANIE I RAPORT (czat + ticket na Discordzie przez `discord_notify_po`):
- napisz testy zapisu/odczytu/odzyskiwania (tests/ + run_tests.py), przetestuj na żywo pełny zapis, rozpakowanie i symulację nagłego przerwania na realnym pliku `.bws`, wygeneruj i obejrzyj zrzuty ekranu okna niezapisanych zmian oraz odzyskiwania sesji, wpisz pełną dokumentację do docs/CEMENTED.md, zaktualizuj docs/DEV_STATE.md, dopisz krótkie 3-4 wyrazowe hasło w .agents/rules/architecture.md (Sekcja 3, limit < 4 000 znaków) oraz odhacz Punkt 19 jako [x] ZAKOŃCZONO w ROADMAP_CEMENTING.md.
- Zakończ chłodnym, realistycznym raportem po polsku (co udowodniono w liczbach, czego NIE dało się przetestować, dokładna checklista manualna krok po kroku dla PO oraz - TYLKO jeśli realnie wzmocni testy - opcjonalna prośba o materiał od PO).
```

</details>

---

<a id="etap-5"></a>

## Etap 5 (v4.5): Instalator, aktualizacje, zgłaszanie błędów i sprzątanie

> Pierwsze wrażenie i długowieczność programu: niezawodna instalacja na czystym komputerze, jedna prosta ścieżka aktualizacji bez duplikatów, uczciwa telemetria i bezbolesne zgłaszanie błędów.

---

<a id="punkt-20"></a>

### 20. ✅ [ZAKOŃCZONO 2026-12-31] Nowoczesny instalator, uruchamiacze (launchery) i porządek ze starym instalatorem

> **Status:** ✅ **ZAKOŃCZONO I ZACEMENTOWANO (2026-12-31)**
> **Co zostało naprawione dla użytkownika:**
> - Rozbito gigantyczny 6 540-linijkowy silnik instalatora Rust (`installer/src/engine.rs`) na 6 czystych modułów tematycznych (`safety`, `hardware`, `deploy`, `media_tools`, `python_env`, `resolve`) bez usuwania żadnej dotychczasowej funkcji oraz usunięto martwy skrypt `setupfiles/pe_patcher.py`.
> - Dodano twarde blokady bezpieczeństwa przed utratą danych przy przenoszeniu, resecie i odinstalowywaniu: instalator Rust i awaryjny `setup.py` odmawiają przeniesienia folderu w samego siebie lub do własnego podfolderu (`BadWords -> BadWords/BadWords`) oraz blokują przypadkowe skasowanie repozytorium `.git` i chronionych folderów systemowych.
> - Wyrównano obsługę Windows, macOS i Linux: na Windowsie instalator Rust wykrywa Smart App Control (tworząc skróty przez podpisane `pythonw.exe`), czyści skróty również z Pulpitu przeniesionego na OneDrive i Menu Start oraz wykrywa DaVinci Resolve zainstalowane na innych dyskach (np. `D:`) bez powolnego PowerShella; na macOS instalator nie wywołuje już natrętnego okna Xcode Command Line Tools na czystym systemie, zdejmuje kwarantannę Gatekeepera i naprawiono czyszczenie `BadWords.app` w `setup.py`; na Linuksie dodano obsługę architektury ARM64 (`aarch64`) dla FFmpeg, bibliotek Pythona i skryptu `linux-setup.sh` oraz wsparcie spolszczonego Pulpitu (`Pulpit` itp.).
> - Uszczelniono wszystkie 3 natywne uruchamiacze (`launcher.c`): na Windowsie tryb awaryjny uruchamia się teraz wyłącznie po błędzie startu (pierwsze 15 s), a nie po normalnym zamknięciu długiej sesji, zabezpieczono bufory argumentów i dodano awaryjny folder logów w profilu użytkownika na wszystkich 3 systemach (gdy folder programu jest tylko do odczytu); na macOS naprawiono wykrywanie Pythona przy nietypowych nazwach katalogów użytkownika.
> - Uporządkowano rolę `setupfiles/setup.py` jako oficjalnego awaryjnego instalatora terminalowego (niezbędnego pod Windows 11 Smart App Control i rygorystycznym Gatekeeperem) współdzielącego silnik `asr_sync.py` oraz naprawiono proces budowania w GitHub Actions: paczka `badwords-setup-macos` buduje się teraz jako prawdziwy binarny plik **macOS Universal2** (`arm64` + `x86_64` scalony przez `lipo` i weryfikowany automatycznie), a testy CI uruchamiają także wszystkie 48 testów jednostkowych Rust (`cargo test`).
> **Gdzie opisano szczegóły i testy:** `docs/CEMENTED.md` (Sekcja 31), `docs/DEV_STATE.md`, testy w `installer/src/engine.rs` (`48/48 PASS` w `0.31s`, `0` ostrzeżeń) oraz `tests/test_point20_installer_launchers_and_setup_cleanup.py` (`9/9 PASS` w `0.27s`, R3 zestaw celowany `65/65 PASS` + weryfikacja `Gemini Neon High` `9.4/10 PASS`).

<details>
<summary>Archiwalny prompt zrealizowanego punktu 20 (punkt zamknięty - nie uruchamiaj ponownie)</summary>

```text
Zrealizuj autonomicznie (workflow autonomous-delivery) punkt 20 planu cementowania (przekalibrowany po stabilizacji S6A/S6B): Proces instalacji, naprawy, przenoszenia i odinstalowania BadWords (ASR v2, pre-download, VC++ >= 14.40, macOS < 14.4 i Intel Mac), uruchamiacze aplikacji oraz kwestia współistnienia nowego instalatora w Rust i starego `setupfiles/setup.py`.

TRYB PRACY (domyślny workflow autonomous-delivery):
1. AUDYT (Główny Agent - Gemini Neon High, tylko do odczytu): Przeanalizuj dokładnie te obszary:
   - installer/src/ (main.rs, engine.rs, state.rs, dialogs.rs, i18n.rs, os/windows.rs, os/linux.rs, os/macos.rs, os/mod.rs)
   - setupfiles/setup.py (sprawdź, kto i kiedy jeszcze z niego korzysta po S6A/S6B!)
   - skrypty rozruchowe: setupfiles/windows-setup.ps1, setupfiles/linux-setup.sh, setupfiles/mac-setup.sh
   - natywne uruchamiacze i ikony: setupfiles/windows/, setupfiles/linux/, setupfiles/macos/, setupfiles/pe_patcher.py
   - raport/logi_macOS_prawdopodobnie_blad_pobierania_ffmpega.log oraz zgłoszenie GitHub #18 (`gh issue view 18`).
   Sprawdź wyłącznie bezpośrednie powiązania, wywołania i miejsca styku z wymienionymi wyżej plikami w pozostałych częściach projektu (zwłaszcza w .github/workflows/, README.md i src/ - nie czytaj niepowiązanych plików w całości, żeby nie marnować limitów).
2. WERYFIKACJA SYSTEMOWA I KRAWĘDZIOWA: Sprawdź spójność między Windows, Linux i macOS (blokady SmartScreen/Smart App Control i Apple Gatekeeper, zamykanie okna terminala po uruchomieniu instalatora, pobieranie FFmpeg na wszystkie architektury, wdrażanie skryptów do aktualnego DaVinci Resolve 21.1+, skróty na pulpicie/w menu oraz bezpieczne usuwanie bez kasowania cudzych folderów).
3. AUTONOMIA I ESKALACJA: W ~95% standardowych decyzji wybierz samodzielnie najbezpieczniejsze rozwiązanie zgodne z zasadami BadWords i przejdź od razu do wdrożenia. Zatrzymaj się i zapytaj PO (przez narzędzie MCP `discord_ask_po` w otwartym tickecie na Discordzie) TYLKO w ostateczności (ryzyko utraty kompatybilności wstecznej / danych użytkownika, usuwanie działającego obejścia bez zamiennika lub skrajnie różne wizje UX).
4. WDROŻENIE + CHŁODNA WERYFIKACJA (pętla jakości, maks. 3 rundy):
   - Przekaż konkretny plan wdrożeniowy do subagenta w czystym kontekście (`invoke_subagent`, dobierz `Gemini Hydrogen (Medium)` dla prostych zmian lub `Gemini Hydrogen (High)` dla złożonych).
   - Po wdrożeniu ZAWSZE uruchom zupełnie nowego, chłodnego i sceptycznego Weryfikatora w czystym kontekście (model: Gemini Neon (High) (instalator Rust, uruchamiacze, Windows/macOS/Linux)) - ma szukać regresji i luk, porównywać PRZED vs PO (nie oceniać > 6/10 na pojedynczym pliku demo) i dopuścić zmianę dopiero przy ocenie >= 8.5/10 i zerze błędów P0/P1.
5. DOMKNIĘCIE, CEMENTOWANIE I RAPORT (czat + ticket na Discordzie przez `discord_notify_po`):
- sprawdź budowanie i testy instalatora (`cargo check && cargo test` w installer/ + `run_tests.py`), przetestuj na żywo działanie binarnego instalatora/uruchamiaczy na bezpiecznym folderze testowym (i sprawdź wizualnie okno instalatora na zrzucie ekranu jeśli zmienisz GUI), wpisz pełną dokumentację do docs/CEMENTED.md, zaktualizuj docs/DEV_STATE.md, dopisz krótkie 3-4 wyrazowe hasło w .agents/rules/architecture.md (Sekcja 3, limit < 4 000 znaków) oraz odhacz Punkt 20 jako [x] ZAKOŃCZONO w ROADMAP_CEMENTING.md.
- Zakończ chłodnym, realistycznym raportem po polsku (co udowodniono w liczbach, czego NIE dało się przetestować, dokładna checklista manualna krok po kroku dla PO oraz - TYLKO jeśli realnie wzmocni testy - opcjonalna prośba o materiał od PO).
```

</details>

---

<a id="punkt-21"></a>

### 21. ✅ [ZAKOŃCZONO 2026-12-31] Jedna, spójna ścieżka aktualizacji aplikacji i usunięcie powielonych skryptów

> **Status:** ✅ **ZAKOŃCZONO I ZACEMENTOWANO (2026-12-31)**
> **Co zostało naprawione dla użytkownika:**
> - Scalono wszystkie 3 ścieżki aktualizacji w aplikacji (okno powiadomienia o nowej wersji, karta wersji w **Ustawienia -> Ogólne** oraz cicha autoaktualizacja przy starcie) w jedną wspólną usługę (`src/engine/updater_service.py`) z ochroną przed równoczesnym uruchomieniem dwóch aktualizacji, weryfikacją certyfikatów SSL oraz sprawdzaniem składni pobranego skryptu przed uruchomieniem.
> - Wyeliminowano krytyczny błąd nadpisywania plików i pakietów Pythona w trakcie działania programu na Windowsie (zamknięto otwarte zgłoszenie `#035`, zniknęły osierocone foldery `~umpy` i konflikty DLL): aktualizacja najpierw bezpiecznie pobiera i rozpakowuje nową wersję do poczekalni (`--stage-only`) bez dotykania działającej aplikacji, a właściwa podmiana (`--apply-staged --wait-pid`) z kopią bezpieczeństwa i automatycznym wycofaniem w razie błędu wykonuje się dopiero po zamknięciu BadWords (oraz awaryjnie na samym starcie przed załadowaniem bibliotek, w tym z poprawnym wyborem Pythona z `venv` w trybie wbudowanym DaVinci Resolve).
> - Dodano przycisk **Uruchom ponownie i zainstaluj** w oknie aktualizacji (bez dublowania `Anuluj` i `Zamknij`, z poszanowaniem okna niezapisanych zmian projektu), naprawiono przycisk **Nie powiadamiaj mnie więcej** (faktycznie zapisuje wyłączenie powiadomień zamiast działać jak zwykłe Anuluj), skrócono status gotowej aktualizacji na karcie w Ustawieniach (zero ucinania tekstu) oraz dopisano odświeżanie `BadWords Bridge.lua` dla darmowego DaVinci Resolve 21.1+ i tłumaczenie chińskie (`zh`) w dialogu migracji v4.
> - Usunięto wszystkie 6 martwych, powielonych skryptów aktualizujących (`updaters/`, `setupfiles/legacy/`, `setupfiles/update-*.{bat,sh}`) oraz ochroniono poczekalnię aktualizacji przed 24-godzinnym sprzątaniem folderu `temp/`.
> **Gdzie opisano szczegóły i testy:** `docs/CEMENTED.md` (Sekcja 32), `docs/DEV_STATE.md`, testy regresyjne i pełny przebieg dwuetapowy w `tests/test_point21_unified_updater_and_staged_handoff.py` (`16/16 PASS` w `1.97s`, R1 pełny zestaw 76 modułów + R2 zestaw 9-modułowy `121/121 PASS` + 6 sprawdzonych zrzutów PNG + weryfikacja `Gemini Neon High` `9.3/10 PASS`).

<details>
<summary>Archiwalny prompt zrealizowanego punktu 21 (punkt zamknięty - nie uruchamiaj ponownie)</summary>

```text
Zrealizuj autonomicznie (workflow autonomous-delivery) punkt 21 planu cementowania (przekalibrowany po stabilizacji S6A/S6B, w której wdrożono już obsługę Beta/Pre-release i migrację ASR v2): Ujednolicenie całego systemu aktualizacji aplikacji w jeden mechanizm, bezpieczna podmiana plików na działającym Windows oraz posprzątanie powielonych skryptów aktualizujących.

TRYB PRACY (domyślny workflow autonomous-delivery):
1. AUDYT (Główny Agent - Gemini Neon High, tylko do odczytu): Przeanalizuj dokładnie te pliki i foldery:
   - setupfiles/updater.py
   - src/gui/dialogs/update_dialog.py
   - src/gui/dialogs/v4_migration_dialog.py
   - automatyczne sprawdzanie i ciche aktualizacje w src/main.py oraz src/gui/main_window.py
   - wbudowany przycisk i kod aktualizacji w src/gui/dialogs/settings_dialog.py
   - setupfiles/update-windows.bat, setupfiles/update-linux.sh, setupfiles/update-mac.sh, setupfiles/legacy/, oraz cały folder updaters/
   - raport/raport.md (zgłoszenie testera po aktualizacji z wersji 3 do 4).
   Sprawdź wyłącznie bezpośrednie powiązania, wywołania i miejsca styku z wymienionymi wyżej plikami w pozostałych częściach projektu oraz w .github/workflows/ (nie czytaj niepowiązanych plików w całości, żeby nie marnować limitów).
2. WERYFIKACJA SYSTEMOWA I KRAWĘDZIOWA: Sprawdź spójność między Windows, Linux i macOS (zachowując w 100% obsługę kanału Beta/Pre-release z S6B, zabezpieczenie przy wyłączonej samoaktualizacji z Punktu 4, odświeżenie skryptów Resolve 21.1+ oraz bezpieczną podmianę bez blokad DLL na Windows).
3. AUTONOMIA I ESKALACJA: W ~95% standardowych decyzji wybierz samodzielnie najbezpieczniejsze rozwiązanie zgodne z zasadami BadWords i przejdź od razu do wdrożenia. Zatrzymaj się i zapytaj PO (przez narzędzie MCP `discord_ask_po` w otwartym tickecie na Discordzie) TYLKO w ostateczności (ryzyko utraty kompatybilności wstecznej / danych użytkownika, usuwanie działającego obejścia bez zamiennika lub skrajnie różne wizje UX).
4. WDROŻENIE + CHŁODNA WERYFIKACJA (pętla jakości, maks. 3 rundy):
   - Przekaż konkretny plan wdrożeniowy do subagenta w czystym kontekście (`invoke_subagent`, dobierz `Gemini Hydrogen (Medium)` dla prostych zmian lub `Gemini Hydrogen (High)` dla złożonych).
   - Po wdrożeniu ZAWSZE uruchom zupełnie nowego, chłodnego i sceptycznego Weryfikatora w czystym kontekście (model: Gemini Neon (High) (updater, bezpieczna podmiana plików na Windows, kanał Beta, zamknięcie raportu #032)) - ma szukać regresji i luk, porównywać PRZED vs PO (nie oceniać > 6/10 na pojedynczym pliku demo) i dopuścić zmianę dopiero przy ocenie >= 8.5/10 i zerze błędów P0/P1.
5. DOMKNIĘCIE, CEMENTOWANIE I RAPORT (czat + ticket na Discordzie przez `discord_notify_po`):
- napisz testy sprawdzania wersji i aktualizacji (tests/ + run_tests.py), przetestuj na żywo ścieżkę sprawdzania nowej wersji i dialogów aktualizacji/migracji, wygeneruj i obejrzyj zrzuty ekranu okien aktualizacji i migracji v4, wpisz pełną dokumentację do docs/CEMENTED.md, zaktualizuj docs/DEV_STATE.md, dopisz krótkie 3-4 wyrazowe hasło w .agents/rules/architecture.md (Sekcja 3, limit < 4 000 znaków) oraz odhacz Punkt 21 jako [x] ZAKOŃCZONO w ROADMAP_CEMENTING.md.
- Zakończ chłodnym, realistycznym raportem po polsku (co udowodniono w liczbach, czego NIE dało się przetestować, dokładna checklista manualna krok po kroku dla PO oraz - TYLKO jeśli realnie wzmocni testy - opcjonalna prośba o materiał od PO).
```


</details>
---

<a id="punkt-22"></a>

### 22. ✅ [ZAKOŃCZONO 2026-12-31] Telemetria, zgłaszanie błędów z logami oraz automatyczne testy i kontrola wydań CI

> **Status:** ✅ **ZAKOŃCZONO I ZACEMENTOWANO (2026-12-31)**
> **Co zostało naprawione dla użytkownika:**
> - Wydzielono anonimową telemetrię (`src/engine/telemetry_service.py`) oraz pakowanie zgłoszeń wsparcia i otwieranie folderu logów (`src/engine/support_service.py`) z ciężkich modułów preferencji i okna Ustawień, zachowując lekką wysyłkę bez zewnętrznych bibliotek sieciowych i weryfikację certyfikatów TLS.
> - Naprawiono wyciek prywatności w oczyszczaniu logów i raportów błędów (`sanitize_crash_text`): adresy e-mail i linki webhooków są teraz usuwane przed zamianą nazw kont systemowych, dzięki czemu domena e-mail użytkownika nigdy nie wycieka nawet gdy początek adresu pokrywa się z nazwą konta w Windows/Linux/macOS; dopracowano też podpowiedź ścieżki logu przy instalacjach tylko do odczytu (`Program Files`).
> - Naprawiono obsługę zrzutów ekranu wklejanych przez `Ctrl+V` w **Ustawienia -> Wsparcie**: zamknięcie i ponowne otwarcie Ustawień albo nieudana wysyłka nie usuwają już roboczych zrzutów z dysku, pliki są chronione w trakcie wysyłki i bezpiecznie sprzątane dopiero po udanej wysyłce, ręcznym usunięciu lub zamknięciu aplikacji; poprawiono też otwieranie pliku/folderu logów między Windows, macOS i Linux (z bezpiecznym przejściem na folder nadrzędny, gdy log jeszcze nie powstał).
> - Uszczelniono okna zgód prywatności (`TelemetryPopup`, `CrashReportConsentDialog`): zablokowano opóźnione wywołanie timera po szybkim zamknięciu okna `X`, dodano dopasowanie szerokości do węższych ekranów przy dużym skalowaniu oraz natychmiastowe odświeżenie języka głównego okna po zmianie języka w oknie pierwszego uruchomienia; naprawiono także telemetrię (blokada wysyłki w trybie roboczym DEV, poprawne rozpoznawanie napisów `"false"`/`"0"` dla geolokalizacji oraz zapis znacznika nowej instalacji dopiero po udanym potwierdzeniu HTTP 200).
> - Naprawiono dawny błąd izolacji pre-downloadu Silero VAD w `setupfiles/asr_sync.py` (który wcześniej powodował jedyny błąd `test_s6a::test_08`), dzięki czemu pełny zestaw 77 modułów testowych przechodzi w **100% (77/77)**, oraz dodano pełną, wieloplatformową bramkę CI na GitHub Actions (`.github/workflows/app_ci.yml` dla Linux, Windows i macOS) pilnującą po każdym commicie składni Pythona 3.8 przy starcie, spójności 11 języków, synchronizacji dokumentacji i całego zestawu testów aplikacji wraz z ASR v2.
> **Gdzie opisano szczegóły i testy:** `docs/CEMENTED.md` (Sekcja 33), `docs/DEV_STATE.md`, testy w `tests/test_point22_telemetry_support_and_ci_gate.py` (`16/16 PASS` w `3.07s`, R1 pełny zestaw **77/77, 733/733 PASS** + R2 zestaw 9-modułowy **114/114 PASS** + 7 sprawdzonych zrzutów PNG + weryfikacja `Gemini Neon High` **`9.4/10 PASS`**).

<details>
<summary>Archiwalny prompt zrealizowanego punktu 22 (punkt zamknięty - nie uruchamiaj ponownie)</summary>

```text
Zrealizuj autonomicznie (workflow autonomous-delivery) punkt 22 planu cementowania: Zgoda na telemetrię, wysyłanie zgłoszeń błędów, główny system testów oraz automatyczne testy na GitHubie (w tym testy aplikacji, ASR v2 i kontrola wydań).

TRYB PRACY (domyślny workflow autonomous-delivery):
1. AUDYT (Główny Agent - Gemini Neon High, tylko do odczytu): Przeanalizuj dokładnie te pliki i foldery:
   - src/gui/dialogs/telemetry_popup.py
   - wysyłanie telemetrii w src/engine/preferences.py i wywołanie w src/gui/main_window.py
   - zakładka wsparcia i zgłaszania błędów (w tym pakowanie logów i zrzutów ekranu) w src/gui/dialogs/settings_dialog.py
   - run_tests.py i cały folder tests/
   - .github/workflows/build-installer.yml, .github/workflows/installer_test.yml oraz .github/workflows/sync-website.yml
   - przejrzyj przez `gh issue list --state open`, czy zostały jeszcze jakiekolwiek otwarte zgłoszenia wymagające podpięcia do automatyzacji testów lub zamknięcia.
   Sprawdź wyłącznie bezpośrednie powiązania, wywołania i miejsca styku z wymienionymi wyżej plikami w pozostałych częściach projektu (nie czytaj niepowiązanych plików w całości, żeby nie marnować limitów).
2. WERYFIKACJA SYSTEMOWA I KRAWĘDZIOWA: Sprawdź spójność między Windows, Linux i macOS (otwieranie folderu z logami na każdym systemie, działanie bez dodatkowych bibliotek sieciowych i certyfikatów, zgodność komunikatów telemetrii we wszystkich językach bez emoji).
3. AUTONOMIA I ESKALACJA: W ~95% standardowych decyzji wybierz samodzielnie najbezpieczniejsze rozwiązanie zgodne z zasadami BadWords i przejdź od razu do wdrożenia. Zatrzymaj się i zapytaj PO (przez narzędzie MCP `discord_ask_po` w otwartym tickecie na Discordzie) TYLKO w ostateczności (ryzyko utraty kompatybilności wstecznej / danych użytkownika, usuwanie działającego obejścia bez zamiennika lub skrajnie różne wizje UX).
4. WDROŻENIE + CHŁODNA WERYFIKACJA (pętla jakości, maks. 3 rundy):
   - Przekaż konkretny plan wdrożeniowy do subagenta w czystym kontekście (`invoke_subagent`, dobierz `Gemini Hydrogen (Medium)` dla prostych zmian lub `Gemini Hydrogen (High)` dla złożonych).
   - Po wdrożeniu ZAWSZE uruchom zupełnie nowego, chłodnego i sceptycznego Weryfikatora w czystym kontekście (model: Gemini Hydrogen (High)) - ma szukać regresji i luk, porównywać PRZED vs PO (nie oceniać > 6/10 na pojedynczym pliku demo) i dopuścić zmianę dopiero przy ocenie >= 8.5/10 i zerze błędów P0/P1.
5. DOMKNIĘCIE, CEMENTOWANIE I RAPORT (czat + ticket na Discordzie przez `discord_notify_po`):
- uzupełnij testy (tests/ + run_tests.py), przetestuj na żywo pakowanie raportu i jego format wysyłki (oraz otwieranie logów), wygeneruj i obejrzyj zrzuty ekranu okna telemetrii i wsparcia, wpisz pełną dokumentację do docs/CEMENTED.md, zaktualizuj docs/DEV_STATE.md, dopisz krótkie 3-4 wyrazowe hasło w .agents/rules/architecture.md (Sekcja 3, limit < 4 000 znaków) oraz odhacz Punkt 22 jako [x] ZAKOŃCZONO w ROADMAP_CEMENTING.md.
- Zakończ chłodnym, realistycznym raportem po polsku (co udowodniono w liczbach, czego NIE dało się przetestować, dokładna checklista manualna krok po kroku dla PO oraz - TYLKO jeśli realnie wzmocni testy - opcjonalna prośba o materiał od PO).
```

</details>

---

## Wskazówka końcowa dotycząca kolejności pracy

- **Aktualna kolejność prac (po zamknięciu `4.2.3` oraz Etapów 1 i 2 - Punkty 1-9 ✅):**
  - **Szybkie odchudzenie rdzenia i zamknięcie `#20`:** [10A](#punkt-10a) -> [12B](#punkt-12b) -> [10B](#punkt-10b) -> [10C](#punkt-10c)
  - **Reszta Etapu 3 (ekrany, edytor, odtwarzacz, ustawienia):** [11](#punkt-11) -> [12A](#punkt-12a) -> [13](#punkt-13) -> [14](#punkt-14) -> [15](#punkt-15)
  - **Etap 4 (DaVinci Resolve + `#23`, montaż, eksport, zapis `.bws`):** [16](#punkt-16) -> [17](#punkt-17) -> [18](#punkt-18) -> [19](#punkt-19)
  - **Etap 5 (instalator, aktualizacje + `#032`, telemetria i CI):** [20](#punkt-20) -> [21](#punkt-21) -> [22](#punkt-22)
- **Zasada jednego punktu na sesję:** Nie łącz dwóch punktów w jednej rozmowie (wystarczy napisać w nowym czacie `Zrób Punkt XX z ROADMAP_CEMENTING.md` albo wkleić gotowy prompt). Na koniec sesji agent w trybie `autonomous-delivery` pilnuje, żeby:
  1. świeży, sceptyczny Weryfikator sprawdził kod i wyniki PRZED vs PO (w tym zrzuty PNG dla zmian UI i VMs `badwords-win11`/`badwords-linux-kde` dla zmian OS/instalatora),
  2. na Discordzie wpadł osobny kanał-ticket z podsumowaniem, uczciwą listą rzeczy niesprawdzonych i dokładną checklistą manualną po polsku,
  3. zostały zaktualizowane `docs/CEMENTED.md`, `docs/DEV_STATE.md`, `.agents/rules/architecture.md` (Sekcja 3, `< 4 000` znaków) oraz odhaczony punkt w tym pliku (`[x]` + `✅ ZAKOŃCZONO`).
