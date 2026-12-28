# Instala Taller 3D en este usuario de Windows:
#  - dependencias de Python
#  - tarea programada que arranca el servidor con Windows, antes de iniciar sesión
#    (scriptsrranque_sistema.ps1, pide permiso de administrador)
#  - acceso directo en el Escritorio (abre la app en su propia ventana)
# Uso:  powershell -ExecutionPolicy Bypass -File scripts\instalar.ps1

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot

$python = (& py -3 -c "import sys; print(sys.executable)").Trim()
$pythonw = Join-Path (Split-Path $python) "pythonw.exe"
if (-not (Test-Path $pythonw)) { throw "No se encontró pythonw.exe junto a $python" }

Write-Host "Instalando dependencias..."
& $python -m pip install --quiet -r (Join-Path $repo "requirements.txt")

$shell = New-Object -ComObject WScript.Shell

function New-Acceso($ruta, $argumentos, $descripcion) {
    $lnk = $shell.CreateShortcut($ruta)
    $lnk.TargetPath = $pythonw
    $lnk.Arguments = $argumentos
    $lnk.WorkingDirectory = $repo
    $lnk.Description = $descripcion
    $lnk.IconLocation = "$env:SystemRoot\System32\imageres.dll,109"
    $lnk.Save()
    Write-Host "Creado: $ruta"
}

$inicio = [Environment]::GetFolderPath("Startup")
$escritorio = [Environment]::GetFolderPath("Desktop")
New-Acceso (Join-Path $escritorio "Taller 3D.lnk") "-m taller3d --abrir" "Abrir Taller 3D"

if (-not (Test-Path (Join-Path $repo "config.json"))) {
    Write-Warning "Falta config.json: copiá config.example.json y completá la IP y el código de acceso."
}

Write-Host "Registrando el arranque con Windows (aceptá el permiso de administrador)..."
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "arranque_sistema.ps1")
if ($LASTEXITCODE -ne 0) {
    Write-Warning "Sin permiso de administrador: se usa el acceso directo de Inicio (arranca al iniciar sesión)."
    New-Acceso (Join-Path $inicio "Taller 3D (servidor).lnk") "-m taller3d" "Servidor de Taller 3D"
    Start-Process -FilePath $pythonw -ArgumentList "-m taller3d" -WorkingDirectory $repo
}
Write-Host "Listo. Abrí 'Taller 3D' desde el escritorio o http://127.0.0.1:8790/"
