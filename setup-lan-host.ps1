# Seteaza HP2 LAN Sync.ini pentru LAN real (router): IP-ul de LAN al acestui PC ca gazda + o cheie.
# Ruleaza-l pe PC-ul care face host. Apoi copiaza "HP2 LAN Sync.ini" pe laptop, langa joc.
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$ini = Join-Path $PSScriptRoot 'HP2 LAN Sync.ini'

# IP-ul de LAN: adaptorul cu ruta implicita (router), adresa privata, fara Radmin (26.x).
$route = Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue |
    Sort-Object { $_.RouteMetric + $_.InterfaceMetric } | Select-Object -First 1
$candidates = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object {
    $_.IPAddress -match '^(192\.168\.|10\.|172\.(1[6-9]|2[0-9]|3[01])\.)' -and $_.AddressState -eq 'Preferred'
}
$ip = $null
if ($route) { $ip = ($candidates | Where-Object { $_.InterfaceIndex -eq $route.InterfaceIndex } | Select-Object -First 1).IPAddress }
if (-not $ip) { $ip = ($candidates | Select-Object -First 1).IPAddress }
if (-not $ip) { throw 'Nu am gasit un IP de LAN (192.168.x.x / 10.x / 172.16-31.x). Conecteaza PC-ul la router.' }

# Cheia: o pastram daca e deja una reala, altfel generam 32 de octeti aleatori.
$key = $null
if (Test-Path -LiteralPath $ini) {
    $line = Get-Content -LiteralPath $ini | Where-Object { $_ -match '^\s*key\s*=\s*([0-9A-Fa-f]{64})\s*$' } | Select-Object -First 1
    if ($line) { $key = $Matches[1] }
}
if (-not $key) {
    $bytes = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $key = -join ($bytes | ForEach-Object { $_.ToString('x2') })
}

Set-Content -LiteralPath $ini -Encoding ascii -Value @('[LAN]', "host = $ip", "key = $key")
Write-Host ''
Write-Host "Gata. Gazda LAN: $ip  (portul UDP 47852)"
Write-Host "Fisierul: $ini"
Write-Host ''
Write-Host 'Pe laptop: copiaza acest "HP2 LAN Sync.ini" in folderul mod-ului (acelasi continut, aceeasi cheie).'
Write-Host 'Daca Windows Firewall intreaba de Python, permite pe retele private.'
