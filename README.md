# 鑫盈通达工程自动化（XYTD_CAM）

XYTD_CAM 为 Genesis 2000 提供 40 个 CAM 工具，覆盖原稿、单片、钻孔、SET、PNL 处理和资料导出。安装后按 **F10** 打开工作台。需要记录操作流程时，可单独使用免安装的需求采集器。

[项目索引](PROJECT_INDEX.md) · [工具清单](#工具清单) · [开发与部署](docs/context/RUNBOOK.md) · [版本历史](docs/context/history/README.md)

## 版本与分发

| 组件 | 版本 | 构建产物 |
| --- | --- | --- |
| CAM 套件 | **V3.83** | `dist/XYTD_CAM_Setup_V3.83.exe` |
| 需求采集器 | **V1.10** | `dist/XYTD_Recorder_V1.10.exe` |

版本由 [contracts/tools.py](src/xytd_cam/contracts/tools.py) 定义，经 [ui/theme/tokens.py](src/xytd_cam/ui/theme/tokens.py) 导出。支持 Windows 10/11 x64，开发与构建使用 64 位 Python 3.12。表中列出预期文件名，同名旧包仍需按[构建记录](docs/context/RUNBOOK.md#构建与发布检查)核实来源。部署前核对[实机验证缺口](docs/context/RISKS.md)和[冒烟清单](specs/release_checklist.md)。

## 安装与使用

1. 在目标工程机上运行套件安装包，确认管理员权限提示。核对自动检测的 Genesis 根目录，另选不含空格的 ASCII 安装路径，避免与源码仓库或 Genesis 目录重叠。
2. 按现场习惯选择 `ORIG / EDIT / SET / PNL` 或 `NET / PCS / SET / PNL`，点击「一键安装」。之后可在工作台底栏齿轮中调整 Step 映射。
3. 重启 Genesis，打开样本料号，按 **F10**，按分组选择工具。写入前核对工单、Step 和目标层，首次验证使用样本副本。
4. 更新时选择原目录「覆盖升级」。同一 Genesis 要改装到其他目录时，先卸载当前套件。选择「卸载并还原」后核对原 F10 绑定。旧版多目录安装的处理见[安装与排障](docs/context/RUNBOOK.md#安装与排障)。

独立采集器无需安装或提权。选择含 `log-genflex*` 的日志目录，开始采集后在 Genesis 重现操作，停止后导出包含三份文件的 ZIP。打包失败时，已停止的录制只保存在当前窗口内。点击「选目录重试」可重新保存，取消选目录仍保留记录。确认放弃或关闭后无法恢复。分享前检查内容并确认授权。

### 多工单选择

工作台默认自动跟随 Genesis 活动页。启动时无法确定目标会提示选择料号和 Step，取消选择不会执行业务。点击标题下方的目标条，可从已打开工单中选择料号和 Step，点击「锁定目标」。锁定后新开的工具刷新时仍核对该目标。目标已关闭时，点击目标条重新选择，或点击右侧 × 恢复自动跟随。退出工作台后锁定自动清除。

切换或解除锁定后，已打开的工具沿用启动时的模式。请关闭并重开需要切换目标的工具。全选 PAD 和删除+++层仍要求当前活动页与目标一致。部分封边和选区工具启动即执行，请先核对目标。详见[多工单核对](docs/context/MAP.md#多工单核对)。

### 故障诊断中心

工具报错时，点击「导出诊断包」并选择 ZIP 保存位置。关闭弹窗后，点击工作台底栏齿轮左侧的脉搏图标，按功能、类型或故障编号找到记录，核对发生时间和详情后再导出。提示「记录未保存」时，请在关窗前直接导出或复制报错。

**钻带未交付时**　先看报错中的清孔状态。点击「复核本批」，也可以从导出窗口或故障诊断中心打开「钻带复核」，按编号查看图层、刀号、孔径、坐标和处理建议。「重新核验」只读同批隔离记录，可在无 Genesis 会话时使用。已尝试清孔的工单请先核对现场，复核不会重复清孔、导出或交付。隔离件含原始工艺数据，按[留存范围](specs/output_drl.md#分级与离线复核)在本机保管。

诊断包固定包含 8 项脱敏后的文本/JSON 诊断记录（只保存在本机，故障诊断中心详情区同步展示关键摘录），具体包含项、保留周期与限长脱敏规则见[配置与日志](docs/context/MAP.md#配置与日志)。分享前请检查报错原文、层名、工艺参数和钻带核验失败时附带的异常图元坐标及属性，确认可以交给维护人员。若提示写入结果未确认，先核对 Genesis 现场和输出文件，不要重复执行。

### 误关页面后继续

保持工作台打开，回到同一料号、同一 Step 后重开工具。工作台按工具、料号和 Step 分别记住未完成的进度。重开不会自动执行剩余步骤。

- **一键整理**会恢复外形图层和勾选步骤，重新检查当前图形、选区和 Profile。复核仍有效的步骤显示「已完成」。修复后如果线宽等条件已变，会重新开放需要返工的步骤。核对预览后点击「继续执行」。当前 Step 与有进度的默认原稿 Step 不同时，在顶栏选择要处理的 Step。
- **生成单体图 / 生成贴片图**会分别恢复选层、排版、镜像及图框设置。贴片图另恢复裁剪设置。单体图同时恢复临时命名、面别、辅料归属和生成位置。已生成且目标层仍在时，可复核后「导出为 DWG」。单体图画布微调后可重新生成或本次不带名称导出。交付成功后自动删除本任务新建的单体图画布和参考框层（贴片图沿用摘要保护）。若上次导出失败，可调整目录后重试。详见[单体图规格](specs/makedwg.md)与[贴片图规格](specs/makedwg_smt.md)。
- **原稿线宽线距 / 单片线宽线距**在同一料号内记住上次停留的 Step、勾选线路层、线距门禁设置、扫描结果及明细查看位置，重开窗口直接还原上次界面并将按钮切为「重新扫描」（状态栏提示扫描时间与改图重扫提醒）；切换至其他料号或退出工作台时自动清空记忆，关窗仍正常释放 Genesis 临时标尺层与 DFM 结果窗。

「重新开始」只放弃当前工具、料号和 Step 的进度，不撤销已经写入 Genesis 的内容。整理成功或单体图导出成功后自动清除该项进度。退出工作台会清除全部未完成进度。

## 开发入口

工程边界见 [AGENTS.md](AGENTS.md)，开发依赖见 [requirements.txt](requirements.txt)。查找源码、配置和运行路径用 [项目结构](docs/context/MAP.md)，修改界面前查阅 [设计规范](design.md)，钻带独立机台开发与盘库见 [机台开发专属](docs/context/DRL_MACHINE.md)。改动后先做[文档核验](docs/context/RUNBOOK.md#文档核验)。测试与打包见 [操作手册](docs/context/RUNBOOK.md)，发布检查由 [check_release.py](scripts/check_release.py) 执行（日常快测可用 `--fast`，跨工具离线连跑见 [smoke_e2e_board.py](scripts/smoke_e2e_board.py)）。

## 工具清单

工作台采用左侧工艺阶段轨与右侧单屏双列磁贴布局（资料导出沉底、打开工具只刷新顶栏与左轨活跃微点不抢切当前阶段、顶栏主动锁定/解锁目标时联动切轨，按钮提供精密微动按压回弹反馈），支持右键任意工具固定至顶部常用槽，并保留 `Ctrl+K` 快捷搜索（支持新旧工具名、新旧分组名或 `tool_id`）。最后一列链接到行为规格，暂未单列规格的工具链接到实现。

| 分组 | 模块 | `tool_id` | 模块版本 | 核心能力与交互约定 | 行为规格 |
| :--- | :--- | :--- | :---: | :--- | :--- |
| 原稿处理 | **一键整理** | `prepare_origin` | **`V1.1`** | 按勾选步骤先整理外形，再归零、建立 Profile。外形异常时在归零前暂停，修复后重检再继续 | [实现](src/xytd_cam/modules/origin/geometry.py) |
| 原稿处理 | **整理外形** | `tidy_outline` | **`V1.1`** | 统一 r1 线宽，检查并定位异常轮廓 | [实现](src/xytd_cam/modules/origin/geometry.py) |
| 原稿处理 | **图形归零** | `zero_point` | **`V1.1`** | 以外形层（默认 GKO）闭合外框中心线的实际最低点归零，同高取最左点，含圆弧极值。所有图层与已有 Profile 同步移动，允许负 X。有选区时须选中一个完整的独立外框 | [实现](src/xytd_cam/modules/origin/geometry.py) |
| 原稿处理 | **建立 Profile** | `build_profile` | **`V1.1`** | 从外围闭合轮廓建立 Profile。一致时跳过。核对闭合、形状、位置和尺寸，允许等价共线分段。仅最终 Profile 复核允许顺接圆弧接点沿切向微调，不能据此放宽 GKO 平移检查 | [实现](src/xytd_cam/modules/origin/geometry.py) · [复核](src/xytd_cam/modules/origin/translation.py) |
| 原稿处理 | **焊盘转 PAD** | `construct_pads` | **`V1.1`** | 在临时层转换焊盘，对比铜面后写回 | [规格](specs/construct_pads.md) · [实现](src/xytd_cam/modules/origin/operations.py) |
| 原稿处理 | **全选 PAD** | `select_pad` | **`V1.11`** | 选中当前工作层的全部焊盘 | [实现](src/xytd_cam/modules/origin/operations.py) |
| 原稿处理 | **原稿线宽线距** | `analyze_width_spacing` | **`V1.7`** | 优先匹配原稿 Step，测量有效走线宽度、异网最小线距和最小孔环。跳过网格本体测宽，保留外伸引线及网格内外异网测距。支持线距门禁、虚拟标尺和同料号会话记忆 | [line_check.md](specs/line_check.md) |
| 原稿处理 | **删除+++层** | `delete_plus_layers` | **`V1.21`** | 勾选整个料号中以恰好三个加号结尾的图层。确认后逐层复核各 Step 图元、矩阵、Step 列表和活动页，发现变化或核验失败即停止 | [实现](src/xytd_cam/modules/origin/operations.py) |
| 原稿处理 | **创建单片** | `copy_edit` | **`V1.1`** | 从原稿创建单片，不覆盖已有单片。创建后逐层复核，发现差异时保留单片，提示首处差异，请核查后再使用 | [实现](src/xytd_cam/modules/origin/operations.py) |
| 单片处理 | **生成单体图** | `makedwg` | **`V1.38`** | 按矩阵顺序选层，主窗口支持切换 `PROFILE`/`GKO` 外形来源（默认 `PROFILE`，无则回退 `gko` 改 `r10`），「图层规则设置」可恢复安装包预置规则、排序、导入导出及合并同面辅料（自动过滤单体图与贴片图双画布层）。「排版与预览」可改名称和面别，自动字高放大 1.5 倍。保留板外和跨界图元，生成 1:1 画布。图框顶部工艺文字横排 3 行、标题栏下方新增 7 行工艺说明。「导出为 DWG」交付含可编辑名称的 `<JOB>-单体图.dxf`，可分拣至 `DWG`，交付后强制删除本次新建的画布与参考框层 | [makedwg.md](specs/makedwg.md) |
| 单片处理 | **生成贴片图** | `makedwg_smt` | **`V1.65`** | 仅列 `GW-GTP`/`GW-GTO`/`GW-GBP`/`GW-GBO` 四层，顶底两组各自同位置叠放，并按丝印/锡膏生成 `<STEP>-smt-silk`、`<STEP>-smt-paste` 两个独立工艺层（保留负片消除与全量可删预检）。支持 Excel BOM 自动识别、手动框选或预留空白；右侧 5 行工艺说明窄栏化（~27% 宽）并紧缩 BOM 行高，在「上表下宽图 / 左全高图+右表」之间按纸面图形最大自动择优，预览窗可手切位置。导出 `<JOB>-贴片图.dxf` 校验保留两个独立 DXF 图层属性与实体图元，可分拣至 `SMT` | [makedwg_smt.md](specs/makedwg_smt.md) |
| 单片处理 | **批量拉边** | `stretch_edge` | **`V1.8`** | 按当前工作层预选闭合线框拉边。自动贴边或手动指定边，可参考 Profile 或图层。无参照时重复执行会累加位移。删除后逐段重绘，中断需核对现场 | [stretch_edge.md](specs/stretch_edge.md) |
| 单片处理 | **单片线宽线距** | `line_check` | **`V1.25`** | 优先匹配单片 Step，与原稿共用测量和定位规则。多层并行测量，Genesis DFM 与本地计算同步进行。门禁默认留空，设置后按异网类别标红超限处数。保留孔环和 PTH to Copper 定位 | [line_check.md](specs/line_check.md) |
| 单片处理 | **阻抗线调整** | `impedance_adjust` | **`V1.0`** | 在独立工作层预选完整差分线，按批输入正整数线宽和净距（μm）。对称调距、重接过渡、定位未完成区域。合回原层后自行复核 | [impedance_adjust.md](specs/impedance_adjust.md) |
| 单片处理 | **网络对比** | `netlist_compare` | **`V1.1`** | 按原稿与单片角色预选两个 Step，开始对比会更新双方参考网络表。按 `ref/ref` 统计短路与开路，检出缺陷时保留 Genesis 高亮页 | [netlist_compare.md](specs/netlist_compare.md) |
| 单片处理 | **分离线性铜皮** | `linear_separate` | **`V1.11`** | 默认不选层，仅列信号/混合层。逐层独立隔离，预检输出层与 `+++` 占用后运行 `valor_dfm_fill_to_outline` 输出 `<层名><后缀>` 层，保留产物，核对覆盖、符号、孔洞与选区后才可回删。现场仍有非目标混入，生产停用 | [linear_separate.md](specs/linear_separate.md) |
| 单片处理 | **分离面铜** | `surface_separate` | **`V1.1`** | 默认不选层，仅列信号/混合层。逐层独立隔离，预检输出层占用后移出 `surface` 至 `<层名><后缀>` 层并保留；开启「铜皮外框线」时同步移出被铜皮包络的 `line`/`arc` | [surface_separate.md](specs/surface_separate.md) |
| 单片处理 | **铜皮转网格** | `copper_to_mesh` | **`V1.43`** | 无图层勾选列表：在 Genesis 当前激活工作层点选或框选目标铜皮图元（不限 `board`/`misc` 及图层属性，仅排除 `xytd_` 临时层，自动忽略其他图层残留选区），确认网格线宽与步距后点「确定」执行；单次 `sel_copy_other` 采集并 `copy_layer` 镜像复核，隔离临时层转为 45° 交叉网格后安全写回；支持右上角置顶「连续框选」悬浮栏 | [copper_to_mesh.md](specs/copper_to_mesh.md) |
| 单片处理 | **网格转铜皮** | `mesh_to_copper` | **`V1.43`** | 无图层勾选列表：在 Genesis 当前激活工作层点选或框选目标网格图元（不限 `board`/`misc` 及图层属性，仅排除 `xytd_` 临时层，自动忽略其他图层残留选区），确认最大填孔阈值后点「确定」执行；单次 `sel_copy_other` 采集并 `copy_layer` 镜像复核，隔离临时层轮廓化、分离岛孔并按阈值保留大开窗后安全写回；支持右上角置顶「连续框选」悬浮栏 | [mesh_to_copper.md](specs/mesh_to_copper.md) |
| 单片处理 | **填充网络间隙** | `fill_gap` | **`V1.1`** | 默认不选层，仅列信号/混合层。按设定间隙阈值（µm，上限 5080）调用 `valor_dfm_clean_holes` 填充碎缝，自动预检并清理 `+++` 备份层，失败必关检查表 | [fill_gap.md](specs/fill_gap.md) |
| 单片处理 | **加泪滴** | `teardrop` | **`V1.1`** | 默认不选层，仅列信号/混合层。按设定单边间距（泪滴到铜 ≤ 508 µm、泪滴到孔 ≤ 6858 µm）调用 `frontline_dfm_tear_drop` 添加 Filleted 泪滴，自动清理 `+++` 备份层 | [teardrop.md](specs/teardrop.md) |
| 单片处理 | **倒角** | `chamfer` | **`V1.1`** | 默认不选层，仅列信号/混合层。按设定倒角半径（µm，上限 5080，对应 `pp_optimal_radius`）调用 `smooth_joints` 优化转角与瓶颈，自动预检并清理 `+++` 备份层 | [chamfer.md](specs/chamfer.md) |
| 单片处理 | **铜皮平滑** | `smooth_copper` | **`V1.1`** | 默认不选层，仅列信号/混合层。按档位（较小 100 / 适中 200 / 较大 300 µm）在隔离临时层圆滑 `surface` 后备份写回，保留走线与焊盘；写回异常保留备份层不丢铜 | [smooth_copper.md](specs/smooth_copper.md) |
| 单片处理 | **字符编辑** | `char_edit` | **`V1.23`** | 按活动工单、Step 和工作层单组框选（支持原文字、已打散线/圆点及 `surface` 实体），多组分散字符预警并拦截。选中字符后只读实测当前字高、D 码、间距与排向并自动回填至主窗体与右上角可编辑悬浮栏（支持「锁定参数」开关保持目标值并持续对比实测值）；默认自动识别横排、旋转竖排、正立竖排与任意斜角，整组摆平按油墨外轮廓等比缩放与排版，复核后以 `cover` 匹配替换原字；写回未确认时保留原字备份并提示层名 | [char_edit.md](specs/char_edit.md) |
| 钻孔处理 | **槽刀 +2μm** | `slot_add_one` | **`V1.54`** | 默认勾选含槽孔刀的层，预览不改变勾选。全批预检后逐层按本层原刀号写回、复核。槽刀 `drill_size` 按原值加 2 µm 写入，换算回显另列实读值，成品径和圆孔刀不变。执行失败后锁定，先核对实表再刷新 | [slot_add_one.md](specs/slot_add_one.md) |
| 钻孔处理 | **删除重孔** | `delete_dup_hole` | **`V1.8`** | 仅列钻孔层，默认全不勾，换料号刷新后清空。确认料号、Step 和所选层后执行 DFM 删除重孔。**不可撤销**，失败可能已部分执行，须核对现场及临时层 | [delete_dup_hole.md](specs/delete_dup_hole.md) |
| 钻孔处理 | **钻孔取整** | `drill_resize` | **`V1.6`** | [钻孔分析](specs/drill_analysis.md)按严重度分档读取最小孔距后，顶部以 4:6 并排双仪表卡呈现 Genesis 最小孔距（含实体键帽定位、虚拟双端标尺及局部单点只读定位排查）与全部/单层[最大最小孔径](specs/drill_big_small.md)及预计值；主工作区左侧选钻孔层、右侧带列头与色阶行预览并支持任意有加工数圆孔刀直接编辑目标孔径，经动态扩径孔距门禁（≥ 0.100 mm）核验后按原刀号写回并复核 | [drill_resize.md](specs/drill_resize.md) |
| SET 处理 | **加 MARK 点与定位孔** | `add_mark_smt` | **`V1.14`** | 顶栏支持切换 STEP 与一键刷新；`QPainter` 等比板框空间蓝图（实时绘制工艺边、SMT 铜环、MARK 靶点与右下角 `+5mm` 防呆标尺）+ 2×2 紧凑坐标矩阵 + 2 列目标层芯片网格；按连片 Step 角色识别并读取四角 `PROF_LIMITS` 精确生成 9 层标准 MARK 点与 SMT 定位孔，写入前后通过 `preserve_editor_state` / `isolated_layer_scope` 保护并恢复现场 | [add_mark_smt.md](specs/add_mark_smt.md) |
| SET 处理 | **SET封边** | `fengbian_set` | **`V1.5`** | 自动定位唯一连片 Step，按 2~10 层实际存在层对自适应封边（整对缺层跳过，不成对拦截）。先复位实心填充参数后按 X/Y 各 `step_margin=0.15 mm`、`sr_margin=0.3 mm` 批量填铜，跳过重叠区并逆序直通反相合并，先临时层试算再备份写回并复核 | [fengbian.md](specs/fengbian.md) |
| PNL 处理 | **对齐模板框** | `align_frame` | **`V1.21`** | 五点定位兼容 `mb` 和 `mb+4`，支持宽度 `X` 与高度 `Y` 自动对齐（如 250→260 宽幅拉宽、缩窄及二次微调），界面提供二维左下锚点叠加预览与 X/Y 双轴常驻位移展示；无 `mk` 也可全层平移，自动避开底边文字与板外备件区并保持中部孔组相对位置，逐层核验并重绘完整横/竖框线，规格文字更新扫描全部矩阵图层（不限 `board`/`misc` 属性）并保留非钻孔层顶边打散 | [align_frame.md](specs/align_frame.md) |
| PNL 处理 | **加尾孔** | `endhole` | **`V1.12`** | 仅列钻孔属性层，默认不选，换料号刷新后清空。按微米刀径本地预览。写入前自动将本层合法零长度尾孔线转为圆孔焊盘，回读核对孔位、刀径和原属性，再写入并复核新增尾孔。中断后先核对现场，勿重复写入 | [endhole.md](specs/endhole.md) |
| PNL 处理 | **PNL封边** | `fengbian_pnl` | **`V1.5`** | 仅在角色唯一的拼板 Step 执行，按 2~10 层实际存在层对自适应封边（整对缺层跳过，不成对拦截）。复位实心填充参数后按 `sr_margin=0.3 mm` 批量填铜并逆序直通反相合并（零 PROFILE 裁剪与文字铜底冗余），先临时层试算再备份写回并复核 | [fengbian.md](specs/fengbian.md) |
| PNL 处理 | **网格PNL封边** | `fengbian_mesh_pnl` | **`V1.1`** | 仅在唯一拼板 Step 执行：先铺 45° 交叉网格，再于全局复用单层 `fedge` 锁死参数铺四周实心铜合并，负层非文字图元原地外扩 0.25 mm 并以 PROFILE 0.6 mm 裁剪归一化，字符区缓存尺寸并分批建局部实铜底后反相掏空 | [fengbian.md](specs/fengbian.md) |
| PNL 处理 | **排气槽PNL封边** | `fengbian_vent_pnl` | **`V1.1`** | 仅在唯一拼板 Step 执行：始终弹窗手工选层与逐层设定 45°/135°，铺 8 mm 线宽 / 10 mm 线距表格式斜线（不铺四周实心铜），线/弧/文字不外扩，静态文字分批建局部铜底、`$$` 动态文字在试算层按 3 mm 负性开窗避让并正性叠回 | [fengbian.md](specs/fengbian.md) |
| PNL 处理 | **复杂产品封边** | `fengbian_complex` | **`V1.1`** | 仅在唯一拼板 Step 执行：始终弹窗逐层组合「不填铜 / 实心铜 / 网格铜 / 排气槽（45°/135°）」样式，实心层走直通流程、其余各组复用对应单工具等价优化口径，未选层零改动 | [fengbian.md](specs/fengbian.md) |
| PNL 处理 | **计算金面积** | `gold_area` | **`V1.16`** | 仅 PNL 结果可作生产依据，其他 Step 结果待确认。按线路与阻焊配对计算，`1S` 料号 `gtl/ct` 齐全时只算顶面。自动清理本次确认的拍平层、填铜备份层和距离图，参与面辅助层重名时保留原层并停止计算 | [gold_area.md](specs/gold_area.md) |
| 资料导出 | **导出 TGZ** | `output_tgz` | **`V1.11`** | 全工单 ODB++ 归档，默认导出前保存，可关闭。先在独立目录校验归档完整性，通过后自动替换同名旧件。开启自动分拣时交付至版本目录下的 `CAM` | [output_tgz.md](specs/output_tgz.md) |
| 资料导出 | **导出 DXF** | `output_dxf` | **`V1.18`** | 默认不选层，底层默认镜像。可在临时层执行严格去重，并仅对开窗/阻焊/电磁膜/线路等面层在单片中转轮廓熔合，外形/补强/Mark 等纯线层保持原线条拓扑；遇同名临时层停止。旋转或翻转从属 Step 在源 Step 预处理，仅支持 1:1 导出。涨缩需切到源 Step 或非从属拼板。自动分拣至版本目录下的 `JG` | [output_dxf.md](specs/output_dxf.md) |
| 资料导出 | **导出 GBR** | `output_gerber` | **`V2.44`** | 默认不选层，默认开启导出前网络检测。通过 `netlist_ref_update` 更新两个 Step 的参考网络表后比对 `ref/ref`。开短路或报告无法确认时停止。支持逐层镜像、正负片和固定涨缩，换料号刷新后重置选择和参数。核对本批文件后分拣 | [output_gerber.md](specs/output_gerber.md)（[2 层与 4 层 E105 对照通过](specs/output_gerber.md#3-导出前网络检测门禁v12-新增)） |
| 资料导出 | **导出钻带** | `output_drl` | **`V1.37`** | 普通导出在临时层打散钻字，层名不附加下划线，非镀钻字圆孔统一为 `r400`。默认不选层。「选主钻」选板层 `f01`，「选本步板层」排除已核实的空副钻，资料层可手选。默认 `lt_excellon` 依赖 AutoCAM.LT。常规双面板在隔离验证时[可选独立机台](specs/output_drl.md#常规双面板独立机台)。追溯实际源 Step（支持 `dwg` 等非标准命名 Step 独立导出，仅清理自身及 S&R 关联子板），清孔前核对会话和注册风险，无待同步从属 Step 时预检全部勾选层。清重孔**不可撤销**。展平临时层 `L_` 上自动将 399~401 µm 非镀 `.canned_text` 圆孔规范为标准 `r400`（不改动正式层），确认异常和证据不足均停止交付，本机留存同批复核依据，诊断包只含限长摘录。同步后逐层核验圆孔、有向直槽和横竖长圆焊盘槽，支持 `Plate`/`Nplate`/`Via` 镀别，刀表异常指出字段，同因提示合并，整批通过后直接覆盖同名文件 | [output_drl.md](specs/output_drl.md) |
