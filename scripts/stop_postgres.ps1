$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

Push-Location $root
try {
    docker compose stop postgres | Out-Host
}
finally {
    Pop-Location
}
