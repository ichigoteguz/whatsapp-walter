# Start the standard windowless Docker install with the host's timezone.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$previous = $env:WA_HOST_TIMEZONE
try {
    if (!$previous) {
        [string]$zone = ''
        if (![TimeZoneInfo]::TryConvertWindowsIdToIanaId((Get-TimeZone).Id,[ref]$zone)) {
            throw 'Could not detect the Windows timezone. Set WA_HOST_TIMEZONE to an IANA timezone.'
        }
        $env:WA_HOST_TIMEZONE = $zone
    }
    Push-Location $root
    try {
        docker compose -f compose.yaml -f compose.internal-chrome.yaml up -d --build bridge
        if ($LASTEXITCODE -ne 0) { throw 'Walter did not start.' }
    } finally { Pop-Location }
} finally { $env:WA_HOST_TIMEZONE = $previous }
