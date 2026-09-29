$containers = docker compose ps -q

if (-not $containers) {
    Write-Host "No running containers found."
    exit 0
}

Write-Host "=== Stopping target environment ==="

docker compose down

if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: Failed to stop Docker Compose."
    exit 1
}

Write-Host ""
Write-Host "=== Remaining running containers ==="

$containers = docker compose ps -q
if ($containers) {
    Write-Host "Some containers are still running:"
    docker compose ps
}

Write-Host ""
Write-Host "Target environment stopped."