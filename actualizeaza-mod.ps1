# Ia ultima versiune a modului de pe GitHub. Nu atinge jocul (Joc), "HP2 LAN Sync.ini" si logurile.
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
if (-not (Test-Path -LiteralPath (Join-Path $root 'Mod'))) { throw 'Ruleaza scriptul din folderul mod-ului.' }
if (Get-Process -Name 'HP2RampTest' -ErrorAction SilentlyContinue) { throw 'Jocul e pornit. Inchide-l si ruleaza din nou.' }
$url = 'https://github.com/Shirozaki94/hp2-be-the-cop-lan/archive/refs/heads/main.zip'
$work = Join-Path ([System.IO.Path]::GetTempPath()) ('hp2-mod-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work | Out-Null
$zip = Join-Path $work 'main.zip'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
$ProgressPreference = 'SilentlyContinue'
Write-Host 'Descarc ultima versiune...'
Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
Expand-Archive -LiteralPath $zip -DestinationPath $work
$new = Join-Path $work 'hp2-be-the-cop-lan-main'
if (-not (Test-Path -LiteralPath (Join-Path $new 'Mod/trace_hp2_race_setup.py'))) { throw 'Descarcarea nu e completa. Incearca din nou.' }
$changed = 0
foreach ($file in Get-ChildItem -LiteralPath $new -Recurse -File -Force) {
    $relative = $file.FullName.Substring($new.Length).TrimStart('\', '/')
    if ($relative -match '^(Joc|logs|arhiva)[\\/]' -or $relative -eq 'HP2 LAN Sync.ini') { continue }
    $target = Join-Path $root $relative
    if ((Test-Path -LiteralPath $target) -and
        (Get-FileHash -LiteralPath $target).Hash -eq (Get-FileHash -LiteralPath $file.FullName).Hash) { continue }
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $target) | Out-Null
    Copy-Item -LiteralPath $file.FullName -Destination $target -Force
    $changed++
}
$version = (Get-FileHash -LiteralPath (Join-Path $root 'Mod/trace_hp2_race_setup.py') -Algorithm SHA256).Hash.Substring(0, 8)
Write-Host "Gata: $changed fisiere noi. Versiunea mod-ului: $version" -ForegroundColor Green
Write-Host 'Pe PC si pe laptop trebuie sa apara aceeasi versiune.'
