param(
    [int]$TimeoutSec = 90
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

Push-Location $root
try {
    docker compose up -d postgres | Out-Host

    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        $status = docker inspect --format "{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}" careerflow-postgres 2>$null
        if ($LASTEXITCODE -eq 0 -and ($status -eq "healthy" -or $status -eq "running")) {
            Write-Host "PostgreSQL is $status."
            try {
                $exists = docker exec careerflow-postgres psql -U careerflow -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='careerflow_test'" 2>$null
                if ($LASTEXITCODE -eq 0 -and ($exists -notmatch "1")) {
                    docker exec careerflow-postgres psql -U careerflow -d postgres -c "CREATE DATABASE careerflow_test" | Out-Host
                    Write-Host "Created database careerflow_test."
                }
            }
            catch {
                Write-Host "Skipped test DB bootstrap (careerflow_test)."
            }
            exit 0
        }
        Start-Sleep -Seconds 2
    }

    throw "PostgreSQL container did not become healthy within ${TimeoutSec}s."
}
finally {
    Pop-Location
}
