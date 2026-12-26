@echo off
rem Copia de seguridad de la base (carpeta respaldos) y de las fotos (carpeta datos\fotos).
cd /d "%~dp0"
if not exist respaldos mkdir respaldos
for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd_HHmm"') do set FECHA=%%i
docker compose exec -T db sh -c "pg_dump -U inventario_admin -Fc inventario -f /respaldos/inventario_%FECHA%.dump"
if errorlevel 1 (
  echo ERROR: no se pudo hacer la copia.
  pause
  exit /b 1
)
echo Copia creada: respaldos\inventario_%FECHA%.dump
rem Borra copias de la base con mas de 30 dias
forfiles /p respaldos /m *.dump /d -30 /c "cmd /c del @path" 2>nul
echo Recuerda copiar tambien las carpetas "respaldos" y "datos\fotos" fuera de este equipo.
