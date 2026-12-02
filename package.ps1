# Builds bot.zip containing only the files the host needs.
# Your .env (token) and accountability.db (stats) are deliberately left out,
# so uploading a new zip never overwrites them on the server.
#
# Usage (PowerShell, in this folder):   .\package.ps1
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$files = 'bot.py', 'database.py', 'streaks.py', 'requirements.txt'
Compress-Archive -Path $files -DestinationPath bot.zip -Force
Write-Host "Created $PSScriptRoot\bot.zip"
