param(
    [string]$DatabaseName = "careerflow_demo"
)

$ErrorActionPreference = "Stop"
if (($DatabaseName -notlike "*demo*") -and ($DatabaseName -notlike "*careerflow*")) {
    throw "Refusing to reset non-demo database '$DatabaseName'. Use a name containing 'demo' or 'careerflow'."
}

$Python = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    $Python = "python"
}

.\scripts\start_postgres.ps1
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$exists = docker exec careerflow-postgres psql -U careerflow -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='$DatabaseName'" 2>$null
if ($exists) {
    docker exec careerflow-postgres psql -U careerflow -d postgres -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='$DatabaseName';" | Out-Host
    docker exec careerflow-postgres psql -U careerflow -d postgres -c "DROP DATABASE $DatabaseName" | Out-Host
    Write-Host "Dropped existing demo database $DatabaseName."
}
docker exec careerflow-postgres psql -U careerflow -d postgres -c "CREATE DATABASE $DatabaseName" | Out-Host
Write-Host "Created database $DatabaseName."

$env:JOBHUNT_DATABASE_URL = "postgresql+psycopg://careerflow:careerflow_dev_password@127.0.0.1:5433/$DatabaseName"
$env:JOBHUNT_DB_INIT_STRATEGY = "create_all"
& $Python -c "from app.db import init_db; init_db()"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Remove-Item Env:JOBHUNT_DB_INIT_STRATEGY -ErrorAction SilentlyContinue
& $Python scripts\seed_demo_data.py --reset
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "CareerFlow demo database is ready: $DatabaseName"
Write-Host "Run with:"
Write-Host "`$env:JOBHUNT_DATABASE_URL='postgresql+psycopg://careerflow:careerflow_dev_password@127.0.0.1:5433/$DatabaseName'; `$env:JOBHUNT_DB_INIT_STRATEGY='create_all'; python -m app.main"
