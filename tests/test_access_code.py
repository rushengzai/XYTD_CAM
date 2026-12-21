from __future__ import annotations

import json
import struct
import tempfile
import unittest
from pathlib import Path

from xytd_cam.core import access_code
from xytd_cam.core.access_code import (
    INSTALL_INTEGRITY_KEY,
    compute_install_integrity,
    is_verified_upgrade,
    verify_install_password,
)
from xytd_cam.core.gateway_client import INSTALL_CONFIG_NAME

_TEAM_CODE = "XYTD" + "135791"


def _write_minimal_pe(path: Path, size: int = 4096) -> None:
    data = bytearray(size)
    data[0:2] = b"MZ"
    pe_offset = 0x80
    struct.pack_into("<I", data, 0x3C, pe_offset)
    data[pe_offset:pe_offset + 4] = b"PE\x00\x00"
    path.write_bytes(bytes(data))


class AccessCodeTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.genesis = self.root / "genesis"
        (self.genesis / "sys").mkdir(parents=True)
        self.install_dir = self.root / "XYTD_CAM"

    def _write_config(self, payload: dict) -> None:
        self.install_dir.mkdir(parents=True, exist_ok=True)
        (self.install_dir / INSTALL_CONFIG_NAME).write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8",
        )

    def test_source_file_contains_no_plaintext_password(self):
        source = Path(access_code.__file__).read_text(encoding="utf-8")
        self.assertNotIn(_TEAM_CODE, source)
        self.assertIn("pbkdf2_hmac", source)
        self.assertIn("compare_digest", source)

    def test_first_install_password_verification(self):
        ok, msg = verify_install_password(_TEAM_CODE, self.install_dir)
        self.assertTrue(ok, msg)
        ok_trim, _ = verify_install_password(f"  {_TEAM_CODE}  ", self.install_dir)
        self.assertTrue(ok_trim)

        for bad in ("", "   ", None):
            ok_empty, msg_empty = verify_install_password(bad, self.install_dir)
            self.assertFalse(ok_empty)
            self.assertIn("需要口令", msg_empty)

        for wrong in ("wrong", _TEAM_CODE.lower(), _TEAM_CODE + "0"):
            ok_wrong, msg_wrong = verify_install_password(wrong, self.install_dir)
            self.assertFalse(ok_wrong)
            self.assertIn("不正确", msg_wrong)

    def test_verified_integrity_upgrade_skips_password_and_detects_tampering(self):
        self.install_dir.mkdir()
        (self.install_dir / "XYTD_Dock.exe").write_bytes(b"dock-bytes")
        (self.install_dir / "XYTD_Runner.exe").write_bytes(b"runner-bytes")
        (self.install_dir / "_internal").mkdir()
        sig = compute_install_integrity(self.install_dir, "V2.9", self.genesis.as_posix())
        self._write_config({
            "version": "V2.9",
            "genesis_dir": self.genesis.as_posix(),
            INSTALL_INTEGRITY_KEY: sig,
        })
        self.assertTrue(is_verified_upgrade(self.install_dir))
        ok, msg = verify_install_password("", self.install_dir)
        self.assertTrue(ok, msg)
        self.assertIn("升级", msg)

        # 篡改文件大小或版本号后验签必须失败（即使放了合法 PE 也不能回退绕过）
        _write_minimal_pe(self.install_dir / "XYTD_Dock.exe")
        self.assertFalse(is_verified_upgrade(self.install_dir))

        self._write_config({
            "version": "V2.9",
            "genesis_dir": self.genesis.as_posix(),
            INSTALL_INTEGRITY_KEY: "0" * 64,
        })
        self.assertFalse(is_verified_upgrade(self.install_dir))

    def test_legacy_upgrade_requires_valid_pe_internal_dir_and_config(self):
        self.install_dir.mkdir()
        _write_minimal_pe(self.install_dir / "XYTD_Dock.exe")
        (self.install_dir / "_internal").mkdir()
        self._write_config({
            "version": "V2.8",
            "genesis_dir": self.genesis.as_posix(),
        })
        self.assertTrue(is_verified_upgrade(self.install_dir))
        ok, _ = verify_install_password("", self.install_dir)
        self.assertTrue(ok)

    def test_blocks_zero_byte_fake_dock_exe_bypass(self):
        self.install_dir.mkdir()
        (self.install_dir / "XYTD_Dock.exe").write_bytes(b"")
        (self.install_dir / "_internal").mkdir()
        self._write_config({
            "version": "V2.8",
            "genesis_dir": self.genesis.as_posix(),
        })
        self.assertFalse(is_verified_upgrade(self.install_dir))
        ok, _ = verify_install_password("", self.install_dir)
        self.assertFalse(ok)

    def test_blocks_non_pe_and_undersized_fake_dock_exe_and_missing_internal(self):
        self.install_dir.mkdir()
        (self.install_dir / "_internal").mkdir()
        self._write_config({
            "version": "V2.8",
            "genesis_dir": self.genesis.as_posix(),
        })
        # 非 PE 垃圾字节（>= 4096）
        (self.install_dir / "XYTD_Dock.exe").write_bytes(b"X" * 8192)
        self.assertFalse(is_verified_upgrade(self.install_dir))
        # 小于 4096 字节的伪 PE
        _write_minimal_pe(self.install_dir / "XYTD_Dock.exe", size=512)
        self.assertFalse(is_verified_upgrade(self.install_dir))
        # 有效 PE 但缺少 _internal 目录
        _write_minimal_pe(self.install_dir / "XYTD_Dock.exe", size=4096)
        (self.install_dir / "_internal").rmdir()
        self.assertFalse(is_verified_upgrade(self.install_dir))

    def test_blocks_forged_or_corrupt_install_config_json(self):
        self.install_dir.mkdir()
        _write_minimal_pe(self.install_dir / "XYTD_Dock.exe")
        (self.install_dir / "_internal").mkdir()
        # 无 install_config.json
        self.assertFalse(is_verified_upgrade(self.install_dir))

        invalid_payloads = (
            "{bad json",
            "[]",
            json.dumps({"version": "", "genesis_dir": self.genesis.as_posix()}),
            json.dumps({"version": "V2.8", "genesis_dir": ""}),
            json.dumps({"version": "V2.8", "genesis_dir": "relative/genesis"}),
            json.dumps({"version": "V2.8", "genesis_dir": (self.root / "missing").as_posix()}),
            json.dumps({"version": "V2.8", "genesis_dir": self.genesis.as_posix(), INSTALL_INTEGRITY_KEY: ""}),
            json.dumps({"version": "V2.8", "genesis_dir": self.genesis.as_posix(), INSTALL_INTEGRITY_KEY: "forged"}),
        )
        for text in invalid_payloads:
            with self.subTest(text=text):
                (self.install_dir / INSTALL_CONFIG_NAME).write_text(text, encoding="utf-8")
                self.assertFalse(is_verified_upgrade(self.install_dir))
