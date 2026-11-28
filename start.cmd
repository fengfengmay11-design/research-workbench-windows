@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>&1
if errorlevel 1 goto python
py -3 -X utf8 workbench.py
goto done
:python
python -X utf8 workbench.py
:done
if errorlevel 1 pause

