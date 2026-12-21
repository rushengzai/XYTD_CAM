# 鑫盈通达工程自动化（XYTD_CAM）

XYTD_CAM 为 Genesis 2000 提供 38 个 CAM 工具，覆盖原稿、单只、钻孔、SET、PNL 处理和资料输出。安装后按 **F10** 打开工作台。需要记录操作流程时，可单独使用免安装的需求采集器。

[项目索引](PROJECT_INDEX.md) · [工具清单](#工具清单) · [开发与部署](docs/context/RUNBOOK.md) · [版本历史](docs/context/history/README.md)

## 版本与分发

| 组件 | 版本 | 构建产物 |
| --- | --- | --- |
| CAM 套件 | **V3.0** | `dist/XYTD_CAM_Setup_V3.0.exe` |
| 需求采集器 | **V1.7** | `dist/XYTD_Recorder_V1.7.exe` |

版本由 [tokens.py](src/xytd_cam/ui/tokens.py) 定义。目标平台为 Windows 10 和 Windows 11，现阶段保留 Windows 7 x64 兼容和抽检。部署前核对 [实机验证缺口](docs/context/RISKS.md) 和 [冒烟清单](specs/release_checklist.md)。

## 安装与使用

1. 在目标工程机上运行套件安装包，确认管理员权限提示。核对自动检测的 Genesis 根目录，另选不含空格的 ASCII 安装路径，避免与源码仓库或 Genesis 目录重叠。
2. 按现场习惯选择 `ORIG / EDIT / SET / PNL` 或 `NET / PCS / SET / PNL`，点击「一键安装」。之后可在工作台底栏齿轮中调整 Step 映射。
3. 重启 Genesis，打开样本料号，按 **F10**，按分组选择工具。写入前核对工单、Step 和目标层，首次验证使用样本副本。
4. 更新时选择原目录「覆盖升级」。同一 Genesis 要改装到其他目录时，先卸载当前套件。选择「卸载并还原」后核对原 F10 绑定。旧版多目录安装的处理见[安装与排障](docs/context/RUNBOOK.md#安装与排障)。

独立采集器无需安装或提权。选择含 `log-genflex*` 的日志目录，开始采集后在 Genesis 重现操作，停止后导出包含三份文件的 ZIP。打包失败时，已停止的录制只保存在当前窗口内。点击「选目录重试」可重新保存，取消选目录仍保留记录。确认放弃或关闭后无法恢复。分享前检查内容并确认授权。

### 误关页面后继续

保持工作台打开，回到同一料号、同一 Step 后重开工具。工作台按工具、料号和 Step 分别记住未完成的进度。重开不会自动执行剩余步骤。

- **一键整理原稿**会恢复外形图层和勾选步骤，重新检查当前图形、选区和 Profile。复核仍有效的步骤显示「已完成」。修复后如果线宽等条件已变，会重新开放需要返工的步骤。核对预览后点击「继续执行」。当前 Step 与有进度的默认原稿 Step 不同时，在顶栏选择要处理的 Step。
- **跑单体图 / 跑贴片图**会分别恢复选层、排版、镜像、裁剪及图框设置。已生成且目标层仍在时可直接「导出为 DWG」。DXF 包含画布微调，交付成功后自动删除本任务新建的画布和未改动的参考框层。若上次导出失败，可调整目录后重试。详见[单体图规格](specs/makedwg.md)与[贴片图规格](specs/makedwg_smt.md)。

「重新开始」只放弃当前工具、料号和 Step 的进度，不撤销已经写入 Genesis 的内容。整理成功或单体图导出成功后自动清除该项进度。退出工作台会清除全部未完成进度。

## 开发入口

工程边界见 [AGENTS.md](AGENTS.md)，开发依赖见 [requirements.txt](requirements.txt)。查找源码、配置和运行路径用 [项目结构](docs/context/MAP.md)，修改界面前查阅 [设计规范](design.md)。改动后先做[文档核验](docs/context/RUNBOOK.md#文档核验)。测试与打包见 [操作手册](docs/context/RUNBOOK.md)，发布检查由 [check_release.py](scripts/check_release.py) 执行。

## 工具清单

按工具名称或 `tool_id` 搜索。最后一列链接到行为规格，暂未单列规格的工具链接到实现。

| 分组 | 模块 | `tool_id` | 模块版本 | 核心能力与交互约定 | 行为规格 |
| :--- | :--- | :--- | :---: | :--- | :--- |
| 原稿处理 | **一键整理原稿** | `prepare_origin` | **`V1.0`** | 按勾选步骤先整理外形，再归零、建立 Profile。外形异常时在归零前暂停，修复后重检再继续 | [实现](src/xytd_cam/modules/origin_geometry.py) |
| 原稿处理 | **整理外形** | `tidy_outline` | **`V1.0`** | 统一 r1 线宽，检查并定位异常轮廓 | [实现](src/xytd_cam/modules/origin_geometry.py) |
| 原稿处理 | **图形归零点** | `zero_point` | **`V1.0`** | 以外形层（默认 GKO）闭合外框中心线的实际最低点归零，同高取最左点，含圆弧极值。所有图层与已有 Profile 同步移动，允许负 X。有选区时须选中一个完整的独立外框 | [实现](src/xytd_cam/modules/origin_geometry.py) |
| 原稿处理 | **建立 Profile** | `build_profile` | **`V1.0`** | 从外围闭合轮廓建立 Profile。一致时跳过。核对闭合、形状、位置和尺寸，允许等价共线分段。仅最终 Profile 复核允许顺接圆弧接点沿切向微调，不能据此放宽 GKO 平移检查 | [实现](src/xytd_cam/modules/origin_geometry.py) · [复核](src/xytd_cam/modules/origin_translation.py) |
| 原稿处理 | **线路焊盘转 PAD** | `construct_pads` | **`V1.0`** | 在临时层转换焊盘，对比铜面后写回 | [实现](src/xytd_cam/modules/origin_operations.py) |
| 原稿处理 | **选择 PAD** | `select_pad` | **`V1.0`** | 选中当前工作层的全部焊盘 | [实现](src/xytd_cam/modules/origin_operations.py) |
| 原稿处理 | **分析原稿线宽线距** | `analyze_width_spacing` | **`V1.0`** | 优先匹配原稿 Step，按勾选层的实时铜面检查有效线宽与线距，与单只检查共用测量和定位口径 | [line_check.md](specs/line_check.md) |
| 原稿处理 | **删除+++层** | `delete_plus_layers` | **`V1.0`** | 勾选清理料号矩阵中以三个加号结尾的图层 | [实现](src/xytd_cam/modules/origin_operations.py) |
| 原稿处理 | **拷贝单片** | `copy_edit` | **`V1.0`** | 从原稿创建单片，不覆盖已有单片 | [实现](src/xytd_cam/modules/origin_operations.py) |
| 单只处理 | **跑单体图** | `makedwg` | **`V1.26`** | 按矩阵顺序选层，在「排版与预览」调整间距、列数、旋转、底层镜像和图框填充率。默认裁剪板外图元。生成 1:1 画布后可微调，「导出为 DWG」交付 `<STEP>-dwg.dxf`，可分拣至 `DWG`。交付后自动删除经核实的新建层 | [makedwg.md](specs/makedwg.md) |
| 单只处理 | **跑贴片图** | `makedwg_smt` | **`V1.0`** | 仅列 `GW-GTP`/`GW-GTO`/`GW-GBP`/`GW-GBO` 四层（缺层自动跳过），按顶底两组合并生成独立 `<STEP>-smt` 画布与左半净空贴片图框，「导出为 DWG」交付 `<JOB>-贴片图.dxf` 并可分拣至 `SMT` | [makedwg_smt.md](specs/makedwg_smt.md) |
| 单只处理 | **批量拉边** | `stretch_edge` | **`V1.7`** | 按当前工作层预选闭合线框拉边。自动贴边或手动指定边，可参考 Profile 或图层。无参照时重复执行会累加位移。删除后逐段重绘，中断需核对现场 | [stretch_edge.md](specs/stretch_edge.md) |
| 单只处理 | **线宽线距检查** | `line_check` | **`V1.17`** | 优先匹配单片 Step，按勾选层统计最小有效线宽和正常异网最小线距。结合 Genesis DFM 核对，异网低于 `0.040 mm` 报制程异常，同网细缝仅作低优先级提示不阻断放行，支持逐处定位 | [line_check.md](specs/line_check.md) |
| 单只处理 | **网络对比** | `netlist_compare` | **`V1.5`** | 按配置识别原稿和单片，兼容 `orig/edit`、`net/pcs` 及自定义角色。缺 Step 或两端相同时拦截。有 `gko` 时设为 `misc`，无则跳过该操作，打开 Genesis 网络对比窗口 | [netlist_compare.md](specs/netlist_compare.md) |
| 单只处理 | **线性铜皮分离** | `linear_separate` | **`V1.0`** | 默认不选层，仅列信号/混合层。逐层独立隔离，预检输出层与 `+++` 占用后运行 `valor_dfm_fill_to_outline` 输出 `<层名><后缀>` 层，核验非空后保留输出层并移除原层被包络线弧 | [linear_separate.md](specs/linear_separate.md) |
| 单只处理 | **Surface铜皮分离** | `surface_separate` | **`V1.0`** | 默认不选层，仅列信号/混合层。逐层独立隔离，预检输出层占用后移出 `surface` 至 `<层名><后缀>` 层并保留；开启「铜皮外框线」时同步移出被铜皮包络的 `line`/`arc` | [surface_separate.md](specs/surface_separate.md) |
| 单只处理 | **铜皮转网格** | `copper_to_mesh` | **`V1.0`** | 默认不选层，列非钻孔/非外形板层。支持整板（仅 `surface`，不动走线焊盘）与局部（单选当前工作层预选），在隔离临时层转为 45° 交叉网格（校验步距 > 线宽）并安全写回 | [copper_to_mesh.md](specs/copper_to_mesh.md) |
| 单只处理 | **网格转铜皮** | `mesh_to_copper` | **`V1.0`** | 默认不选层，列非钻孔/非外形板层。支持整板与局部（单选当前工作层预选），在隔离临时层轮廓化、分离岛孔并按最大填孔阈值保留大开窗，整板替换或局部追加写回 | [mesh_to_copper.md](specs/mesh_to_copper.md) |
| 单只处理 | **快速填充网络间隙** | `fill_gap` | **`V1.0`** | 默认不选层，仅列信号/混合层。按设定间隙阈值（µm，上限 5080）调用 `valor_dfm_clean_holes` 填充碎缝，自动预检并清理 `+++` 备份层，失败必关检查表 | [fill_gap.md](specs/fill_gap.md) |
| 单只处理 | **加泪滴** | `teardrop` | **`V1.0`** | 默认不选层，仅列信号/混合层。按设定单边间距（泪滴到铜 ≤ 508 µm、泪滴到孔 ≤ 6858 µm）调用 `frontline_dfm_tear_drop` 添加 Filleted 泪滴，自动清理 `+++` 备份层 | [teardrop.md](specs/teardrop.md) |
| 单只处理 | **倒角** | `chamfer` | **`V1.0`** | 默认不选层，仅列信号/混合层。按设定倒角半径（µm，上限 5080，对应 `pp_optimal_radius`）调用 `smooth_joints` 优化转角与瓶颈，自动预检并清理 `+++` 备份层 | [chamfer.md](specs/chamfer.md) |
| 单只处理 | **圆滑铜皮** | `smooth_copper` | **`V1.0`** | 默认不选层，仅列信号/混合层。按档位（较小 100 / 适中 200 / 较大 300 µm）在隔离临时层圆滑 `surface` 后备份写回，保留走线与焊盘；写回异常保留备份层不丢铜 | [smooth_copper.md](specs/smooth_copper.md) |
| 单只处理 | **字符编辑** | `char_edit` | **`V1.0`** | 动态读取当前活动工作层并校验活动工单/Step，支持右上角悬浮连续框选栏。将框选文字在隔离临时层打散换圆点符号，按连通组件与 X/Y 排版方向逐字符先清选区再缩放与防碰撞重排，以 `cover` 模式精准替换原字并零静默清理 | [char_edit.md](specs/char_edit.md) |
| 钻孔处理 | **槽孔+2** | `slot_add_one` | **`V1.52`** | 默认勾选含槽孔刀的层，预览不改变勾选。全批预检后逐层按本层原刀号写回、复核。只将槽刀 `drill_size` 增加 2 µm，成品径和圆孔刀不变。执行失败后锁定，先核对实表再刷新 | [slot_add_one.md](specs/slot_add_one.md) |
| 钻孔处理 | **删除重孔** | `delete_dup_hole` | **`V1.7`** | 仅列钻孔层，默认全不勾，换料号刷新后清空。确认料号、Step 和所选层后执行 DFM 删除重孔。**不可撤销**，失败可能已部分执行，须核对现场及临时层 | [delete_dup_hole.md](specs/delete_dup_hole.md) |
| 钻孔处理 | **检测最大孔和最小孔** | `drill_big_small` | **`V1.0`** | 读取所选钻孔层本层刀具表（不带 `break_sr`），绑定真实刀号并过滤未钻空刀（`count<=0`），统计最大与最小孔径（mm）。任一层读表失败整体判失败，避免缺层误报 | [drill_big_small.md](specs/drill_big_small.md) |
| 钻孔处理 | **钻孔补整** | `drill_resize` | **`V1.0`** | 默认不选刀，支持左卡整层与右卡逐刀预览并按 0.05 mm 进制向上补整。内联确认、同层撞径整批中止，写后全字段复核并在失败后锁定要求核对刷新 | [drill_resize.md](specs/drill_resize.md) |
| 钻孔处理 | **钻孔分析检查** | `drill_analysis` | **`V1.0`** | 零 `shapely` 依赖，驱动 `valor_analysis_brd_drill` 仅读取 9 项长度间距分类（排除百分比项），报出两孔最小距离（mm）。截断或读异常时标示结果不完整并清理临时探针目录 | [drill_analysis.md](specs/drill_analysis.md) |
| SET处理 | **加 MARK/SMT** | `add_mark_smt` | **`V1.10`** | 顶栏支持切换 STEP 与一键刷新；`QPainter` 等比板框空间蓝图（实时绘制工艺边、SMT 铜环、MARK 靶点与右下角 `+5mm` 防呆标尺）+ 2×2 紧凑坐标矩阵 + 2 列目标层芯片网格；按连片 Step 角色识别并读取四角 `PROF_LIMITS` 精确生成 9 层标准 MARK 点与 SMT 定位孔，写入前后通过 `preserve_editor_state` / `isolated_layer_scope` 保护并恢复现场 | [add_mark_smt.md](specs/add_mark_smt.md) |
| SET处理 | **SET封边** | `fengbian_set` | **`V1.0`** | 自动定位唯一连片 Step，按 2~10 层实际存在层对自适应封边（整对缺层跳过，不成对拦截）。`sr_margin=0.2 mm`，先临时层试算再备份写回并复核 | [fengbian.md](specs/fengbian.md) |
| PNL处理 | **PNL封边** | `fengbian_pnl` | **`V1.0`** | 仅在角色唯一的拼板 Step 执行，按 2~10 层实际存在层对自适应封边（整对缺层跳过，不成对拦截）。`sr_margin=0.3 mm`，先临时层试算再备份写回并复核 | [fengbian.md](specs/fengbian.md) |
| PNL处理 | **模板框对齐** | `align_frame` | **`V1.13`** | 五点定位兼容 `mb` 和 `mb+4`，无 `mk` 也可全层平移，保持中部孔组与顶边的距离。逐层核验并修复完整框线，保留规格文字更新和非钻孔层顶边打散。 | [align_frame.md](specs/align_frame.md) |
| PNL处理 | **加尾孔** | `endhole` | **`V1.10`** | 仅列钻孔属性层，默认不选，换料号刷新后清空。按微米刀径本地预览，核实毫米单位、目标和刀径后直接写入 `.drill_first_last=last` 的 PAD，回读核对新增孔。中断可能部分写入，先核对再处理 | [endhole.md](specs/endhole.md) |
| PNL处理 | **沉镀金面积计算** | `gold_area` | **`V1.14`** | 仅 PNL 结果可作生产依据，其他 Step 结果待确认。按线路与阻焊配对计算，`1S` 料号 `gtl/ct` 齐全时只算顶面。参与面的 `ct-`、`cb-` 或 `dist_map` 已占用时保留原层并停止计算 | [gold_area.md](specs/gold_area.md) |
| 资料输出 | **输出 TGZ** | `output_tgz` | **`V1.7`** | 全工单 ODB++ 归档，可选导出前保存。禁用覆盖且已有同名件时，保存前停止。独立中转并核对本批唯一非空归档，自动分拣至版本目录下的 `CAM` | [output_tgz.md](specs/output_tgz.md) |
| 资料输出 | **DXF 输出** | `output_dxf` | **`V1.14`** | 默认不选层，底层默认镜像。可在临时层预处理，遇同名临时层停止。旋转或翻转从属 Step 在源 Step 预处理，仅支持 1:1 导出。涨缩需切到源 Step 或非从属拼板。自动分拣至版本目录下的 `JG` | [output_dxf.md](specs/output_dxf.md) |
| 资料输出 | **输出 GBR** | `output_gerber` | **`V2.4`** | 默认不选层，默认开启导出前网络检测。开短路或报告无法确认时停止。支持逐层镜像、正负片和固定涨缩，换料号刷新后重置选择和参数。核对本批文件后分拣 | [output_gerber.md](specs/output_gerber.md) |
| 资料输出 | **钻带输出** | `output_drl` | **`V1.13`** | 默认不选层，窗口仅列钻孔层。普通入口 `lt_excellon` 依赖 AutoCAM.LT，专用机台仅限隔离部署。追溯实际源 Step，对勾选层**不可撤销**地清重孔，失败即停。同步从属 Step 后逐层核验钻带内容，整批通过才交付 | [output_drl.md](specs/output_drl.md) |
