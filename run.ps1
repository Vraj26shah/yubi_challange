<#
  callaudit launcher for Windows.

  Usage:   .\run.ps1                 (or double-click run.cmd)
           .\run.ps1 -Mode python    force the no-Docker path
           .\run.ps1 -Port 8080      use another port
           .\run.ps1 -Stop           stop the Docker container

  Order of preference:
    1. Docker running                    -> docker compose up --build
    2. Docker Desktop installed, closed  -> start it, wait, then as above
    3. No Docker, Python 3.12-3.14       -> local .venv, pip install, run
    4. Nothing usable                    -> offer to install Python 3.13 with winget
  The browser opens on the dashboard once it answers.
#>
param(
    [ValidateSet("auto", "docker", "python")] [string] $Mode = "auto",
    [int] $Port = 8000,
    [switch] $NoBrowser,
    [switch] $Stop
)

# "Continue", not "Stop": in Windows PowerShell 5.1, "Stop" turns any stderr line from a native
# command (docker, py, pip) into a fatal error, even when it is redirected. Exit codes are checked instead.
$ErrorActionPreference = "Continue"
Set-Location -LiteralPath $PSScriptRoot

function Say([string] $msg)  { Write-Host "==> $msg" -ForegroundColor Cyan }
function Warn([string] $msg) { Write-Host "!!  $msg" -ForegroundColor Yellow }
function Fail([string] $msg) { Write-Host "XX  $msg" -ForegroundColor Red; exit 1 }

function Test-Health([int] $p) {
    try {
        $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 -Uri "http://localhost:$p/api/health"
        return ($r.StatusCode -eq 200)
    } catch { return $false }
}

function Test-PortBusy([int] $p) {
    $c = Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue
    return ($null -ne $c)
}

function Select-Port([int] $p) {
    for ($i = $p; $i -lt $p + 20; $i++) {
        if (-not (Test-PortBusy $i)) { return $i }
    }
    Fail "No free port between $p and $($p + 19)."
}

# Polls the health endpoint in a background job; when it answers, opens the browser and reports "up".
function Start-BrowserWatcher([int] $p) {
    return Start-Job -ArgumentList $p, ([bool]$NoBrowser) -ScriptBlock {
        param($p, $quiet)
        for ($i = 0; $i -lt 300; $i++) {
            try {
                $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 -Uri "http://localhost:$p/api/health"
                if ($r.StatusCode -eq 200) {
                    if (-not $quiet) { Start-Process "http://localhost:$p" }
                    Write-Output "up"; return
                }
            } catch { }
            Start-Sleep -Seconds 2
        }
    }
}

function Test-WatcherSawApp($job) {
    if ($null -eq $job) { return $false }
    $out = Receive-Job $job -ErrorAction SilentlyContinue
    return ($out -contains "up")
}

function Stop-BrowserWatcher($job) {
    if ($null -ne $job) { Stop-Job $job -ErrorAction SilentlyContinue; Remove-Job $job -Force -ErrorAction SilentlyContinue }
}

# ---------------------------------------------------------------- Docker

function Test-DockerEngine {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { return $false }
    $null = & docker info --format "{{.ServerVersion}}" 2>$null
    return ($LASTEXITCODE -eq 0)
}

function Find-DockerDesktop {
    $candidates = @(
        "$env:ProgramFiles\Docker\Docker\Docker Desktop.exe",
        "${env:ProgramFiles(x86)}\Docker\Docker\Docker Desktop.exe",
        "$env:LOCALAPPDATA\Docker\Docker Desktop.exe"
    )
    foreach ($c in $candidates) { if ($c -and (Test-Path -LiteralPath $c)) { return $c } }
    return $null
}

function Start-DockerIfNeeded {
    if (Test-DockerEngine) { return $true }
    $exe = Find-DockerDesktop
    if (-not $exe) { return $false }
    Say "Docker Desktop is installed but not running. Starting it..."
    Start-Process -FilePath $exe
    for ($i = 0; $i -lt 90; $i++) {           # up to 3 minutes
        Start-Sleep -Seconds 2
        if (Test-DockerEngine) { Say "Docker engine is up."; return $true }
        if ($i % 10 -eq 9) { Write-Host "    still waiting for the Docker engine..." }
    }
    Warn "Docker Desktop did not start within 3 minutes (first launch may ask you to accept terms or enable WSL)."
    return $false
}

function Test-Compose {
    $null = & docker compose version 2>$null
    return ($LASTEXITCODE -eq 0)
}

function Invoke-DockerRun {
    $p = $Port
    if (Test-PortBusy $p) {
        $p = Select-Port ($Port + 1)
        Warn "Port $Port is busy; using $p instead."
    }
    $env:CALLAUDIT_PORT = "$p"
    Say "Building and starting with Docker (first build: 1-3 minutes)."
    Say "The dashboard opens at http://localhost:$p when ready. Press Ctrl+C to stop."
    $job = Start-BrowserWatcher $p
    $code = 0
    try {
        & docker compose up --build | Out-Host     # Out-Host: stream the log even though the caller discards output
        $code = $LASTEXITCODE
    } finally {
        $sawApp = Test-WatcherSawApp $job
        Stop-BrowserWatcher $job
        & docker compose down 2>$null | Out-Null
    }
    if ($code -ne 0 -and -not $sawApp) {
        Warn "Docker build or start failed (exit code $code) before the dashboard came up."
        return $false
    }
    exit 0
}

# ---------------------------------------------------------------- Python

$Supported = @("3.13", "3.12", "3.14")   # 3.13 is what the pins were made with; 3.12 and 3.14 also pass the tests

function Get-PyVersion([string] $exe, [string[]] $pre = @()) {
    # Quiet probe: a missing, broken or policy-blocked interpreter just counts as "not found".
    $ErrorActionPreference = "SilentlyContinue"
    try {
        $v = & $exe @pre -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -ne 0) { return $null }
        return "$v".Trim()
    } catch { return $null }
}

function Find-Python {
    # Returns the command (as an array) for a supported Python, or $null. Preference follows $Supported.
    foreach ($want in $Supported) {
        if (Get-Command py -ErrorAction SilentlyContinue) {
            if ((Get-PyVersion "py" @("-$want")) -eq $want) { return @("py", "-$want") }
        }
        foreach ($name in @("python$want", "python", "python3")) {
            $cmd = Get-Command $name -ErrorAction SilentlyContinue
            if (-not $cmd -or $cmd.Source -like "*WindowsApps*") { continue }   # skip the Microsoft Store stub
            if ((Get-PyVersion $cmd.Source) -eq $want) { return @($cmd.Source) }
        }
        # standard install folders, for when Python is installed but not on PATH (e.g. right after winget)
        $tag = $want.Replace(".", "")
        foreach ($dir in @("$env:LOCALAPPDATA\Programs\Python\Python$tag", "$env:ProgramFiles\Python$tag")) {
            $exe = Join-Path $dir "python.exe"
            if ((Test-Path -LiteralPath $exe) -and ((Get-PyVersion $exe) -eq $want)) { return @($exe) }
        }
    }
    return $null
}

function Install-Python {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) { return $false }
    $answer = Read-Host "No supported Python (3.12-3.14) found. Install Python 3.13 now with winget? [Y/n]"
    if ($answer -and $answer -notmatch "^(y|yes)$") { return $false }
    & winget install --id Python.Python.3.13 -e --source winget --accept-package-agreements --accept-source-agreements
    # make the new install visible in this session
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
    return $true
}

function Invoke-PythonRun {
    $py = Find-Python
    if (-not $py) {
        if (Install-Python) { $py = Find-Python }
    }
    if (-not $py) {
        Write-Host ""
        Fail ("Neither Docker nor Python 3.12-3.14 is available. Install one of them and run this script again:`n" +
              "    Docker Desktop: https://www.docker.com/products/docker-desktop/`n" +
              "    Python 3.13:    https://www.python.org/downloads/  (tick 'Add python.exe to PATH')")
    }
    $pyExe = $py[0]; $pyArgs = @($py | Select-Object -Skip 1)

    $venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
    if (Test-Path -LiteralPath $venvPy) {
        $vv = Get-PyVersion $venvPy
        if ($Supported -notcontains $vv) {
            Warn "Existing .venv uses Python $vv; recreating it."
            Remove-Item -Recurse -Force -LiteralPath (Join-Path $PSScriptRoot ".venv")
        }
    }
    if (-not (Test-Path -LiteralPath $venvPy)) {
        Say "Creating a virtual environment in .venv"
        & $pyExe @pyArgs -m venv .venv
        if ($LASTEXITCODE -ne 0) { Fail "Could not create the virtual environment." }
    }

    # reinstall only when requirements.txt changed
    $stamp = Join-Path $PSScriptRoot ".venv\.requirements.sha256"
    $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $PSScriptRoot "requirements.txt")).Hash.ToLower()
    $old = $null
    if (Test-Path -LiteralPath $stamp) { $old = (Get-Content -LiteralPath $stamp -Raw).Trim() }
    if ($old -ne $hash) {
        Say "Installing pinned dependencies (about 100 MB, first time only)"
        & $venvPy -m pip install --disable-pip-version-check -q --no-deps -r requirements.txt
        if ($LASTEXITCODE -ne 0) { Fail "pip install failed. Check your internet connection and try again." }
        Set-Content -LiteralPath $stamp -Value $hash -Encoding ascii
    }

    $p = $Port
    if (Test-PortBusy $p) {
        $p = Select-Port ($Port + 1)
        Warn "Port $Port is busy; using $p instead."
    }
    Say "Running: generate -> audit -> evaluate -> verify -> test -> serve (about 90 seconds)."
    Say "The dashboard opens at http://localhost:$p when ready. Press Ctrl+C to stop."
    $job = Start-BrowserWatcher $p
    try {
        & $venvPy -m src.callaudit run --port $p
    } finally {
        Stop-BrowserWatcher $job
    }
    exit 0
}

# ---------------------------------------------------------------- main

if ($Stop) {
    if (Test-DockerEngine) { & docker compose down; Say "Stopped." } else { Say "Docker is not running; nothing to stop." }
    exit 0
}

if (Test-Health $Port) {
    Say "callaudit is already running at http://localhost:$Port"
    if (-not $NoBrowser) { Start-Process "http://localhost:$Port" }
    exit 0
}

if ($Mode -ne "python") {
    if ((Start-DockerIfNeeded) -and (Test-Compose)) { $null = Invoke-DockerRun }
    if ($Mode -eq "docker") { Fail "Docker with Compose v2 is not available." }
    Warn "Docker is not available. Falling back to plain Python."
}
Invoke-PythonRun
