@echo off
title Reverse Collapse 修改器
cd /d "%~dp0"

set "PYW="
if exist "D:\python\pythonw.exe" set "PYW=D:\python\pythonw.exe"
if exist "%LOCALAPPDATA%\Programs\Python\Python313\pythonw.exe" set "PYW=%LOCALAPPDATA%\Programs\Python\Python313\pythonw.exe"
if exist "%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe" set "PYW=%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe"
if not defined PYW set "PYW=pythonw"

tasklist /FI "IMAGENAME eq ReverseCollapse.exe" 2>nul | find /i "ReverseCollapse.exe" >nul
if errorlevel 1 echo   提示：游戏还没启动，请先打开游戏再运行本修改器。

start "" "%PYW%" "src\trainer_gui.py"
exit /b 0
