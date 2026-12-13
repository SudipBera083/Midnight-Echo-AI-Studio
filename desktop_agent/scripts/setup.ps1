$ErrorActionPreference = "Stop"
$AgentRoot = Split-Path -Parent $PSScriptRoot
Set-Location $AgentRoot

$VenvDir = Join-Path $AgentRoot "venv"
if (-not (Test-Path (Join-Path $VenvDir "Scripts\python.exe"))) {
    $BasePy = (Get-ChildItem "$env:LOCALAPPDATA\Python\pythoncore-*\python.exe" -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName)
    if (-not $BasePy) { $BasePy = "python" }
    Write-Host "Creating isolated virtual environment at $VenvDir using $BasePy..."
    & $BasePy -m venv $VenvDir
}

$PipExe = Join-Path $VenvDir "Scripts\pip.exe"
$PyExe = Join-Path $VenvDir "Scripts\python.exe"

Write-Host "Installing desktop_agent dependencies into isolated venv..."
& $PyExe -m pip install --upgrade pip
& $PyExe -m pip install -r (Join-Path $AgentRoot "requirements.txt")
Write-Host "Installing Playwright Chromium browser into isolated cache..."
& $PyExe -m playwright install chromium

$EnvExample = Join-Path $AgentRoot ".env.example"
$EnvFile = Join-Path $AgentRoot ".env"
if (-not (Test-Path $EnvFile) -and (Test-Path $EnvExample)) {
    Copy-Item $EnvExample $EnvFile
    Write-Host "Created $EnvFile from .env.example. Please set MIDNIGHT_ECHO_AGENT_USER and MIDNIGHT_ECHO_AGENT_PASSWORD before starting."
}

Write-Host "Setup complete. Run .\scripts\start.ps1 to start the agent."
