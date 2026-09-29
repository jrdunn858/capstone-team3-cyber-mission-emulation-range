Write-Host "=== Building Linux image ==="

docker build -t ocmer-linux-target:latest ./docker/linux

if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: Docker image build failed."
    exit 1
}

Write-Host ""
Write-Host "=== Starting target container ==="

docker compose up -d

if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: Docker Compose failed."
    exit 1
}

Write-Host ""
Write-Host "=== Target container status ==="

docker compose ps

Write-Host ""
Write-Host "=== Done ==="