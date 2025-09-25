param(
  [Parameter(Mandatory = $true, Position = 0, HelpMessage = "Folder where .txt/.csv files will be created")]
  [string]$OutDir1,
  [Parameter(Position = 1, HelpMessage = "Optional 2nd folder")]
  [string]$OutDir2,
  [Parameter(Position = 2, HelpMessage = "Optional 3rd folder")]
  [string]$OutDir3,
  [Parameter(Mandatory = $true, Position = 3, HelpMessage = "Delay between files in seconds")]
  [int]$IntervalSec
)

if ([string]::IsNullOrWhiteSpace($OutDir1)) { Write-Error "At least one output folder is required."; exit 1 }
if ($IntervalSec -lt 1) { Write-Error "IntervalSec must be >= 1 second."; exit 1 }
$targets = @()
foreach ($p in @($OutDir1, $OutDir2, $OutDir3)) {
  if (-not [string]::IsNullOrWhiteSpace($p)) { $targets += $p }
}
if ($targets.Count -eq 0) { Write-Error "No valid output folders."; exit 1 }
# Ensure target directories exist
foreach ($t in $targets) { New-Item -ItemType Directory -Path $t -Force | Out-Null }

$i = 0
Write-Host ("Generating .txt/.csv logs every {0}s into: {1}. Press Ctrl+C to stop." -f $IntervalSec, ($targets -join ", "))
while ($true) {
  $ts = Get-Date -Format "yyyyMMdd_HHmmss"
  foreach ($OutDir in $targets) {
    $nameTxt = Join-Path $OutDir ("log_" + $ts + "_" + $i + ".txt")
    $nameCsv = Join-Path $OutDir ("log_" + $ts + "_" + $i + ".csv")
    "[INFO] Hello world $i`nERRORS count: $i`n[WARNING] Sample" | Out-File -FilePath $nameTxt -Encoding utf8
    "col1,col2,status`nval$($i),$ts,success" | Out-File -FilePath $nameCsv -Encoding utf8
  }
  $i++
  Start-Sleep -Seconds $IntervalSec
}
