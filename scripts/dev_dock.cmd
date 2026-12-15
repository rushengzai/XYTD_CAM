@echo off
setlocal EnableExtensions DisableDelayedExpansion
for %%I in ("%~dp0..") do set "REPO=%%~fI"
pushd "%REPO%" || exit /b 1

set "RUNNER=%REPO%\dist\XYTD_Runner\XYTD_Runner.exe"
set "SRC_POSIX=%REPO%\src"
set "SRC_POSIX=%SRC_POSIX:\=/%"

if exist "%RUNNER%" (
    "%RUNNER%" --dev-src "%SRC_POSIX%" --self-check >nul 2>&1 && goto launch
)

py -3.8 scripts\build_installer.py --target runner || goto failed
"%RUNNER%" --dev-src "%SRC_POSIX%" --self-check || goto failed

:launch
set "PYTHONPATH=%REPO%\src"
set "XYTD_DEV_SRC=%SRC_POSIX%"
set "XYTD_RUNNER_EXE=%RUNNER%"
py -3.8 -m xytd_cam.app_dock
set "DOCK_EXIT=%ERRORLEVEL%"
popd
exit /b %DOCK_EXIT%

:failed
echo Runner build or source self-check failed. 1>&2
pause
popd
exit /b 1
