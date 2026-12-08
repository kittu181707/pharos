<#
One-command private deployment: workbench + MCP (Streamable HTTP) + local open-weight model.

  .\scripts\deploy_private.ps1                 # rules-only + pinned local Qwen2.5 0.5B
  .\scripts\deploy_private.ps1 -RulesOnly      # deterministic engine only, no model container
  .\scripts\deploy_private.ps1 -Down           # stop the stack (volumes kept)

App, MCP and model containers run on an internal Docker network (no route out). Only an
nginx TCP gateway is published, on 127.0.0.1. The one step that needs the internet is the
first model download; it runs in a separate throwaway container.
#>
[CmdletBinding()]
param([switch]$RulesOnly, [switch]$Down)
$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')

$Model = if ($env:PHAROS_LLM_MODEL) { $env:PHAROS_LLM_MODEL } else { 'qwen2.5:0.5b' }
$PinnedId = @{ 'qwen2.5:0.5b' = 'a8b0c5157701'; 'qwen2.5:1.5b' = '65ec06548149'; 'qwen2.5:3b' = '357c53fb659c' }
$OllamaImage = 'ollama/ollama:0.13.5'
$Project = if ($env:COMPOSE_PROJECT_NAME) { $env:COMPOSE_PROJECT_NAME } else { 'pharos' }
$HttpPort = if ($env:PHAROS_HTTP_PORT) { $env:PHAROS_HTTP_PORT } else { '8000' }
$McpPort = if ($env:PHAROS_MCP_PORT) { $env:PHAROS_MCP_PORT } else { '8808' }
$WaitSeconds = if ($env:PHAROS_DEPLOY_WAIT_SECONDS) { [int]$env:PHAROS_DEPLOY_WAIT_SECONDS } else { 180 }
$env:PHAROS_LLM_MODEL = $Model; $env:PHAROS_HTTP_PORT = $HttpPort
$env:PHAROS_MCP_PORT = $McpPort; $env:COMPOSE_PROJECT_NAME = $Project

if ($Down) {
    docker compose -f compose.yaml -f compose.model.yaml -f compose.private.yaml -f compose.private.model.yaml down --remove-orphans
    exit $LASTEXITCODE
}
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw 'docker is required' }
docker compose version *> $null
if ($LASTEXITCODE -ne 0) { throw 'docker compose v2 is required' }
if (-not (Test-Path 'ui/dist/index.html')) { throw "ui/dist is missing; run 'make ui' once (needs Node) or use a release checkout" }

$files = @('-f', 'compose.yaml', '-f', 'compose.private.yaml')
$modelVolume = "${Project}_pharos-models"

function Install-Model {
    # Windows PowerShell can surface ordinary Docker stderr (including pull progress)
    # as a NativeCommandError. Check exit codes explicitly throughout this function.
    $ErrorActionPreference = 'Continue'
    $name, $tag = $Model.Split(':')
    $manifest = "/root/.ollama/models/manifests/registry.ollama.ai/library/$name/$tag"
    $want = $PinnedId[$Model]
    $cached = docker run --rm --network none --entrypoint sha256sum -v "${modelVolume}:/root/.ollama:ro" `
        $OllamaImage $manifest 2>$null
    if ($LASTEXITCODE -eq 0) {
        if ($want -and "$cached" -notlike "$want*") {
            Write-Warning "Cached model $Model does not match pinned ID $want."
            return $false
        }
        Write-Host "model $Model already present in volume $modelVolume"
        return $true
    }
    Write-Host "pulling $Model once into $modelVolume (the only step that needs internet)"
    $tmp = "$Project-model-provision"
    docker rm -f $tmp *> $null
    docker run -d --name $tmp -v "${modelVolume}:/root/.ollama" $OllamaImage | Out-Null
    if ($LASTEXITCODE -ne 0) { return $false }
    try {
        foreach ($i in 1..30) { docker exec $tmp ollama list *> $null; if ($LASTEXITCODE -eq 0) { break }; Start-Sleep 1 }
        docker exec $tmp ollama pull $Model | Out-Host
        if ($LASTEXITCODE -ne 0) { return $false }
        $id = (docker exec $tmp ollama list | Select-String -SimpleMatch $Model | ForEach-Object { ($_ -split '\s+')[1] } | Select-Object -First 1)
        if ($want -and $id -ne $want) {
            Write-Warning "model $Model resolved to image ID $id, expected pinned $want; refusing to use it"
            return $false
        }
        Write-Host "model $Model verified (ID $id)"; return $true
    } finally { docker rm -f $tmp *> $null }
}

$withModel = $false
if (-not $RulesOnly) {
    try { $withModel = [bool](Install-Model) } catch { $withModel = $false }
    if ($withModel) { $files += @('-f', 'compose.model.yaml', '-f', 'compose.private.model.yaml') }
    else { Write-Warning 'local model unavailable; starting the deterministic rules-only stack (0 model calls).' }
}

docker compose @files up -d --build --remove-orphans
if ($LASTEXITCODE -ne 0) { throw 'docker compose up failed' }
# Reload the gateway configuration even if Compose keeps the existing container
# when the content of its inline config changes.
docker compose @files up -d --no-deps --force-recreate gateway
if ($LASTEXITCODE -ne 0) { throw 'docker compose gateway reload failed' }

function Wait-For([string]$Name, [scriptblock]$Probe) {
    $end = (Get-Date).AddSeconds($WaitSeconds)
    while ($true) {
        try { & $Probe | Out-Null; Write-Host "healthy: $Name"; return } catch {}
        if ((Get-Date) -gt $end) { docker compose @files logs --tail 40; throw "timed out waiting for $Name" }
        Start-Sleep 2
    }
}
$init = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"deploy-check","version":"1"}}}'
Wait-For 'workbench API' { Invoke-RestMethod -Uri "http://127.0.0.1:$HttpPort/api/health" -TimeoutSec 5 }
Wait-For 'MCP Streamable HTTP' {
    Invoke-WebRequest -Uri "http://127.0.0.1:$McpPort/mcp" -Method Post -TimeoutSec 5 -UseBasicParsing `
        -ContentType 'application/json' -Headers @{ Accept = 'application/json, text/event-stream' } -Body $init
}
if ($withModel) {
    Wait-For 'private Ollama model' {
        $ErrorActionPreference = 'Continue'
        $models = docker compose @files exec -T ollama ollama list 2>$null
        if ($LASTEXITCODE -ne 0 -or -not ($models | Select-String -SimpleMatch $Model)) {
            throw 'Ollama has not loaded the selected model manifest.'
        }
    }
}

$mode = if ($withModel) { "local model $Model via Ollama on the internal network" } else { 'rules-only (0 model calls)' }
Write-Host @"

Pharos private stack is up ($mode).
  Workbench : http://127.0.0.1:$HttpPort
  MCP (loopback, unauthenticated): http://127.0.0.1:$McpPort/mcp
  Health    : http://127.0.0.1:$HttpPort/api/health
App, MCP and model containers have no route to the internet (network ${Project}_private is internal).
Prove it from this checkout:  uv run --locked python scripts/verify_offline.py
Stop:                         .\scripts\deploy_private.ps1 -Down
"@
