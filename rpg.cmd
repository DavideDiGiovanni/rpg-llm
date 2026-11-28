@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
where py.exe >nul 2>&1
if errorlevel 1 (
    python.exe rpg_windows.py %*
) else (
    py.exe -3 rpg_windows.py %*
)
set "RPG_EXIT=%errorlevel%"
popd
if not "%RPG_EXIT%"=="0" (
    echo RPG LLM could not start. Check the message above and make sure Python 3.14 is installed.
    pause
)
exit /b %RPG_EXIT%
