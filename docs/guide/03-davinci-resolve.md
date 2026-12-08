<!--
doc-meta:
  title: DaVinci Resolve (Free 21.1+ & Studio)
  nav_title: 3. DaVinci Resolve (Free 21.1+ & Studio)
  slug: davinci-resolve
  keywords: davinci resolve free 21.1 21.2 22 bridge lua python studio drt xml ipc mas mac app store proxy codec
  order: 3
-->

# 3. DaVinci Resolve (Free 21.1+ & Studio)

BadWords supports every edition of DaVinci Resolve (Free and Studio, including Mac App Store builds) on Windows, macOS, and Linux. Because Blackmagic Design restricts external scripting in newer Free releases, BadWords automatically picks the right connection method for your setup.

![Welcome Screen Connected to DaVinci Resolve via Bridge](images/02_welcome_resolve_connected.png)

## Connecting by DaVinci Resolve Edition

### DaVinci Resolve Free 21.1+ / 22+ (Lua Bridge Mode)

Starting in DaVinci Resolve Free 21.1, Blackmagic Design disabled external Python scripting and scriptable `.drt` timeline export. To keep everything working seamlessly on the Free edition:

1. Open your project in **DaVinci Resolve**.
2. In Resolve's top menu bar, click **Workspace -> Scripts -> BadWords Bridge**.
   - You only need to start the Bridge **once per Resolve session** (until you close DaVinci Resolve).
3. Launch **BadWords** from your Desktop shortcut or Application Menu.
4. On the Welcome screen, switch **Source** to **DaVinci Resolve**. The status indicator turns green: `Connected (Bridge): <Project Name>`.
   - You can click **Reconnect** (refresh arrow) if you opened Resolve after BadWords, or **Stop Bridge** to cleanly shut down the Lua script running inside Resolve.

### DaVinci Resolve Studio (Any Version)

You can run BadWords in two ways on Studio:

- **From inside Resolve:** Click **Workspace -> Scripts -> BadWords**. If Resolve's host Python version matches BadWords's Python 3.12 runtime, BadWords runs natively in-process. If there is a Python ABI mismatch (for example Resolve using Python 3.15), BadWords automatically launches as an isolated external process backed by an in-Resolve Python Bridge so it never crashes.
- **Standalone desktop launch:** Open **DaVinci Resolve Preferences -> System -> General** and set **External scripting using** to **Local**. Save, restart Resolve, and launch BadWords directly from your Desktop or Application Menu.

### DaVinci Resolve Free 21.0 and Older

Both launching directly from **Workspace -> Scripts -> BadWords** and connecting via **BadWords Bridge** are supported.

### Custom Windows Drives & Mac App Store (MAS)

- **Custom Windows Drives:** If DaVinci Resolve is installed on a non-system drive (for example `D:\davinciresolve\`), BadWords automatically locates it via running process paths and the Windows Registry.
- **Mac App Store Builds:** Apple App Sandbox restricts Mac App Store builds from external Python API connections. BadWords automatically deploys a single sandbox-compatible Bridge script and routes temporary exchange files inside the Resolve container without creating duplicate menu entries.

## Selecting Timelines & Audio Tracks

- **Timeline Selection:** Lists every timeline in your currently open DaVinci Resolve project. Click the **Refresh** button next to the dropdown if you just created or renamed a timeline.
- **Track/s Selection:** Select one, several, or **All tracks** (`A1`, `A2`, etc.) containing spoken dialogue.
  - **Important:** When multiple dialogue tracks are selected, BadWords mixes them into a single combined audio stream for transcription so the AI hears the full conversation. All of your selected audio and video tracks are still preserved cleanly on the assembled timeline.

## FCP7 XML (Default) vs Native `.drt` Assembly

Configure your Resolve assembly pipeline under **Settings -> DaVinci Resolve**:

![Settings DaVinci Resolve Tab](images/12_settings_davinci.png)

- **XML (Default - Recommended):** Assembles a **Final Cut Pro 7 XML** sequence and imports it non-destructively into a `"BadWords"` bin in Resolve (`<Timeline-Name> BadWords Edit 1`).
  - Works identically on **Free 21.1+** and **Studio**.
  - Supports **Link matching Audio & Video** (keeps each clip's video and audio linked after cuts) and **Link all tracks in cut** (links multi-track slices together).
  - Preserves exact 1-channel Mono vs 2.0 Stereo track layouts.
- **DRT (Studio & Free <21.1 only):** Uses Resolve's native `.drt` timeline container. Disabled on Free 21.1+ due to Blackmagic Design restrictions.
  - Useful on Studio when you need to preserve pre-existing **Color Page grades, Fusion compositions, Fairlight FX, or compound clips**.
  - Note: Resolve's `.drt` import does not support script-controlled track linking, so the linking toggles automatically dim when `DRT` is selected.
- **Preserve original tracks order (Advanced View):** Keeps exact source track indices (`A3` stays on `A3`, `V2` stays on `V2`) instead of compacting tracks down from `1`.
- **Sync DaVinci Timeline on Chapter Switch:** When switching between saved versions in the top titlebar **Version** menu (`Original`, `BadWords Edit 1`, ...), DaVinci Resolve automatically switches its active timeline to match.

## DaVinci Timeline Video Preview Proxy

By default, **Render DaVinci Timeline Preview Proxy** is **OFF** to save CPU/GPU time and disk space. In this mode, the **Video Preview** monitor shows a notice with a direct link to **Enable in Settings -> DaVinci Resolve**, while audio scrubbing and the waveform timeline work at full speed.

Turn **Render DaVinci Timeline Preview Proxy** **ON** if you want to see Resolve's full composite timeline video (including B-roll, titles, or transitions) inside BadWords's bottom video monitor:

- **Proxy Preview Resolution:** `360p (640x360)` (default, fastest), `480p`, `720p`, or `1080p`.
- **Proxy Preview Codec:** `Auto (Recommended)` (automatically picks the fastest supported hardware/software codec on your system) or manually choose `H.264 / MP4`, `H.265 / HEVC`, `DNxHR LB`, `ProRes 422 Proxy`, `MJPEG / Photo-JPEG`, or `GoPro CineForm`.
- You can monitor `0-100%` render progress directly inside the Video Preview card and click **Cancel** or **Retry render** at any time.
