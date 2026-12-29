$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
Write-Host 'SACI ACCSESOIRE - Starting local server...' -ForegroundColor Cyan
Write-Host 'Project data stays in this folder: data\' -ForegroundColor DarkGray
if (Get-Command py -ErrorAction SilentlyContinue) {
    py -3 .\server.py
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    python .\server.py
} else {
    throw 'Python 3 was not found. Install Python 3 or run this project with your existing Python executable.'
}
