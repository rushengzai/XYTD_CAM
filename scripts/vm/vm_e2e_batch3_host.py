"""V3.72 断网 VM 验收。由管理员启动，证据根目录必须在仓库外且为空。"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from xytd_cam.contracts.tools import APP_VERSION


MANIFEST = Path(r"D:\XYTD_TEST_VM\XYTD-AUTO-W10\vm_manifest.json")
VM_ID = "5b91a689-3686-4ec3-ac00-fbc03fd17730"
RUNNER = Path.home() / ".gemini/config/skills/xytd-cam-vm-runner/scripts/run_vm_job.ps1"
CHECK = Path.home() / ".gemini/config/skills/hyperv-isolated-testing/scripts/check_guest.ps1"
POWERSHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
RUNS = {"install": ("verify_install",), "genesis": ("s01_genesis",), "dpi": ("dpi125", "dpi150", "dpi200")}
RUNS["all"] = sum(RUNS.values(), ())


def summarize(phases: str, reports: dict, final: dict, warnings: list[str]) -> dict:
    ok = (set(reports) == set(RUNS[phases]) and all(r.get("ok") is True for r in reports.values())
          and final.get("State") == "Off" and final.get("NICs") == 0
          and final.get("TestVhd") is True and final.get("LogPixels") == 96 and not warnings)
    return dict(ok=ok, phases=phases, reports=reports, final=final, warnings=warnings)


ADMIN = r"""
$ErrorActionPreference = 'Stop'
$dir = 'C:\xytd_run\b3_admin'
$pw = Join-Path $dir '.pw'
$out = 'C:\xytd_run\b3_admin_report.json'
$bindings = 'C:\genesis\sys\bindings'
$backup = 'C:\genesis\sys\bindings.xytd.bak'
$csh = 'C:\genesis\sys\scripts\xytd_dock.csh'
$r = [ordered]@{ok=$false; stage='initial'; sha256=@{}}
function Get-Digest($path) { $s = [IO.File]::OpenRead($path); try { [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($s)).Replace('-','').ToLowerInvariant() } finally { $s.Dispose() } }
function Confirm-Step($key, $passed) {
    $r[$key] = [bool]$passed
    if (!$passed) { throw $key }
}
function Invoke-Setup($stage, $expected, $extra='') {
    $r.stage = $stage
    $options = '--silent --install-dir C:\XYTD_CAM --genesis-dir C:\genesis ' + $extra
    $p = Start-Process -FilePath "$dir\Setup.exe" -ArgumentList $options -WindowStyle Hidden -Wait -PassThru
    if ($p.ExitCode -ne $expected) { throw $stage }
    if ($expected -eq 1) {
        if ((Test-Path C:\XYTD_CAM\XYTD_Dock.exe) -or (Test-Path $backup) -or (Test-Path $csh) -or
            (Get-Digest $bindings) -ne $r.original_sha256) { throw $stage }
    } elseif ($extra -ne '--uninstall') {
        $cfg = Get-Content C:\XYTD_CAM\install_config.json -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($cfg.version -ne '@VERSION@' -or !(Test-Path $csh) -or !(Test-Path C:\XYTD_CAM\XYTD_Runner.exe) -or
            !(Test-Path C:\XYTD_CAM\XYTD_Dock.exe) -or (Get-Digest $backup) -ne $r.original_sha256 -or
            (Get-Digest $bindings) -eq $r.original_sha256) { throw $stage }
    }
    $r[$stage] = $true
}
try {
    if (![Security.Principal.WindowsIdentity]::GetCurrent().IsSystem) { throw 'identity' }
    if (!(Test-Path C:\XYTD_CAM) -and (Test-Path $backup)) {
        Copy-Item -LiteralPath $backup -Destination $bindings -Force
        Remove-Item -LiteralPath $backup -Force
        if (Test-Path $csh) { Remove-Item -LiteralPath $csh -Force }
        $r.clone_residue_restored = $true
    }
    if ((Test-Path $backup) -or (Test-Path $csh) -or (Test-Path C:\XYTD_CAM)) { throw 'not clean' }
    $r.original_sha256 = Get-Digest $bindings
    $secret = [IO.File]::ReadAllText($pw)
    if (!$secret) { throw 'missing input' }
    # Follow CommandLineToArgvW quoting rules, including trailing backslashes.
    $quoted = '--password "' + (($secret -replace '(\\*)"', '$1$1\"') -replace '(\\+)$', '$1$1') + '"'
    Invoke-Setup empty_rejected 1
    Invoke-Setup wrong_rejected 1 ('--password ' + [guid]::NewGuid().ToString('N'))
    Invoke-Setup installed 0 $quoted
    Invoke-Setup upgraded 0
    $r.backup_sha256 = Get-Digest $backup
    Confirm-Step backup_verified ($r.original_sha256 -eq $r.backup_sha256)
    Invoke-Setup uninstalled 0 '--uninstall'
    $r.restored_sha256 = Get-Digest $bindings
    Confirm-Step restored ($r.original_sha256 -eq $r.restored_sha256 -and !(Test-Path $csh))
    Confirm-Step directory_empty (!(Test-Path C:\XYTD_CAM) -or
        @(Get-ChildItem -LiteralPath C:\XYTD_CAM -Force).Count -eq 0)
    Invoke-Setup reinstalled 0 $quoted
    $r.stage = 'inventory'
    $files = @(Get-ChildItem C:\XYTD_CAM -Recurse -File -Force) + @(Get-Item $bindings,$csh)
    foreach ($file in $files) { $r.sha256[$file.FullName] = Get-Digest $file.FullName }
    $r.stage = 'complete'
} catch {
    $r.failed = $r.stage
    $r.reason = $_.Exception.Message
} finally {
    $secret = $quoted = $null
    try {
        [IO.File]::WriteAllBytes($pw, [byte[]]::new((Get-Item -LiteralPath $pw -Force).Length))
        Remove-Item -LiteralPath $pw -Force
        $r.password_removed = !(Test-Path -LiteralPath $pw)
    } finally {
        sc.exe delete XytdB3InstallOnce | Out-Null
        $deleted = $LASTEXITCODE -eq 0
        for ($i=0; $i -lt 30 -and (Test-Path HKLM:\SYSTEM\CurrentControlSet\Services\XytdB3InstallOnce); $i++) {
            Start-Sleep -Milliseconds 500
        }
        $r.service_removed = $deleted -and !(Test-Path HKLM:\SYSTEM\CurrentControlSet\Services\XytdB3InstallOnce)
        Set-Location C:\
        Remove-Item -LiteralPath $dir -Recurse -Force
        $r.ok = $r.stage -eq 'complete' -and $r.password_removed -and $r.service_removed -and !(Test-Path $dir)
        $r | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath "$out.tmp" -Encoding UTF8
        Move-Item -LiteralPath "$out.tmp" -Destination $out
    }
}
"""


def admin_script() -> str:
    return ADMIN.replace("@VERSION@", APP_VERSION)


# Only the PowerShell source is encoded in argv. All dynamic inputs use an anonymous stdin pipe.
PREFLIGHT = r"""
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$req = [Console]::In.ReadToEnd() | ConvertFrom-Json
$manifest = $req.manifest
$m = Get-Content -LiteralPath $manifest -Raw -Encoding UTF8 | ConvertFrom-Json
$vmDir = Split-Path -Parent $manifest
function Test-LabState {
    if ($m.vm_id -ne $req.id -or $m.vm_name -cne 'XYTD-AUTO-W10' -or $m.vm_dir -ne $vmDir -or
        $m.disk_chain.Count -ne 2 -or $m.disk_chain[0] -ne $m.active_disk -or
        $m.disk_chain[1] -ne $m.base_vhdx -or $m.base_vhdx -ne "$vmDir\XYTD-AUTO-W10.vhdx" -or
        (Split-Path $m.active_disk -Parent) -ne $vmDir -or
        (Split-Path $m.active_disk -Leaf) -notlike 'XYTD-AUTO-W10_work_*.vhdx' -or
        !(Get-Item -LiteralPath $m.base_vhdx).IsReadOnly) { throw 'Invalid isolated disk identity' }
    $check = & $req.check -Id $m.vm_id -Name $m.vm_name -ExpectedState Off -ExpectedChain $m.disk_chain -ExpectedDiskIds $m.disk_ids
    $vm = Get-VM -Id $m.vm_id
    $nics = [int]$check.AttachedNetworkAdapters
    if ($nics -or @(Get-VMSnapshot -VM $vm).Count -or !$check.TestVhdPassed) { throw 'Lab isolation failed' }
    @{State=$check.State; NICs=$nics; TestVhd=$check.TestVhdPassed; disk=$m.active_disk}
}
$state = Test-LabState
"""

# Equivalent to -ResetToBaseline before staging. Never reset a second time inside run_vm_job.ps1.
RESET = r"""
$old = $m.active_disk
$next = Join-Path $vmDir ('XYTD-AUTO-W10_work_' + [guid]::NewGuid().ToString('N') + '.vhdx')
$hdd = Get-VMHardDiskDrive -VM (Get-VM -Id $m.vm_id)
$null = New-VHD -Path $next -ParentPath $m.base_vhdx -Differencing
$tmp = "$next.json"
try {
    Set-VMHardDiskDrive -VMHardDiskDrive $hdd -Path $next
    $m.active_disk = $next
    $m.disk_chain = @($next, $m.base_vhdx)
    $m.disk_ids = @($m.disk_chain | ForEach-Object { (Get-VHD -Path $_).DiskIdentifier.ToString() })
    $state = Test-LabState
    $m | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $tmp -Encoding UTF8
    [IO.File]::Replace($tmp, $manifest, "$next.previous.json")
} catch {
    Set-VMHardDiskDrive -VMHardDiskDrive (Get-VMHardDiskDrive -VM (Get-VM -Id $m.vm_id)) -Path $old
    throw
}
$state.previous_disk = $old
"""

MOUNT = r"""
$mount = Join-Path $vmDir ('mnt_b3_' + [guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $mount
$part = $image = $null
try {
    $image = Mount-VHD -Path $m.active_disk -NoDriveLetter -PassThru
    $disk = $image | Get-Disk
    $os = Get-Partition -DiskNumber $disk.Number | Where-Object {
        $_.Size -gt 1GB -and (Get-Volume -Partition $_ -ErrorAction SilentlyContinue).FileSystem -eq 'NTFS'
    } | Sort-Object Size -Descending | Select-Object -First 1
    Add-PartitionAccessPath -DiskNumber $os.DiskNumber -PartitionNumber $os.PartitionNumber -AccessPath $mount
    $part = $os
    $hive = 'XYTD_B3_' + [guid]::NewGuid().ToString('N')
    $file = if ($req.op -eq 'dpi') { 'Users\S01Lab\NTUSER.DAT' } else { 'Windows\System32\config\SYSTEM' }
    foreach ($relative in @($file, 'xytd_run')) {
        $path = $mount
        foreach ($segment in $relative.Split('\')) {
            $path = Join-Path $path $segment
            if ((Get-Item -LiteralPath $path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw 'Unexpected reparse point'
            }
        }
    }
    reg.exe load "HKLM\$hive" "$mount\$file" | Out-Null
    if ($LASTEXITCODE) { throw 'Cannot load guest hive' }
    try {
        $root = [Microsoft.Win32.Registry]::LocalMachine.OpenSubKey($hive, $true)
        try { Invoke-OfflineAction } finally { $root.Dispose() }
    } finally {
        for ($i=0; $i -lt 5; $i++) {
            reg.exe unload "HKLM\$hive" | Out-Null
            if (!$LASTEXITCODE) { break }
            Start-Sleep -Milliseconds 500
        }
        if ($LASTEXITCODE) { throw 'Guest hive still loaded' }
    }
} finally {
    try {
        if ($part) {
            Remove-PartitionAccessPath -DiskNumber $part.DiskNumber -PartitionNumber $part.PartitionNumber -AccessPath $mount
        }
    } finally {
        if ($image) { Dismount-VHD -Path $m.active_disk }
        [IO.Directory]::Delete($mount)
    }
}
"""

OFFLINE = r"""
function Set-GuestDpi {
    $desktop = $root.OpenSubKey('Control Panel\Desktop', $true)
    try {
        $desktop.SetValue('LogPixels', [int]$req.dpi, 'DWord')
        $desktop.SetValue('Win8DpiScaling', 1, 'DWord')
        $desktop.Flush()
        $state.LogPixels = $desktop.GetValue('LogPixels')
        if ($state.LogPixels -ne $req.dpi -or $desktop.GetValue('Win8DpiScaling') -ne 1) { throw 'DPI mismatch' }
    } finally { $desktop.Dispose() }
}
function Install-AdminPhase {
    if ((Test-Path -LiteralPath $admin) -or $services.GetSubKeyNames() -contains $service) { throw 'Stale staging' }
    $report = "$mount\xytd_run\b3_admin_report.json"
    foreach ($old in @($report, "$report.tmp")) {
        if (Test-Path -LiteralPath $old) { [IO.File]::Delete($old) }
    }
    $acl = [Security.AccessControl.DirectorySecurity]::new()
    $acl.SetSecurityDescriptorSddlForm('D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)')
    $null = [IO.Directory]::CreateDirectory($admin, $acl)
    [IO.File]::Copy($req.setup, "$admin\Setup.exe")
    $fs = [IO.File]::OpenRead("$admin\Setup.exe"); try { $h = [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($fs)).Replace('-','').ToLowerInvariant() } finally { $fs.Dispose() }
    if ($h -ne $req.sha256) { throw 'Setup digest mismatch' }
    [IO.File]::WriteAllText("$admin\admin_phase.ps1", $req.script, [Text.Encoding]::UTF8)
    [IO.File]::WriteAllText("$admin\.pw", $req.secret, [Text.UTF8Encoding]::new($false))
    $req.secret = $null
    $key = $services.CreateSubKey($service)
    try {
        $cmd = 'C:\Windows\System32\cmd.exe /c start "" /min powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\xytd_run\b3_admin\admin_phase.ps1'
        $key.SetValue('ImagePath', $cmd, 'ExpandString')
        $key.SetValue('ObjectName', 'LocalSystem')
        $key.SetValue('Type', 16, 'DWord')
        $key.SetValue('ErrorControl', 1, 'DWord')
        $key.SetValue('Start', 2, 'DWord')
    } finally { $key.Dispose() }
}
function Confirm-AdminCleanup {
    $state.warnings = @()
    if ($services.GetSubKeyNames() -contains $service) {
        $state.warnings += 'Residual XytdB3InstallOnce removed offline'
        $services.DeleteSubKeyTree($service)
    }
    if (Test-Path -LiteralPath $admin) {
        if ((Get-Item -LiteralPath $admin -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Unexpected staging link'
        }
        $state.warnings += 'Residual b3_admin removed offline'
        foreach ($item in (Get-ChildItem -LiteralPath $admin -Force)) {
            if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
                $item.Name -notin @('.pw', 'admin_phase.ps1', 'Setup.exe')) { throw 'Unexpected staging contents' }
            if ($item.Name -eq '.pw') { [IO.File]::WriteAllBytes($item.FullName, [byte[]]::new($item.Length)) }
            [IO.File]::Delete($item.FullName)
        }
        [IO.Directory]::Delete($admin)
    }
    if ((Test-Path -LiteralPath $admin) -or $services.GetSubKeyNames() -contains $service) { throw 'Cleanup failed' }
}
function Invoke-OfflineAction {
    if ($req.op -eq 'dpi') { Set-GuestDpi; return }
    $select = $root.OpenSubKey('Select')
    try { $current = [int]$select.GetValue('Current') } finally { $select.Dispose() }
    if ($current -lt 1) { throw 'No Current control set' }
    $services = $root.OpenSubKey(('ControlSet{0:D3}\Services' -f $current), $true)
    $service = 'XytdB3InstallOnce'
    $admin = "$mount\xytd_run\b3_admin"
    try {
        if ($req.op -eq 'stage') { Install-AdminPhase }
        elseif ($req.op -eq 'clean') { Confirm-AdminCleanup }
        else { throw 'Unsupported offline operation' }
    } finally { $services.Dispose() }
}
"""


def offline(op, **fields):
    source = PREFLIGHT
    if op == "reset":
        source += RESET
    elif op != "check":
        source += OFFLINE + MOUNT
    source += "\n$state | ConvertTo-Json -Compress\n"
    encoded = base64.b64encode(source.encode("utf-16le")).decode("ascii")
    data = dict(op=op, manifest=str(MANIFEST), id=VM_ID, check=str(CHECK), **fields)
    result = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                            "-EncodedCommand", encoded],
                            input=json.dumps(data, ensure_ascii=True).encode("ascii"), capture_output=True)
    if result.returncode:
        # Native diagnostics may echo invocation data. Never persist stderr or input.
        raise RuntimeError(f"离线操作 {op} 失败，PowerShell rc={result.returncode}")
    return json.loads(result.stdout.decode("utf-8-sig"))


def stage_payload(dest, setup):
    dest.mkdir()
    for name in ("vm_e2e_batch3.py", "vm_e2e_harness.py"):
        shutil.copy2(ROOT / "scripts/vm" / name, dest / name)
    shutil.copy2(setup, dest / "Setup.exe")
    shutil.copytree(ROOT / "src/xytd_cam", dest / "src/xytd_cam", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for name, command in {
        "runner": "C:/XYTD_CAM/XYTD_Runner.exe",
        "fixture": "C:/xytd_py312/python.exe C:/xytd_run/current/payload/vm_e2e_batch3.py --guest-fixture",
    }.items():
        (dest / f"{name}_entry.csh").write_bytes(f"#!/bin/csh -f\n{command} $argv\n".encode("ascii"))


def run_guest(root: Path, name: str) -> dict:
    out = root / name
    phase, scale = ("dpi_check", int(name[3:])) if name.startswith("dpi") else (name, 100)
    entry = rf"& C:\xytd_py312\python.exe C:\xytd_run\current\payload\vm_e2e_batch3.py --phase {phase}"
    if scale != 100:
        entry += f" --scale {scale}"
    command = [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
               "-File", str(RUNNER), "-Mode", "script",
               "-ManifestPath", str(MANIFEST), "-CheckGuestScript", str(CHECK), "-PayloadDir", str(root / "payload"),
               "-EntryCommand", entry, "-OutDir", str(out), "-TimeoutSeconds", "1200"]
    if phase == "s01_genesis":
        command += ["-StartGenesis", "-CaptureFinalScreenshot"]
    offline("check")
    rc = subprocess.run(command).returncode
    result = {"ok": False, "rc": rc, "out": str(out)}
    for key, file in (("host", "host_receipt.json"), ("guest", "report.json")):
        path = out / file
        if path.is_file():
            result[key] = json.loads(path.read_text(encoding="utf-8-sig"))
    host, guest = result.get("host", {}), result.get("guest", {})
    done = host.get("guest_done") or {}
    result["ok"] = (rc == 0 and host.get("exit_code") == 0 and host.get("vm_id") == VM_ID
                    and host.get("start_genesis") is (phase == "s01_genesis") and bool(host.get("run_id"))
                    and done.get("exit_code") == 0 and done.get("session_id") == 1 and done.get("user") == "S01Lab"
                    and guest.get("phase") == phase and guest.get("scale") == scale and guest.get("ok") is True)
    return result


def orchestrate(root, phases, reset, secret):
    reports, final, warnings, baseline = {}, {}, [], {}
    payload = root / "payload/Setup.exe"
    with payload.open("rb") as stream:
        sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
    try:
        baseline = offline("reset" if reset else "check")
        for name in RUNS[phases]:
            if name == "verify_install":
                try:
                    offline("stage", setup=str(payload), sha256=sha256, script=admin_script(), secret=secret)
                    reports[name] = run_guest(root, name)
                finally:
                    warnings.extend(offline("clean")["warnings"])
            else:
                if name.startswith("dpi"):
                    offline("dpi", dpi=int(name[3:]) * 96 // 100)
                reports[name] = run_guest(root, name)
            if not reports[name]["ok"] or warnings:
                break
    except (OSError, ValueError, RuntimeError) as exc:
        warnings.append(str(exc))
    finally:
        if baseline:
            try:
                final["LogPixels"] = offline("dpi", dpi=96)["LogPixels"]
            except (OSError, ValueError, RuntimeError) as exc:
                warnings.append(f"还原 DPI 失败 {exc}")
        try:
            final.update(offline("check"))
        except (OSError, ValueError, RuntimeError) as exc:
            warnings.append(f"最终核验失败 {exc}")
        result = summarize(phases, reports, final, warnings)
        result.update(version=APP_VERSION, setup_sha256=sha256, baseline=baseline, reset_baseline=reset)
        (root / "batch3_summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if result["ok"] else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-root", type=Path, required=True)
    parser.add_argument("--setup-exe", type=Path, default=ROOT / f"dist/XYTD_CAM_Setup_{APP_VERSION}.exe")
    parser.add_argument("--password-env", default="XYTD_INSTALL_PASSWORD")
    parser.add_argument("--reset-baseline", action="store_true")
    parser.add_argument("--phases", choices=RUNS, default="all")
    args = parser.parse_args(argv)
    secret = os.environ.pop(args.password_env, "")
    if not secret:
        parser.error("未设置安装口令环境变量或内容为空")
    if args.reset_baseline and "verify_install" not in RUNS[args.phases]:
        parser.error("--reset-baseline 仅适用于 all 或 install")
    root = args.out_root.resolve()
    if root.is_relative_to(ROOT) or root.is_relative_to(MANIFEST.parent) or (root.exists() and any(root.iterdir())):
        parser.error("请使用仓库及 VM 磁盘目录之外的全新证据目录")
    for source in (RUNNER, MANIFEST, CHECK, args.setup_exe):
        if not source.is_file() or not source.stat().st_size:
            parser.error(f"缺少输入文件 {source}")
    root.mkdir(parents=True, exist_ok=True)
    stage_payload(root / "payload", args.setup_exe)
    return orchestrate(root, args.phases, args.reset_baseline, secret)


if __name__ == "__main__":
    raise SystemExit(main())
