[CmdletBinding()]
param(
    [Parameter(Position = 0, ValueFromRemainingArguments = $true)]
    [string[]] $PytestArgs
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $repoRoot
$python = & "$PSScriptRoot\resolve_python.ps1"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
if (-not $PytestArgs -or $PytestArgs.Count -eq 0) { $PytestArgs = @("tests", "-q") }
# Agents do not need pytest's cache, and this workspace may contain cache
# directories owned by another session. Keep the runner warning-free and
# independent of those directories.
& $python -m pytest -p no:cacheprovider @PytestArgs
exit $LASTEXITCODE
