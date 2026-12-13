$ErrorActionPreference = "Stop"

$Port = 9222
$BindHost = "127.0.0.1"
$ProfileDir = Join-Path $env:LOCALAPPDATA "MidnightEcho\BrowserProfile"

# Check if loopback CDP port 9222 is already listening to avoid duplicate instances
$client = New-Object System.Net.Sockets.TcpClient
try {
    $async = $client.BeginConnect($BindHost, $Port, $null, $null)
    $connected = $async.AsyncWaitHandle.WaitOne(500, $false)
    if ($connected -and $client.Connected) {
        $client.EndConnect($async)
        Write-Host "Dedicated Chrome CDP endpoint is already listening on http://$BindHost`:$Port."
        Write-Host "Using existing instance with profile: $ProfileDir"
        exit 0
    }
} catch {
    # Port not open yet; proceed to launch Chrome
} finally {
    $client.Dispose()
}

$ChromeCandidates = @(
    (Join-Path $env:ProgramFiles "Google\Chrome\Application\chrome.exe"),
    (Join-Path ${env:ProgramFiles(x86)} "Google\Chrome\Application\chrome.exe"),
    (Join-Path $env:LOCALAPPDATA "Google\Chrome\Application\chrome.exe")
)

$ChromeExe = $ChromeCandidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $ChromeExe) {
    Write-Error "Google Chrome executable not found. Install Google Chrome or set DESKTOP_AGENT_BROWSER_CHANNEL=msedge."
    exit 1
}

New-Item -ItemType Directory -Force -Path $ProfileDir | Out-Null

$ArgsList = @(
    "--user-data-dir=`"$ProfileDir`"",
    "--remote-debugging-port=$Port",
    "--remote-debugging-address=$BindHost",
    "--no-first-run",
    "--no-default-browser-check",
    "https://chatgpt.com",
    "https://gemini.google.com/app"
)

Write-Host "================================================================="
Write-Host "Midnight Echo AI Studio - Dedicated Chrome Launcher (Loopback CDP)"
Write-Host "================================================================="
Write-Host "Chrome Executable : $ChromeExe"
Write-Host "Isolated Profile  : $ProfileDir"
Write-Host "CDP Endpoint      : http://$BindHost`:$Port (loopback only)"
Write-Host ""
Write-Host "Manual Setup Steps:"
Write-Host "  1. Sign in to ChatGPT and Gemini in the opened Chrome window."
Write-Host "  2. Complete any MFA or CAPTCHA prompts manually."
Write-Host "  3. Keep this Chrome window open while running Midnight Echo Desktop Agent."
Write-Host "  4. Do NOT close this window when the agent disconnects."
Write-Host "================================================================="

Start-Process -FilePath $ChromeExe -ArgumentList $ArgsList
