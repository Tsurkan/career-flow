$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

& (Join-Path $PSScriptRoot "start_postgres.ps1")
if (-not $env:JOBHUNT_DATABASE_URL) {
    $env:JOBHUNT_DATABASE_URL = "postgresql+psycopg://careerflow:careerflow_dev_password@127.0.0.1:5433/careerflow"
}
if (-not $env:JOBHUNT_DEBUG) {
    $env:JOBHUNT_DEBUG = "1"
}

Push-Location $root
try {
    python -m app.main
}
finally {
    Pop-Location
}
