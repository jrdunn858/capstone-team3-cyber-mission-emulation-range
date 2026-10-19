<#
.SYNOPSIS
Builds and starts the OCMER backend in Docker, with access to this computer's Docker so the
range lifecycle (1.2) can create and manage target environments (task 5.4.4).

.DESCRIPTION
Runs the "With access to the host's Docker" command from the README for you:
  1. checks that Docker is running,
  2. builds the backend image (quick when nothing changed),
  3. builds the target image if it's missing, as build.ps1 does,
  4. replaces any previous ocmer-backend container,
  5. starts the backend with the Docker socket, the repo and data mounts and the lifecycle's
     settings, published on 127.0.0.1 only,
  6. waits until the API answers and prints where it is and how to stop it.
Works from any folder; paths are taken from where this script lives.

.EXAMPLE
./run-backend.ps1
Starts the backend in the background with range access at http://127.0.0.1:8000.

.EXAMPLE
./run-backend.ps1 -ApiOnly -Port 8001
Starts the plain API-only backend (no Docker access) on port 8001.
#>
param(
    # Start without the Docker socket: the plain API-only backend.
    [switch]$ApiOnly,
    # Port on this computer for the API. It's published on 127.0.0.1 only.
    [int]$Port = 8000,
    # Keep the backend's logs in this terminal; Ctrl+C stops it.
    [switch]$Foreground,
    # Skip rebuilding the backend image.
    [switch]$NoBuild
)

$RepoRoot = $PSScriptRoot
$Container = "ocmer-backend"
$Image = "ocmer-backend"
$TargetImage = "ocmer-linux-target:latest"
$ApiUrl = "http://127.0.0.1:$Port"

# Stop with a message when the last docker command failed.
function Assert-DockerSucceeded([string]$Failure) {
    if ($LASTEXITCODE -ne 0) {
        Write-Host "ERROR: $Failure"
        exit 1
    }
}

# 1. Docker has to be running for any of this.
docker info --format "{{.ServerVersion}}" *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: Docker isn't running. Start Docker Desktop, then run this script again."
    exit 1
}

# 2. Build the backend image. Docker reuses its cached steps, so this is quick when nothing changed.
if (-not $NoBuild) {
    Write-Host "=== Building the backend image ==="
    docker build -t $Image (Join-Path $RepoRoot "backend")
    Assert-DockerSucceeded "The backend image failed to build."
}

# 3. The range lifecycle needs the target image, and can't build it itself yet.
if (-not $ApiOnly) {
    docker image inspect $TargetImage *> $null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "=== Building the target image ($TargetImage) ==="
        docker build -t $TargetImage (Join-Path $RepoRoot "docker/linux")
        Assert-DockerSucceeded "The target image failed to build."
    }
}

# 4. Replace a backend container from an earlier run, so this script can be run again.
$existing = docker ps -a --filter "name=^/$Container$" --format "{{.Names}}"
if ($existing) {
    Write-Host "Replacing the existing $Container container."
    docker rm -f $Container *> $null
}

# 5. The docker run command from the README. -p 127.0.0.1:... keeps the API on this computer.
$runArgs = @("run", "--name", $Container, "-p", "127.0.0.1:${Port}:8000")
if ($Foreground) {
    # Remove the container when it stops, like the README's command.
    $runArgs += "--rm"
} else {
    # Run in the background. The container is kept after it stops, so its logs can explain a
    # failed start; step 4 removes it next time.
    $runArgs += "--detach"
}
if (-not $ApiOnly) {
    $runArgs += @(
        # This computer's Docker. The container gives its non-root user the socket's group itself.
        "-v", "/var/run/docker.sock:/var/run/docker.sock",
        # The lifecycle's compose.yaml, config/ and docker/linux, read-only.
        "-v", "${RepoRoot}:/repo:ro",
        # The range registry and lifecycle.log, shared with the scripts in backend/scripts.
        "-v", "$(Join-Path $RepoRoot 'data'):/repo/data",
        "-e", "OCMER_COMPOSE_FILE=/repo/compose.yaml",
        "-e", "OCMER_DATA_DIR=/repo/data"
    )
}
$runArgs += @(
    # Ollama on this computer. host-gateway makes host.docker.internal work on Linux too.
    "--add-host", "host.docker.internal:host-gateway",
    "-e", "OCMER_OLLAMA_BASE_URL=http://host.docker.internal:11434",
    $Image
)

$mode = if ($ApiOnly) { "API only, no Docker access" } else { "with access to this computer's Docker" }

if ($Foreground) {
    Write-Host "=== Starting the backend ($mode) at $ApiUrl/docs; Ctrl+C stops it ==="
    docker @runArgs
    exit $LASTEXITCODE
}

Write-Host "=== Starting the backend ($mode) ==="
# On success docker prints only the new container's ID; on failure, its reason (for example,
# the port is already in use), which is worth showing.
$output = docker @runArgs 2>&1
if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: The backend container failed to start:"
    $output | ForEach-Object { Write-Host "  $_" }
    exit 1
}

# 6. Wait for the API to answer. If the container stops instead (for example, the socket can't
# be used by a non-root user), show its logs.
$ready = $false
for ($i = 0; $i -lt 30; $i++) {
    $running = docker inspect -f "{{.State.Running}}" $Container 2>$null
    if ($running -ne "true") { break }
    try {
        Invoke-WebRequest -UseBasicParsing -Uri "$ApiUrl/docs" -TimeoutSec 2 | Out-Null
        $ready = $true
        break
    } catch {
        Start-Sleep -Seconds 1
    }
}

if (-not $ready) {
    Write-Host "ERROR: The backend didn't start. Its logs:"
    docker logs $Container
    exit 1
}

# The startup script's first log line says what it found about the Docker socket.
docker logs $Container 2>&1 | Select-String "docker-entrypoint:" | ForEach-Object { Write-Host $_.Line }
Write-Host ""
Write-Host "Backend running at $ApiUrl/docs ($mode)"
Write-Host "Logs:  docker logs -f $Container"
Write-Host "Stop:  docker stop $Container"
