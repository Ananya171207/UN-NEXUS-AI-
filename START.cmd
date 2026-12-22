@echo off
setlocal
pushd "%~dp0"
title UN NEXUS AI
where py >nul 2>&1
if errorlevel 1 goto python
py -3 -c "import sys;sys.exit(sys.version_info < (3,10))" >nul 2>&1
if errorlevel 1 goto python
py -3 start.py %*
goto finished
:python
python -c "import sys;sys.exit(sys.version_info < (3,10))" >nul 2>&1
if errorlevel 1 goto missing
python start.py %*
:finished
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" pause
popd
exit /b %RESULT%
:missing
echo Install Python 3.10 or newer with pip and enable Add Python to PATH.
echo Then run START.cmd again.
pause
popd
exit /b 1
