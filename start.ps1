param([switch]$Test)

$ErrorActionPreference = "Stop"
Push-Location $PSScriptRoot
try {
    if (Get-Command uv -ErrorAction SilentlyContinue) {
        uv run --no-project --python 3.12 python ops/setup_secrets.py
    } else {
        python ops/setup_secrets.py
    }
    if ($LASTEXITCODE -ne 0) { throw "Credential setup failed." }
    if (-not $Test) {
        if (Get-Command uv -ErrorAction SilentlyContinue) {
            uv run --no-project --python 3.12 python ops/models.py
        } else {
            python ops/models.py
        }
        if ($LASTEXITCODE -ne 0) { throw "Model setup failed." }
    }

    docker compose config -q
    if ($LASTEXITCODE -ne 0) { throw "Invalid Compose configuration." }
    docker compose build web
    if ($LASTEXITCODE -ne 0) { throw "Application build failed." }

    if ($Test) {
        try {
            docker compose --profile test run --rm tests
            if ($LASTEXITCODE -ne 0) { throw "Tests failed." }
        } finally {
            docker compose --profile test stop test-db
        }
    } else {
        docker compose up -d --no-build --wait web worker
        if ($LASTEXITCODE -ne 0) { throw "Startup failed. Inspect docker compose logs." }
        Write-Host "Nasaq: http://127.0.0.1:18080/"
        Write-Host "Owner password file: .local/owner_password"
    }
} finally {
    Pop-Location
}
