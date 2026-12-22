# Face o arhiva cu jocul si mod-ul, gata de mutat pe laptop. Ruleaza pe PC-ul care face host.
# Doar citeste folderul; scrie numai in arhiva\ si, daca trebuie, "HP2 LAN Sync.ini".
param([switch]$FaraLan)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$name = 'hp2-be-the-cop-lan'
$exe = Join-Path $root 'Joc/HP2RampTest.exe'
if (-not (Test-Path -LiteralPath $exe)) { throw 'Lipseste Joc\HP2RampTest.exe. Ruleaza scriptul din folderul mod-ului.' }
if (Get-Process -Name 'HP2RampTest' -ErrorAction SilentlyContinue) { throw 'Jocul e pornit. Inchide-l si ruleaza din nou.' }

# 1. LAN: IP-ul acestui PC ca host si aceeasi cheie pe ambele calculatoare.
if (-not $FaraLan) {
    try { & (Join-Path $root 'setup-lan-host.ps1') | Out-Null }
    catch { Write-Host "ATENTIE: LAN-ul nu a fost configurat: $_" -ForegroundColor Yellow }
}

# 2. Ce intra: tot, fara git, loguri, arhive si resturi.
$skipTop = '.git', '.github', 'logs', 'arhiva', 'setup-log.txt', 'fa-arhiva-laptop.bat', 'fa-arhiva-laptop.ps1',
           'start-be-the-cop-menu.bat', 'start-be-the-cop-lan.bat', 'HP2 Be the Cop LAN.lnk'
$files = foreach ($item in Get-ChildItem -LiteralPath $root -Force) {
    if ($skipTop -contains $item.Name -or $item.Name -like 'lan-five-four-*') { continue }
    if ($item.PSIsContainer) { Get-ChildItem -LiteralPath $item.FullName -Recurse -Force -File } else { $item }
}
$files = @($files | Where-Object { $_.FullName -notmatch '[\\/]__pycache__[\\/]' })
$total = ($files | Measure-Object -Property Length -Sum).Sum
$folder = Join-Path $root 'arhiva'
New-Item -ItemType Directory -Force -Path $folder | Out-Null
$drive = (Get-Item -LiteralPath $folder).PSDrive
if ($drive.Free -and $drive.Free -lt $total) { throw 'Nu e destul loc liber pe disc.' }

# 3. Arhiva.
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zipPath = Join-Path $folder 'HP2-Be-the-Cop-laptop.zip'
$part = "$zipPath.part"
Write-Host ("Arhivez {0} fisiere, {1:N0} MB. Dureaza cateva minute..." -f $files.Count, ($total / 1MB))
$output = [System.IO.File]::Open($part, [System.IO.FileMode]::Create)
$zip = New-Object System.IO.Compression.ZipArchive($output, [System.IO.Compression.ZipArchiveMode]::Create)
try {
    $done = 0
    foreach ($file in $files) {
        $entry = $name + '/' + $file.FullName.Substring($root.Length).TrimStart('\', '/').Replace('\', '/')
        [void][System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
            $zip, $file.FullName, $entry, [System.IO.Compression.CompressionLevel]::Fastest)
        $done++
        if ($done % 100 -eq 0) { Write-Progress -Activity 'Arhivez' -PercentComplete (100 * $done / $files.Count) }
    }
} finally { $zip.Dispose(); $output.Dispose() }

# 4. Verificare: toate fisierele, cu marimea lor, si exe-ul identic.
$zip = [System.IO.Compression.ZipFile]::OpenRead($part)
try {
    $size = ($zip.Entries | Measure-Object -Property Length -Sum).Sum
    $stream = $zip.GetEntry("$name/Joc/HP2RampTest.exe").Open()
    try { $inside = -join ([System.Security.Cryptography.SHA256]::Create().ComputeHash($stream) | ForEach-Object { $_.ToString('x2') }) }
    finally { $stream.Dispose() }
    if ($zip.Entries.Count -ne $files.Count -or $size -ne $total) { throw 'Arhiva nu e completa.' }
    if ($inside -ne (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash.ToLower()) { throw 'Exe-ul din arhiva difera.' }
} finally { $zip.Dispose() }
Move-Item -LiteralPath $part -Destination $zipPath -Force

Write-Host ''
Write-Host ("Gata: {0}  ({1:N0} MB, verificata)" -f $zipPath, ((Get-Item -LiteralPath $zipPath).Length / 1MB)) -ForegroundColor Green
Write-Host 'Pe laptop: dezarhiveaz-o in afara folderului Program Files si porneste verifica-laptop.bat.'
Write-Host 'Arhiva contine jocul tau si cheia de LAN: e doar pentru calculatoarele tale.'
