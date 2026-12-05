# OpenAlgo Web Server Start / Restart Script
$ErrorActionPreference = 'SilentlyContinue'
Set-Location -Path $PSScriptRoot

$projectDir = $PSScriptRoot
$venvPython = Join-Path $projectDir ".venv\Scripts\python.exe"
$appFile    = Join-Path $projectDir "app.py"
$envFile    = Join-Path $projectDir ".env"

# Read configured ports from .env (fallback to 5001 / 8766)
$flaskPort = 5001
$wsPort    = 8766
if (Test-Path $envFile) {
    $envContent = Get-Content $envFile
    foreach ($line in $envContent) {
        if ($line -match "^\s*FLASK_PORT\s*=\s*['""]?(\d+)['""]?") {
            $flaskPort = [int]$Matches[1]
        }
        if ($line -match "^\s*WEBSOCKET_PORT\s*=\s*['""]?(\d+)['""]?") {
            $wsPort = [int]$Matches[1]
        }
    }
}

Write-Host "========================================================" -ForegroundColor Cyan
Write-Host " OpenAlgo Web Server Launcher" -ForegroundColor Green
Write-Host "========================================================" -ForegroundColor Cyan

# Find any running instance of THIS OpenAlgo Web Server
$pidsToStop = New-Object System.Collections.Generic.HashSet[int]

# 1. Match Python processes running app.py from this project directory
$procs = Get-CimInstance Win32_Process -Filter "Name = 'python.exe'"
foreach ($p in $procs) {
    if ($p.ProcessId -eq $PID) { continue }
    $cmd = $p.CommandLine
    $exe = $p.ExecutablePath
    if (($cmd -and $cmd -match 'app\.py' -and ($exe -eq $venvPython -or $cmd -match [regex]::Escape($projectDir))) -or
        ($exe -and $exe -eq $venvPython)) {
        [void]$pidsToStop.Add([int]$p.ProcessId)
    }
}

# 2. Also check listeners on our configured FLASK_PORT and WEBSOCKET_PORT
$listeners = Get-NetTCPConnection -State Listen | Where-Object { $_.LocalPort -in @($flaskPort, $wsPort) }
foreach ($conn in $listeners) {
    if ($conn.OwningProcess -gt 0) {
        $owner = Get-Process -Id $conn.OwningProcess
        # Never accidentally kill OpenAlgo Desktop if ports somehow match
        if ($owner -and $owner.ProcessName -ne 'openalgo-desktop') {
            [void]$pidsToStop.Add([int]$conn.OwningProcess)
        }
    }
}

if ($pidsToStop.Count -gt 0) {
    Write-Host "OpenAlgo Web Server is already running (PID: $($pidsToStop -join ', ')). Restarting..." -ForegroundColor Yellow
    foreach ($targetPid in $pidsToStop) {
        Stop-Process -Id $targetPid -Force
    }

    # Wait up to 5 seconds for ports to be released
    $deadline = (Get-Date).AddSeconds(5)
    while ((Get-Date) -lt $deadline) {
        $stillListening = Get-NetTCPConnection -State Listen | Where-Object { $_.LocalPort -in @($flaskPort, $wsPort) }
        if (-not $stillListening) { break }
        Start-Sleep -Milliseconds 250
    }
    Write-Host "Previous instance stopped." -ForegroundColor Gray
} else {
    Write-Host "No running instance found. Starting fresh..." -ForegroundColor Green
}

Write-Host "Starting OpenAlgo Web Server on http://127.0.0.1:$flaskPort ..." -ForegroundColor Cyan
Write-Host ""

$ErrorActionPreference = 'Continue'

# Hold SYSTEM + EXECUTION power requests (without DISPLAY) so Windows stays out of
# Modern Standby on AC while OpenAlgo runs, even after the screen turns off.
if (-not ("OpenAlgoPowerRequest" -as [type])) {
    Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;

public static class OpenAlgoPowerRequest {
    public const int PowerRequestSystemRequired = 1;
    public const int PowerRequestExecutionRequired = 3;

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct REASON_CONTEXT {
        public uint Version;
        public uint Flags;
        [MarshalAs(UnmanagedType.LPWStr)]
        public string SimpleReasonString;
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern IntPtr PowerCreateRequest(ref REASON_CONTEXT Context);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool PowerSetRequest(IntPtr PowerRequest, int RequestType);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool PowerClearRequest(IntPtr PowerRequest, int RequestType);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool CloseHandle(IntPtr hObject);
}
"@
}

$powerReqHandle = [IntPtr]::Zero
try {
    $reasonCtx = New-Object OpenAlgoPowerRequest+REASON_CONTEXT
    $reasonCtx.Version = 0
    $reasonCtx.Flags = 1 # POWER_REQUEST_CONTEXT_SIMPLE_STRING
    $reasonCtx.SimpleReasonString = "OpenAlgo Web Server running"

    $powerReqHandle = [OpenAlgoPowerRequest]::PowerCreateRequest([ref]$reasonCtx)
    if ($powerReqHandle -ne [IntPtr]::Zero -and $powerReqHandle -ne ([IntPtr](-1))) {
        [void][OpenAlgoPowerRequest]::PowerSetRequest($powerReqHandle, [OpenAlgoPowerRequest]::PowerRequestSystemRequired)
        [void][OpenAlgoPowerRequest]::PowerSetRequest($powerReqHandle, [OpenAlgoPowerRequest]::PowerRequestExecutionRequired)
        Write-Host "Power request active: keeping CPU/disk/network awake on AC (screen can still turn off)." -ForegroundColor DarkGray
    }
} catch {
    Write-Host "Warning: could not register Windows power request ($($_.Exception.Message))." -ForegroundColor Yellow
}

$exitCode = 0
try {
    & $venvPython $appFile
    $exitCode = $LASTEXITCODE
} finally {
    if ($powerReqHandle -ne [IntPtr]::Zero -and $powerReqHandle -ne ([IntPtr](-1))) {
        [void][OpenAlgoPowerRequest]::PowerClearRequest($powerReqHandle, [OpenAlgoPowerRequest]::PowerRequestSystemRequired)
        [void][OpenAlgoPowerRequest]::PowerClearRequest($powerReqHandle, [OpenAlgoPowerRequest]::PowerRequestExecutionRequired)
        [void][OpenAlgoPowerRequest]::CloseHandle($powerReqHandle)
    }
}

if ($exitCode -ne 0) {
    Write-Host ""
    Write-Host "OpenAlgo Web Server exited with code $exitCode." -ForegroundColor Red
    Read-Host "Press Enter to close this window"
}
