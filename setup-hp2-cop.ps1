# Rulează din folderul în care vrei checkout-ul (gol, în afara Program Files):
#   powershell -ExecutionPolicy Bypass -File .\setup-hp2-cop.ps1
# Sursa jocului e doar citită. Nimic din Program Files nu e modificat.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
Start-Transcript -Path (Join-Path $PSScriptRoot 'setup-log.txt') -Force | Out-Null
trap { "EROARE: $_"; Stop-Transcript | Out-Null; exit 1 }

$Repo     = 'https://github.com/Shirozaki94/hp2-be-the-cop-lan'
$Branch   = 'main'
$GameSrc  = 'D:\Program Files (x86)\EA Games\Need For Speed Hot Pursuit 2'
$Expected = '3a08f1051319dc83341a63e61e7184496d3b92f7843712b195456d86b7f262c8'
$Root     = (Get-Location).Path

if ($Root -like '*\Program Files*') { throw "Folderul curent e in Program Files. Muta-te in alt folder (ex. D:\HP2Cop)." }

# 1. Clone in folderul curent (singurul fisier permis aici e scriptul insusi)
$others = Get-ChildItem -Force | Where-Object { $_.Name -notin @('setup-hp2-cop.ps1','setup-hp2-cop.bat','setup-log.txt') }
if (-not (Test-Path .git)) {
    if ($others) { throw "Folderul curent nu e gol. Foloseste un folder gol." }
    git clone -b $Branch --single-branch $Repo _clone
    Get-ChildItem _clone -Force | Move-Item -Destination $Root
    Remove-Item _clone -Force -Recurse -ErrorAction SilentlyContinue
}
git checkout $Branch
git log --oneline -1

# 2. Copiaza jocul in Joc\ (fara backup-ul pre-242). Robocopy /E doar citeste sursa.
robocopy $GameSrc (Join-Path $Root 'Joc') /E /XD 'Backup-inainte-de-242-*' /NFL /NDL /NP /R:1 /W:1
if ($LASTEXITCODE -ge 8) { throw "robocopy a esuat (cod $LASTEXITCODE)" }

# 3. Mod-ul cere Joc\HP2RampTest.exe. Redenumeste doar copia.
$exe = Join-Path $Root 'Joc\HP2RampTest.exe'
if (-not (Test-Path $exe)) { Rename-Item (Join-Path $Root 'Joc\NFSHP2.exe') 'HP2RampTest.exe' }

# 4. Verifica SHA-256 fata de BUILD_SHA256
$line = Select-String -Path 'Mod\trace_hp2_race_setup.py' -Pattern '^BUILD_SHA256 = "([0-9a-f]{64})"'
$build = $line.Matches[0].Groups[1].Value
$hash  = (Get-FileHash $exe -Algorithm SHA256).Hash.ToLower()
"exe:   $hash"; "build: $build"
if ($hash -ne $build -or $build -ne $Expected) { throw "SHA-256 NU se potriveste" }
"SHA-256 OK"

# 5. TESTING.md pasul 2-3: INI + cheie (cheia o pui IDENTICA pe ambele PC-uri)
if (-not (Test-Path 'HP2 LAN Sync.ini')) {
    Copy-Item 'HP2 LAN Sync.example.ini' 'HP2 LAN Sync.ini'
    "Cheie noua (doar daca esti PC-ul care o genereaza):"
    py -3 -c "import secrets; print(secrets.token_hex(32))"
    "Editeaza 'HP2 LAN Sync.ini': host = IP Radmin al host-ului, key = cheia de mai sus."
}

# 6. Teste offline
py -3 -m unittest discover -s tests

"Gata. Urmatorii pasi: py -3 Mod/lan_tools.py (optiunea 5, apoi 1 pe host / 2 pe client), apoi:"
"py -3 Mod/trace_hp2_race_setup.py Joc/HP2RampTest.exe --lan-be-the-cop"
Stop-Transcript | Out-Null
