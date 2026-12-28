# Registra Taller 3D como tarea programada que arranca con Windows,
# antes de iniciar sesión y aunque la PC quede bloqueada.
#  - Corre como tu usuario (modo S4U: sin guardar la contraseña), oculta.
#  - Se reinicia sola si se cae.
#  - Reemplaza el acceso directo de la carpeta Inicio (que solo arrancaba al iniciar sesión).
# Necesita administrador; si no lo es, se vuelve a abrir pidiendo permiso (UAC).
# Uso:  powershell -ExecutionPolicy Bypass -File scripts\arranque_sistema.ps1
#       (con -Quitar elimina la tarea y vuelve a crear el acceso directo de Inicio)
param([switch]$Quitar, [string]$Usuario, [string]$Startup)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$nombre = "Taller 3D"
if (-not $Usuario) { $Usuario = "$env:USERDOMAIN\$env:USERNAME" }
if (-not $Startup) { $Startup = [Environment]::GetFolderPath("Startup") }
$acceso = Join-Path $Startup "Taller 3D (servidor).lnk"
$log = Join-Path $repo "data\arranque_sistema.log"

$esAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $esAdmin) {
    $args2 = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"",
               "-Usuario", "`"$Usuario`"", "-Startup", "`"$Startup`"")
    if ($Quitar) { $args2 += "-Quitar" }
    $p = Start-Process powershell -Verb RunAs -ArgumentList $args2 -Wait -PassThru
    if (Test-Path $log) { Get-Content $log -Encoding UTF8 }
    exit $p.ExitCode
}

Start-Transcript -Path $log -Force | Out-Null
try {
    $python = (& py -3 -c "import sys; print(sys.executable)").Trim()
    $pythonw = Join-Path (Split-Path $python) "pythonw.exe"

    if ($Quitar) {
        Unregister-ScheduledTask -TaskName $nombre -Confirm:$false -ErrorAction SilentlyContinue
        $lnk = (New-Object -ComObject WScript.Shell).CreateShortcut($acceso)
        $lnk.TargetPath = $pythonw; $lnk.Arguments = "-m taller3d"; $lnk.WorkingDirectory = $repo
        $lnk.Save()
        Write-Host "Tarea eliminada; vuelve a arrancar al iniciar sesión."
        exit 0
    }

    $accion = New-ScheduledTaskAction -Execute $pythonw -Argument "-m taller3d" -WorkingDirectory $repo
    $disparador = New-ScheduledTaskTrigger -AtStartup
    $disparador.Delay = "PT30S"   # dar tiempo a que levante la red
    $quien = New-ScheduledTaskPrincipal -UserId $Usuario -LogonType S4U -RunLevel Limited
    $ajustes = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $nombre -Action $accion -Trigger $disparador -Principal $quien `
        -Settings $ajustes -Description "Servidor de Taller 3D (http://127.0.0.1:8790/)" -Force | Out-Null
    Write-Host "Tarea '$nombre' registrada (al arrancar Windows, como $Usuario)."

    if (Test-Path $acceso) { Remove-Item $acceso -Force; Write-Host "Quitado el acceso directo de Inicio." }

    # Pasar la instancia actual a la tarea.
    Get-NetTCPConnection -LocalPort 8790 -State Listen -ErrorAction SilentlyContinue |
        ForEach-Object { Stop-Process -Id $_.OwningProcess -Force }
    Start-Sleep -Seconds 2
    Start-ScheduledTask -TaskName $nombre
    Write-Host "Servidor iniciado desde la tarea."
} catch {
    Write-Host "ERROR: $_"
    exit 1
} finally {
    Stop-Transcript | Out-Null
}
