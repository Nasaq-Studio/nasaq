param([switch]$Test, [switch]$LocalModel, [switch]$Subscriptions, [switch]$AtSignIn, [switch]$NotAtSignIn)

function Invoke-ProjectPython {
    if (Get-Command uv -ErrorAction SilentlyContinue) {
        uv run --no-project --python 3.12 python @args
    } else {
        python @args
    }
}

$ErrorActionPreference = "Stop"

# The subscription service stops with the computer. This starts it when you sign in to Windows.
if ($AtSignIn -or $NotAtSignIn) {
    $startup = [Environment]::GetFolderPath("Startup")
    if (-not $startup) { throw "Windows has no Startup folder for this account." }
    $shortcut = Join-Path $startup "Nasaq subscriptions.lnk"
}
if ($NotAtSignIn) {
    if (Test-Path $shortcut) { Remove-Item $shortcut }
    Write-Host "The subscription service will not start with Windows."
    return
}
if ($AtSignIn) {
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcut)
    $link.TargetPath = (Get-Command powershell.exe).Source
    # The whole path, because Windows starts it without what this window has loaded.
    $uv = Get-Command uv -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    $command = if ($uv) { "& '$($uv.Source)' run --no-project --python 3.12 python" }
    else { "& '$((Get-Command python -CommandType Application | Select-Object -First 1).Source)'" }
    $link.Arguments = "-NoProfile -WindowStyle Hidden -Command `"$command ops/bridge.py start`""
    $link.WorkingDirectory = $PSScriptRoot
    $link.WindowStyle = 7
    $link.Save()
    Write-Host "The subscription service will start when you sign in to Windows. Undo: .\start.ps1 -NotAtSignIn"
    return
}
Push-Location $PSScriptRoot
try {
    Invoke-ProjectPython ops/setup_secrets.py
    if ($LASTEXITCODE -ne 0) { throw "Credential setup failed." }
    if (-not $Test) {
        $modelOptions = @(if ($LocalModel) { "--local-model" })
        Invoke-ProjectPython ops/models.py @modelOptions
        if ($LASTEXITCODE -ne 0) { throw "Model setup failed." }
    }

    docker compose config -q
    if ($LASTEXITCODE -ne 0) { throw "Invalid Compose configuration." }
    docker compose build web browser runner
    if ($LASTEXITCODE -ne 0) { throw "Application build failed." }

    if ($Test) {
        Invoke-ProjectPython -m unittest discover -s ops
        if ($LASTEXITCODE -ne 0) { throw "Bridge tests failed." }
        try {
            docker compose --profile test run --rm tests
            if ($LASTEXITCODE -ne 0) { throw "Tests failed." }
        } finally {
            docker compose --profile test stop test-db
        }
    } else {
        $services = @("auth", "web", "worker", "browser", "runner", "backup") + @(if ($LocalModel) { "brain" })
        docker compose up -d --no-build --wait @services
        if ($LASTEXITCODE -ne 0) { throw "Startup failed. Inspect docker compose logs." }
        if ($Subscriptions) {
            Invoke-ProjectPython ops/bridge.py start
            if ($LASTEXITCODE -ne 0) { throw "The subscription service did not start." }
        }
        Write-Host "Nasaq: http://127.0.0.1:18080/"
        Write-Host "Sign in as: owner (first password in .local/owner_password)"
        Write-Host "Idenplane console: http://auth.localhost:18082/console/ (admin, .local/auth_admin_password)"
    }
} finally {
    Pop-Location
}
