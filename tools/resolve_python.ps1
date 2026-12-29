[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot

function Test-UsablePython([string] $candidate) {
    if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) { return $false }
    & $candidate -c "import sys; print(sys.executable)" *> $null
    return $LASTEXITCODE -eq 0
}

foreach ($relative in @(
    ".venv\Scripts\python.exe",
    ".venv-managed\Scripts\python.exe",
    ".venv-repair\Scripts\python.exe",
    ".venv-clean\Scripts\python.exe"
)) {
    $candidate = Join-Path $repoRoot $relative
    if (Test-UsablePython $candidate) {
        Write-Output ([IO.Path]::GetFullPath($candidate))
        exit 0
    }
}

Write-Error "No usable repo-local Python found. Repair or create .venv; do not use the stale .venv-fin00 environment."
exit 1
