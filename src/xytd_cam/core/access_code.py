"""安装口令校验与「首次安装 / 有效升级」两级判定。

首次安装必须提供有效团队口令；口令仅以随机盐 + PBKDF2-HMAC-SHA256 摘要形式保存，
校验使用 ``hmac.compare_digest`` 避免时序侧信道。升级判定支持完整性签名验签，
并向后兼容旧版合法安装目录（PE 头 + 共享运行库双重校验），防止空文件或伪造配置绕过。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import struct
from pathlib import Path
from typing import Optional, Tuple, cast

from xytd_cam.core.gateway_client import INSTALL_CONFIG_NAME

_PBKDF2_ITERATIONS = 200_000
_PASSWORD_SALT = bytes.fromhex("1429a5171bb4eb3b114ef88a8d8d6ac2")
_PASSWORD_HASH = "17953bc6019182a395a93aee6f15935cadf2751a0fa3765aa16e3fe470d77c85"
_INTEGRITY_KEY = hashlib.sha256(
    b"xytd-install-integrity-v1:" + bytes.fromhex(_PASSWORD_HASH)
).digest()

_DOCK_EXE = "XYTD_Dock.exe"
_RUNNER_EXE = "XYTD_Runner.exe"
_INTERNAL_DIR = "_internal"
_MIN_PE_SIZE = 4096
INSTALL_INTEGRITY_KEY = "install_integrity"


def _is_valid_pe_file(path: Path) -> bool:
    """检查文件是否为有效 Windows PE 可执行文件（MZ + PE\\x00\\x00 且大小 >= 4096 字节）。"""
    try:
        if path.is_symlink() or not path.is_file():
            return False
        size = path.stat().st_size
        if size < _MIN_PE_SIZE:
            return False
        with path.open("rb") as stream:
            header = stream.read(0x40)
            if len(header) < 0x40 or header[:2] != b"MZ":
                return False
            pe_offset = struct.unpack_from("<I", header, 0x3C)[0]
            if pe_offset < 0x40 or pe_offset + 4 > size:
                return False
            stream.seek(pe_offset)
            return stream.read(4) == b"PE\x00\x00"
    except OSError:
        return False


def _validated_genesis_dir(raw: object) -> Optional[Path]:
    """验证 install_config.json 中的 genesis_dir 为有效 Genesis 根目录。"""
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text or not text.isascii() or any(ch in text for ch in ("\x00", "\r", "\n")):
        return None
    try:
        path = Path(text)
        if not path.is_absolute():
            return None
        resolved = path.resolve()
        if not (resolved / "sys").is_dir():
            return None
        return resolved
    except (OSError, RuntimeError, ValueError):
        return None


def compute_install_integrity(install_dir: Path, version: str, genesis_dir: str) -> str:
    """基于 version、genesis_dir 与关键部署文件元信息生成 HMAC-SHA256 完整性签名。"""
    ver = version.strip() if isinstance(version, str) else ""
    root = _validated_genesis_dir(genesis_dir)
    if not ver or root is None:
        raise ValueError("版本或 Genesis 目录无效，无法生成安装完整性标记。")
    directory = Path(install_dir)
    dock = directory / _DOCK_EXE
    runner = directory / _RUNNER_EXE
    internal = directory / _INTERNAL_DIR
    if (dock.is_symlink() or not dock.is_file()
            or runner.is_symlink() or not runner.is_file()
            or internal.is_symlink() or not internal.is_dir()):
        raise ValueError("安装目录缺少关键部署文件，无法生成安装完整性标记。")
    dock_size = dock.stat().st_size
    runner_size = runner.stat().st_size
    payload = f"v1|{ver}|{root.as_posix().casefold()}|{dock_size}|{runner_size}|{_INTERNAL_DIR}"
    return hmac.new(_INTEGRITY_KEY, payload.encode("utf-8"), hashlib.sha256).hexdigest()


def is_verified_upgrade(install_dir: Path) -> bool:
    """判定目标目录是否为合法的已安装套件（升级可免口令）。

    1. ``install_config.json`` 必须存在、为合法 JSON 字典，且含非空 ``version`` 与有效 ``genesis_dir``；
    2. 若配置含 ``install_integrity``，必须验签通过（绝不回退）；
       若为旧版无该字段，须同时满足 ``XYTD_Dock.exe`` 为有效 PE（>= 4096 字节）且 ``_internal`` 目录存在。
    """
    try:
        directory = Path(install_dir)
        if directory.is_symlink() or not directory.is_dir():
            return False
        config_path = directory / INSTALL_CONFIG_NAME
        if config_path.is_symlink() or not config_path.is_file():
            return False
        data = json.loads(config_path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            return False
        version = data.get("version")
        if not isinstance(version, str) or not version.strip():
            return False
        genesis_dir = data.get("genesis_dir")
        if _validated_genesis_dir(genesis_dir) is None:
            return False

        if INSTALL_INTEGRITY_KEY in data:
            signature = data.get(INSTALL_INTEGRITY_KEY)
            if not isinstance(signature, str) or not signature:
                return False
            expected = compute_install_integrity(directory, version, cast(str, genesis_dir))
            return hmac.compare_digest(signature, expected)

        internal = directory / _INTERNAL_DIR
        return (not internal.is_symlink() and internal.is_dir()
                and _is_valid_pe_file(directory / _DOCK_EXE))
    except (OSError, ValueError, TypeError, RuntimeError):
        return False


def verify_install_password(password: Optional[str], install_dir: Path) -> Tuple[bool, str]:
    """校验安装口令：有效升级免口令，首次安装必须通过 PBKDF2 口令校验。"""
    if is_verified_upgrade(install_dir):
        return True, "检测到已安装套件，按升级处理，无需口令。"
    supplied = (password or "").strip()
    if not supplied:
        return False, "首次安装需要口令，请在安装口令框中输入后重试。"
    digest = hashlib.pbkdf2_hmac(
        "sha256", supplied.encode("utf-8"), _PASSWORD_SALT, _PBKDF2_ITERATIONS,
    ).hex()
    if not hmac.compare_digest(digest, _PASSWORD_HASH):
        return False, "安装口令不正确，请重试。"
    return True, "口令校验通过。"
