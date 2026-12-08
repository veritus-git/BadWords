<!--
doc-meta:
  title: DaVinci Resolve (Free 21.1+ & Studio)
  nav_title: 3. DaVinci Resolve (Free 21.1+ & Studio)
  slug: davinci-resolve
  keywords: davinci resolve free 21.1 21.2 bridge lua python studio drt xml ipc mas mac app store
  order: 3
-->

# 3. DaVinci Resolve (Free 21.1+ & Studio)

BadWords adapts automatically to every edition and version of DaVinci Resolve on Windows, macOS (including Mac App Store builds), and Linux:

- **DaVinci Resolve Free 21.1+ / 22+ (Lua Bridge Mode):** Blackmagic Design disabled external Python scripting and scriptable `.drt` exports in Free 21.1+. Open your project in Resolve, run **Workspace -> Scripts -> BadWords Bridge** once per Resolve session, then launch BadWords from your Desktop or Application Menu. BadWords communicates over a fast Lua mailbox bridge and assembles linked **FCP7 XML** timelines.
- **DaVinci Resolve Studio (Any Version):** Launch from inside Resolve (**Workspace -> Scripts -> BadWords**) or directly as a standalone desktop app (in Resolve, set *Preferences -> System -> General -> External scripting using: Local*). When host Python matches BadWords's Python 3.12 environment, embedded mode runs natively in-process; on ABI mismatches (for example Python 3.15), BadWords automatically uses an isolated external process with a Python Bridge fallback.
- **DaVinci Resolve Free 21.0 and Older:** Both embedded execution (**Workspace -> Scripts -> BadWords**) and Bridge Mode work cleanly.

## FCP7 XML (Default) vs Native `.drt` Assembly

- **FCP7 XML (Default):** Preserves audio-to-video clip linking on the assembled timeline (avoiding Resolve's `.drt` script-import unlinking issue) and works identically on both Free 21.1+ and Studio.
- **Native `.drt` (Studio & Free <21.1):** Available in [Settings -> DaVinci Resolve](11-settings-and-shortcuts.md) (uncheck *Force FCP7 XML Assembly*) if you need to preserve pre-existing Color Page node grades, Fusion compositions, Fairlight FX, or compound clips.

> [!NOTE]
> **Custom Windows Drives & Mac App Store:** BadWords automatically locates DaVinci Resolve installed on custom Windows drives (such as `D:\`) and supports Mac App Store sandboxed Resolve containers without duplicate script menu entries.
