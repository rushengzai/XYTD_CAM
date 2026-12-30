# 项目结构与部署位置

[项目索引](../../PROJECT_INDEX.md) · [开发和排障步骤](RUNBOOK.md)

## 源码与入口

2026-12-29 核对 V3.71 开发版。[契约层](../../src/xytd_cam/contracts/)集中定义冻结数据类和工具注册，[底座](../../src/xytd_cam/core/)按[白名单](../../scripts/release_guardrails.py)保留 16 个基础设施模块（另有 `__init__.py`）。[业务层](../../src/xytd_cam/modules/)包含单工具服务和六个领域子包：[原稿](../../src/xytd_cam/modules/origin/)、[线检](../../src/xytd_cam/modules/line_check/)、[铜皮](../../src/xytd_cam/modules/copper/)、[钻孔](../../src/xytd_cam/modules/drill/)、[钻带](../../src/xytd_cam/modules/drl/)、[出图](../../src/xytd_cam/modules/makedwg/)。[界面层](../../src/xytd_cam/ui/)的合拢入口见下表，依赖限制见[架构门禁](../../AGENTS.md#架构分层与门禁铁律)。

| 对象 | 定位 |
| --- | --- |
| 常驻工作台 | [app_dock.py](../../src/xytd_cam/app_dock.py) → [工具分组](../../src/xytd_cam/modules/dock.py) → [侧栏、显示与启动判断](../../src/xytd_cam/ui/dock_window.py)。工作台按工具复制进度、判断是否直跑。线程、信号、关闭检查和窗口创建留在工作台。另见[布局](../../src/xytd_cam/ui/dock_layout.py)、[悬浮球](../../src/xytd_cam/ui/dock_ball.py)、[菜单](../../src/xytd_cam/ui/dock_menu.py)、[控件](../../src/xytd_cam/ui/dock_controls.py)和[状态](../../src/xytd_cam/ui/dock_status.py)。 |
| Genesis 通信 | 2026-12-21 核对拆分后的入口。[GenesisClient](../../src/xytd_cam/core/genesis_client.py) 保留原导入路径。传输和命令计时见 [genesis_transport.py](../../src/xytd_cam/core/genesis_transport.py)，日志与 CSH 解析见 [genesis_log.py](../../src/xytd_cam/core/genesis_log.py)，编辑器状态与 Step 操作见 [genesis_editor.py](../../src/xytd_cam/core/genesis_editor.py)。 |
| 工艺执行 | [app_runner.py](../../src/xytd_cam/app_runner.py) 分派请求。[modules](../../src/xytd_cam/modules/) 放业务服务，[core](../../src/xytd_cam/core/) 放宿主、通信和输出等共用逻辑。[contracts/](../../src/xytd_cam/contracts/) 统一导出交互数据和工具登记。 |
| 窗口与预览 | 2026-12-28 核对[窗口工厂与离线预览](../../tests/test_ui_imports.py)均可独立于 GenesisClient 和注册服务加载。窗口、预览与服务共用 [DXF 和 Gerber 后缀](../../src/xytd_cam/modules/export_format.py)、[钻带命名及比例](../../src/xytd_cam/modules/drl/basics.py)、[金面积格式](../../src/xytd_cam/modules/gold_area.py)、[MARK 坐标](../../src/xytd_cam/modules/add_mark_smt.py)和[尾孔位置](../../src/xytd_cam/modules/endhole.py)。 |
| 刀具表 | [drill/table.py](../../src/xytd_cam/modules/drill/table.py) 负责本层刀具表读写，窗口和服务共用[刀径与回读校验](../../src/xytd_cam/modules/drill/table.py)。[槽孔加量](../../src/xytd_cam/modules/slot_add_one.py)与[取整补偿及间距](../../src/xytd_cam/modules/drill/resize.py)分别生成计划。[取整窗口](../../specs/drill_resize.md)内的[最大最小孔](../../specs/drill_big_small.md)只读全部钻孔层。线检只使用汇总解析，汇总行号不能写回。 |
| 铜皮写回 | [copper/common.py](../../src/xytd_cam/modules/copper/common.py) 提供候选层和后缀规则，校验层和作用域，核对选区、快照及产物。[互转](../../src/xytd_cam/modules/copper/mesh_smooth.py) 与[圆滑](../../src/xytd_cam/modules/copper/mesh_smooth.py) 各自管理加工和备份。 |
| 双面板独立机台 | [适用范围与验收](../../specs/output_drl.md#常规双面板独立机台)。[批次回执](../../src/xytd_cam/modules/drl/machine_runtime.py)串联同次 TOOL 与成品。[辅钻跨层](../../src/xytd_cam/modules/drl/selection.py)、[原径分刀](../../tests/test_drl_precise_groups.py)、[双单位实测圆孔](../../src/xytd_cam/modules/drl/measured.py)、[同径 Via](../../src/xytd_cam/modules/drl/measured.py)、[同声明分刀](../../src/xytd_cam/modules/drl/measured.py)与[尾孔顺序](../../src/xytd_cam/modules/drl/compare.py)见[补充核验](../../specs/output_drl.md#独立机台补充核验)。[Hook 入口](../../src/xytd_cam/modules/drl/drl_machine_hook.py)调用[静态输入解析](../../src/xytd_cam/modules/drl/drl_machine_input.py)及[配刀和分块](../../src/xytd_cam/modules/drl/drl_machine.py)。[站点检查](../../src/xytd_cam/modules/drl/drl_machine_site.py)与[机台部署](../../scripts/drl_machine_install.py)、[独立包构建](../../scripts/build_drl_machine_kit.py)共用版本依据。 |
| 钻带核验与离线复核 | [快捷选择](../../src/xytd_cam/ui/output_drl_window.py)、[空层依据](../../src/xytd_cam/modules/drl/selection.py)、[选层复核](../../src/xytd_cam/modules/drl/service.py)和[清孔回执](../../src/xytd_cam/modules/drl/service.py)与导出共用同一批工单信息。后端预检、临时层、格式化与交付见 [drl/service.py](../../src/xytd_cam/modules/drl/service.py)、[drl/checks.py](../../src/xytd_cam/modules/drl/checks.py)、[drl/temp.py](../../src/xytd_cam/modules/drl/temp.py)、[drl/basics.py](../../src/xytd_cam/modules/drl/basics.py)。纯核验、分级与隔离存储位于 `modules/drl/`（[verify.py](../../src/xytd_cam/modules/drl/verify.py)、[verify_tools.py](../../src/xytd_cam/modules/drl/verify_tools.py)、[measured.py](../../src/xytd_cam/modules/drl/measured.py)、[review.py](../../src/xytd_cam/modules/drl/review.py)、[compare.py](../../src/xytd_cam/modules/drl/compare.py)、[selection.py](../../src/xytd_cam/modules/drl/selection.py)、[registration.py](../../src/xytd_cam/modules/drl/registration.py)、[delivery.py](../../src/xytd_cam/modules/drl/delivery.py)），独立复核窗见 [drl_review_dialog.py](../../src/xytd_cam/ui/drl_review_dialog.py)。 |
| 安装与采集 | [安装入口](../../src/xytd_cam/app_installer.py) → [安装服务](../../src/xytd_cam/modules/installer.py) · [采集入口](../../src/xytd_cam/app_recorder.py) → [日志采集与导出](../../src/xytd_cam/modules/recorder.py) |
| 行为与验证 | [规格](../../specs/) 按功能组织。[tests](../../tests/) 保留原有测试发现入口。界面冒烟用例由 [test_ui_smoke.py](../../tests/test_ui_smoke.py) 组合各组 `smoke_*.py`，业务回归用例按场景拆入 `*_cases.py`。原稿几何、图层操作和界面分别查 `test_origin_geometry`、`test_origin_operations`、`test_origin_ui`。 |
| 界面资源与换肤 | [assets](../../assets/) 提供标志和图标。[ui](../../src/xytd_cam/ui/) 放窗体、预览、公共组件和设计变量。色板派生与全矩阵 WCAG 对比度护栏见 [theme_palette.py](../../src/xytd_cam/ui/theme_palette.py)，自定义换肤与性能模式弹窗见 [theme_dialog.py](../../src/xytd_cam/ui/theme_dialog.py)，样式表拆分在 [stylesheet_inputs.py](../../src/xytd_cam/ui/stylesheet_inputs.py) / [stylesheet_actions.py](../../src/xytd_cam/ui/stylesheet_actions.py)，矢量图标绘制与缓存见 [vector_icons.py](../../src/xytd_cam/ui/vector_icons.py)，按压动效与性能模式见 [window_effects.py](../../src/xytd_cam/ui/window_effects.py) 与 [window_presentation.py](../../src/xytd_cam/ui/window_presentation.py)。 |
| 工具窗与加载骨架 | [base_dialog.py](../../src/xytd_cam/ui/base_dialog.py) 提供窗口基类、组件与后台任务。顶栏、底栏见 [dialog_layout.py](../../src/xytd_cam/ui/dialog_layout.py)，确认与提示见 [dialog_prompts.py](../../src/xytd_cam/ui/dialog_prompts.py)，开关和分段选择见 [choice_controls.py](../../src/xytd_cam/ui/choice_controls.py)，工具启动秒开骨架窗见 [tool_skeleton_dialog.py](../../src/xytd_cam/ui/tool_skeleton_dialog.py)，Step 命名设置见 [step_naming_dialog.py](../../src/xytd_cam/ui/step_naming_dialog.py)。工作区变小时，[普通工具窗和线检定位](../../src/xytd_cam/ui/line_check_placement.py)复查外框，必要时将[普通工具正文](../../src/xytd_cam/ui/compact_tool_body.py)放入滚动区，保留操作区、输入焦点和选区。 |
| 工具窗与公共逻辑 | [线检清理](../../src/xytd_cam/ui/line_check_window.py)、[诊断操作](../../src/xytd_cam/ui/diagnostic_center.py)、[输入保护](../../src/xytd_cam/ui/window_utils.py)、[编辑与钻孔预览](../../src/xytd_cam/ui/preview_tools.py)、[单体图控件与单元编辑](../../src/xytd_cam/ui/makedwg_controls.py)。 |
| 选层与预览 | [layer_controls.py](../../src/xytd_cam/ui/layer_controls.py) 提供选层组件和徽章，`LayerSelectCard` 默认由 [layer_virtual_list.py](../../src/xytd_cam/ui/layer_virtual_list.py)（`QListView` + 模型/委托）承接大层表虚拟化渲染。铜皮处理与删除重孔共用 `LayerSelectionDialog` 的多选及刷新锁定逻辑。[drill_widgets.py](../../src/xytd_cam/ui/drill_widgets.py) 为「槽刀 +2μm」和「钻孔取整」提供独立勾选框和行预览，各窗口自行处理勾选范围与读取失败状态。 |
| 门禁与工程 CLI | [发布检查](../../scripts/check_release.py) 由 [release_imports.py](../../scripts/release_imports.py)、[release_carchive.py](../../scripts/release_carchive.py)、[release_evidence.py](../../scripts/release_evidence.py)、[release_guardrails.py](../../scripts/release_guardrails.py) 与 [check_ui_layout.py](../../scripts/check_ui_layout.py) 组合支撑；另含 [smoke_e2e_board.py](../../scripts/smoke_e2e_board.py)（5 阶段离线跨工具连跑）、[triage_diag.py](../../scripts/triage_diag.py)（诊断包离线分诊与 E105 回放提取）、[audit_branch_pack.py](../../scripts/audit_branch_pack.py)（开发包离线审计）、[iso_builder.py](../../scripts/vm/iso_builder.py) & [vm_verify_runner.py](../../scripts/vm/vm_verify_runner.py)（只读 ISO 构建与 Hyper-V 验收规划）、[drl_batch_entries.py](../../scripts/drl_batch_entries.py) / [drl_inventory_phase.py](../../scripts/drl_inventory_phase.py) / [drl_job_inventory.py](../../scripts/drl_job_inventory.py)（钻带机台批次盘库链）以及 [lint.py](../../scripts/lint.py)。 |
| Genesis 参数 | [知识库索引](../../genesis_kb/INDEX.md) 由 [build_genesis_kb.mjs](../../scripts/build_genesis_kb.mjs) 生成，帮助页和 ERF 解析见 [genesis_kb_parsers.mjs](../../scripts/genesis_kb_parsers.mjs)。项目级导航维护在项目索引中。 |

## 调用链

```text
F10 (sys/bindings -> sys/scripts/xytd_dock.csh)
  └─▶ Out-of-Process UI Host: XYTD_Dock.exe（常驻非模态 PyQt5 多窗体，永不挂在 Genesis 管道上）
        └─▶ Claim-Check RPC: GenesisRpcBridge（进程内串行锁 + 纯 ASCII 临时 JSON 凭证 + Contract-First DTO）
              └─▶ gateway.exe ──▶ COM script_run,name=<dir>/XYTD_Runner.exe,params=--rpc <req> <res>
                    └─▶ Ephemeral Worker: XYTD_Runner.exe（PE Console，零 PyQt5）
                          └─▶ Anti-Corruption Layer: GenesisClient（PipeTransport 原子执行 → 原子写回 JSON → 立即退出）
```

### 多工单核对

2026-12-29 重构统一上下文解析与按组执行架构，单工单与多工单统一走同一条显式目标链路：

- **单一上下文解析**：[genesis_session.py](../../src/xytd_cam/core/genesis_session.py) 与 [genesis_log.py](../../src/xytd_cam/core/genesis_log.py) 基于同一 `get.exe` 进程的身份、实时 `list_open_jobs` / `STEPS_LIST` 清单及同进程日志活跃组时间线（屏蔽 `script_run` 内部命令及 `display_get_conf (-1)` 引发的默认组复位噪音，重开已打开 Step 时立即将已有组置顶）唯一确定活动 `(job, step, group)`；仅日志缺失且有展开编辑窗时以校验过的 `display_get_conf` 兜底；多工单无法区分时才由[工单选择窗](../../src/xytd_cam/ui/dock_job_picker.py)手选。
- **窗口独立目标**　[job_scope.py](../../src/xytd_cam/core/job_scope.py) 为每个工具窗口保存实例、工单、Step、编辑组及启动时的锁定状态。[顶栏选择](../../README.md#多工单选择)仅在工作台会话内有效。自动模式刷新时重新识别活动页，锁定模式重新核验清单，目标失效即停止。强当前页工具仍须匹配实时活动页和已有组。[genesis_session.py](../../src/xytd_cam/core/genesis_session.py) 仅作只读窗口快照核验。
- **M2.2 加载范围**　`_READONLY_LOAD_TOOLS` 中 31 个工具仅在 `load_context` 时走只读实体查询，铜皮加载不取工作层。字符编辑、拉边、两种出图和钻孔取整仍需编辑器。全选 PAD、删除+++层仅使用已有页。封边 `run_if_ready` 保留编辑器模式。
- **Runner 统一按组执行**：工作台通过 `_job_scope` 五元组 `(session, job, step, group, mode)` 显式派发，[job_scope.py](../../src/xytd_cam/core/job_scope.py) 在 Runner 管道内核验工单与 Step 后按 `readonly_entity` / `editor` / `strict_existing` 三种模式执行（优先 `AUX set_group` + `display_get_conf` 复核，纯实体查询不强开图形窗，强当前页操作不偷偷新开页，关闭 Runner 内二次读日志篡改目标的后门）。见[切换 Step 端到端回归](../../tests/test_step_switch_context.py)、[识别回归](../../tests/test_active_editor.py)、[工作台回归](../../tests/test_rpc_multi_job.py)、[Runner 回归](../../tests/test_runner_job.py)和[交互回归](../../tests/test_dock_job_picker.py)。

### 通信与现场保护检查

单工单与多工单已统一收口至上文显式 `_job_scope` 五元组链路，不再保留独立的未切组默认页重试轨；所有受保护操作仍须核对本机实例、只读窗口快照、业务请求与本次正式回执。
- **图元回读**　2026-12-27 核对本机 E105 导出的文字图元。[逐行读取](../../src/xytd_cam/core/genesis_client.py)和[整文件读取](../../src/xytd_cam/core/genesis_transport.py)共用[判码规则](../../src/xytd_cam/core/genesis_transport.py)。2026-12-28 核对，Gateway 读取当前页也使用同一判码逻辑，无需加载管道传输模块。仅本机代码页为 CP936、经 `PipeTransport` 查询 `-d FEATURES` 且首行为完整原生图层头时，无 BOM 的双解文件采用 GBK。其他来源和带 BOM 的文本优先用 UTF-8，严格校验失败时整份按本地编码解码。逐行读取先分块预检同一份文件，每次查询只发一次 `COM info`。见[来源和单位保护](../../tests/test_genesis_field_guards.py)及[图纸、铜皮和字符回归](../../tests/test_streaming_features_phase2.py)。
- **工作台与 Runner 通信**　[工作台接口](../../src/xytd_cam/contracts/)通过 [RPC 桥](../../src/xytd_cam/core/rpc_bridge.py)向独立的 [Runner](../../src/xytd_cam/app_runner.py)发送请求。请求独占创建，[编解码器](../../src/xytd_cam/core/rpc_codec.py)拒绝重复字段。2026-12-29 统一单轨重发规则（见[通信测试](../../tests/test_rpc_bridge.py)与[不重发回归](../../tests/test_rpc_session_retry.py)）：
  - **全部工具的 `load_context`、`load_tools` 与写入动作均只下发一次，遇 10004 或超时不再自动重试**。其中 `drill_resize` 的 `load_context` 因启动检查表沿用动作超时（默认 300 秒），其余查询沿用查询超时（默认 60 秒）；`makedwg`、`makedwg_smt` 加载可能执行 `delete_unused_sym`，`stretch_edge` 加载在存在合法闭框时可能探测 Profile，失败后须按[安装与排障](RUNBOOK.md#安装与排障)核对现场。
  - 优先处理本次有效正式回执（包括超时或异常时已落盘的正式回执）；临时回执不能证明完成，缺少可信回执时停止并人工核查现场。
  - 工作台对[当前页操作](../../tests/test_rpc_active_editor.py)另作核对。全选 PAD 执行、删除 +++ 层预览与执行先确认唯一会话与实时活动页。会话、料号、Step 或回显不符时不派发。窗口刷新立即作废旧会话和删层凭证，重新预览作废上次确认。
  - [工作台代理](../../src/xytd_cam/core/rpc_bridge.py)配合 RPC 桥为单体图、贴片图、MARK、模板框和钻带维护窗口独立 `JobScope`。加载前核对唯一会话和完整视野，返回后再比对工单与目标 Step。图纸首次清理无用符号前，Runner 还须比对目标与实时页，恢复进度不清理。刷新失败不能沿用旧凭证。钻带 `empty_drill_layers` 仅读取本窗已加载工单的指定 Step，清孔前重新验证选择；[钻带同料号冲突](../../specs/output_drl.md#1-上下文加载load_context)另须确认并在清孔前打开、核实目标。见[窗口回归](../../tests/test_rpc_active_editor.py)及[钻带回归](../../tests/test_rpc_drill_confirmation.py)。
  - 上述受保护的工作台操作还核对[本机 Genesis 实例](../../src/xytd_cam/core/genesis_session.py)（Windows 会话、单一 `get.exe`、本机安装路径、PID 和创建时间），防止重启后复用相同 `WHO` 文本；失配、进程不唯一或无法取得身份时停止（见[同名会话回归](../../tests/test_rpc_instance_change.py)）。识别到[本机 Xmanager 图形窗口](../../src/xytd_cam/core/genesis_session.py)时，[genesis_session.py](../../src/xytd_cam/core/genesis_session.py) 仅提供只读窗口快照供上下文解析与冲突核验使用（不再维护全局 `_lost` 黑名单；见[窗口存续回归](../../tests/test_rpc_window_change.py)）。
  - 原稿、拉边、模板框、铜皮和字符处理在切换与恢复单位前复核现场。原稿与拉边共用[轮廓临时层保护](../../src/xytd_cam/modules/origin/common.py)，仅在创建回执、矩阵、跨 Step 内容和活动页均能确认时删除本次轮廓层。回读与写入之间没有原子锁，操作期间仍须避免换页、换选区或并发改图。
- **编辑器状态**　[GenesisClient](../../src/xytd_cam/core/genesis_client.py) 与[窗口基类](../../src/xytd_cam/ui/base_dialog.py)结合 `log-genflex*` 操作日志识别当前工单和 Step，校正旧组号。2026-12-21 起，确认原无显示层时恢复前清空显示。读取失败时严格模式提前停止，宽松模式跳过显示层恢复。见[状态测试](../../tests/test_genesis_client.py)。
- **Scoped Isolation、Compensating Transaction & DAG Topological Invalidation**：写操作通过重置前导隔离全局选中集与 `affected_layer`（模拟 DSA 防 State Bleed），`try...finally` 配合矩阵差集执行临时层与单位补偿清理；导出与预处理前按 `.rotated_of`/`.flipped_of` 依赖图拓扑同步从属 Step。
- **Fail-Closed Pre-Flight Gate & Staging-and-Commit**（[export_sorter.py](../../src/xytd_cam/core/export_sorter.py) / `output_*`）：GBR 前置网络对比、DRL 前置删重孔、缺层/选区越界一律故障闭锁零输出；资料经纯英文临时目录导出后校验搬运至中文目标路径。
- **Strangler Fig Migration & Architectural Fitness Functions**（[recorder.py](../../src/xytd_cam/modules/recorder.py) / [check_release.py](../../scripts/check_release.py)）：以只读日志采集器产出 Trace Artifact 逐步替换遗留闭源外挂，用发版门禁脚本中的 AST 与 PE 字节级适应度函数持续守卫架构边界。
- **自定义换肤与性能模式 UI**（[design.md](../../design.md) / [tokens.py](../../src/xytd_cam/ui/tokens.py) / [theme_palette.py](../../src/xytd_cam/ui/theme_palette.py) / [liquid_theme.py](../../src/xytd_cam/ui/liquid_theme.py)）：档位 2 自定义换肤体系（浅/深双模式 + 5 套工程预设 + 任意主色 + 4 种画布氛围 + 全矩阵 WCAG AA 对比度护栏），支持四阶段 `QPainterPath` 液体主题揭示切换与持久化全局性能模式（`performance_mode`）。

## 版本和产物

[版本定义](../../src/xytd_cam/contracts/tools.py)由 [ui/tokens.py](../../src/xytd_cam/ui/tokens.py) 导出。 `APP_VERSION` 对应 `dist/XYTD_CAM_Setup_<APP_VERSION>.exe`，`RECORDER_VERSION` 对应 `dist/XYTD_Recorder_<RECORDER_VERSION>.exe`。`MODULE_VERSIONS` 以工具 ID 为键，与 [工具清单](../../README.md#工具清单) 逐项对应。

| 场景 | 位置与含义 |
| --- | --- |
| 源码运行 | 面向 Windows 10/11 x64 与 64 位 Python 3.12（优先 `.venv312\Scripts\python.exe`，回退 `py -3.12`），由 [requirements.txt](../../requirements.txt) 统一锁定 PyQt5、Shapely 2.2 与 NumPy 2.5；[打包脚本](../../scripts/build_installer.py) 不再注入旧 Python 3.8 的 `.line_deps/` 目录。 |
| 构建与正式安装 | `build/` 存放构建中间文件。`dist/XYTD_CAM_Suite/` 内为 Dock、Runner 和共享的 `_internal/`。安装器将套件部署到所选安装目录，提交前核验[目标访问权限](../../src/xytd_cam/modules/installer.py)。 |
| 正式快捷键 | Genesis 根目录下的 `sys/bindings` 和 `sys/scripts/xytd_dock.csh` 负责 F10。已有绑定的备份名为 `bindings.xytd.bak`，恢复逻辑见 [安装服务](../../src/xytd_cam/modules/installer.py)。 |
| 开发态 | [dev_dock.cmd](../../scripts/dev_dock.cmd) 使用 `dist/XYTD_Runner/XYTD_Runner.exe` 和当前仓库的 `src/`。[F11 脚本](../../scripts/bind_dev_hotkey.py) 管理开发快捷键。 |

## 配置与日志

- **安装配置** 位于 `<安装目录>/install_config.json`，记录安装关联和 Step 命名预设。安装路径默认优先 `D:/XYTD_CAM`，无 D 盘时用 `C:/XYTD_CAM`。先核对目录用途，避免与源码仓库混用。
- **Step 命名** [读取逻辑](../../src/xytd_cam/core/step_naming.py) 优先使用用户偏好的 `step_naming`，缺失或不可用时读取安装预设。偏好路径优先取 `XYTD_THEME_PREFS_PATH`，通常为 `%APPDATA%/XYTD_CAM/dock_prefs.json`，无 AppData 配置时回退到用户主目录下的 `.xytd_cam_dock.json`。
- **单体图与贴片图配置**　2026-12-21，两者共用偏好文件中的 `makedwg_frame` 保存图框字段及填充率，分别用 `makedwg_layout_dwg`、`makedwg_layout_smt` 保存行列间距和列数。单体图另在排版偏好中保存名称开关、字高和间距，长期[图层规则](../../specs/makedwg.md#图层规则设置)单独存放在同目录。临时修改按料号和 Step 在工作台会话内恢复。见[排版与预览](../../specs/makedwg.md#排版与预览)。
- **别名与偏好保存**　2026-12-21，显式别名优先于其他角色的内置回退，禁止保存跨角色重名。先找精确名，再按能匹配该变体的最长别名区分角色。历史配置若有重复显式别名，应先改正。主题、侧栏与 Step 映射共用支持 UTF-8 BOM 的读取及临时文件替换，只合并各自的变更。解析失败时保留原文件。见[偏好与角色测试](../../tests/test_step_naming.py)。
- **图标缓存与测试临时目录**　[vector_icons.py](../../src/xytd_cam/ui/vector_icons.py) 优先将矢量图标缓存写入 `XYTD_ICON_CACHE_DIR`，缺省落在 `%LOCALAPPDATA%/XYTD_CAM/icon_cache`（无环境变量时回退系统临时目录），不污染仓库根目录；自动化测试临时文件统一归口至 `build/test_tmp`（见 [tests/temp_paths.py](../../tests/temp_paths.py)）。
- **应用日志** [logging_utils.py](../../src/xytd_cam/core/logging_utils.py) 优先取 `XYTD_LOG_DIR`，否则在可执行文件目录或源码仓库根目录的 `logs/` 下写入 `xytd_cam_YYYYMMDD.log`。运行中目录被清理后，下次写入会重建目录。
  - 2026-12-21 离线核验。[工作台工具](../../src/xytd_cam/ui/base_dialog.py)在弹出错误框前记录窗口标题、报错标题和详情。点「打开日志目录」可查看工作台当天的日志。[Runner](../../src/xytd_cam/app_runner.py) 将 RPC 异常堆栈写入自己的应用日志，独立开发 Runner 默认写到 `dist/XYTD_Runner/logs/`。
- **故障诊断中心**　2026-12-21 核对工作台源码。[诊断窗口](../../src/xytd_cam/ui/diagnostic_center.py)读取应用日志目录的 `xytd_faults.sqlite3`。[故障库](../../src/xytd_cam/core/diagnostics.py)在启动、读写记录时清理超过 30 天的记录，写入时按 100 MiB 上限优先淘汰最早记录。普通日志和导出的 ZIP 不在清理范围内。同一天内，工具、错误、操作参数和异常位置等相同的故障间隔不超过 60 秒时合并，保留最近一次详情及累计次数。今日和近 7 天按最近发生日期统计合并后的记录数。
  - 工作台记录工具启动、统一报错弹窗、后台任务失败及捕获到的未处理异常。部分选层、输入提示只进普通日志。严重故障包含未捕获的异常和结果未确认等提示。无可信结果时须核对现场，不能依据记录推断写入或回滚成功。
  - [请求关联](../../src/xytd_cam/core/diagnostic_trace.py)使用现有 RPC 请求文件名中的编号。Runner 仅在失败时把有界摘要写入应用日志（含请求期间 `log-genflex*`/`log-genesis*` 增量日志片段与环境/机台 Hook 哈希指纹，采集逻辑位于 [diagnostic_trace.py](../../src/xytd_cam/core/diagnostic_trace.py)），工作台只匹配该编号在当天或前一天日志末尾 256 KiB 内的结构化行。未收到摘要时保留工作台侧信息，避免拿邻近请求代替。成功请求的诊断采集不读取 Genesis 日志正文或计算 Hook 哈希；请求、回执、工艺指令和重试规则不变。
  - [导出](../../README.md#故障诊断中心)含故障摘要、运行环境、操作记录、异常堆栈、Genesis 通信、应用日志、Genesis 原生日志和现场快照八项；诊断中心详情区通过 `detail_summary` 同步预览脱敏后的关键诊断摘录，兼容旧历史记录。最近 20 次 RPC 操作只记时间、工具、动作和耗时。本次任务最多保留 8 个请求，每个失败请求最多保留末尾 120 条命令的白名单协议参数摘要、状态和耗时，以及最多 40 条脱敏日志事件摘要（不写入任意自由文本或工单路径）。钻带逐行核验失败时，Runner 本地日志记录异常原行；诊断包的 `应用日志.log` 末尾附同请求首组异常的展平层、行号、毫米和英寸图元，每种单位最多 4096 个字符，缺行或截断会标记。不同异常原行分别记录。导出时移除工单字段、Gateway 路径并遮盖已知料号、用户名和常见绝对路径。2026-12-27 补充[敏感字段回归](../../tests/test_diagnostics_redaction.py)，对结构化字段及日志参数中的工单、用户、密码、令牌和密钥按完整值遮盖，支持带空格和引号的参数。导出处理不改写本地历史库。无自动上传，不附生产文件、BOM、截图或整天日志。原始错误文字仍可能包含现场资料，分享前须检查。见[离线回归](../../tests/test_diagnostics.py)。
  - 钻带诊断包仅保留与当前请求匹配的首份 NC 刀表摘录。最多 32 个非空行、每行最多 2048 字符、含表头合计最多 8192 字符。换行和额外的截断提示另计。缺表或被截断时不能用摘录补齐逐刀证据。
  - 钻带分级报错导出时重新生成故障摘要，保留类别、建议、清孔提醒与有效复核编号。应用日志隐去新增的分级明细，仍可能有上述首组图元和刀表摘录。注册记录只摘取可验证的 11 个注册字段，缺失、重复或异常值不得作为依据。[隔离目录](../../specs/output_drl.md#分级与离线复核)另存同批证据，不纳入 ZIP 或故障历史自动清理。
- **Genesis 日志** [活动上下文](../../src/xytd_cam/core/genesis_client.py) 查找 `log-genflex*`，常见目录为 `C:/tmp`。2026-12-26 [轮转回归](../../tests/genesis_log_cases.py)核对了 Runner 按需拼接同目录、同进程最近两段日志的行为。请求内检测到日志替换或截短时重新选段。最新日志为空时不取旧页，写入前的 `live=True` 校验仍以当前编辑页面为准。采集器候选目录见 [recorder.py](../../src/xytd_cam/modules/recorder.py)。宿主日志位置示例为 `<Genesis 根目录>/logs/GFX.*`。
