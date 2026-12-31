# Instrukcja testowa po zakończeniu cementowania BadWords (`ROADMAP_CEMENTING.md`)

> **Cel dokumentu:** Kompletny przewodnik weryfikacji dla Product Ownera po domknięciu wszystkich 22 z 22 punktów planu cementowania (`ROADMAP_CEMENTING.md`). Zawiera pełne zestawienie zmian wprowadzonych od ostatniego wydania **`4.2.5`**, uczciwe rozdzielenie tego, co zostało już udowodnione testami automatycznymi, od tego, co wymaga Twoich oczu, uszu i realnego sprzętu, oraz plan przejścia do kolejnego wydania i dalszego rozwoju funkcji BadWords.
>
> **Stan na komputerze głównym (`workstation`):** Repozytorium `/mnt/dump/BadWords` oraz Twoja lokalna instalacja `/mnt/dump/BadWords FILES/` zostały zsynchronizowane z najnowszą zacementowaną wersją. Po włączeniu PC możesz od razu uruchomić BadWords ze zwykłej ikony aplikacji i przejść przez poniższe scenariusze bez dotykania terminala.

---

## Spis treści

1. [Gdzie jesteśmy po zamknięciu wszystkich 22 punktów](#gdzie-jestesmy)
2. [Co dokładnie zmieniło się od wersji 4.2.5 (Punkty 16-22)](#zmiany-od-425)
3. [Co zostało już sprawdzone automatycznie, a czego maszyna nie sprawdzi za Ciebie](#automatyka-vs-reczne)
4. [Checklista testów ręcznych krok po kroku](#checklista-testow)
   - [Blok A - DaVinci Resolve: łączność, mostek i montaż osi czasu (15 min)](#blok-a)
   - [Blok B - Eksport bez Resolve i nowe bezpośrednie cięcie FFmpeg (15 min)](#blok-b)
   - [Blok C - Projekty .bws, autozapis, odzyskiwanie i niezapisane zmiany (15 min)](#blok-c)
   - [Blok D - Telemetria, okno Wsparcia i prywatność logów (10 min)](#blok-d)
   - [Blok E - Instalator i dwuetapowa aktualizacja na VM Windows 11, Linux KDE i macOS (25 min)](#blok-e)
   - [Blok F - Szybki przegląd regresji z wcześniejszych etapów 1-3 (10 min)](#blok-f)
5. [Co robimy po testach - przejście do wydania i dalszego rozwoju BadWords](#co-dalej)

---

<a id="gdzie-jestesmy"></a>

## 1. Gdzie jesteśmy po zamknięciu wszystkich 22 punktów

Wszystkie 5 etapów planu cementowania (`ROADMAP_CEMENTING.md`) zostało zamkniętych i opisanych w `docs/CEMENTED.md` (Sekcje 1-33):

- **Etap 1 (Punkty 1-4 - wydane w 4.1.0-4.1.2):** szybki start aplikacji i izolacja środowiska Pythona, rozdzielenie trybu roboczego od instalacji użytkownika, okna bez ramki i płynność VSync, 11 języków bez emoji i odporność na jasne motywy systemu.
- **Etap 2 (Punkty 5-9 - wydane w 4.2.0-4.2.4):** wyszukiwanie FFmpeg i osobny tor wykrywania ciszy `P10/P85` z Auto-progiem, wspólne wykrywanie sprzętu AI (CUDA / Vulkan / Apple Silicon MLX / CPU) z bezpiecznym powrotem na procesor, stałe moduły ASR v2 z anulowaniem i pracą offline, silnik wykrywania powtórek v6.1 bez list słów na sztywno oraz wczytywanie scenariuszy DOCX/PDF/TXT z porównaniem v2.5 i dopracowanym widokiem Side-by-Side.
- **Etap 3 (Punkty 10A-15 - wydane w 4.2.4-4.2.5):** odchudzenie głównego okna, ekran powitalny i Szybka Cisza, płótno transkrypcji z edycją inline i ukrywanymi słowami, przyspieszenie wielogodzinnych projektów (`#20`), dolny odtwarzacz z omijaniem cięć i głośnością do 150%, oś NLE wykresu fali ze strumieniowym wczytywaniem i suwakami ciszy bez zapisu na dysk oraz rozbicie okna Ustawień na moduły.
- **Etap 4 i Etap 5 (Punkty 16-22 - NOWE zmiany po wersji `4.2.5`, jeszcze niewydane publicznie):** pełne uporządkowanie DaVinci Resolve, matematyki klatkowej i montażu XML/DRT, eksportu bez Resolve i bezpośredniego cięcia FFmpeg, zapisu projektów `.bws` z ochroną niezapisanych zmian, instalatora Rust z paczką macOS Universal2, jednolitej dwuetapowej aktualizacji po zamknięciu programu oraz telemetrii, wsparcia i 3-systemowej bramki testowej CI.

W folderze `raport/open/` nie ma obecnie ani jednego otwartego zgłoszenia awarii (wszystkie raporty włącznie z `#032`, `#033`, `#034` i `#035` zostały rozwiązane i przeniesione do `raport/resolved/`). Na GitHubie pozostało wyłącznie jedno otwarte zgłoszenie: `#8` (pomysł nowej funkcji nieliniowego dopasowania scenariusza).

---

<a id="zmiany-od-425"></a>

## 2. Co dokładnie zmieniło się od wersji 4.2.5 (Punkty 16-22)

Ostatnie opublikowane wydanie to **`4.2.5`**. Poniżej znajduje się pełna lista rzeczy, które zostały przebudowane, naprawione lub dodane od tamtej pory i czekają na Twoje sprawdzenie przed kolejnym wydaniem:

### 1. Łączność z DaVinci Resolve, mostek Free 21.1+ i praca bez Resolve (Punkt 16)
- Gigantyczny plik obsługi DaVinci Resolve (ponad 5 400 linii) został rozbity na 4 mniejsze, wyspecjalizowane moduły, dzięki czemu przyszłe poprawki nie będą już psuć sąsiednich funkcji.
- Naprawiono ukryty błąd w wykrywaniu wielościeżkowych nagrań (np. OBS z osobną ścieżką gry i mikrofonu) dla szybkiego trybu Direct Audio - program nie próbuje już analizować niewłaściwej ścieżki, tylko bezpiecznie przełącza się na render z Resolve.
- Uporządkowano kolejkę skoków głowicy i zmiany osi czasu (program nie miesza kolejności po szybkich kliknięciach i nie blokuje zamykania) oraz czyszczenie starych danych projektu po rozłączeniu z Resolve.
- Uszczelniono pracę w trybie całkowicie bez Resolve (zero zbędnych prób połączenia przy starcie), dodano wykrywanie instalacji Linuksa w `/home/resolve`, poprawiono polskie znaki i znaki specjalne w mostku Lua 5.1, krótkie ścieżki Windowsa 8.3 w instalatorze Rust oraz ochronę mostka w DaVinci Resolve z Mac App Store.

### 2. Dokładność klatkowa i montaż osi czasu w Resolve - XML vs DRT (Punkt 17)
- Całą matematykę klatek, ułamkowych klatkaży NTSC (`23.976`, `29.97`, `47.952`, `59.94`, `119.88`), kodów czasowych Drop-Frame (`;`) i Non-Drop Frame (`:`) oraz mapowania kolorów zebrano w jednym wspólnym miejscu. Usunięto rozjazdy kodu czasowego (koniec z błędnym `:24`, błędnym przesunięciem o 86 klatek przy `01:00:00:00` w 23.976 i niepoprawnymi bazami czasu `23`/`29`/`59` w FCP7 XML).
- W trybie DRT usunięto powolne przesuwanie się cięć o 1 klatkę na ułamkowych klatkażach i naprawiono odnajdywanie osi z polskimi lub specjalnymi znakami (`&`, `<`, `>`). Pliki wymiany w tle mają teraz bezpieczne nazwy ASCII, a sama oś w Resolve zachowuje Twoją pełną polską nazwę.
- W trybie FCP7 XML naprawiono obsługę osi z przejściami (crossfade / cross-dissolve) oraz klipami ze zmianą prędkości (np. 0.5x / 2x) - sąsiednie klipy nie znikają już, nie dostają ujemnego początku i zachowują proporcje prędkości.
- Wyrównano nakładanie kolorów klipów po imporcie między wszystkimi trzema drogami (Studio, mostek Pythona, mostek Lua): zawężenie tolerancji do `+-1` klatki sprawiło, że krótkie 2-klatkowe normalne klipy stojące obok czerwonego cięcia nie dostają już przypadkowego koloru.
- Montaż pobiera teraz klatkaż i czas startowy właściwej osi nawet wtedy, gdy w międzyczasie przełączyłeś się w Resolve na inną oś czasu.

### 3. Eksport bez DaVinci Resolve i NOWE bezpośrednie cięcie FFmpeg (Punkt 18)
- Cały eksport w trybie plikowym (FCP7 XML, FCPXML 1.8, OTIO, EDL, konwersja `.ogg`/`.opus`/`.wma` -> `.wav` i cięcie FFmpeg) został wydzielony i podpięty pod jedną wspólną matematykę klatek, z twardą gwarancją wskazywania oryginalnych plików źródłowych (nigdy podglądowych proxy 360p).
- **Nowość widoczna w UI:** w oknie **Eksportuj oś czasu** pojawiła się 5. opcja - **Bezpośrednie cięcie wideo (.mp4)** (lub **Bezpośrednie cięcie audio (.wav)** dla samych nagrań dźwiękowych). Renderuje gotowy pocięty plik prosto przez FFmpeg, radzi sobie z wieloma klipami o różnych klatkażach i rozdzielczościach, niemymi przebitkami B-roll, pokazuje pasek postępu `%` i pozwala przerwać render przyciskiem **Anuluj**.
- Naprawiono błędy w 4 formatach NLE: zgodność nagłówka `DROP FRAME` ze średnikiem `;` w EDL dla `29.97`/`59.94` FPS, awarię eksportu OTIO z zainstalowaną biblioteką, powielanie kanałów na pustych ścieżkach A3/A4 w wieloklipowym XML (limit ścieżek podniesiono do 32), obsługę niemych klipów B-roll, brak duplikatów zasobów i pełne luki w FCPXML 1.8 oraz sieciowe ścieżki UNC Windowsa.
- Dopracowano okno Eksportu: usunięto nakładający się systemowy dymek na ikonce `(i)` przy wyborze formatu, dodano czyszczenie niedozwolonych znaków w nazwie pliku, czytelny komunikat przy błędnym folderze zapisu, dynamiczną szerokość przycisku **Eksportuj** (koniec z ucinaniem napisu po polsku) oraz równe przygaszanie nieaktywnych kontrolek przy bezpośrednim cięciu.

### 4. Projekty `.bws`, autozapis, odzyskiwanie po awarii i niezapisane zmiany (Punkt 19)
- Zapis `.bws` v2, śledzenie zmian, odzyskiwanie po awarii i przenoszenie plików wideo między komputerami zebrano w jednym czystym module. Zachowano pełną zgodność ze starymi plikami `.bws` z wersji `4.1.x` (stary plik nie dostaje błędnego przesunięcia czasu i nie włącza niespodziewanie czerwonego cięcia).
- Zapis `.bws`, `.json`, metadanych autozapisu i znacznika czystego wyjścia odbywa się teraz bezpiecznie przez plik tymczasowy z wymuszonym zrzutem na dysk (obsługuje też archiwa powyżej 2 GB), więc nagła utrata prądu nie zniszczy istniejącego zapisu.
- Naprawiono wielorozdziałowe projekty (dźwięk działa po przełączeniu każdego rozdziału), automatyczne odnajdywanie plików wideo skopiowanych obok `.bws` na innym komputerze oraz przywracanie paneli bocznych po anulowaniu lub błędzie importu projektu.
- Autozapis obejmuje teraz zapasową oś `source.xml` dla darmowego DaVinci Resolve 21.1+, pokazuje poprawną nazwę projektu lokalnego wraz z pełną datą i godziną, kliknięcie **Odrzuć** usuwa stary zapis awaryjny na stałe, a sprawdzanie odzyskiwania na starcie nie rozpakowuje ciężkiego archiwum i nie spowalnia uruchamiania.
- **Nowość widoczna w UI:** zamykanie BadWords z niezapisanymi zmianami w projekcie pokazuje teraz 3-przyciskowe okno **Niezapisane zmiany w projekcie** (**Zapisz i wyjdź** / **Wyjdź bez zapisu** / **Anuluj**). Jeśli klikniesz **Zapisz i wyjdź**, ale anulujesz okno wyboru pliku, aplikacja bezpiecznie pozostanie otwarta. Przy eksporcie program sam dopisuje rozszerzenie `.bws`/`.json`.
- Dopracowano też kartę odzyskiwania (działa klawisz `Esc`) oraz okno **Niezapisane Zmiany** w Ustawieniach (czytelne nazwy własnych markerów, skracanie długich promptów z ciemnym dymkiem i pełne mieszczenie przycisków przy skali 150%).

### 5. Instalator Rust, uruchamiacze, awaryjny `setup.py` i paczka macOS Universal2 (Punkt 20)
- Ponad 6 500-liniowy silnik instalatora Rust został podzielony na 6 czytelnych modułów i usunięto martwy skrypt `pe_patcher.py`.
- Dodano twarde blokady przed przypadkowym zniszczeniem danych w opcjach przenoszenia, resetu i odinstalowywania (instalator Rust i `setup.py` nie pozwolą już przenieść folderu w samego siebie albo do własnego podfolderu ani usunąć repozytorium `.git` czy katalogów systemowych).
- Wyrównano wszystkie 3 systemy: na Windowsie instalator Rust respektuje Smart App Control (tworząc skróty przez podpisane `pythonw.exe`), sprząta skróty również z Pulpitu OneDrive i wykrywa DaVinci Resolve na innych dyskach (np. `D:`); na macOS nie wywołuje już natrętnego okna instalacji Xcode Command Line Tools na czystym systemie i zdejmuje kwarantannę Gatekeepera; na Linuksie dodano pełne wsparcie ARM64 i spolszczonych katalogów (`Pulpit`).
- Uszczelniono wszystkie 3 natywne uruchamiacze: na Windowsie awaryjny tryb graficzny odpala się wyłącznie przy błędzie w pierwszych 15 sekundach startu (nigdy po normalnym zamknięciu długiej sesji), a wszystkie 3 systemy zapisują logi w profilu użytkownika, jeśli folder instalacji jest tylko do odczytu.
- Awaryjny `setup.py` został jasno utrzymany jako oficjalny instalator terminalowy (potrzebny m.in. pod Windows 11 Smart App Control). W GitHub Actions paczka `badwords-setup-macos` buduje się teraz jako prawdziwy plik **Universal2** (`arm64` + `x86_64`), a CI uruchamia także 48 testów jednostkowych Rust.

### 6. Jedna, spójna dwuetapowa aktualizacja i naprawa awarii `#035` (Punkt 21)
- Wszystkie 3 miejsca aktualizacji w aplikacji (okno powiadomienia o nowej wersji, karta wersji w **Ustawienia -> Ogólne** i cicha autoaktualizacja na starcie) korzystają teraz z jednej wspólnej usługi z ochroną przed podwójnym uruchomieniem, weryfikacją TLS i kontrolą składni pobranego skryptu. Usunięto 6 starych, powielonych skryptów aktualizujących.
- **Koniec z błędami nadpisywania działającej aplikacji na Windowsie (naprawa `#035`):** aktualizacja działa teraz w dwóch etapach. Najpierw pobiera i rozpakowuje nową wersję do poczekalni w tle (bez dotykania działającego programu ani bibliotek w `venv`), a właściwa podmiana z kopią bezpieczeństwa, automatycznym wycofaniem w razie błędu i czyszczeniem starych śmieci `~umpy` wykonuje się dopiero po zamknięciu BadWords (lub awaryjnie przy kolejnym uruchomieniu, zanim program załaduje biblioteki).
- **Zmiany w oknach aktualizacji:** po pobraniu w oknie nowej wersji pojawia się przycisk **Uruchom ponownie i zainstaluj** (który szanuje ochronę niezapisanych zmian projektu), zniknął zbędny zdublowany przycisk Anuluj, przycisk **Nie powiadamiaj mnie więcej** faktycznie zapisuje wyłączenie powiadomień i autoaktualizacji, a karta wersji w **Ustawienia -> Ogólne** wyświetla krótki, nieucinany status `Zaktualizowano - uruchom ponownie, aby zastosować` z dymkiem podpowiedzi. Przy aktualizacji odświeżany jest teraz również `BadWords Bridge.lua` dla darmowego DaVinci Resolve 21.1+.

### 7. Telemetria, prywatność raportów błędów, Wsparcie i 3-systemowe CI (Punkt 22)
- Wydzielono anonimową telemetrię i pakowanie zgłoszeń wsparcia do osobnych lekkich modułów.
- **Ważna poprawka prywatności:** w oczyszczaniu logów i raportów błędów adresy e-mail i linki webhooków są teraz usuwane przed zamianą nazwy użytkownika systemu - dzięki temu domena e-mail nigdy nie wycieka, nawet gdy początek adresu pokrywa się z nazwą Twojego konta.
- Naprawiono zrzuty ekranu wklejane przez `Ctrl+V` w **Ustawienia -> Wsparcie & Zgłoszenia**: zamknięcie i ponowne otwarcie okna Ustawień albo nieudana wysyłka nie kasują już roboczych zrzutów, a przyciski **Otwórz plik logów** / **Otwórz folder** bezpiecznie otwierają folder nadrzędny, jeśli log jeszcze nie powstał.
- Uszczelniono okna zgód pierwszego uruchomienia (bezpieczne szybkie zamknięcie `X`, dopasowanie na węższych ekranach i natychmiastowa zmiana języka okna głównego po wybraniu języka w oknie zgody) oraz telemetrię (blokada wysyłki w trybie roboczym DEV i zapis znacznika nowej instalacji dopiero po potwierdzeniu odbioru).
- Dodano pełną bramkę CI na GitHub Actions (`BadWords App CI & Release Gate`), która po każdym commicie sprawdza aplikację jednocześnie na **Linux, Windows i macOS** (składnia startowa Python 3.8, spójność 11 języków na 888 kluczach, brak emoji i długich myślników, import GUI oraz wszystkie 77 modułów testowych).

---

<a id="automatyka-vs-reczne"></a>

## 3. Co zostało już sprawdzone automatycznie, a czego maszyna nie sprawdzi za Ciebie

### Co mamy już udowodnione automatycznie
- **Pełny pakiet testów Pythona (RPi 5):** `77/77` modułów, `733/733` testów zakończonych powodzeniem (w tym naprawiony dawny błąd `test_s6a::test_08` z izolacją Silero VAD).
- **Weryfikacja na Twoim komputerze głównym (`workstation`, x86_64 + NVIDIA GTX 1080 Ti):**
  - Testy jednostkowe instalatora Rust (`cargo test`): **48/48 PASS w 0,53 s** (zero błędów i ostrzeżeń).
  - Testy aplikacji Pythona na x86_64: **76/77** modułów PASS (jedyny niezaliczony test to `test_point16::test_dev_git_checkout_mailbox_isolation`, ponieważ na prawdziwej maszynie z zainstalowanym DaVinci Resolve w systemie istnieje realny plik `Fusion.prefs` z zapisaną ścieżką mostka - sama aplikacja zachowała się poprawnie; dodatkowo wychwyciliśmy i od razu naprawiliśmy nadpisanie skrótu `~/.local/bin/badwords` przez test `test_point21`).
  - Synchronizacja lokalnej kopii `/mnt/dump/BadWords FILES/` + weryfikacja importu wszystkich nowych modułów z Punktów 16-22 przez wbudowane `venv`: **PASS**.
- **Spójność tłumaczeń i zasobów:** wszystkie 11 języków mają po **888** identycznych kluczy, zero długich myślników, zero emotikon tekstowych, zgodność dokumentacji `scripts/build_website_docs.py --check` PASS, zrzuty ekranu kluczowych okien z Punktów 16-22 obejrzane i zatwierdzone przez niezależnych Weryfikatorów QA (`9.3/10` - `9.6/10`).
- **GitHub Actions CI:** dla najnowszego commitu (Punkt 22) zadania `BadWords App CI & Release Gate`, `Build Installer Binaries` i `Deep Automated Installer Test` zostały zakolejkowane na serwerach GitHuba (poprzedni commit z Punktu 21 zakończył się na zielono w `Deep Automated Installer Test` i `Build Installer Binaries`). Przed wydaniem warto rzucić okiem w zakładce Actions na GitHubie, czy wszystkie 3 systemy zaświeciły się na zielono.

### Czego automatyka NIE potrafi w 100% zweryfikować (dlatego potrzebna jest poniższa checklista)
1. **Żywy DaVinci Resolve (Free 21.1+ / 21.2+ oraz Studio):** realne połączenie przez mostek Lua i natywne API, fizyczny import wygenerowanych plików XML i DRT na prawdziwą oś, wygląd przejść/klipów 2x i kolorów klipów w samym Resolve.
2. **Prawdziwy system Windows 11 (`badwords-win11` VM lub fizyczny Windows):** prawdziwe blokady plików DLL podczas dwuetapowej aktualizacji po zamknięciu programu, zachowanie Windows Defendera / SmartScreen / Smart App Control oraz skróty na Pulpicie OneDrive.
3. **Prawdziwy macOS (Apple Silicon i Intel):** działanie nowej paczki Universal2, brak okna Xcode CLT na czystym Macu, Gatekeeper i mostek Resolve z Mac App Store.
4. **Odbiór ludzkim uchem i okiem:** realna synchronizacja ust z dźwiękiem w nowym bezpośrednim eksporcie `.mp4` z FFmpeg, płynność przewijania i omijania cięć na żywym monitorze 180 Hz oraz fizyczne odłączanie i podłączanie słuchawek.

---

<a id="checklista-testow"></a>

## 4. Checklista testów ręcznych krok po kroku

> **Wskazówka praktyczna:** Jeśli chcesz zrobić testy szybko, zacznij od **Bloków A, B i C** (ok. 45 min - to najważniejsze nowości i zmiany w rdzeniu od `4.2.5`). **Bloki D, E i F** możesz zrobić w drugiej turze albo tuż przed kliknięciem wydania kolejnej wersji.
>
> **Gotowe próbki na Twoim komputerze (`workstation`):** W folderze `/mnt/dump/BadWords/.dev_workspace/` masz już gotowe materiały do szybkich prób: `mockup_assets/demo.bws` oraz `asr_samples/` (`test_pl.ogg`, `test_eng.ogg`, `eng.wav`).

---

<a id="blok-a"></a>

### Blok A - DaVinci Resolve: łączność, mostek i montaż osi czasu (ok. 15 min)

- [ ] **A1. Uruchomienie bez DaVinci Resolve (izolacja trybu samodzielnego - Punkt 16):**
  Upewnij się, że DaVinci Resolve jest zamknięty. Uruchom BadWords z ikony na pulpicie lub w menu.
  *Oczekiwany efekt:* Okno powitalne otwiera się od razu bez zacięcia, nic nie próbuje się na siłę łączyć w nieskończoność, a zamknięcie okna `X` kończy program natychmiast (bez wiszących procesów w tle).
- [ ] **A2. Połączenie z żywym DaVinci Resolve (Studio lub Free 21.1+ przez mostek Lua - Punkt 16):**
  Otwórz projekt w DaVinci Resolve (w wersji Free uruchom najpierw `Workspace -> Scripts -> BadWords Bridge`), a potem uruchom BadWords (sprawdź zarówno start z ikony, jak i uruchomienie ze środka `Workspace -> Scripts -> BadWords` jeśli używasz Studio).
  *Oczekiwany efekt:* BadWords wykrywa otwarty projekt i listę osi czasu. Jeśli zamkniesz DaVinci Resolve w trakcie pracy i odświeżysz połączenie, stary projekt i stara nazwa osi znikają czysto (nie zostają stare dane z poprzedniej sesji).
- [ ] **A3. Szybkie przeskoki po słowach i zmiana osi (Punkt 16):**
  Po analizie osi poklikaj szybko kilkanaście słów w transkrypcie, a potem przełącz oś w Resolve. Na koniec zamknij BadWords.
  *Oczekiwany efekt:* Głowica w Resolve nadąża bez blokowania okna, kolejność operacji się nie rozjeżdża, a zamykanie BadWords przebiega natychmiast bez zwiechy.
- [ ] **A4. Oś z nagraniem wielościeżkowym (np. OBS: 2 ścieżki audio - Punkt 16):**
  Wrzuć na oś w Resolve klip z więcej niż jedną ścieżką audio (np. nagranie ekranu z osobnym torem mikrofonu i gry) i uruchom analizę.
  *Oczekiwany efekt:* BadWords wykrywa wielościeżkowość i zamiast wyciągać na ślepo złą ścieżkę bezpośrednio z pliku, przechodzi bezpiecznie na render audio z Resolve.
- [ ] **A5. Montaż w Resolve na wymagającej osi - XML i DRT (Punkt 17):**
  Przygotuj krótką oś testową w **23.976** lub **29.97 FPS** z polską nazwą zawierającą znak specjalny (np. `Test_żółć & cięcia`), dodaj na niej przynajmniej jedno przejście (cross-dissolve/crossfade) oraz jeden klip z przyspieszeniem (np. `200%`), a w BadWords zaznacz kilka krótkich wycięć obok siebie (w tym bardzo krótkie fragmenty 1-2 słowa). Zmontuj oś w trybie **XML**, a jeśli masz Studio, również w trybie **DRT** (przed kliknięciem **Montuj** możesz dla testu kliknąć w Resolve inną, pustą oś czasu).
  *Oczekiwany efekt:*
  - W Resolve pojawia się nowa oś o Twojej pełnej polskiej nazwie (bez krzaków i błędów importu).
  - Żaden klip stojący obok przejścia nie zniknął, klip 200% ma zachowane tempo i synchronizację, a dźwięk stereo 2.0 nie rozbił się na dziwne podwójne ścieżki.
  - Krótkie normalne klipy stojące tuż obok czerwonych cięć NIE dostały przypadkowego czerwonego koloru.
  - Dźwięk i obraz na nowej osi są zsynchronizowane co do klatki (szczególnie pod koniec klipu w 23.976/29.97 FPS).

---

<a id="blok-b"></a>

### Blok B - Eksport bez Resolve i nowe bezpośrednie cięcie FFmpeg (ok. 15 min)

- [ ] **B1. NOWY 5. tryb: Bezpośrednie cięcie wideo (.mp4) - Punkt 18:**
  Przełącz BadWords na tryb plików lokalnych, wrzuć 1 lub 2 klipy wideo (najlepiej 2 różne pliki, np. wideo z mową + krótka niema przebitka B-roll lub inne FPS), wykonaj analizę, zaznacz kilka wycięć i kliknij **Eksportuj oś czasu**. Wybierz z listy **Bezpośrednie cięcie wideo (.mp4)** i uruchom eksport.
  *Oczekiwany efekt:*
  - Wyłączone dla tego trybu opcje (np. konwersja `.ogg` do `.wav`, zachowanie ścieżek NLE) są równo przygaszone.
  - W trakcie renderu widać płynnie rosnący postęp `%`.
  - Wypróbuj raz kliknąć **Anuluj** w połowie renderu: FFmpeg zatrzymuje się niemal od razu, pokazuje się komunikat `Eksport anulowany.` i na dysku nie zostaje zepsuty pół-plik.
  - Przy drugim podejściu pozwól renderowi dojść do 100%, a potem otwórz gotowy `.mp4` w odtwarzaczu: wycięte fragmenty zniknęły, obraz nie ma czarnych klatek ani rozciągniętych proporcji, a dźwięk trafia w ruch ust od początku do końca.
- [ ] **B2. NOWY 5. tryb: Bezpośrednie cięcie audio (.wav) - Punkt 18:**
  Wrzuć sam plik dźwiękowy (np. `.dev_workspace/asr_samples/test_pl.ogg` lub `eng.wav`), wytnij kilka słów i wyeksportuj jako **Bezpośrednie cięcie audio (.wav)**.
  *Oczekiwany efekt:* Lista rozdzielczości wideo jest przygaszona (nie dotyczy audio), a wynikowy plik `.wav` gra czysto z wyciętymi zaznaczonymi fragmentami.
- [ ] **B3. Eksport NLE (FCP7 XML, EDL, FCPXML, OTIO) + plik `.ogg` - Punkt 18:**
  Na pliku `.ogg` (np. `test_pl.ogg`) albo wieloklipowym wideo (w tym z włączonym podglądem proxy 360p) wyeksportuj **FCP7 XML** (oraz **EDL** jeśli masz materiał 29.97 FPS). Zaimportuj wygenerowany XML do DaVinci Resolve (lub innego programu NLE).
  *Oczekiwany efekt:*
  - Plik `.ogg` automatycznie konwertuje się do `.wav` obok XML i otwiera w Resolve bez błędu.
  - Zaimportowane klipy wskazują na oryginalne nagrania z dysku (NIGDY na lekkie proxy 360p!).
  - Przy plikach o różnej liczbie ścieżek audio nie powstają puste powielone kopie na wyższych torach.
- [ ] **B4. Wygląd i walidacja okna Eksportu przy skali 100% i 150% (PL) - Punkt 18:**
  W oknie **Eksportuj oś czasu** (po polsku, przy skali 100% i 150%):
  - Sprawdź czy przycisk **Eksportuj** ma pełny, nieucięty napis i okno mieści się bez pionowego paska przewijania.
  - Najedź myszką na ikonkę `(i)` przy wyborze formatu: powinien pojawić się wyłącznie jeden ciemny dymek BadWords (żadnego drugiego jasnego/systemowego dymka pod spodem).
  - Wpisz w nazwie sekwencji niedozwolone znaki (np. `Odcinek 1/2 : * ?`) albo ręcznie zepsuj ścieżkę folderu na nieistniejącą/niedostępną: program albo bezpiecznie oczyści nazwę, albo pokaże czytelny polski komunikat błędu zamiast się zawiesić.

---

<a id="blok-c"></a>

### Blok C - Projekty `.bws`, autozapis, odzyskiwanie i niezapisane zmiany (ok. 15 min)

- [ ] **C1. Nowa ochrona niezapisanych zmian przy zamykaniu programu - Punkt 19:**
  Otwórz dowolny projekt (np. `demo.bws` albo świeżą analizę) i zaznacz lub edytuj 1 słowo, żeby powstała niezapisana zmiana. Następnie kliknij `X` głównego okna.
  *Oczekiwany efekt:* Pojawia się 3-przyciskowe okno **Niezapisane zmiany w projekcie** z opcjami **Zapisz i wyjdź**, **Wyjdź bez zapisu** oraz **Anuluj**.
  - Test 1: Kliknij **Zapisz i wyjdź**, ale w systemowym oknie wyboru pliku kliknij **Anuluj** - BadWords NIE może się zamknąć (wraca bezpiecznie do edytora).
  - Test 2: Kliknij ponownie `X` -> **Zapisz i wyjdź** i wpisz samą nazwę pliku bez końcówki (np. `moj_test`) - program automatycznie dopisuje `.bws`, zapisuje plik i dopiero potem zamyka aplikację.
- [ ] **C2. Odzyskiwanie po nagłym zamknięciu (awaria / brak prądu) - Punkt 19:**
  Otwórz projekt, zaznacz kilka słów na czerwono, przesuń suwak ciszy, odczekaj ok. 5-10 sekund (żeby zdążył wykonać się autozapis w tle), a następnie zamknij BadWords „na twardo” (np. zabij proces w Monitorze Systemu). Uruchom BadWords ponownie.
  *Oczekiwany efekt:*
  - Na starcie pojawia się ciemna karta odzyskiwania z poprawną nazwą projektu oraz pełną datą i godziną (`RRRR-MM-DD GG:MM:SS`).
  - Przycisk przywracania odzyskuje Twoje dokładnie zaznaczone słowa, ustawienia ciszy i działający dźwięk (a przy próbie wyjścia bez zapisu odzyskany projekt nadal pyta o zapis!).
  - Powtórz krótko test i kliknij **Odrzuć** (albo sprawdź działanie `Esc`): po kolejnym uruchomieniu stara karta odzyskiwania już nie wraca.
- [ ] **C3. Przeniesienie `.bws` z wideo do innego folderu i zgodność ze starymi `.bws` - Punkt 19:**
  Skopiuj zapisany plik `.bws` wraz z jego plikiem wideo do całkiem nowego folderu (albo zmień nazwę starego folderu wideo) i zaimportuj ten `.bws` w BadWords. Jeśli masz na dysku stary plik `.bws` zapisany jeszcze w wersji `4.1.x`, otwórz go również.
  *Oczekiwany efekt:*
  - Program sam odnajduje przeniesiony plik wideo stojący obok `.bws` i nie gubi podglądu ani eksportu.
  - Stary projekt z `4.1.x` otwiera się z poprawną synchronizacją i nie włącza sam z siebie czerwonego cięcia, jeśli wcześniej było wyłączone.
  - Jeśli anulujesz wybór pliku w oknie importu projektu (albo wskażesz uszkodzony/pusty plik), panele boczne edytora wracają na swoje miejsce (nic nie zostaje ukryte ani zablokowane).
- [ ] **C4. Okno `Niezapisane Zmiany` w Ustawieniach (100% i 150% skali) - Punkt 19:**
  Otwórz Ustawienia, zmień nazwę lub kolor własnego markera oraz wpisz długi tekst w polu promptu AI, po czym kliknij zamknięcie Ustawień.
  *Oczekiwany efekt:* W oknie podsumowania zmian widać czytelne nazwy własnych markerów (nie surowy zapis techniczny), długi tekst ładnie się skraca (a po najechaniu pokazuje pełną treść w ciemnym dymku BadWords), a dolne przyciski nie są ucięte nawet przy 150% skali.

---

<a id="blok-d"></a>

### Blok D - Telemetria, okno Wsparcia i prywatność logów (ok. 10 min)

- [ ] **D1. Zrzuty ekranu z `Ctrl+V` w oknie Wsparcia - Punkt 22:**
  Skopiuj dowolny zrzut ekranu do schowka, otwórz **Ustawienia -> Wsparcie & Zgłoszenia** i wklej go przez `Ctrl+V`. Teraz zamknij okno Ustawień (nie wysyłając zgłoszenia) i otwórz je ponownie.
  *Oczekiwany efekt:* Wklejony zrzut ekranu dalej tam jest (nie zniknął po zamknięciu okna) i po kliknięciu miniatury otwiera się normalnie w podglądzie.
- [ ] **D2. Otwieranie logów i prywatność wysłanego zgłoszenia - Punkt 22:**
  W **Ustawienia -> Wsparcie & Zgłoszenia** kliknij **Otwórz plik logów** oraz **Otwórz folder**. Następnie (opcjonalnie) wyślij jedno krótkie testowe zgłoszenie z dopiskiem `TEST PO` i zajrzyj w paczkę `logs.zip`, która przyjdzie na Twój kanał wsparcia.
  *Oczekiwany efekt:*
  - Plik i folder logów otwierają się bez zawieszania BadWords.
  - W wysłanych logach zniknęły nazwy konta, ścieżki użytkownika oraz adresy e-mail (również domena po `@`).
- [ ] **D3. Okno zgód pierwszego uruchomienia (opcjonalnie na czystym profilu lub VM) - Punkt 22:**
  Jeśli przetestujesz czysty start bez `user.json`, zmień język w oknie zgody na telemetrię.
  *Oczekiwany efekt:* Język głównego okna pod spodem przełącza się od razu (bez czekania na restart), okno mieści się na ekranie przy dużym skalowaniu, a szybkie kliknięcie `X` podczas wyłączania zgód nie powoduje błędu.

---

<a id="blok-e"></a>

### Blok E - Instalator i dwuetapowa aktualizacja na VM Windows 11, Linux KDE i macOS (ok. 25 min)

> *Najlepiej wykonać część E1-E2 na Twoich maszynach wirtualnych `badwords-win11` oraz `badwords-linux-kde` - szczególnie test dwuetapowej aktualizacji warto wykonać zaraz po zbudowaniu paczki nowej wersji (albo testowej bety).*

- [ ] **E1. Windows 11 (`badwords-win11` VM lub fizyczny PC z Windows) - Punkty 20 i 21:**
  1. **Świeża instalacja nowym instalatorem** (pobranym z najnowszego zielonego przebiegu `Build Installer Binaries` na GitHub Actions lub z nowej wersji): sprawdź czy nie ma błędu `VCRUNTIME140.dll`, czy skróty pojawiają się na Pulpicie (również OneDrive) i w Menu Start oraz czy aplikacja uruchamia się czysto z ikony.
  2. **Ochrona przed błędnym przeniesieniem:** w instalatorze wybierz opcję przeniesienia instalacji i spróbuj wskazać ten sam folder lub jego podfolder - instalator musi wyświetlić blokadę i niczego nie skasować.
  3. **KLUCZOWY TEST - Dwuetapowa aktualizacja na działającym Windowsie (Punkt 21 / `#035`):** zainstaluj starszą wersję (`4.2.5`) i uruchom aktualizację z okna powiadomienia albo z **Ustawienia -> Ogólne**.
     *Oczekiwany efekt:*
     - Podczas pobierania BadWords nie zacina się i nie rzuca błędów zablokowanych plików DLL.
     - Po pobraniu pojawia się przycisk **Uruchom ponownie i zainstaluj** (w Ustawieniach krótki status `Zaktualizowano - uruchom ponownie, aby zastosować`, nic nie wychodzi poza ramkę).
     - Po kliknięciu **Uruchom ponownie i zainstaluj** (jeśli masz niezapisany projekt - najpierw pyta o zapis!) program zamyka się, w tle podmienia pliki, sprząta ewentualne stare śmieci `~umpy`, odświeża `BadWords Bridge.lua` dla Resolve i sam ponownie otwiera się już w nowej wersji.
  4. **Przycisk `Nie powiadamiaj mnie więcej`:** kliknij go w oknie powiadomienia o nowej wersji, a potem zajrzyj do **Ustawienia -> Ogólne** - przełączniki powiadomień o aktualizacjach i autoaktualizacji powinny być teraz wyłączone.
- [ ] **E2. Czysty Linux (`badwords-linux-kde` VM) - Punkty 20 i 21:**
  Zainstaluj BadWords nowym instalatorem na czystym KDE (z jasnym motywem systemu).
  *Oczekiwany efekt:* Instalacja nie prosi o hasło `sudo`, skrót w menu aplikacji i polecenie `badwords` w terminalu działają poprawnie, a mimo jasnego motywu KDE całe BadWords ma jednolity ciemny motyw bez czarnego tekstu na czarnym tle.
- [ ] **E3. macOS (jeśli masz dostęp do Maca lub testera z Maciem) - Punkt 20:**
  Sprawdź nową paczkę **Universal2** (`badwords-setup-macos`) na Apple Silicon i/lub Intel Macu.
  *Oczekiwany efekt:* Na czystym Macu bez narzędzi deweloperskich nie wyskakuje natrętne okno instalacji Xcode Command Line Tools, aplikacja otwiera się po zdjęciu kwarantanny, a w Resolve Free 21.1+ / Mac App Store mostek Lua łączy się bez błędów.

---

<a id="blok-f"></a>

### Blok F - Szybki przegląd regresji z wcześniejszych etapów 1-3 (ok. 10 min)

Krótka kontrola kluczowych funkcji z `4.2.4`-`4.2.5`, żeby mieć 100% pewności, że refaktory z Punktów 16-22 nie wprowadziły żadnego kroku w tył:

- [ ] **F1. Zmiana skali UI przy podbiciu głośności > 100%:** ustaw suwak głośności w dolnym odtwarzaczu na ok. `140%`, odtwórz na chwilę dźwięk, wejdź w Ustawienia, zmień skalę interfejsu (np. `100% -> 150% -> 100%`) i kliknij **Zastosuj**.
  *Oczekiwany efekt:* Interfejs przebudowuje się czysto bez wyłączenia programu (zero crasha QtMultimedia).
- [ ] **F2. Omijanie cięć i fizyczny hotplug słuchawek:** włącz **Omijaj cięcia**, puść podgląd, zatrzymaj spacją w momencie przeskoku nad czerwonym fragmentem i puść ponownie; odłącz i podłącz słuchawki/interfejs audio.
  *Oczekiwany efekt:* Dźwięk nigdy nie zostaje na stałe wyciszony po pauzie i wraca płynnie na nowo podłączone słuchawki przy zachowanej głośności.
- [ ] **F3. Suwaki ciszy, wielogodzinna płynność i tryb wielojęzyczny (GTX 1080 Ti):** przesuwaj suwaki w panelu Ciszy (płynna reakcja na fali bez chrobotania dysku), zaznacz kilka słów z rzędu na długim projekcie, a w trybie **Wielojęzycznym (Eksperymentalnym)** sprawdź krótką transkrypcję na swojej GTX 1080 Ti (np. `test_pl.ogg` / `test_eng.ogg`).
  *Oczekiwany efekt:* Zaznaczanie i suwaki reagują natychmiast, a tryb wielojęzyczny działa płynnie offline na CUDA bez dodatkowego pobierania.

---

<a id="co-dalej"></a>

## 5. Co robimy po testach - przejście do wydania i dalszego rozwoju BadWords

Gdy odhaczysz powyższe bloki (albo zgłosisz znalezione drobiazgi), mamy czystą, uporządkowaną ścieżkę wyjścia z etapu cementowania do normalnego rozwoju produktu:

1. **Ewentualne poprawki po Twoich testach:** wszystko, co zauważysz podczas klikania, wrzucasz w krótkiej wiadomości na Discordzie - poprawiamy to punktowo, trzymając się już zacementowanych testów i niezmienników.
2. **Szybkie uzupełnienie dokumentacji użytkownika przed wydaniem:** podręcznik w `docs/guide/` i `README.md` jest obecnie na stanie z wersji `4.2.5` - zanim otagujemy kolejne wydanie, dopiszemy do niego krótkie opisy nowości z Punktów 16-22 (5. tryb bezpośredniego cięcia FFmpeg, ochrona niezapisanych zmian przy zamykaniu, dwuetapowa aktualizacja `Uruchom ponownie i zainstaluj`).
3. **Publikacja wydania zamykającego cementowanie (`4.2.6` albo `4.3.0`):** wybierz numer wersji (polecam **`4.2.6`** jako czystą aktualizację stabilizacyjno-jakościową przed dużymi nowościami albo **`4.3.0`**, jeśli chcesz wyraźnie zaznaczyć pełne domknięcie fundamentów i nowy eksport FFmpeg), a następnie odpalimy lokalny panel podglądu wydania (`release-and-website`), żebyś zatwierdził opisy zmian, stronę `badwords.dev` i post na Reddita przed publikacją.
4. **Start nowej fazy rozwoju funkcji (już na twardym fundamencie!):**
   - **Pomysł z notatki `#031`:** nowy, minimalistyczny ekran powitalny z biblioteką ostatnich projektów (automatyczne zapisywanie jak w DaVinci Resolve) i dwukierunkowy most między projektami z Resolve a plikami lokalnymi.
   - **Zgłoszenie GitHub `#8` + lokalny silnik semantyczny ONNX:** nieliniowe dopasowanie scenariusza (wywiady, przestawiane akapity) oraz opcjonalny lokalny model semantyczny (`docs/technical/02-future-semantic-onnx-engine.md`) dla jeszcze mądrzejszego porównywania ze scenariuszem, wykrywania powtórek i wyszukiwania znaczeniowego.
