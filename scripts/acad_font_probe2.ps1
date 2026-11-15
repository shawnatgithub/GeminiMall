# Elevated DWG font dependency probe (v2).
# - kills any stale acad process from a previous deadlocked run
# - starts AutoCAD VISIBLE so modal dialogs (e.g. "Missing SHX Files") can be dismissed by the user
# - opens each target DWG read-only, runs output/fontdump.lsp, waits for the DONE marker
param(
    [string]$Filter = 'target',
    [string]$YearPattern = '20250429',
    [int]$MaxFiles = 1,
    [int]$TimeoutMin = 10
)
$ErrorActionPreference = 'Continue'
$root = 'D:\Codex\ChoukaiManager'
$odir = Join-Path $root 'output\fonts'
New-Item -ItemType Directory -Force -Path $odir | Out-Null
$log = Join-Path $odir 'probe.log'
function Log($m) { $s = (Get-Date).ToString('HH:mm:ss') + ' ' + $m; Add-Content -Path $log -Value $s; Write-Host $s }

Log '=== run start (elevated, visible) ==='
Get-Process acad -ErrorAction SilentlyContinue | ForEach-Object { Log ('killing stale acad pid=' + $_.Id); $_ | Stop-Process -Force }
Start-Sleep -Seconds 4

$dwgs = Get-ChildItem (Join-Path $root 'CADFiles') -Recurse -Filter *.dwg
if ($Filter -eq 'target') {
    $sel = @($dwgs | Where-Object { $_.Length -eq 2902822 })
} else {
    $sel = @($dwgs | Where-Object { $_.FullName -match $YearPattern } | Sort-Object Length -Descending | Select-Object -First $MaxFiles)
}
Log ('targets=' + $sel.Count)

$app = New-Object -ComObject 'AutoCAD.Application.25'
$app.Visible = $true
Log 'AutoCAD COM instance started (VISIBLE)'
Start-Sleep -Seconds 5

$idx = 0
foreach ($d in $sel) {
    $idx++
    $outName = Join-Path $odir ('dump_{0:d2}.txt' -f $idx)
    $outFwd = ($outName -replace '\\', '/').ToLower()
    Remove-Item $outName -ErrorAction SilentlyContinue
    [IO.File]::WriteAllText((Join-Path $odir ('map_{0:d2}.txt' -f $idx)), $d.FullName, [Text.Encoding]::UTF8)
    Log ('OPEN idx=' + $idx + ' size=' + $d.Length + ' -> ' + $outFwd)
    try {
        $doc = $app.Documents.Open($d.FullName, $true)
        Log ('opened doc: ' + $doc.Name)
        $doc.SendCommand("(setq *fdout* `"$outFwd`") ")
        $doc.SendCommand("(load `"D:/Codex/ChoukaiManager/output/fontdump.lsp`") ")
        $doc.SendCommand("c:fd ")
        $deadline = (Get-Date).AddMinutes($TimeoutMin)
        $ok = $false
        while ((Get-Date) -lt $deadline) {
            if (Test-Path $outName) {
                try { if (([IO.File]::ReadAllText($outName)) -match 'DONE') { $ok = $true; break } } catch { }
            }
            Start-Sleep -Seconds 3
        }
        Log ('DUMP idx=' + $idx + ' ok=' + $ok)
        if ($ok) { $doc.Close($false) }
    } catch {
        Log ('ERR idx=' + $idx + ' : ' + $_.Exception.Message)
    }
}
if ($Filter -ne 'target') { $app.Quit() }
Log 'RUN FINISHED (acad left open for inspection when Filter=target)'
