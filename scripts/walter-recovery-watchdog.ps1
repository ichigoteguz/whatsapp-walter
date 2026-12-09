[CmdletBinding()]
param(
    [string]$Container = 'whatsapp-agent-bridge-bridge-1',
    [string]$WorkerTask = 'Walter-OnDemand-Worker',
    [string]$Docker = 'C:\Program Files\Docker\Docker\resources\bin\docker.exe',
    [string]$StateFile = (Join-Path $env:LOCALAPPDATA 'Walter\recovery-watchdog.json'),
    [switch]$RespectStoppedBridge,
    [switch]$LibraryOnly
)
$ErrorActionPreference = 'Stop'

function Select-RecoveryAction($ContainerState, $Health, $HealthReason, $WorkerState, $Failures, $Cooldown, $Idle) {
    if ($ContainerState -in @('exited','created')) { return 'start_bridge' }
    if ($ContainerState -ne 'running') { return 'wait_engine' }
    if ($HealthReason -eq 'approval_verifier_unconfigured') { return 'needs_approval_key' }
    if ($Health -eq 'unhealthy' -and $Failures -ge 3 -and !$Cooldown -and $Idle) { return 'restart_idle_bridge' }
    if ($Health -ne 'healthy') { return 'wait_bridge' }
    if ($WorkerState -eq 'Ready') { return 'start_worker' }
    if ($WorkerState -ne 'Running') { return 'needs_worker' }
    return 'healthy'
}

if ($LibraryOnly) { return }

$action = 'failed'
$detail = 'check_failed'
$failures = 0
$last = 0L
$now = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
try {
    if (Test-Path -LiteralPath $StateFile) {
        try {
            $prior = Get-Content -Raw -LiteralPath $StateFile | ConvertFrom-Json
            $failures = [Math]::Clamp([int]$prior.unhealthy_checks,0,3)
            $last = [long]$prior.last_restart
        } catch {}
    }
    $oldPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $status = & $Docker inspect --format '{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' $Container 2>$null
    $dockerCode = $LASTEXITCODE
    $ErrorActionPreference = $oldPreference
    if ($dockerCode -ne 0 -or $status -notmatch '^[a-z]+\|[a-z]+$') {
        $detail = 'engine_or_container_unavailable'
        return
    }
    $life,$health = $status.Split('|')
    $worker = (Get-ScheduledTask -TaskName $WorkerTask -ErrorAction SilentlyContinue).State
    $reason = ''
    if ($health -ne 'healthy' -and $life -eq 'running') {
        try {
            $h = Invoke-WebRequest -Uri 'http://127.0.0.1:8790/health' -TimeoutSec 2 -SkipHttpErrorCheck
            if ($h.StatusCode -eq 503 -and ($h.Content | ConvertFrom-Json).reason -eq 'approval_verifier_unconfigured') {
                $reason = 'approval_verifier_unconfigured'
            }
        } catch {}
    }
    $failures = if ($health -eq 'unhealthy') { [Math]::Min($failures + 1,3) } else { 0 }
    $cooldown = $last -gt ($now - 600)
    $idle = $false
    if ($health -eq 'unhealthy' -and $reason -eq '' -and $failures -ge 3 -and !$cooldown) {
        # Only after verifying that the bridge has no write awaiting dispatch and
        # no worker read in progress. Never touch the browser profile or the outbox.
        $probe = @'
import json, pathlib, sqlite3
p = pathlib.Path('/dev/shm/walter-daily/status.json')
worker = json.loads(p.read_text()) if p.is_file() else {}
with sqlite3.connect('file:/data/bridge.db?mode=ro',uri=True,timeout=2) as db:
    busy = db.execute("SELECT EXISTS(SELECT 1 FROM sends WHERE state IN ('queued','dispatching'))").fetchone()[0]
print('idle' if not busy and worker.get('state') != 'working' else 'busy')
'@
        try {
            $probeResult = $probe | & $Docker exec -i $Container python -
            $idle = $LASTEXITCODE -eq 0 -and $probeResult -ceq 'idle'
        } catch {}
    }
    $action = Select-RecoveryAction $life $health $reason ([string]$worker) $failures $cooldown $idle
    if ($action -eq 'start_bridge' -and $RespectStoppedBridge) {
        $detail = 'bridge_left_stopped'
        return
    }
    $detail = $action
    switch ($action) {
        'start_bridge' {
            & $Docker start $Container | Out-Null
            if ($LASTEXITCODE -ne 0) { throw 'bridge_start_failed' }
        }
        'restart_idle_bridge' {
            $last = $now
            & $Docker restart --time 20 $Container | Out-Null
            if ($LASTEXITCODE -ne 0) { throw 'bridge_restart_failed' }
        }
        'start_worker' { Start-ScheduledTask -TaskName $WorkerTask }
    }
} catch {
    $detail = if ($action -in @('start_bridge','restart_idle_bridge','start_worker')) { $action + '_failed' } else { 'check_failed' }
} finally {
    $row = @{utc=[DateTimeOffset]::UtcNow.ToString('o'); state=$detail; unhealthy_checks=$failures; last_restart=$last}
    $tmp = $StateFile + '.tmp'
    [IO.File]::WriteAllText($tmp,($row | ConvertTo-Json -Compress))
    [IO.File]::Move($tmp,$StateFile,$true)
}
