# 项目结构与部署位置

[项目索引](../../PROJECT_INDEX.md) · [开发和排障步骤](RUNBOOK.md)

## 源码与入口

| 对象 | 定位 |
| --- | --- |
| 常驻工作台 | [app_dock.py](../../src/xytd_cam/app_dock.py) → [工具注册与分组](../../src/xytd_cam/modules/dock.py) → [侧栏和工具窗](../../src/xytd_cam/ui/dock_window.py)。内部按[布局](../../src/xytd_cam/ui/dock_layout.py)、[悬浮球](../../src/xytd_cam/ui/dock_ball.py)、[菜单](../../src/xytd_cam/ui/dock_menu.py)、[控件](../../src/xytd_cam/ui/dock_controls.py)和[状态](../../src/xytd_cam/ui/dock_status.py)组织。 |
| Genesis 通信 | 2026-12-21 核对拆分后的入口。[GenesisClient](../../src/xytd_cam/core/genesis_client.py) 保留原导入路径。传输和命令计时见 [genesis_transport.py](../../src/xytd_cam/core/genesis_transport.py)，日志与 CSH 解析见 [genesis_log.py](../../src/xytd_cam/core/genesis_log.py)，编辑器状态与 Step 操作见 [genesis_editor.py](../../src/xytd_cam/core/genesis_editor.py)。 |
| 工艺执行 | [app_runner.py](../../src/xytd_cam/app_runner.py) 分派请求。[modules](../../src/xytd_cam/modules/) 放业务服务，[core](../../src/xytd_cam/core/) 放宿主、通信和输出等共用逻辑。[ui/contracts.py](../../src/xytd_cam/ui/contracts.py) 统一导出交互数据和工具登记，部分数据类型定义在 [contract_records.py](../../src/xytd_cam/ui/contract_records.py)，保留原 RPC 模块名。 |
| 刀具表 | [drill_table.py](../../src/xytd_cam/modules/drill_table.py) 负责本层刀具表读写及复核。槽孔加量与[钻孔取整](../../specs/drill_resize.md)分别生成计划。取整窗口内的[最大最小孔](../../specs/drill_big_small.md)只读全部钻孔层。线检只使用汇总解析，汇总行号不能写回。 |
| 铜皮写回 | [copper_common.py](../../src/xytd_cam/modules/copper_common.py) 校验层和作用域。[copper_writeback.py](../../src/xytd_cam/modules/copper_writeback.py) 核对选区、快照及产物。[互转](../../src/xytd_cam/modules/copper_mesh.py) 与[圆滑](../../src/xytd_cam/modules/copper_smooth.py) 各自管理加工和备份。 |
| 安装与采集 | [安装入口](../../src/xytd_cam/app_installer.py) → [安装服务](../../src/xytd_cam/modules/installer.py) · [采集入口](../../src/xytd_cam/app_recorder.py) → [日志采集与导出](../../src/xytd_cam/modules/recorder.py) |
| 行为与验证 | [规格](../../specs/) 按功能组织。[tests](../../tests/) 保留原有测试发现入口。界面冒烟用例由 [test_ui_smoke.py](../../tests/test_ui_smoke.py) 组合各组 `smoke_*.py`，业务回归用例按场景拆入 `*_cases.py`。原稿几何、图层操作和界面分别查 `test_origin_geometry`、`test_origin_operations`、`test_origin_ui`。 |
| 界面资源 | [assets](../../assets/) 提供标志和图标。[ui](../../src/xytd_cam/ui/) 放窗体、预览、公共组件和设计变量。 |
| 工具窗 | 2026-12-21 核对拆分后的入口。[base_dialog.py](../../src/xytd_cam/ui/base_dialog.py) 保留窗口基类和组件导入路径。顶栏、底栏见 [dialog_layout.py](../../src/xytd_cam/ui/dialog_layout.py)，后台任务见 [dialog_tasks.py](../../src/xytd_cam/ui/dialog_tasks.py)，确认与提示见 [dialog_prompts.py](../../src/xytd_cam/ui/dialog_prompts.py)，开关和分段选择见 [choice_controls.py](../../src/xytd_cam/ui/choice_controls.py)。 |
| 选层与预览 | [layer_controls.py](../../src/xytd_cam/ui/layer_controls.py) 提供选层组件和徽章。铜皮处理与删除重孔共用 `LayerSelectionDialog` 的多选及刷新锁定逻辑。[drill_widgets.py](../../src/xytd_cam/ui/drill_widgets.py) 为「槽刀 +2μm」和「钻孔取整」提供独立勾选框和行预览，各窗口自行处理勾选范围与读取失败状态。 |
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

核心模式与代码映射：
- **图元回读**　2026-12-26 离线核验。[逐行读取](../../src/xytd_cam/core/genesis_client.py)与[整文件读取](../../src/xytd_cam/core/genesis_transport.py)统一优先使用 UTF-8（可带 BOM），校验失败时整份按本地编码解码。逐行读取分块预检同一份临时文件，回到起点后才输出首行，每次请求只发送一次 `COM info`。见[图纸、铜皮和字符回归](../../tests/test_streaming_features_phase2.py)。
- **工作台与 Runner 通信**　[工作台接口](../../src/xytd_cam/ui/contracts.py)通过 [RPC 桥](../../src/xytd_cam/core/rpc_bridge.py)向独立的 [Runner](../../src/xytd_cam/app_runner.py)发送请求。2026-12-21 核对了请求独占创建和回执处理。[钻孔取整](../../specs/drill_resize.md)的 `load_context` 会启动检查表，按动作超时处理且不重试。Gateway 返回 10004 时仅其余 `load_context` 和 `load_tools` 查询可重试，最多三次，等待前后均须确认本次正式和临时回执均不存在。其他动作只下发一次，缺少可信回执时提示核对现场。超时或异常只核对本次正式回执。[编解码器](../../src/xytd_cam/core/rpc_codec.py)拒绝重复字段。见[通信测试](../../tests/test_rpc_bridge.py)。
- **编辑器状态**　[GenesisClient](../../src/xytd_cam/core/genesis_client.py) 与[窗口基类](../../src/xytd_cam/ui/base_dialog.py)结合 `log-genflex*` 操作日志识别当前工单和 Step，校正旧组号。2026-12-21 起，确认原无显示层时恢复前清空显示。读取失败时严格模式提前停止，宽松模式跳过显示层恢复。见[状态测试](../../tests/test_genesis_client.py)。
- **Scoped Isolation、Compensating Transaction & DAG Topological Invalidation**：写操作通过重置前导隔离全局选中集与 `affected_layer`（模拟 DSA 防 State Bleed），`try...finally` 配合矩阵差集执行临时层与单位补偿清理；导出与预处理前按 `.rotated_of`/`.flipped_of` 依赖图拓扑同步从属 Step。
- **Fail-Closed Pre-Flight Gate & Staging-and-Commit**（[export_sorter.py](../../src/xytd_cam/core/export_sorter.py) / `output_*`）：GBR 前置网络对比、DRL 前置删重孔、缺层/选区越界一律故障闭锁零输出；资料经纯英文临时目录导出后校验搬运至中文目标路径。
- **Strangler Fig Migration & Architectural Fitness Functions**（[recorder.py](../../src/xytd_cam/modules/recorder.py) / [check_release.py](../../scripts/check_release.py)）：以只读日志采集器产出 Trace Artifact 逐步替换遗留闭源外挂，用发版门禁脚本中的 AST 与 PE 字节级适应度函数持续守卫架构边界。
- **统一双主题工作台 UI**（[design.md](../../design.md) / [tokens.py](../../src/xytd_cam/ui/tokens.py) / [liquid_theme.py](../../src/xytd_cam/ui/liquid_theme.py)）：浅色护眼松绿 + 深色暗夜松林令牌单源驱动，支持四阶段 `QPainterPath` 液体主题揭示切换。

## 版本和产物

[版本定义](../../src/xytd_cam/ui/tokens.py) 中的 `APP_VERSION` 对应 `dist/XYTD_CAM_Setup_<APP_VERSION>.exe`，`RECORDER_VERSION` 对应 `dist/XYTD_Recorder_<RECORDER_VERSION>.exe`。`MODULE_VERSIONS` 以工具 ID 为键，与 [工具清单](../../README.md#工具清单) 逐项对应。

| 场景 | 位置与含义 |
| --- | --- |
| 源码运行 | 面向 Windows 10/11 x64 与 64 位 Python 3.12（优先 `.venv312\Scripts\python.exe`，回退 `py -3.12`），由 [requirements.txt](../../requirements.txt) 统一锁定 PyQt5、Shapely 2.2 与 NumPy 2.5；[打包脚本](../../scripts/build_installer.py) 不再注入旧 Python 3.8 的 `.line_deps/` 目录。 |
| 构建与正式安装 | `build/` 存放构建中间文件。`dist/XYTD_CAM_Suite/` 内为 Dock、Runner 和共享的 `_internal/`。安装器将套件部署到所选安装目录，提交前核验[目标访问权限](../../src/xytd_cam/modules/installer_permissions.py)。 |
| 正式快捷键 | Genesis 根目录下的 `sys/bindings` 和 `sys/scripts/xytd_dock.csh` 负责 F10。已有绑定的备份名为 `bindings.xytd.bak`，恢复逻辑见 [安装服务](../../src/xytd_cam/modules/installer.py)。 |
| 开发态 | [dev_dock.cmd](../../scripts/dev_dock.cmd) 使用 `dist/XYTD_Runner/XYTD_Runner.exe` 和当前仓库的 `src/`。[F11 脚本](../../scripts/bind_dev_hotkey.py) 管理开发快捷键。 |

## 配置与日志

- **安装配置** 位于 `<安装目录>/install_config.json`，记录安装关联和 Step 命名预设。安装路径默认优先 `D:/XYTD_CAM`，无 D 盘时用 `C:/XYTD_CAM`。先核对目录用途，避免与源码仓库混用。
- **Step 命名** [读取逻辑](../../src/xytd_cam/core/step_naming.py) 优先使用用户偏好的 `step_naming`，缺失或不可用时读取安装预设。偏好路径优先取 `XYTD_THEME_PREFS_PATH`，通常为 `%APPDATA%/XYTD_CAM/dock_prefs.json`，无 AppData 配置时回退到用户主目录下的 `.xytd_cam_dock.json`。
- **单体图与贴片图配置**　2026-12-21，两者共用偏好文件中的 `makedwg_frame` 保存图框字段及填充率，分别用 `makedwg_layout_dwg`、`makedwg_layout_smt` 保存行列间距和列数。单体图另在排版偏好中保存名称开关、字高和间距，长期[图层规则](../../specs/makedwg.md#图层规则设置)单独存放在同目录。临时修改按料号和 Step 在工作台会话内恢复。见[排版与预览](../../specs/makedwg.md#排版与预览)。
- **别名与偏好保存**　2026-12-21，显式别名优先于其他角色的内置回退，禁止保存跨角色重名。先找精确名，再按能匹配该变体的最长别名区分角色。历史配置若有重复显式别名，应先改正。主题、侧栏与 Step 映射共用支持 UTF-8 BOM 的读取及临时文件替换，只合并各自的变更。解析失败时保留原文件。见[偏好与角色测试](../../tests/test_step_naming.py)。
- **应用日志** [logging_utils.py](../../src/xytd_cam/core/logging_utils.py) 优先取 `XYTD_LOG_DIR`，否则在可执行文件目录或源码仓库根目录的 `logs/` 下写入 `xytd_cam_YYYYMMDD.log`。运行中目录被清理后，下次写入会重建目录。
  - 2026-12-21 离线核验。[工作台工具](../../src/xytd_cam/ui/base_dialog.py)在弹出错误框前记录窗口标题、报错标题和详情。点「打开日志目录」可查看工作台当天的日志。[Runner](../../src/xytd_cam/app_runner.py) 将 RPC 异常堆栈写入自己的应用日志，独立开发 Runner 默认写到 `dist/XYTD_Runner/logs/`。
- **故障诊断中心**　2026-12-21 核对工作台源码。[诊断窗口](../../src/xytd_cam/ui/diagnostic_center.py)读取应用日志目录的 `xytd_faults.sqlite3`。[故障库](../../src/xytd_cam/core/diagnostics.py)在启动、读写记录时清理超过 30 天的记录，写入时按 100 MiB 上限优先淘汰最早记录。普通日志和导出的 ZIP 不在清理范围内。同一天内，工具、错误、操作参数和异常位置等相同的故障间隔不超过 60 秒时合并，保留最近一次详情及累计次数。今日和近 7 天按最近发生日期统计合并后的记录数。
  - 工作台记录工具启动、统一报错弹窗、后台任务失败及捕获到的未处理异常。部分选层、输入提示只进普通日志。严重故障包含未捕获的异常和结果未确认等提示。无可信结果时须核对现场，不能依据记录推断写入或回滚成功。
  - [请求关联](../../src/xytd_cam/core/diagnostic_trace.py)使用现有 RPC 请求文件名中的编号。Runner 仅在失败时把有界摘要写入应用日志（含请求期间 `log-genflex*`/`log-genesis*` 增量日志片段与环境/机台 Hook 哈希指纹，采集逻辑位于 [diagnostic_snapshot.py](../../src/xytd_cam/core/diagnostic_snapshot.py)），工作台只匹配该编号在当天或前一天日志末尾 256 KiB 内的结构化行。未收到摘要时保留工作台侧信息，避免拿邻近请求代替。成功请求的诊断采集不读取 Genesis 日志正文或计算 Hook 哈希；请求、回执、工艺指令和重试规则不变。
  - [导出](../../README.md#故障诊断中心)含故障摘要、运行环境、操作记录、异常堆栈、Genesis 通信、应用日志、Genesis 原生日志和现场快照八项；诊断中心详情区通过 `detail_summary` 同步预览脱敏后的关键诊断摘录，兼容旧历史记录。最近 20 次 RPC 操作只记时间、工具、动作和耗时。本次任务最多保留 8 个请求，每个失败请求最多保留末尾 120 条命令的白名单协议参数摘要、状态和耗时，以及最多 40 条脱敏日志事件摘要（不写入任意自由文本或工单路径）。钻带逐行核验失败时，Runner 本地日志记录异常原行；诊断包的 `应用日志.log` 末尾附同请求首组异常的展平层、行号、毫米和英寸图元，每种单位最多 4096 个字符，缺行或截断会标记。不同异常原行分别记录。导出时移除工单字段、Gateway 路径并遮盖已知料号、用户名和常见绝对路径。无自动上传，不附生产文件、BOM、截图或整天日志。原始错误文字仍可能包含现场资料，分享前须检查。见[离线回归](../../tests/test_diagnostics.py)。
- **Genesis 日志** [活动上下文](../../src/xytd_cam/core/genesis_client.py) 查找 `log-genflex*`，常见目录为 `C:/tmp`。2026-12-26 [轮转回归](../../tests/genesis_log_cases.py)核对了 Runner 按需拼接同目录、同进程最近两段日志的行为。请求内检测到日志替换或截短时重新选段。最新日志为空时不取旧页，写入前的 `live=True` 校验仍以当前编辑页面为准。采集器候选目录见 [recorder.py](../../src/xytd_cam/modules/recorder.py)。宿主日志位置示例为 `<Genesis 根目录>/logs/GFX.*`。
