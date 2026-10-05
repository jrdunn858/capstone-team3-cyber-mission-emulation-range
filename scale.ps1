Write-Host "=== Linux Target Container Manager ==="
Write-Host ""

$count = Read-Host "Enter the number of Linux target containers you want running"

# Validate input
if (-not ($count -as [int]) -or [int]$count -lt 0) {
    Write-Host "ERROR: Please enter a valid number (0 or greater)."
    exit 1
}

$count = [int]$count

Write-Host ""
Write-Host "Setting Linux target containers to $count..."

docker compose up -d --scale linux-target=$count

if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: Failed to scale Linux target containers."
    exit 1
}

Write-Host ""
Write-Host "=== Current Target Containers ==="

docker compose ps

Write-Host ""
Write-Host "=== Done ==="