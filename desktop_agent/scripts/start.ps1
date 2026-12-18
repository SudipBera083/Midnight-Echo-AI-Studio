$ErrorActionPreference = "Stop"
$AgentRoot = Split-Path -Parent $PSScriptRoot
Set-Location $AgentRoot

$PyExe = Join-Path $AgentRoot "venv\Scripts\python.exe"
if (-not (Test-Path $PyExe)) {
    throw "Isolated virtual environment not found at $AgentRoot\venv. Run .\scripts\setup.ps1 first."
}

Write-Host "Starting Midnight Echo Windows Desktop Agent (Press Ctrl+C to stop gracefully)..."
& $PyExe -m app.main
