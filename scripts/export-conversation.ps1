#requires -Version 5.1
<#
.SYNOPSIS
  Export the full conversation (runs, events, task nodes, artifacts) to
  data/exports/ as JSON + Markdown, for troubleshooting.

.EXAMPLE
  ./scripts/export-conversation.ps1                 # latest conversation
  ./scripts/export-conversation.ps1 -Run <run_id>
  ./scripts/export-conversation.ps1 -Conversation <id>
#>
param(
  [string]$Run,
  [string]$Conversation
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$py = Join-Path $root ".venv/Scripts/python.exe"
if (-not (Test-Path $py)) { $py = "python" }

$argsList = @("-m", "app.debug.export")
if ($Run) { $argsList += @("--run", $Run) }
elseif ($Conversation) { $argsList += @("--conversation", $Conversation) }

& $py @argsList
