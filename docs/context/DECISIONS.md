# 已确认的工程决策

[项目索引](../../PROJECT_INDEX.md) · [技术映射](MAP.md)

以下为原项目规则、版本记录和实现共同支持的约定。替代决策需注明适用范围、确认依据及被替代项。尚未确认的建议不在此登记。

## 版本管理

- **范围** 套件、各工具和独立需求采集器分别计版，版本定义集中在 [tokens.py](../../src/xytd_cam/ui/tokens.py)。这样可以识别本次变化涉及哪些工具，未变模块无需一起升版。
- **小改动** 修复缺陷、微调界面或调整工艺参数时，套件与变更模块按十进制各加 0.01，结果保留两位小数，例如 V2.7 → V2.71 → V2.72。未变模块和未变的采集器保留原版。
- **依据** 原 README（`32e71cc`，第 1 节）的小改动发版规则及 [V2.71 槽孔变更记录](history/releases.md#版本变更记录)。展示要求见 [文档维护规则](../../AGENTS.md#定点维护)。

## 宿主隔离

常驻 Dock 负责交互，短生命周期的 Runner 执行 Genesis 调用。两者通过 JSON 文件传递请求和结果，Runner 保持无 Qt 依赖，避免工具窗停留期间持续占用宿主管道。适用于新增工具、RPC 和打包入口。

依据见 [调用链](MAP.md#调用链)、[RPC 桥](../../src/xytd_cam/core/rpc_bridge.py) 和 [发布检查](../../scripts/check_release.py) 中的 `check_runner_no_qt`、`check_rpc_contracts_sync`。

## 兼容性与界面

- Phase 2 运行时升级确认目标平台为 Windows 10 / 11 x64，不再兼容 Windows 7（替代 2026-12-21 保留 Win7 x64 兼容与 Python 3.8 的旧约定）。开发、验证与打包统一使用 64 位 Python 3.12（优先 `.venv312\Scripts\python.exe`，回退 `py -3.12`），依赖按 [依赖锁文件](../../requirements.txt) 锁定 PyQt5 5.15、Shapely 2.2 与 NumPy 2.5。实机验证范围见 [RISKS](RISKS.md)。
- 各窗体共用 [设计规范](../../design.md) 和 [主题变量](../../src/xytd_cam/ui/tokens.py)，保证两套主题下的视觉和交互一致。适用于新窗口、已有组件调整和预览。
