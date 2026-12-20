# 鑫盈通达工程自动化（XYTD_CAM）

面向闭源单线程桌面宿主 **Genesis 2000** 的**进程外自动化控制平面（Out-of-Process Control Plane）**与**绞杀者迁移平台（Strangler Fig Platform）**，集成 25 个工艺入口、单文件图形化安装包与独立 **Trace Artifact** 需求采集器，原生兼容 **Windows 7 64 位 / Windows 10 / Windows 11**。

---

## 1. 当前状态与交付总览（V2.82）

| 维度 | 当前状态 |
| :--- | :--- |
| **当前版本** | 套件总版本 **`V2.82`**（`APP_VERSION`）· 各业务模块独立计版（`MODULE_VERSIONS`）· 需求采集器独立版本 **`V1.6`**（`RECORDER_VERSION`），单一真源：`src/xytd_cam/ui/tokens.py` |
| **小改动发版规则** | 修复缺陷、微调界面或调整工艺参数时，套件及有改动的模块各自按十进制递增 **0.01**，保留两位小数。例如套件 V2.7 → V2.71 → V2.72，未改动的模块和采集器沿用原版本。 |
| **运行架构** | **Out-of-Process Extension Host** + **Claim-Check RPC**：`XYTD_Dock.exe`（常驻非模态 UI 宿主，PE GUI）与 `XYTD_Runner.exe`（零 PyQt5 瞬态无头执行宿主，PE Console）共享 `_internal/` 运行库 |
| **核心功能模块** | **25 个工具入口**（6 大制程分组：**原稿处理** 9 项、单只处理 4 项、**钻孔处理** 2 项、SET处理 1 项、PNL处理 5 项、资料输出 4 项） |
| **分发安装包** | 单文件图形安装包 `dist/XYTD_CAM_Setup_V2.82.exe`（UAC 提权、自动探测 Genesis 根目录、可选 Step 命名习惯预设、绑定 `F10`、支持覆盖升级与一键卸载还原） |
| **Trace 采集器** | 独立免安装单文件 `dist/XYTD_Recorder_V1.6.exe`（免提权、独立计版、继承深浅记忆主题，旁路采集 `log-genflex*` 导出三件套 `.zip`） |
| **技术栈** | **Python 3.8.10 64-bit**（`py -3.8`） + **PyQt5 5.15.11** + **PyInstaller 6.22.3**（锁文件：[requirements.txt](requirements.txt)） |
| **门禁与测试** | `tests/` 使用 Python 3.8 执行全量单元测试 + [scripts/check_release.py](scripts/check_release.py) **8 项架构适应度函数（Architectural Fitness Functions）**（禁用词、版本单源同步、18 对循环导入自动发现、零 Qt Runner AST 门禁、`ui/modules/core` `hiddenimports` 同步、`README.md` 本地死链检查、Runner/代理/动作白名单 契约一致性、Win7/Genesis 与高危选区写命令隔离 AST 守卫） |

### 版本变更记录

| 版本 | 日期 | 主要变更 |
| :--- | :--- | :--- |
| **V2.8** | 2026-12-16 | **新增原稿处理九入口与线宽线距重构（`line_check` → `V1.16`）**：<br>1. **原稿处理九入口**（`prepare_origin` / `zero_point` / `tidy_outline` / `build_profile` / `construct_pads` / `select_pad` / `analyze_width_spacing` / `delete_plus_layers` / `copy_edit`，均 `V1.0`）：按中心线归零并同步 Profile、整理外形统一 r1 并检查异常轮廓、建立/更新 Profile、焊盘转 PAD 经临时层与铜面对比后逐层写回并支持回滚、清理 `+++` 层、拷贝单片不覆盖已有单片、一键整理原稿；<br>2. **线宽线距重构**：按实际铜面与线路中心线测量，支持五类间距、同网络/跨层、网格铜/泪滴/渐变及密集填充区处理，线宽与线距仅统计勾选层；补充公英制输入兼容，界面分类与 Genesis 定位同步；<br>3. **依赖与打包**：引入项目内隔离的 Shapely 1.8.5.post1（`.line_deps`，不改全局环境），同步打包与发布检查，修复开发态 `--dev-src` 冻结 Runner 的依赖加载；<br>4. **验收**：全量 **783 项单测**与 `check_release.py` 通过；Genesis 实机验收待现场复测。 |
| **V2.71** | 2026-12-15 | **槽孔+2**（`slot_add_one` `V1.51`）每次将所选层的槽孔刀径增加 2 µm，保留成品孔径、圆孔刀、冲突拦截和写后复核。 |
| **V2.7** | 2026-12-15 | **沉淀统一界面布局与交互直觉准则（[design.md](design.md) §4–§5）+ 全站两批次 16 窗体视觉与交互重构（`add_mark_smt` → `V1.10`、`stretch_edge` → `V1.7`、`line_check` → `V1.15`、`align_frame` → `V1.12`、`output_gerber` → `V2.4`、`makedwg` → `V1.13`、`fengbian_2l/4l` → `V1.7`、`gold_area` → `V1.14`、`slot_add_one` → `V1.5`、`endhole` → `V1.10`、`output_drl` → `V1.13`、`output_dxf` → `V1.14`、`output_tgz` → `V1.7`、`RECORDER_VERSION` → `V1.6`；未改动的 `delete_dup_hole` `V1.7` 与 `netlist_compare` `V1.5` 保持原版不变）**：<br>1. **设计规范升级与底栏防撑宽（[design.md](design.md)、[base_dialog.py](src/xytd_cam/ui/base_dialog.py)）**：新增空间几何直觉优先、接近性聚合、零嵌套卡片（`14 → 10 → 6` 同心圆角）、控件语义解耦与暗夜 `brand_fg` 对比度红线；统一底栏 `status_label` 截断防撑宽；<br>2. **第一批 5 大核心工艺窗体重构**：[add_mark_smt_window.py](src/xytd_cam/ui/add_mark_smt_window.py)（`QPainter` 等比板框空间蓝图 + 2×2 坐标矩阵 + 2 列层芯片零滚动）、[stretch_edge_window.py](src/xytd_cam/ui/stretch_edge_window.py)（十字可点击四边画布 + 自动吸附带 + `SegmentedControl`）、[line_check_window.py](src/xytd_cam/ui/line_check_window.py)（三位一体同心内圆角仪表卡 + `brand_fg` 主值 + 折叠报告摘要）、[align_frame_window.py](src/xytd_cam/ui/align_frame_window.py)（高度契合视差标尺图 + 置顶 `StatusBanner` + 父子折叠规格联动）、[output_gerber_window.py](src/xytd_cam/ui/output_gerber_window.py)（顶栏热刷新 + `LayerSelectCard` 零重建筛选 + 单层涨缩 `×` 芯片 + 两行呼吸涨缩按钮）；<br>3. **第二批全站规范与暗夜主题收口（11 窗体）**：[dock_window.py](src/xytd_cam/ui/dock_window.py) 与 [installer_window.py](src/xytd_cam/ui/installer_window.py) 将 Step 命名预设升级为 `SegmentedControl`，侧栏图标扩至 `28×28` 并收拢空分组占位；[recorder_window.py](src/xytd_cam/ui/recorder_window.py) 仅录制中展开「记一笔」并在监控区回显时间轴备注；[gold_area_window.py](src/xytd_cam/ui/gold_area_window.py) 改用 `brand_fg` 主值并新增 `GTL/CT`、`GBL/CB` 单/双面状态芯片条；[slot_add_one_window.py](src/xytd_cam/ui/slot_add_one_window.py) 解耦点勾选与点行预览并补齐深色箭头刷新；[endhole_window.py](src/xytd_cam/ui/endhole_window.py) 钻孔单选行改用单选圆点并在右卡新增 `QPainter` 尾孔排布示意图；[makedwg_window.py](src/xytd_cam/ui/makedwg_window.py) 收敛两阶段唯一主操作重心至底栏消除双绿色按钮冲突；[fengbian_window.py](src/xytd_cam/ui/fengbian_window.py) 与 [output_drl_window.py](src/xytd_cam/ui/output_drl_window.py) / [output_dxf_window.py](src/xytd_cam/ui/output_dxf_window.py) / [output_tgz_window.py](src/xytd_cam/ui/output_tgz_window.py) 全面补齐顶栏热刷新、双主题收口、移除无效 `line-height` 并以 `不可撤销` 徽标 + `?` 提示取代常驻多行说明；<br>4. 批量拉边窗口随可见内容调整最小尺寸，避免贴边范围和参考图层被压扁。GBR、DXF 和钻带的涨缩尾缀前统一使用一个空格。钻带输出新增 X+1/Y+4、X+2/Y+5 两组涨缩预设。全量 **637 项单测**与发布门禁全绿。 |
| **V2.6** | 2026-12-15 | **统一 4 语义角色 Step 命名识别体系 + 跑单体图自适应紧凑排版与标准 A0 矢量图框 + DXF 轮廓与无损删重线重孔融合（`makedwg` → `V1.12`、`netlist_compare` → `V1.5`、`add_mark_smt` → `V1.9`、`align_frame` → `V1.11`、`gold_area` → `V1.13`、`output_dxf` → `V1.13`、`output_gerber` → `V2.3`、`output_drl` → `V1.12`；其余模块与采集器保持原版不变）**：<br>1. **语义角色配置与安全匹配引擎（[step_naming.py](src/xytd_cam/core/step_naming.py)）**：抽象 `orig`/`edit`/`set`/`pnl` 4 语义角色，内置两套预设（`orig_edit` / `net_pcs`）与精简兼容别名（`orig/net`、`edit/pcs`、`set`、`pnl/panel`）；遵循「个人主名 → 个人扩展别名 → 内置兼容别名」精确匹配优先 + 安全分隔变体（`pnl1`/`pnl-2`/`pcs_a` 命中，杜绝 `offset`/`netlist` 误判与跨角色抢占）；采用 `%APPDATA%\XYTD_CAM\dock_prefs.json` ＞ `install_config.json` 分层持久化，规避 UAC 提权路径错位并实现 Dock 与独立 Runner 热更新共享；<br>2. **7 个业务模块全量去硬编码**：`netlist_compare` 自动识别原稿与单片并动态展示实际 Step 名；`output_drl` 前置删重孔升级为「关联单片 + 主拼板 + 当前导出 Step（去重）」，覆盖 `pcs` 及多拼板 `pnl-2`；`output_dxf` 按单片与拼板角色执行预处理；`output_gerber` 按角色自动加拼板前缀与预选网检 Step；`gold_area`/`align_frame`/`add_mark_smt` 同步改用角色判定与动态提示（`align_frame` 同步排除 `f01` 及 `drill` 类型钻孔层，不再对钻孔层执行顶边 `-FK` 文字打散）；<br>3. **工作台设置弹窗与安装器首屏预设（[dock_window.py](src/xytd_cam/ui/dock_window.py)、[installer_window.py](src/xytd_cam/ui/installer_window.py)）**：侧栏底栏新增矢量齿轮入口打开「Step 命名规范」弹窗（一键切预设、4 角色逗号别名编辑、恢复默认、保存即生效）；安装器首屏新增「Step 命名习惯」单选预设并支持重装自动回显；<br>4. **跑单体图分组同行拼接与原生高清 CAD 图框（[makedwg_frame.py](src/xytd_cam/core/makedwg_frame.py)、[makedwg.py](src/xytd_cam/modules/makedwg.py)、[makedwg_window.py](src/xytd_cam/ui/makedwg_window.py)）**：保留 10 大工艺分组顺序（同组不拆散），允许多个短分组同行拼接，按板子尺寸自适应计算标注间距并将净空区富余空间均匀分配给行列间距撑满图框（四边各留约 7% 余量）；生成阶段将纯净 1:1 单体图置于 `{step}-dwg`、极简参考框置于独立层 `{step}-dwg-frame` 同屏预览；导出阶段直接向 Genesis `AC1015` DXF 注入原生 `LWPOLYLINE` 粗框（等比物理宽 + 打印线宽双保险）、实心 `DONUT` 圆点、6 层经典配色与原生 TrueType 宋体 `TEXT`（`\U+XXXX` 防乱码、防溢出、高清打印可编辑），自动填入 `<料号>-单体图` 与当天日期；窗体新增「添加标准图框」开关与「图框设置」弹窗持久化绘图/审核/QAE/批准/版本/更改说明；<br>5. **DXF 输出无损删重线重孔融合（[output_dxf.py](src/xytd_cam/modules/output_dxf.py)、[output_dxf_window.py](src/xytd_cam/ui/output_dxf_window.py)）**：将 `valor_dfm_nflr`（删 `0..508 µm` 被覆盖线/弧）与 `valor_dfm_nfpr`（删重复/钻过 NPTH 孔）无损融入单一默认开启开关「轮廓与去重预处理」；仅作用于勾选要导出的层，全部在临时层上经 `isolated_layer_scope` + `pp_layer=.affected` 隔离执行（单片 `ROLE_EDIT` 顺序跑去重+转轮廓+熔合，拼板 `ROLE_PNL` 跑板边去重+转轮廓，单只无拼板照常导出），原层零修改，检查表非零即中止并按矩阵差集彻底清理临时层；<br>6. **免打包真机热调试模式（[app_runner.py](src/xytd_cam/app_runner.py)、[rpc_bridge.py](src/xytd_cam/core/rpc_bridge.py)、[dev_dock.cmd](scripts/dev_dock.cmd)、[bind_dev_hotkey.py](scripts/bind_dev_hotkey.py)）**：新增开发态 `--dev-src` 源码直通加载（冻结正式版完全隔离零影响），支持通过 `scripts/bind_dev_hotkey.py` 绑定 `F11` 开发快捷键或运行 `scripts\dev_dock.cmd` 零打包直连本机 Genesis 实时调试最新前后端源码；全量 **633 项单测**与发布门禁全绿。 |
| **V2.5** | 2026-12-15 | **保留 V1.58 护眼松绿 QSS 视觉与液态水花动画前提下，无损吸纳 V2.0 前端性能、修复与架构收敛（`endhole` → `V1.9`、`output_gerber` → `V2.2`、`slot_add_one` → `V1.4`、`fengbian_2l/4l` → `V1.6`；其余模块与采集器保持原版不变）**：<br>1. **接回 3 项已保留后端优化与修复 2 项前端缺陷**：[dock_window.py](src/xytd_cam/ui/dock_window.py) 接回封边 `run_if_ready()` 单次 RPC 并改为子窗体按需延迟导入；[endhole_window.py](src/xytd_cam/ui/endhole_window.py) 与 [slot_add_one_window.py](src/xytd_cam/ui/slot_add_one_window.py) 接入 `tools_by_layer` 预取缓存（点选层免二次 RPC），并修复 `EndholeWindow` 顶栏刷新未重读工单与钻孔层；[output_gerber_window.py](src/xytd_cam/ui/output_gerber_window.py) 修复导出忙态漏锁常用涨缩按钮 `btn_common_scale`；<br>2. **缓存与自绘去抖动（像素级保真）**：[tokens.py](src/xytd_cam/ui/tokens.py) 缓存 QSS 拼接、[window_utils.py](src/xytd_cam/ui/window_utils.py) 缓存矢量图标与高分屏 Logo 并统一 `single_instance_guard()`；[base_dialog.py](src/xytd_cam/ui/base_dialog.py) 收敛 `LayerSelectCard`/`LayerSelectRow`/`ToggleOptionRow` 自绘渲染与 `CopyButton`/`StatusBanner`/`reload_step_context`，消除选层行悬停局部 `setStyleSheet` 重排；<br>3. **窗体基座收敛与预览解耦**：合并全部 18 个窗体双层壳类（保留 `.dialog`/`.widget` 兼容属性），全部离线预览夹具集中抽离至 [preview.py](src/xytd_cam/ui/preview.py)，全量 **554 项单测**与 8 项发布门禁通过。 |
| **V2.4** | 2026-12-14 | 精简套件与安装器的 Qt 插件和翻译文件，安装向导复用套件内的 PyQt5 运行库与图标，移除未启用的主题音效。 |
| **V2.3** | 2026-12-14 | 沉镀金面积计算 `V1.12` 修复 `1S` 单面板保留 `GBL`、缺少 `CB` 时无法计算的问题。顶面齐全时只算 `GTL/CT`，其他料号仍检查缺层。 |
| **V2.2** | 2026-12-14 | **沉镀金面积计算支持单面板自适应（`gold_area` → `V1.11`；其余 15 模块与采集器保持原版不变）**：<br>1. **单/双面按配对自适应（[gold_area.py](src/xytd_cam/modules/gold_area.py)、[contracts.py](src/xytd_cam/ui/contracts.py)）**：`GoldAreaContext` 新增向后兼容字段 `active_sides`；双面板（`gtl+ct` 与 `gbl+cb` 齐备）保持既有口径不变；单面板（仅 `gtl+ct` 或仅 `gbl+cb` 存在，如 `1s43586a0`）仅对实际存在的覆盖膜层做一次隔离拍平填铜（绝不碰线路层），`exposed_area` 填入主面 `layer1`/`mask1` 并将 `layer2=`/`mask2=` 留空；任一面半边残缺或四层全缺仍严格拦截且不回退 `gts`/`gbs`；<br>2. **前端口径同步（[gold_area_window.py](src/xytd_cam/ui/gold_area_window.py)）**：根据 `active_sides` 动态展示单/双面口径提示（如 `PNL · 单面 gtl/ct 开窗`）并更新帮助提示文案；<br>3. **回归验收**：补齐顶面单板、底面单板、大小写保留、8 种半边残缺与四层全缺拦截、单面残留层清理、RPC 往返及 UI 冒烟断言，测试总数 540 → **545 项**全绿。 |
| **V2.1** | 2026-12-14 | 保留 V2.0 后端的全部性能优化与架构整理，前端恢复 V1.58 原生护眼松绿 QSS 界面及暗夜松林深色主题。 |
| **V2.0** | 2026-12-14 | **全栈架构瘦身与运行性能大幅提速（前端源码压至 `5,668` 行 / `-54.5%`，18 窗体双向换肤提速 `5.4–8.4×`，发版门禁提速至 `2.3 s`）**：<br>1. **原生极速主题引擎（[window_utils.py](src/xytd_cam/ui/window_utils.py)、[base_dialog.py](src/xytd_cam/ui/base_dialog.py)、[liquid_theme.py](src/xytd_cam/ui/liquid_theme.py)）**：以 `_WorkbenchStyle(QProxyStyle("Fusion"))` + `QPalette` + `_StyledLabel` 替代运行时 12.8 KB QSS 全量重排，18 窗体打开态深浅双主题切换由 `394 ms` 降至 `47–73 ms`；<br>2. **前端基座收敛与缺陷根治**：抽取 `LayerSelectCard`、`LayerSelectRow`、`hbox`/`vbox`、`finish_tool`、`exec_service`/`exec_export` 等公共原语并统一 18 个窗体；修复无 `search` 的选层卡空指针、`EndholeWindow` 顶栏刷新未重读工单与钻孔层、忙态未锁 `btn_common_scale` 与选层控件，以及 `_PreviewDockService` 子类继承兼容；<br>3. **后端核心与构建提速**：统一工具注册与按需服务加载，封边合并为单次 RPC，钻孔预览复用刀具表，线宽检查增强直方图与实时图元回退，加速日志/矩阵解析与并行门禁检查；<br>4. **测试与门禁验收**：精简 UI 冒烟与双主题测试至 `778` 行并补齐 3 项回归断言；全量 **523 项单元测试**、`check_release.py --check-dist` 与全量产物打包通过（实体高分屏视觉复核与在线 Genesis 真机联调待现场复测）。 |
| **V1.58** | 2026-12-14 | **精简贴边侧栏移除「最近常用」+ 根治 DXF 导出后点「输出 GBR」必跳 `SET` 的日志组追踪缺陷（16 个业务模块与采集器保持原版不变）**：<br>1. **侧栏减法（[dock_window.py](src/xytd_cam/ui/dock_window.py)、[tokens.py](src/xytd_cam/ui/tokens.py)、[design.md](design.md)）**：彻底删除搜索框下方冗余的「最近常用」区块、对应胶囊样式与 `recent_tools` 持久化写入（兼容忽略并清理旧配置键）；<br>2. **根治 DXF → GBR 活动 Step 误跳 `SET`（[genesis_client.py](src/xytd_cam/core/genesis_client.py)）**：实机 `log-genflex*` 取证证实，DXF 轮廓预处理在 `pnl` 组（如 `group=5`）发出 `open_entity,name=set (5)` 时行尾括号记录的是发出方会话组；修复 `parse_active_step_from_log()` 不再用发出方 `group_id` 覆写 `open_groups[group_id]`，一律通过 `pending_opened` 等待后续 `set_group` 或目标组交互命令绑定，并同步修正有效组判断由 `> 0` 改为 `>= 0` 以完整支持 `group=0` 全生命周期；<br>3. **回归验收**：4 份历史触发跳变的实机日志全部回放验证返回 `pnl`；新增 4 项日志状态机与 `group=0` 回归用例并更新侧栏冒烟测试，测试总数 525 → **529 项**全绿。 |
| **V1.57** | 2026-12-14 | **重构「线宽线距检查」底层 Step 绑定与可视化高亮定位引擎（`line_check` → `V1.13`；其余 15 模块与采集器保持原版不变）**：<br>1. **显式 Step 绑定四合一（[line_check.py](src/xytd_cam/modules/line_check.py)）**：`run()` 与 `locate()` 均以选定 Step 为唯一真相并显式执行 `open_step(job, step)`（`open_entity` + `AUX set_group`），彻底根治关窗/切步后 `gateway -> script_run` 落在残留组导致 `edit`/`pnl` 跨步张冠李戴；<br>2. **最小线宽一目了然**：解析 `L` 线段真实中点与图元长度；点「查看」先清杂层孤立目标线路层，调用 `filter_highlight` 高亮该层全部最小 D 码走线 + `sel_single_feat` 选中中点目标线，按线宽/线长自适应计算人眼舒适视野（`3×3 mm ~ 30×30 mm`）；<br>3. **最小线距原生箭标 + 无痕收尾**：检出线距时以 `chklist_res_close(mode=hide)` 隐藏结果窗但保活内存；点「查看」直接唤起 `chklist_res_show` + `sel_category` + `goto_measure` 绘制 Genesis 原生高亮箭标并拉至舒适视野（结果被手关时自动降级局部高亮兜底）；新增 `close_results` RPC 动作，关闭窗体时后台自动卸载结果并清高亮；<br>4. **回归验收**：补齐契约/RPC/Runner/前端联动与定位容错回归测试，测试总数 509 → **525 项**全绿。 |
| **V1.56** | 2026-12-14 | **修复「线宽线距检查」第二阶段 `pp_spacing` 越界报错 `58006`（`line_check` → `V1.12`；其余 15 模块与采集器保持原版不变）**：<br>1. **对齐 Genesis `signal.erf` 硬上限（[line_check.py](src/xytd_cam/modules/line_check.py)）**：核实 `valor_analysis_signal` 的 `pp_spacing` 定义范围为 `0..20 mil`（`508 µm = 0.508 mm`），将第二阶段复测上限由 `2540` 修正为 **`508` µm（`0.508 mm`）**，消除 `$dml_act $58006 Floating parameter out of range`；<br>2. **`VOF/VON` 保护与优雅降级**：第二阶段 `chklist_cupd` 改由 `VOF` 保护并在 `finally` 恢复 `VON`（防极端自定义 ERF 上限更低时中断脚本管道引发连环 `[Errno 22]`）；若被 Genesis 拒绝则跳过二次 `chklist_run`，无损保留首轮 `0.254 mm` 阈值结果并正常收尾；<br>3. **界面与回归同步**：同步 [line_check_window.py](src/xytd_cam/ui/line_check_window.py) 口径说明与 `> 0.508` 预警断言，新增 `58006` 拒绝降级及 `VON` 异常回归测试，测试总数 507 → **509 项**全绿。 |
| **V1.55** | 2026-12-14 | **根治网络对比/TGZ `units 142001` 报错 + 线宽线距检查免存盘实时取数、大间距自适应与醒目异常提示（`netlist_compare` → `V1.3`、`output_tgz` → `V1.5`、`line_check` → `V1.11`；其余 13 模块与采集器保持原版不变）**：<br>1. **根治 `COM units,type=mm status=142001`**：移除未绑定 Graphic Editor Step 组的 [netlist_compare.py](src/xytd_cam/modules/netlist_compare.py) 与 [output_tgz.py](src/xytd_cam/modules/output_tgz.py) 中多余的 `metric_units()` 编辑器单位切换，避免在 `inch` 状态下向非图形会话发 `COM units` 触发 `$edt_cres $142001 Internal error`；<br>2. **线宽线距实时内存读图元与两阶段自适应间距（[line_check.py](src/xytd_cam/modules/line_check.py)）**：改用 `DO_INFO -t layer -d FEATURES`（`units=inch`）免存盘直接读取内存图元（解决未保存时磁盘 `features` 为 0 字节导致漏读粗线 D 码的问题），并实时探测空层与无走线层（全空层直接短路跳过 DFM）；线距检测默认 `0.254 mm` 保持密板极速，非空层首轮五类间距全 0 时自动放大至 `2.540 mm` 复测并跳过无意义空分类快照；<br>3. **线宽线距窗体内醒目警示（[line_check_window.py](src/xytd_cam/ui/line_check_window.py)）**：左卡空层直接标注琥珀色 `空层` 徽标；右卡顶部新增高对比琥珀/红色警示横幅（`status_warn` / `status_danger`），双指标卡按语义分别呈现 `空层`、`无走线`、`> 2.540` 或异常红态（支持浅/深双主题实时联动）；<br>4. **回归验收**：补齐 `142001` 防回归、内存图元解析、全空短路、两阶段放大、RPC 契约往返与前端醒目提示单测，测试总数 502 → **507 项**全绿。 |
| **V1.54** | 2026-12-14 | **根治 `work_layer 131004` 实机报错与断管 + 5 个新功能窗体按 `design.md` 重新排版（`delete_dup_hole` → `V1.6`、`gold_area` → `V1.9`、`line_check` → `V1.10`、`netlist_compare` → `V1.2`、`slot_add_one` → `V1.2`、`add_mark_smt` → `V1.7`、`endhole` → `V1.7`；其余 9 模块与采集器保持原版不变）**：<br>1. **根治 `work_layer 131004` 及 `VON` 次生 `[Errno 22]` 断管**：`GenesisClient` 补充读取 `get_disp_layers()`，`preserve_editor_state()` 退出时先恢复原显示层（槽位 1..4，确保原 `work_layer` 已显示）再还原工作层与影响层，并在清理/还原期间以 `VOF`/`VON` 防护避免非致命状态码中断脚本管道；`isolated_layer_scope(..., work_layer=...)` 在切换工作层前强制先 `display_layer(..., display="yes")`；同步修正 `add_mark_smt` 与 `endhole` 中 `clear_layers` 与隔离作用域顺序冲突；<br>2. **5 个新功能窗体精简重排（对齐 [design.md](design.md)）**：在 `tokens.py` / `base_dialog.py` 新增通用 `?` 圆形悬浮提示徽标（`make_help_badge`）与铜琥珀 `warn` 警示徽标；移除「删除重孔」「沉镀金面积计算」「线宽线距检查」「网络对比」「槽孔尾数+1」5 窗体的常驻大段口径说明、裸露 Markdown 符号与重复表单行，统一折入标题旁 `?` 悬浮提示，精简顶栏副标题杜绝长料号截断；<br>3. **回归与实机渲染验收**：新增 Genesis `131004` 严格状态机回归测试与 5 窗体浅/深双主题 PyQt5 零截断几何校验，测试总数 501 → **502 项**全绿。 |
| **V1.53** | 2026-12-14 | **全仓图层隔离收口（Phase 2）与高危选区写命令 AST 静态门禁（`makedwg` → `V1.10`、`output_dxf` → `V1.10`、`fengbian_2l/4l` → `V1.4`、`align_frame` → `V1.8`、`stretch_edge` → `V1.5`；其余 10 模块与采集器保持原版不变）**：<br>1. **剩余 5 个模块全量接入 `isolated_layer_scope` / `preserve_editor_state`**：`fengbian`、`align_frame`、`stretch_edge`（保留预选框且退出还原现场）、`makedwg`（保留生成后停留 `<STEP>-dwg` 体验，内部临时变换全受隔离）与 `output_dxf`（同步修复 `edit` 轮廓预处理 `sel_cut_data` 此前缺少 `affected_layer` 隔离的隐患）；<br>2. **高危选区写命令 AST 门禁上线**：[scripts/check_release.py](scripts/check_release.py) 新增过程内 AST 静态守卫，强制所有 `sel_cut_data` / `sel_delete` / `sel_line2pad` / `sel_transform` 调用必须位于 `with ...isolated_layer_scope(...)` 作用域内，从静态编译期永久阻断全局影响层状态泄露；<br>3. **回归验收**：补齐 5 模块现场还原测试与 AST 违规夹具单测，测试总数 499 → **501 项**全绿，9 项发版门禁全部通过。 |
| **V1.52** | 2026-12-14 | **统一编辑器图层状态隔离与现场恢复原语（Phase 1：`gold_area` → `V1.8`、`delete_dup_hole` → `V1.5`、`endhole` → `V1.6`、`add_mark_smt` → `V1.6`；其余 12 模块与采集器保持原版不变）**：<br>1. **`GenesisClient` 新增统一隔离原语**：依据 `C:\genesis\e105\all\helps\line\editor` 核验的 `get_work_layer` / `get_affect_layer` 命令，新增 `get_editor_layer_state()`、`preserve_editor_state()` 与 `isolated_layer_scope()`；支持进入前快照、前导清场隔离、退出时清选并还原工程师原工作层与影响层，遇 `GenesisCommunicationError` 断管短路防连环 `[Errno 22]` 且绝不覆盖主异常；<br>2. **首批 4 个高危写/选中模块迁移**：`gold_area`（删掉手写隔离样板与强制切回 `gtl`，删除临时层后恢复现场）、`delete_dup_hole`、`endhole`、`add_mark_smt` 统一接入新原语，保护现场原有工作层与影响层；<br>3. **发布门禁与回归加固**：`check_release.py` 扩展至 8 项静态适应度函数（含 `core/` `hiddenimports` 同步、`README.md` 死链检查、Runner/Proxy/Protocol 契约一致性与 Win7/Genesis AST 守卫）；新增 11 项原语与现场恢复回归测试，测试总数 488 → **499 项**，门禁 9/9 通过。 |
| **V1.51** | 2026-12-14 | **V1.50 分支融合合入主支 + 全链路代码审查加固（`gold_area` → `V1.7`、`netlist_compare` → `V1.1`、`line_check` → `V1.9`、`slot_add_one` → `V1.1`、`delete_dup_hole` → `V1.4`、`output_drl` → `V1.10`、`endhole` → `V1.5`；其余 9 模块与采集器保持原版不变）**：<br>1. **消除高危回归与外部脚本强依赖**：清除 `rpc_bridge.py` 撤销 `.csh` 包装后残留的 60s–600s 响应轮询循环并收敛 `_GoldAreaProxy`/`_SlotAddOneProxy` 接口面；`netlist_compare` 彻底去壳改为纯原生 Genesis 命令链（移除 `script_run NetList.LT.exe` 与硬编码 `info_csh.9208`，无 `gko` 层自动跳过、补齐 `load_context(step=None)` 与前端缺 Step 拦截/刷新）；<br>2. **后端边界与多盘符加固**：`gold_area.py` 的 `sel_cut_data` 隔离复位改用 `try...finally` 强保护；`line_check.py` 改用 `genesis_roots()` 动态解析临时目录（兼容非 C 盘 Genesis）、校验 `chklist_run` 非零状态码并按运行 `stamp` 精准清理；`gold_area`/`line_check`/`slot_add_one`/`delete_dup_hole`/`netlist_compare` 统一大小写不敏感匹配并保留 `STEPS_LIST` 原始大小写名称；`output_drl.py` 前置删重孔去重矩阵查询与多余 `open_step`；<br>3. **前端体验与双主题统一**：`BaseToolDialog` 新增公共 `sync_step_combo()`，融合并推广至 `gold_area`/`slot_add_one`/`delete_dup_hole`/`line_check` 顶栏刷新（切新工单同步更新 `STEP` 列表、同工单留步、`gold_area` 缺层不自动弹必败错）；补齐 `endhole`/`slot_add_one`/`delete_dup_hole`/`line_check` 深浅主题实时换肤刷新；<br>4. **门禁与回归补全**：剔除临时文件 `.tmp_probe2.py`；`check_release.py` 循环导入检查扩至 10 对；`test_rpc_codec.py` 覆盖 16 模块全部 62 个 DTO；`test_liquid_theme.py` 纳入全部新增窗体联动验证，测试总数 467 → **477 项**。 |
| **V1.50** | 2026-12-13 | **加尾孔（`endhole` → `V1.4`）目标钻孔层由下拉改为平铺单选**：<br>1. 「目标钻孔层」下拉框改为直接平铺的勾选列表，**只显示 DRILL 层属性（`layer_type == drill`）的钻孔层**，非钻孔层（`pb.dxf`/`gto` 等）不再出现在列表；<br>2. 单选语义：点选某层即勾选并取消其它层，默认不选层；换 Step/刷新不自动补选；写入逻辑不变（仍一次只向一个钻孔层写入尾孔）；<br>3. **回归**：新增 1 项 UI smoke（DRILL 层过滤、无下拉框、单选切换、请求层名），测试总数 466 → **467 项**，门禁 5/5。 |
| **V1.49** | 2026-12-13 | **输出 GBR（`output_gerber` → `V2.0`）新增常用涨缩一键按钮**：<br>1. 「命名与涨缩设置」区在「固定到已选层」与「重置 1.0」之间新增「常用 0.9998/0.9995」按钮，点击一键填入 X/Y 现场常用涨缩并同步应用到已选层/已固定层，免去每次手工输入；<br>2. 默认值仍为 1.0（需手工点按钮才应用），可与「重置 1.0」来回切换；连续设两个 spin 时屏蔽中间态信号，只刷新一次后缀预览；<br>3. **回归**：新增 1 项 UI smoke（默认值、按钮文案、填入与层应用、重置往返），测试总数 464 → **465 项**，门禁 5/5。 |
| **V1.48** | 2026-12-13 | **新增「网络对比」工具（`netlist_compare` `V1.0`）**：<br>1. 按采集包 `需求采集_网络对比_20261213_222645.zip`（JOB=2p43217a0，orig↔edit）在「单只处理」菜单新增子菜单「网络对比」；<br>2. 一键直跑录制命令链：`script_run`（NetList.LT.exe，name 直传不套 csh，env1/2/3=JOB/STEP/ver、params=netlist）→ `units=mm` → 3×`info` 检查 → `open_entity(matrix)` → `matrix_layer_context(gko)` → `matrix_page_close` → `netlist_page_open` → 6×`netlist_recalc`/`netlist_ref_update`（orig→top、edit→bottom）→ `netlist_compare`（全部 filter 参数逐字固定、display=yes）；结果由 Genesis 自带窗口显示，不在本窗体复刻；<br>3. Step1/Step2 与所有参数严格照录制写死；`ver` 做成可填输入框（默认空，透传 env3）；缺 orig/edit Step 或任一命令失败即中止；`metric_units` 恢复单位；<br>4. 新增契约/RPC/执行器注册、UI 窗体、菜单与构建 hiddenimports；<br>5. **回归**：新增 11 项（命令链顺序、script_run 直传、ver 透传、info/矩阵/recalc/compare 参数、失败中止、单位恢复），测试总数 453 → **464 项**，门禁 5/5。 |
| **V1.47** | 2026-12-13 | **沉镀金面积：恢复填铜并把作用层锁死（`gold_area` `V1.6`）**：<br>1. 用户新采集包（22:44，仅一条 `sel_cut_data` 全参数）明确 **CT/CB 都要各填一次实心铜**，否则面积口径不对——撤销 V1.46 的「一刀切永久移除」；<br>2. 对比现场日志找到事故根因：V1.45 在 `flatten → work_layer=ct-/cb-` 后**直接**发 `sel_cut_data`、未隔离选中集，界面残留的 GTL/GBL 选中项被转成多边形；09:38 安全日志多一步 `sel_design2rout`；<br>3. 新方案用 Genesis 帮助支持的隔离组合：每次 `sel_cut_data` 前 `affected_layer(no,all)` → `affected_layer(yes,single,<ct-/cb->)` → `sel_clear_feat` → `sel_all_feat`（帮助均写「all the affected layers」），命令后 `sel_clear_feat` + `affected_layer(no,all)` 复位；**只改 CT/CB 临时层、绝不碰 GTL/GBL**；填铜失败即中止不发 `exposed_area`；<br>4. `sel_cut_data` 参数逐字照采集包，默认 Step 仍锁定 PNL；`specs/gold_area.md` 第 0 节改为「加回命令但严格隔离」，UI 口径/提示同步；<br>5. **回归**：新增 2 项（填铜 2 次+参数逐字、作用层隔离与失败中止），测试总数 451 → **453 项**，门禁 5/5。 |
| **V1.46** | 2026-12-13 | **只读红线修复：移除会改线路的命令、锁定 PNL（`gold_area` `V1.5`）**：<br>1. 现场 V1.45 跑完后报告 GTL/GBL 线路被改——根因是录制里的 `sel_cut_data` 被照抄进程序，而它帮助明确写「Transforms selected features to polygones/contours」，作用于**当前选中集**，界面上 GTL/GBL 有选中项时会被转成多边形；<br>2. **永久移除 `sel_cut_data`**，程序命令集合收敛为只读/只动临时层：`get_units`/`units`/`display_layer`/`work_layer`/`flatten_layer`（只读源层、新建临时层）/`exposed_area`/`delete_layer`；不执行 `sel_delete`/`matrix_delete_row`；<br>3. **Step 锁定回 PNL**（现场确认 EDIT 结果不对）：默认 `pnl`，提示行注明「不改线路层」；<br>4. 现场证据：`edit/layers/gtl/features` mtime 停在 22:12:21，早于 22:30/22:31 运行——改动只在内存未写盘，不存盘、重开 Step 即可恢复；<br>5. `specs/gold_area.md` 新增第 0 节「只读红线」为最高优先级约束；测试改为断言不发 `sel_cut_data`。 |
| **V1.45** | 2026-12-13 | **沉镀金面积按现场新录制纠正口径（`gold_area` `V1.4`）**：<br>1. 对比两份采集包发现原程序直接用 `ct`/`cb` 作 mask 算出的面积不对——现场要先在 EDIT 里「填铜」：两次 `flatten_layer` 把 `ct`→`ct-`、`cb`→`cb-`，`exposed_area` 的 `mask1/mask2` 必须用拍平层；<br>2. 按录制补齐两次 `sel_cut_data`（参数逐字）、显示/工作层切换、`dist_map=yes`，默认 Step 由 `pnl` 改为 `edit`（下拉仍可切）；<br>3. 面积回报后立即删除新增辅助层（`ct-`/`cb-`、选铜临时层、`dist_map` 层），上次残留的 `ct-`/`cb-` 先清再填铜；不执行 `sel_delete`/`matrix_delete_row`，避免误删既有数据；<br>4. 界面口径说明与 Step 提示同步更新；旧 `pnl` 实机数值（2004.56 mm²）标注为未填铜的旧口径，仅存档；<br>5. **回归**：新增 2 项（填铜顺序与 mask、残留辅助层清理），测试总数 449 → **451 项**，门禁 5/5。 |
| **V1.44** | 2026-12-13 | **「位置查看栏」改为在 Genesis 线路层显示具体位置（`line_check` `V1.8`）**：<br>1. 现场明确「不需要显示坐标，要显示在线路层的具体位置，这样才好查看」→ 撤掉两行 mm 坐标文本，改成每栏一个「查看」按钮，点一下让 Genesis 切到对应线路层并缩放到那一处；<br>2. 后端新增 `LineCheckService.locate`：`metric_units` 内 `display_layer(name=<层>,display=yes,number=1)` + `zoom_area`（测量点 ±0.5 mm，1mm × 1mm 窗口），退出恢复原单位，**只读**（只改显示状态与视图，不动图元、不动检查表结果）；<br>3. 契约新增 `LineCheckLocateRequest/Result` 并注册进 `rpc_codec`，RPC 桥接新增 `_LineCheckProxy.locate`、执行器 `line_check` 动作表加 `locate`；`LineCheckPlace` 保留坐标作内部定位用，界面/回显/复制结果均不再摊坐标；<br>4. 坐标口径不变：线距快照 mm、线宽 features inch×25.4；点「查看」后可在图形窗口直接看到 `gtl` 上那根线/那处间距，用来判定跑的命令是否正确；<br>5. **回归**：新增 5 项（定位命令顺序与单位恢复、线宽用自己的位置、无位置/未知类型/Genesis 失败不抛、RPC 新契约、UI 查看按钮联动），测试总数 444 → **449 项**，门禁 5/5。 |
| **V1.43** | 2026-12-13 | **新增「位置查看栏」（`line_check` `V1.7`）**：<br>1. 按现场要求，最小线距/最小线宽各给出**具体位置**（层 + mm 坐标）纯文本展示，不做跳转/高亮，专门用来判定跑的命令与取数口径是否有问题；<br>2. 最小线距位置取该最小值所属分类的快照首行（字段 4=层、5=x、6=y，单位 mm）；最小线宽位置取最小 D 码对应符号的第一条线段坐标（features 是 inch，×25.4 转 mm）；<br>3. 新增 `LineCheckPlace` 契约并随 `LineCheckResult` 过 RPC 编解码，两栏文本可选中，且随「复制结果」一并复制；回显附「位置（坐标 mm）」一行；<br>4. 实测 `2p43217a0`/`edit`：最小线距 `Circuit to circuit` → `gtl (7.5498, 16.3389) mm`，最小线宽 `r2.754` → `gtl (6.3129, 16.8303) mm`；<br>5. **回归**：新增 5 项（快照位置解析、features inch→mm、两值位置回报、RPC 嵌套 dataclass、UI 查看栏），测试总数 439 → **444 项**，门禁 5/5。 |
| **V1.42** | 2026-12-13 | **最小线宽改为「全部线路层 D 码取最小」（`line_check` `V1.6`）**：<br>1. 现场截图指出线宽报 **0.045 mm** 不对：那是结果窗口 `Conductor width` 分类的第一处测量（45.07 micron / 4826 处），与特征直方图 Lines List 的最小值 `r2.754 = 69.95 micron` 对不上，**不能当最小线宽**；<br>2. **口径改回 D 码并跨层取最小**：线宽恒跑**全部线路层**（GTL/GBL/L2~L11，勾选只影响 DFM 检查范围），实测 `gtl` `r2.754` 81 条 → **0.070 mm**、`gbl` `r4.334` → 0.110 mm，取最小 **0.070 mm / 81 处**，与直方图逐项对上；<br>3. **修掉 features 路径拿不到文件**：`GENESIS_EDIR` 是程序目录 `C:/genesis/e105`，数据根是上一级 `C:/genesis`，改用 `genesis_roots()` 逐级兜底（此前永远读不到，才被迫走 DFM）；<br>4. **修掉符号索引取错**：行尾 `<dcode>` 是孔径编号，符号在第 6 列（线段）/第 8 列（圆弧），按行尾取会算错线宽；<br>5. **修掉读到旧层目录**：同层存在 `gtl`（当前）与 `1.gtl`（旧的补偿前数据），改为同名优先、带前缀取最新修改；<br>6. 条数按**线段**报（对齐 Lines List 计数，圆弧同符号不计入）；`Conductor width` 降为兜底；<br>7. **回归**：新增 5 项（跨层取最小、D 码优先于结果窗口、无 features 时兜底、数据根解析、符号列与条数口径），测试总数 434 → **439 项**，门禁 5/5。 |
| **V1.41** | 2026-12-13 | **跑完自动关闭结果窗口（`line_check` `V1.5`）**：<br>1. 实机 V1.3 已跑通：`edit`/`gtl+gbl` 最小线距 **0.045 mm**（Circuit to circuit，99 处），与结果窗口红框五类的最小值一致；<br>2. 收尾新增 `chklist_res_close(mode=close)`，**先关结果窗口再关检查表**，跑完不再把 Results viewer 留在 Genesis 里（`mode=close` 会同时从内存卸载结果）；<br>3. 关闭失败只记日志、不阻断后续收尾；<br>4. **回归**：收尾用例补「res_close 必须早于 chklist_close」断言，测试总数保持 **434 项**，门禁 5/5。 |
| **V1.40** | 2026-12-13 | **按现场口径收口：同网络不计入线距、线宽取 DFM、在当前界面跑（`line_check` `V1.4`）**：<br>1. **不再切换步骤**：`run` 用 `get_active_context` 取 Genesis 当前打开的 job/step，删掉 `open_step`——此前会把界面切到 pnl 再跑；<br>2. **最小线距只取不同网络**：`p2p`/`p2c`/`c2c`/`l2l`/`c2l` 五类（截图红框），`Same Net Spacing`（同网络内部间距，实测 `3.43 micron`）完全不取、也不列进结果；<br>3. **最小线宽改取 DFM 的 `Conductor width` 分类第一处**：该值是**补偿后**的实际线宽，与「特征直方图 → Lines List」最小值一致（features 文件里的 D 码还差一个 `construct` 增量，实测 69.95 vs 59.9 micron），D 码只在取不到时兜底；<br>4. 线距与线宽合并成**一次分类遍历**（`_read_results`），每类 `sel_category` + `goto_measure(1)` + `res_snapshot`，快照内部名与目标不符即丢弃；<br>5. 界面口径说明改为「在 Genesis 当前打开的界面执行」并列出五类与线宽来源；<br>6. **回归**：新增 1 项（无宽度分类时退回 D 码），测试总数 433 → **434 项**，门禁 5/5 通过。 |
| **V1.39** | 2026-12-13 | **按实机返回格式修正结果解析（`line_check` `V1.3`）**：<br>1. 实机跑通 `chklist_report_cat` 与 `chklist_res_snapshot`（均 `status=0`），但界面仍显示「未取到」——**快照落在同名目录里**（`<dir>/<dir>.txt`），旧代码去同级找文件；<br>2. 快照字段实测是**空格分隔**且 `size` 在**第 8 个**（`… category layer x y size sev ERF`），单位是 **micron**（`149.89` → `0.150 mm`），按此重写解析；<br>3. `chklist_report_cat` 用**单引号**、列出 **60+ 个分类**，改为解析内部名并**只保留 6 个间距类**（`p2p`/`p2c`/`c2c`/`l2l`/`c2l`/`self_spacing`），再按测量数**跳过 0 处的空分类**；<br>4. **快照分类校验**：空分类会残留上一次选择，快照里是别的分类，内部名与目标不符即丢弃，避免张冠李戴；<br>5. 收尾清掉本次导出的分类清单与快照目录（只动 `xytd_` 前缀）；界面「出现 N 处」改为「该分类共 N 处」；<br>6. **实机数据**（`2p43217a0` / `pnl` / `gtl+gbl`）：`c2c` 1998 处最严重 `149.89 micron`，`self_spacing` 80 处 `136.43`，`l2l` 与 `p2p` 均 0 处；<br>7. **回归**：新增 2 项（单引号清单解析与间距过滤、快照空格字段与分类校验），测试总数 431 → **433 项**，发布门禁 5/5 通过。 |
| **V1.38** | 2026-12-13 | **线距改从结果窗口分类取（`line_check` `V1.2`）**：<br>1. `chklist_res_exp` 现场**两次都返回 58001**（先 `res_show` 也一样），确认报告导出这条路走不通；<br>2. 改用结果窗口的数据：`chklist_report_cat` 导出分类清单 → 逐分类 `chklist_res_sel_category` + `chklist_res_goto_measure(ind=1)`（列表按严重度排序，第一处即该分类最小间距）+ `chklist_res_snapshot(mode=txt)` → 解析尺寸字段并折算 mm；<br>3. **最小线距 = 各分类里的最小值**，同时把来源分类写进结果说明（分类：Pad to pad / Pad to circuit / Circuit to circuit / Line to Line / Circuit to line / Same Net Spacing）；<br>4. 分类清单导不出时退回内置分类名继续读；选择/快照失败即停止后续命令并如实回报状态码（Genesis 返错会关管道，连环发命令只会全失败）；<br>5. 不再产出 DFM 报告文件，线宽仍从 features 的 D 码表取；<br>6. **回归**：新增 5 项（分类清单解析、快照尺寸单位折算、逐分类读取顺序、分类选择失败即停、清单缺失兜底），测试总数 428 → **431 项**，发布门禁 5/5 通过。 |
| **V1.37** | 2026-12-13 | **修复「线宽线距检查」首跑导出失败（`line_check` `V1.1`）**：<br>1. 实机首跑 `chklist_res_exp` 返回 **58001**，且错误码会让 Genesis 关掉 script_run 管道，导致后续 `chklist_close`/图层复核全部 `[Errno 22]`；<br>2. **根因是顺序**：录制里 `chklist_run` 之后先 `chklist_res_show` 把结果窗口打开，结果才处于可导出状态；旧实现直接 `res_exp` 必然失败。现改为 `run` → `res_show` → 逐层 `feat_hist` → `res_exp`；<br>3. 报告落盘目录按 `C:/genesis/tmp` 与 `C:/genesis/share/tmp` **两处兜底查找**（现场 Genesis 临时文件实际都写在 share/tmp）；<br>4. **导出失败不再致命**：捕获后记「报告导出失败：…」并提示结果窗口已打开，线宽仍从 features 的 D 码表取得，检查表照常关闭；<br>5. 线距/线宽缺失改为分别提示（原来只有两者都缺才提示）；<br>6. **回归**：新增 2 项（导出失败不中断且仍取到 D 码线宽、报告在 share/tmp 兜底命中），测试总数 426 → **428 项**，发布门禁 5/5 通过。 |
| **V1.36** | 2026-12-13 | **新增「线宽线距检查」（`line_check` `V1.0`，归入单只处理；其余 14 模块与采集器不变）**：<br>1. **按录制驱动检查表**：`chklist_single(valor_analysis_signal)` → `chklist_erf(Outer (Mils))` → `chklist_cupd(params 双外层括号)` → `chklist_run(area=profile)` → `chklist_res_exp(source=report,dest=file)` → `chklist_res_show` → `chklist_close`；<br>2. **可选层固定**：只列 `GTL`、`GBL`、`L2`~`L11`（且矩阵 `layer_type` 为 signal/mixed），其他层不显示；`pp_layer` 用 Genesis 层过滤器语法写成分号列表（`GTL;GBL;L2`）；<br>3. **结果并列显示**：导出 DFM 报告解析最小线距，逐层 `feat_hist_open` 打开特征直方图并读该层 features 的 D 码符号表，取最小 D 码作为最小线宽；两者并列展示并统一折算成 **mm**（三位小数），可一键复制；<br>4. **只读零残留**：不改任何图元，结束时关检查表并按矩阵差集清理检查过程新增的临时层；<br>5. **回归**：新增 27 项（层白名单与顺序、参数串分号列表+双括号、命令顺序、报告解析、D 码符号解析与最小线宽、feat_hist 逐层开关、mil→mm 折算、单位恢复、失败收尾、临时层清理、UI 默认全选与并列结果渲染），测试总数 399 → **426 项**，发布门禁 5/5 通过。 |
| **V1.35** | 2026-12-13 | **钻带输出的删除重孔改为只处理所选层（`output_drl` `V1.8 → V1.9`；其余 13 模块与采集器不变）**：<br>1. **修掉误删**：V1.34 里前置删重孔取的是该 Step 的**全部**钻孔层，用户只勾 `f01` 导出时 `1.txt` 也被删了；现改为只取「勾选要导出的层」与「该 Step 钻孔层」的交集，未勾选的钻孔层一律不碰；<br>2. **跳过分两种情况**：工单缺 `edit`/`pnl` 记为「工单无此 Step，跳过」；勾选的层在该 Step 不是钻孔层记为「所选图层无钻孔层，跳过」，导出照常进行；<br>3. **前端提示同步**：图层卡片提示改为「导出前只对已勾选的钻孔层，在 edit、pnl 各执行一次删除重孔（不可撤销）」；<br>4. **回归**：新增 2 项（未勾选的 `f02`/`f03` 不被波及、勾选非钻孔层时跳过但照常导出），测试总数 397 → **399 项**，发布门禁 5/5 通过。 |
| **V1.34** | 2026-12-13 | **钻带输出内置「删除重孔」前置（`output_drl` `V1.7 → V1.8`；`delete_dup_hole` 仍 `V1.3`，其余模块与采集器不变）**：<br>1. **默认必执行、无开关**：点「导出钻带」后先对 `edit`、`pnl` 两个 Step 各跑一遍删除重孔（只处理矩阵 `layer_type=drill` 的钻孔层），再按所选 Step 导出；工单里缺哪个 Step 就跳过并记一条；<br>2. **fail-closed**：任一 Step 删除重孔失败立即中止——不建输出目录、不导出任何 `.DRL`，回显带已完成步骤与失败原因，避免把带重孔的钻带发出去；<br>3. **复用同一实现**：直接调用 `DeleteDupHoleService.run`，与「钻孔处理 → 删除重孔」共用参数串与收尾逻辑，不复制命令序列；前端图层卡片新增一行提示「导出前会先在 edit、pnl 各执行一次删除重孔（不可撤销）」；<br>4. **回归**：新增 3 项（两 Step 各跑一遍且全部早于导出、失败中止不导出、缺 Step 自动跳过），测试总数 394 → **397 项**，发布门禁 5/5 通过。 |
| **V1.33** | 2026-12-13 | **「删除重孔」层勾选默认改为全不勾（`delete_dup_hole` `V1.2 → V1.3`；其余 13 模块与采集器版本不变）**：<br>1. **默认不预选任何层**：打开窗体时 `已选 0 / M 层`、主按钮禁用、状态行提示「请至少勾选一个钻孔层」；刷新或切换 STEP 也不再自动补勾新出现的层，只保留用户已勾且仍存在的层；<br>2. **动机**：删除重孔不可撤销，默认全选容易在误点「执行」时把整步钻孔层一起删掉，改为强制用户显式指定参与层；「全选 / 清空」按钮保留，一键全选仍可用；<br>3. **回归**：UI 冒烟用例改为断言默认 0 勾选、刷新不补勾、勾一层后按钮才可用，394 项单测与发布门禁 5/5 通过。 |
| **V1.32** | 2026-12-13 | **修掉「删除重孔」实机 58010（`delete_dup_hole` `V1.1 → V1.2`；其余 13 模块与采集器版本不变）**：<br>1. **根因**：`chklist_cupd` 的 `params` 少了一层外层括号——录制里是 `params=((pp_layer=…)(pp_delete=…)…(pp_remove_mark=Remove))`，V1.30/V1.31 写成 `(pp_layer=…)…`，Genesis 判为参数串不合法并返回 `58010`；<br>2. **实机对照**：同一会话、同一检查表名，单括号 → `58010`，补上外层括号 → `0`，与命令间隔无关（0 ms / 2 s 都一样）。V1.31 误判成「检查表异步未就绪」而加的 0.2s×30 次重试全部失败，还会让 COM 管道 `[Errno 22] Invalid argument`（Genesis 返回错误码后关掉 `script_run` 管道），故本次撤销重试、恢复单次调用；<br>3. **保留**：失败也收尾（`chklist_close` + 撤销 `affected` + 删 `+++` 临时层）与逐层勾选；<br>4. **回归**：新增参数串外层括号与「失败仍收尾」用例，测试总数 393 → **394 项**，发布门禁 5/5 通过。 |
| **V1.31** | 2026-12-13 | **「删除重孔」选择层可编辑 + 修掉实机 58010（`delete_dup_hole` `V1.0 → V1.1`；其余 13 模块与采集器版本不变）**：<br>1. **层选择可编辑**：原来「全部参与」写死，现改为逐层勾选（统一复选框 + 制程指示条 + 「参与检查 / 不参与」），顶部「全选 / 清空」+「已选 N / M 层」计数；全清时主按钮禁用并提示；只对勾选层标 `affected` 与清理 `+++` 临时层；<br>2. **58010 根因**：`chklist_single` 是异步开窗，动作注册前 `chklist_cupd` 稳定返回 `58010`（实机 19:42 两次失败时两条命令只隔 1 ms；手工延迟 2s 重发即 `0`）。改为 `0.2s` 轮询重试、总超时 `6s`，超时才判失败；<br>3. **失败也收尾**：`chklist_*` 序列中途抛错时同样 `chklist_close` + 撤销 `affected` + 删临时层，不再把 affected 标记留在 STEP 上；<br>4. **回归**：新增 2 项后端（重试成功 / 超时失败）+ 1 项前端（只带勾选层执行），测试总数 390 → **393 项**，发布门禁 5/5 通过。 |
| **V1.30** | 2026-12-13 | **新增第 14 个核心模块「删除重孔」（`delete_dup_hole` `V1.0`，钻孔处理分组由 1 项增至 2 项；其余 13 模块与采集器版本不变）**：<br>1. **DFM 口径删除重复孔**：按现场录制（`需求采集_删除重孔_*.zip`）逐条驱动 `affected_layer` → `clear_layers` → `chklist_single` → `chklist_cupd`(`pp_delete=Duplicate`、`pp_work=Features`、`pp_in_selected=All`) → `chklist_run(area=global)` → `chklist_close`，不再调用 `AutoCAM.LT/deletedup.LT.exe`；<br>2. **钻孔层识别**：只认矩阵 `gROWlayer_type=drill`，不看层名（实机 `1.txt`/`f01` 都是钻孔层），顶栏 STEP 下拉切换即重读；<br>3. **不可撤销 + 零残留**：执行前二次确认（默认「否」）；`chklist_run` 非零状态码判失败并回显原文，仍关闭检查表、撤销 affected、按前后快照差集删除 `+++` 临时层；<br>4. **回归**：新增 17 项后端单测 + 1 项前端冒烟（确认「否」不下发写入），测试总数 372 → **390 项**，发布门禁 5/5 通过。 |
| **V1.29** | 2026-12-13 | **修复 V1.28 引入的「所有功能打不开」致命故障（13 个模块版本与功能口径均不变）**：<br>1. **根因**：V1.28 为绕过 `script_run` 的 `10004`，把执行器包了一层 `.csh` 启动器；但 `script_run` 的被调进程 **stdin/stdout 就是 Genesis 的 COM 通道**，包一层 csh 后执行器拿到的是重定向句柄而不是管道，所有 `@%#%@` 请求立刻 EOF，表现成「未检测到当前打开的编辑器窗口」；<br>2. **修复**：`GatewayClient._script_command` 恢复为 `COM script_run,name=<执行器 exe>,params=...` 直传，删除 csh 启动器与临时目录回退；`rpc_bridge` 的响应文件轮询保留（csh 后台拉起时也适用）；<br>3. **实机验证**：`2p43217a0/edit` 端到端 RPC 读到 `steps=(orig,edit,set,pnl)`、钻孔层 `1.txt`(1 刀/0 槽孔) 与 `f01`(3 刀/1 槽孔)、默认勾 `f01`、`#3 slot finish500 drill501 → 502`；372 项单测与发布门禁 5/5 通过。 |
| **V1.28** | 2026-12-13 | **新增第 13 个核心模块「槽孔尾数+1」（`slot_add_one` `V1.0`，钻孔处理分组由空占位转为实装；其余 12 模块与采集器版本不变）**：<br>1. **槽孔刀径末位 +1 µm**：按勾选的钻孔层，把 `shape=slot` 的刀 `drill_size` 加 1（录制口径 `finish_size 500 → drill_size 501`），`finish_size` 与其它刀具属性原样保留，层同步置 `slots=yes`；圆孔刀不动；<br>2. **逐层选取与预览**：左卡列出当前 STEP 全部钻孔层（含「槽孔 N / 无槽孔刀」计数，默认只勾含槽孔刀的层），点层名即时预览该层刀具与改动值；<br>3. **零残留与 fail-closed**：写入前全量校验，任一层刀径撞车即整体中止不写；写后逐层复核 `drill_size` 序列，不一致判失败；<br>4. **自研重写**：不再调用 `AutoCAM.LT/SlotAddOne.LT.exe`，由 `tools_tab_reset/add/set` 自行重建刀具表；372 项单测与发布门禁 5/5 通过。 |
| **V1.27** | 2026-12-13 | **新增空分组「钻孔处理」（12 个模块功能与版本均不变）**：<br>1. **分组增至 6 组**：顺序为 **原稿处理 → 单只处理 → 钻孔处理 → SET处理 → PNL处理 → 资料输出**，「钻孔处理」插在单只处理与 SET处理之间，由 `dock.py::GROUP_ORDER` 单一真源控制；<br>2. **空分组占位**：无工具时保留组头、计数 `0` 与「该分组功能待接入」占位，搜索命中期自动让位；<br>3. **加尾孔仍归 PNL处理**，`tool_id`、F10 绑定与各模块版本不变；351 项单测与发布门禁 5/5 通过。 |
| **V1.26** | 2026-12-13 | **功能更名「沉镀金面积计算」（`gold_area` → `V1.3`，其余 11 模块与采集器版本不变）**：<br>1. **侧栏条目更名**：PNL处理 组下「算金面积」→ **「沉镀金面积计算」**，简介同步为「统计整板沉镀金面积」；<br>2. **界面与文案统一**：窗体标题、卡片标题、忙碌/结果/错误提示、后端日志与「缺少必需层」提示全部改用新称；<br>3. **搜索兼容**：保留「算金面积」「金面积」旧关键词，新增「沉镀金」「沉镀金面积计算」「镀金面积」；<br>4. **零逻辑变更**：`tool_id`、F10 绑定、分组归属、计算口径均不变；351 项单测与发布门禁 5/5 通过。 |
| **V1.25** | 2026-12-13 | **侧栏分组顺序定稿 + 预留空分组「原稿处理」（12 个模块功能与版本均不变）**：<br>1. **分组顺序改为现场制程流**：**原稿处理 → 单只处理 → SET处理 → PNL处理 → 资料输出**，由 `dock.py::GROUP_ORDER` 单一真源控制，未列出的分组按工具出现顺序兜底追加；<br>2. **原稿处理为预留空分组**：无工具时仍保留组头、计数 `0` 与「该分组功能待接入」占位，输入搜索词时自动让位给命中分组，不再出现分组凭空消失；<br>3. **合并归档与回归**：`feat/gold-area`（算金面积 `V1.2` + 分组重构）已合入 `main`；新增分组顺序与空分组占位 UI 回归测试，测试总数 350 → **351 项**。 |
| **V1.24** | 2026-12-13 | **侧栏工具目录按现场制程口径重分组（12 个模块功能与版本均不变）**：<br>1. **5 组 → 4 组**：**单只处理**（跑单体图、批量拉边）、**SET处理**（加 MARK/SMT）、**PNL处理**（2 层封边、4 层封边、模板框对齐、加尾孔、算金面积）、**资料输出**（输出 TGZ、DXF 输出、输出 GBR、钻带输出）；<br>2. **仅改目录树显示口径**：`tool_id`、`F10` 绑定、模块版本与全部功能逻辑零改动，组内顺序即 `TOOLS` 书写顺序；<br>3. **回归加固**：`test_dock.py` 新增分组顺序与归并断言，测试总数 349 → **350 项**。 |
| **V1.23** | 2026-12-13 | **算金面积（`gold_area` → `V1.2`）实机通过 + 主显单位改为 `dm²`**（其余 11 模块与采集器保持原版不变）：<br>1. **实机验证通过**：本机 Genesis（`JOB=2s41170a0-s`）`exposed_area` 返回 `status=0`、回显 `2004.56155 1.084`，整板 `pnl` = **2,004.56 mm²（0.2005 dm²）**、单片 `edit` = 13.48 mm²（约 148 拼），调用前后矩阵均 42 层、**零新增层**，单位自动还原；<br>2. **主显单位改为 `dm²`**：界面大号数字与「复制结果」均以 `dm²`（4 位小数）为主、`mm²`（2 位小数）为副，与工程/报价口径一致；<br>3. **端到端 RPC 打通**：主机编码 → `gateway script_run` → 统一执行器 → 服务 → Genesis → 解码，`load_context`/`compute` 双通道实测均成功。 |
| **V1.22** | 2026-12-13 | **算金面积（`gold_area` → `V1.1`）实机报错修复：`area=yes` 语义误用导致 `214001`（其余 11 模块与采集器保持原版不变）**：<br>1. **根因**：`exposed_area` 的 `area` 参数控制「算整层还是算指定矩形（`x1/y1/x2/y2`）」，V1.21 误当作「是否输出面积值」改成 `area=yes` 却未给矩形坐标，Genesis 判参数非法并回报 `214001`（官方参数表见 `C:\genesis\e105\all\helps\line\editor` 第 275 条）；<br>2. **修复**：`area` 恢复录制值 `no`（整层统计），面积直接取命令 Response（官方语法 `ccccc ppppp` = 面积 + 铜占比）；解析器新增「二元响应取第一个数」规则，并在扫描前剔除 `key=value` 回显片段，避免把 `resolution_value=25.4` 误当面积；<br>3. **报错可读性**：非零状态码且回显为空时，提示直接点明「整板须 `area=no`，`area=yes` 需同时给 `x1/y1/x2/y2`」，不再只抛裸状态码。 |
| **V1.21** | 2026-12-13 | **新增第 12 个核心模块「算金面积」（`gold_area` `V1.0`，新分组「检测与分析」；其余 11 模块与采集器保持原版不变）**：<br>1. **按阻焊开窗露铜口径统计沉金受镀面积**：`COM exposed_area,layer1=gtl,mask1=ct,layer2=gbl,mask2=cb,mask_mode=or,drills=yes,consider_rout=no,ignore_pth_no_pad=no,drills_source=matrix,thickness=0,resolution_value=25.4,x_boxes=3,y_boxes=3,area=no,dist_map=no`，与实机录制参数逐字一致，仅把 `dist_map` 改为 `no`（只取数值、不生成距离图）；<br>2. **单事务零残留**：调用前后各快照一次矩阵图层，Genesis 若自行建层（如 `dist_map`）在 `finally` 内删除并在状态行列出清理清单，不改动任何既有图层、不写属性、不保存料号；<br>3. **缺层即拦截（fail-closed）**：`gtl/ct/gbl/cb` 缺任一层直接列名拦截，不自动回退 `gts/gbs`（阻焊油墨层语义不同，回退会静默算错）；回显取不到唯一数值时报「未从回显解析到面积」并保留原文，绝不猜数；<br>4. **默认整板 pnl**：顶栏 `STEP` 下拉可切换，料号无 `pnl` 时明确提示按当前 Step 计算；界面只给一个大号 `mm²` 数字 + `dm²` 副值 + 一键复制。 |
| **V1.20** | 2026-12-12 | **旋转/翻转从属 Step（Dependent Step）全导出链路兼容热修（`output_dxf` → `V1.9`、`output_gerber` → `V1.9`、`output_drl` → `V1.7`，其余 8 模块与采集器保持原版不变）**：<br>1. **公共从属 Step 识别与拓扑同步（`core/genesis_client.py`）**：新增 `list_related_steps`、`step_dependent_source`（读取 `.rotated_of`/`.flipped_of` 系统属性）、`resolve_dependent_steps` 与 `sync_dependent_steps`（按源在前的拓扑序调用 `COM update_dependent_step`）；<br>2. **彻底根治 GBR/DRL `48025`（`Dependent step error`）**：导出前自动检测并同步 S&R 树中的旋转/翻转从属 Step（如 `edit_rot10`），无从属步的普通工单零额外写操作；<br>3. **彻底根治 DXF `40025`（`Changing a dependent entity is not allowed`）**：开启轮廓预处理时不再直接修改只读从属 Step，而是自动对其源 Step（如 `edit`）执行完整轮廓预处理后再调用 `update_dependent_step` 将临时轮廓层按原角度旋转投影到从属 Step，删完临时层后再次同步不留过期态；直接对只读从属 Step 涨缩导出时给出明确中文提示。 |
| **V1.19** | 2026-12-12 | **底层通信与窗体架构彻底重构：非阻塞 RPC 解耦 + Dock 同进程非模态多窗体（全 11 个业务模块同步递增小版本，采集器保持 `V1.4` 不变）**：<br>1. **UI 与 Genesis 脚本锁彻底剥离（`core/rpc_codec.py` + `core/rpc_bridge.py` + 无头 `app_runner.py`）**：彻底移除 `XYTD_Runner.exe` 中的全部 PyQt5 与 UI 依赖，纯化为按需拉起、执行单个原子事务后立即退出的无头 Console 执行器（`--rpc` / `--self-check`），冷启动降至百毫秒级；发版体检新增 `runner_no_qt` AST 静态门禁；<br>2. **全套件窗口常驻期间 Genesis 100% 自由操作**：全部 10 个子功能窗体改为在 `XYTD_Dock.exe` 内以**非模态独立顶层窗体**运行，彻底根治此前「跑单体图生成后无法回 Genesis 微调」「GBR 短路拦截后必须关窗才能修板」「批量拉边少选线框必须重开」等全链路锁死问题；<br>3. **防并发冲突、异步不卡顿与实时同步**：`GenesisRpcBridge` 内置全局串行互斥锁与纯 ASCII 交换目录兜底（含中文用户名自动回退 `C:/tmp/xytd_rpc`）；`BaseToolDialog` 统一封装后台异步执行、关窗安全清理信号与顶栏「刷新」按钮；多窗体共存时点击侧栏切换液体主题可实时同步换肤，同工具防重复多开。 |
| **V1.18** | 2026-12-12 | **出图与输出组统一内置自动分拣 + 跑单体图两段式导出（`makedwg` → `V1.8`、`output_tgz` → `V1.3`、`output_dxf` → `V1.7`、`output_gerber` → `V1.7`、`output_drl` → `V1.5`，未改动模块与采集器保持原版）**：<br>1. **内置自动分拣与防中文路径中转（`core/export_sorter.py`）**：全量融合 `job-sorter` 规则并优化——Genesis 自动经纯英文临时目录导出后由 Python 原子校验搬运，彻底支持中文目标路径与中文子文件夹；选到料号目录自动定位/新建 `<版本>`（防 `A0/A0` 套娃），覆盖 `DWG` / `SMT\钢网` / `CAM` / `DRL`（放大 `+` 与缩小 `-` 涨缩均直入 `DRL`，1:1 入 `DRL\一比一`） / `JG`（`gko` 单多块自动去留与回补序号） / `EQ`（自动识别唯一子目录） / `飞针资料\生产稿` + 互斥复制 `GERBER\激光晒网`（`gko-` 去料号前缀）或 `GERBER`；<br>2. **同料号目录记忆与自动分拣开关**：通用 `OutputDirCard` 内置默认开启的「自动分拣」开关（关闭时直出所选目录），跨 5 个输出窗体持久化记住当前料号选过的目录、换新料号自动清空待手选；<br>3. **跑单体图（`makedwg`）两段式导出**：生成 `<STEP>-dwg` 后保持窗体不关闭并按需展开「导出单体图 DXF」区（按钮主次焦点平滑切换），方便在 Genesis 中检查微调后一键导出 AutoCAD 2002 DXF 并自动归档入 **`<版本>\DWG`**。 |
| **V1.17** | 2026-12-12 | **输出 GBR（`output_gerber` → `V1.6`）内置导出前网络检测门禁（未改动模块与采集器保持原版不变）**：<br>1. **静默比对与 Fail-Closed 拦截**：开启开关后无论勾选何种图层，导出前固定比对参考与目标 Step（默认 `orig` ↔ `edit`，支持界面下拉手动指定）的 `cur` 网络表并解析 Genesis `netlist_save_compare_results` 摘要报告（支持 `"` 续行分组与保序去重；报告缺失或计数非法直接阻断）；<br>2. **检出开/短路零输出 + Genesis 高亮定位**：检出 Shorted > 0 或 Broken > 0 时立即阻止生成任何 `.gbr` 文件，自动打开并保留 Genesis Netlist Compare 高亮视图，同时弹出带短路/开路数量、逐组网络明细与「复制报错」的统一诊断弹窗；0 短路 0 开路时静默通过并在结果横幅提示；<br>3. **可开关控制**：右侧新增默认开启的「导出前网络检测」卡片（`ToggleOptionRow` + 参考/目标 Step 选择，兼容浅/深双主题），特批改版场景可手动关闭跳过检测。 |
| **V1.16** | 2026-12-12 | **Liquid Theme Reveal（液体主题切换）与暗夜松林双主题体系（`makedwg` → `V1.7`、`output_dxf` → `V1.6`、`output_gerber` → `V1.5`、`output_drl` → `V1.4`、`align_frame` → `V1.6`、采集器 → `V1.4`）**：<br>1. **深浅双主题与首屏零闪烁恢复**：保留浅色「护眼松绿」不变，新增深色「暗夜松林」全套高对比语义令牌，`COLORS` 升级动态代理并按主题分离 2x 矢量箭头缓存；主题持久化至 `dock_prefs.json`，所有子窗体与独立工具启动首屏即恢复记忆主题（预览模式下已打开子窗体实时同步刷新）；<br>2. **四阶段物理感液体揭示动画**：仅在贴边侧栏顶栏新增月亮/太阳单色矢量切换键，点击后从按钮正下方流出细长摆动液柱与分离液滴 → 触底飞溅与局部涟漪 → 底部三频波浪积聚 → 平稳上涨覆盖全窗，浅↔深双方向对称支持；基于 `QPainterPath.united()` 几何并集裁剪双层高分屏快照，零控件重建、零焦点污染、完整保留搜索与滚动状态，严格兼容 Win7；<br>3. **可复用模块与全边界防护**：独立封装 [liquid_theme.py](src/xytd_cam/ui/liquid_theme.py)（含纯数学 `LiquidGeometryEngine`、受控 `LiquidThemeController` 与可选 `ThemeSoundAdapter` 静音水声接口），支持动画中途重复点击无缝反向打断、缩放/折叠/滚动/隐藏安全提交清理与 Windows 系统减弱动态效果自动降级。 |
| **V1.15** | 2026-12-12 | **全套件 UI/UX 交互直觉与视觉细节深度打磨（全 11 模块与采集器同步递增小版本至 `V1.3`）**：<br>1. **单色矢量图标与全局表单升级**：内置零 `QtSvg` 依赖 `QPainter` 矢量图标工厂，全面替换侧栏 Emoji/杂乱符号，补齐全部 `QComboBox` 下拉箭头与 `QSpinBox`/`QDoubleSpinBox` 上下微调矢量箭头；输入框 `:focus` 零抖动、按钮补全 `:focus` 与 `1px` 按压微下沉、所有动态计数/计时/微调数值统一 `Consolas` 等宽防抖；<br>2. **高频交互痛点根治**：统一报错弹窗改用自定义卡片弹窗，点「复制报错」（反馈「已复制 ✓」）/「打开日志目录」**不再自动关闭弹窗**；贴边侧栏修复折叠宽度未收拢至 `44px`、最近常用重影溢出及点击重建菜单丢滚动位置问题，并在关闭键前增加防误触分割线与淡红悬停；`SegmentedControl` 升级 140ms 可打断滑动白底滑块，`ToggleOptionRow` 补齐悬停与键盘焦点，全弹窗补绑小键盘 `Ctrl+Enter`；<br>3. **逐窗实机裁切与一致性收口**：修复「加 MARK/SMT」非 `set` 态坐标卡片压扁裁切、「模板框对齐」顶栏副标题截断、「一键安装器」进度条黑字压绿底与宽缩水、「DXF 输出」涨缩后缀折行；「批量拉边」互斥切换统一复用 `SegmentedControl`；只读层标签与行内可点芯片视觉分层；补齐无匹配空态提示、过期导出横幅自动隐藏与忙时全按钮置灰。 |
| **V1.14** | 2026-12-11 | 1. **输出 GBR（`output_gerber` → `V1.3`）涨缩万分比后缀与实时预览**：复用 DXF 万分比命名规则（如 `_X+0.0Y+2.0.gbr`、自定义后缀 `.art` → `_X+0.0Y+2.0.art`，1:1 保持基础后缀）；后端按最终后缀保序分组导出（同涨缩单次导出零额外开销，单层固定差异涨缩各自带自身后缀）；前端新增与 DXF 一致的实时后缀预览胶囊；<br>2. **DXF 输出（`output_dxf` → `V1.4`）一键重置涨缩**：右侧涨缩区新增与 GBR 一致的「重置 1.0」按钮，一键将 X/Y 恢复 `1.0000` 并隐藏后缀胶囊。 |
| **V1.13** | 2026-12-11 | **全套件 UI/UX 重构为「护眼松绿 · 精密工作台」（全 11 模块与采集器同步升版至 `V1.2`）**：<br>1. **视觉体系升级**：重构 [design.md](design.md) 与 [tokens.py](src/xytd_cam/ui/tokens.py) 单一真源——植物暖雾白画布 `#F4F6F1` + 纯白轻浮层卡片 + 沉稳阻焊松林绿主色 `#1F6E43` + 等距圆角（`14 / 10 / 6 / 999px`）+ 顶栏松绿识别顶边，全仓 13 个窗体彻底清零内联硬编码色值（严守 Win7 无边框零透明红线）；<br>2. **交互组件与侧栏重构**：基座新增抗锯齿自绘滑块开关 `AnimatedSwitch`（140ms 平滑过渡）与分段胶囊切换器 `SegmentedControl`（替换 DXF 文件模式、钻带旋转角、MARK 工艺边与尾孔方向下拉框）；贴边侧栏新增「最近常用」快捷区、悬停松绿激活竖条与停靠边/分组折叠态本地记忆；<br>3. **极致文案减法与统一排障**：全套件移除重复品牌副标题、括号操作教学、常驻开关说明、重复底栏计数与侧栏 11 处版本角标（均折入 `tooltip`），1:1 时自动隐藏 DXF 涨缩后缀胶囊；全部 13 个窗体彻底收口至带「复制报错」「打开日志目录」的统一错误弹窗。 |
| **V1.12** | 2026-12-11 | **DXF 输出（`output_dxf` → `V1.2`）实体涨缩生效与万分比后缀命名**：<br>1. 针对 Genesis 2000 `format=DXF` 忽略 `output_layer_set` 缩放参数的限制，实现 1:1 零开销直通、非 1:1 时先按子 Step 轮廓预处理至 `<L>--`（不重复算子板轮廓）再在目标 Step `flatten_layer` 压平为 `<L>-`，绕共享锚点（优先 `PROF_LIMITS` 中心 → 图层 `LIMITS` 中心 → 原点）通过 `affected_layer` 一次性批量 `sel_transform` 缩放全部选中层，零错位且原层零污染；<br>2. 非 1:1 涨缩时自动在 DXF 文件名末尾附加万分比标识（如 `_X+0.0Y+2.0.dxf`），与钻带命名习惯一致；<br>3. 前端 X/Y 涨缩微调步进调细至 `0.0001`（4 位小数），新增实时涨缩后缀预览并接入统一错误详情弹窗。 |
| **V1.11** | 2026-12-10 | **批量拉边（`stretch_edge` → `V1.1`）实机热修**：<br>1. 移除 `COM add_line` 非法参数 `dcode=0`，根治实机执行报状态码 `8007`；<br>2. 异形 `Profile` 升级为优先通过 `COM profile_to_rout` 实时读取内存中未保存的最新轮廓（`finally` 秒删临时层且不影响工作层与选区），彻底解决新建 Profile 未 Save 时磁盘为空无法执行的问题；<br>3. 精简弹窗顶栏副标题防裁切，新增 `Profile 实时轮廓` 绿牌状态。 |
| **V1.10** | 2026-12-10 | 1. 新增侧栏分组 **「图形与编辑」** 与第 11 个核心模块 **批量拉边（`stretch_edge` `V1.0`）**：面向 `edit` 阶段当前工作层预选闭合线段框，支持 **自动贴边（防相邻框遮挡）** 与 **手动指定上/下/左/右边** 两种模式，可对齐真实异形 `Profile`（含 `OC` 圆角与斜边最边缘）、指定参考层图元边缘（`gko`/`gtl`/`ct` 等 `#L`/`#A`/`#P`/`#S`）或无基准固定增量推拉，零 `feat_index` 重绘且重复执行幂等防叠加；<br>2. 前端基座新增带「复制报错」「打开日志目录」的统一报错弹窗能力，并纳入一键发版门禁脚本 `scripts/check_release.py`。 |
| **V1.9** | 2026-12-10 | **跑单体图（`makedwg` → `V1.4`）**：<br>1. 选层弹窗恢复按 Genesis Matrix 原始行序平铺展示（不分组、不重排），与 Genesis 左侧层列表保持一致；<br>2. 画布分组取消矩阵 `layer_type` 模糊回退，像 `fr4-b`、`cad-t`、`gko1` 等不在常规工艺命名内的自命名层一律排在最后一排，不再被误归入线路组。 |
| **V1.8** | 2026-12-10 | 1. **跑单体图（`makedwg` → `V1.3`）**：新增 10 大工艺分组自动排序（线路层置顶、同组顶→内→底顺序、钢片/双面胶等自命名辅料统一归至末尾）、按组分行排版（每组单独起行，单组超 4 个自动折行）与从左到右、从上到下排布；前端选层列表复用同一单源按组渲染标题与图层，所见即所得；<br>2. **底座与工程收口**：合并前期前端单源复用重构（消除 4 处前后端双写）、清理旧独立跑单体图遗留入口，并补充 `TMP`/`TEMP` 环境变量作为 Genesis 日志目录兜底。 |
| **V1.7** | 2026-12-09 | 1. **底座上下文识别根治（`core/genesis_client.py`）**：修复在 Genesis 关闭旧 Step 窗口（如 `pnl`）再打开新 Step（如 `edit`）后，因外部脚本默认窗口组残留旧组导致 `COM display_get_conf` 反复误认旧 Step 的问题；新增 Genesis 活跃日志状态机交叉校验，精准锁定最新未关闭的活动 `(job, step)`；<br>2. **顶栏 STEP 下拉兜底（`makedwg` → `V1.2`、`align_frame` → `V1.3`、`add_mark_smt` → `V1.2`）**：为此前仅展示只读 STEP 徽章的 3 个窗体补齐可实时切换的顶栏 `STEP` 下拉框，切换时自动刷新目标 Step 数据。 |
| **V1.6** | 2026-12-08 | **模板框对齐（`align_frame` → `V1.2`）**：在高度对齐后联动支持自动填入当前板宽/板高与递归 SR 自动统计的 PCS 数量（支持手动微调，覆盖全部含 `PCS/PNL` 规格文字的板层并保留正/反镜像属性），并自动对 `ct`/`cb`/`ym-1`/`ym-2`/`f01` 顶边 `-FK` 文字执行 `sel_break` + `sel_line2pad`；高度已对齐时亦支持单独执行填数字与打散。 |
| **V1.5** | 2026-12-08 | **加 MARK/SMT（`add_mark_smt` → `V1.1`）**：修复在公制模式（`units=mm`）下误传英制 mil 符号名导致 SMT 孔与 MARK 点缩小 25.4 倍的问题，全部统一改为公制微米符号（`r2000`/`r2500`/`r1500`/`r1000`/`donut_r3200x2900`/`donut_r2000x1000`）。 |
| **V1.4** | 2026-12-08 | 1. 新增第 10 个核心模块 **加 MARK/SMT（`add_mark_smt` `V1.0`）**：直接读取当前 `set` 的 `PROF_LIMITS` 四角精确生成标准 MARK 点与 SMT 定位孔（含右下角固定 `+5 mm` 防呆偏移与 `t`/`b` 层 `SMT`/`M` 字符标注）；<br>2. 支持**左右工艺边 / 上下工艺边**切换、统一距边 `X/Y`（默认 `2.5 / 2.5 mm`）可调并联动四角、四角坐标实时预览与非 `set` 确认防护；全部采用 Genesis 标准内置 `r`/`donut_r` 符号，严格匹配 `t`/`b`（不回退 `gtl`/`gbl`），缺失层自动跳过。 |
| **V1.3** | 2026-12-08 | 1. **钻带输出（`output_drl` → `V1.1`）**：列表改为仅显示 `drill` 钻孔属性图层，隐藏其他无关属性层；<br>2. **DXF 输出（`output_dxf` → `V1.1`）**：`cb`、`ym-2` 等底层默认开启镜像，支持逐层手动切换；<br>3. **全仓层名纠错（`makedwg`/`output_dxf`/`output_gerber` → `V1.1`）**：统一在 `base_dialog.py` 纠正厂内层名徽章（`ct`/`cb`→**阻焊**、`gts`/`gbs`→**阻焊油墨**、`ly1`/`ly2`→**绿油**、`ym-1`/`ym-2`→**电磁膜**），彻底清除“防焊”误称并修正“阻焊”快捷筛选。 |
| **V1.2** | 2026-12-08 | 1. **模板框对齐（`align_frame` → `V1.1`）**：修复 `feat_index`（1-based）与 `stretch_feat`（0-based）错位导致顶/底横线消失与缩矮竖线未截断问题，改用零索引窄框删旧竖线 + `add_line` 原线宽极性重绘；<br>2. 引入**双层版本体系**：套件总版本（`APP_VERSION`）+ 各模块独立版本（`MODULE_VERSIONS`）+ 采集器独立版本（`RECORDER_VERSION`，未改动保持 `V1.1`）。 |
| **V1.1** | 2026-12-08 | 1. 新增第 9 个核心模块 **模板框对齐（`align_frame`）**：自动识别 `mk` 层左右贯穿竖线与 `PROF_LIMITS`，支持拉高/缩矮/二次微调；<br>2. 优化 **Genesis 需求采集器**：默认折叠日志目录行、识别误选 `C:/genesis` 安装目录并琥珀色拦截预警、修复同毫秒指令排序与跨归档精准去重；<br>3. 统一前后端与构建脚本版本号至单一真源 `tokens.py::APP_VERSION`。 |
| **V1.0** | 2026-12-07 | 完成贴边侧栏、首批 8 大 CAM 核心模块、共享运行库单文件一键安装包（`F10` 绑定）与独立免安装需求采集器初版。 |

### V2.0 候选版验收记录

2026-12-14 本机 Python 3.8 x64，以 `8404fec` 为基线。按 Python 文件的 `splitlines()` 计，`src` 从 23,207 行减至 21,165 行，含脚本与测试从 34,079 行减至 32,027 行，未达到减半要求。平均行长从 41.3 增至 42.1 字符，最长仍为 167 字符。

| 测项 | 本机结果 | 验收 |
| --- | --- | --- |
| 默认发布门禁 | 2.85 秒，532 项测试通过 | 达到 3.5 秒目标 |
| 日志读取与解析，每次清空解析缓存 | 5 次中位数 8.52 毫秒，最高 10.39 毫秒 | 单次有超限 |
| Runner 自检 | 5 次中位数 157.98 毫秒 | 超过 110 毫秒 |
| `output_drl.load_context`，真实会话 18 层 | 4 次中位数 291.05 毫秒 | 超过 110 毫秒 |
| 16 个工具窗和侧栏切换主题 | 深色 366.9 毫秒，浅色 304.6 毫秒，未计后续事件处理 | 超过 180 毫秒 |

每层模拟 25,000 条同宽直线，8 层线宽检查中位数从 272.05 降至 1.12 毫秒，10 层无文字对位扫描从 47.62 降至 0.007 毫秒。数据在内存中，首条即匹配最小线宽，不含宿主通信。

侧栏和采集器已通过打包版离线启动。安装包预览需要管理员权限，本次仅通过源码预览及内嵌套件一致性检查。16 个工具窗在双主题下均满足最小尺寸提示。生产写入、完整交互与跨系统验收待完成。

---

## 2. 已落地功能清单（25 个工具入口）

| 分组 | 模块 | `tool_id` | 模块版本 | 核心能力与交互约定 | 行为规格 |
| :--- | :--- | :--- | :---: | :--- | :--- |
| 原稿处理 | **一键整理原稿** | `prepare_origin` | **`V1.0`** | 整理外形、归零、建立 Profile，外形异常时在归零前暂停，修复后重新检查并继续 | [实现](src/xytd_cam/modules/origin_geometry.py) |
| 原稿处理 | **图形归零点** | `zero_point` | **`V1.0`** | 按外形层（默认 GKO）闭合外框中心线的最小 X、Y 归零，所有图层与已有 Profile 同步移动。有选区时须选中一个完整的独立外框 | [实现](src/xytd_cam/modules/origin_geometry.py) |
| 原稿处理 | **整理外形** | `tidy_outline` | **`V1.0`** | 统一 r1 线宽，检查并定位异常轮廓 | [实现](src/xytd_cam/modules/origin_geometry.py) |
| 原稿处理 | **建立 Profile** | `build_profile` | **`V1.0`** | 从外围闭合轮廓生成板边界 | [实现](src/xytd_cam/modules/origin_geometry.py) |
| 原稿处理 | **线路焊盘转 PAD** | `construct_pads` | **`V1.0`** | 在临时层转换焊盘，对比铜面后写回 | [实现](src/xytd_cam/modules/origin_operations.py) |
| 原稿处理 | **选择 PAD** | `select_pad` | **`V1.0`** | 选中当前工作层的全部焊盘 | [实现](src/xytd_cam/modules/origin_operations.py) |
| 原稿处理 | **分析原稿线宽线距** | `analyze_width_spacing` | **`V1.0`** | 检查原稿中勾选线路层的最小线宽和最小线距 | [实现](src/xytd_cam/modules/line_check.py) |
| 原稿处理 | **删除+++层** | `delete_plus_layers` | **`V1.0`** | 勾选清理料号矩阵中以三个加号结尾的图层 | [实现](src/xytd_cam/modules/origin_operations.py) |
| 原稿处理 | **拷贝单片** | `copy_edit` | **`V1.0`** | 从原稿创建单片，不覆盖已有单片 | [实现](src/xytd_cam/modules/origin_operations.py) |
| 单只处理 | **跑单体图** | `makedwg` | **`V1.13`** | 默认 0 选中、顶栏支持切换 STEP 与一键刷新，两阶段唯一主操作重心收敛至底栏（生成后自动切换主按钮为「导出为 DWG」）；保留 10 大工艺分组顺序允许短组同行拼接并自动撑满图框；生成阶段输出纯净 1:1 `<STEP>-dwg` 与独立参考框 `<STEP>-dwg-frame` 同屏微调，导出阶段原生注入 `AC1015` 粗 `LWPOLYLINE` 图框、实心 `DONUT` 圆点、6 层配色与 TrueType 宋体 `TEXT`（高清打印可编辑、自动填 `<料号>-单体图` 与当天日期），并自动归档至 `<版本>\DWG` | [makedwg.md](specs/makedwg.md) |
| 单只处理 | **批量拉边** | `stretch_edge` | **`V1.7`** | 非模态读取当前工作层预选闭合线段框（支持顶栏一键刷新重拉新选区）；`QPainter` 十字方位可点击矩形画布 + 自动贴边容差感知带 + `SegmentedControl` 参考对象切换，免保存实时读取异形 `Profile` 或参考层最边缘，经 `isolated_layer_scope` 保留预选并还原现场，零 `feat_index` 重绘且幂等 | [stretch_edge.md](specs/stretch_edge.md) |
| 单只处理 | **线宽线距检查** | `line_check` | **`V1.16`** | 显式绑定顶栏所选 STEP 只读执行（杜绝 `edit`/`pnl` 错位）；按矩阵识别板内信号层及混合层，线宽、线距只取勾选层（自动标记 `空层`）；三位一体同心内圆角交互仪表卡（大号 `brand_fg` 数值 + 命中层徽章 + 来源 + 底部直达「Genesis 定位」按钮）+ 折叠报告摘要；使用 FEAT_HIST 和 SYMS_HIST 统计最小线宽，线距默认 `0.254 mm`、无检出放大至 `0.508 mm`（20 mil）复测，关窗自动卸载清理 | [line_check.md](specs/line_check.md) |
| 单只处理 | **网络对比** | `netlist_compare` | **`V1.5`** | 使用纯原生 Genesis COM 命令（零外部脚本与多余单位切换依赖）自动识别原稿与单片（如 `orig ↔ edit` 或 `net ↔ pcs`）并打开 Genesis Netlist Compare 窗口展示结果；有 `gko` 时自动置 `misc`、无 `gko` 自动跳过；紧凑只读就绪徽标与缺 Step 拦截 | [netlist_compare.md](specs/netlist_compare.md) |
| 钻孔处理 | **槽孔+2** | `slot_add_one` | **`V1.52`** | 勾选与预览分离。只把 `shape=slot` 的刀具 `drill_size` 增加 2 µm，保留 `finish_size` 和圆孔刀。写前核对预览与刀径冲突，逐层写后复核，重新读取刀具表确认后才提示完成。 | [slot_add_one.md](specs/slot_add_one.md) |
| 钻孔处理 | **删除重孔** | `delete_dup_hole` | **`V1.7`** | 列当前料号全部钻孔层（矩阵 `layer_type=drill`）并**逐层勾选**参与范围（**默认全不勾**，需显式指定）、二次确认；驱动 DFM 检查表 `valor_dfm_nfpr` 删除重复孔，结束后关闭检查表、通过 `preserve_editor_state` 还原显示/工作/影响层并删除 `+++` 临时层，零残留、不可撤销 | [delete_dup_hole.md](specs/delete_dup_hole.md) |
| SET处理 | **加 MARK/SMT** | `add_mark_smt` | **`V1.10`** | 顶栏支持切换 STEP 与一键刷新；`QPainter` 等比板框空间蓝图（实时绘制工艺边、SMT 铜环、MARK 靶点与右下角 `+5mm` 防呆标尺）+ 2×2 紧凑坐标矩阵 + 2 列目标层芯片网格；按连片 Step 角色识别并读取四角 `PROF_LIMITS` 精确生成 9 层标准 MARK 点与 SMT 定位孔，写入前后通过 `preserve_editor_state` / `isolated_layer_scope` 保护并恢复现场 | [add_mark_smt.md](specs/add_mark_smt.md) |
| PNL处理 | **2 层封边** | `fengbian_2l` | **`V1.7`** | **就绪一键直跑**（`run_if_ready` 单次极速 RPC 零弹窗）；缺层诊断窗支持顶栏一键热刷新与统一 `StatusBanner`；经 `preserve_editor_state`/`isolated_layer_scope` 平铺 `t/b` 反向合并至 `gtl/gbl` 并还原现场 | [fengbian.md](specs/fengbian.md) |
| PNL处理 | **4 层封边** | `fengbian_4l` | **`V1.7`** | **就绪一键直跑**（`run_if_ready` 单次 RPC）；缺层诊断窗支持顶栏一键热刷新与统一 `StatusBanner`；经 `preserve_editor_state`/`isolated_layer_scope` 平铺 `t/2/3/b` 反向合并至 `gtl/l2/l3/gbl` 并还原现场 | [fengbian.md](specs/fengbian.md) |
| PNL处理 | **模板框对齐** | `align_frame` | **`V1.13`** | 五点定位兼容 `mb` 和 `mb+4`，无 `mk` 也可全层平移，保持中部孔组与顶边的距离。逐层核验并修复完整框线，保留规格文字更新和非钻孔层顶边打散。 | [align_frame.md](specs/align_frame.md) |
| PNL处理 | **加尾孔** | `endhole` | **`V1.10`** | 目标钻孔层采用仅列 DRILL 属性层的单选圆点行（深浅双主题联动）；右卡附 `QPainter` 尾孔排布方向微缩示意图；默认不预选层、顶栏刷新重读工单与钻孔层列表、复用 `tools_by_layer` 预取缓存；选层后按微米刀径实时计算中心坐标，一步直接写入 `.drill_first_last=last` 尾孔并在退出后还原显示/工作/影响层 | [endhole.md](specs/endhole.md) |
| PNL处理 | **沉镀金面积计算** | `gold_area` | **`V1.14`** | 顶栏支持切换 STEP 与刷新同步、自动优先定位拼板角色 Step（兼容 `pnl`/`panel` 等别名与大小写）；**自适应单/双面板**（双面 `gtl/ct`+`gbl/cb` 或单面仅 `gtl/ct` / `gbl/cb`，`1S` 料号顶面齐全时只算顶面，其余半边缺层仍拦截），实际存在的阻焊层拍平后经 `isolated_layer_scope` 填实心铜（**只改 CT/CB、绝不碰 GTL/GBL**）再跑 `exposed_area`；算完零残留删层并恢复现场，结果卡采用 `brand_fg` 主值、`GTL/CT` 与 `GBL/CB` 单/双面状态芯片条及 `?` 悬浮口径 | [gold_area.md](specs/gold_area.md) |
| 资料输出 | **输出 TGZ** | `output_tgz` | **`V1.7`** | 顶栏支持一键热刷新工单与默认目录；全量 `tar_gzip` ODB++ 归档（纯 Job 级命令不触碰编辑器单位），支持自动分拣至 `<版本>\CAM`（中文路径中转）、同料号目录记忆、覆盖与导出前保存 | [output_tgz.md](specs/output_tgz.md) |
| 资料输出 | **DXF 输出** | `output_dxf` | **`V1.14`** | 默认 0 选中、顶栏支持一键热刷新，`cb`/`ym-2` 等底层默认开启镜像；导出 AutoCAD 2002 (mm) DXF，单一默认开启开关「轮廓与去重预处理」按单片（`edit`/`pcs` 等）与拼板（`pnl` 等）角色在临时层无损执行删重线重孔（`valor_dfm_nflr`/`nfpr`）、转轮廓与熔合（绝不修改原层），支持旋转/翻转从属 Step 自动源步预处理与同步、非 1:1 实体涨缩全受 `isolated_layer_scope` 保护并还原现场、自动分拣至 `<版本>\JG` | [output_dxf.md](specs/output_dxf.md) |
| 资料输出 | **输出 GBR** | `output_gerber` | **`V2.4`** | 默认 0 选中；顶栏支持一键刷新热切换工单/图层，左卡复用 `LayerSelectCard` 零重建筛选与单层涨缩 `×` 一键解绑芯片；右栏呼吸两行涨缩控制内置常用涨缩 `0.9998/0.9995` 一键胶囊、按拼板角色自动生成料号前缀、默认开启且按原稿/单片角色预选的**导出前网络检测门禁**、旋转/翻转从属 Step 自动同步与**自动分拣**；检出开/短路后保留 Genesis 高亮页且不锁死 Genesis | [output_gerber.md](specs/output_gerber.md) |
| 资料输出 | **钻带输出** | `output_drl` | **`V1.13`** | 默认 0 选中、顶栏支持一键热刷新、**仅显示钻孔属性图层**（`不可撤销` 徽标 + `?` 悬浮口径）；**导出前对关联单片、主拼板及当前导出 Step 的已勾选钻孔层执行删除重孔（失败即中止，兼容 `edit`/`pcs` 与多拼板变体）**，再自动同步旋转/翻转从属 Step，调用 `lt_excellon` 输出 Excellon `.DRL`，支持自动分拣与分段角度切换 | [output_drl.md](specs/output_drl.md) |

---

## 3. 核心架构与工程模式

```text
F10 (sys/bindings -> sys/scripts/xytd_dock.csh)
  └─▶ Out-of-Process UI Host: XYTD_Dock.exe（常驻非模态 PyQt5 多窗体，永不挂在 Genesis 管道上）
        └─▶ Claim-Check RPC: GenesisRpcBridge（进程内串行锁 + 纯 ASCII 临时 JSON 凭证 + Contract-First DTO）
              └─▶ gateway.exe ──▶ COM script_run,name=<dir>/XYTD_Runner.exe,params=--rpc <req> <res>
                    └─▶ Ephemeral Worker: XYTD_Runner.exe（PE Console，零 PyQt5）
                          └─▶ Anti-Corruption Layer: GenesisClient（PipeTransport 原子执行 → 原子写回 JSON → 立即退出）
```

核心模式与代码映射：
- **Out-of-Process Extension Host & Claim-Check RPC**（[rpc_bridge.py](src/xytd_cam/core/rpc_bridge.py) / [rpc_codec.py](src/xytd_cam/core/rpc_codec.py) / [app_runner.py](src/xytd_cam/app_runner.py)）：UI 进程与瞬态无头执行器物理分离，通过零 GUI 契约 [contracts.py](src/xytd_cam/ui/contracts.py) 与临时 JSON 凭证交换载荷，窗体停留期间 Genesis 零锁死。
- **Anti-Corruption Layer & Event-Sourced Active Context**（[genesis_client.py](src/xytd_cam/core/genesis_client.py) / [base_dialog.py](src/xytd_cam/ui/base_dialog.py)）：统一屏蔽公制微米符号陷阱、矩阵层名语义错位与跨机器路径差异；通过重放 `log-genflex*` 操作日志重建当前活动 `(job, step)`，纠正 `display_get_conf` 旧 `group` 漂移。
- **Scoped Isolation、Compensating Transaction & DAG Topological Invalidation**：写操作通过重置前导隔离全局选中集与 `affected_layer`（模拟 DSA 防 State Bleed），`try...finally` 配合矩阵差集执行临时层与单位补偿清理；导出与预处理前按 `.rotated_of`/`.flipped_of` 依赖图拓扑同步从属 Step。
- **Fail-Closed Pre-Flight Gate & Staging-and-Commit**（[export_sorter.py](src/xytd_cam/core/export_sorter.py) / `output_*`）：GBR 前置网络对比、DRL 前置删重孔、缺层/选区越界一律故障闭锁零输出；资料经纯英文临时目录导出后校验搬运至中文目标路径。
- **Strangler Fig Migration & Architectural Fitness Functions**（[recorder.py](src/xytd_cam/modules/recorder.py) / [check_release.py](scripts/check_release.py)）：以只读日志采集器产出 Trace Artifact 逐步替换遗留闭源外挂，用发版门禁脚本中的 AST 与 PE 字节级适应度函数持续守卫架构边界。
- **统一双主题工作台 UI**（[design.md](design.md) / [tokens.py](src/xytd_cam/ui/tokens.py) / [liquid_theme.py](src/xytd_cam/ui/liquid_theme.py)）：浅色护眼松绿 + 深色暗夜松林令牌单源驱动，支持四阶段 `QPainterPath` 液体主题揭示切换。

---

## 4. 项目目录结构

```text
D:\XYTD_CAM/
├── README.md                          # 项目说明、交付总览与版本记录
├── AGENTS.md                          # 不可编码的常驻工程守则（精简版）
├── design.md                          # 双主题工业工作台 Design Token 与交互规范
├── requirements.txt                   # Python 3.8 x64 依赖锁文件
├── assets/                            # xytd_logo.png / xytd_logo.ico
├── specs/                             # 17 份工艺规格与实机冒烟清单（含 release_checklist.md）
├── genesis_kb/                        # 本地 Genesis 官方参数与 COM 指令速查库
├── scripts/
│   ├── check_release.py               # 架构适应度函数发版门禁（8 项静态检查 + 全量回归 + PE 校验）
│   ├── build_installer.py             # 构建共享套件 + ZIP 载荷 + 单文件安装包（主入口）
│   ├── dev_dock.cmd                   # 免打包真机热调试入口（直连本机 Genesis 实时加载 src/ 源码）
│   ├── bind_dev_hotkey.py             # 绑定/解绑 Genesis F11 开发版快捷键（与 F10 正式版共存）
│   └── build_genesis_kb.mjs           # 刷新本地 Genesis 参数速查库
├── src/xytd_cam/
│   ├── app_{dock,runner,installer,recorder}.py  # 4 个可执行入口
│   ├── core/                          # genesis_client / gateway_client / rpc_codec / rpc_bridge / export_sorter / step_naming / logging_utils
│   ├── modules/                       # 工艺服务 + dock / installer / recorder（零 GUI 后端）
│   └── ui/                            # contracts（零 GUI DTO）/ tokens / liquid_theme / base_dialog / export_widgets / window_utils / preview / 18 个窗体
├── tests/                             # 36 组自动化测试（共 783 项用例）
└── dist/
    ├── XYTD_CAM_Setup_V2.82.exe        # 单文件分发安装包
    ├── XYTD_Recorder_V1.6.exe         # 独立免安装 Trace 采集器
    └── XYTD_CAM_Suite/                # 共享运行库套件（XYTD_Dock + XYTD_Runner + _internal）
```

---

## 5. 开发、门禁与打包命令（均在 `D:\XYTD_CAM` 运行）

统一使用 64 位 **`py -3.8`**：

```powershell
# 0. 按锁文件还原开发环境
py -3.8 -m pip install -r requirements.txt

# 1. 运行全量单元测试（635 项）与架构适应度门禁
$env:PYTHONPATH = "src"
py -3.8 -m unittest discover -s tests -v
py -3.8 scripts/check_release.py

# 2. 构建单文件安装包并校验 PE 子系统与产物
py -3.8 scripts/build_installer.py
py -3.8 scripts/check_release.py --check-dist

# 3. 构建独立免安装需求采集器（产出 dist\XYTD_Recorder_<RECORDER_VERSION>.exe）
py -3.8 scripts/build_installer.py --target recorder

# 4. 离线预览界面（无需启动 Genesis）
$env:PYTHONPATH = "src"
py -3.8 -m xytd_cam.ui.preview dock
py -3.8 -m xytd_cam.ui.preview installer
py -3.8 -m xytd_cam.ui.preview recorder

# 5. 免打包真机热调试（绑定 F11 快捷键或命令行直连本机运行中的 Genesis，改后端保存即生效）
py -3.8 scripts/bind_dev_hotkey.py
scripts\dev_dock.cmd

# 6. 单独构建侧栏或执行器（本地调试）
py -3.8 scripts/build_installer.py --target runner
py -3.8 scripts/build_installer.py --target dock
```

### 可复用液体主题揭示模块独立接入示例（`src/xytd_cam/ui/liquid_theme.py`）

调用方无需依赖 XYTD 业务即可在任意 PyQt5 窗口独立复用液体揭示动画：

```python
from xytd_cam.ui.liquid_theme import LiquidRevealConfig, LiquidThemeController

controller = LiquidThemeController(
    host=my_window,
    initial_theme="light",
    config=LiquidRevealConfig(duration_ms=1150),
    apply_theme_fn=lambda mode: apply_my_stylesheet(mode),
    on_theme_change=lambda mode: save_my_theme(mode),
)
theme_btn.clicked.connect(lambda: controller.toggle(origin_widget=theme_btn))
```

---

## 6. 分发安装与排障说明

### 给其他工程师安装
1. 发送单文件 `dist\XYTD_CAM_Setup_V2.82.exe` 给对方，**双击运行**（UAC 提权提示点“是”）。
2. 向导自动检测 Genesis 根目录（支持 `C:\genesis`、`D:\genesis` 等）并默认安装至纯英文路径 `D:/XYTD_CAM`，选择 Step 命名习惯（`ORIG / EDIT / SET / PNL` 或 `NET / PCS / SET / PNL`），点击**「一键安装」**。
3. **重启 Genesis**，按 **`F10`** 即可唤起鑫盈通达 CAM 工作台（底栏齿轮入口可随时自定义 Step 命名映射）。
4. 后续版本更新直接双击新安装包点「覆盖升级」；如需移除，点「卸载并还原」即可自动清理脚本并从 `bindings.xytd.bak` 还原原 `F10` 绑定。
5. 静默部署命令（可选）：
   ```powershell
   XYTD_CAM_Setup_V2.82.exe --silent --install-dir D:/XYTD_CAM --genesis-dir C:/genesis
   ```

### 误关页面后继续

保持工作台打开，回到同一料号、同一 Step 后重开工具。工作台按工具、料号和 Step 分别记住未完成的进度。重开不会自动执行剩余步骤。

- **一键整理原稿**会恢复外形图层和勾选步骤，重新检查当前图形、选区和 Profile。复核仍有效的步骤显示「已完成」。修复后如果线宽等条件已变，会重新开放需要返工的步骤。核对预览后点击「继续执行」。当前 Step 与有进度的默认原稿 Step 不同时，在顶栏选择要处理的 Step。
- **跑单体图**会恢复选层与图框设置。已生成且目标层仍在时可直接「导出为 DWG」，保留在 Genesis 中的手动微调。若上次导出失败，可调整目录后重试。详见[单体图规格](specs/makedwg.md)。

「重新开始」只放弃当前工具、料号和 Step 的进度，不撤销已经写入 Genesis 的内容。整理成功或单体图导出成功后自动清除该项进度。退出工作台会清除全部未完成进度。

### 日志与故障排查路径
- **程序运行日志**：`<安装目录>\logs\xytd_cam_YYYYMMDD.log`（或开发环境 `D:\XYTD_CAM\dist\XYTD_Runner\logs\`）
- **Genesis 实时指令日志**：`C:\tmp\log-genflex*`、`C:\genesis\logs\GFX.*`
- **安装记录**：`<安装目录>\install_config.json`

---

## 7. 规范导航与已知待实机留意项

- **极简运行守则**：[AGENTS.md](AGENTS.md)
- **自动化发版门禁（8 项适应度函数）**：[scripts/check_release.py](scripts/check_release.py)
- **实机冒烟清单**：[specs/release_checklist.md](specs/release_checklist.md)

### 已知待实机留意项
- 在真实 Genesis `pnl` 料号上完成 **模板框对齐（`align_frame`）** 的拉高、缩矮与二次微调实机复核。
- 在未安装 Python 的真实 64 位 Windows 7 机器上做一次双击安装与运行复测。
- 钻带输出默认机台为 `lt_excellon`，若目标机器未配置该机台，工程师可在界面「钻孔机台」输入框直接改填本机已有机台名。
- 加尾孔当前校验目标层矩阵类型为 `drill`，如遇副钻孔层被设为 `document` 的特殊料号，可在 [endhole.py](src/xytd_cam/modules/endhole.py) 中放宽为校验层存在。
