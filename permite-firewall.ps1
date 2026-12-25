# Lasa sincronizarea mod-ului sa treaca de Windows Firewall, pe ambele PC-uri: portul 47852, numai din reteaua
# de acasa si din Radmin VPN (26.x). Regula se poate sterge din Windows Firewall: "HP2 LAN Sync".
$ErrorActionPreference = 'Stop'
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) {
    Write-Host 'Windows cere permisiunea de administrator pentru regula de firewall.'
    Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile', '-ExecutionPolicy', 'Bypass', '-NoExit', '-File', "`"$PSCommandPath`""
    return
}
Get-NetFirewallRule -DisplayName 'HP2 LAN Sync*' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
foreach ($protocol in 'UDP', 'TCP') {
    New-NetFirewallRule -DisplayName "HP2 LAN Sync ($protocol)" -Direction Inbound -Action Allow -Protocol $protocol `
        -LocalPort 47852 -RemoteAddress 'LocalSubnet', '26.0.0.0/8' -Profile Any | Out-Null
}
Write-Host '[OK]  Portul 47852 e permis din LAN si din Radmin.' -ForegroundColor Green

# O regula de blocare pentru Python (apare cand apesi Cancel la intrebarea Windows) e mai tare decat permisiunea.
$blocked = Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue |
    Where-Object { $_.Program -match '\\python(w)?\.exe$|\\py\.exe$' } |
    Get-NetFirewallRule | Where-Object { $_.Direction -eq 'Inbound' -and $_.Action -eq 'Block' -and $_.Enabled -eq 'True' }
if ($blocked) {
    Write-Host '[!!]  Windows blocheaza Python. Sterge regulile acestea din Windows Defender Firewall > Inbound Rules:' -ForegroundColor Red
    $blocked | ForEach-Object { Write-Host "      $($_.DisplayName)  (profil: $($_.Profile))" }
} else { Write-Host '[OK]  Nicio regula nu blocheaza Python.' -ForegroundColor Green }
