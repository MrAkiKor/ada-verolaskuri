@echo off
chcp 65001 >nul
py -3 "%~dp0hae_palkkiot.py" %*
if errorlevel 1 (
  echo.
  echo Ajo keskeytyi. Jos komento "py" puuttuu, asenna Python 3 osoitteesta https://www.python.org/
  exit /b 1
)
