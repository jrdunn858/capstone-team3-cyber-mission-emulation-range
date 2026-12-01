<#
.SYNOPSIS
Starts OCMER in Docker: PostgreSQL, the backend API with access to this computer's Docker, and the
operator dashboard, as compose.app.yaml describes them (tasks 5.4.4 and 5.6.5).

.DESCRIPTION
  1. checks that Docker is running,
  2. builds the target image if it's missing, as build.ps1 does (the range lifecycle can't build it
     itself yet),
  3. removes ocmer-backend and ocmer-postgres containers that an older run-backend.ps1 started
     outside Docker Compose. The database stays in the ocmer-pgdata volume and carries over.
  4. builds what changed and starts the stack (docker compose -f compose.app.yaml up --build),
     waiting until each part answers,
  5. prints what the backend found as it started, and where everything is.
Works from any folder; paths are taken from where this script lives.

.EXAMPLE
./run-backend.ps1
Builds and starts it all: the dashboard at http://localhost:8080, the API at http://127.0.0.1:8000.

.EXAMPLE
./run-backend.ps1 -Foreground
The same, with the logs in this terminal; Ctrl+C stops it.
#>
param(
    # Port on this computer for the API. It's published on 127.0.0.1 only.
    [int]$Port = 8000,
    # Port on this computer for the dashboard, also on 127.0.0.1 only.
    [int]$DashboardPort = 8080,
    # Keep the logs in this terminal; Ctrl+C stops the stack.
    [switch]$Foreground,
    # Skip rebuilding the images.
    [switch]$NoBuild
)

$RepoRoot = $PSScriptRoot
$ComposeFile = Join-Path $RepoRoot "compose.app.yaml"
$TargetImage = "ocmer-linux-target:latest"
$Compose = @("compose", "-f", $ComposeFile)

# compose.app.yaml reads the ports from these.
$env:OCMER_API_PORT = $Port
$env:OCMER_DASHBOARD_PORT = $DashboardPort

# 1. Docker has to be running for any of this.
docker info --format "{{.ServerVersion}}" *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: Docker isn't running. Start Docker Desktop, then run this script again."
    exit 1
}

# 2. The range lifecycle needs the target image, and can't build it itself yet.
docker image inspect $TargetImage *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "=== Building the target image ($TargetImage) ==="
    docker build -t $TargetImage (Join-Path $RepoRoot "docker/linux")
    if ($LASTEXITCODE -ne 0) {
        Write-Host "ERROR: The target image failed to build."
        exit 1
    }
}

# 3. Containers with these names that Docker Compose didn't start come from an older
#    run-backend.ps1. Compose can't take them over, so they're removed; the database is in the
#    ocmer-pgdata volume, which Compose uses as it is.
foreach ($name in "ocmer-backend", "ocmer-postgres") {
    $exists = docker ps -a --filter "name=^/$name$" --format "{{.Names}}"
    $fromCompose = docker ps -a --filter "name=^/$name$" --filter "label=com.docker.compose.project" --format "{{.Names}}"
    if ($exists -and -not $fromCompose) {
        Write-Host "Removing the $name container an older run-backend.ps1 started (the database stays in the ocmer-pgdata volume)."
        docker rm -f $name *> $null
    }
}

# 4. Build what changed and start the stack.
$upArgs = $Compose + @("up")
if (-not $NoBuild) {
    $upArgs += "--build"
}
if ($Foreground) {
    Write-Host "=== Starting OCMER; Ctrl+C stops it ==="
    docker @upArgs
    exit $LASTEXITCODE
}

Write-Host "=== Starting OCMER ==="
# --wait returns once every part answers its health check, and fails if one doesn't.
docker @($upArgs + @("--detach", "--wait"))
if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: OCMER didn't start. The backend's logs:"
    docker @($Compose + @("logs", "--tail", "40", "backend"))
    exit 1
}

# 5. What the startup found: the Docker socket (docker-entrypoint), the database (migrations) and
#    any runs left behind (5.14.4).
docker logs ocmer-backend 2>&1 |
    Select-String "docker-entrypoint:|Created the database|Database migrations applied|Stopped runs" |
    ForEach-Object { Write-Host $_.Line }
Write-Host ""
Write-Host "Dashboard:  http://localhost:$DashboardPort"
Write-Host "API docs:   http://127.0.0.1:$Port/docs"
Write-Host "Logs:       docker compose -f compose.app.yaml logs -f backend"
Write-Host "Stop:       docker compose -f compose.app.yaml down   (the database stays in the ocmer-pgdata volume)"
