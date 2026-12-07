#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
// Copyright (c) 2026 Szymon Wolarz
// Licensed under the MIT License. See LICENSE file in the project root for full license information.


mod dialogs;
mod engine;
mod i18n;
mod os;
mod state;

use eframe::egui;
use engine::APP_VERSION;
use i18n::Language;
use state::IpcEvent;
use std::path::PathBuf;
use std::sync::mpsc::{channel, Receiver, Sender};
use std::time::Duration;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Screen {
    Welcome,
    Menu,
    SelectBranch,
    SelectVersion,
    SelectPath,
    ConfirmAction,
    Progress,
    Complete,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum InstallAction {
    InstallUpdate,
    Repair,
    Move,
    Reset,
    Uninstall,
}

#[derive(Debug, Clone)]
#[allow(dead_code)]
struct LogEntry {
    level: String,
    message: String,
}

fn append_startup_log(line: &str) {
    use std::io::Write;
    if let Ok(mut f) = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(state::log_file_path())
    {
        let _ = writeln!(f, "{}", line);
    }
}

fn configure_renderer(options: &mut eframe::NativeOptions, force_glow: bool) {
    #[cfg(target_os = "windows")]
    {
        // INVARIANT: Prefer WGPU (DirectX 12 + built-in Windows WARP software fallback) on Windows
        // so clean VMs, RDP sessions, and PCs without OpenGL 2.0+ ICD drivers launch cleanly.
        options.renderer = if force_glow {
            eframe::Renderer::Glow
        } else {
            eframe::Renderer::Wgpu
        };
    }
    #[cfg(not(target_os = "windows"))]
    {
        let _ = (options, force_glow);
    }
}

fn should_open_interactive_cli_menu(args: &[String]) -> bool {
    let has_cli = args.iter().any(|a| a == "--cli");
    if !has_cli || args.iter().any(|a| a == "--headless") {
        return false;
    }
    let has_action = args.iter().any(|a| {
        matches!(
            a.as_str(),
            "--install"
                | "--update"
                | "--repair"
                | "--uninstall"
                | "--reset"
                | "--change-dir"
                | "--version"
                | "--help"
                | "--branch"
                | "--dev"
        )
    });
    !has_action
}

fn cjk_font_candidate_paths() -> &'static [&'static str] {
    #[cfg(target_os = "windows")]
    {
        &[
            "C:\\Windows\\Fonts\\msyh.ttc",
            "C:\\Windows\\Fonts\\msyh.ttf",
            "C:\\Windows\\Fonts\\simhei.ttf",
            "C:\\Windows\\Fonts\\simsun.ttc",
        ]
    }
    #[cfg(target_os = "macos")]
    {
        &[
            "/System/Library/Fonts/PingFang.ttc",
            "/System/Library/Fonts/STHeiti Light.ttc",
            "/System/Library/Fonts/Hiragino Sans GB.ttc",
        ]
    }
    #[cfg(not(any(target_os = "windows", target_os = "macos")))]
    {
        &[
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansSC-Regular.otf",
            "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        ]
    }
}

fn configure_cjk_fallback_font(ctx: &egui::Context) -> bool {
    for path in cjk_font_candidate_paths() {
        if let Ok(bytes) = std::fs::read(path) {
            if !bytes.is_empty() {
                let mut fonts = egui::FontDefinitions::default();
                fonts
                    .font_data
                    .insert("cjk_fallback".to_owned(), egui::FontData::from_owned(bytes));
                if let Some(fam) = fonts.families.get_mut(&egui::FontFamily::Proportional) {
                    fam.push("cjk_fallback".to_owned());
                }
                if let Some(fam) = fonts.families.get_mut(&egui::FontFamily::Monospace) {
                    fam.push("cjk_fallback".to_owned());
                }
                ctx.set_fonts(fonts);
                return true;
            }
        }
    }
    false
}

fn main() -> eframe::Result<()> {
    let args: Vec<String> = std::env::args().collect();
    let force_glow = args.iter().any(|a| a == "--renderer-glow");
    if args.iter().any(|a| a == "--terminal") {
        return run_standalone_terminal(force_glow);
    }

    let is_cli_mode = args.iter().any(|a| a == "--cli" || a == "--headless");
    if !is_cli_mode {
        std::panic::set_hook(Box::new(|info| {
            let msg = format!("Unexpected installer error:\n\n{}", info);
            os::show_fatal_error_box("BadWords Setup Error", &msg);
        }));
    }

    // Fast non-blocking Mark-of-the-Web strip on Windows (pure NTFS ADS removal, <1ms, zero PowerShell)
    #[cfg(target_os = "windows")]
    {
        if let Ok(cur_exe) = std::env::current_exe() {
            os::unblock_file_fast(&cur_exe);
            if let Some(p) = cur_exe.parent() {
                os::unblock_file_fast(&p.join("BadWords.exe"));
                os::unblock_file_fast(&p.join("badwords-setup-windows.exe"));
            }
        }
    }

    // Reset log file for fresh session (preserve previous attempt log when retrying with --renderer-glow)
    if !force_glow {
        let _ = std::fs::write(state::log_file_path(), "=== BadWords Setup Session Log ===\n");
    }

    // CLI / Headless integration mode for testing & CI
    if args.iter().any(|a| a == "--cli" || a == "--headless") {
        return run_headless_cli(&args);
    }

    // INVARIANT: All platforms use an opaque 650x550 window with zero custom shadow margin
    // and a crisp solid 1px border (native OS shadow handles depth where supported).
    let (total_w, total_h) = (650.0, 550.0);

    let mut viewport = egui::ViewportBuilder::default()
        .with_inner_size([total_w, total_h])
        .with_min_inner_size([total_w, total_h])
        .with_max_inner_size([total_w, total_h])
        .with_resizable(false)
        .with_decorations(false)
        .with_transparent(false)
        .with_icon(
            eframe::icon_data::from_png_bytes(include_bytes!("../../assets/icons/icon_monochrome.png"))
                .expect("Failed to load icon"),
        );

    if let Some((pos_x, pos_y)) = os::get_primary_monitor_center(total_w, total_h) {
        viewport = viewport.with_position([pos_x, pos_y]);
    }

    let mut options = eframe::NativeOptions {
        viewport,
        ..Default::default()
    };
    configure_renderer(&mut options, force_glow);

    append_startup_log(&format!(
        "[INFO] Starting GUI installer v{} (force_glow={})",
        APP_VERSION, force_glow
    ));

    let app_args = args.clone();
    let res = eframe::run_native(
        "BadWords Setup",
        options,
        Box::new(move |cc| {
            cc.egui_ctx.set_visuals(egui::Visuals::dark());
            let has_cjk = configure_cjk_fallback_font(&cc.egui_ctx);
            egui_extras::install_image_loaders(&cc.egui_ctx);
            let mut app = InstallerApp::new_with_args(&app_args);
            if app.language == Language::Zh && !has_cjk {
                app.language = Language::En;
            }
            Box::new(app)
        }),
    );

    if let Err(ref err) = res {
        let err_str = format!("{}", err);
        append_startup_log(&format!("[ERR!] GUI startup failed: {}", err_str));

        // On Windows, if WGPU/DX12 failed on the first try, retry once in a fresh process with OpenGL (glow)
        #[cfg(target_os = "windows")]
        if !force_glow {
            if let Ok(cur_exe) = std::env::current_exe() {
                append_startup_log("[INFO] Retrying GUI startup with OpenGL (glow) renderer...");
                let mut child_args: Vec<String> = args.iter().skip(1).cloned().collect();
                child_args.push("--renderer-glow".to_string());
                if let Ok(status) = std::process::Command::new(&cur_exe).args(&child_args).status() {
                    if status.success() {
                        return Ok(());
                    }
                    std::process::exit(status.code().unwrap_or(2));
                }
            }
        }

        // If launched directly by user (not via bootstrapper), show a visible error dialog with OS-appropriate fallback command
        if std::env::var_os("BADWORDS_BOOTSTRAP").is_none() {
            let log_path = state::log_file_path();
            let fallback_cmd = if cfg!(target_os = "windows") {
                "PowerShell terminal fallback:\nirm \"https://raw.githubusercontent.com/veritus-git/BadWords/main/setupfiles/windows-setup.ps1\" | iex"
            } else if cfg!(target_os = "macos") {
                "Terminal fallback:\ncurl -fsSL https://raw.githubusercontent.com/veritus-git/BadWords/main/setupfiles/mac-setup.sh | bash"
            } else {
                "Terminal fallback:\ncurl -fsSL https://raw.githubusercontent.com/veritus-git/BadWords/main/setupfiles/linux-setup.sh | bash"
            };
            os::show_fatal_error_box(
                "BadWords Setup - Graphics Initialization Failed",
                &format!(
                    "The graphical installer could not initialize a graphics context on this PC.\n\nDetails: {}\n\nLog file: {}\n\nTip: You can install BadWords via {}",
                    err_str,
                    log_path.display(),
                    fallback_cmd
                ),
            );
        }
        std::process::exit(2);
    }

    res
}

/// Headless & interactive CLI runner for terminals, GitHub Actions & automated scripts
fn run_headless_cli(args: &[String]) -> eframe::Result<()> {
    println!("[CLI] BadWords Installer {} Headless Engine Initialized", APP_VERSION);
    let (tx, rx) = channel();

    let target_dir = if let Some(idx) = args.iter().position(|a| a == "--install" || a == "--dir") {
        if idx + 1 < args.len() {
            PathBuf::from(&args[idx + 1])
        } else {
            os::detect_existing_install().unwrap_or_else(os::default_install_dir)
        }
    } else {
        os::detect_existing_install().unwrap_or_else(os::default_install_dir)
    };

    let create_dt = !args.iter().any(|a| a == "--no-desktop-shortcut");
    let create_menu = !args.iter().any(|a| a == "--no-menu-shortcut");
    let skip_models = args.iter().any(|a| a == "--skip-models");
    let skip_flag = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(skip_models));

    let dev_branch = if let Some(idx) = args.iter().position(|a| a == "--branch") {
        if idx + 1 < args.len() {
            Some(args[idx + 1].clone())
        } else {
            None
        }
    } else if args.iter().any(|a| a == "--dev") {
        Some("dev-v4".to_string())
    } else {
        None
    };

    let target_ver = if let Some(idx) = args.iter().position(|a| a == "--version") {
        if idx + 1 < args.len() {
            Some(args[idx + 1].clone())
        } else {
            None
        }
    } else {
        None
    };

    if should_open_interactive_cli_menu(args) {
        println!("========================================");
        println!(" BadWords Installer v{} - CLI Menu", APP_VERSION);
        println!(" Target directory: {}", target_dir.display());
        println!("----------------------------------------");
        println!(" [1] Fresh Install / Update");
        println!(" [2] Repair installation");
        println!(" [3] Change install folder / Move");
        println!(" [4] Reset / Reinstall");
        println!(" [5] Uninstall BadWords");
        println!(" [0] Exit");
        println!("========================================");
        print!("Select option [1-5, 0]: ");
        use std::io::Write;
        let _ = std::io::stdout().flush();
        let mut choice = String::new();
        if std::io::stdin().read_line(&mut choice).is_err() {
            return Ok(());
        }
        match choice.trim() {
            "1" => engine::run_install_with_options(target_dir, create_dt, create_menu, target_ver, skip_models, skip_flag, tx),
            "2" => engine::run_repair_with_options(target_dir, target_ver, skip_models, skip_flag, tx),
            "3" => {
                print!("Enter new destination directory: ");
                let _ = std::io::stdout().flush();
                let mut new_dir_s = String::new();
                if std::io::stdin().read_line(&mut new_dir_s).is_ok() && !new_dir_s.trim().is_empty() {
                    let old_dir = os::detect_existing_install().unwrap_or(target_dir);
                    engine::run_move(old_dir, PathBuf::from(new_dir_s.trim()), tx);
                } else {
                    return Ok(());
                }
            }
            "4" => {
                let old_dir = os::detect_existing_install();
                engine::run_reset(target_dir, old_dir, create_dt, create_menu, target_ver, tx);
            }
            "5" => engine::run_uninstall(target_dir, false, tx),
            _ => {
                println!("[CLI] Cancelled.");
                return Ok(());
            }
        }
    } else if args.iter().any(|a| a == "--uninstall") {
        println!("[CLI] Running headless uninstall on: {}", target_dir.display());
        engine::run_uninstall(target_dir, false, tx);
    } else if args.iter().any(|a| a == "--repair") {
        println!("[CLI] Running headless repair on: {}", target_dir.display());
        engine::run_repair_with_options(target_dir, target_ver, skip_models, skip_flag, tx);
    } else if args.iter().any(|a| a == "--reset") {
        println!("[CLI] Running headless reset on: {}", target_dir.display());
        let old_dir = os::detect_existing_install();
        engine::run_reset(target_dir, old_dir, create_dt, create_menu, target_ver, tx);
    } else if let Some(br) = dev_branch {
        println!("[CLI] Running headless developer install (branch: {}) to: {}", br, target_dir.display());
        engine::run_dev_install_with_options(target_dir, create_dt, create_menu, Some(br), skip_models, skip_flag, tx);
    } else {
        println!("[CLI] Running headless install to: {}", target_dir.display());
        engine::run_install_with_options(target_dir, create_dt, create_menu, target_ver, skip_models, skip_flag, tx);
    }

    while let Ok(event) = rx.recv() {
        if event.event == "log" {
            let lvl = event.data.get("level").and_then(|v| v.as_str()).unwrap_or("INFO");
            let msg = event.data.get("message").and_then(|v| v.as_str()).unwrap_or("");
            println!("[{}] {}", lvl, msg);
        } else if event.event == "progress" {
            let pct = event.data.get("percent").and_then(|v| v.as_f64()).unwrap_or(0.0);
            let status = event.data.get("status").and_then(|v| v.as_str()).unwrap_or("");
            let details = event.data.get("details").and_then(|v| v.as_str()).unwrap_or("");
            println!("[STEP {:.0}%] {} - {}", pct, status, details);
        } else if event.event == "complete" {
            let success = event.data.get("success").and_then(|v| v.as_bool()).unwrap_or(true);
            let msg = event.data.get("message").and_then(|v| v.as_str()).unwrap_or("Complete");
            println!("[COMPLETE] success={} message={}", success, msg);
            if !success {
                std::process::exit(1);
            }
            break;
        }
    }

    Ok(())
}

/// Standalone terminal process - 100% independent OS process without UI lag
fn run_standalone_terminal(force_glow: bool) -> eframe::Result<()> {
    let mut options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_title("BadWords Setup - Terminal Console")
            .with_inner_size([650.0, 480.0])
            .with_min_inner_size([400.0, 300.0])
            .with_resizable(true)
            .with_decorations(true)
            .with_transparent(false)
            .with_icon(
                eframe::icon_data::from_png_bytes(include_bytes!("../../assets/icons/icon_monochrome.png"))
                    .expect("Failed to load icon"),
            ),
        ..Default::default()
    };
    configure_renderer(&mut options, force_glow);

    eframe::run_native(
        "BadWords Setup - Terminal",
        options,
        Box::new(|cc| {
            cc.egui_ctx.set_visuals(egui::Visuals::dark());
            Box::new(StandaloneTerminalApp::new())
        }),
    )
}

const TERMINAL_PARENT_PID_ENV: &str = "BADWORDS_INSTALLER_PARENT_PID";

struct StandaloneTerminalApp {
    last_content: String,
    parent_pid: Option<u32>,
    last_parent_check: std::time::Instant,
}

impl StandaloneTerminalApp {
    fn new() -> Self {
        let parent_pid = std::env::var(TERMINAL_PARENT_PID_ENV)
            .ok()
            .and_then(|s| s.trim().parse::<u32>().ok())
            .filter(|&pid| pid > 0);
        Self {
            last_content: String::new(),
            parent_pid,
            last_parent_check: std::time::Instant::now(),
        }
    }
}

impl eframe::App for StandaloneTerminalApp {
    fn update(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        if self.last_parent_check.elapsed() >= Duration::from_millis(250) {
            self.last_parent_check = std::time::Instant::now();
            if self.parent_pid.is_some_and(|pid| !crate::os::is_process_alive(pid)) {
                ctx.send_viewport_cmd(egui::ViewportCommand::Close);
                return;
            }
        }
        ctx.request_repaint_after(Duration::from_millis(150));

        if let Ok(content) = std::fs::read_to_string(state::log_file_path()) {
            self.last_content = content;
        }

        egui::CentralPanel::default()
            .frame(egui::Frame::none().fill(egui::Color32::from_rgb(16, 16, 16)).inner_margin(16.0))
            .show(ctx, |ui| {
                ui.horizontal(|ui| {
                    ui.label(
                        egui::RichText::new("● Live Execution Console")
                            .size(13.0)
                            .strong()
                            .color(egui::Color32::from_rgb(52, 211, 153))
                            .family(egui::FontFamily::Monospace),
                    );
                    
                    ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                        if custom_button(ui, ctx, [130.0, 26.0], "Copy All Logs") {
                            ctx.output_mut(|o| o.copied_text = self.last_content.clone());
                            #[cfg(target_os = "linux")]
                            {
                                // Wayland / KDE Plasma clipboard helper fallback so copied text persists
                                let text = self.last_content.clone();
                                std::thread::spawn(move || {
                                    for (bin, args) in [
                                        ("wl-copy", vec![]),
                                        ("xclip", vec!["-selection", "clipboard"]),
                                        ("xsel", vec!["--clipboard", "--input"]),
                                    ] {
                                        if let Ok(mut child) = std::process::Command::new(bin)
                                            .args(&args)
                                            .stdin(std::process::Stdio::piped())
                                            .stdout(std::process::Stdio::null())
                                            .stderr(std::process::Stdio::null())
                                            .spawn()
                                        {
                                            if let Some(mut stdin) = child.stdin.take() {
                                                use std::io::Write;
                                                let _ = stdin.write_all(text.as_bytes());
                                            }
                                            let _ = child.wait();
                                            break;
                                        }
                                    }
                                });
                            }
                        }
                    });
                });

                ui.label(
                    egui::RichText::new(format!("Log file: {}", crate::state::log_file_path().display()))
                        .size(11.0)
                        .color(egui::Color32::from_gray(145))
                        .family(egui::FontFamily::Monospace),
                );
                
                ui.add_space(8.0);
                ui.separator();
                ui.add_space(8.0);

                egui::ScrollArea::vertical()
                    .stick_to_bottom(true)
                    .auto_shrink([false, false])
                    .show(ui, |ui| {
                        for line in self.last_content.lines() {
                            let color = if line.contains("[ OK ]") || line.contains("[OK]") {
                                egui::Color32::from_rgb(52, 211, 153)
                            } else if line.contains("[STEP]") {
                                egui::Color32::from_rgb(56, 189, 248)
                            } else if line.contains("[WARN]") {
                                egui::Color32::from_rgb(251, 191, 36)
                            } else if line.contains("[ERR") || line.contains("ERROR") {
                                egui::Color32::from_rgb(248, 113, 113)
                            } else {
                                egui::Color32::from_gray(210)
                            };

                            ui.label(
                                egui::RichText::new(line)
                                    .size(12.0)
                                    .color(color)
                                    .family(egui::FontFamily::Monospace),
                            );
                        }
                    });
            });
    }
}

#[derive(Clone, Debug)]
struct VersionItem {
    id: String,
    display_text: String,
    badge: Option<String>,
    is_local: bool,
    is_latest: bool,
    is_prerelease: bool,
    is_installed: bool,
    is_disabled: bool,
    disabled_reason: Option<String>,
}

struct InstallerApp {
    screen: Screen,
    action: Option<InstallAction>,
    menu_selected_index: usize,
    keyboard_navigation_active: bool,
    language: Language,
    language_dropdown_open: bool,
    create_desktop_shortcut: bool,
    create_start_menu_shortcut: bool,
    install_path_str: String,
    detected_existing: Option<PathBuf>,
    detected_version: String,
    status_title: String,
    status_details: String,
    progress: f32,
    displayed_progress: f32,
    sub_progress: f32,
    displayed_sub_progress: f32,
    launch_on_finish: bool,
    logs: Vec<LogEntry>,
    terminal_child: Option<std::process::Child>,
    is_dev_mode: bool,
    selected_branch: Option<String>,
    branches: Vec<String>,
    branch_selected_index: usize,
    branch_fetching: bool,
    selected_version: Option<String>,
    versions: Vec<String>,
    versions_meta: Vec<engine::ReleaseVersion>,
    version_items: Vec<VersionItem>,
    version_selected_index: usize,
    version_fetching: bool,
    uninstall_system_python: bool,
    has_auto_python_marker: bool,
    operation_success: bool,
    hardware_tier: engine::HardwareTier,
    scroll_to_selected_version: bool,
    scroll_to_selected_branch: bool,
    predownload_active: bool,
    skip_models_cli: bool,
    skip_predownload: std::sync::Arc<std::sync::atomic::AtomicBool>,
    tx: Sender<IpcEvent>,
    rx: Receiver<IpcEvent>,
}

impl InstallerApp {
    fn new() -> Self {
        let (tx, rx) = channel();
        let detected = os::detect_existing_install();
        let initial_path = detected
            .as_ref()
            .cloned()
            .unwrap_or_else(os::default_install_dir);
        
        let path_str = initial_path.to_string_lossy().into_owned();

        // 1. Priorytet: Lokalne pliki (repozytorium lub wypakowany source code)
        let local_ver = engine::detect_local_version();
        let (initial_version, should_fetch_remote) = if let Some(v) = local_ver {
            (v, false)
        } else {
            (APP_VERSION.to_string(), true)
        };

        // 2. Zdalne zapytanie o Latest Release TYLKO jeśli instalator działa w trybie standalone
        if should_fetch_remote {
            let tx_rel = tx.clone();
            std::thread::spawn(move || {
                if let Some((tag, zip_url)) = engine::fetch_latest_github_release() {
                    let _ = tx_rel.send(IpcEvent {
                        event: "release_detected".to_string(),
                        data: serde_json::json!({
                            "tag": tag,
                            "zip_url": zip_url,
                        }),
                    });
                }
            });
        }

        let mut app = Self {
            screen: Screen::Welcome,
            action: None,
            menu_selected_index: 0,
            keyboard_navigation_active: false,
            language: Language::auto_detect(),
            language_dropdown_open: false,
            create_desktop_shortcut: true,
            create_start_menu_shortcut: true,
            install_path_str: path_str,
            detected_existing: detected,
            detected_version: initial_version,
            status_title: "Ready to begin.".to_string(),
            status_details: "Click Next to choose an action.".to_string(),
            progress: 0.0,
            displayed_progress: 0.0,
            sub_progress: 0.0,
            displayed_sub_progress: 0.0,
            launch_on_finish: true,
            logs: vec![],
            terminal_child: None,
            is_dev_mode: false,
            selected_branch: None,
            branches: vec![],
            branch_selected_index: 0,
            branch_fetching: false,
            selected_version: None,
            versions: vec![],
            versions_meta: vec![],
            version_items: vec![],
            version_selected_index: 0,
            version_fetching: true,
            uninstall_system_python: false,
            has_auto_python_marker: false,
            operation_success: true,
            hardware_tier: engine::detect_hardware_tier(),
            scroll_to_selected_version: true,
            scroll_to_selected_branch: true,
            predownload_active: false,
            skip_models_cli: false,
            skip_predownload: std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false)),
            tx,
            rx,
        };

        app.update_version_items(&[]);

        let tx_v = app.tx.clone();
        std::thread::spawn(move || {
            let releases = engine::fetch_git_releases();
            let tags: Vec<String> = releases.iter().map(|r| r.tag_name.clone()).collect();
            let _ = tx_v.send(IpcEvent {
                event: "versions_loaded".to_string(),
                data: serde_json::json!({ "versions": tags, "releases": releases }),
            });
        });

        app
    }

    fn new_with_args(args: &[String]) -> Self {
        let mut app = Self::new();
        app.skip_models_cli = args.iter().any(|a| a == "--skip-models");
        if args.iter().any(|a| a == "--uninstall") {
            app.action = Some(InstallAction::Uninstall);
            let target = app.current_target_path();
            app.has_auto_python_marker = target.join(".python_auto_installed").exists()
                || app.detected_existing.as_ref().map(|p| p.join(".python_auto_installed").exists()).unwrap_or(false);
            app.screen = Screen::ConfirmAction;
        } else if args.iter().any(|a| a == "--repair") {
            app.action = Some(InstallAction::Repair);
            app.trigger_version_selection();
        } else if args.iter().any(|a| a == "--reset") {
            app.action = Some(InstallAction::Reset);
            app.screen = Screen::SelectPath;
        }
        app
    }

    pub fn get_required_disk_space_text(&self, t: &i18n::Translations) -> String {
        let size_str = i18n::format_disk_size(self.hardware_tier.required_gb(), self.language);
        let base_text = t.required_disk_space(&size_str);
        let trimmed = base_text.trim_end_matches('.');
        format!("{} ({}).", trimmed, self.hardware_tier.tag())
    }

    fn get_installed_version(&self) -> Option<String> {
        let target = self.current_target_path();
        if let Some(v) = engine::read_app_version_from_dir(&target) {
            return Some(v);
        }
        if let Some(ref detected) = self.detected_existing {
            if let Some(v) = engine::read_app_version_from_dir(detected) {
                return Some(v);
            }
        }
        os::detect_existing_install().and_then(|p| engine::read_app_version_from_dir(&p))
    }

    fn update_version_items(&mut self, raw_releases: &[String]) {
        let meta: Vec<engine::ReleaseVersion> = raw_releases
            .iter()
            .map(|tag| engine::ReleaseVersion {
                tag_name: tag.clone(),
                is_prerelease: engine::is_prerelease_tag(tag),
            })
            .collect();
        self.update_version_items_with_meta(&meta);
    }

    fn update_version_items_with_meta(&mut self, raw_releases: &[engine::ReleaseVersion]) {
        let prev_selected_id = self.version_items.get(self.version_selected_index).map(|it| it.id.clone());
        let mut items = Vec::new();
        let local_repo = engine::find_local_repo();

        let installed_opt = self.get_installed_version();
        let clean_installed = installed_opt.as_deref().map(|v| v.trim().trim_start_matches(|c| c == 'v' || c == 'V').to_string());

        let t = self.language.t();

        if let Some(ref repo_path) = local_repo {
            let local_ver = engine::read_app_version_from_dir(repo_path)
                .or_else(engine::detect_local_version)
                .unwrap_or_else(|| APP_VERSION.to_string());
            let clean_local = local_ver.trim().trim_start_matches(|c| c == 'v' || c == 'V');
            let is_inst = clean_installed.as_deref() == Some(clean_local);
            let badge = if is_inst {
                Some("LOCAL • INSTALLED".to_string())
            } else {
                Some("LOCAL".to_string())
            };
            items.push(VersionItem {
                id: "LOCAL".to_string(),
                display_text: local_ver,
                badge,
                is_local: true,
                is_latest: false,
                is_prerelease: false,
                is_installed: is_inst,
                is_disabled: false,
                disabled_reason: None,
            });
        }

        let mut has_seen_latest_stable = false;
        for rel in raw_releases {
            let tag = &rel.tag_name;
            let clean_tag = tag.trim().trim_start_matches(|c| c == 'v' || c == 'V');
            let is_legacy = if let Some(maj_str) = clean_tag.split('.').next() {
                maj_str.parse::<u32>().map(|m| m < 4).unwrap_or(false)
            } else {
                false
            };

            let is_inst = clean_installed.as_deref() == Some(clean_tag);
            let is_pre = rel.is_prerelease || engine::is_prerelease_tag(tag);
            let is_first_stable = !has_seen_latest_stable && !is_legacy && !is_pre;
            if is_first_stable {
                has_seen_latest_stable = true;
            }

            if is_legacy {
                // Legacy (v3.x) entries are strictly hidden unless currently installed on user's machine
                if !is_inst {
                    continue;
                }
                items.push(VersionItem {
                    id: tag.clone(),
                    display_text: format!("{} ({})", tag, t.legacy_version_suffix),
                    badge: Some("INSTALLED".to_string()),
                    is_local: false,
                    is_latest: false,
                    is_prerelease: false,
                    is_installed: true,
                    is_disabled: true,
                    disabled_reason: Some(t.legacy_version_disabled_notice.to_string()),
                });
            } else {
                let badge = if is_pre {
                    let pre_lbl = if clean_tag.to_ascii_lowercase().contains("beta") {
                        "BETA"
                    } else {
                        "PRERELEASE"
                    };
                    if is_inst {
                        Some(format!("{} • INSTALLED", pre_lbl))
                    } else {
                        Some(pre_lbl.to_string())
                    }
                } else {
                    match (is_first_stable, is_inst) {
                        (true, true) => Some("LATEST • INSTALLED".to_string()),
                        (true, false) => Some("LATEST".to_string()),
                        (false, true) => Some("INSTALLED".to_string()),
                        (false, false) => None,
                    }
                };
                items.push(VersionItem {
                    id: tag.clone(),
                    display_text: tag.clone(),
                    badge,
                    is_local: false,
                    is_latest: is_first_stable,
                    is_prerelease: is_pre,
                    is_installed: is_inst,
                    is_disabled: false,
                    disabled_reason: None,
                });
            }
        }

        // If an installed version was detected on system, but wasn't in raw_releases or LOCAL:
        if let Some(ref inst_v) = clean_installed {
            let already_in_list = items.iter().any(|it| it.is_installed);
            if !already_in_list {
                let is_legacy = if let Some(maj_str) = inst_v.split('.').next() {
                    maj_str.parse::<u32>().map(|m| m < 4).unwrap_or(false)
                } else {
                    false
                };
                if is_legacy {
                    items.push(VersionItem {
                        id: format!("v{}", inst_v),
                        display_text: format!("v{} ({})", inst_v, t.legacy_version_suffix),
                        badge: Some("INSTALLED".to_string()),
                        is_local: false,
                        is_latest: false,
                        is_prerelease: false,
                        is_installed: true,
                        is_disabled: true,
                        disabled_reason: Some(t.legacy_version_disabled_notice.to_string()),
                    });
                } else {
                    let is_pre = engine::is_prerelease_tag(inst_v);
                    let badge = if is_pre {
                        let pre_lbl = if inst_v.to_ascii_lowercase().contains("beta") {
                            "BETA"
                        } else {
                            "PRERELEASE"
                        };
                        Some(format!("{} • INSTALLED", pre_lbl))
                    } else {
                        Some("INSTALLED".to_string())
                    };
                    items.push(VersionItem {
                        id: format!("v{}", inst_v),
                        display_text: format!("v{}", inst_v),
                        badge,
                        is_local: false,
                        is_latest: false,
                        is_prerelease: is_pre,
                        is_installed: true,
                        is_disabled: false,
                        disabled_reason: None,
                    });
                }
            }
        }

        self.version_items = items;
        if let Some(prev_id) = prev_selected_id {
            if let Some(pos) = self.version_items.iter().position(|it| it.id == prev_id) {
                self.version_selected_index = pos;
            } else {
                self.version_selected_index = self
                    .version_items
                    .iter()
                    .position(|it| it.is_latest && !it.is_disabled)
                    .or_else(|| self.version_items.iter().position(|it| !it.is_disabled && !it.is_prerelease))
                    .or_else(|| self.version_items.iter().position(|it| !it.is_disabled))
                    .unwrap_or(0);
            }
        } else {
            self.version_selected_index = self
                .version_items
                .iter()
                .position(|it| it.is_latest && !it.is_disabled)
                .or_else(|| self.version_items.iter().position(|it| !it.is_disabled && !it.is_prerelease))
                .or_else(|| self.version_items.iter().position(|it| !it.is_disabled))
                .unwrap_or(0);
        }

        if let Some(curr) = self.version_items.get(self.version_selected_index) {
            if !curr.is_disabled {
                if curr.is_local {
                    self.selected_version = Some("LOCAL".to_string());
                    self.is_dev_mode = true;
                } else {
                    self.selected_version = Some(curr.id.clone());
                    self.is_dev_mode = false;
                }
            }
        }
    }

    fn current_target_path(&self) -> PathBuf {
        let trimmed = self.install_path_str.trim().trim_end_matches(['/', '\\']);
        let p = if trimmed.is_empty() {
            self.detected_existing.clone().unwrap_or_else(os::default_install_dir)
        } else {
            PathBuf::from(trimmed)
        };
        if p.is_file() {
            if let Some(parent) = p.parent() {
                return parent.to_path_buf();
            }
        }
        p
    }

    fn close_terminal(&mut self) {
        if let Some(mut child) = self.terminal_child.take() {
            if child.try_wait().ok().flatten().is_none() {
                let _ = child.kill();
            }
            let _ = child.wait();
        }
    }

    fn request_close(&mut self, ctx: &egui::Context) {
        self.close_terminal();
        ctx.send_viewport_cmd(egui::ViewportCommand::Close);
    }

    fn toggle_terminal(&mut self) {
        let mut was_running = false;
        if let Some(ref mut child) = self.terminal_child {
            if child.try_wait().ok().flatten().is_none() {
                was_running = true;
            }
        }
        self.close_terminal();
        if was_running {
            return;
        }
        if let Ok(exe) = std::env::current_exe() {
            if let Ok(child) = std::process::Command::new(exe)
                .arg("--terminal")
                .env(TERMINAL_PARENT_PID_ENV, std::process::id().to_string())
                .spawn()
            {
                self.terminal_child = Some(child);
            }
        }
    }

    fn trigger_developer_mode(&mut self) {
        self.is_dev_mode = true;
        self.screen = Screen::SelectBranch;
        self.scroll_to_selected_branch = true;
        self.branches = vec![];
        self.branch_selected_index = 0;
        self.branch_fetching = true;
        let has_local = engine::find_local_repo().is_some();
        let tx_br = self.tx.clone();
        std::thread::spawn(move || {
            let mut list = engine::fetch_git_branches();
            if has_local {
                list.insert(0, "local (current repository)".to_string());
            }
            let _ = tx_br.send(IpcEvent {
                event: "branches_loaded".to_string(),
                data: serde_json::json!({ "branches": list }),
            });
        });
    }

    fn trigger_version_selection(&mut self) {
        self.screen = Screen::SelectVersion;
        self.scroll_to_selected_version = true;
        if !self.versions_meta.is_empty() {
            self.update_version_items_with_meta(&self.versions_meta.clone());
        } else {
            self.update_version_items(&self.versions.clone());
        }
        if self.version_items.is_empty() {
            self.version_fetching = true;
            let tx_v = self.tx.clone();
            std::thread::spawn(move || {
                let releases = engine::fetch_git_releases();
                let tags: Vec<String> = releases.iter().map(|r| r.tag_name.clone()).collect();
                let _ = tx_v.send(IpcEvent {
                    event: "versions_loaded".to_string(),
                    data: serde_json::json!({ "versions": tags, "releases": releases }),
                });
            });
        }
    }

    fn start_action(&mut self) {
        self.screen = Screen::Progress;
        self.progress = 0.0;
        self.displayed_progress = 0.0;
        self.sub_progress = 0.0;
        self.displayed_sub_progress = 0.0;
        self.predownload_active = false;
        self.skip_predownload
            .store(self.skip_models_cli, std::sync::atomic::Ordering::Relaxed);
        self.status_title = "Starting operation...".to_string();
        self.status_details = "Preparing tasks".to_string();

        let tx = self.tx.clone();
        let target = self.current_target_path();
        let skip_flag = std::sync::Arc::clone(&self.skip_predownload);
        let skip_models = self.skip_models_cli;

        match self.action {
            Some(InstallAction::InstallUpdate) => {
                if self.is_dev_mode || self.selected_version.as_deref() == Some("LOCAL") {
                    engine::run_dev_install_with_options(
                        target,
                        self.create_desktop_shortcut,
                        self.create_start_menu_shortcut,
                        self.selected_branch.clone(),
                        skip_models,
                        skip_flag,
                        tx,
                    );
                } else {
                    engine::run_install_with_options(
                        target,
                        self.create_desktop_shortcut,
                        self.create_start_menu_shortcut,
                        self.selected_version.clone(),
                        skip_models,
                        skip_flag,
                        tx,
                    );
                }
            }
            Some(InstallAction::Repair) => {
                engine::run_repair_with_options(
                    target,
                    self.selected_version.clone(),
                    skip_models,
                    skip_flag,
                    tx,
                );
            }
            Some(InstallAction::Move) => {
                let from_dir = self.detected_existing.clone().unwrap_or_else(os::default_install_dir);
                engine::run_move(from_dir, target, tx);
            }
            Some(InstallAction::Reset) => {
                let old_dir = self.detected_existing.clone();
                engine::run_reset(target, old_dir, self.create_desktop_shortcut, self.create_start_menu_shortcut, self.selected_version.clone(), tx);
            }
            Some(InstallAction::Uninstall) => {
                engine::run_uninstall(target, self.uninstall_system_python, tx);
            }
            None => {}
        }
    }

    fn select_menu_option(&mut self, index: usize) {
        match index {
            0 => {
                self.action = Some(InstallAction::InstallUpdate);
                self.screen = Screen::SelectPath;
            }
            1 => {
                self.action = Some(InstallAction::Repair);
                self.trigger_version_selection();
            }
            2 => {
                self.action = Some(InstallAction::Move);
                self.screen = Screen::SelectPath;
            }
            3 => {
                self.action = Some(InstallAction::Reset);
                self.screen = Screen::SelectPath;
            }
            4 => {
                self.action = Some(InstallAction::Uninstall);
                let target = self.current_target_path();
                self.has_auto_python_marker = target.join(".python_auto_installed").exists()
                    || self.detected_existing.as_ref().map(|p| p.join(".python_auto_installed").exists()).unwrap_or(false);
                self.screen = Screen::ConfirmAction;
            }
            _ => {}
        }
    }
}

/// Launches the installed BadWords application using its dedicated native launcher
fn launch_installed_badwords(target: &std::path::Path) {
    #[cfg(target_os = "windows")]
    {
        let launcher_exe = target.join("BadWords.exe");
        if launcher_exe.is_file() {
            let _ = os::create_hidden_command(&launcher_exe).spawn();
        } else {
            let pythonw = target.join("venv").join("Scripts").join("pythonw.exe");
            let main_py = if target.join("main.py").is_file() {
                target.join("main.py")
            } else {
                target.join("src").join("main.py")
            };
            let _ = os::create_hidden_command(&pythonw).arg(&main_py).spawn();
        }
    }
    #[cfg(target_os = "macos")]
    {
        let app_path = dirs::home_dir().map(|h| h.join("Applications").join("BadWords.app"));
        let launched = if let Some(ref app) = app_path {
            if app.exists() {
                std::process::Command::new("open").arg(app).spawn().is_ok()
            } else {
                false
            }
        } else {
            false
        };
        if !launched {
            let mach_launcher = target.join("BadWords");
            if mach_launcher.is_file() {
                let _ = std::process::Command::new(&mach_launcher).spawn();
            } else {
                let python = target.join("venv").join("bin").join("python3");
                let main_py = if target.join("main.py").is_file() {
                    target.join("main.py")
                } else {
                    target.join("src").join("main.py")
                };
                let _ = std::process::Command::new(&python).arg(&main_py).spawn();
            }
        }
    }
    #[cfg(target_os = "linux")]
    {
        let elf_launcher = target.join("BadWords");
        if elf_launcher.is_file() {
            let _ = std::process::Command::new(&elf_launcher).spawn();
        } else {
            let local_bin = dirs::home_dir().map(|h| h.join(".local").join("bin").join("badwords"));
            let launched_symlink = if let Some(ref lb) = local_bin {
                if lb.is_file() {
                    std::process::Command::new(lb).spawn().is_ok()
                } else {
                    false
                }
            } else {
                false
            };
            if !launched_symlink {
                let python = if target.join("venv").join("bin").join("python3").is_file() {
                    target.join("venv").join("bin").join("python3")
                } else {
                    target.join("venv").join("bin").join("python")
                };
                let main_py = if target.join("main.py").is_file() {
                    target.join("main.py")
                } else {
                    target.join("src").join("main.py")
                };
                let _ = std::process::Command::new(&python).arg(&main_py).spawn();
            }
        }
    }
}

impl Drop for InstallerApp {
    fn drop(&mut self) {
        self.close_terminal();
    }
}

impl eframe::App for InstallerApp {
    fn clear_color(&self, _visuals: &egui::Visuals) -> [f32; 4] {
        [0.0, 0.0, 0.0, 0.0]
    }

    fn on_exit(&mut self, _gl: Option<&eframe::glow::Context>) {
        self.close_terminal();
    }

    fn update(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        if ctx.input(|i| i.viewport().close_requested()) {
            self.close_terminal();
        }
        let t = self.language.t();

        // Płynna animacja pasków postępu (niezależna od klatkażu, ciągły VSync repaint)
        if self.screen == Screen::Progress {
            let dt = ctx.input(|i| i.stable_dt).clamp(0.001, 0.1);
            let factor = 1.0 - (-10.0 * dt).exp();
            self.displayed_progress += (self.progress - self.displayed_progress) * factor;
            self.displayed_sub_progress += (self.sub_progress - self.displayed_sub_progress) * factor;
            ctx.request_repaint();
        }

        // ── Obsługa zdarzeń z wątku instalacyjnego ──
        let mut had_events = false;
        while let Ok(event) = self.rx.try_recv() {
            had_events = true;
            if event.event == "release_detected" {
                if let Some(tag) = event.data.get("tag").and_then(|v| v.as_str()) {
                    self.detected_version = tag.trim_start_matches('v').to_string();
                }
            } else if event.event == "branches_loaded" {
                if let Some(arr) = event.data.get("branches").and_then(|v| v.as_array()) {
                    self.branches = arr.iter().filter_map(|v| v.as_str().map(|s| s.to_string())).collect();
                    self.branch_fetching = false;
                    self.scroll_to_selected_branch = true;
                    if let Some(pos) = self.branches.iter().position(|b| b == "dev-v4" || b == "main") {
                        self.branch_selected_index = pos;
                        self.selected_branch = Some(self.branches[pos].clone());
                    } else if !self.branches.is_empty() {
                        self.branch_selected_index = 0;
                        self.selected_branch = self.branches.get(0).cloned();
                    }
                }
            } else if event.event == "versions_loaded" {
                if let Some(arr) = event.data.get("releases").and_then(|v| serde_json::from_value::<Vec<engine::ReleaseVersion>>(v.clone()).ok()) {
                    self.versions = arr.iter().map(|r| r.tag_name.clone()).collect();
                    self.versions_meta = arr;
                    self.update_version_items_with_meta(&self.versions_meta.clone());
                    self.version_fetching = false;
                    self.scroll_to_selected_version = true;
                } else if let Some(arr) = event.data.get("versions").and_then(|v| v.as_array()) {
                    self.versions = arr.iter().filter_map(|v| v.as_str().map(|s| s.to_string())).collect();
                    self.update_version_items(&self.versions.clone());
                    self.version_fetching = false;
                    self.scroll_to_selected_version = true;
                }
            } else if event.event == "log" {
                let level = event.data.get("level").and_then(|v| v.as_str()).unwrap_or("INFO").to_string();
                let message = event.data.get("message").and_then(|v| v.as_str()).unwrap_or("").to_string();
                if !message.is_empty() {
                    self.status_details = message.clone();
                    self.logs.push(LogEntry { level, message });
                }
            } else if event.event == "progress" {
                if let Some(pct) = event.data.get("percent").and_then(|v| v.as_f64()) {
                    self.progress = (pct as f32) / 100.0;
                }
                if let Some(sub_pct) = event.data.get("sub_percent").and_then(|v| v.as_f64()) {
                    self.sub_progress = (sub_pct as f32) / 100.0;
                } else if let Some(step) = event.data.get("step").and_then(|v| v.as_f64()) {
                    self.sub_progress = ((step + 1.0) / 4.0).clamp(0.1, 1.0) as f32;
                }
                let status = event.data.get("status").and_then(|v| v.as_str()).unwrap_or("");
                let details = event.data.get("details").and_then(|v| v.as_str()).unwrap_or("");
                if !status.is_empty() {
                    self.status_title = status.to_string();
                }
                if !details.is_empty() {
                    self.status_details = details.to_string();
                }
                let pct_str = format!("{:.0}%", self.progress * 100.0);
                self.logs.push(LogEntry {
                    level: "STEP".to_string(),
                    message: format!("{} - {} ({})", self.status_title, self.status_details, pct_str),
                });
            } else if event.event == "predownload_state" {
                self.predownload_active = event
                    .data
                    .get("active")
                    .and_then(|v| v.as_bool())
                    .unwrap_or(false);
            } else if event.event == "complete" {
                self.predownload_active = false;
                self.progress = 1.0;
                self.displayed_progress = 1.0;
                self.sub_progress = 1.0;
                self.displayed_sub_progress = 1.0;
                let success = event.data.get("success").and_then(|v| v.as_bool()).unwrap_or(true);
                self.operation_success = success;
                let message = event.data.get("message").and_then(|v| v.as_str()).unwrap_or("Operation finished.").to_string();
                self.status_title = message.clone();
                self.status_details = if success { "Done.".to_string() } else { "Error occurred.".to_string() };
                self.logs.push(LogEntry {
                    level: if success { "OK".to_string() } else { "ERR!".to_string() },
                    message,
                });
                self.screen = Screen::Complete;
            }
        }
        if had_events {
            ctx.request_repaint();
        }

        // ── Wykrywanie przełączania klawiatura vs mysz ────────────────
        if ctx.input(|i| i.pointer.delta() != egui::Vec2::ZERO || i.pointer.any_click() || i.raw_scroll_delta != egui::Vec2::ZERO) {
            self.keyboard_navigation_active = false;
        }

        // ── Sterowanie Klawiaturą ─────────────────────────────────────
        if ctx.input(|i| i.key_pressed(egui::Key::Escape)) {
            if self.language_dropdown_open {
                self.language_dropdown_open = false;
            } else if self.screen == Screen::Welcome || self.screen == Screen::Menu {
                self.request_close(ctx);
            }
        }

        // Skrót 'T' przełącza (otwiera/chowa) okno terminala
        if ctx.input(|i| i.key_pressed(egui::Key::T) && !i.raw.modifiers.command && !i.raw.modifiers.ctrl) && self.screen != Screen::SelectPath {
            self.toggle_terminal();
        }

        match self.screen {
            Screen::Welcome => {
                if ctx.input(|i| i.key_pressed(egui::Key::Enter) || i.key_pressed(egui::Key::ArrowRight) || i.key_pressed(egui::Key::Space)) {
                    self.keyboard_navigation_active = true;
                    self.screen = Screen::Menu;
                }
            }
            Screen::Menu => {
                if ctx.input(|i| i.key_pressed(egui::Key::ArrowUp)) {
                    self.keyboard_navigation_active = true;
                    self.menu_selected_index = (self.menu_selected_index + 4) % 5;
                } else if ctx.input(|i| i.key_pressed(egui::Key::ArrowDown)) {
                    self.keyboard_navigation_active = true;
                    self.menu_selected_index = (self.menu_selected_index + 1) % 5;
                } else if ctx.input(|i| i.key_pressed(egui::Key::Enter) || i.key_pressed(egui::Key::ArrowRight) || i.key_pressed(egui::Key::Space)) {
                    self.select_menu_option(self.menu_selected_index);
                } else if ctx.input(|i| i.key_pressed(egui::Key::Num1)) {
                    self.keyboard_navigation_active = true;
                    self.select_menu_option(0);
                } else if ctx.input(|i| i.key_pressed(egui::Key::Num2)) {
                    self.keyboard_navigation_active = true;
                    self.select_menu_option(1);
                } else if ctx.input(|i| i.key_pressed(egui::Key::Num3)) {
                    self.keyboard_navigation_active = true;
                    self.select_menu_option(2);
                } else if ctx.input(|i| i.key_pressed(egui::Key::Num4)) {
                    self.keyboard_navigation_active = true;
                    self.select_menu_option(3);
                } else if ctx.input(|i| i.key_pressed(egui::Key::Num5)) {
                    self.keyboard_navigation_active = true;
                    self.select_menu_option(4);
                } else if ctx.input(|i| i.key_pressed(egui::Key::D)) {
                    self.keyboard_navigation_active = true;
                    self.trigger_developer_mode();
                } else if ctx.input(|i| i.key_pressed(egui::Key::Backspace) || i.key_pressed(egui::Key::ArrowLeft)) {
                    self.screen = Screen::Welcome;
                }
            }
            Screen::SelectBranch => {
                if ctx.input(|i| i.key_pressed(egui::Key::ArrowUp)) {
                    self.keyboard_navigation_active = true;
                    self.scroll_to_selected_branch = true;
                    if !self.branches.is_empty() {
                        self.branch_selected_index = (self.branch_selected_index + self.branches.len() - 1) % self.branches.len();
                    }
                } else if ctx.input(|i| i.key_pressed(egui::Key::ArrowDown)) {
                    self.keyboard_navigation_active = true;
                    self.scroll_to_selected_branch = true;
                    if !self.branches.is_empty() {
                        self.branch_selected_index = (self.branch_selected_index + 1) % self.branches.len();
                    }
                } else if ctx.input(|i| i.key_pressed(egui::Key::Enter) || i.key_pressed(egui::Key::ArrowRight) || i.key_pressed(egui::Key::Space)) {
                    if !self.branches.is_empty() {
                        self.selected_branch = self.branches.get(self.branch_selected_index).cloned();
                        self.select_menu_option(0);
                    }
                } else if ctx.input(|i| i.key_pressed(egui::Key::Backspace) || i.key_pressed(egui::Key::ArrowLeft) || i.key_pressed(egui::Key::Escape)) {
                    self.screen = Screen::Menu;
                    self.is_dev_mode = false;
                }
            }
            Screen::SelectVersion => {
                if ctx.input(|i| i.key_pressed(egui::Key::ArrowUp)) {
                    self.keyboard_navigation_active = true;
                    self.scroll_to_selected_version = true;
                    if !self.version_items.is_empty() {
                        self.version_selected_index = (self.version_selected_index + self.version_items.len() - 1) % self.version_items.len();
                        if let Some(item) = self.version_items.get(self.version_selected_index) {
                            if !item.is_disabled {
                                if item.is_local {
                                    self.selected_version = Some("LOCAL".to_string());
                                    self.is_dev_mode = true;
                                } else {
                                    self.selected_version = Some(item.id.clone());
                                    self.is_dev_mode = false;
                                }
                            }
                        }
                    }
                } else if ctx.input(|i| i.key_pressed(egui::Key::ArrowDown)) {
                    self.keyboard_navigation_active = true;
                    self.scroll_to_selected_version = true;
                    if !self.version_items.is_empty() {
                        self.version_selected_index = (self.version_selected_index + 1) % self.version_items.len();
                        if let Some(item) = self.version_items.get(self.version_selected_index) {
                            if !item.is_disabled {
                                if item.is_local {
                                    self.selected_version = Some("LOCAL".to_string());
                                    self.is_dev_mode = true;
                                } else {
                                    self.selected_version = Some(item.id.clone());
                                    self.is_dev_mode = false;
                                }
                            }
                        }
                    }
                } else if ctx.input(|i| i.key_pressed(egui::Key::PageUp)) {
                    self.keyboard_navigation_active = true;
                    self.scroll_to_selected_version = true;
                    if !self.version_items.is_empty() {
                        self.version_selected_index = self.version_selected_index.saturating_sub(5);
                        if let Some(item) = self.version_items.get(self.version_selected_index) {
                            if !item.is_disabled {
                                if item.is_local {
                                    self.selected_version = Some("LOCAL".to_string());
                                    self.is_dev_mode = true;
                                } else {
                                    self.selected_version = Some(item.id.clone());
                                    self.is_dev_mode = false;
                                }
                            }
                        }
                    }
                } else if ctx.input(|i| i.key_pressed(egui::Key::PageDown)) {
                    self.keyboard_navigation_active = true;
                    self.scroll_to_selected_version = true;
                    if !self.version_items.is_empty() {
                        self.version_selected_index = (self.version_selected_index + 5).min(self.version_items.len() - 1);
                        if let Some(item) = self.version_items.get(self.version_selected_index) {
                            if !item.is_disabled {
                                if item.is_local {
                                    self.selected_version = Some("LOCAL".to_string());
                                    self.is_dev_mode = true;
                                } else {
                                    self.selected_version = Some(item.id.clone());
                                    self.is_dev_mode = false;
                                }
                            }
                        }
                    }
                } else if ctx.input(|i| i.key_pressed(egui::Key::Home)) {
                    self.keyboard_navigation_active = true;
                    self.scroll_to_selected_version = true;
                    if !self.version_items.is_empty() {
                        self.version_selected_index = 0;
                        if let Some(item) = self.version_items.get(0) {
                            if !item.is_disabled {
                                if item.is_local {
                                    self.selected_version = Some("LOCAL".to_string());
                                    self.is_dev_mode = true;
                                } else {
                                    self.selected_version = Some(item.id.clone());
                                    self.is_dev_mode = false;
                                }
                            }
                        }
                    }
                } else if ctx.input(|i| i.key_pressed(egui::Key::End)) {
                    self.keyboard_navigation_active = true;
                    self.scroll_to_selected_version = true;
                    if !self.version_items.is_empty() {
                        self.version_selected_index = self.version_items.len() - 1;
                        if let Some(item) = self.version_items.get(self.version_selected_index) {
                            if !item.is_disabled {
                                if item.is_local {
                                    self.selected_version = Some("LOCAL".to_string());
                                    self.is_dev_mode = true;
                                } else {
                                    self.selected_version = Some(item.id.clone());
                                    self.is_dev_mode = false;
                                }
                            }
                        }
                    }
                } else if ctx.input(|i| i.key_pressed(egui::Key::Enter) || i.key_pressed(egui::Key::ArrowRight) || i.key_pressed(egui::Key::Space)) {
                    if let Some(item) = self.version_items.get(self.version_selected_index) {
                        if !item.is_disabled {
                            if item.is_local {
                                self.selected_version = Some("LOCAL".to_string());
                                self.is_dev_mode = true;
                            } else {
                                self.selected_version = Some(item.id.clone());
                                self.is_dev_mode = false;
                            }
                            if self.action == Some(InstallAction::Reset) {
                                self.screen = Screen::ConfirmAction;
                            } else {
                                self.start_action();
                            }
                        }
                    }
                } else if ctx.input(|i| i.key_pressed(egui::Key::Backspace) || i.key_pressed(egui::Key::ArrowLeft) || i.key_pressed(egui::Key::Escape)) {
                    match self.action {
                        Some(InstallAction::Repair) => {
                            self.screen = Screen::Menu;
                        }
                        Some(InstallAction::Reset) => {
                            self.screen = Screen::SelectPath;
                        }
                        _ => {
                            self.screen = Screen::SelectPath;
                        }
                    }
                } else {
                    let num_keys = [
                        (egui::Key::Num1, 0),
                        (egui::Key::Num2, 1),
                        (egui::Key::Num3, 2),
                        (egui::Key::Num4, 3),
                        (egui::Key::Num5, 4),
                        (egui::Key::Num6, 5),
                        (egui::Key::Num7, 6),
                        (egui::Key::Num8, 7),
                        (egui::Key::Num9, 8),
                    ];
                    for (k, idx) in num_keys {
                        if ctx.input(|i| i.key_pressed(k)) && idx < self.version_items.len() {
                            if let Some(item) = self.version_items.get(idx) {
                                if !item.is_disabled {
                                    self.keyboard_navigation_active = true;
                                    self.scroll_to_selected_version = true;
                                    self.version_selected_index = idx;
                                    if item.is_local {
                                        self.selected_version = Some("LOCAL".to_string());
                                        self.is_dev_mode = true;
                                    } else {
                                        self.selected_version = Some(item.id.clone());
                                        self.is_dev_mode = false;
                                    }
                                    break;
                                }
                            }
                        }
                    }
                }
            }
            Screen::SelectPath => {
                let text_focused = ctx.wants_keyboard_input();
                if ctx.input(|i| i.key_pressed(egui::Key::Enter)) {
                    if self.install_path_str.trim().is_empty() {
                        self.install_path_str = self.current_target_path().to_string_lossy().into_owned();
                    }
                    if self.action == Some(InstallAction::Move) || (self.is_dev_mode && self.selected_branch.is_some()) {
                        self.start_action();
                    } else {
                        self.trigger_version_selection();
                    }
                } else if !text_focused {
                    if ctx.input(|i| i.key_pressed(egui::Key::ArrowRight)) {
                        if self.install_path_str.trim().is_empty() {
                            self.install_path_str = self.current_target_path().to_string_lossy().into_owned();
                        }
                        if self.action == Some(InstallAction::Move) || (self.is_dev_mode && self.selected_branch.is_some()) {
                            self.start_action();
                        } else {
                            self.trigger_version_selection();
                        }
                    } else if ctx.input(|i| i.key_pressed(egui::Key::ArrowLeft) || i.key_pressed(egui::Key::Escape)) {
                        if self.is_dev_mode && self.selected_branch.is_some() {
                            self.screen = Screen::SelectBranch;
                        } else {
                            self.screen = Screen::Menu;
                            self.is_dev_mode = false;
                        }
                    }
                }
            }
            Screen::ConfirmAction => {
                if ctx.input(|i| i.key_pressed(egui::Key::Enter) || i.key_pressed(egui::Key::ArrowRight)) {
                    self.start_action();
                } else if ctx.input(|i| i.key_pressed(egui::Key::Backspace) || i.key_pressed(egui::Key::ArrowLeft) || i.key_pressed(egui::Key::Escape)) {
                    if self.action == Some(InstallAction::Reset) {
                        self.screen = Screen::SelectVersion;
                        self.scroll_to_selected_version = true;
                    } else {
                        self.screen = Screen::Menu;
                    }
                }
            }
            Screen::Progress => {}
            Screen::Complete => {
                if ctx.input(|i| i.key_pressed(egui::Key::Enter) || i.key_pressed(egui::Key::ArrowRight) || i.key_pressed(egui::Key::Space)) {
                    if self.launch_on_finish && self.action == Some(InstallAction::InstallUpdate) {
                        launch_installed_badwords(&self.current_target_path());
                    }
                    self.request_close(ctx);
                }
            }
        }

        // ── Główny Panel Aplikacji (Ścisłe wymiary 650x550, jednolita ramka 1px na wszystkich OS) ──
        let (win_w, win_h, margin) = (650.0, 550.0, 0.0);

        egui::CentralPanel::default()
            .frame(egui::Frame::none().fill(egui::Color32::from_rgb(30, 30, 30)).inner_margin(0.0))
            .show(ctx, |ui| {
                ui.set_min_size(egui::vec2(win_w, win_h));
                ui.set_max_size(egui::vec2(win_w, win_h));
                let outer_rect = egui::Rect::from_min_size(ui.min_rect().min, egui::vec2(650.0, 550.0));

                // Ciało Okna (Dokładnie 650x550px)
                egui::Frame::none()
                    .fill(egui::Color32::from_rgb(30, 30, 30))
                    .inner_margin(0.0)
                    .outer_margin(margin)
                    .rounding(0.0)
                    .show(ui, |ui| {
                        ui.set_min_size(egui::vec2(650.0, 550.0));
                        ui.set_max_size(egui::vec2(650.0, 550.0));
                        ui.spacing_mut().item_spacing = egui::vec2(0.0, 0.0);

                        ui.vertical(|ui| {
                            // 1. PASEK TYTUŁOWY (36px, RGB 22, 22, 22)
                            egui::Frame::none()
                                .fill(egui::Color32::from_rgb(22, 22, 22))
                                .rounding(0.0)
                                .inner_margin(0.0)
                                .show(ui, |ui| {
                                    ui.set_min_size(egui::vec2(650.0, 36.0));
                                    ui.set_max_size(egui::vec2(650.0, 36.0));

                                    let title_bar_rect = ui.max_rect();

                                    ui.horizontal(|ui| {
                                        ui.spacing_mut().item_spacing.x = 0.0;
                                        
                                        let (close_rect, min_rect, term_rect) = ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                                            let button_size = [46.0, 36.0];
                                            let stroke = egui::Stroke::new(1.0_f32, egui::Color32::from_gray(215));
                                            
                                            // Zamknij (X)
                                            let (close_rect, close_resp) = ui.allocate_exact_size(button_size.into(), egui::Sense::click());
                                            if close_resp.clicked() { self.request_close(ctx); }
                                            
                                            let is_close_hovered = close_resp.hovered() || ctx.input(|i| i.pointer.hover_pos().is_some_and(|p| close_rect.contains(p)));
                                            if is_close_hovered {
                                                ui.painter().rect_filled(close_rect, 0.0, egui::Color32::from_rgb(190, 45, 45));
                                            }
                                            let center = close_rect.center();
                                            ui.painter().line_segment([center + egui::vec2(-4.5, -4.5), center + egui::vec2(4.5, 4.5)], stroke);
                                            ui.painter().line_segment([center + egui::vec2(-4.5, 4.5), center + egui::vec2(4.5, -4.5)], stroke);
                                            close_resp.on_hover_text(t.close_tooltip);

                                            // Minimalizuj (-)
                                            let (min_rect, min_resp) = ui.allocate_exact_size(button_size.into(), egui::Sense::click());
                                            if min_resp.clicked() { ctx.send_viewport_cmd(egui::ViewportCommand::Minimized(true)); }
                                            
                                            let is_min_hovered = min_resp.hovered() || ctx.input(|i| i.pointer.hover_pos().is_some_and(|p| min_rect.contains(p)));
                                            if is_min_hovered {
                                                ui.painter().rect_filled(min_rect, 0.0, egui::Color32::from_white_alpha(15));
                                            }
                                            let m_center = min_rect.center();
                                            ui.painter().line_segment([m_center + egui::vec2(-4.5, 0.0), m_center + egui::vec2(4.5, 0.0)], stroke);
                                            min_resp.on_hover_text(t.minimize_tooltip);

                                            // Przycisk Terminala (Wektorowy prompt '>' i kursor '_')
                                            let term_size = [36.0, 36.0];
                                            let (term_rect, term_resp) = ui.allocate_exact_size(term_size.into(), egui::Sense::click());
                                            if term_resp.clicked() {
                                                self.toggle_terminal();
                                            }
                                            let is_term_hovered = term_resp.hovered() || ctx.input(|i| i.pointer.hover_pos().is_some_and(|p| term_rect.contains(p)));
                                            let term_stroke_color = if is_term_hovered {
                                                ui.painter().rect_filled(term_rect, 0.0, egui::Color32::from_white_alpha(15));
                                                egui::Color32::WHITE
                                            } else {
                                                egui::Color32::from_gray(180)
                                            };
                                            let t_center = term_rect.center();
                                            let t_stroke = egui::Stroke::new(1.6_f32, term_stroke_color);
                                            let p1 = t_center + egui::vec2(-6.0, -4.5);
                                            let p2 = t_center + egui::vec2(-1.5, 0.0);
                                            let p3 = t_center + egui::vec2(-6.0, 4.5);
                                            ui.painter().line_segment([p1, p2], t_stroke);
                                            ui.painter().line_segment([p2, p3], t_stroke);
                                            let c1 = t_center + egui::vec2(0.5, 4.5);
                                            let c2 = t_center + egui::vec2(6.5, 4.5);
                                            ui.painter().line_segment([c1, c2], t_stroke);
                                            term_resp.on_hover_text(t.terminal_tooltip);
                                            
                                            // Lewa strona (ikona + tytuł)
                                            ui.with_layout(egui::Layout::left_to_right(egui::Align::Center), |ui| {
                                                ui.add_space(10.0);
                                                ui.add(
                                                    egui::Image::new(egui::include_image!("../../assets/icons/icon_monochrome_nobg.png"))
                                                        .max_height(16.0)
                                                );
                                                ui.add_space(8.0);
                                                ui.label(
                                                    egui::RichText::new("BadWords Setup")
                                                        .size(13.0)
                                                        .color(egui::Color32::from_gray(215))
                                                );
                                            });

                                            (close_rect, min_rect, term_rect)
                                        }).inner;

                                        // Drag okna (wykluczając przyciski)
                                        if ctx.input(|i| i.pointer.button_pressed(egui::PointerButton::Primary)) {
                                            if let Some(pos) = ctx.input(|i| i.pointer.latest_pos()) {
                                                if title_bar_rect.contains(pos) && !close_rect.contains(pos) && !min_rect.contains(pos) && !term_rect.contains(pos) {
                                                    ctx.send_viewport_cmd(egui::ViewportCommand::StartDrag);
                                                }
                                            }
                                        }
                                    });
                                });

                            // 2. GŁÓWNY OBSZAR ZAWARTOSCI (650x459px, ścisłe ograniczenie szerokości)
                            egui::Frame::none()
                                .fill(egui::Color32::from_rgb(30, 30, 30))
                                .rounding(0.0)
                                .inner_margin(0.0)
                                .show(ui, |ui| {
                                    ui.set_min_size(egui::vec2(650.0, 459.0));
                                    ui.set_max_size(egui::vec2(650.0, 459.0));

                                    ui.horizontal(|ui| {
                                        ui.spacing_mut().item_spacing.x = 0.0;

                                        // Lewy Panel: Banner Wizualny (210x459px z zachowaniem 100% proporcji logo)
                                        let banner_size = egui::vec2(210.0, 459.0);
                                        let (banner_rect, _) = ui.allocate_exact_size(banner_size, egui::Sense::hover());
                                        let uv_y_crop = (515.0_f32 - 459.0_f32) / (2.0 * 515.0_f32);
                                        let uv_rect = egui::Rect::from_min_max(
                                            egui::pos2(0.0, uv_y_crop),
                                            egui::pos2(1.0, 1.0 - uv_y_crop),
                                        );
                                        egui::Image::new(egui::include_image!("../setup-banner.png"))
                                            .uv(uv_rect)
                                            .paint_at(ui, banner_rect);

                                        // Prawy Panel: Zawartość Ekranu w układzie pionowym (440x459px z 24px marginesem)
                                        ui.allocate_ui_with_layout(
                                            egui::vec2(440.0, 459.0),
                                            egui::Layout::top_down(egui::Align::LEFT),
                                            |ui| {
                                                egui::Frame::none()
                                                    .inner_margin(egui::Margin { left: 24.0, right: 24.0, top: 24.0, bottom: 20.0 })
                                                    .show(ui, |ui| {
                                                        ui.set_width(392.0);
                                                        ui.style_mut().wrap = Some(true);

                                                        match self.screen {
                                                            Screen::Welcome => {
                                                                ui.heading(
                                                                    egui::RichText::new(t.welcome_title)
                                                                        .size(21.0)
                                                                        .strong()
                                                                        .color(egui::Color32::WHITE)
                                                                );
                                                                ui.add_space(16.0);
                                                                
                                                                let mut intro_job = egui::text::LayoutJob::default();
                                                                intro_job.append(
                                                                    t.welcome_intro_prefix,
                                                                    0.0,
                                                                    egui::TextFormat {
                                                                        font_id: egui::FontId::proportional(13.5),
                                                                        color: egui::Color32::from_gray(215),
                                                                        ..Default::default()
                                                                    },
                                                                );
                                                                intro_job.append(
                                                                    &format!(" {}", self.detected_version),
                                                                    0.0,
                                                                    egui::TextFormat {
                                                                        font_id: egui::FontId::proportional(13.5),
                                                                        color: egui::Color32::WHITE,
                                                                        ..Default::default()
                                                                    },
                                                                );
                                                                intro_job.append(
                                                                    ".",
                                                                    0.0,
                                                                    egui::TextFormat {
                                                                        font_id: egui::FontId::proportional(13.5),
                                                                        color: egui::Color32::from_gray(215),
                                                                        ..Default::default()
                                                                    },
                                                                );
                                                                ui.label(intro_job);
                                                                
                                                                ui.add_space(12.0);
                                                                ui.label(
                                                                    egui::RichText::new(t.welcome_close_apps)
                                                                        .size(13.5)
                                                                        .color(egui::Color32::from_gray(215))
                                                                );
                                                                ui.add_space(12.0);
                                                                ui.label(
                                                                    egui::RichText::new(t.welcome_prompt)
                                                                        .size(13.5)
                                                                        .color(egui::Color32::from_gray(215))
                                                                );
                                                            }

                                                            Screen::Menu => {
                                                                ui.heading(
                                                                    egui::RichText::new(t.menu_title)
                                                                        .size(20.0)
                                                                        .strong()
                                                                        .color(egui::Color32::WHITE)
                                                                );
                                                                ui.add_space(4.0);
                                                                ui.label(
                                                                    egui::RichText::new(t.menu_prompt)
                                                                        .size(12.0)
                                                                        .color(egui::Color32::from_gray(180))
                                                                );
                                                                ui.add_space(10.0);

                                                                // 1. Standard Install / Update
                                                                if render_menu_option(
                                                                    ui,
                                                                    ctx,
                                                                    "1",
                                                                    egui::Color32::from_rgb(52, 211, 153),
                                                                    t.opt_install_title,
                                                                    t.opt_install_desc,
                                                                    self.keyboard_navigation_active && self.menu_selected_index == 0,
                                                                ) {
                                                                    self.menu_selected_index = 0;
                                                                    self.select_menu_option(0);
                                                                }
                                                                ui.add_space(3.0);

                                                                // 2. Repair Installation
                                                                if render_menu_option(
                                                                    ui,
                                                                    ctx,
                                                                    "2",
                                                                    egui::Color32::from_rgb(56, 189, 248),
                                                                    t.opt_repair_title,
                                                                    t.opt_repair_desc,
                                                                    self.keyboard_navigation_active && self.menu_selected_index == 1,
                                                                ) {
                                                                    self.menu_selected_index = 1;
                                                                    self.select_menu_option(1);
                                                                }
                                                                ui.add_space(3.0);

                                                                // 3. Move Installation
                                                                if render_menu_option(
                                                                    ui,
                                                                    ctx,
                                                                    "3",
                                                                    egui::Color32::from_rgb(129, 140, 248),
                                                                    t.opt_move_title,
                                                                    t.opt_move_desc,
                                                                    self.keyboard_navigation_active && self.menu_selected_index == 2,
                                                                ) {
                                                                    self.menu_selected_index = 2;
                                                                    self.select_menu_option(2);
                                                                }
                                                                ui.add_space(3.0);

                                                                // 4. Complete Reset
                                                                if render_menu_option(
                                                                    ui,
                                                                    ctx,
                                                                    "4",
                                                                    egui::Color32::from_rgb(251, 191, 36),
                                                                    t.opt_reset_title,
                                                                    t.opt_reset_desc,
                                                                    self.keyboard_navigation_active && self.menu_selected_index == 3,
                                                                ) {
                                                                    self.menu_selected_index = 3;
                                                                    self.select_menu_option(3);
                                                                }
                                                                ui.add_space(3.0);

                                                                // 5. Uninstall
                                                                if render_menu_option(
                                                                    ui,
                                                                    ctx,
                                                                    "5",
                                                                    egui::Color32::from_rgb(248, 113, 113),
                                                                    t.opt_uninstall_title,
                                                                    t.opt_uninstall_desc,
                                                                    self.keyboard_navigation_active && self.menu_selected_index == 4,
                                                                ) {
                                                                    self.menu_selected_index = 4;
                                                                    self.select_menu_option(4);
                                                                }
                                                            }

                                                            Screen::SelectBranch => {
                                                                ui.heading(
                                                                    egui::RichText::new("Developer Mode: Select Branch")
                                                                        .size(20.0)
                                                                        .strong()
                                                                        .color(egui::Color32::from_rgb(147, 197, 253))
                                                                );
                                                                ui.add_space(4.0);
                                                                ui.label(
                                                                    egui::RichText::new("Select a Git branch to install. A .no_self_upgrade flag will be set to prevent automatic updater self-upgrades.")
                                                                        .size(12.0)
                                                                        .color(egui::Color32::from_gray(180))
                                                                );
                                                                ui.add_space(10.0);

                                                                if self.branch_fetching {
                                                                    ui.horizontal(|ui| {
                                                                        ui.spinner();
                                                                        ui.add_space(8.0);
                                                                        ui.label(
                                                                            egui::RichText::new("Fetching branch list from GitHub...")
                                                                                .size(13.0)
                                                                                .color(egui::Color32::WHITE)
                                                                        );
                                                                    });
                                                                } else if self.branches.is_empty() {
                                                                    ui.label(
                                                                        egui::RichText::new("Could not fetch branches from repository. Check your internet connection.")
                                                                            .size(13.0)
                                                                            .color(egui::Color32::from_rgb(248, 113, 113))
                                                                    );
                                                                    ui.add_space(8.0);
                                                                    if custom_button(ui, ctx, [120.0, 30.0], "Retry") {
                                                                        self.trigger_developer_mode();
                                                                    }
                                                                } else {
                                                                    let mut clicked_idx = None;
                                                                    let mut double_clicked_idx = None;
                                                                    egui::ScrollArea::vertical()
                                                                        .max_height(240.0)
                                                                        .auto_shrink([false, false])
                                                                        .show(ui, |ui| {
                                                                            for (idx, branch) in self.branches.iter().enumerate() {
                                                                                let is_selected = idx == self.branch_selected_index;
                                                                                let (rect, resp) = ui.allocate_exact_size(
                                                                                    egui::vec2(380.0, 32.0),
                                                                                    egui::Sense::click(),
                                                                                );
                                                                                let is_hovered = resp.hovered() || ctx.input(|i| i.pointer.hover_pos().is_some_and(|p| rect.contains(p)));
                                                                                if is_selected && self.scroll_to_selected_branch {
                                                                                    resp.scroll_to_me(None);
                                                                                }

                                                                                let bg_color = if is_selected {
                                                                                    egui::Color32::from_rgb(45, 55, 72)
                                                                                } else if is_hovered {
                                                                                    egui::Color32::from_rgb(38, 38, 38)
                                                                                } else {
                                                                                    egui::Color32::from_rgb(28, 28, 28)
                                                                                };

                                                                                let border_stroke = if is_selected {
                                                                                    egui::Stroke::new(1.0_f32, egui::Color32::from_rgb(147, 197, 253))
                                                                                } else {
                                                                                    egui::Stroke::new(1.0_f32, egui::Color32::from_rgb(50, 50, 50))
                                                                                };

                                                                                ui.painter().rect(rect, 4.0, bg_color, border_stroke);

                                                                                let text_color = if is_selected {
                                                                                    egui::Color32::WHITE
                                                                                } else if is_hovered {
                                                                                    egui::Color32::from_gray(240)
                                                                                } else {
                                                                                    egui::Color32::from_gray(200)
                                                                                };

                                                                                let icon_text = if branch.contains("local") {
                                                                                    "[Local] "
                                                                                } else if branch == "main" || branch == "master" {
                                                                                    "[Main] "
                                                                                } else {
                                                                                    "       "
                                                                                };
                                                                                let display_text = format!("{}{}", icon_text, branch);

                                                                                ui.painter().text(
                                                                                    egui::pos2(rect.min.x + 12.0, rect.center().y),
                                                                                    egui::Align2::LEFT_CENTER,
                                                                                    display_text,
                                                                                    egui::FontId::proportional(13.0),
                                                                                    text_color,
                                                                                );

                                                                                if resp.double_clicked() {
                                                                                    double_clicked_idx = Some(idx);
                                                                                } else if resp.clicked() {
                                                                                    clicked_idx = Some(idx);
                                                                                }

                                                                                ui.add_space(4.0);
                                                                            }
                                                                        });
                                                                    self.scroll_to_selected_branch = false;

                                                                    if let Some(idx) = double_clicked_idx {
                                                                        self.branch_selected_index = idx;
                                                                        self.selected_branch = self.branches.get(idx).cloned();
                                                                        self.select_menu_option(0);
                                                                    } else if let Some(idx) = clicked_idx {
                                                                        self.branch_selected_index = idx;
                                                                        self.selected_branch = self.branches.get(idx).cloned();
                                                                    }
                                                                }
                                                            }

                                                            Screen::SelectVersion => {
                                                                let title_text = match self.language {
                                                                    Language::Pl => "Wybierz wersję BadWords",
                                                                    Language::De => "BadWords Version wählen",
                                                                    Language::Es => "Seleccionar versión de BadWords",
                                                                    Language::Fr => "Choisir la version de BadWords",
                                                                    Language::It => "Seleziona versione di BadWords",
                                                                    Language::Nl => "Kies BadWords versie",
                                                                    Language::Pt => "Selecionar versão do BadWords",
                                                                    Language::Ru => "Выберите версию BadWords",
                                                                    Language::Uk => "Оберіть версію BadWords",
                                                                    Language::Zh => "选择 BadWords 版本",
                                                                    Language::En => "Select BadWords Version",
                                                                };
                                                                ui.heading(
                                                                    egui::RichText::new(title_text)
                                                                        .size(20.0)
                                                                        .strong()
                                                                        .color(egui::Color32::WHITE)
                                                                );
                                                                ui.add_space(4.0);
                                                                let desc_text = match self.language {
                                                                    Language::Pl => "Wybierz wersję do zainstalowania.",
                                                                    Language::De => "Wählen Sie eine Version zur Installation.",
                                                                    Language::Es => "Seleccione una versión para instalar.",
                                                                    Language::Fr => "Sélectionnez une version à installer.",
                                                                    Language::It => "Seleziona una versione da installare.",
                                                                    Language::Nl => "Selecteer een versie om te installeren.",
                                                                    Language::Pt => "Selecione uma versão para instalar.",
                                                                    Language::Ru => "Выберите версию для установки.",
                                                                    Language::Uk => "Виберіть версію для встановлення.",
                                                                    Language::Zh => "请选择要安装的版本。",
                                                                    Language::En => "Select the version to install.",
                                                                };
                                                                ui.label(
                                                                    egui::RichText::new(desc_text)
                                                                        .size(12.0)
                                                                        .color(egui::Color32::from_gray(180))
                                                                );
                                                                ui.add_space(12.0);

                                                                if self.version_fetching && self.version_items.is_empty() {
                                                                    ui.horizontal(|ui| {
                                                                        ui.spinner();
                                                                        ui.add_space(8.0);
                                                                        ui.label(
                                                                            egui::RichText::new("Fetching releases from GitHub...")
                                                                                .size(13.0)
                                                                                .color(egui::Color32::WHITE)
                                                                        );
                                                                    });
                                                                } else if self.version_items.is_empty() {
                                                                    ui.label(
                                                                        egui::RichText::new("Could not fetch releases from repository. Check your internet connection.")
                                                                            .size(13.0)
                                                                            .color(egui::Color32::from_rgb(248, 113, 113))
                                                                    );
                                                                    ui.add_space(8.0);
                                                                    if custom_button(ui, ctx, [120.0, 30.0], "Retry") {
                                                                        self.trigger_version_selection();
                                                                    }
                                                                } else {
                                                                    let mut clicked_idx = None;
                                                                    let mut double_clicked_idx = None;
                                                                    egui::ScrollArea::vertical()
                                                                        .max_height(245.0)
                                                                        .auto_shrink([false, false])
                                                                        .show(ui, |ui| {
                                                                            let row_height = 36.0;
                                                                            let pad_x = 14.0;
                                                                            let row_width = ui.available_width();

                                                                            for (idx, entry) in self.version_items.iter().enumerate() {
                                                                                let is_selected = idx == self.version_selected_index;
                                                                                let is_disabled = entry.is_disabled;
                                                                                let (rect, resp) = ui.allocate_exact_size(
                                                                                    egui::vec2(row_width, row_height),
                                                                                    egui::Sense::click(),
                                                                                );
                                                                                let is_hovered = !is_disabled && (resp.hovered() || ctx.input(|i| i.pointer.hover_pos().is_some_and(|p| rect.contains(p))));
                                                                                if is_selected && self.scroll_to_selected_version {
                                                                                    resp.scroll_to_me(None);
                                                                                }

                                                                                let bg_color = if is_disabled {
                                                                                    if is_selected {
                                                                                        egui::Color32::from_rgb(26, 26, 26)
                                                                                    } else {
                                                                                        egui::Color32::from_rgb(18, 18, 18)
                                                                                    }
                                                                                } else if is_selected {
                                                                                    if entry.is_installed {
                                                                                        egui::Color32::from_rgb(30, 20, 42)
                                                                                    } else if entry.is_local {
                                                                                        egui::Color32::from_rgb(20, 32, 48)
                                                                                    } else if entry.is_latest {
                                                                                        egui::Color32::from_rgb(20, 42, 26)
                                                                                    } else {
                                                                                        egui::Color32::from_rgb(32, 38, 46)
                                                                                    }
                                                                                } else if is_hovered {
                                                                                    egui::Color32::from_rgb(35, 35, 35)
                                                                                } else {
                                                                                    egui::Color32::from_rgb(24, 24, 24)
                                                                                };

                                                                                let border_color = if is_disabled {
                                                                                    egui::Color32::from_rgb(38, 38, 38)
                                                                                } else if is_selected {
                                                                                    if entry.is_installed {
                                                                                        egui::Color32::from_rgb(192, 132, 252)
                                                                                    } else if entry.is_local {
                                                                                        egui::Color32::from_rgb(96, 165, 250)
                                                                                    } else if entry.is_latest {
                                                                                        egui::Color32::from_rgb(0x3c, 0x9a, 0x3d)
                                                                                    } else {
                                                                                        egui::Color32::from_rgb(147, 197, 253)
                                                                                    }
                                                                                } else if is_hovered {
                                                                                    egui::Color32::from_rgb(60, 60, 60)
                                                                                } else {
                                                                                    egui::Color32::from_rgb(40, 40, 40)
                                                                                };

                                                                                ui.painter().rect(rect, 5.0, bg_color, egui::Stroke::new(1.0_f32, border_color));

                                                                                let text_color = if is_disabled {
                                                                                    egui::Color32::from_gray(105)
                                                                                } else if is_selected {
                                                                                    egui::Color32::WHITE
                                                                                } else if entry.is_installed {
                                                                                    egui::Color32::from_rgb(233, 213, 255)
                                                                                } else if entry.is_local {
                                                                                    egui::Color32::from_rgb(147, 197, 253)
                                                                                } else if entry.is_latest {
                                                                                    egui::Color32::from_rgb(0x3c, 0x9a, 0x3d)
                                                                                } else if is_hovered {
                                                                                    egui::Color32::from_gray(235)
                                                                                } else {
                                                                                    egui::Color32::from_gray(195)
                                                                                };

                                                                                // Left aligned version number (exactly pad_x from left edge)
                                                                                ui.painter().text(
                                                                                    egui::pos2(rect.min.x + pad_x, rect.center().y),
                                                                                    egui::Align2::LEFT_CENTER,
                                                                                    &entry.display_text,
                                                                                    egui::FontId::proportional(13.5),
                                                                                    text_color,
                                                                                );

                                                                                // Right aligned badge (exactly pad_x from right edge)
                                                                                if let Some(ref badge_text) = entry.badge {
                                                                                    let badge_color = if is_disabled {
                                                                                        egui::Color32::from_gray(120)
                                                                                    } else if entry.is_installed {
                                                                                        egui::Color32::from_rgb(192, 132, 252)
                                                                                    } else if entry.is_prerelease {
                                                                                        egui::Color32::from_rgb(245, 158, 11)
                                                                                    } else if entry.is_local {
                                                                                        egui::Color32::from_rgb(147, 197, 253)
                                                                                    } else {
                                                                                        egui::Color32::from_rgb(0x3c, 0x9a, 0x3d)
                                                                                    };

                                                                                    ui.painter().text(
                                                                                        egui::pos2(rect.max.x - pad_x, rect.center().y),
                                                                                        egui::Align2::RIGHT_CENTER,
                                                                                        badge_text,
                                                                                        egui::FontId::proportional(11.5),
                                                                                        badge_color,
                                                                                    );
                                                                                }

                                                                                if is_disabled {
                                                                                    if resp.hovered() {
                                                                                        if let Some(ref reason) = entry.disabled_reason {
                                                                                            resp.clone().on_hover_text(reason);
                                                                                        }
                                                                                    }
                                                                                } else {
                                                                                    if resp.double_clicked() {
                                                                                        double_clicked_idx = Some(idx);
                                                                                    } else if resp.clicked() {
                                                                                        clicked_idx = Some(idx);
                                                                                    }
                                                                                }

                                                                                ui.add_space(5.0);
                                                                            }
                                                                        });
                                                                    self.scroll_to_selected_version = false;

                                                                    if let Some(curr) = self.version_items.get(self.version_selected_index) {
                                                                        if curr.is_disabled {
                                                                            ui.add_space(6.0);
                                                                            ui.label(
                                                                                egui::RichText::new(curr.disabled_reason.as_deref().unwrap_or(t.legacy_version_disabled_notice))
                                                                                    .size(11.5)
                                                                                    .color(egui::Color32::from_rgb(248, 113, 113))
                                                                            );
                                                                        }
                                                                    }

                                                                    if let Some(idx) = double_clicked_idx {
                                                                        if let Some(item) = self.version_items.get(idx) {
                                                                            if !item.is_disabled {
                                                                                self.version_selected_index = idx;
                                                                                if item.is_local {
                                                                                    self.selected_version = Some("LOCAL".to_string());
                                                                                    self.is_dev_mode = true;
                                                                                } else {
                                                                                    self.selected_version = Some(item.id.clone());
                                                                                    self.is_dev_mode = false;
                                                                                }
                                                                                if self.action == Some(InstallAction::Reset) {
                                                                                    self.screen = Screen::ConfirmAction;
                                                                                } else {
                                                                                    self.start_action();
                                                                                }
                                                                            }
                                                                        }
                                                                    } else if let Some(idx) = clicked_idx {
                                                                        if let Some(item) = self.version_items.get(idx) {
                                                                            if !item.is_disabled {
                                                                                self.version_selected_index = idx;
                                                                                if item.is_local {
                                                                                    self.selected_version = Some("LOCAL".to_string());
                                                                                    self.is_dev_mode = true;
                                                                                } else {
                                                                                    self.selected_version = Some(item.id.clone());
                                                                                    self.is_dev_mode = false;
                                                                                }
                                                                            }
                                                                        }
                                                                    }
                                                                }
                                                            }

                                                            Screen::SelectPath => {
                                                                let is_move = self.action == Some(InstallAction::Move);
                                                                let is_reset = self.action == Some(InstallAction::Reset);
                                                                let heading_title = if self.is_dev_mode && self.selected_branch.is_some() {
                                                                    format!("Developer Install ({})", self.selected_branch.as_deref().unwrap_or("Dev"))
                                                                } else if is_move {
                                                                    t.opt_move_title.to_string()
                                                                } else if is_reset {
                                                                    t.reset_path_title.to_string()
                                                                } else {
                                                                    t.select_path_title.to_string()
                                                                };
                                                                ui.heading(
                                                                    egui::RichText::new(heading_title)
                                                                        .size(20.0)
                                                                        .strong()
                                                                        .color(egui::Color32::WHITE)
                                                                );
                                                                ui.add_space(6.0);
                                                                
                                                                let desc_text = if self.is_dev_mode && self.selected_branch.is_some() {
                                                                    "Choose the destination folder. Updater self-upgrade will be disabled."
                                                                } else if is_reset {
                                                                    t.reset_path_label
                                                                } else {
                                                                    t.select_path_label
                                                                };
                                                                ui.label(
                                                                    egui::RichText::new(desc_text)
                                                                        .size(13.0)
                                                                        .color(egui::Color32::from_gray(215))
                                                                );
                                                                
                                                                if let Some(ref detected) = self.detected_existing {
                                                                    ui.add_space(6.0);
                                                                    ui.label(
                                                                        egui::RichText::new(format!("Existing: {}", detected.display()))
                                                                            .size(11.5)
                                                                            .color(egui::Color32::from_rgb(52, 211, 153))
                                                                    );
                                                                }

                                                                ui.add_space(14.0);

                                                                // Czysty input ścieżki i przycisk Przeglądaj
                                                                ui.horizontal(|ui| {
                                                                    egui::Frame::none()
                                                                        .fill(egui::Color32::from_rgb(38, 38, 38))
                                                                        .stroke(egui::Stroke::new(1.0_f32, egui::Color32::from_rgb(68, 68, 68)))
                                                                        .inner_margin(egui::Margin::symmetric(10.0, 7.0))
                                                                        .rounding(3.0)
                                                                        .show(ui, |ui| {
                                                                            let text_resp = ui.add_sized(
                                                                                [270.0, 20.0],
                                                                                egui::TextEdit::singleline(&mut self.install_path_str)
                                                                                    .frame(false)
                                                                                    .text_color(egui::Color32::WHITE)
                                                                                    .font(egui::FontId::proportional(13.0))
                                                                            );
                                                                            if text_resp.changed() {
                                                                                let p = self.current_target_path();
                                                                                let is_bw = p.join("main.py").is_file() || p.join("src").join("main.py").is_file();
                                                                                if is_bw {
                                                                                    self.detected_existing = Some(p);
                                                                                }
                                                                                self.update_version_items(&self.versions.clone());
                                                                            }
                                                                        });
                                                                    
                                                                    ui.add_space(6.0);
                                                                    
                                                                    if custom_button(ui, ctx, [90.0, 36.0], t.browse_btn) {
                                                                        if let Some(folder) = dialogs::pick_folder(Some(&self.install_path_str)) {
                                                                            let picked = PathBuf::from(folder.trim());
                                                                            let name_lower = picked.file_name()
                                                                                .map(|n| n.to_string_lossy().to_lowercase())
                                                                                .unwrap_or_default();
                                                                            let is_badwords_dir = name_lower.contains("badwords");
                                                                            let has_badwords_files = picked.join("main.py").is_file()
                                                                                || picked.join("src").join("main.py").is_file()
                                                                                || picked.join(".version").is_file()
                                                                                || picked.join("badwords-installer").is_file()
                                                                                || picked.join("BadWords").is_file()
                                                                                || picked.join("BadWords.exe").is_file();

                                                                            let final_path = if !is_badwords_dir && !has_badwords_files {
                                                                                picked.join("BadWords")
                                                                            } else {
                                                                                picked
                                                                            };
                                                                            self.install_path_str = final_path.to_string_lossy().into_owned();
                                                                            if has_badwords_files || is_badwords_dir {
                                                                                self.detected_existing = Some(final_path.clone());
                                                                            }
                                                                            self.update_version_items(&self.versions.clone());
                                                                        }
                                                                    }
                                                                });
                                                                
                                                                ui.add_space(16.0);
                                                                ui.checkbox(&mut self.create_desktop_shortcut, t.shortcut_desktop);

                                                                #[cfg(not(target_os = "macos"))]
                                                                {
                                                                    ui.add_space(8.0);
                                                                    ui.checkbox(&mut self.create_start_menu_shortcut, t.shortcut_menu);
                                                                }

                                                                ui.add_space(14.0);
                                                                let req_disk_msg = self.get_required_disk_space_text(&t);
                                                                ui.label(
                                                                    egui::RichText::new(req_disk_msg)
                                                                        .size(11.5)
                                                                        .color(egui::Color32::from_gray(160))
                                                                );
                                                            }

                                                            Screen::ConfirmAction => {
                                                                let is_uninstall = self.action == Some(InstallAction::Uninstall);
                                                                ui.heading(
                                                                    egui::RichText::new(t.confirm_title)
                                                                        .size(20.0)
                                                                        .strong()
                                                                        .color(if is_uninstall { egui::Color32::from_rgb(248, 113, 113) } else { egui::Color32::from_rgb(251, 191, 36) })
                                                                );
                                                                ui.add_space(14.0);

                                                                if is_uninstall {
                                                                    ui.label(
                                                                        egui::RichText::new(t.confirm_uninstall_warn)
                                                                            .size(13.5)
                                                                            .color(egui::Color32::from_gray(220))
                                                                    );
                                                                    ui.add_space(8.0);
                                                                    let target_display = self.current_target_path();
                                                                    ui.label(
                                                                        egui::RichText::new(format!("Target: {}", target_display.display()))
                                                                            .size(12.0)
                                                                            .monospace()
                                                                            .color(egui::Color32::from_rgb(248, 113, 113))
                                                                    );
                                                                    if self.has_auto_python_marker {
                                                                        ui.add_space(14.0);
                                                                        ui.checkbox(
                                                                            &mut self.uninstall_system_python,
                                                                            egui::RichText::new(t.checkbox_uninstall_python)
                                                                                .size(13.0)
                                                                                .color(egui::Color32::from_rgb(251, 191, 36))
                                                                        );
                                                                    }
                                                                } else {
                                                                    ui.label(
                                                                        egui::RichText::new(t.confirm_reset_warn)
                                                                            .size(13.5)
                                                                            .color(egui::Color32::from_gray(220))
                                                                    );
                                                                    ui.add_space(8.0);
                                                                    let target_display = self.current_target_path();
                                                                    ui.label(
                                                                        egui::RichText::new(format!("Target: {}", target_display.display()))
                                                                            .size(12.0)
                                                                            .monospace()
                                                                            .color(egui::Color32::from_rgb(251, 191, 36))
                                                                    );
                                                                    if let Some(ref ver) = self.selected_version {
                                                                        ui.add_space(4.0);
                                                                        ui.label(
                                                                            egui::RichText::new(format!("Version: {}", ver))
                                                                                .size(12.0)
                                                                                .monospace()
                                                                                .color(egui::Color32::from_rgb(147, 197, 253))
                                                                        );
                                                                    }
                                                                    if let Some(ref old) = self.detected_existing {
                                                                        if old != &target_display {
                                                                            ui.add_space(4.0);
                                                                            ui.label(
                                                                                egui::RichText::new(format!("Previous install will also be cleaned: {}", old.display()))
                                                                                    .size(11.5)
                                                                                    .monospace()
                                                                                    .color(egui::Color32::from_rgb(248, 113, 113))
                                                                            );
                                                                        }
                                                                    }
                                                                }
                                                            }

                                                            Screen::Progress => {
                                                                let title = match self.action {
                                                                    Some(InstallAction::Repair) => match self.language {
                                                                        Language::Pl => "Naprawianie BadWords...",
                                                                        Language::De => "BadWords reparieren...",
                                                                        Language::Es => "Reparando BadWords...",
                                                                        Language::Fr => "Réparation de BadWords...",
                                                                        Language::It => "Riparazione di BadWords...",
                                                                        Language::Nl => "BadWords repareren...",
                                                                        Language::Pt => "Reparando o BadWords...",
                                                                        Language::Ru => "Восстановление BadWords...",
                                                                        Language::Uk => "Відновлення BadWords...",
                                                                        _ => "Repairing BadWords...",
                                                                    },
                                                                    Some(InstallAction::Move) => match self.language {
                                                                        Language::Pl => "Przenoszenie BadWords...",
                                                                        Language::De => "BadWords verschieben...",
                                                                        Language::Es => "Moviendo BadWords...",
                                                                        Language::Fr => "Déplacement de BadWords...",
                                                                        Language::It => "Spostamento di BadWords...",
                                                                        Language::Nl => "BadWords verplaatsen...",
                                                                        Language::Pt => "Movendo o BadWords...",
                                                                        Language::Ru => "Перемещение BadWords...",
                                                                        Language::Uk => "Переміщення BadWords...",
                                                                        _ => "Relocating BadWords...",
                                                                    },
                                                                    Some(InstallAction::Reset) => match self.language {
                                                                        Language::Pl => "Resetowanie i ponowna instalacja...",
                                                                        Language::De => "Zurücksetzen & Neuinstallation...",
                                                                        Language::Es => "Restableciendo y reinstalando...",
                                                                        Language::Fr => "Réinitialisation et réinstallation...",
                                                                        Language::It => "Ripristino e reinstallazione...",
                                                                        Language::Nl => "Resetten en opnieuw installeren...",
                                                                        Language::Pt => "Redefinindo e reinstalando...",
                                                                        Language::Ru => "Сброс и переустановка...",
                                                                        Language::Uk => "Скидання та перевстановлення...",
                                                                        _ => "Resetting & Reinstalling...",
                                                                    },
                                                                    Some(InstallAction::Uninstall) => match self.language {
                                                                        Language::Pl => "Odinstalowywanie BadWords...",
                                                                        Language::De => "BadWords deinstallieren...",
                                                                        Language::Es => "Desinstalando BadWords...",
                                                                        Language::Fr => "Désinstallation de BadWords...",
                                                                        Language::It => "Disinstallazione di BadWords...",
                                                                        Language::Nl => "BadWords verwijderen...",
                                                                        Language::Pt => "Desinstalando o BadWords...",
                                                                        Language::Ru => "Удаление BadWords...",
                                                                        Language::Uk => "Видалення BadWords...",
                                                                        _ => "Uninstalling BadWords...",
                                                                    },
                                                                    _ => match self.language {
                                                                        Language::Pl => "Instalowanie BadWords...",
                                                                        Language::De => "BadWords installieren...",
                                                                        Language::Es => "Instalando BadWords...",
                                                                        Language::Fr => "Installation de BadWords...",
                                                                        Language::It => "Installazione di BadWords...",
                                                                        Language::Nl => "BadWords installeren...",
                                                                        Language::Pt => "Instalando o BadWords...",
                                                                        Language::Ru => "Установка BadWords...",
                                                                        Language::Uk => "Встановлення BadWords...",
                                                                        _ => "Installing BadWords...",
                                                                    },
                                                                };
                                                                ui.heading(
                                                                    egui::RichText::new(title)
                                                                        .size(20.0)
                                                                        .strong()
                                                                        .color(egui::Color32::WHITE)
                                                                );
                                                                ui.add_space(18.0);

                                                                // Płynny, dwupoziomowy pasek postępu ze statusem przetłumaczonym na żywo na wybrany język
                                                                let disp_title = i18n::translate_phrase(&self.status_title, self.language);
                                                                let disp_details = i18n::translate_phrase(&self.status_details, self.language);
                                                                render_badwords_dual_progress(
                                                                    ui,
                                                                    ctx,
                                                                    self.displayed_progress,
                                                                    self.displayed_sub_progress,
                                                                    &disp_title,
                                                                    &disp_details,
                                                                );
                                                            }

                                                            Screen::Complete => {
                                                                render_complete_screen(
                                                                    ui,
                                                                    self.language,
                                                                    &t,
                                                                    self.action,
                                                                    self.operation_success,
                                                                    &self.status_title,
                                                                    &mut self.launch_on_finish,
                                                                );
                                                            }
                                                        }
                                                    });
                                            },
                                        );
                                    });
                                });

                            // 3. STOPKA (55px, RGB 24, 24, 24)
                            egui::Frame::none()
                                .fill(egui::Color32::from_rgb(24, 24, 24))
                                .rounding(0.0)
                                .inner_margin(egui::Margin::symmetric(20.0, 11.5))
                                .show(ui, |ui| {
                                    ui.set_min_size(egui::vec2(610.0, 32.0));
                                    ui.set_max_size(egui::vec2(610.0, 32.0));

                                    ui.horizontal(|ui| {
                                        // Wybór Języka - czysty tekst (np. "Polski") w stylu przycisków
                                        let lang_text = self.language.display_name();
                                        let lang_btn_size = [100.0, 32.0];
                                        let (lang_rect, lang_resp) = ui.allocate_exact_size(lang_btn_size.into(), egui::Sense::click());
                                        let is_lang_hover = lang_resp.hovered() || ctx.input(|i| i.pointer.hover_pos().is_some_and(|p| lang_rect.contains(p)));

                                        if is_lang_hover || self.language_dropdown_open {
                                            ctx.set_cursor_icon(egui::CursorIcon::PointingHand);
                                            ui.painter().rect_filled(lang_rect, 3.0, egui::Color32::from_rgb(58, 58, 58));
                                        } else {
                                            ui.painter().rect_filled(lang_rect, 3.0, egui::Color32::from_rgb(44, 44, 44));
                                        }
                                        ui.painter().rect_stroke(lang_rect, 3.0, egui::Stroke::new(1.0_f32, egui::Color32::from_rgb(66, 66, 66)));

                                        ui.painter().text(
                                            lang_rect.center(),
                                            egui::Align2::CENTER_CENTER,
                                            lang_text,
                                            egui::FontId::proportional(12.5),
                                            egui::Color32::WHITE,
                                        );

                                        if lang_resp.clicked() {
                                            self.language_dropdown_open = !self.language_dropdown_open;
                                        }

                                        // Popup menu z 10 językami - zaczyna się dokładnie NAD przyciskiem (bez zasłaniania go!)
                                        if self.language_dropdown_open {
                                            let item_h = 22.0;
                                            let popup_pad = 4.0;
                                            let popup_h = Language::ALL.len() as f32 * item_h + popup_pad * 2.0;
                                            let popup_rect = egui::Rect::from_min_size(
                                                egui::pos2(lang_rect.min.x, lang_rect.min.y - popup_h - 2.0),
                                                egui::vec2(lang_btn_size[0], popup_h),
                                            );
                                            let dropdown_full_rect = popup_rect.union(lang_rect);

                                            // Zamknięcie po kliknięciu w dowolny inny obszar okna
                                            if ctx.input(|i| i.pointer.any_click()) {
                                                if let Some(pos) = ctx.input(|i| i.pointer.interact_pos()) {
                                                    if !dropdown_full_rect.contains(pos) {
                                                        self.language_dropdown_open = false;
                                                    }
                                                }
                                            }

                                            if self.language_dropdown_open {
                                                egui::Area::new(egui::Id::new("lang_popup_menu"))
                                                    .fixed_pos(popup_rect.min)
                                                    .order(egui::Order::Foreground)
                                                    .show(ctx, |ui| {
                                                        egui::Frame::none()
                                                            .fill(egui::Color32::from_rgb(34, 34, 34))
                                                            .stroke(egui::Stroke::new(1.0_f32, egui::Color32::from_rgb(66, 66, 66)))
                                                            .rounding(3.0)
                                                            .inner_margin(egui::Margin::symmetric(3.0, popup_pad))
                                                            .show(ui, |ui| {
                                                                ui.spacing_mut().item_spacing = egui::vec2(0.0, 0.0);
                                                                ui.set_width(lang_btn_size[0] - 6.0);
                                                                for lang in Language::ALL {
                                                                    let is_curr = lang == self.language;
                                                                    let (item_rect, item_resp) = ui.allocate_exact_size(
                                                                        egui::vec2(lang_btn_size[0] - 6.0, item_h),
                                                                        egui::Sense::click(),
                                                                    );
                                                                    let is_item_hover = item_resp.hovered() || ctx.input(|i| i.pointer.hover_pos().is_some_and(|p| item_rect.contains(p)));

                                                                    if is_item_hover {
                                                                        ctx.set_cursor_icon(egui::CursorIcon::PointingHand);
                                                                        ui.painter().rect_filled(item_rect, 2.0, egui::Color32::from_rgb(54, 54, 54));
                                                                    } else if is_curr {
                                                                        ui.painter().rect_filled(item_rect, 2.0, egui::Color32::from_white_alpha(20));
                                                                    }

                                                                    let (text_color, font) = if is_curr || is_item_hover {
                                                                        (egui::Color32::WHITE, egui::FontId::proportional(12.0))
                                                                    } else {
                                                                        (egui::Color32::from_gray(215), egui::FontId::proportional(12.0))
                                                                    };

                                                                    ui.painter().text(
                                                                        item_rect.center(),
                                                                        egui::Align2::CENTER_CENTER,
                                                                        lang.display_name(),
                                                                        font,
                                                                        text_color,
                                                                    );

                                                                    if item_resp.clicked() {
                                                                        self.language = lang;
                                                                        self.language_dropdown_open = false;
                                                                        ctx.request_repaint();
                                                                    }
                                                                }
                                                            });
                                                    });
                                            }
                                        }
                                        
                                        ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                                            match self.screen {
                                                Screen::Welcome => {
                                                    if custom_button(ui, ctx, [100.0, 32.0], t.btn_cancel) {
                                                        self.request_close(ctx);
                                                    }
                                                    ui.add_space(10.0);
                                                    if custom_button(ui, ctx, [100.0, 32.0], t.btn_next) {
                                                        self.screen = Screen::Menu;
                                                    }
                                                }

                                                Screen::Menu => {
                                                    if custom_button(ui, ctx, [100.0, 32.0], t.btn_cancel) {
                                                        self.request_close(ctx);
                                                    }
                                                    ui.add_space(10.0);
                                                    if custom_button(ui, ctx, [100.0, 32.0], t.btn_back) {
                                                        self.screen = Screen::Welcome;
                                                    }
                                                }

                                                Screen::SelectBranch => {
                                                    if custom_button(ui, ctx, [100.0, 32.0], t.btn_cancel) {
                                                        self.request_close(ctx);
                                                    }
                                                    ui.add_space(10.0);
                                                    if !self.branches.is_empty() {
                                                        if custom_button(ui, ctx, [100.0, 32.0], t.btn_next) {
                                                            self.selected_branch = self.branches.get(self.branch_selected_index).cloned();
                                                            self.select_menu_option(0);
                                                        }
                                                        ui.add_space(10.0);
                                                    }
                                                    if custom_button(ui, ctx, [100.0, 32.0], t.btn_back) {
                                                        self.screen = Screen::Menu;
                                                        self.is_dev_mode = false;
                                                    }
                                                }

                                                Screen::SelectVersion => {
                                                    if custom_button(ui, ctx, [100.0, 32.0], t.btn_cancel) {
                                                        self.request_close(ctx);
                                                    }
                                                    ui.add_space(10.0);
                                                    let action_btn = match self.action {
                                                        Some(InstallAction::Repair) => t.btn_repair,
                                                        Some(InstallAction::Reset) => t.btn_next,
                                                        _ => t.btn_next,
                                                    };
                                                    let is_curr_disabled = self.version_items.get(self.version_selected_index).map(|it| it.is_disabled).unwrap_or(false);
                                                    ui.add_enabled_ui(!is_curr_disabled, |ui| {
                                                        if custom_button(ui, ctx, [100.0, 32.0], action_btn) {
                                                            if let Some(item) = self.version_items.get(self.version_selected_index) {
                                                                if !item.is_disabled {
                                                                    if item.is_local {
                                                                        self.selected_version = Some("LOCAL".to_string());
                                                                        self.is_dev_mode = true;
                                                                    } else {
                                                                        self.selected_version = Some(item.id.clone());
                                                                        self.is_dev_mode = false;
                                                                    }
                                                                    if self.action == Some(InstallAction::Reset) {
                                                                        self.screen = Screen::ConfirmAction;
                                                                    } else {
                                                                        self.start_action();
                                                                    }
                                                                }
                                                            }
                                                        }
                                                    });
                                                    ui.add_space(10.0);
                                                    if custom_button(ui, ctx, [100.0, 32.0], t.btn_back) {
                                                        match self.action {
                                                            Some(InstallAction::Repair) => {
                                                                self.screen = Screen::Menu;
                                                            }
                                                            Some(InstallAction::Reset) => {
                                                                self.screen = Screen::SelectPath;
                                                            }
                                                            _ => {
                                                                self.screen = Screen::SelectPath;
                                                            }
                                                        }
                                                    }
                                                }

                                                Screen::SelectPath => {
                                                    if custom_button(ui, ctx, [100.0, 32.0], t.btn_cancel) {
                                                        self.request_close(ctx);
                                                    }
                                                    ui.add_space(10.0);
                                                    let btn_label = if self.action == Some(InstallAction::Move) { t.btn_move } else { t.btn_next };
                                                    if custom_button(ui, ctx, [100.0, 32.0], btn_label) {
                                                        if self.install_path_str.trim().is_empty() {
                                                            self.install_path_str = self.current_target_path().to_string_lossy().into_owned();
                                                        }
                                                        if self.action == Some(InstallAction::Move) || (self.is_dev_mode && self.selected_branch.is_some()) {
                                                            self.start_action();
                                                        } else {
                                                            self.trigger_version_selection();
                                                        }
                                                    }
                                                    ui.add_space(10.0);
                                                    if custom_button(ui, ctx, [100.0, 32.0], t.btn_back) {
                                                        if self.is_dev_mode && self.selected_branch.is_some() {
                                                            self.screen = Screen::SelectBranch;
                                                        } else {
                                                            self.screen = Screen::Menu;
                                                            self.is_dev_mode = false;
                                                        }
                                                    }
                                                }

                                                Screen::ConfirmAction => {
                                                    if custom_button(ui, ctx, [100.0, 32.0], t.btn_cancel) {
                                                        self.request_close(ctx);
                                                    }
                                                    ui.add_space(10.0);
                                                    let is_uninstall = self.action == Some(InstallAction::Uninstall);
                                                    let btn_label = if is_uninstall { t.btn_uninstall } else { t.btn_reset };
                                                    if custom_button(ui, ctx, [115.0, 32.0], btn_label) {
                                                        self.start_action();
                                                    }
                                                    ui.add_space(10.0);
                                                    if custom_button(ui, ctx, [100.0, 32.0], t.btn_back) {
                                                        if self.action == Some(InstallAction::Reset) {
                                                            self.screen = Screen::SelectVersion;
                                                        } else {
                                                            self.screen = Screen::Menu;
                                                        }
                                                    }
                                                }

                                                Screen::Progress => {
                                                    if self.predownload_active {
                                                        let already_skipped = self
                                                            .skip_predownload
                                                            .load(std::sync::atomic::Ordering::Relaxed);
                                                        ui.add_enabled_ui(!already_skipped, |ui| {
                                                            if custom_button(ui, ctx, [215.0, 32.0], t.btn_skip_predownload) {
                                                                self.skip_predownload
                                                                    .store(true, std::sync::atomic::Ordering::Relaxed);
                                                                self.predownload_active = false;
                                                            }
                                                        });
                                                    } else {
                                                        ui.add_enabled_ui(false, |ui| {
                                                            let _ = ui.add_sized([100.0, 32.0], egui::Button::new(t.btn_cancel));
                                                        });
                                                    }
                                                }

                                                Screen::Complete => {
                                                    let is_error = !self.operation_success;
                                                    let finish_label = if is_error {
                                                        match self.language {
                                                            Language::Pl => "Zamknij",
                                                            Language::De => "Schließen",
                                                            Language::Es => "Cerrar",
                                                            Language::Fr => "Fermer",
                                                            Language::It => "Chiudi",
                                                            Language::Nl => "Sluiten",
                                                            Language::Pt => "Fechar",
                                                            Language::Ru => "Закрыть",
                                                            Language::Uk => "Закрити",
                                                            Language::Zh => "关闭",
                                                            Language::En => "Close",
                                                        }
                                                    } else {
                                                        t.btn_finish
                                                    };
                                                    if custom_button(ui, ctx, [100.0, 32.0], finish_label) {
                                                        if !is_error && self.launch_on_finish && self.action == Some(InstallAction::InstallUpdate) {
                                                            launch_installed_badwords(&self.current_target_path());
                                                        }
                                                        self.request_close(ctx);
                                                    }
                                                }
                                            }
                                        });
                                    });
                                }); // Footer
                        }); // ui.vertical
                    }); // inner frame
                ui.painter().rect_stroke(
                    outer_rect.shrink(0.5),
                    0.0,
                    egui::Stroke::new(1.0_f32, egui::Color32::from_rgb(46, 46, 46)),
                );
            }); // CentralPanel
    }
}

/// Rysuje podwójny, animowany pasek postępu Liquid ze statusem POD każdym paskiem
fn render_badwords_dual_progress(
    ui: &mut egui::Ui,
    ctx: &egui::Context,
    main_progress: f32,
    sub_progress: f32,
    status_title: &str,
    status_details: &str,
) {
    let width = 392.0;
    let time = ctx.input(|i| i.time);

    // 1. GŁÓWNY PASEK POSTĘPU (10px wysokości)
    let pct_str = format!("{:.0}%", (main_progress * 100.0).clamp(0.0, 100.0));
    let (main_rect, _) = ui.allocate_exact_size(egui::vec2(width, 10.0), egui::Sense::hover());
    let painter = ui.painter();
    painter.rect_filled(main_rect, 5.0, egui::Color32::from_rgb(26, 26, 26));
    painter.rect_stroke(main_rect, 5.0, egui::Stroke::new(1.0_f32, egui::Color32::from_rgb(48, 48, 48)));

    let clamped_main = main_progress.clamp(0.0, 1.0);
    if clamped_main > 0.005 {
        let fill_w = (main_rect.width() * clamped_main).max(8.0);
        let fill_rect = egui::Rect::from_min_size(main_rect.min, egui::vec2(fill_w, main_rect.height()));

        let start_col = egui::Color32::from_rgb(26, 122, 62);
        let end_col = egui::Color32::from_rgb(184, 208, 53);

        let mut mesh = egui::Mesh::default();
        mesh.colored_vertex(fill_rect.left_top(), start_col);
        mesh.colored_vertex(fill_rect.left_bottom(), start_col);
        mesh.colored_vertex(fill_rect.right_top(), end_col);
        mesh.colored_vertex(fill_rect.right_bottom(), end_col);
        mesh.add_triangle(0, 1, 2);
        mesh.add_triangle(2, 1, 3);
        painter.add(egui::Shape::Mesh(mesh));

        // Windows-Style Soft Gloss Shimmer Beam
        let beam_w = 70.0;
        let full_cycle = main_rect.width() + beam_w * 2.0;
        let cycle = ((time * 160.0) as f32) % full_cycle;
        let beam_center = main_rect.min.x + cycle - beam_w;

        let b_left = (beam_center - beam_w * 0.5).max(fill_rect.min.x);
        let b_mid = beam_center.clamp(fill_rect.min.x, fill_rect.max.x);
        let b_right = (beam_center + beam_w * 0.5).min(fill_rect.max.x);

        if b_right > b_left {
            if b_mid > b_left {
                let mut left_mesh = egui::Mesh::default();
                left_mesh.colored_vertex(egui::pos2(b_left, fill_rect.min.y), egui::Color32::from_white_alpha(0));
                left_mesh.colored_vertex(egui::pos2(b_left, fill_rect.max.y), egui::Color32::from_white_alpha(0));
                left_mesh.colored_vertex(egui::pos2(b_mid, fill_rect.min.y), egui::Color32::from_white_alpha(90));
                left_mesh.colored_vertex(egui::pos2(b_mid, fill_rect.max.y), egui::Color32::from_white_alpha(90));
                left_mesh.add_triangle(0, 1, 2);
                left_mesh.add_triangle(2, 1, 3);
                painter.add(egui::Shape::Mesh(left_mesh));
            }
            if b_right > b_mid {
                let mut right_mesh = egui::Mesh::default();
                right_mesh.colored_vertex(egui::pos2(b_mid, fill_rect.min.y), egui::Color32::from_white_alpha(90));
                right_mesh.colored_vertex(egui::pos2(b_mid, fill_rect.max.y), egui::Color32::from_white_alpha(90));
                right_mesh.colored_vertex(egui::pos2(b_right, fill_rect.min.y), egui::Color32::from_white_alpha(0));
                right_mesh.colored_vertex(egui::pos2(b_right, fill_rect.max.y), egui::Color32::from_white_alpha(0));
                right_mesh.add_triangle(0, 1, 2);
                right_mesh.add_triangle(2, 1, 3);
                painter.add(egui::Shape::Mesh(right_mesh));
            }
        }

        let gloss_rect = egui::Rect::from_min_size(fill_rect.min, egui::vec2(fill_w, 3.5));
        painter.rect_filled(gloss_rect, 2.5, egui::Color32::from_white_alpha(25));
    }

    ui.add_space(6.0);

    // GŁÓWNY TYTUŁ + PROCENT: Umieszczony POD głównym paskiem
    let (header_rect, _) = ui.allocate_exact_size(egui::vec2(width, 18.0), egui::Sense::hover());
    let title_max_w = width - 55.0;
    let title_galley = ui.painter().layout(
        status_title.to_string(),
        egui::FontId::proportional(13.0),
        egui::Color32::from_gray(225),
        title_max_w,
    );
    let title_clip = egui::Rect::from_min_size(header_rect.min, egui::vec2(title_max_w, 18.0));
    ui.painter().with_clip_rect(title_clip).galley(header_rect.min, title_galley, egui::Color32::from_gray(225));

    ui.painter().text(
        header_rect.right_top(),
        egui::Align2::RIGHT_TOP,
        pct_str,
        egui::FontId::proportional(13.0),
        egui::Color32::from_rgb(184, 208, 53),
    );

    ui.add_space(14.0);

    // 2. POD-PASEK POSTĘPU: Animowany pasek mikro-kroku
    {
        let (sub_rect, _) = ui.allocate_exact_size(egui::vec2(width, 6.0), egui::Sense::hover());
        let painter = ui.painter();
        painter.rect_filled(sub_rect, 3.0, egui::Color32::from_rgb(22, 22, 22));
        painter.rect_stroke(sub_rect, 3.0, egui::Stroke::new(1.0_f32, egui::Color32::from_rgb(42, 42, 42)));

        let sub_start = egui::Color32::from_rgb(26, 122, 62);
        let sub_end = egui::Color32::from_rgb(184, 208, 53);

        let clamped_sub = sub_progress.clamp(0.0, 1.0);
        if clamped_sub > 0.01 && clamped_sub <= 1.0 {
            let sub_fill_w = (sub_rect.width() * clamped_sub).max(6.0);
            let sub_fill_rect = egui::Rect::from_min_size(sub_rect.min, egui::vec2(sub_fill_w, sub_rect.height()));

            let mut sub_mesh = egui::Mesh::default();
            sub_mesh.colored_vertex(sub_fill_rect.left_top(), sub_start);
            sub_mesh.colored_vertex(sub_fill_rect.left_bottom(), sub_start);
            sub_mesh.colored_vertex(sub_fill_rect.right_top(), sub_end);
            sub_mesh.colored_vertex(sub_fill_rect.right_bottom(), sub_end);
            sub_mesh.add_triangle(0, 1, 2);
            sub_mesh.add_triangle(2, 1, 3);
            painter.add(egui::Shape::Mesh(sub_mesh));

            // Soft shimmer
            let sub_beam_w = 40.0;
            let sub_full_cycle = sub_rect.width() + sub_beam_w * 2.0;
            let sub_cycle = ((time * 180.0) as f32) % sub_full_cycle;
            let sub_beam_center = sub_rect.min.x + sub_cycle - sub_beam_w;
            let sb_left = (sub_beam_center - sub_beam_w * 0.5).max(sub_fill_rect.min.x);
            let sb_mid = sub_beam_center.clamp(sub_fill_rect.min.x, sub_fill_rect.max.x);
            let sb_right = (sub_beam_center + sub_beam_w * 0.5).min(sub_fill_rect.max.x);

            if sb_right > sb_left {
                if sb_mid > sb_left {
                    let mut sm = egui::Mesh::default();
                    sm.colored_vertex(egui::pos2(sb_left, sub_fill_rect.min.y), egui::Color32::from_white_alpha(0));
                    sm.colored_vertex(egui::pos2(sb_left, sub_fill_rect.max.y), egui::Color32::from_white_alpha(0));
                    sm.colored_vertex(egui::pos2(sb_mid, sub_fill_rect.min.y), egui::Color32::from_white_alpha(60));
                    sm.colored_vertex(egui::pos2(sb_mid, sub_fill_rect.max.y), egui::Color32::from_white_alpha(60));
                    sm.add_triangle(0, 1, 2);
                    sm.add_triangle(2, 1, 3);
                    painter.add(egui::Shape::Mesh(sm));
                }
                if sb_right > sb_mid {
                    let mut sm = egui::Mesh::default();
                    sm.colored_vertex(egui::pos2(sb_mid, sub_fill_rect.min.y), egui::Color32::from_white_alpha(60));
                    sm.colored_vertex(egui::pos2(sb_mid, sub_fill_rect.max.y), egui::Color32::from_white_alpha(60));
                    sm.colored_vertex(egui::pos2(sb_right, sub_fill_rect.min.y), egui::Color32::from_white_alpha(0));
                    sm.colored_vertex(egui::pos2(sb_right, sub_fill_rect.max.y), egui::Color32::from_white_alpha(0));
                    sm.add_triangle(0, 1, 2);
                    sm.add_triangle(2, 1, 3);
                    painter.add(egui::Shape::Mesh(sm));
                }
            }
        } else {
            let pill_w = (sub_rect.width() * 0.25).clamp(65.0, 95.0);
            let cycle_period = sub_rect.width() + pill_w;
            let speed = 190.0;
            let x_rel = ((time * speed) as f32) % cycle_period - pill_w;

            let pill_left = (sub_rect.min.x + x_rel).max(sub_rect.min.x);
            let pill_right = (sub_rect.min.x + x_rel + pill_w).min(sub_rect.max.x);

            if pill_right > pill_left {
                let pill_rect = egui::Rect::from_min_max(
                    egui::pos2(pill_left, sub_rect.min.y),
                    egui::pos2(pill_right, sub_rect.max.y),
                );

                let mut pill_mesh = egui::Mesh::default();
                pill_mesh.colored_vertex(pill_rect.left_top(), sub_start);
                pill_mesh.colored_vertex(pill_rect.left_bottom(), sub_start);
                pill_mesh.colored_vertex(pill_rect.right_top(), sub_end);
                pill_mesh.colored_vertex(pill_rect.right_bottom(), sub_end);
                pill_mesh.add_triangle(0, 1, 2);
                pill_mesh.add_triangle(2, 1, 3);
                painter.add(egui::Shape::Mesh(pill_mesh));
            }
        }
    }

    ui.add_space(6.0);

    // 3. DETALE MIKRO-KROKU: Umieszczone POD dolnym paskiem z pełną, dynamiczną wysokością na łamanie tekstu
    if !status_details.is_empty() {
        let details_galley = ui.painter().layout(
            status_details.to_string(),
            egui::FontId::proportional(11.5),
            egui::Color32::from_gray(185),
            width,
        );
        let g_height = details_galley.size().y.max(18.0);
        let (details_rect, _) = ui.allocate_exact_size(egui::vec2(width, g_height), egui::Sense::hover());
        ui.painter().galley(details_rect.min, details_galley, egui::Color32::from_gray(185));
    }
}

/// Niezawodny, płynny przycisk z aktywnym stanem hover po dragowaniu
fn custom_button(ui: &mut egui::Ui, ctx: &egui::Context, size: [f32; 2], text: &str) -> bool {
    let (rect, resp) = ui.allocate_exact_size(size.into(), egui::Sense::click());
    let is_hovered = resp.hovered() || ctx.input(|i| i.pointer.hover_pos().is_some_and(|p| rect.contains(p)));

    if is_hovered {
        ctx.set_cursor_icon(egui::CursorIcon::PointingHand);
        ui.painter().rect_filled(rect, 3.0, egui::Color32::from_rgb(58, 58, 58));
    } else {
        ui.painter().rect_filled(rect, 3.0, egui::Color32::from_rgb(44, 44, 44));
    }
    ui.painter().rect_stroke(rect, 3.0, egui::Stroke::new(1.0_f32, egui::Color32::from_rgb(66, 66, 66)));

    ui.painter().text(
        rect.center(),
        egui::Align2::CENTER_CENTER,
        text,
        egui::FontId::proportional(12.5),
        egui::Color32::WHITE,
    );

    resp.clicked()
}

fn render_launch_guide_card(
    ui: &mut egui::Ui,
    badge: &str,
    accent: egui::Color32,
    title: &str,
    lines: &[&str],
    bright_lines: bool,
) {
    let width = 392.0;
    let text_x = 32.0;
    let wrap_w = width - text_x - 12.0;
    let line_color = if bright_lines {
        egui::Color32::from_gray(196)
    } else {
        egui::Color32::from_gray(176)
    };
    let mut galleys = Vec::with_capacity(lines.len());
    let mut lines_h = 0.0_f32;
    for (idx, line) in lines.iter().enumerate() {
        let galley = ui.painter().layout(
            (*line).to_string(),
            egui::FontId::proportional(10.8),
            line_color,
            wrap_w,
        );
        lines_h += galley.size().y;
        if idx + 1 < lines.len() {
            lines_h += 2.5;
        }
        galleys.push(galley);
    }

    let height = (8.0 + 16.5 + 2.5 + lines_h + 8.0).max(50.0);
    let (rect, _) = ui.allocate_exact_size(egui::vec2(width, height), egui::Sense::hover());
    let painter = ui.painter();

    painter.rect(
        rect,
        5.0,
        egui::Color32::from_rgb(24, 24, 24),
        egui::Stroke::new(1.0_f32, egui::Color32::from_rgb(44, 44, 44)),
    );

    let bar_rect = egui::Rect::from_min_max(
        rect.min + egui::vec2(1.0, 4.0),
        egui::pos2(rect.min.x + 4.0, rect.max.y - 4.0),
    );
    painter.rect_filled(bar_rect, 2.0, accent);

    painter.text(
        rect.min + egui::vec2(12.0, 8.0),
        egui::Align2::LEFT_TOP,
        badge,
        egui::FontId::proportional(14.0),
        accent,
    );

    painter.text(
        rect.min + egui::vec2(text_x, 8.0),
        egui::Align2::LEFT_TOP,
        title,
        egui::FontId::proportional(12.5),
        egui::Color32::WHITE,
    );

    let mut cur_y = rect.min.y + 27.0;
    for galley in galleys {
        let gh = galley.size().y;
        painter.galley(egui::pos2(rect.min.x + text_x, cur_y), galley, line_color);
        cur_y += gh + 2.5;
    }
}

fn render_complete_screen(
    ui: &mut egui::Ui,
    language: Language,
    t: &crate::i18n::Translations,
    action: Option<InstallAction>,
    operation_success: bool,
    status_title: &str,
    launch_on_finish: &mut bool,
) {
    let is_error = !operation_success;
    let title_text = if is_error {
        match language {
            Language::Pl => "Wystąpił błąd instalacji",
            Language::De => "Installationsfehler aufgetreten",
            Language::Es => "Error de instalación",
            Language::Fr => "Erreur d'installation survenue",
            Language::It => "Errore di installazione",
            Language::Nl => "Installatiefout opgetreden",
            Language::Pt => "Erro de instalação",
            Language::Ru => "Произошла ошибка установки",
            Language::Uk => "Сталася помилка встановлення",
            Language::Zh => "发生安装错误",
            Language::En => "Installation Error Occurred",
        }
    } else {
        t.complete_title
    };

    ui.heading(
        egui::RichText::new(title_text)
            .size(19.5)
            .strong()
            .color(if is_error {
                egui::Color32::from_rgb(248, 113, 113)
            } else {
                egui::Color32::WHITE
            }),
    );
    ui.add_space(4.0);

    ui.label(
        egui::RichText::new(status_title)
            .size(12.2)
            .color(if is_error {
                egui::Color32::from_rgb(252, 165, 165)
            } else {
                egui::Color32::from_rgb(167, 243, 208)
            }),
    );

    if !is_error && action != Some(InstallAction::Uninstall) {
        ui.add_space(10.0);
        ui.label(
            egui::RichText::new(t.launch_guide_title)
                .size(11.5)
                .strong()
                .color(egui::Color32::from_gray(190)),
        );
        ui.add_space(6.0);

        render_launch_guide_card(
            ui,
            "1",
            egui::Color32::from_rgb(52, 211, 153),
            t.launch_guide_desktop_title,
            &[t.launch_guide_desktop_desc],
            false,
        );
        ui.add_space(6.0);
        render_launch_guide_card(
            ui,
            "2",
            egui::Color32::from_rgb(56, 189, 248),
            t.launch_guide_resolve_title,
            &[t.launch_guide_resolve_desc],
            false,
        );
        ui.add_space(6.0);
        render_launch_guide_card(
            ui,
            "3",
            egui::Color32::from_rgb(251, 191, 36),
            t.launch_guide_bridge_title,
            &[t.launch_guide_bridge_step1, t.launch_guide_bridge_step2],
            true,
        );
    }

    if !is_error && action == Some(InstallAction::InstallUpdate) {
        ui.add_space(10.0);
        ui.checkbox(launch_on_finish, t.launch_checkbox);
    }
}

fn render_menu_option(
    ui: &mut egui::Ui,
    ctx: &egui::Context,
    key_digit: &str,
    tag_color: egui::Color32,
    title: &str,
    desc: &str,
    is_keyboard_selected: bool,
) -> bool {
    let width = 392.0;
    let height = 56.0;
    let (rect, resp) = ui.allocate_exact_size(egui::vec2(width, height), egui::Sense::click());
    let is_hovered = resp.hovered() || ctx.input(|i| i.pointer.hover_pos().is_some_and(|p| rect.contains(p)));

    if is_hovered || is_keyboard_selected {
        ctx.set_cursor_icon(egui::CursorIcon::PointingHand);
        let fill_color = if is_hovered {
            egui::Color32::from_white_alpha(18)
        } else {
            egui::Color32::from_white_alpha(10)
        };
        ui.painter().rect_filled(rect, 4.0, fill_color);
        if is_keyboard_selected {
            ui.painter().rect_stroke(rect, 4.0, egui::Stroke::new(1.0_f32, tag_color));
        }
    }

    let painter = ui.painter();

    // 1. Cyfra - powiększona (16.5px), pogrubiona
    painter.text(
        rect.min + egui::vec2(10.0, 8.0),
        egui::Align2::LEFT_TOP,
        key_digit,
        egui::FontId::proportional(16.5),
        tag_color,
    );

    // 2. Tytuł Opcji (13.5px, Bold, czysta biel)
    painter.text(
        rect.min + egui::vec2(28.0, 8.0),
        egui::Align2::LEFT_TOP,
        title,
        egui::FontId::proportional(13.5),
        egui::Color32::WHITE,
    );

    // 3. Opis Opcji z gwarantowanym łamaniem w granicach 355px
    let desc_galley = painter.layout(
        desc.to_string(),
        egui::FontId::proportional(11.0),
        egui::Color32::from_gray(170),
        355.0,
    );
    painter.galley(rect.min + egui::vec2(28.0, 26.0), desc_galley, egui::Color32::from_gray(170));

    resp.clicked()
}

#[cfg(test)]
mod main_tests {
    use super::*;

    #[test]
    fn test_legacy_version_disabled_in_app() {
        let mut app = InstallerApp::new();
        let releases = vec![
            "v4.0.1".to_string(),
            "v4.0.0".to_string(),
            "v3.2.4".to_string(),
        ];
        app.update_version_items(&releases);

        let v4 = app.version_items.iter().find(|it| it.id == "v4.0.1").unwrap();
        assert!(!v4.is_disabled);
        assert!(v4.badge.as_deref() == Some("LATEST") || v4.badge.as_deref() == Some("LATEST • INSTALLED"));

        // Uninstalled v3.x releases must NOT appear in version list
        assert!(app.version_items.iter().all(|it| it.id != "v3.2.4"));

        // Selected index must point to a non-disabled version
        let selected = &app.version_items[app.version_selected_index];
        assert!(!selected.is_disabled);
    }

    #[test]
    fn test_current_target_path_trailing_slashes_and_binary() {
        let mut app = InstallerApp::new();
        app.install_path_str = "/tmp/test_bw_path///".to_string();
        assert_eq!(app.current_target_path(), PathBuf::from("/tmp/test_bw_path"));
    }

    #[test]
    fn test_current_target_path_does_not_strip_badwords_directory() {
        let temp_dir = std::env::temp_dir().join("test_appdata").join("Local").join("BadWords");
        let _ = std::fs::create_dir_all(&temp_dir);

        let mut app = InstallerApp::new();
        app.install_path_str = temp_dir.to_string_lossy().into_owned();
        assert_eq!(app.current_target_path(), temp_dir);

        let _ = std::fs::remove_dir_all(std::env::temp_dir().join("test_appdata"));
    }

    #[test]
    fn test_legacy_installed_version_badged_and_disabled() {
        let temp_dir = std::env::temp_dir().join("badwords_test_legacy_installed");
        let _ = std::fs::create_dir_all(&temp_dir);
        let _ = std::fs::write(temp_dir.join("main.py"), "VERSION = '3.2.4'\n");
        let _ = std::fs::write(temp_dir.join("settings.json"), "{}\n");

        let mut app = InstallerApp::new();
        app.detected_existing = Some(temp_dir.clone());
        app.install_path_str = temp_dir.to_string_lossy().into_owned();

        let releases = vec!["v4.0.1".to_string(), "v4.0.0".to_string(), "v3.2.4".to_string()];
        app.update_version_items(&releases);

        let legacy = app.version_items.iter().find(|it| it.id == "v3.2.4").unwrap();
        assert!(legacy.is_disabled);
        assert!(legacy.is_installed);
        assert_eq!(legacy.badge.as_deref(), Some("INSTALLED"));

        let _ = std::fs::remove_dir_all(&temp_dir);
    }

    #[test]
    fn test_option_4_reset_screen_flow() {
        let mut app = InstallerApp::new();
        // 1. User selects Option 4 (index 3 in 0-based menu: Reset)
        app.select_menu_option(3);
        assert_eq!(app.action, Some(InstallAction::Reset));
        assert_eq!(app.screen, Screen::SelectPath);

        // 2. User confirms or changes path and proceeds -> transitions to SelectVersion
        app.trigger_version_selection();
        assert_eq!(app.screen, Screen::SelectVersion);

        // 3. Selected index must point to a non-disabled version
        let sel_item = &app.version_items[app.version_selected_index];
        assert!(!sel_item.is_disabled);
        assert!(app.scroll_to_selected_version);
    }

    #[test]
    fn test_uninstalled_multiple_legacy_excluded() {
        let mut app = InstallerApp::new();
        // Simulate no BadWords install
        app.detected_existing = None;
        let releases = vec![
            "v4.0.1".to_string(),
            "v4.0.0".to_string(),
            "v3.2.4".to_string(),
            "v3.2.3".to_string(),
            "v3.1.0".to_string(),
            "v2.0.3".to_string(),
        ];
        app.update_version_items(&releases);

        // Every version item present must NOT have major version < 4
        for item in &app.version_items {
            if item.id == "LOCAL" {
                continue;
            }
            let clean = item.id.trim_start_matches(|c| c == 'v' || c == 'V');
            let maj = clean.split('.').next().unwrap().parse::<u32>().unwrap();
            assert!(maj >= 4, "Legacy version {} should have been excluded", item.id);
        }
    }

    #[test]
    fn test_legacy_installed_dynamic_injection_when_not_in_remote_releases() {
        let temp_dir = std::env::temp_dir().join("badwords_test_legacy_dynamic");
        let _ = std::fs::create_dir_all(&temp_dir);
        let _ = std::fs::write(temp_dir.join("main.py"), "VERSION = '3.1.0'\n");
        let _ = std::fs::write(temp_dir.join("settings.json"), "{}\n");

        let mut app = InstallerApp::new();
        app.detected_existing = Some(temp_dir.clone());
        app.install_path_str = temp_dir.to_string_lossy().into_owned();

        // Remote releases only contain v4+ versions (as returned by fetch_git_versions)
        let releases = vec!["v4.0.0".to_string()];
        app.update_version_items(&releases);

        // Exactly ONE legacy item should be injected dynamically for the installed 3.1.0
        let legacy_items: Vec<_> = app.version_items.iter().filter(|it| {
            if it.id == "LOCAL" { return false; }
            let clean = it.id.trim_start_matches(|c| c == 'v' || c == 'V');
            clean.split('.').next().unwrap().parse::<u32>().map(|m| m < 4).unwrap_or(false)
        }).collect();

        assert_eq!(legacy_items.len(), 1, "Expected exactly 1 legacy version item injected for installed version");
        assert_eq!(legacy_items[0].id, "v3.1.0");
        assert!(legacy_items[0].is_disabled);
        assert!(legacy_items[0].is_installed);
        assert_eq!(legacy_items[0].badge.as_deref(), Some("INSTALLED"));

        let _ = std::fs::remove_dir_all(&temp_dir);
    }

    #[test]
    fn test_s6b_prerelease_badged_beta_and_latest_selects_stable() {
        let mut app = InstallerApp::new();
        app.detected_existing = None;
        app.version_items.clear();
        let releases = vec![
            engine::ReleaseVersion {
                tag_name: "v4.2.0-beta".to_string(),
                is_prerelease: true,
            },
            engine::ReleaseVersion {
                tag_name: "v4.1.2".to_string(),
                is_prerelease: false,
            },
            engine::ReleaseVersion {
                tag_name: "v4.1.1".to_string(),
                is_prerelease: false,
            },
        ];
        app.update_version_items_with_meta(&releases);

        let beta = app.version_items.iter().find(|it| it.id == "v4.2.0-beta").unwrap();
        assert!(beta.is_prerelease);
        assert!(!beta.is_latest);
        assert_eq!(beta.badge.as_deref(), Some("BETA"));

        let stable = app.version_items.iter().find(|it| it.id == "v4.1.2").unwrap();
        assert!(!stable.is_prerelease);
        assert!(stable.is_latest);
        assert!(
            stable.badge.as_deref() == Some("LATEST")
                || stable.badge.as_deref() == Some("LATEST • INSTALLED")
        );

        let selected = &app.version_items[app.version_selected_index];
        assert_eq!(selected.id, "v4.1.2", "Default selection must point to newest STABLE release, not beta");
    }

    #[test]
    fn test_hf19_interactive_cli_menu_vs_ci_flags() {
        let bare = vec!["badwords-installer".to_string(), "--cli".to_string()];
        assert!(should_open_interactive_cli_menu(&bare));

        let ci_install = vec!["badwords-installer".to_string(), "--cli".to_string(), "--install".to_string(), "/tmp/bw".to_string()];
        assert!(!should_open_interactive_cli_menu(&ci_install));

        let ci_repair = vec!["badwords-installer".to_string(), "--cli".to_string(), "--repair".to_string()];
        assert!(!should_open_interactive_cli_menu(&ci_repair));

        let headless = vec!["badwords-installer".to_string(), "--headless".to_string()];
        assert!(!should_open_interactive_cli_menu(&headless));
    }

    #[test]
    fn test_screen_complete_launch_cards_fit_bounds_all_11_languages() {
        let ctx = egui::Context::default();
        for lang in Language::ALL {
            let t = lang.t();
            let mut launch = true;
            let mut measured_size = egui::Vec2::ZERO;
            let panel_rect = egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(392.0, 415.0));
            let raw = egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(650.0, 550.0))),
                ..Default::default()
            };
            let _ = ctx.run(raw, |ctx| {
                egui::Area::new(egui::Id::new("test_complete_bounds"))
                    .fixed_pos(egui::pos2(0.0, 0.0))
                    .show(ctx, |ui| {
                        ui.allocate_ui_at_rect(panel_rect, |ui| {
                            let resp = ui.vertical(|ui| {
                                ui.set_max_width(392.0);
                                render_complete_screen(
                                    ui,
                                    lang,
                                    &t,
                                    Some(InstallAction::InstallUpdate),
                                    true,
                                    "BadWords 4.2.1 ready.",
                                    &mut launch,
                                );
                            });
                            measured_size = resp.response.rect.size();
                        });
                    });
            });
            assert!(
                measured_size.x <= 392.5,
                "{:?} Screen::Complete width overflow: {} > 392",
                lang,
                measured_size.x
            );
            assert!(
                measured_size.y <= 415.0,
                "{:?} Screen::Complete height overflow: {} > 415",
                lang,
                measured_size.y
            );
        }
    }
}
