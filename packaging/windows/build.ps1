<#
 Construye el cliente de Windows: carpeta portable, .zip y (si hay Inno Setup) instalador .exe.
 Requisitos (una vez): MSYS2 en C:\msys64 (winget install MSYS2.MSYS2). El script instala lo que falte.
 Uso:  powershell -ExecutionPolicy Bypass -File packaging\windows\build.ps1
 Salida: dist\ChiquiSeek\ (portable), dist\ChiquiSeek-<versión>-win64.zip, dist\ChiquiSeek-setup-<versión>.exe
#>
param([string]$ApiFrom = "")
$ErrorActionPreference = "Stop"
$root = (Resolve-Path "$PSScriptRoot\..\..").Path
$msys = if ($env:MSYS2_ROOT) { $env:MSYS2_ROOT } else { "C:\msys64" }
$ucrt = "$msys\ucrt64"
if (-not (Test-Path "$ucrt\bin\python.exe") -and -not (Test-Path "$msys\usr\bin\bash.exe")) {
    throw "No se encuentra MSYS2 en $msys (instálalo con: winget install MSYS2.MSYS2)"
}

Write-Host "== Paquetes de MSYS2 (GTK4, libadwaita, Python, PyGObject, Pillow)"
& "$msys\usr\bin\bash.exe" -lc "pacman -S --noconfirm --needed mingw-w64-ucrt-x86_64-gtk4 mingw-w64-ucrt-x86_64-libadwaita mingw-w64-ucrt-x86_64-python mingw-w64-ucrt-x86_64-python-gobject mingw-w64-ucrt-x86_64-python-pydantic mingw-w64-ucrt-x86_64-python-pydantic-settings mingw-w64-ucrt-x86_64-python-aiofiles mingw-w64-ucrt-x86_64-python-mutagen mingw-w64-ucrt-x86_64-python-pip mingw-w64-ucrt-x86_64-python-pillow mingw-w64-ucrt-x86_64-python-cffi mingw-w64-ucrt-x86_64-python-aiosqlite mingw-w64-ucrt-x86_64-python-cryptography mingw-w64-ucrt-x86_64-python-platformdirs mingw-w64-ucrt-x86_64-python-tomli-w mingw-w64-ucrt-x86_64-python-websockets mingw-w64-ucrt-x86_64-gcc mingw-w64-ucrt-x86_64-rust mingw-w64-ucrt-x86_64-python-setuptools-rust make"

$env:PATH = "$ucrt\bin;$env:PATH"
$venv = "$root\build\venv"
if (-not (Test-Path "$venv\bin\python.exe")) {
    & "$ucrt\bin\python.exe" -m venv --system-site-packages $venv
}
$py = "$venv\bin\python.exe"
Write-Host "== Dependencias de Python"
& $py -m pip install --quiet telethon async-upnp-client pyaes rsa pystray pyinstaller segno
& $py -m pip install --quiet --no-deps "aioslsk>=1.7.3,<1.8"
# cryptg descifra lo que llega de Telegram: sin él, Telethon lo hace en Python puro (cientos de KB/s y el bucle
# asyncio bloqueado). No hay binarios para MSYS2: se compila con su Rust, sin aislamiento para usar ese setuptools-rust.
& $py -m pip install --quiet --no-deps --no-build-isolation cryptg
& $py -c "import cryptg"
if ($LASTEXITCODE -ne 0) { throw "No se pudo compilar o cargar cryptg" }
# setuptools conserva en build\lib los módulos ya borrados del código y se colarían en el paquete
Remove-Item -Recurse -Force "$root\build\lib", "$root\build\bdist.*", "$root\tgshare.egg-info" -ErrorAction SilentlyContinue
& $py -m pip install --quiet --no-deps --force-reinstall $root

Write-Host "== Credenciales de Telegram del build (opcional: -ApiFrom o TGSHARE_API_ID/TGSHARE_API_HASH)"
if ($ApiFrom) { & $py "$root\packaging\make_api_blob.py" $ApiFrom } else { & $py "$root\packaging\make_api_blob.py" }

Write-Host "== Iconos"
& $py "$root\packaging\make_icons.py"

Write-Host "== PyInstaller"
$dist = "$root\dist"
Push-Location "$root\packaging\windows"
& $py -m PyInstaller --noconfirm --distpath $dist --workpath "$root\build\pyinstaller" tgshare.spec
Pop-Location

$version = (& $py -c "from importlib.metadata import version; print(version('tgshare'))").Trim()
Write-Host "== Zip portable ($version)"
$zip = "$dist\ChiquiSeek-$version-win64.zip"
if (Test-Path $zip) { Remove-Item $zip }
Add-Type -AssemblyName System.IO.Compression.FileSystem
for ($i = 1; $i -le 5; $i++) {   # el antivirus puede tener bloqueados archivos recién creados
    try {
        [IO.Compression.ZipFile]::CreateFromDirectory("$dist\ChiquiSeek", $zip, [IO.Compression.CompressionLevel]::Optimal, $true)
        break
    } catch {
        if ($i -eq 5) { throw }
        if (Test-Path $zip) { Remove-Item $zip }
        Start-Sleep -Seconds 5
    }
}

$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
          "$env:ProgramFiles\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($iscc) {
    Write-Host "== Instalador (Inno Setup)"
    & $iscc "/DAppVersion=$version" "/DSourceDir=$dist\ChiquiSeek" "/DOutputDir=$dist" "$root\packaging\windows\tgshare.iss"
} else {
    Write-Host "Inno Setup no está instalado: se omite el instalador (winget install JRSoftware.InnoSetup)."
}
Write-Host "Listo: $dist"
