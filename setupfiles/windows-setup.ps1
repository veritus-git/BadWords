# Copyright (c) 2026 Szymon Wolarz
# Licensed under the MIT License. See LICENSE file in the project root for full license information.

# ============================================================
#  BadWords Windows Bootstrapper v4.0
#  Run with: irm "https://raw.githubusercontent.com/veritus-git/BadWords/main/setupfiles/windows-setup.ps1" | iex
# ============================================================

$ErrorActionPreference = "Continue"

$RepoOwner        = "veritus-git"
$RepoName         = "BadWords"
$Tag              = if ($env:BADWORDS_TAG) { $env:BADWORDS_TAG } else { "latest" }
$ResolvedTag      = ""
$BinName          = "badwords-setup-windows.exe"
$INSTALLER_URL    = "https://raw.githubusercontent.com/$RepoOwner/$RepoName/main/setupfiles/setup.py"
$INSTALLER_URL_FB = "https://gitlab.com/badwords/BadWords/-/raw/main/setupfiles/setup.py"
$EMBED_URL        = "https://www.python.org/ftp/python/3.12.9/python-3.12.9-embed-amd64.zip"
$GETPIP_URL       = "https://bootstrap.pypa.io/get-pip.py"

# -- Local File Detection --------------------------------------
$ScriptDir = ""
if ($MyInvocation.MyCommand.Path) {
    $ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
}
$LocalBin     = if ($ScriptDir) { Join-Path $ScriptDir "..\installer\target\release\badwords-installer.exe" } else { "" }
$LocalDebug   = if ($ScriptDir) { Join-Path $ScriptDir "..\installer\target\debug\badwords-installer.exe" } else { "" }
$LocalSetup   = if ($ScriptDir) { Join-Path $ScriptDir "setup.py" } else { "" }
$LocalRepo    = if ($ScriptDir) { Split-Path -Parent $ScriptDir } else { "" }

# -- Directories -----------------------------------------------
$CacheDir   = Join-Path $env:LOCALAPPDATA "BadWords-bootstrap"
$EmbedPyDir = Join-Path $CacheDir "python"
$EmbedPyExe = Join-Path $EmbedPyDir "python.exe"
$TargetExe  = Join-Path $CacheDir "BadWords-Setup.exe"
$BW_TMP     = Join-Path ([System.IO.Path]::GetTempPath()) ("bw_bs_" + [System.Guid]::NewGuid().ToString("N").Substring(0,8))

New-Item -ItemType Directory -Path $CacheDir -Force | Out-Null
New-Item -ItemType Directory -Path $BW_TMP -Force | Out-Null

# -- Helper: Detect Windows 11 Smart App Control (Enforcement) -
function Test-SmartAppControlEnabled {
    try {
        $regPath = "HKLM:\SYSTEM\CurrentControlSet\Control\CI\Policy"
        if (Test-Path $regPath) {
            $props = Get-ItemProperty -Path $regPath -Name "VerifiedAndReputablePolicyState" -ErrorAction SilentlyContinue
            if ($null -ne $props -and $props.VerifiedAndReputablePolicyState -eq 1) {
                return $true
            }
        }
    } catch {}
    return $false
}

# -- Helper: Run Rich Terminal Python Fallback -----------------
function Invoke-PythonFallback($ReasonText = "", $SkipNativeLauncher = $false) {
    $UseSafeLauncher = $SkipNativeLauncher -or (Test-SmartAppControlEnabled)
    Write-Host ""
    Write-Host "========================================================================" -ForegroundColor Cyan
    Write-Host " [!] Windows Compatibility & Security Notice:" -ForegroundColor Yellow
    if (-not [string]::IsNullOrWhiteSpace($ReasonText)) {
        Write-Host "     $ReasonText" -ForegroundColor White
    } else {
        Write-Host "     The graphical installer binary could not start on this PC" -ForegroundColor White
        Write-Host "     (blocked by Smart App Control/SmartScreen or missing VC++ runtime)." -ForegroundColor White
    }
    if ($UseSafeLauncher) {
        Write-Host "     Shortcuts will use official signed Python (pythonw.exe) instead of unsigned BadWords.exe." -ForegroundColor Gray
    }
    Write-Host "========================================================================" -ForegroundColor Cyan
    Write-Host " How would you like to proceed?" -ForegroundColor White
    Write-Host "  [1] Run Terminal Installer via Python (Recommended - works everywhere)" -ForegroundColor Green
    Write-Host "  [2] Exit" -ForegroundColor DarkGray
    Write-Host "========================================================================" -ForegroundColor Cyan
    
    $choice = Read-Host "Select an option [1 or 2, default: 1]"
    if ([string]::IsNullOrWhiteSpace($choice)) {
        $choice = "1"
    }
    if ($choice -ne "1") {
        Write-Host "Setup cancelled by user." -ForegroundColor Yellow
        exit 0
    }

    Write-Host ""
    Write-Host "Preparing portable Python environment..." -ForegroundColor Cyan

    try {
        # 1. Ensure portable Python exists (cached)
        $NeedDownload = $true
        if (Test-Path $EmbedPyExe) {
            try {
                & $EmbedPyExe -c "import sys; exit(0 if sys.version_info >= (3,10) else 1)" 2>$null
                if ($LASTEXITCODE -eq 0) {
                    & $EmbedPyExe -m pip --version 2>$null | Out-Null
                    if ($LASTEXITCODE -eq 0) {
                        $NeedDownload = $false
                    }
                }
            } catch {}
        }

        if ($NeedDownload) {
            Write-Host "Downloading portable Python 3.12..." -ForegroundColor Cyan
            if (Test-Path $EmbedPyDir) {
                Remove-Item $EmbedPyDir -Recurse -Force -ErrorAction SilentlyContinue
            }
            New-Item -ItemType Directory -Path $EmbedPyDir -Force | Out-Null

            $EmbedZip = Join-Path $BW_TMP "python-embed.zip"
            try { Invoke-WebRequest -Uri $EMBED_URL -OutFile $EmbedZip -UseBasicParsing }
            catch { Write-Host "Failed to download embedded Python. Check your connection." -ForegroundColor Red; exit 1 }

            Expand-Archive -Path $EmbedZip -DestinationPath $EmbedPyDir -Force

            # Patch ._pth to enable pip/site-packages
            $pthFile = Get-ChildItem $EmbedPyDir -Filter "python*._pth" -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($pthFile) {
                $c = Get-Content $pthFile.FullName -Raw
                $c = $c -replace "#import site", "import site"
                Set-Content -Path $pthFile.FullName -Value $c -Encoding ASCII
            }

            $GetPipScript = Join-Path $BW_TMP "get-pip.py"
            try { Invoke-WebRequest -Uri $GETPIP_URL -OutFile $GetPipScript -UseBasicParsing }
            catch { Write-Host "Failed to download get-pip.py." -ForegroundColor Red; exit 1 }
            & $EmbedPyExe $GetPipScript --quiet 2>$null
        }

        # 2. Install rich to temp
        Write-Host "Installing dependencies (rich UI)..." -ForegroundColor Cyan
        $PkgDir = Join-Path $BW_TMP "packages"
        New-Item -ItemType Directory -Path $PkgDir -Force | Out-Null
        & $EmbedPyExe -m pip install rich --target $PkgDir --quiet 2>$null | Out-Null

        # 3. Download setup.py to temp (matching target release tag, never blindly main)
        $SetupPy = Join-Path $BW_TMP "setup.py"
        $downloaded = $false
        $SetupTargetTag = ""

        if ($LocalSetup -and (Test-Path $LocalSetup)) {
            Copy-Item -Path $LocalSetup -Destination $SetupPy -Force
            $downloaded = $true
        }

        if (-not $downloaded) {
            $SetupRefs = @()
            if ($Tag -ne "latest") {
                $SetupTargetTag = $Tag
                $CleanTag = $Tag.TrimStart("v", "V")
                $SetupRefs += $Tag
                if ($SetupRefs -notcontains $CleanTag) { $SetupRefs += $CleanTag }
                if ($SetupRefs -notcontains "v$CleanTag") { $SetupRefs += "v$CleanTag" }
            } else {
                if ($ResolvedTag) {
                    $SetupTargetTag = $ResolvedTag
                } else {
                    try {
                        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
                        $LatestRel = Invoke-RestMethod -Uri "https://api.github.com/repos/$RepoOwner/$RepoName/releases/latest" -UseBasicParsing -Headers @{"User-Agent"="BadWords-Bootstrapper"} -ErrorAction Stop
                        if ($LatestRel -and $LatestRel.tag_name -and -not $LatestRel.prerelease) {
                            $SetupTargetTag = $LatestRel.tag_name
                        }
                    } catch {
                        try {
                            $AllRel = Invoke-RestMethod -Uri "https://api.github.com/repos/$RepoOwner/$RepoName/releases" -UseBasicParsing -Headers @{"User-Agent"="BadWords-Bootstrapper"} -ErrorAction Stop
                            $StableRel = $AllRel | Where-Object { -not $_.draft -and -not $_.prerelease } | Select-Object -First 1
                            if ($StableRel -and $StableRel.tag_name) {
                                $SetupTargetTag = $StableRel.tag_name
                            }
                        } catch {}
                    }
                }
                if ($SetupTargetTag) {
                    $SetupRefs += $SetupTargetTag
                }
            }
            if ($UseSafeLauncher) {
                # Prefer latest setup.py from main in Smart App Control safe mode so even
                # existing releases (e.g. 4.2.3) get --no-native-launcher Desktop/Start Menu
                # shortcuts via signed pythonw.exe while still installing --version <tag>.
                $SetupRefs = @("main") + ($SetupRefs | Where-Object { $_ -ne "main" })
            } else {
                $SetupRefs += "main"
            }

            foreach ($ref in $SetupRefs) {
                $ghUrl = "https://raw.githubusercontent.com/$RepoOwner/$RepoName/$ref/setupfiles/setup.py"
                $glUrl = "https://gitlab.com/badwords/BadWords/-/raw/$ref/setupfiles/setup.py"
                foreach ($candUrl in @($ghUrl, $glUrl)) {
                    try {
                        Invoke-WebRequest -Uri $candUrl -OutFile $SetupPy -UseBasicParsing -ErrorAction Stop
                        if (Test-Path $SetupPy) {
                            $downloaded = $true
                            break
                        }
                    } catch {}
                }
                if ($downloaded) { break }
            }
        }

        if (-not $downloaded) {
            Write-Host "Failed to download setup.py." -ForegroundColor Red
            exit 1
        }

        # 4. Launch setup.py in CMD / Windows Terminal
        Write-Host "Launching BadWords Rich Setup..." -ForegroundColor Green
        $PyArg = "`"$SetupPy`" --platform windows --bootstrap-python `"$EmbedPyExe`""
        if ($SetupTargetTag) {
            $PyArg += " --version `"$SetupTargetTag`""
        }
        if ($LocalRepo -and (Test-Path $LocalSetup)) {
            $PyArg += " --local-repo `"$LocalRepo`""
        }
        if ($UseSafeLauncher) {
            $PyArg += " --no-native-launcher"
        }
        $CmdLine = "set PYTHONPATH=$PkgDir&& `"$EmbedPyExe`" $PyArg"
        $CmdArgs = "/c title BadWords Setup && mode con cols=88 lines=30 && $CmdLine"

        $wt = Join-Path $env:LOCALAPPDATA "Microsoft\WindowsApps\wt.exe"
        if (Test-Path $wt) {
            Start-Process -FilePath $wt -ArgumentList "--size", "88,30", "cmd.exe", $CmdArgs -WindowStyle Normal
        } else {
            Start-Process -FilePath "cmd.exe" -ArgumentList $CmdArgs -WindowStyle Normal
        }
        exit 0

    } catch {
        Write-Host "Error in fallback: $_" -ForegroundColor Red
        exit 1
    }
}

# -- Helper: Start Native Executable Safely ---------------------
function Clear-FileZoneIdentifier($path) {
    if (-not $path -or -not (Test-Path $path)) { return }
    try { Unblock-File -LiteralPath $path -ErrorAction SilentlyContinue } catch {}
    try { Unblock-File -Path $path -ErrorAction SilentlyContinue } catch {}
    try { Remove-Item -LiteralPath "$path:Zone.Identifier" -Force -ErrorAction SilentlyContinue } catch {}
}

function Test-BinaryNeedsMissingVcRuntime($exePath) {
    try {
        $vcDll = Join-Path $env:SystemRoot "System32\vcruntime140.dll"
        if (Test-Path $vcDll) { return $false }
        # Check whether this binary dynamically imports VCRUNTIME140.dll (older builds prior to static CRT)
        $bytes = [System.IO.File]::ReadAllBytes($exePath)
        $ascii = [System.Text.Encoding]::ASCII.GetString($bytes)
        if ($ascii.IndexOf("VCRUNTIME140.dll", [System.StringComparison]::OrdinalIgnoreCase) -ge 0) {
            return $true
        }
    } catch {}
    return $false
}

function Start-NativeExecutable($exePath, $arguments) {
    Clear-FileZoneIdentifier $exePath
    $parent = Split-Path -Parent $exePath
    if ($parent) {
        Clear-FileZoneIdentifier (Join-Path $parent "BadWords.exe")
        Clear-FileZoneIdentifier (Join-Path $parent "badwords-setup-windows.exe")
    }

    if (Test-BinaryNeedsMissingVcRuntime $exePath) {
        Invoke-PythonFallback "This Windows PC does not have Microsoft Visual C++ Runtime (VCRUNTIME140.dll) installed yet."
        return
    }

    try {
        $env:BADWORDS_BOOTSTRAP = "1"
        if ($arguments -and $arguments.Count -gt 0) {
            $p = Start-Process -FilePath $exePath -ArgumentList $arguments -PassThru -ErrorAction Stop
        } else {
            $p = Start-Process -FilePath $exePath -PassThru -ErrorAction Stop
        }
        if ($p -and $p.Id) {
            # Verify the process opens a window and does not immediately crash on startup (missing DLL or graphics init)
            $setupLog = Join-Path ([System.IO.Path]::GetTempPath()) "badwords_setup.log"
            for ($i = 0; $i -lt 25; $i++) {
                Start-Sleep -Milliseconds 200
                try { $p.Refresh() } catch {}
                if ($p.HasExited) {
                    if ($p.ExitCode -ne 0) {
                        $errDetail = ""
                        if (Test-Path $setupLog) {
                            try {
                                $errLine = Get-Content $setupLog -ErrorAction SilentlyContinue | Where-Object { $_ -match "ERR!" } | Select-Object -Last 1
                                if ($errLine) { $errDetail = " ($errLine)" }
                            } catch {}
                        }
                        Invoke-PythonFallback "The graphical installer exited immediately with error code $($p.ExitCode)$errDetail." $true
                        return
                    }
                    exit 0
                }
                if ($p.MainWindowHandle -ne [IntPtr]::Zero) {
                    exit 0
                }
            }
            exit 0
        }
    } catch {
        Invoke-PythonFallback "" $true
    }
}

# 0. Smart App Control & Force fallback check (skip unsigned .exe when SAC is enforced)
if (Test-SmartAppControlEnabled) {
    Invoke-PythonFallback "Windows Smart App Control is enabled on this PC, which blocks unsigned .exe binaries." $true
}
if ($env:BADWORDS_FORCE_FALLBACK -or ($args -and ($args -contains "--fallback" -or $args -contains "--no-native-launcher"))) {
    Invoke-PythonFallback "" $true
}
if ($args -and ($args -contains "--cli")) {
    Invoke-PythonFallback "" (Test-SmartAppControlEnabled)
}

# 1. Try local compiled or placed binary first (if inside repo clone or working dir)
$LocalRootBin = if ($ScriptDir) { Join-Path $ScriptDir "..\badwords-setup-windows.exe" } else { "" }
if ($LocalRootBin -and (Test-Path $LocalRootBin)) {
    Start-NativeExecutable $LocalRootBin $args
}
$CwdBin = Join-Path (Get-Location).Path "badwords-setup-windows.exe"
if ($CwdBin -and (Test-Path $CwdBin)) {
    Start-NativeExecutable $CwdBin $args
}
if ($LocalBin -and (Test-Path $LocalBin)) {
    Start-NativeExecutable $LocalBin $args
}
if ($LocalDebug -and (Test-Path $LocalDebug)) {
    Start-NativeExecutable $LocalDebug $args
}
$CargoToml = if ($ScriptDir) { Join-Path $ScriptDir "..\installer\Cargo.toml" } else { "" }
if ($CargoToml -and (Test-Path $CargoToml) -and (Get-Command "cargo" -ErrorAction SilentlyContinue)) {
    Write-Host "Compiling and launching BadWords Setup via cargo..." -ForegroundColor Cyan
    if ($args -and $args.Count -gt 0) {
        cargo run --release --manifest-path "$CargoToml" -- $args
    } else {
        cargo run --release --manifest-path "$CargoToml"
    }
    exit 0
}

# 2. Remote download binary
Write-Host "Downloading BadWords Setup..." -ForegroundColor Cyan

$DownloadUrl = if ($Tag -eq "latest") {
    "https://github.com/$RepoOwner/$RepoName/releases/latest/download/$BinName"
} else {
    "https://github.com/$RepoOwner/$RepoName/releases/download/$Tag/$BinName"
}

$Downloaded = $false
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -Uri $DownloadUrl -OutFile $TargetExe -UseBasicParsing
    $Downloaded = $true
} catch {
    try {
        $ApiUrl = "https://api.github.com/repos/$RepoOwner/$RepoName/releases"
        $Releases = Invoke-RestMethod -Uri $ApiUrl -UseBasicParsing -Headers @{"User-Agent"="BadWords-Bootstrapper"}
        $Eligible = if ($Tag -eq "latest") {
            $Releases | Where-Object { -not $_.draft -and -not $_.prerelease }
        } else {
            $CleanTag = $Tag.TrimStart("v", "V")
            $Releases | Where-Object { -not $_.draft -and ($_.tag_name -eq $Tag -or $_.tag_name -eq $CleanTag -or $_.tag_name -eq "v$CleanTag") }
        }
        $SelectedRelease = $Eligible | Select-Object -First 1
        if ($SelectedRelease -and $SelectedRelease.tag_name) {
            $ResolvedTag = $SelectedRelease.tag_name
        }
        $Asset = if ($SelectedRelease) {
            $SelectedRelease.assets | Where-Object { $_.name -eq $BinName -or $_.name -like "*windows*.exe" } | Select-Object -First 1
        } else { $null }
        if ($Asset) {
            Invoke-WebRequest -Uri $Asset.browser_download_url -OutFile $TargetExe -UseBasicParsing
            $Downloaded = $true
        }
        $LauncherAsset = if ($SelectedRelease) {
            $SelectedRelease.assets | Where-Object { $_.name -eq "BadWords.exe" } | Select-Object -First 1
        } else { $null }
        if ($LauncherAsset) {
            $TargetLauncher = Join-Path $CacheDir "BadWords.exe"
            Invoke-WebRequest -Uri $LauncherAsset.browser_download_url -OutFile $TargetLauncher -UseBasicParsing -ErrorAction SilentlyContinue
        }
    } catch {}
}

# Download BadWords.exe native launcher directly if available
$LauncherUrl = if ($Tag -eq "latest") {
    "https://github.com/$RepoOwner/$RepoName/releases/latest/download/BadWords.exe"
} else {
    "https://github.com/$RepoOwner/$RepoName/releases/download/$Tag/BadWords.exe"
}
$TargetLauncher = Join-Path $CacheDir "BadWords.exe"
try {
    Invoke-WebRequest -Uri $LauncherUrl -OutFile $TargetLauncher -UseBasicParsing -ErrorAction SilentlyContinue
} catch {}
Clear-FileZoneIdentifier $TargetExe
Clear-FileZoneIdentifier $TargetLauncher

if ($Downloaded -and (Test-Path $TargetExe)) {
    Start-NativeExecutable $TargetExe $args
} else {
    Invoke-PythonFallback
}
