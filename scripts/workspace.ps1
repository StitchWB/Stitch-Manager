#Requires -Version 7.0
param(
    [string]$Config = (Join-Path $PSScriptRoot '../stitch-workspace.local.json'),
    [string]$Profile = 'local',
    [ValidateSet('Start', 'Check', 'Setup', 'Restart', 'Stop')][string]$Action = 'Start',
    [string]$Plugin,
    [switch]$NoDesktop
)

$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/workspace-config.ps1"
$plan = Get-WorkspacePlan $Config $Profile
Show-WorkspacePlan $plan
$pluginIds = @($plan.Plugins | ForEach-Object { $_.Id })
$stopFile = Join-Path $plan.State 'stop.request'
if ($Action -eq 'Stop') {
    if (-not (Test-Path -LiteralPath $plan.State)) { throw 'This workspace has not been started' }
    [IO.File]::WriteAllText($stopFile, '')
    exit 0
}
if ($Action -eq 'Check') {
    Assert-WorkspacePortsFree $plan
    if (-not (Test-Path -LiteralPath $plan.Python)) { throw "Python environment missing. Run -Action Setup: $($plan.Python)" }
    if (-not (Test-Path -LiteralPath (Join-Path $plan.AppRoot 'node_modules/vite/bin/vite.js'))) { throw 'Run npm install in AppRoot first' }
    Invoke-CommandContractGate -Plan $plan
    exit 0
}
if ($Action -eq 'Restart') {
    if ($Plugin -notin $pluginIds) { throw 'Select a plugin id declared in this profile with -Plugin' }
    Invoke-RestMethod -Uri "http://127.0.0.1:$($plan.ApiPort)/api/restart_service_plugin" `
        -Method Post -ContentType 'application/json' -Body (@{ plugin_id = $Plugin } | ConvertTo-Json) -TimeoutSec 30
    exit 0
}

New-Item -ItemType Directory -Path $plan.State -Force | Out-Null
# Re-run semantics: a held instance lock means a live workspace. Ask it to stop
# and wait for the lock release instead of failing — plain `dev.ps1` restarts.
$lockPath = Join-Path $plan.State 'instance.lock'
$lock = $null
try {
    $lock = [IO.File]::Open($lockPath, 'OpenOrCreate', 'ReadWrite', 'None')
} catch [IO.IOException] {
    Write-Host "Workspace '$Profile' is already running - stopping it for a restart..." -ForegroundColor Yellow
    [IO.File]::WriteAllText($stopFile, '')
    $deadline = (Get-Date).AddSeconds(60)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Milliseconds 500
        try {
            $lock = [IO.File]::Open($lockPath, 'OpenOrCreate', 'ReadWrite', 'None')
            break
        } catch [IO.IOException] {
            # previous instance still shutting down
        }
    }
    if (-not $lock) {
        [Console]::Error.WriteLine("Workspace '$Profile' did not stop within 60s. Investigate or stop it manually: dev.ps1 -Action Stop -Profile $Profile")
        exit 1
    }
    Write-Host "Previous instance stopped, starting fresh." -ForegroundColor Yellow
}
$previous = @{}
try {
    Assert-WorkspacePortsFree $plan
    if ($Action -eq 'Setup') {
        # One Python environment per backendRoot: <backendRoot>/.venv, shared
        # with ci-local, git hooks and start scripts.  Dependencies come from
        # the pinned requirements-dev.txt; the backend package itself is then
        # registered editable so `import stitch_backend` resolves everywhere.
        $venv = Join-Path $plan.BackendRoot '.venv'
        $requirements = Join-Path $plan.BackendRoot 'python/requirements-dev.txt'
        $uv = Get-Command uv -ErrorAction SilentlyContinue
        if (Test-Path -LiteralPath $plan.Python) {
            Write-Host "Python environment already present: $($plan.Python)"
        } elseif ($uv) {
            & uv venv $venv --python 3.12 --allow-existing
            if ($LASTEXITCODE -ne 0) { throw 'uv venv failed' }
        } else {
            $bootstrapPython = Get-Command python -ErrorAction SilentlyContinue
            if (-not $bootstrapPython) { throw 'Neither uv nor python found on PATH; install uv (https://docs.astral.sh/uv/) or Python 3.11+' }
            Write-Host 'uv not found - falling back to python -m venv (slower). Install uv for the canonical setup.' -ForegroundColor Yellow
            & python -m venv $venv
            if ($LASTEXITCODE -ne 0) { throw 'python -m venv failed' }
        }
        if (-not (Test-Path -LiteralPath $plan.Python)) { throw "Python environment missing after venv creation: $($plan.Python)" }
        if ($uv) {
            & uv pip install --python $plan.Python -r $requirements
        } else {
            & $plan.Python -m pip install -r $requirements
        }
        if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed' }
        $packageDir = Join-Path $plan.BackendRoot 'python'
        if ($uv) {
            & uv pip install --python $plan.Python -e $packageDir --no-deps
        } else {
            & $plan.Python -m pip install -e $packageDir --no-deps
        }
        if ($LASTEXITCODE -ne 0) { throw 'Editable backend registration failed' }
        exit 0
    }
    if (-not (Test-Path -LiteralPath $plan.Python)) { throw 'Python environment missing; run -Action Setup' }
    Invoke-CommandContractGate -Plan $plan
    Remove-Item -LiteralPath $stopFile -ErrorAction SilentlyContinue
    $environment = @{
        STITCH_PLUGINS_DIR = $plan.PluginHome
        LOCALAPPDATA = Join-Path $plan.State 'appdata/local'
        APPDATA = Join-Path $plan.State 'appdata/roaming'
        XDG_DATA_HOME = Join-Path $plan.State 'appdata/data'
        XDG_CACHE_HOME = Join-Path $plan.State 'appdata/cache'
        STITCH_DEV_API_PORT = "$($plan.ApiPort)"
        STITCH_DEV_WEB_PORT = "$($plan.WebPort)"
        STITCH_CORS_ORIGINS = "http://127.0.0.1:$($plan.WebPort),http://localhost:$($plan.WebPort)"
        PYTHONUTF8 = '1'; PYTHONIOENCODING = 'utf-8'; GIT_MASTER = '1'
    }
    foreach ($name in $environment.Keys) {
        $previous[$name] = [Environment]::GetEnvironmentVariable($name)
        [Environment]::SetEnvironmentVariable($name, $environment[$name])
    }
    $localPlugins = Join-Path $plan.PluginHome 'plugins-local'
    New-Item -ItemType Directory -Path $localPlugins -Force | Out-Null
    foreach ($entry in Get-ChildItem -LiteralPath $localPlugins -Directory) {
        if ($entry.Name -notin $pluginIds) { Remove-Item -LiteralPath $entry.FullName -Recurse -Force }
    }
    Push-Location (Join-Path $plan.BackendRoot 'python')
    try {
        foreach ($entry in $plan.Plugins) {
            & $plan.Python -m stitch_plugin_tools dev-install $entry.Root --link
            if ($LASTEXITCODE -ne 0) { throw "dev-install failed: $($entry.Id)" }
        }
    } finally { Pop-Location }
    & "$PSScriptRoot/workspace-runtime.ps1" -BackendRoot $plan.BackendRoot -WebRoot $plan.AppRoot `
        -PythonPath $plan.Python -LogRoot $plan.Logs -DbPath $plan.Database `
        -ApiPort $plan.ApiPort -WebPort $plan.WebPort -NoDesktop:$NoDesktop -WorkspaceMode -StopFile $stopFile
    exit $LASTEXITCODE
} finally {
    foreach ($name in $previous.Keys) { [Environment]::SetEnvironmentVariable($name, $previous[$name]) }
    $lock.Dispose()
}
