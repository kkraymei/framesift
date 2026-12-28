@echo off
chcp 65001 >nul
rem 把照片或文件夹拖到本文件上，在原图旁边生成 HEIC
setlocal
set "ROOT=%~dp0.."
set "PY=%ROOT%\.runtime\python\python.exe"
if not exist "%PY%" set "PY=%ROOT%\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
set "PYTHONPATH=%ROOT%\src;%PYTHONPATH%"
"%PY%" -m frameshift.heic -r %*
echo.
pause
