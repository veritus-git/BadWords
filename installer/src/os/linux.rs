// Copyright (c) 2026 Szymon Wolarz
// Licensed under the MIT License. See LICENSE file in the project root for full license information.

//! Linux system integration (.desktop entry, System Python check/install & XDG menus)

use std::path::{Path, PathBuf};

/// Checks if a venv-capable Python 3.10 - 3.12 is available (system PATH or cached standalone runtime)
pub fn has_system_python() -> bool {
    #[cfg(target_os = "linux")]
    {
        if crate::os::find_standalone_python().is_some() {
            return true;
        }
        for cmd in ["python3.12", "python3.11", "python3.10", "python3", "python"] {
            if crate::os::is_python_venv_capable(cmd) {
                return true;
            }
        }
    }
    false
}

/// Obtains a compatible Python 3.12 runtime without requiring sudo/root privileges.
/// Uses relocatable python-build-standalone so Fedora 41-44 (Python 3.13/3.14), Arch,
/// Ubuntu without python3-venv, and immutable distros (Bazzite/Silverblue/SteamOS) work seamlessly.
pub fn install_system_python(sender: &crate::state::EventSender) -> bool {
    #[cfg(target_os = "linux")]
    {
        if crate::os::download_standalone_python_unix(sender) {
            return true;
        }
        crate::state::emit_log(
            sender,
            "WARN",
            "Portable Python 3.12 download failed; trying package manager fallback...",
        );
        let managers: [(&str, Vec<&str>); 4] = [
            ("apt-get", vec!["apt-get", "install", "-y", "python3.12", "python3.12-venv"]),
            ("dnf", vec!["dnf", "install", "-y", "python3.12"]),
            ("pacman", vec!["pacman", "-Sy", "--noconfirm", "python"]),
            ("zypper", vec!["zypper", "install", "-y", "python312"]),
        ];

        let has_pkexec = std::process::Command::new("which")
            .arg("pkexec")
            .output()
            .is_ok_and(|o| o.status.success());

        for (cmd, args) in managers {
            if let Ok(which) = std::process::Command::new("which").arg(cmd).output() {
                if which.status.success() {
                    crate::state::emit_log(sender, "INFO", &format!("Detected package manager: {}. Attempting elevation...", cmd));
                    let elev = if has_pkexec { "pkexec" } else { "sudo" };
                    let status = std::process::Command::new(elev).args(&args).status();
                    if let Ok(st) = status {
                        if st.success() && has_system_python() {
                            crate::state::emit_log(sender, "OK", &format!("Python 3.12 installed via {}.", cmd));
                            return true;
                        }
                    }
                }
            }
        }
    }
    #[cfg(not(target_os = "linux"))]
    {
        let _ = sender;
    }
    false
}

/// Discovers desktop directories dynamically across all Linux distros, languages, and XDG configurations
pub fn find_all_linux_desktop_dirs(home: &Path) -> Vec<PathBuf> {
    let mut dirs_list: Vec<PathBuf> = Vec::new();

    // 1. Rust dirs crate (parses ~/.config/user-dirs.dirs)
    if let Some(xdg_dt) = dirs::desktop_dir() {
        if xdg_dt.is_dir() && !dirs_list.contains(&xdg_dt) {
            dirs_list.push(xdg_dt);
        }
    }

    // 2. Query system xdg-user-dir tool
    if let Ok(out) = std::process::Command::new("xdg-user-dir").arg("DESKTOP").output() {
        if out.status.success() {
            let path_str = String::from_utf8_lossy(&out.stdout).trim().to_string();
            if !path_str.is_empty() {
                let p = PathBuf::from(path_str);
                if p.is_dir() && !dirs_list.contains(&p) {
                    dirs_list.push(p);
                }
            }
        }
    }

    // 3. Directly parse ~/.config/user-dirs.dirs as fallback
    let user_dirs_file = home.join(".config").join("user-dirs.dirs");
    if let Ok(content) = std::fs::read_to_string(&user_dirs_file) {
        for line in content.lines() {
            let line = line.trim();
            if line.starts_with("XDG_DESKTOP_DIR=") {
                let val = line.trim_start_matches("XDG_DESKTOP_DIR=").trim_matches('"');
                let resolved = if val.starts_with("$HOME/") {
                    home.join(val.trim_start_matches("$HOME/"))
                } else if val.starts_with('/') {
                    PathBuf::from(val)
                } else {
                    home.join(val)
                };
                if resolved.is_dir() && !dirs_list.contains(&resolved) {
                    dirs_list.push(resolved);
                }
            }
        }
    }

    // 4. Internationalized standard folder names across languages & distros
    let standard_names = [
        "Desktop",          // EN
        "Pulpit",           // PL
        "Schreibtisch",     // DE
        "Bureau",           // FR
        "Escritorio",       // ES / PT
        "Scrivania",        // IT
        "Рабочий стол",     // RU
        "Bureaublad",       // NL
        "Skrivbord",        // SV
        "Skrivebord",       // DA / NO
        "Työpöytä",         // FI
        "Área de Trabalho", // PT-BR
    ];

    for name in standard_names {
        let candidate = home.join(name);
        if candidate.is_dir() && !dirs_list.contains(&candidate) {
            dirs_list.push(candidate);
        }
    }

    // If no existing desktop folder was found at all, fallback to $HOME/Desktop
    if dirs_list.is_empty() {
        let default_dt = home.join("Desktop");
        let _ = std::fs::create_dir_all(&default_dt);
        dirs_list.push(default_dt);
    }

    dirs_list
}

/// Creates or repairs `<local_bin>/badwords`:
/// - When `launcher_ready` is true, symlinks to `install_dir/BadWords`.
/// - When `launcher_ready` is false (e.g. clean Fedora without cc/gcc/clang),
///   removes any dangling symlink and writes a clean POSIX `#!/bin/sh` wrapper.
pub fn ensure_linux_local_bin_entry(local_bin: &Path, install_dir: &Path, launcher_ready: bool) {
    let bin_entry = local_bin.join("badwords");
    if std::fs::symlink_metadata(&bin_entry).is_ok() {
        let _ = std::fs::remove_file(&bin_entry);
    }

    if launcher_ready {
        let launcher_bin = install_dir.join("BadWords");
        #[cfg(unix)]
        let _ = std::os::unix::fs::symlink(&launcher_bin, &bin_entry);
        return;
    }

    let python_bin = if install_dir.join("venv").join("bin").join("python3").is_file() {
        install_dir.join("venv").join("bin").join("python3")
    } else {
        install_dir.join("venv").join("bin").join("python")
    };
    let main_script = if install_dir.join("src").join("main.py").is_file() {
        install_dir.join("src").join("main.py")
    } else {
        install_dir.join("main.py")
    };

    let py_escaped = python_bin.to_string_lossy().replace('"', "\\\"");
    let main_escaped = main_script.to_string_lossy().replace('"', "\\\"");
    let wrapper = format!("#!/bin/sh\nexec \"{}\" \"{}\" \"$@\"\n", py_escaped, main_escaped);
    if std::fs::write(&bin_entry, wrapper).is_ok() {
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let _ = std::fs::set_permissions(&bin_entry, std::fs::Permissions::from_mode(0o755));
        }
    }
}

pub fn create_linux_desktop_entry(install_dir: &Path, create_desktop: bool, create_menu: bool) -> std::io::Result<()> {
    #[cfg(target_os = "linux")]
    {
        if let Some(home) = dirs::home_dir() {
            let apps_dir = home.join(".local").join("share").join("applications");
            let icons_dir = home.join(".local").join("share").join("icons").join("hicolor").join("256x256").join("apps");
            let icons_root = home.join(".local").join("share").join("icons");

            let _ = std::fs::create_dir_all(&apps_dir);
            let _ = std::fs::create_dir_all(&icons_dir);
            let _ = std::fs::create_dir_all(&icons_root);

            let desktop_file = apps_dir.join("badwords.desktop");
            let uninstall_desktop_file = apps_dir.join("badwords-uninstall.desktop");
            let src_icon = {
                let asset = install_dir.join("assets").join("icons").join("icon_default.png");
                if asset.is_file() {
                    asset
                } else {
                    install_dir.join("icons").join("icon_default.png")
                }
            };
            
            // Deploy icons to standard XDG search paths
            if src_icon.is_file() {
                let _ = std::fs::copy(&src_icon, icons_dir.join("badwords.png"));
                let _ = std::fs::copy(&src_icon, icons_root.join("badwords.png"));
            }

            // Native ELF launcher binary
            let launcher_bin = install_dir.join("BadWords");
            let mut launcher_ready = false;
            let disk_launcher_c = install_dir.join("setupfiles").join("linux").join("launcher.c");
            let disk_src = std::fs::read_to_string(&disk_launcher_c).ok();
            let launcher_c_src = disk_src.as_deref().unwrap_or(include_str!("../../../setupfiles/linux/launcher.c"));
            let temp_c = std::env::temp_dir().join(format!("badwords_linux_launcher_{}.c", std::process::id()));

            if std::fs::write(&temp_c, launcher_c_src).is_ok() {
                for compiler in ["cc", "gcc", "clang"] {
                    if let Ok(st) = std::process::Command::new(compiler)
                        .args([
                            "-O2",
                            temp_c.to_string_lossy().as_ref(),
                            "-ldl",
                            "-o",
                            launcher_bin.to_string_lossy().as_ref(),
                        ])
                        .status()
                    {
                        if st.success() && launcher_bin.is_file() {
                            launcher_ready = true;
                            break;
                        }
                    }
                }
                let _ = std::fs::remove_file(&temp_c);
            }

            if !launcher_ready && launcher_bin.is_file() {
                // Keep a valid existing native launcher binary if no C compiler is available
                if launcher_bin.metadata().map(|m| m.len()).unwrap_or(0) > 0 {
                    launcher_ready = true;
                }
            }

            if launcher_ready {
                #[cfg(unix)]
                {
                    use std::os::unix::fs::PermissionsExt;
                    let _ = std::fs::set_permissions(&launcher_bin, std::fs::Permissions::from_mode(0o755));
                }
            }

            let local_bin = home.join(".local").join("bin");
            if local_bin.is_dir() {
                ensure_linux_local_bin_entry(&local_bin, install_dir, launcher_ready);
            }

            let exec_cmd = if launcher_ready {
                format!("\"{}\" %U", launcher_bin.to_string_lossy())
            } else {
                let python_bin = if install_dir.join("venv").join("bin").join("python3").is_file() {
                    install_dir.join("venv").join("bin").join("python3")
                } else {
                    install_dir.join("venv").join("bin").join("python")
                };
                let main_script = if install_dir.join("src").join("main.py").is_file() {
                    install_dir.join("src").join("main.py")
                } else {
                    install_dir.join("main.py")
                };
                format!("\"{}\" \"{}\" %U", python_bin.to_string_lossy(), main_script.to_string_lossy())
            };

            let installer_bin = install_dir.join("badwords-installer");

            let content = format!(
                "[Desktop Entry]\n\
                 Version=1.0\n\
                 Type=Application\n\
                 Name=BadWords\n\
                 GenericName=Text-based Rough Cutting Assistant\n\
                 Comment=AI-powered video editing and rough cutting assistant for DaVinci Resolve\n\
                 Exec={exec}\n\
                 Path={dir}\n\
                 Icon={icon}\n\
                 Terminal=false\n\
                 Categories=AudioVideo;AudioVideoEditing;Video;\n\
                 Keywords=BadWords;badwords;davinci;resolve;video;editor;cut;whisper;\n\
                 StartupWMClass=BadWords\n",
                exec = exec_cmd,
                dir = install_dir.to_string_lossy(),
                icon = src_icon.to_string_lossy()
            );

            if create_menu {
                std::fs::write(&desktop_file, &content)?;

                // Uninstaller entry in application menu
                let uninstaller_exec = if installer_bin.is_file() {
                    format!("\"{}\" --uninstall", installer_bin.to_string_lossy())
                } else if let Ok(cur_exe) = std::env::current_exe() {
                    format!("\"{}\" --uninstall", cur_exe.to_string_lossy())
                } else {
                    format!("\"{}/badwords-installer\" --uninstall", install_dir.to_string_lossy())
                };

                let uninstall_content = format!(
                    "[Desktop Entry]\n\
                     Version=1.0\n\
                     Type=Application\n\
                     Name=Uninstall BadWords\n\
                     GenericName=BadWords Uninstaller\n\
                     Comment=Uninstall BadWords and remove all configured components\n\
                     Exec={exec}\n\
                     Path={dir}\n\
                     Icon={icon}\n\
                     Terminal=false\n\
                     Categories=Utility;\n\
                     Keywords=BadWords;uninstall;remove;clean;\n",
                    exec = uninstaller_exec,
                    dir = install_dir.to_string_lossy(),
                    icon = src_icon.to_string_lossy()
                );

                let _ = std::fs::write(&uninstall_desktop_file, &uninstall_content);

                #[cfg(unix)]
                {
                    use std::os::unix::fs::PermissionsExt;
                    let _ = std::fs::set_permissions(&desktop_file, std::fs::Permissions::from_mode(0o755));
                    let _ = std::fs::set_permissions(&uninstall_desktop_file, std::fs::Permissions::from_mode(0o755));
                }
            }

            // Desktop shortcut on all detected desktop directories across distros and locales
            if create_desktop {
                let desktop_dirs = find_all_linux_desktop_dirs(&home);
                for dt_dir in desktop_dirs {
                    if dt_dir.is_dir() {
                        let dt_shortcut = dt_dir.join("BadWords.desktop");
                        let _ = std::fs::write(&dt_shortcut, &content);
                        #[cfg(unix)]
                        {
                            use std::os::unix::fs::PermissionsExt;
                            let _ = std::fs::set_permissions(&dt_shortcut, std::fs::Permissions::from_mode(0o755));
                        }
                        // Mark as trusted for GNOME desktop environment
                        let _ = std::process::Command::new("gio")
                            .args(["set", dt_shortcut.to_string_lossy().as_ref(), "metadata::trusted", "true"])
                            .status();
                    }
                }
            }

            // Force update desktop database and icon caches so GNOME/KDE index it immediately
            let _ = std::process::Command::new("update-desktop-database")
                .arg(apps_dir.to_string_lossy().as_ref())
                .status();
            let _ = std::process::Command::new("gtk-update-icon-cache")
                .args(["-f", "-t", home.join(".local").join("share").join("icons").join("hicolor").to_string_lossy().as_ref()])
                .status();
        }
    }

    #[cfg(not(target_os = "linux"))]
    {
        let _ = (install_dir, create_desktop, create_menu);
    }

    Ok(())
}

pub fn remove_linux_desktop_entry() -> std::io::Result<()> {
    #[cfg(target_os = "linux")]
    {
        if let Some(home) = dirs::home_dir() {
            let apps_dir = home.join(".local").join("share").join("applications");
            let desktop_file = apps_dir.join("badwords.desktop");
            let uninstall_desktop_file = apps_dir.join("badwords-uninstall.desktop");
            if desktop_file.exists() {
                let _ = std::fs::remove_file(desktop_file);
            }
            if uninstall_desktop_file.exists() {
                let _ = std::fs::remove_file(uninstall_desktop_file);
            }

            let desktop_dirs = find_all_linux_desktop_dirs(&home);
            for dt_dir in desktop_dirs {
                let dt_shortcut = dt_dir.join("BadWords.desktop");
                if dt_shortcut.exists() {
                    let _ = std::fs::remove_file(dt_shortcut);
                }
            }

            let local_bin = home.join(".local").join("bin").join("badwords");
            if local_bin.exists() || local_bin.is_symlink() {
                let _ = std::fs::remove_file(local_bin);
            }

            let _ = std::process::Command::new("update-desktop-database")
                .arg(apps_dir.to_string_lossy().to_string())
                .status();
        }
    }

    Ok(())
}

/// Detects existing installation path from Linux XDG .desktop entries, desktop shortcuts, and local bin symlinks
pub fn detect_installed_location() -> Option<PathBuf> {
    #[cfg(target_os = "linux")]
    {
        if let Some(home) = dirs::home_dir() {
            let mut desktop_files = Vec::new();
            for dt_dir in find_all_linux_desktop_dirs(&home) {
                desktop_files.push(dt_dir.join("BadWords.desktop"));
                desktop_files.push(dt_dir.join("badwords.desktop"));
            }
            desktop_files.push(home.join(".local").join("share").join("applications").join("badwords.desktop"));
            desktop_files.push(home.join(".local").join("share").join("applications").join("BadWords.desktop"));
            desktop_files.push(PathBuf::from("/usr/share/applications/badwords.desktop"));
            desktop_files.push(PathBuf::from("/usr/share/applications/BadWords.desktop"));

            for df in desktop_files {
                if df.is_file() {
                    if let Ok(content) = std::fs::read_to_string(&df) {
                        for line in content.lines() {
                            let line = line.trim();
                            if line.starts_with("Path=") {
                                let path_str = line.trim_start_matches("Path=").trim();
                                let p = PathBuf::from(path_str);
                                if (p.join("main.py").is_file() || p.join("src").join("main.py").is_file()) && p.exists() {
                                    return Some(p);
                                }
                            } else if line.starts_with("Exec=") {
                                let exec_str = line.trim_start_matches("Exec=").trim();
                                let raw_token = if exec_str.starts_with('"') {
                                    exec_str.trim_start_matches('"').split('"').next().unwrap_or("")
                                } else {
                                    exec_str.split_whitespace().next().unwrap_or("")
                                };
                                let exe_path = PathBuf::from(raw_token);
                                if exe_path.is_file() {
                                    if let Some(parent) = exe_path.parent() {
                                        if (parent.join("main.py").is_file() || parent.join("src").join("main.py").is_file()) && parent.exists() {
                                            return Some(parent.to_path_buf());
                                        }
                                        if let Some(grand) = parent.parent() {
                                            if (grand.join("main.py").is_file() || grand.join("src").join("main.py").is_file()) && grand.exists() {
                                                return Some(grand.to_path_buf());
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }

            // Check ~/.local/bin/badwords symlink
            let local_bin = home.join(".local").join("bin").join("badwords");
            if local_bin.exists() || local_bin.is_symlink() {
                if let Ok(target) = std::fs::read_link(&local_bin).or_else(|_| std::fs::canonicalize(&local_bin)) {
                    if let Some(parent) = target.parent() {
                        if (parent.join("main.py").is_file() || parent.join("src").join("main.py").is_file()) && parent.exists() {
                            return Some(parent.to_path_buf());
                        }
                    }
                }
            }
        }
    }
    None
}
