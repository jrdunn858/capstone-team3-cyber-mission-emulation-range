Write-Host "=== Building Linux image ==="

docker build -t ocmer-linux-target:latest ./docker/linux

if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: Docker image build failed."
    exit 1
}

# The linux-ssh target type (1.8.5) is built on the Linux image above, with an OpenSSH server added.
# The range lifecycle also builds a target type's image when it's missing, but building it here
# means a run doesn't wait for it.
Write-Host ""
Write-Host "=== Building Linux with an SSH server image ==="

docker build --build-arg BASE_IMAGE=ocmer-linux-target:latest -t ocmer-linux-ssh-target:latest ./docker/linux-ssh

if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: Docker image build failed."
    exit 1
}

Write-Host ""
Write-Host "=== Image build complete ==="
Write-Host "Images: ocmer-linux-target:latest (linux-basic), ocmer-linux-ssh-target:latest (linux-ssh)"
