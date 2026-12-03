param(
    [string]$Config = (Join-Path $PSScriptRoot 'stitch-workspace.local.json'),
    [string]$Profile = 'local',
    [ValidateSet('Start', 'Check', 'Setup', 'Restart', 'Stop')][string]$Action = 'Start',
    [string]$Plugin,
    [switch]$NoDesktop
)

$ErrorActionPreference = 'Stop'
if ($PSVersionTable.PSVersion.Major -lt 7) {
    $pwsh = Get-Command pwsh -ErrorAction SilentlyContinue
    if (-not $pwsh) { throw "PowerShell 7+ required: install from https://github.com/PowerShell/PowerShell" }
    $forward = @('-NoProfile', '-File', $PSCommandPath, '-Config', $Config, '-Profile', $Profile, '-Action', $Action)
    if ($Plugin) { $forward += @('-Plugin', $Plugin) }
    if ($NoDesktop) { $forward += '-NoDesktop' }
    & $pwsh.Source @forward
    exit $LASTEXITCODE
}
$configPath = (Resolve-Path -LiteralPath $Config).Path
$settings = (Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json -AsHashtable).profiles[$Profile]
if (-not $settings) { throw "Unknown workspace profile: $Profile" }
$appRoot = [IO.Path]::GetFullPath((Join-Path (Split-Path $configPath) $settings.appRoot))
$launcher = Join-Path $appRoot 'scripts/workspace.ps1'
if (-not (Test-Path -LiteralPath $launcher)) { throw "Workspace launcher not found in selected app checkout: $launcher" }
& $launcher -Config $configPath -Profile $Profile -Action $Action -Plugin $Plugin -NoDesktop:$NoDesktop
exit $LASTEXITCODE
