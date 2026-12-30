# 已确认的工程决策

[项目索引](../../PROJECT_INDEX.md) · [技术映射](MAP.md)

以下为原项目规则、版本记录和实现共同支持的约定。替代决策需注明适用范围、确认依据及被替代项。尚未确认的建议不在此登记。

## 版本管理

- **范围** 套件、各工具和独立需求采集器分别计版，版本定义集中在 [tokens.py](../../src/xytd_cam/ui/theme/tokens.py)。这样可以识别本次变化涉及哪些工具，未变模块无需一起升版。
- **小改动** 修复缺陷、微调界面或调整工艺参数时，套件与变更模块按十进制各加 0.01，结果保留两位小数，例如 V2.7 → V2.71 → V2.72。未变模块和未变的采集器保留原版。仅涉及全局 UI 壳层/主题样式统一推广且各工具业务工艺口径未变时，仅递增套件（及受影响的采集器）版本，不逐一递增未改工艺的业务模块版本（例如 `V3.57 → V3.58` 时的 35 个模块 / 采集器 `V1.9 → V1.10`；当前共 38 个已注册模块）。
- **依据** 原 README（`32e71cc`，第 1 节）的小改动发版规则及 [V2.71 槽孔变更记录](history/releases.md#版本变更记录)。展示要求见 [文档维护规则](../../AGENTS.md#定点维护)。

## 宿主隔离

常驻 Dock 负责交互，短生命周期的 Runner 执行 Genesis 调用。两者通过 JSON 文件传递请求和结果，Runner 保持无 Qt 依赖，避免工具窗停留期间持续占用宿主管道。适用于新增工具、RPC 和打包入口。

依据见 [调用链](MAP.md#调用链)、[RPC 桥](../../src/xytd_cam/core/rpc_bridge.py) 和 [发布检查](../../scripts/check_release.py) 中的 `check_runner_no_qt`、`check_rpc_contracts_sync`、`check_hiddenimports_sync`、`check_code_guardrails`（禁用 `WA_TranslucentBackground` 与强制 `isolated_layer_scope`）及 `check_ui_layout`（双主题多视口布局与对比度巡检）。

## 兼容性与界面

- Phase 2 运行时升级确认目标平台为 Windows 10 / 11 x64，不再兼容 Windows 7（替代 2026-12-21 保留 Win7 x64 兼容与 Python 3.8 的旧约定）。开发、验证与打包统一使用 64 位 Python 3.12（优先 `.venv312\Scripts\python.exe`，回退 `py -3.12`），依赖按 [依赖锁文件](../../requirements.txt) 锁定 PyQt5 5.15、Shapely 2.2 与 NumPy 2.5。实机验证范围见 [RISKS](RISKS.md)。
- 各窗体共用 [设计规范](../../design.md)、[主题变量](../../src/xytd_cam/ui/theme/tokens.py) 和 [色板引擎](../../src/xytd_cam/ui/theme/theme_palette.py)，采用**档位 2 自定义换肤体系**（浅/深双模式 + 5 套内置工程预设 + 任意主色 + 4 种画布氛围 + 全矩阵 WCAG AA ≥ 4.5:1 对比度护栏 + 语义色锁定 + `10/6/4px` 同心圆角）及全局**低配精简动效模式**（`performance_mode`，配合虚拟化图层列表与骨架屏启动）。适用于新窗口、已有组件调整和离线巡检。
