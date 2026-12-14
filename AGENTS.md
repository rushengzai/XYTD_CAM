# XYTD_CAM

- Runtime: 64-bit Python 3.8 (`py -3.8`, `requirements.txt`).
- Host boundary: never modify `C:\genesis\e105\`; keep repo and install paths ASCII without spaces; declare `wintypes.HWND` for Win32 `ctypes`.
- Gate: `$env:PYTHONPATH="src"; py -3.8 -m unittest discover -s tests` and `py -3.8 scripts/check_release.py` (`--check-dist` on release).
