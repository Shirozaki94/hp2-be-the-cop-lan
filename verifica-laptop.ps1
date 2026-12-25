# Verifica pe laptop tot ce trebuie pentru mod. Nu schimba nimic.
$root = $PSScriptRoot
$script:bad = 0
function Show([bool]$ok, [string]$good, [string]$fix) {
    if ($ok) { Write-Host "[OK]  $good" -ForegroundColor Green }
    else { Write-Host "[!!]  $fix" -ForegroundColor Red; $script:bad++ }
}

Show ($root -notlike '*\Program Files*') 'Folderul e in afara Program Files' 'Muta folderul in afara Program Files (de exemplu D:\hp2-be-the-cop-lan).'

$python = $null
try { $python = (& py -3 -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null) } catch { }
Show ($python -and [version]$python -ge [version]'3.10') "Python $python" 'Lipseste Python 3.10 sau mai nou. Instaleaza-l de pe python.org (cu bifa "py launcher").'

$build = (Select-String -LiteralPath (Join-Path $root 'Mod/trace_hp2_race_setup.py') -Pattern '^BUILD_SHA256 = "([0-9a-f]{64})"').Matches[0].Groups[1].Value
$exe = Join-Path $root 'Joc/HP2RampTest.exe'
$hash = if (Test-Path -LiteralPath $exe) { (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash.ToLower() } else { '' }
Show ($hash -eq $build) 'Jocul e versiunea corecta (242)' 'Joc\HP2RampTest.exe lipseste sau e alta versiune. Dezarhiveaza din nou.'

$keys = 'HKLM:\SOFTWARE\WOW6432Node\EA Games\Need For Speed Hot Pursuit 2', 'HKLM:\SOFTWARE\EA Games\Need For Speed Hot Pursuit 2'
Show ([bool]($keys | Where-Object { Test-Path $_ -ErrorAction SilentlyContinue })) 'Hot Pursuit 2 e instalat pe acest calculator' 'Hot Pursuit 2 nu e instalat aici. Instaleaza-l normal, ca pe PC: jocul isi citeste datele de instalare din Windows.'

$ini = Join-Path $root 'HP2 LAN Sync.ini'
$text = if (Test-Path -LiteralPath $ini) { Get-Content -LiteralPath $ini -Raw } else { '' }
$hostIp = if ($text -match '(?m)^\s*host\s*=\s*([0-9., ]+)') { $Matches[1].Trim() } else { '' }
Show ($text -match '(?m)^\s*key\s*=\s*[0-9A-Fa-f]{64}\s*$' -and $hostIp -and $hostIp -ne '127.0.0.1') "LAN configurat, host: $hostIp" 'LAN neconfigurat. Pe PC ruleaza setup-lan-host.bat si copiaza "HP2 LAN Sync.ini" aici.'
if ($hostIp -and $hostIp -ne '127.0.0.1') {
    $reply = $false
    foreach ($address in $hostIp -split '[,\s]+') {
        try { $reply = $reply -or (Test-Connection -ComputerName $address -Count 2 -Quiet -ErrorAction SilentlyContinue) } catch { }
    }
    if ($reply) { Write-Host "[OK]  PC-ul raspunde la $hostIp" -ForegroundColor Green }
    else { Write-Host "[??]  $hostIp nu raspunde la ping. Poate fi doar firewall-ul; verifica sa fie pornit PC-ul, pe acelasi router sau in aceeasi retea Radmin." -ForegroundColor Yellow }
}

Write-Host ''
if ($script:bad) { Write-Host "$($script:bad) lucruri de rezolvat mai sus." }
else { Write-Host 'Totul e pregatit. Porneste jocul cu start-be-the-cop.bat. Daca Windows Firewall intreaba de Python, permite pe retele private.' }
