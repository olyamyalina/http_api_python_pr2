@echo off
setlocal
cd /d "%~dp0.."
.venv\Scripts\python.exe scripts/check_style.py
if errorlevel 1 exit /b %errorlevel%
.venv\Scripts\python.exe -m coverage erase
if errorlevel 1 exit /b %errorlevel%
.venv\Scripts\python.exe -m coverage run -m pytest tests -q
if errorlevel 1 exit /b %errorlevel%
.venv\Scripts\python.exe -m coverage combine
if errorlevel 1 exit /b %errorlevel%
.venv\Scripts\python.exe -m coverage report --fail-under=100
if errorlevel 1 exit /b %errorlevel%
.venv\Scripts\python.exe -m coverage html -d output/coverage
.venv\Scripts\python.exe -m coverage json -o output/coverage.json
