Write-Host "=== Building Linux image ==="

docker build -t ocmer-linux-target:latest ./docker/linux

if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: Docker image build failed."
    exit 1
}

Write-Host ""
Write-Host "=== Image build complete ==="
Write-Host "Image: ocmer-linux-target:24.04"