# Builds the bot's image and publishes it to your GitHub container registry
Set-Location $PSScriptRoot
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    $env:Path += ";$env:ProgramFiles\Docker\Docker\resources\bin"
}
while (-not ($user = "$(Read-Host 'Your GitHub username')".Trim().ToLower())) { }
$env:BOT_IMAGE = "ghcr.io/$user/trek-trivia-bot:latest"
Write-Host 'Paste a GitHub classic token with write:packages if asked for a password (nothing shows as you paste).'
docker login ghcr.io -u $user
if ($LASTEXITCODE -ne 0) { Write-Host 'Sign-in failed.' -ForegroundColor Yellow; exit 1 }
docker compose build bot
if ($LASTEXITCODE -ne 0) { Write-Host 'The build failed.' -ForegroundColor Yellow; exit 1 }
docker compose push bot
if ($LASTEXITCODE -ne 0) { Write-Host 'Publishing failed.' -ForegroundColor Yellow; exit 1 }
Write-Host "Published. Check that it says Private at https://github.com/$user`?tab=packages" -ForegroundColor Green
