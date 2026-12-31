// Copyright (c) 2026 Szymon Wolarz
// Licensed under the MIT License. See LICENSE file in the project root for full license information.

//! Hardware tier classification (NVIDIA CUDA, Vulkan GPU, Apple Silicon, CPU) and OS probes.

use crate::os;
#[cfg(target_os = "linux")]
use std::fs;
#[cfg(any(target_os = "windows", target_os = "linux"))]
use std::path::Path;

/// Detected hardware acceleration tier and corresponding disk space requirements
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[allow(dead_code)]
pub enum HardwareTier {
    NvidiaCuda,
    VulkanGpu,
    AppleSilicon,
    StandardCpu,
}

impl HardwareTier {
    /// Realistic disk space requirement in Gigabytes factoring in the OS runtime and
    /// detected ASR v2 hardware tier + pre-downloaded default large-v3 + dual ONNX aligners (~3.55 GB).
    pub fn required_gb_for(os_name: &str, tier: HardwareTier) -> f32 {
        match os_name {
            "windows" => match tier {
                HardwareTier::NvidiaCuda => 6.0,
                HardwareTier::VulkanGpu => 5.0,
                HardwareTier::AppleSilicon => 4.6,
                HardwareTier::StandardCpu => 4.8,
            },
            "macos" => match tier {
                HardwareTier::AppleSilicon => 4.6,
                HardwareTier::NvidiaCuda => 5.3,
                HardwareTier::VulkanGpu => 5.0,
                HardwareTier::StandardCpu => 4.8,
            },
            _ => match tier {
                HardwareTier::NvidiaCuda => 5.3,
                HardwareTier::VulkanGpu => 4.6,
                HardwareTier::AppleSilicon => 4.6,
                HardwareTier::StandardCpu => 4.4,
            },
        }
    }

    /// Approximate realistic disk space requirement in Gigabytes for the current platform
    pub fn required_gb(&self) -> f32 {
        #[cfg(target_os = "windows")]
        let current_os = "windows";
        #[cfg(target_os = "macos")]
        let current_os = "macos";
        #[cfg(not(any(target_os = "windows", target_os = "macos")))]
        let current_os = "linux";

        Self::required_gb_for(current_os, *self)
    }

    /// User-friendly hardware identification badge
    pub fn tag(&self) -> &'static str {
        match self {
            HardwareTier::NvidiaCuda => "NVIDIA CUDA",
            HardwareTier::VulkanGpu => "AMD / Intel Vulkan GPU",
            HardwareTier::AppleSilicon => "Apple Silicon",
            HardwareTier::StandardCpu => {
                #[cfg(target_os = "macos")]
                {
                    "Intel CPU"
                }
                #[cfg(not(target_os = "macos"))]
                {
                    "CPU"
                }
            }
        }
    }
}

pub const MIN_NVIDIA_DRIVER_MAJOR: u32 = 525;

/// Parses major driver version from nvidia-smi or /proc/driver/nvidia/version output (e.g. "551.86" -> Some(551)).
pub fn parse_nvidia_driver_major(raw: &str) -> Option<u32> {
    for token in raw.split(|c: char| !c.is_ascii_digit() && c != '.') {
        let trimmed = token.trim_matches('.');
        if let Some((maj_str, _rest)) = trimmed.split_once('.') {
            if let Ok(maj) = maj_str.parse::<u32>() {
                if (300..=999).contains(&maj) {
                    return Some(maj);
                }
            }
        }
    }
    None
}

/// Queries active NVIDIA driver major version via nvidia-smi or Linux /proc/driver/nvidia/version.
pub fn nvidia_driver_major() -> Option<u32> {
    if let Ok(output) = os::create_hidden_command("nvidia-smi")
        .args(["--query-gpu=driver_version", "--format=csv,noheader"])
        .output()
    {
        if output.status.success() {
            if let Some(maj) = parse_nvidia_driver_major(&String::from_utf8_lossy(&output.stdout)) {
                return Some(maj);
            }
        }
    }
    #[cfg(target_os = "linux")]
    if let Ok(proc_ver) = fs::read_to_string("/proc/driver/nvidia/version") {
        if let Some(maj) = parse_nvidia_driver_major(&proc_ver) {
            return Some(maj);
        }
    }
    None
}

/// Parses Darwin kernel release (e.g. "23.3.0" on macOS 14.3) into (major, minor).
#[allow(dead_code)]
pub fn parse_darwin_release_tuple(release: &str) -> Option<(u32, u32)> {
    let mut parts = release.trim().split('.');
    let major = parts.next()?.parse::<u32>().ok()?;
    let minor = parts.next().and_then(|p| p.parse::<u32>().ok()).unwrap_or(0);
    Some((major, minor))
}

/// Returns true when host Darwin kernel corresponds to macOS < 14.4 (Darwin < 23.4).
#[allow(dead_code)]
pub fn is_macos_below_14_4_from_parts(os_name: &str, darwin_release: &str) -> bool {
    if os_name != "macos" {
        return false;
    }
    match parse_darwin_release_tuple(darwin_release) {
        Some((maj, min)) => maj < 23 || (maj == 23 && min < 4),
        None => false,
    }
}

/// Returns true on macOS < 14.4 (Sonoma 14.4 = Darwin 23.4, where Qt 6.12+ _os_sync_wait_on_address exists).
pub fn is_host_macos_below_14_4() -> bool {
    #[cfg(target_os = "macos")]
    {
        if let Ok(out) = os::create_hidden_command("uname").arg("-r").output() {
            if out.status.success() {
                let rel = String::from_utf8_lossy(&out.stdout);
                return is_macos_below_14_4_from_parts("macos", &rel);
            }
        }
    }
    false
}

/// Returns compatible PySide6 pip requirement for target host ("PySide6<6.10" on macOS < 14.4, else "PySide6").
#[allow(dead_code)]
pub fn pyside6_requirement_for_parts(os_name: &str, darwin_release: &str) -> &'static str {
    if is_macos_below_14_4_from_parts(os_name, darwin_release) {
        "PySide6<6.10"
    } else {
        "PySide6"
    }
}

pub fn host_pyside6_requirement() -> &'static str {
    if is_host_macos_below_14_4() {
        "PySide6<6.10"
    } else {
        "PySide6"
    }
}

fn has_nvidia_hardware_candidate() -> bool {
    #[cfg(target_os = "windows")]
    {
        if Path::new(r"C:\Windows\System32\nvcuda.dll").exists()
            || Path::new(r"C:\Windows\System32\nvapi64.dll").exists()
        {
            return true;
        }
        let hklm = winreg::RegKey::predef(winreg::enums::HKEY_LOCAL_MACHINE);
        if let Ok(class_key) = hklm.open_subkey(
            r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}",
        ) {
            for subkey in class_key.enum_keys().filter_map(|k| k.ok()) {
                if let Ok(dev) = class_key.open_subkey(&subkey) {
                    if let Ok(desc) = dev.get_value::<String, _>("DriverDesc") {
                        if desc.to_lowercase().contains("nvidia") {
                            return true;
                        }
                    }
                }
            }
        }
    }
    #[cfg(target_os = "linux")]
    {
        if Path::new("/dev/nvidia0").exists() || Path::new("/proc/driver/nvidia").exists() {
            return true;
        }
        if Path::new("/usr/lib/wsl/lib/libcuda.so.1").exists()
            || Path::new("/usr/lib/wsl/lib/libcuda.so").exists()
        {
            return true;
        }
        if let Ok(output) = os::create_hidden_command("lspci").output() {
            if String::from_utf8_lossy(&output.stdout)
                .to_lowercase()
                .contains("nvidia")
            {
                return true;
            }
        }
        if let Ok(output) = os::create_hidden_command("lshw")
            .args(["-C", "display"])
            .output()
        {
            if String::from_utf8_lossy(&output.stdout)
                .to_lowercase()
                .contains("nvidia")
            {
                return true;
            }
        }
    }
    false
}

/// Detects NVIDIA GPU hardware AND CUDA 12 compatible driver (>= 525).
pub fn detect_nvidia_gpu() -> bool {
    if !has_nvidia_hardware_candidate() {
        return nvidia_driver_major().is_some_and(|maj| maj >= MIN_NVIDIA_DRIVER_MAJOR);
    }
    match nvidia_driver_major() {
        Some(maj) => maj >= MIN_NVIDIA_DRIVER_MAJOR,
        None => {
            #[cfg(target_os = "windows")]
            {
                Path::new(r"C:\Windows\System32\nvcuda.dll").exists()
            }
            #[cfg(target_os = "linux")]
            {
                Path::new("/dev/nvidia0").exists()
                    || Path::new("/proc/driver/nvidia/version").exists()
                    || Path::new("/usr/lib/wsl/lib/libcuda.so.1").exists()
            }
            #[cfg(not(any(target_os = "windows", target_os = "linux")))]
            {
                false
            }
        }
    }
}

/// Minimum dedicated VRAM required for Vulkan FP16 ggml-large-v3.bin (3.1 GB weights +
/// ~1-1.5 GB buffers without Flash Attention + OS/Resolve headroom -> >= 6 GB cards only).
pub const MIN_VULKAN_VRAM_BYTES: u64 = 5_800_000_000;

fn normalize_gpu_tokens(adapter_name: &str) -> Vec<String> {
    let cleaned = adapter_name
        .to_lowercase()
        .replace("(tm)", "")
        .replace("(r)", "");
    cleaned
        .split(|c: char| !c.is_ascii_alphanumeric())
        .filter(|s| !s.is_empty())
        .map(|s| s.to_string())
        .collect()
}

fn is_discrete_intel_arc_tokens(tokens: &[String]) -> bool {
    for win in tokens.windows(2) {
        if win[0] == "arc" {
            let next = win[1].as_str();
            if next == "pro" {
                return true;
            }
            let b = next.as_bytes();
            if b.len() == 4
                && (b[0] == b'a' || b[0] == b'b')
                && b[1].is_ascii_digit()
                && b[2].is_ascii_digit()
                && b[3].is_ascii_digit()
            {
                return true;
            }
        }
    }
    false
}

fn is_discrete_amd_modern_tokens(tokens: &[String]) -> bool {
    for i in 0..tokens.len() {
        let tok = tokens[i].as_str();
        if tok == "rx" && i + 1 < tokens.len() {
            let next = tokens[i + 1].as_str();
            let b = next.as_bytes();
            let digit_len = b.iter().take_while(|c| c.is_ascii_digit()).count();
            if (3..=4).contains(&digit_len) && b.len() <= digit_len + 1 {
                return true;
            }
            if next == "vega" && i + 2 < tokens.len() {
                let vnum = tokens[i + 2].as_str();
                if vnum == "56" || vnum == "64" {
                    return true;
                }
            }
        }
        if tok == "radeon" && i + 1 < tokens.len() {
            let next = tokens[i + 1].as_str();
            if next == "pro" || next == "vii" {
                return true;
            }
        }
        if tok == "vega" && i + 1 < tokens.len() && tokens[i + 1] == "frontier" {
            return true;
        }
    }
    false
}

/// Decision 4A (S2B) unified iGPU / legacy GPU / software renderer blacklist.
/// MUST match Python `wcpp_backend.is_legacy_vulkan_igpu()` 1:1.
/// Blacklist always takes precedence over generic `RX` / `Arc` rules.
pub fn is_legacy_or_igpu_name(adapter_name: &str) -> bool {
    let trimmed = adapter_name.trim();
    if trimmed.is_empty() {
        return false;
    }
    let low = trimmed.to_lowercase();
    let sw_markers = [
        "llvmpipe",
        "lavapipe",
        "swiftshader",
        "microsoft basic render",
        "microsoft remote display",
        "basic display",
        "softpipe",
        "qxl",
        "virtio",
        "vmware",
        "virtualbox",
        "bochs",
        "cirrus",
        "hyper-v",
    ];
    if sw_markers.iter().any(|m| low.contains(m)) {
        return true;
    }

    let tokens = normalize_gpu_tokens(trimmed);
    let has_tok = |target: &str| tokens.iter().any(|t| t == target);

    // Intel: ONLY discrete Arc Axxx / Bxxx / Pro is non-iGPU
    let is_intel_like = has_tok("intel")
        || has_tok("iris")
        || tokens.windows(2).any(|w| (w[0] == "uhd" || w[0] == "hd") && w[1] == "graphics")
        || (has_tok("arc") && !has_tok("radeon") && !has_tok("amd"));
    if is_intel_like {
        return !is_discrete_intel_arc_tokens(&tokens);
    }

    // AMD iGPU traps MUST run BEFORE generic RX checks:
    // 1. RX Vega 1..11 / M / Graphics (APUs like Ryzen 2400G/3400G/3700U)
    for win in tokens.windows(3) {
        if win[0] == "rx" && win[1] == "vega" {
            let v = win[2].as_str();
            if matches!(
                v,
                "1" | "2" | "3" | "4" | "5" | "6" | "7" | "8" | "9" | "10" | "11" | "m" | "graphics"
            ) {
                return true;
            }
        }
    }

    // 2. Mobile RDNA APU series (610M/660M/680M/740M/760M/780M/880M/890M)
    for tok in &tokens {
        let b = tok.as_bytes();
        if b.len() == 4
            && matches!(b[0], b'6' | b'7' | b'8')
            && b[1].is_ascii_digit()
            && b[2].is_ascii_digit()
            && b[3] == b'm'
        {
            return true;
        }
    }

    // 3. Any other Vega except discrete desktop RX Vega 56/64, Radeon Pro Vega, Vega Frontier
    if has_tok("vega") {
        let is_discrete_vega = tokens
            .windows(3)
            .any(|w| w[0] == "rx" && w[1] == "vega" && (w[2] == "56" || w[2] == "64"))
            || tokens.windows(2).any(|w| w[0] == "pro" && w[1] == "vega")
            || tokens.windows(2).any(|w| w[0] == "vega" && w[1] == "frontier");
        if !is_discrete_vega {
            return true;
        }
    }

    // 4. Bare "AMD Radeon(TM) Graphics" APU without modern discrete model designation
    if tokens.windows(2).any(|w| w[0] == "radeon" && w[1] == "graphics")
        && !is_discrete_amd_modern_tokens(&tokens)
    {
        return true;
    }

    // 5. Legacy pre-RX AMD GPUs (Radeon HD, R2-R9, old GCN / APU codenames)
    if tokens.windows(2).any(|w| {
        w[0] == "radeon"
            && (w[1] == "hd"
                || matches!(
                    w[1].as_str(),
                    "r2" | "r3" | "r4" | "r5" | "r6" | "r7" | "r8" | "r9"
                ))
    }) {
        return true;
    }

    let legacy_codenames = [
        "kaveri", "kabini", "mullins", "carrizo", "stoney", "bonaire", "hawaii",
        "tahiti", "pitcairn", "oland", "hainan", "raven", "picasso", "renoir",
        "cezanne", "lucienne", "barcelo", "rembrandt", "phoenix", "vangogh", "mendocino",
    ];
    if low.contains("cape verde") || tokens.iter().any(|t| legacy_codenames.contains(&t.as_str())) {
        return true;
    }

    false
}

/// Returns true ONLY for explicitly recognized modern discrete AMD/Intel GPUs
/// not blacklisted by `is_legacy_or_igpu_name()`.
pub fn is_modern_discrete_vulkan_name(adapter_name: &str) -> bool {
    let trimmed = adapter_name.trim();
    if trimmed.is_empty() {
        return false;
    }
    let low = trimmed.to_lowercase();
    if low.contains("nvidia") || low.contains("geforce") || low.contains("quadro") || low.contains("tesla") {
        return false;
    }
    if is_legacy_or_igpu_name(trimmed) {
        return false;
    }
    let tokens = normalize_gpu_tokens(trimmed);
    is_discrete_amd_modern_tokens(&tokens) || is_discrete_intel_arc_tokens(&tokens)
}

/// Shared Decision 4A (S2B) Vulkan eligibility gate (1:1 identical with Python `wcpp_backend.is_eligible_vulkan_gpu`).
/// `device_type`: Some(2) = DISCRETE_GPU, Some(1) = INTEGRATED_GPU, Some(3) = VIRTUAL_GPU, Some(4) = CPU, None = unknown.
pub fn is_eligible_vulkan_gpu(
    device_type: Option<u32>,
    adapter_name: &str,
    vram_bytes: Option<u64>,
) -> bool {
    let trimmed = adapter_name.trim();
    if trimmed.is_empty() {
        return false;
    }
    if matches!(device_type, Some(1) | Some(3) | Some(4)) {
        return false;
    }
    let low = trimmed.to_lowercase();
    if low.contains("nvidia") || low.contains("geforce") || low.contains("quadro") || low.contains("tesla") {
        return false;
    }
    if is_legacy_or_igpu_name(trimmed) {
        return false;
    }
    let vram = match vram_bytes {
        Some(v) if v >= MIN_VULKAN_VRAM_BYTES => v,
        _ => return false,
    };
    let _ = vram;
    if device_type == Some(2) {
        return true;
    }
    is_modern_discrete_vulkan_name(trimmed)
}

/// Parses `vulkaninfo --summary` output into `(device_type, device_name)` tuples.
pub fn parse_vulkaninfo_summary(summary_stdout: &str) -> Vec<(u32, String)> {
    let mut adapters = Vec::new();
    let mut cur_type: u32 = 0;
    for line in summary_stdout.lines() {
        let trimmed = line.trim();
        let low = trimmed.to_lowercase();
        if low.starts_with("devicetype") {
            if low.contains("discrete_gpu") {
                cur_type = 2;
            } else if low.contains("integrated_gpu") {
                cur_type = 1;
            } else if low.contains("virtual_gpu") {
                cur_type = 3;
            } else if low.contains("cpu") {
                cur_type = 4;
            } else {
                cur_type = 0;
            }
        } else if low.starts_with("devicename") {
            if let Some((_, val)) = trimmed.split_once('=') {
                let name = val.trim().to_string();
                if !name.is_empty() {
                    adapters.push((cur_type, name));
                    cur_type = 0;
                }
            }
        }
    }
    adapters
}

/// Parses largest `MEMORY_HEAP_DEVICE_LOCAL_BIT` size (in bytes) per GPU block from full `vulkaninfo` output.
pub fn parse_vulkaninfo_vram_bytes(full_stdout: &str) -> Vec<u64> {
    let mut per_gpu = Vec::new();
    let mut in_gpu = false;
    let mut cur_max: u64 = 0;
    let mut pending_size: u64 = 0;

    for raw_line in full_stdout.lines() {
        let s = raw_line.trim();
        let low = s.to_lowercase();
        if low.starts_with("gpu") {
            let after_gpu = &low[3..];
            let digit_len = after_gpu.bytes().take_while(|b| b.is_ascii_digit()).count();
            if digit_len > 0 && after_gpu[digit_len..].trim_start().starts_with(':') {
                if in_gpu {
                    per_gpu.push(cur_max);
                }
                in_gpu = true;
                cur_max = 0;
                pending_size = 0;
                continue;
            }
        }
        if !in_gpu {
            continue;
        }
        if low.starts_with("size") {
            if let Some((_, rhs)) = s.split_once('=') {
                let num_str: String = rhs
                    .trim_start()
                    .chars()
                    .take_while(|c| c.is_ascii_digit())
                    .collect();
                pending_size = num_str.parse::<u64>().unwrap_or(0);
            }
        } else if low.contains("memory_heap_device_local_bit") && pending_size > 0 {
            if pending_size > cur_max {
                cur_max = pending_size;
            }
            pending_size = 0;
        } else if low.starts_with("memoryheaps[") {
            pending_size = 0;
        }
    }
    if in_gpu {
        per_gpu.push(cur_max);
    }
    per_gpu
}

/// Detects modern dedicated non-NVIDIA Vulkan GPU (>= 6 GB VRAM) eligible for wcpp_vulkan.
/// All integrated GPUs (AMD Vega/APU, Intel HD/UHD/Iris/Arc iGPU), legacy pre-RX GPUs,
/// software renderers, < 6 GB cards, and unknown-VRAM cards return `false` (-> StandardCpu).
pub fn detect_vulkan_gpu() -> bool {
    if detect_nvidia_gpu() {
        return false;
    }

    #[cfg(target_os = "windows")]
    {
        if !Path::new(r"C:\Windows\System32\vulkan-1.dll").exists() {
            return false;
        }
        // 1. Windows GPU class registry with 64-bit HardwareInformation.qwMemorySize
        // (NEVER 32-bit WMI AdapterRAM which truncates > 4 GB to ~4 GB!)
        let hklm = winreg::RegKey::predef(winreg::enums::HKEY_LOCAL_MACHINE);
        if let Ok(class_key) = hklm.open_subkey(
            r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}",
        ) {
            for subkey in class_key.enum_keys().filter_map(|k| k.ok()) {
                if let Ok(dev) = class_key.open_subkey(&subkey) {
                    if let Ok(desc) = dev.get_value::<String, _>("DriverDesc") {
                        let vram_bytes = dev
                            .get_value::<u64, _>("HardwareInformation.qwMemorySize")
                            .ok()
                            .or_else(|| {
                                dev.get_raw_value("HardwareInformation.qwMemorySize")
                                    .ok()
                                    .and_then(|rv| {
                                        if rv.bytes.len() >= 8 {
                                            let arr: [u8; 8] = rv.bytes[..8].try_into().ok()?;
                                            Some(u64::from_le_bytes(arr))
                                        } else {
                                            None
                                        }
                                    })
                            });
                        if is_eligible_vulkan_gpu(None, &desc, vram_bytes) {
                            return true;
                        }
                    }
                }
            }
        }
        // 2. Fallback to vulkaninfo --summary + memoryHeaps (strict DISCRETE_GPU + >= 6 GB VRAM)
        if let Ok(output) = os::create_hidden_command("vulkaninfo")
            .args(["--summary"])
            .output()
        {
            if output.status.success() {
                let parsed = parse_vulkaninfo_summary(&String::from_utf8_lossy(&output.stdout));
                let has_discrete_cand = parsed
                    .iter()
                    .any(|(dt, name)| *dt == 2 && !is_legacy_or_igpu_name(name));
                if has_discrete_cand {
                    let vrams = os::create_hidden_command("vulkaninfo")
                        .output()
                        .ok()
                        .filter(|o| o.status.success())
                        .map(|o| parse_vulkaninfo_vram_bytes(&String::from_utf8_lossy(&o.stdout)))
                        .unwrap_or_default();
                    for (idx, (dt, name)) in parsed.iter().enumerate() {
                        let vram = vrams.get(idx).copied().filter(|&v| v > 0);
                        if is_eligible_vulkan_gpu(Some(*dt), name, vram) {
                            return true;
                        }
                    }
                }
            }
        }
    }

    #[cfg(target_os = "linux")]
    {
        let has_vk_loader = [
            "/usr/lib/x86_64-linux-gnu/libvulkan.so.1",
            "/usr/lib/libvulkan.so.1",
            "/usr/lib64/libvulkan.so.1",
            "/lib/x86_64-linux-gnu/libvulkan.so.1",
        ]
        .iter()
        .any(|p| Path::new(p).exists());
        if !has_vk_loader {
            return false;
        }

        // Collect DRM VRAM entries for AMD/Intel cards
        let mut drm_cards: Vec<(String, u64)> = Vec::new();
        if let Ok(entries) = fs::read_dir("/sys/class/drm") {
            for entry in entries.flatten() {
                let fname = entry.file_name().to_string_lossy().to_string();
                if !fname.starts_with("card") || !fname[4..].chars().all(|c| c.is_ascii_digit()) {
                    continue;
                }
                let dev_dir = entry.path().join("device");
                let vendor = fs::read_to_string(dev_dir.join("vendor"))
                    .unwrap_or_default()
                    .trim()
                    .to_lowercase();
                if vendor != "0x1002" && vendor != "0x8086" {
                    continue;
                }
                let vram_bytes = fs::read_to_string(dev_dir.join("mem_info_vram_total"))
                    .or_else(|_| fs::read_to_string(dev_dir.join("lmem_total_bytes")))
                    .ok()
                    .and_then(|s| s.trim().parse::<u64>().ok())
                    .unwrap_or(0);
                let pci_slot = fs::read_to_string(dev_dir.join("uevent"))
                    .unwrap_or_default()
                    .lines()
                    .find_map(|l| l.strip_prefix("PCI_SLOT_NAME="))
                    .unwrap_or("")
                    .trim()
                    .to_string();
                drm_cards.push((pci_slot, vram_bytes));
            }
        }

        // 1. Primary Linux path: vulkaninfo --summary (DISCRETE_GPU + name + VRAM)
        if let Ok(output) = os::create_hidden_command("vulkaninfo")
            .args(["--summary"])
            .output()
        {
            if output.status.success() {
                let parsed = parse_vulkaninfo_summary(&String::from_utf8_lossy(&output.stdout));
                let has_discrete_cand = parsed
                    .iter()
                    .any(|(dt, name)| *dt == 2 && !is_legacy_or_igpu_name(name));
                if has_discrete_cand {
                    let vrams = os::create_hidden_command("vulkaninfo")
                        .output()
                        .ok()
                        .filter(|o| o.status.success())
                        .map(|o| parse_vulkaninfo_vram_bytes(&String::from_utf8_lossy(&o.stdout)))
                        .unwrap_or_default();
                    let nonzero_drm: Vec<u64> = drm_cards.iter().filter_map(|(_, v)| (*v > 0).then_some(*v)).collect();
                    for (idx, (dt, name)) in parsed.iter().enumerate() {
                        let mut vram = vrams.get(idx).copied().filter(|&v| v > 0);
                        if vram.is_none() && *dt == 2 && nonzero_drm.len() == 1 {
                            vram = Some(nonzero_drm[0]);
                        }
                        if is_eligible_vulkan_gpu(Some(*dt), name, vram) {
                            return true;
                        }
                    }
                }
                return false;
            }
        }

        // 2. Fallback when vulkaninfo is not installed: lspci (card name) + mem_info_vram_total
        for (pci_slot, vram_bytes) in drm_cards {
            if pci_slot.is_empty() || vram_bytes < MIN_VULKAN_VRAM_BYTES {
                continue;
            }
            if let Ok(out) = os::create_hidden_command("lspci")
                .args(["-s", &pci_slot])
                .output()
            {
                if out.status.success() {
                    let line = String::from_utf8_lossy(&out.stdout);
                    let first = line.lines().next().unwrap_or("").trim();
                    let desc = first.rsplit_once(':').map(|(_, r)| r.trim()).unwrap_or(first);
                    if is_eligible_vulkan_gpu(None, desc, Some(vram_bytes)) {
                        return true;
                    }
                }
            }
        }
    }

    false
}

/// Classifies macOS host hardware tier (Apple Silicon vs Intel Mac x86_64).
#[allow(dead_code)]
pub fn classify_macos_hardware_tier(
    arch: &str,
    cpu_brand: &str,
    proc_translated: bool,
) -> HardwareTier {
    let arch_low = arch.trim().to_ascii_lowercase();
    if arch_low == "aarch64" || arch_low == "arm64" || proc_translated {
        return HardwareTier::AppleSilicon;
    }
    if cpu_brand.to_ascii_lowercase().contains("apple") {
        return HardwareTier::AppleSilicon;
    }
    HardwareTier::StandardCpu
}

/// Detects the target hardware tier for the current machine
pub fn detect_hardware_tier() -> HardwareTier {
    #[cfg(all(target_os = "macos", target_arch = "aarch64"))]
    {
        return HardwareTier::AppleSilicon;
    }

    #[cfg(all(target_os = "macos", not(target_arch = "aarch64")))]
    {
        // Check for Apple Silicon if running in translated x86_64 mode (Rosetta 2)
        let proc_translated = os::create_hidden_command("sysctl")
            .args(["-n", "sysctl.proc_translated"])
            .output()
            .ok()
            .is_some_and(|o| String::from_utf8_lossy(&o.stdout).trim() == "1");
        let brand = os::create_hidden_command("sysctl")
            .args(["-n", "machdep.cpu.brand_string"])
            .output()
            .ok()
            .map(|o| String::from_utf8_lossy(&o.stdout).to_string())
            .unwrap_or_default();
        return classify_macos_hardware_tier(std::env::consts::ARCH, &brand, proc_translated);
    }

    #[cfg(not(target_os = "macos"))]
    {
        if detect_nvidia_gpu() {
            return HardwareTier::NvidiaCuda;
        }
        if detect_vulkan_gpu() {
            return HardwareTier::VulkanGpu;
        }
        HardwareTier::StandardCpu
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_hardware_tier_requirements() {
        // Platform-specific calculations (S6A: full 3.1 GB large-v3 + dual ONNX aligners + venv)
        assert_eq!(
            HardwareTier::required_gb_for("windows", HardwareTier::NvidiaCuda),
            6.0
        );
        assert_eq!(
            HardwareTier::required_gb_for("windows", HardwareTier::VulkanGpu),
            5.0
        );
        assert_eq!(
            HardwareTier::required_gb_for("windows", HardwareTier::StandardCpu),
            4.8
        );

        assert_eq!(
            HardwareTier::required_gb_for("macos", HardwareTier::AppleSilicon),
            4.6
        );
        assert_eq!(
            HardwareTier::required_gb_for("macos", HardwareTier::StandardCpu),
            4.8
        );

        assert_eq!(
            HardwareTier::required_gb_for("linux", HardwareTier::NvidiaCuda),
            5.3
        );
        assert_eq!(
            HardwareTier::required_gb_for("linux", HardwareTier::VulkanGpu),
            4.6
        );
        assert_eq!(
            HardwareTier::required_gb_for("linux", HardwareTier::StandardCpu),
            4.4
        );

        // Tags
        assert_eq!(HardwareTier::NvidiaCuda.tag(), "NVIDIA CUDA");
        assert_eq!(HardwareTier::VulkanGpu.tag(), "AMD / Intel Vulkan GPU");
        assert_eq!(HardwareTier::AppleSilicon.tag(), "Apple Silicon");
        assert!(!HardwareTier::StandardCpu.tag().is_empty());

        let detected = detect_hardware_tier();
        assert!(detected.required_gb() >= 1.0);
        assert!(!detected.tag().is_empty());
    }

    #[test]
    fn test_s2b_vulkan_gpu_classification_and_vram_gate() {
        let gb = 1024_u64 * 1024 * 1024;

        // Integrated GPUs, APU traps (RX Vega 10/11, 780M, Core Ultra Arc iGPU), old pre-RX, software -> StandardCpu (false)
        for bad_name in [
            "AMD Radeon Vega 8",
            "AMD Radeon(TM) Vega 8 Graphics",
            "AMD Radeon RX Vega 10",
            "AMD Radeon RX Vega 11",
            "AMD Radeon(TM) Graphics",
            "AMD Radeon 780M Graphics",
            "AMD Radeon 680M",
            "AMD Radeon 890M",
            "AMD Radeon HD 6850",
            "AMD Radeon R7 260X",
            "AMD Radeon(TM) R5 Graphics",
            "Intel(R) HD Graphics 530",
            "Intel(R) UHD Graphics 630",
            "Intel(R) Iris(R) Xe Graphics",
            "Intel(R) Arc(TM) Graphics",
            "llvmpipe (LLVM 15.0.7, 256 bits)",
            "Microsoft Basic Render Driver",
        ] {
            assert!(
                is_legacy_or_igpu_name(bad_name),
                "Expected legacy/iGPU blacklist for: {}",
                bad_name
            );
            assert!(
                !is_eligible_vulkan_gpu(None, bad_name, Some(8 * gb)),
                "Expected StandardCpu for: {}",
                bad_name
            );
            assert!(
                !is_eligible_vulkan_gpu(Some(1), bad_name, Some(8 * gb)),
                "Expected StandardCpu (device_type=1) for: {}",
                bad_name
            );
        }

        // 4 GB discrete cards and unknown VRAM -> StandardCpu (false)
        assert!(!is_eligible_vulkan_gpu(Some(2), "AMD Radeon RX 6500 XT", Some(4 * gb)));
        assert!(!is_eligible_vulkan_gpu(Some(2), "AMD Radeon RX 6400", Some(4 * gb)));
        assert!(!is_eligible_vulkan_gpu(Some(2), "AMD Radeon RX 570", Some(4 * gb)));
        assert!(!is_eligible_vulkan_gpu(Some(2), "Intel(R) Arc(TM) A310 Graphics", Some(4 * gb)));
        assert!(!is_eligible_vulkan_gpu(Some(2), "AMD Radeon RX 6700 XT", None));
        assert!(!is_eligible_vulkan_gpu(Some(2), "AMD Radeon RX 6700 XT", Some(0)));

        // Modern discrete GPUs with >= 6 GB VRAM -> VulkanGpu (true)
        assert!(is_eligible_vulkan_gpu(Some(2), "AMD Radeon RX 6600", Some(8 * gb)));
        assert!(is_eligible_vulkan_gpu(None, "AMD Radeon RX 6600", Some(8 * gb)));
        assert!(is_eligible_vulkan_gpu(Some(2), "AMD Radeon RX 6700 XT", Some(12 * gb)));
        assert!(is_eligible_vulkan_gpu(None, "AMD Radeon RX 6700 XT", Some(12 * gb)));
        assert!(is_eligible_vulkan_gpu(Some(2), "Intel(R) Arc(TM) A770 Graphics", Some(16 * gb)));
        assert!(is_eligible_vulkan_gpu(None, "Intel(R) Arc(TM) A770 Graphics", Some(16 * gb)));
        assert!(is_eligible_vulkan_gpu(Some(2), "Intel(R) Arc(TM) B580 Graphics", Some(12 * gb)));
        assert!(is_eligible_vulkan_gpu(None, "AMD Radeon PRO W6800", Some(32 * gb)));

        // Linux vulkaninfo --summary + memoryHeaps parser
        let sample_summary = "\
    GPU0:
    deviceType = PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU
    deviceName = Intel(R) UHD Graphics 630 (CFL GT2)
    GPU1:
    deviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU
    deviceName = AMD Radeon RX 6700 XT (RADV NAVI22)
    ";
        let parsed = parse_vulkaninfo_summary(sample_summary);
        assert_eq!(parsed.len(), 2);
        assert_eq!(parsed[0], (1, "Intel(R) UHD Graphics 630 (CFL GT2)".to_string()));
        assert_eq!(parsed[1], (2, "AMD Radeon RX 6700 XT (RADV NAVI22)".to_string()));

        let sample_full = "\
    GPU0:
    memoryHeaps[0]:
        size = 8589934592 (0x200000000) (8.00 GiB)
        flags: count = 1
            MEMORY_HEAP_DEVICE_LOCAL_BIT
    GPU1:
    memoryHeaps[0]:
        size = 12884901888 (0x300000000) (12.00 GiB)
        flags: count = 1
            MEMORY_HEAP_DEVICE_LOCAL_BIT
    ";
        let vrams = parse_vulkaninfo_vram_bytes(sample_full);
        assert_eq!(vrams, vec![8 * gb, 12 * gb]);
        assert!(!is_eligible_vulkan_gpu(Some(parsed[0].0), &parsed[0].1, Some(vrams[0])));
        assert!(is_eligible_vulkan_gpu(Some(parsed[1].0), &parsed[1].1, Some(vrams[1])));
    }

    #[test]
    fn test_nvidia_driver_major_parser_min_525() {
        assert_eq!(parse_nvidia_driver_major("551.86\n"), Some(551));
        assert_eq!(
            parse_nvidia_driver_major("NVRM version: NVIDIA UNIX x86_64 Kernel Module  535.183.01  Sun May 12"),
            Some(535)
        );
        assert_eq!(parse_nvidia_driver_major("470.239.06"), Some(470));
        assert!(parse_nvidia_driver_major("524.99").unwrap() < MIN_NVIDIA_DRIVER_MAJOR);
        assert!(parse_nvidia_driver_major("525.60").unwrap() >= MIN_NVIDIA_DRIVER_MAJOR);
        assert_eq!(parse_nvidia_driver_major("no driver"), None);
    }

    #[test]
    fn test_macos_below_14_4_pyside6_pin() {
        // Darwin 23.3.0 = macOS 14.3, Darwin 22.6.0 = macOS 13.x, Darwin 21.6.0 = macOS 12.x -> pinned < 6.10
        assert!(is_macos_below_14_4_from_parts("macos", "23.3.0"));
        assert!(is_macos_below_14_4_from_parts("macos", "22.6.0"));
        assert!(is_macos_below_14_4_from_parts("macos", "21.6.0"));
        assert_eq!(pyside6_requirement_for_parts("macos", "23.3.0"), "PySide6<6.10");

        // Darwin 23.4.0 = macOS 14.4, Darwin 24.1.0 = macOS 15.x -> unpinned PySide6
        assert!(!is_macos_below_14_4_from_parts("macos", "23.4.0"));
        assert!(!is_macos_below_14_4_from_parts("macos", "24.1.0"));
        assert_eq!(pyside6_requirement_for_parts("macos", "23.4.0"), "PySide6");
        assert!(!is_macos_below_14_4_from_parts("linux", "22.0.0"));
    }

    #[test]
    fn test_s6b_intel_mac_x86_64_vs_apple_silicon() {
        assert_eq!(
            classify_macos_hardware_tier("x86_64", "Intel(R) Core(TM) i9-9880H CPU @ 2.30GHz", false),
            HardwareTier::StandardCpu
        );
        assert_eq!(
            classify_macos_hardware_tier("arm64", "Apple M3 Pro", false),
            HardwareTier::AppleSilicon
        );
        assert_eq!(
            classify_macos_hardware_tier("aarch64", "Apple M1", false),
            HardwareTier::AppleSilicon
        );
        assert_eq!(
            classify_macos_hardware_tier("x86_64", "Apple M2", true),
            HardwareTier::AppleSilicon
        );
    }
}
