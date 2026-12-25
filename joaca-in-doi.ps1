# Tot ce trebuie pentru o cursa in doi, pe ambele PC-uri: actualizeaza mod-ul, verifica fisierul cu cheia si firewall-ul,
# testeaza conexiunea si porneste jocul numai daca PC-urile se vad.
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
Set-Location -LiteralPath $root
function Stop-Here($text) { Write-Host ''; Write-Host "[!!]  $text" -ForegroundColor Red; exit 1 }

Write-Host "Folder: $root"
Write-Host ''
Write-Host '1. Actualizez mod-ul' -ForegroundColor Cyan
try { & (Join-Path $root 'actualizeaza-mod.ps1') }
catch { Write-Host "[??]  Nu am putut actualiza: $($_.Exception.Message)" -ForegroundColor Yellow }

Write-Host ''
Write-Host '2. Verific fisierele' -ForegroundColor Cyan
if (-not (Test-Path -LiteralPath (Join-Path $root 'Joc/HP2RampTest.exe'))) {
    Stop-Here 'Lipseste jocul din acest folder. Copiaza aici folderul Joc din folderul vechi al mod-ului, apoi porneste din nou.'
}
# Aplicatiile de chat pun alt semn in locul spatiilor. Cel mai nou fisier primit e cel bun; cel vechi se pastreaza.
$ini = Join-Path $root 'HP2 LAN Sync.ini'
$received = Get-ChildItem -LiteralPath $root -File |
    Where-Object { $_.Name -match '^HP2[ _.-]LAN[ _.-]Sync( ?\(\d+\))?\.ini$' -and $_.Name -ne 'HP2 LAN Sync.ini' } |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($received -and (-not (Test-Path -LiteralPath $ini) -or $received.LastWriteTime -gt (Get-Item -LiteralPath $ini).LastWriteTime)) {
    if (Test-Path -LiteralPath $ini) { Move-Item -LiteralPath $ini -Destination "$ini.vechi" -Force }
    Move-Item -LiteralPath $received.FullName -Destination $ini
    Write-Host "[OK]  $($received.Name) se numeste acum HP2 LAN Sync.ini" -ForegroundColor Green
}
if (-not (Test-Path -LiteralPath $ini)) {
    Stop-Here 'Lipseste "HP2 LAN Sync.ini". Cere-l de la gazda si pune-l in acest folder. Gazda il face cu setup-lan-host.bat.'
}
Write-Host '[OK]  Jocul si fisierul cu cheia sunt aici.' -ForegroundColor Green
if (-not (Get-NetFirewallRule -DisplayName 'HP2 LAN Sync*' -ErrorAction SilentlyContinue)) {
    Write-Host 'Firewall-ul nu lasa inca mod-ul. Accepta cererea Windows, apoi inchide fereastra care apare.'
    & (Join-Path $root 'permite-firewall.ps1')
    Read-Host 'Apasa Enter dupa ce ai terminat' | Out-Null
}

Write-Host ''
Write-Host '3. Testez conexiunea' -ForegroundColor Cyan
& py -3 (Join-Path $root 'Mod/lan_tools.py') test 300
if ($LASTEXITCODE -ne 0) { Stop-Here 'Nu pornesc jocul: ati juca fiecare singur. Rezolva ce scrie mai sus si porneste din nou, pe ambele PC-uri.' }

Write-Host ''
Write-Host '4. Pornesc jocul' -ForegroundColor Cyan
& py -3 (Join-Path $root 'Mod/trace_hp2_race_setup.py') (Join-Path $root 'Joc/HP2RampTest.exe') --lan-be-the-cop-menu
