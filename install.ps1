# install.ps1 - create the bridge data directory and optionally register it in DS Bot.
# Usage:
#   powershell -ExecutionPolicy Bypass -File .\install.ps1
#   powershell -ExecutionPolicy Bypass -File .\install.ps1 -RegisterDsBot
# Close the DSH / DS Bot window before using -RegisterDsBot (unless -Force is given).

param(
    [string]$BridgeHome = "",
    [string]$FreeHandBin = "",
    [switch]$RegisterDsBot,
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$bridgePath = Join-Path $root "bridge.py"
if (-not (Test-Path $bridgePath)) { throw "bridge.py not found next to install.ps1" }

function Resolve-FreeHandBin {
    if ($FreeHandBin -and (Test-Path $FreeHandBin)) { return (Resolve-Path $FreeHandBin).Path }
    if ($env:FREEHAND_BIN -and (Test-Path $env:FREEHAND_BIN)) { return (Resolve-Path $env:FREEHAND_BIN).Path }
    $sibling = Join-Path (Split-Path -Parent $root) "FreeHand\.venv\Scripts\freehand.exe"
    if (Test-Path $sibling) { return (Resolve-Path $sibling).Path }
    if ($env:FREEHAND_HOME) {
        $main = $env:FREEHAND_HOME
        $candidate = Join-Path (Split-Path -Parent (Split-Path -Parent $main)) "FreeHand\.venv\Scripts\freehand.exe"
        if (Test-Path $candidate) { return (Resolve-Path $candidate).Path }
    }
    $cmd = Get-Command "freehand.exe" -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return ""
}

function Resolve-BridgeHome {
    if ($BridgeHome) { return [System.IO.Path]::GetFullPath($BridgeHome) }
    if ($env:FREEHAND_BRIDGE_HOME) { return [System.IO.Path]::GetFullPath($env:FREEHAND_BRIDGE_HOME) }
    if ($env:FREEHAND_HOME) {
        $main = [System.IO.Path]::GetFullPath($env:FREEHAND_HOME)
        if ((Split-Path -Leaf $main).ToLower() -eq ".freehand") {
            return (Join-Path $env:USERPROFILE ".freehand-acp-bridge")
        }
        return (Join-Path (Split-Path -Parent $main) "bridge-home")
    }
    return (Join-Path $env:USERPROFILE ".freehand-acp-bridge")
}

$fh = Resolve-FreeHandBin
$homePath = Resolve-BridgeHome

if (-not $fh) {
    Write-Host "WARNING: freehand.exe was not found. Re-run with -FreeHandBin <path>, or set FREEHAND_BIN." -ForegroundColor Yellow
} else {
    Write-Host "FreeHand:    $fh"
}
Write-Host "Bridge home: $homePath"

New-Item -ItemType Directory -Force -Path $homePath | Out-Null
$cfgPath = Join-Path $homePath "config.json"
if (-not (Test-Path $cfgPath)) {
    $example = Join-Path $root "examples\config.example.json"
    Copy-Item $example $cfgPath
    Write-Host "Created $cfgPath (edit api_base/model if your gateway is not 127.0.0.1:3425)"
} else {
    Write-Host "Kept existing $cfgPath"
}
$authPath = Join-Path $homePath "auth.json"
if (-not (Test-Path $authPath)) {
    $auth = '{"api_keys": {"MAGPIE_GATEWAY_KEY": "magpie-freehand"}}'
    [System.IO.File]::WriteAllText($authPath, $auth, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "Created $authPath (change the key if your gateway uses another one)"
}

# Pick a Python interpreter: prefer the one next to freehand.exe's venv, then python.exe on PATH.
$py = ""
if ($fh) {
    $venvPy = Join-Path (Split-Path -Parent $fh) "python.exe"
    if (Test-Path $venvPy) { $py = $venvPy }
}
if (-not $py) {
    $cmd = Get-Command "python.exe" -ErrorAction SilentlyContinue
    if ($cmd) { $py = $cmd.Source }
}
if (-not $py) { $py = "python.exe" }

Write-Host ""
Write-Host "Next steps:"
Write-Host "  1. In DS Bot, add a custom local agent (or use -RegisterDsBot with DSH closed):"
Write-Host "       command : $py"
Write-Host "       args    : $bridgePath"
Write-Host "       env     : FREEHAND_BIN=$fh"
Write-Host "                 FREEHAND_BRIDGE_HOME=$homePath"
Write-Host "  2. Send a message in DS Bot; the model picker should list group/* and auto/* models."
Write-Host "  Docs: $root\README.md"

if ($RegisterDsBot) {
    $statePath = Join-Path $env:USERPROFILE ".dsh\bot\state.json"
    if (-not (Test-Path $statePath)) {
        Write-Host "DS Bot state.json not found at $statePath; register the agent manually." -ForegroundColor Yellow
        exit 0
    }
    $running = Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -like "*DeepSeek*" }
    if ($running -and -not $Force) {
        Write-Host "DSH/DS Bot is running. Close it and re-run with -RegisterDsBot (or pass -Force) so state.json is not overwritten." -ForegroundColor Yellow
        exit 1
    }
    $backup = "$statePath.bak-" + (Get-Date -Format "yyyyMMdd-HHmmss")
    Copy-Item $statePath $backup
    $raw = [System.IO.File]::ReadAllText($statePath, [System.Text.Encoding]::UTF8)
    $state = $raw | ConvertFrom-Json
    if (-not $state.localAgents) { $state | Add-Member -NotePropertyName localAgents -NotePropertyValue ([pscustomobject]@{}) -Force }
    $custom = @()
    if ($state.localAgents.custom) { $custom = @($state.localAgents.custom) }
    $entry = [pscustomobject]@{
        id      = "agent-freehand"
        name    = "FreeHand"
        command = $py
        args    = @($bridgePath)
        env     = [pscustomobject]@{
            FREEHAND_BIN          = $fh
            FREEHAND_BRIDGE_HOME  = $homePath
        }
    }
    $found = $false
    $updated = @()
    foreach ($item in $custom) {
        if ($item.id -eq "agent-freehand") { $updated += $entry; $found = $true } else { $updated += $item }
    }
    if (-not $found) { $updated += $entry }
    $state.localAgents | Add-Member -NotePropertyName custom -NotePropertyValue $updated -Force
    $json = $state | ConvertTo-Json -Depth 30
    [System.IO.File]::WriteAllText($statePath, $json, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "Registered agent-freehand in $statePath (backup: $backup)"
}
