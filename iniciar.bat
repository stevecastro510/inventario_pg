@echo off
cd /d "%~dp0"
if not exist .env (
  echo Falta el archivo .env. Copia .env.example como .env y cambia las claves.
  pause
  exit /b 1
)
docker compose up -d --build
echo.
echo Inventario en http://localhost:8000
pause
