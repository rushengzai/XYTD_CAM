# XYTD_CAM 项目开发规范与工程红线（Antigravity & Codex 共享）

> 本文件随 Git 仓库同步，适用于在 `D:\XYTD_CAM` 中工作的所有开发者与 AI Agent。
> 详细 Genesis 实机踩坑与协议约束见 `specs/genesis_pitfalls.md`；发版实机回归见 `specs/release_checklist.md`。

## 1. 运行环境与兼容红线
- **唯一 Python 解释器**：64 位 **Python 3.8.10（`py -3.8`）** + `PyQt5 5.15.11` + `PyInstaller 6.22.3`（依赖锁定于 `requirements.txt`）；禁止使用 32 位或 Python 3.9+ 打包（须原生兼容 64 位 Windows 7）。
- **路径约束**：开发目录与安装目录禁止含中文或空格；**严禁修改 `C:\genesis\e105\`**。
- **Win7 UI 红线**：禁止使用 `WA_TranslucentBackground` 无边框透明窗体；Win32 `ctypes` 调用须显式声明 `wintypes.HWND`。

## 2. PE 子系统与脚本红线
- `XYTD_Runner.exe`（Genesis `COM script_run` 管道调用）**必须**为 Console（PE `Subsystem == 3`）；`XYTD_Dock.exe` 与 `XYTD_CAM_Setup_*.exe` 为 GUI（PE `Subsystem == 2`）。
- `<GENESIS_DIR>\sys\scripts\xytd_dock.csh` **必须纯 LF 换行**，且带 `&` 后台启动后 `exit`。

## 3. Genesis 协议与厂内层名红线
- 动工或出具施工单前必须逐条核查 `specs/genesis_pitfalls.md`：
  - 公制 `units=mm` 下 `add_pad` 符号数字单位为 **微米 µm**（如 `r2000`），禁止透传英制 mil 符号或依赖 `mb` 私有符号；
  - 禁止透传 `DO_INFO -d FEATURES -o feat_index` 给 `stretch_feat` 等索引命令；
  - 禁止执行无 `-d` 参数的全量 `DO_INFO -t job`；
  - 活动上下文统一走 `GenesisClient.get_active_context()`，按 Step 执行的窗体顶栏须带 `STEP` 下拉框。
- **厂内权威层名（严禁再出现已废弃术语「防焊」）**：`ct`/`cb` = **阻焊**、`gts`/`gbs` = **阻焊油墨**、`ly1`/`ly2` = **绿油**、`ym-1`/`ym-2` = **电磁膜**（唯一定义见 `src/xytd_cam/ui/base_dialog.py`）。

## 4. 架构、版本与单源原则
- **前后端单源复用**：纯计算、分组排序、规格格式化、工具目录统一放后端零 GUI 模块，前端直接导入复用，禁止双写。
- **双层版本真源**：`src/xytd_cam/ui/tokens.py` 维护 `APP_VERSION`（套件总版本）、`MODULE_VERSIONS`（仅递增本次改动模块）与 `RECORDER_VERSION`（采集器独立计版）；凡有行为变更或重打包，须同步更新 `README.md`。
- 新增子窗体模块时，同步补入 `scripts/build_installer.py` 的 `hiddenimports`。

## 5. Git 分支与双 Agent 协作纪律
- `main` 保持随时可打包发布；新功能/重构拉短分支（`feat/<topic>`、`fix/<topic>`），验收后合并回 `main` 并打附注标签 `V1.x`。
- 遵循 **零红灯交接顺序**：① 规格/契约先行并提交 → ② Codex 在干净工作区仅改后端与后端单测 → ③ `git diff` 复核并提交后端 → ④ 前端对接、补 `tests/test_ui_smoke.py`、升版改文档、跑体检打包再提交。
- 提交与发版前必过：`$env:PYTHONPATH="src"; py -3.8 -m unittest discover -s tests -v`（及 `py -3.8 scripts/check_release.py`）。
