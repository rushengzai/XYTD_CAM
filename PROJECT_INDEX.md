# XYTD_CAM 项目索引

XYTD_CAM 为 Genesis 2000 提供 CAM 工作台、独立执行器、安装器和需求采集器。按任务选一行进入，入口或职责改变时更新本页。

| 任务 | 从哪里开始 | 什么时候更新 |
| --- | --- | --- |
| 确认开发边界、读写规则和验证要求 | [AGENTS.md](AGENTS.md) | 长期规则变化 |
| 安装、使用、查工具名称和版本 | [README](README.md) · [工具清单](README.md#工具清单) | 能力、用法或版本变化 |
| 接续未完成的工作 | [NOW](docs/context/NOW.md) | 目标、进度、阻塞或下一步变化 |
| 找进程、源码、版本定义、配置和安装位置 | [MAP](docs/context/MAP.md) | 目录或对应关系变化 |
| 测试、构建、预览、部署和排障 | [RUNBOOK](docs/context/RUNBOOK.md) · [脚本分类](scripts/README.md) · [实机冒烟](specs/release_checklist.md) · [跨工具离线冒烟](scripts/smoke_e2e_board.py) · [E105 回放样本](tests/fixtures/e105_logs/README.md) · [代码体检](scripts/lint.py) | 操作流程、回放样本或验收标准变化 |
| 开发、盘库或验收钻带独立机台 | [机台开发专属](docs/context/DRL_MACHINE.md) · [独立机台规格](specs/output_drl.md#常规双面板独立机台) · [批次盘库入口](scripts/drl_batch_entries.py) | 独立机台路径、盘库入口或停批口径变化 |
| 查询工作台报错、导出或离线分诊诊断包 | [故障诊断中心](README.md#故障诊断中心) · [记录范围](docs/context/MAP.md#配置与日志) · [诊断分诊 CLI](scripts/triage_diag.py) | 诊断入口、保留、分诊或导出规则变化 |
| 离线审计开发包或规划 Hyper-V 验收介质 | [分支开发包审计](scripts/audit_branch_pack.py) · [VM 验收规划](scripts/vm/vm_verify_runner.py) · [只读 ISO 构建](scripts/vm/iso_builder.py) | 离线审计或虚拟机验收流程变化 |
| 定位改动影响、同步工具表或排查文档检查失败 | [文档核验](docs/context/RUNBOOK.md#文档核验) · [同步脚本](scripts/sync_docs.py) · [影响分析](scripts/doc_impact.py) · [链接检查](scripts/doc_links.py) | 同步范围、命令或诊断变化 |
| 查版本策略、架构选择及原因 | [DECISIONS](docs/context/DECISIONS.md) | 决策得到确认或被替代 |
| 查验证缺口、异常料号和保护措施 | [RISKS](docs/context/RISKS.md) | 证据、风险或处置状态变化 |
| 追溯版本变更或历史测量 | [历史索引](docs/context/history/README.md) | 归档有追溯价值的记录 |

## 按工作内容定位

| 工作内容 | 入口和检索方式 |
| --- | --- |
| 工艺行为 | 从工具清单的规格或实现列进入，按 `tool_id` 查 [服务](src/xytd_cam/modules/) 和 [测试](tests/)。多模块共用的输出分拣见 [export_sorter](specs/export_sorter.md)。 |
| 原稿处理 | [几何与外形](src/xytd_cam/modules/origin/geometry.py) · [焊盘与图层操作](src/xytd_cam/modules/origin/operations.py) · [线宽线距](specs/line_check.md) |
| 窗体与侧栏 | [设计规范](design.md) · [工具注册与版本](src/xytd_cam/contracts/tools.py) · [侧栏服务](src/xytd_cam/modules/dock.py) · [侧栏窗口](src/xytd_cam/ui/dock/dock_window.py) · [主题色板](src/xytd_cam/ui/theme/theme_palette.py) · [虚拟化选层](src/xytd_cam/ui/widgets/layer_virtual_list.py) · [UI 布局巡检](scripts/check_ui_layout.py) |
| 宿主通信 | [调用链](docs/context/MAP.md#调用链) · [Genesis 指令索引](genesis_kb/INDEX.md)（按命令名或模块搜索） |
| 发布检查异常 | 按检查名查[门禁实现](scripts/check_release.py)、[UI 巡检](scripts/check_ui_layout.py)和[回归测试](tests/test_check_release.py)。另见[构建记录与命令](docs/context/RUNBOOK.md#构建与发布检查)、[产物一致性测试](tests/test_check_release_dist.py)、[几何自检测试](tests/test_runner_geometry.py) |
