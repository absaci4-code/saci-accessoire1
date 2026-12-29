$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
Write-Host 'Create the first SACI ACCSESOIRE administrator.' -ForegroundColor Cyan
if (Get-Command py -ErrorAction SilentlyContinue) {
    py -3 .\setup_admin.py
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    python .\setup_admin.py
} else {
    throw 'Python 3 was not found.'
}
