@echo off
setlocal EnableExtensions DisableDelayedExpansion
for %%I in ("%~dp0..") do set "REPO=%%~fI"
pushd "%REPO%" || exit /b 1

set "RUNNER=%REPO%\dist\XYTD_Runner\XYTD_Runner.exe"
set "SRC_POSIX=%REPO%\src"
set "SRC_POSIX=%SRC_POSIX:\=/%"
set "VENV_PY=%~dp0..\.venv312\Scripts\python.exe"

set "PYTHONPATH=%REPO%\src"
set "XYTD_DEV_SRC=%SRC_POSIX%"
set "XYTD_RUNNER_EXE=%RUNNER%"
if exist "%VENV_PY%" (
    "%VENV_PY%" -m xytd_cam.app_dock
) else (
    py -3.12 -m xytd_cam.app_dock
)
set "DOCK_EXIT=%ERRORLEVEL%"
popd
exit /b %DOCK_EXIT%
