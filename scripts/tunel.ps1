# Publica Taller 3D en tu dominio con Cloudflare Tunnel (sin abrir puertos).
# Antes: copiar cloudflare/acceso.example.json a cloudflare/acceso.json y completar dominio, equipo y AUD.
# El login lo hace Cloudflare Access (Google) y la app además verifica el JWT (taller3d/acceso.py).
#
#  powershell -ExecutionPolicy Bypass -File scripts\tunel.ps1 -Crear    # 1 vez: login, túnel, DNS, config
#  powershell -ExecutionPolicy Bypass -File scripts\tunel.ps1 -Tarea    # registra el arranque con Windows (admin)
#  powershell -ExecutionPolicy Bypass -File scripts\tunel.ps1 -Quitar   # elimina la tarea (el túnel queda en Cloudflare)
#  powershell -ExecutionPolicy Bypass -File scripts\tunel.ps1           # corre el túnel en esta consola (prueba)
#
# Secretos (en cloudflare/secreto/, fuera de git): cert.pem (cuenta) y <id>.json (credencial del túnel).
param([switch]$Crear, [switch]$Tarea, [switch]$Quitar, [string]$Usuario)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$dir = Join-Path $repo "cloudflare"
$secreto = Join-Path $dir "secreto"
$cert = Join-Path $secreto "cert.pem"
$conf = Join-Path $dir "config.yml"
$nombreTunel = "taller3d"
$accesoJson = Join-Path $dir "acceso.json"
if (-not (Test-Path $accesoJson)) { throw "Falta cloudflare/acceso.json (copiá acceso.example.json y completalo)" }
$acceso = Get-Content $accesoJson -Raw | ConvertFrom-Json
$dominio = $acceso.dominio
$equipo = ($acceso.equipo -split "\.")[0]
$nombreTarea = "Taller 3D (túnel)"
if (-not $Usuario) { $Usuario = "$env:USERDOMAIN\$env:USERNAME" }

$cf = (Get-Command cloudflared -ErrorAction SilentlyContinue).Source
if (-not $cf) {
    foreach ($p in @("$env:ProgramFiles\cloudflared\cloudflared.exe", "${env:ProgramFiles(x86)}\cloudflared\cloudflared.exe",
                     "$env:LOCALAPPDATA\Microsoft\WinGet\Links\cloudflared.exe")) {
        if (Test-Path $p) { $cf = $p; break }
    }
}
if (-not $cf) { throw "No encuentro cloudflared: winget install --id Cloudflare.cloudflared -e" }
New-Item -ItemType Directory -Force $secreto | Out-Null

if ($Crear) {
    if (-not (Test-Path $cert)) {
        Write-Host "Se abre el navegador: iniciá sesión en Cloudflare y elegí el dominio de $dominio."
        & $cf tunnel login
        $origen = Join-Path $env:USERPROFILE ".cloudflared\cert.pem"
        Move-Item $origen $cert -Force
    }
    $lista = & $cf --origincert $cert tunnel list --output json | ConvertFrom-Json
    $t = $lista | Where-Object { $_.name -eq $nombreTunel } | Select-Object -First 1
    if (-not $t) {
        & $cf --origincert $cert tunnel create --credentials-file (Join-Path $secreto "tunel.json") $nombreTunel
        $t = (& $cf --origincert $cert tunnel list --output json | ConvertFrom-Json) |
            Where-Object { $_.name -eq $nombreTunel } | Select-Object -First 1
    }
    & $cf --origincert $cert tunnel route dns $nombreTunel $dominio
    $credRel = "secreto/tunel.json"
    @"
# Generado por scripts/tunel.ps1 -Crear. Las rutas relativas se resuelven desde esta carpeta
# (el script corre cloudflared con cwd = cloudflare/).
tunnel: $($t.id)
credentials-file: $credRel
no-autoupdate: true
loglevel: info
logfile: ../data/tunel.log

ingress:
  - hostname: $dominio
    service: http://127.0.0.1:8790
    originRequest:
      # Sin el login de Cloudflare Access ni llega a la app (además la app lo verifica).
      access:
        required: true
        teamName: $equipo
        audTag: [$($acceso.aud)]
  - service: http_status:404
"@ | ForEach-Object { [IO.File]::WriteAllText($conf, $_, (New-Object Text.UTF8Encoding $false)) }
    Write-Host "Túnel $($t.id) -> $dominio. Access: equipo $equipo, AUD de cloudflare/acceso.json."
    exit 0
}

if ($Quitar -or $Tarea) {
    $esAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $esAdmin) {
        $a = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"", "-Usuario", "`"$Usuario`"")
        $a += $(if ($Quitar) { "-Quitar" } else { "-Tarea" })
        $p = Start-Process powershell -Verb RunAs -ArgumentList $a -Wait -PassThru
        exit $p.ExitCode
    }
    if ($Quitar) {
        Stop-ScheduledTask -TaskName $nombreTarea -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $nombreTarea -Confirm:$false -ErrorAction SilentlyContinue
        Write-Host "Tarea '$nombreTarea' eliminada."
        exit 0
    }
    $accion = New-ScheduledTaskAction -Execute $cf -Argument "--config config.yml tunnel run" -WorkingDirectory $dir
    $disparador = New-ScheduledTaskTrigger -AtStartup
    $disparador.Delay = "PT45S"
    $quien = New-ScheduledTaskPrincipal -UserId $Usuario -LogonType S4U -RunLevel Limited
    $ajustes = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $nombreTarea -Action $accion -Trigger $disparador -Principal $quien `
        -Settings $ajustes -Description "Cloudflare Tunnel: https://$dominio -> 127.0.0.1:8790" -Force | Out-Null
    Start-ScheduledTask -TaskName $nombreTarea
    Write-Host "Tarea '$nombreTarea' registrada e iniciada."
    exit 0
}

Push-Location $dir
try { & $cf --config config.yml tunnel run } finally { Pop-Location }
