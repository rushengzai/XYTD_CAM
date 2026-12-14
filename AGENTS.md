# XYTD_CAM 工程守则（不可编码红线）

> 凡已被 [scripts/check_release.py](scripts/check_release.py) 与单测强制执行的规则（禁用词、PE 子系统、零 Qt Runner、循环导入、`hiddenimports` 同步、`WA_TranslucentBackground`、`add_line` 禁 `dcode`、`DO_INFO -t job` 必带 `-d`、禁 `mb` 私有符号、`.csh` 纯 LF、版本同步）不在此复述；提交与发版前统一运行 `py -3.8 scripts/check_release.py`（发版加 `--check-dist`）。

## 1. 运行时与宿主机边界
- **唯一解释器**：64 位 **Python 3.8.10（`py -3.8`）** + `requirements.txt` 锁版本（原生兼容 Win7 x64）。
- **路径与只读宿主**：源码与安装目录禁止中文或空格；**严禁修改 `C:\genesis\e105\`**；Win32 `ctypes` 调用须显式声明 `wintypes.HWND`。

## 2. 架构与单源原则
- **Out-of-Process Extension Host + Claim-Check RPC**：`XYTD_Dock`（常驻非模态 UI）与 `XYTD_Runner`（瞬态无头执行器）仅经 `src/xytd_cam/ui/contracts.py`（DTO 单源）与 `core/rpc_bridge.py` 通信；纯计算、分组排序与工具目录只放后端零 GUI 模块，前端直接导入复用。
- **Anti-Corruption Layer**：厂内层名业务映射唯一真源在 `src/xytd_cam/ui/base_dialog.py`（`ct/cb`=阻焊、`gts/gbs`=阻焊油墨、`ly1/ly2`=绿油、`ym-1/ym-2`=电磁膜）；动工或派发后端任务前按需核查 [specs/genesis_pitfalls.md](specs/genesis_pitfalls.md)。
- **双层版本真源**：`src/xytd_cam/ui/tokens.py` 维护 `APP_VERSION`、`MODULE_VERSIONS`（仅递增本次改动模块）与 `RECORDER_VERSION`（独立计版）；行为变更或重打包同步更新 `README.md`。

## 3. 协作与零红灯交付
- `main` 保持随时可发布；新功能/重构拉短分支（`feat/<topic>` / `fix/<topic>`），验收后合回 `main` 并打附注标签 `V1.x`。
- 跨端顺序：① 冻结规格与 `contracts.py` → ② Codex 仅改后端与后端单测 → ③ `git diff` 复核并提交后端 → ④ 前端对接、补 `tests/test_ui_smoke.py`、升版改文档、跑 `$env:PYTHONPATH="src"; py -3.8 -m unittest discover -s tests -v` 与 `py -3.8 scripts/check_release.py`。
