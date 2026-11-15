# Probe DWG font dependencies via AutoCAD COM automation.
# Run ELEVATED (acad.exe is flagged RUNASADMIN). Read-only opens; nothing is saved.
# ASCII-only script body: drawings are discovered from the filesystem so no CJK literals appear.
param(
    [string]$Filter = 'target',   # 'target' = L1 composite (2902822 bytes) | 'year' = folder matched by $YearPattern
    [string]$YearPattern = '20250429',
    [int]$MaxFiles = 1,
    [int]$TimeoutMin = 6
)
$ErrorActionPreference = 'Stop'
$root = 'D:\Codex\ChoukaiManager'
$odir = Join-Path $root 'output\fonts'
New-Item -ItemType Directory -Force -Path $odir | Out-Null
$log = Join-Path $odir 'probe.log'
function Log($m) { $s = (Get-Date).ToString('HH:mm:ss') + ' ' + $m; Add-Content -Path $log -Value $s; Write-Host $s }

$dwgs = Get-ChildItem (Join-Path $root 'CADFiles') -Recurse -Filter *.dwg
if ($Filter -eq 'target') {
    $sel = $dwgs | Where-Object { $_.Length -eq 2902822 }
} else {
    $sel = $dwgs | Where-Object { $_.FullName -match $YearPattern }
}
$sel = @($sel | Sort-Object Length -Descending | Select-Object -First $MaxFiles)
Log ("selected " + $sel.Count + " drawing(s)")

$app = New-Object -ComObject 'AutoCAD.Application.25'
$app.Visible = $false
Log "AutoCAD COM instance started (invisible)"

$idx = 0
foreach ($d in $sel) {
    $idx++
    $outName = Join-Path $odir ('dump_{0:d2}.txt' -f $idx)
    $outFwd = $outName -replace '\\', '/'
    Remove-Item $outName -ErrorAction SilentlyContinue
    [IO.File]::WriteAllText((Join-Path $odir ('map_{0:d2}.txt' -f $idx)), $d.FullName, [Text.Encoding]::UTF8)
    Log ("OPEN idx=$idx size=" + $d.Length)
    try {
        $doc = $app.Documents.Open($d.FullName, $true)
        $doc.SendCommand("(setq *fdout* `"$outFwd`") ")
        $doc.SendCommand("(load `"D:/Codex/ChoukaiManager/output/fontdump.lsp`") ")
        $doc.SendCommand("c:fd ")
        $deadline = (Get-Date).AddMinutes($TimeoutMin)
        $ok = $false
        while ((Get-Date) -lt $deadline) {
            if (Test-Path $outName) {
                $raw = [IO.File]::ReadAllText($outName)
                if ($raw -match 'DONE') { $ok = $true; break }
            }
            Start-Sleep -Seconds 2
        }
        Log ("DUMP idx=$idx ok=$ok")
        $doc.Close($false)
    } catch {
        Log ("ERR idx=$idx : " + $_.Exception.Message)
    }
}
$app.Quit()
Log "ALL DONE"
