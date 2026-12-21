@echo off
chcp 65001 >nul
title 《十万个为什么》1980年代版 · 有声书一键生成工具
cd /d "%~dp0"

set "PYCMD="
where py >nul 2>&1 && py -3 --version >nul 2>&1 && set "PYCMD=py -3"
if not defined PYCMD (
    where python3 >nul 2>&1 && python3 --version >nul 2>&1 && set "PYCMD=python3"
)
if not defined PYCMD (
    where python >nul 2>&1 && python --version >nul 2>&1 && set "PYCMD=python"
)

if not defined PYCMD (
    echo ========================================================
    echo   未检测到 Python，请先花 1 分钟安装 Python 3
    echo ========================================================
    echo.
    echo 1. 打开官网下载：https://www.python.org/downloads/
    echo 2. 安装时务必勾选底部的「Add python.exe to PATH」
    echo 3. 安装完成后重新双击本文件即可！
    echo.
    set /p OPENPY="是否现在用浏览器打开 Python 下载页？(回车=打开，输入 n 跳过): "
    if /i not "%OPENPY%"=="n" start "" "https://www.python.org/downloads/"
    pause
    exit /b 1
)

%PYCMD% "tools\export_audio.py"
echo.
pause
