@echo off
chcp 65001 >nul
cd /d "%~dp0"
title GK-2B AI Agent Local Prototype

where py >nul 2>nul
if %errorlevel%==0 (
  py -3 -u run_local.py %*
) else (
  where python >nul 2>nul
  if %errorlevel%==0 (
    python -u run_local.py %*
  ) else (
    echo Python을 찾지 못했습니다.
    echo https://www.python.org/downloads/ 에서 Python 3.10 이상을 설치하고,
    echo 설치 화면에서 "Add python.exe to PATH"를 선택한 뒤 다시 실행하세요.
    pause
    exit /b 1
  )
)

if %errorlevel% neq 0 (
  echo.
  echo 실행 중 오류가 발생했습니다. 위 메시지를 확인하세요.
  pause
)
