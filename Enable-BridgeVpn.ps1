param(
  [ValidateSet('Enable','Disable')][string]$Mode='Enable',
  [string]$BindAddress='',
  [string]$PhoneAddress=''
)
$ErrorActionPreference='Stop'
if ($Mode -eq 'Enable' -and ($BindAddress -notmatch '^\d{1,3}(\.\d{1,3}){3}$' -or $PhoneAddress -notmatch '^\d{1,3}(\.\d{1,3}){3}
$identity=[Security.Principal.WindowsIdentity]::GetCurrent()
$user=$identity.Name
$principal=[Security.Principal.WindowsPrincipal]::new($identity)
if (!$principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
  throw 'Run this script from an Administrator PowerShell window.'
}
$name='WhatsApp Bridge - existing OpenVPN phone'
$task='WhatsApp Bridge VPN TLS relay'
if ($Mode -eq 'Disable') {
  Disable-NetFirewallRule -Name 'WhatsAppBridgeVpnPhone' -ErrorAction SilentlyContinue
  Stop-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
  Unregister-ScheduledTask -TaskName $task -Confirm:$false -ErrorAction SilentlyContinue
  Remove-NetFirewallRule -Name 'WhatsAppBridgeVpnPhone' -ErrorAction SilentlyContinue
  return
}
if (-not (Get-NetIPAddress -IPAddress $BindAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue)) {
  throw 'The bridge LAN address is not assigned to this PC.'
}
$files=Join-Path $PSScriptRoot '.vpn-local'
$crt=Join-Path $files 'server.crt'
$key=Join-Path $files 'server.key'
if (!(Test-Path -LiteralPath $crt) -or !(Test-Path -LiteralPath $key)) {throw 'Prepare the VPN certificate before enabling the listener.'}
$py=(Get-Command py.exe).Source
$source=Join-Path $PSScriptRoot 'vpn_proxy.py'
$argsText='-3 "{0}" --bind {1} --client {2} --cert "{3}" --key "{4}"' -f $source,$BindAddress,$PhoneAddress,$crt,$key
# This listener never runs with administrator privileges.
$asUser=New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$action=New-ScheduledTaskAction -Execute $py -Argument $argsText -WorkingDirectory $PSScriptRoot
$trigger=New-ScheduledTaskTrigger -AtLogOn -User $user
$options=New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
if (Get-NetFirewallRule -Name 'WhatsAppBridgeVpnPhone' -ErrorAction SilentlyContinue) { throw 'Existing bridge VPN rule; disable it before changing the allowed phone IP.' }
try {
  New-NetFirewallRule -Name 'WhatsAppBridgeVpnPhone' -DisplayName $name -Direction Inbound -Action Allow -Profile Any -Protocol TCP -LocalAddress $BindAddress -LocalPort 8448 -RemoteAddress $PhoneAddress | Out-Null
  Register-ScheduledTask -TaskName $task -Action $action -Trigger $trigger -Settings $options -Principal $asUser -Force | Out-Null
  Start-ScheduledTask -TaskName $task
} catch {
  Remove-NetFirewallRule -Name 'WhatsAppBridgeVpnPhone' -ErrorAction SilentlyContinue
  throw
}
Write-Output "Private VPN listener: https://${BindAddress}:8448"
)) {throw 'Supply -BindAddress and -PhoneAddress as IPv4 addresses.'}
$identity=[Security.Principal.WindowsIdentity]::GetCurrent()
$user=$identity.Name
$principal=[Security.Principal.WindowsPrincipal]::new($identity)
if (!$principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
  throw 'Run this script from an Administrator PowerShell window.'
}
$name='WhatsApp Bridge - existing OpenVPN phone'
$task='WhatsApp Bridge VPN TLS relay'
if ($Mode -eq 'Disable') {
  Disable-NetFirewallRule -Name 'WhatsAppBridgeVpnPhone' -ErrorAction SilentlyContinue
  Stop-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
  Unregister-ScheduledTask -TaskName $task -Confirm:$false -ErrorAction SilentlyContinue
  Remove-NetFirewallRule -Name 'WhatsAppBridgeVpnPhone' -ErrorAction SilentlyContinue
  return
}
if (-not (Get-NetIPAddress -IPAddress $BindAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue)) {
  throw 'The bridge LAN address is not assigned to this PC.'
}
$files=Join-Path $PSScriptRoot '.vpn-local'
$crt=Join-Path $files 'server.crt'
$key=Join-Path $files 'server.key'
if (!(Test-Path -LiteralPath $crt) -or !(Test-Path -LiteralPath $key)) {throw 'Prepare the VPN certificate before enabling the listener.'}
$py=(Get-Command py.exe).Source
$source=Join-Path $PSScriptRoot 'vpn_proxy.py'
$argsText='-3 "{0}" --bind {1} --client {2} --cert "{3}" --key "{4}"' -f $source,$BindAddress,$PhoneAddress,$crt,$key
# This listener never runs with administrator privileges.
$asUser=New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$action=New-ScheduledTaskAction -Execute $py -Argument $argsText -WorkingDirectory $PSScriptRoot
$trigger=New-ScheduledTaskTrigger -AtLogOn -User $user
$options=New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
if (Get-NetFirewallRule -Name 'WhatsAppBridgeVpnPhone' -ErrorAction SilentlyContinue) { throw 'Existing bridge VPN rule; disable it before changing the allowed phone IP.' }
try {
  New-NetFirewallRule -Name 'WhatsAppBridgeVpnPhone' -DisplayName $name -Direction Inbound -Action Allow -Profile Any -Protocol TCP -LocalAddress $BindAddress -LocalPort 8448 -RemoteAddress $PhoneAddress | Out-Null
  Register-ScheduledTask -TaskName $task -Action $action -Trigger $trigger -Settings $options -Principal $asUser -Force | Out-Null
  Start-ScheduledTask -TaskName $task
} catch {
  Remove-NetFirewallRule -Name 'WhatsAppBridgeVpnPhone' -ErrorAction SilentlyContinue
  throw
}
Write-Output "Private VPN listener: https://${BindAddress}:8448"
