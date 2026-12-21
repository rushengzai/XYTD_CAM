# 鑫盈通达工程自动化（XYTD_CAM）

XYTD_CAM 为 Genesis 2000 提供 25 个 CAM 工具，覆盖原稿、单只、钻孔、SET、PNL 处理和资料输出。安装后按 **F10** 打开工作台。需要记录操作流程时，可单独使用免安装的需求采集器。

[项目索引](PROJECT_INDEX.md) · [工具清单](#工具清单) · [开发与部署](docs/context/RUNBOOK.md) · [版本历史](docs/context/history/README.md)

## 版本与分发

| 组件 | 版本 | 构建产物 |
| --- | --- | --- |
| CAM 套件 | **V2.83** | `dist/XYTD_CAM_Setup_V2.83.exe` |
| 需求采集器 | **V1.7** | `dist/XYTD_Recorder_V1.7.exe` |

版本由 [tokens.py](src/xytd_cam/ui/tokens.py) 定义。目标平台为 Windows 10 和 Windows 11。部署前核对 [实机验证缺口](docs/context/RISKS.md) 和 [冒烟清单](specs/release_checklist.md)。

## 安装与使用

1. 在目标工程机上运行套件安装包，确认管理员权限提示。核对自动检测的 Genesis 根目录，另选不含空格的 ASCII 安装路径，避免与源码仓库或 Genesis 目录重叠。
2. 按现场习惯选择 `ORIG / EDIT / SET / PNL` 或 `NET / PCS / SET / PNL`，点击「一键安装」。之后可在工作台底栏齿轮中调整 Step 映射。
3. 重启 Genesis，打开样本料号，按 **F10**，按分组选择工具。写入前核对工单、Step 和目标层，首次验证使用样本副本。
4. 更新时选择原目录「覆盖升级」。同一 Genesis 要改装到其他目录时，先卸载当前套件。选择「卸载并还原」后核对原 F10 绑定。旧版多目录安装的处理见[安装与排障](docs/context/RUNBOOK.md#安装与排障)。

独立采集器无需安装或提权。选择含 `log-genflex*` 的日志目录，开始采集后在 Genesis 重现操作，停止后导出包含三份文件的 ZIP。打包失败时，已停止的录制只保存在当前窗口内。点击「选目录重试」可重新保存，取消选目录仍保留记录。确认放弃或关闭后无法恢复。分享前检查内容并确认授权。

### 误关页面后继续

保持工作台打开，回到同一料号、同一 Step 后重开工具。工作台按工具、料号和 Step 分别记住未完成的进度。重开不会自动执行剩余步骤。

- **一键整理原稿**会恢复外形图层和勾选步骤，重新检查当前图形、选区和 Profile。复核仍有效的步骤显示「已完成」。修复后如果线宽等条件已变，会重新开放需要返工的步骤。核对预览后点击「继续执行」。当前 Step 与有进度的默认原稿 Step 不同时，在顶栏选择要处理的 Step。
- **跑单体图**会恢复选层与图框设置。已生成且目标层仍在时可直接「导出为 DWG」，保留在 Genesis 中的手动微调。若上次导出失败，可调整目录后重试。详见[单体图规格](specs/makedwg.md)。

「重新开始」只放弃当前工具、料号和 Step 的进度，不撤销已经写入 Genesis 的内容。整理成功或单体图导出成功后自动清除该项进度。退出工作台会清除全部未完成进度。

## 开发入口

工程边界见 [AGENTS.md](AGENTS.md)，开发依赖见 [requirements.txt](requirements.txt)。查找源码、配置和运行路径用 [项目结构](docs/context/MAP.md)，修改界面前查阅 [设计规范](design.md)。测试与打包见 [操作手册](docs/context/RUNBOOK.md)，发布检查由 [check_release.py](scripts/check_release.py) 执行。

## 工具清单

按工具名称或 `tool_id` 搜索。最后一列链接到行为规格，暂未单列规格的工具链接到实现。

| 分组 | 模块 | `tool_id` | 模块版本 | 核心能力与交互约定 | 行为规格 |
| :--- | :--- | :--- | :---: | :--- | :--- |
| 原稿处理 | **一键整理原稿** | `prepare_origin` | **`V1.0`** | 整理外形、归零、建立 Profile，外形异常时在归零前暂停，修复后重新检查并继续 | [实现](src/xytd_cam/modules/origin_geometry.py) |
| 原稿处理 | **整理外形** | `tidy_outline` | **`V1.0`** | 统一 r1 线宽，检查并定位异常轮廓 | [实现](src/xytd_cam/modules/origin_geometry.py) |
| 原稿处理 | **图形归零点** | `zero_point` | **`V1.0`** | 以外形层（默认 GKO）闭合外框中心线最底边的左端点归零。同高取最左点，圆弧取实际最低点。所有图层与已有 Profile 同步移动，允许负 X。有选区时须选中一个完整的独立外框 | [实现](src/xytd_cam/modules/origin_geometry.py) |
| 原稿处理 | **建立 Profile** | `build_profile` | **`V1.0`** | 从外围闭合轮廓生成板边界。复核闭合、形状、位置和尺寸，允许等价的共线分段和圆弧接点沿切向微调。已有 Profile 一致时跳过 | [实现](src/xytd_cam/modules/origin_geometry.py) · [复核](src/xytd_cam/modules/origin_translation.py) |
| 原稿处理 | **线路焊盘转 PAD** | `construct_pads` | **`V1.0`** | 在临时层转换焊盘，对比铜面后写回 | [实现](src/xytd_cam/modules/origin_operations.py) |
| 原稿处理 | **选择 PAD** | `select_pad` | **`V1.0`** | 选中当前工作层的全部焊盘 | [实现](src/xytd_cam/modules/origin_operations.py) |
| 原稿处理 | **分析原稿线宽线距** | `analyze_width_spacing` | **`V1.0`** | 优先匹配原稿 Step，按勾选层的实时铜面检查有效线宽与线距，与单只检查共用测量和定位口径 | [line_check.md](specs/line_check.md) |
| 原稿处理 | **删除+++层** | `delete_plus_layers` | **`V1.0`** | 勾选清理料号矩阵中以三个加号结尾的图层 | [实现](src/xytd_cam/modules/origin_operations.py) |
| 原稿处理 | **拷贝单片** | `copy_edit` | **`V1.0`** | 从原稿创建单片，不覆盖已有单片 | [实现](src/xytd_cam/modules/origin_operations.py) |
| 单只处理 | **跑单体图** | `makedwg` | **`V1.13`** | 默认 0 选中、顶栏支持切换 STEP 与一键刷新，两阶段唯一主操作重心收敛至底栏（生成后自动切换主按钮为「导出为 DWG」）；保留 10 大工艺分组顺序允许短组同行拼接并自动撑满图框；生成阶段输出纯净 1:1 `<STEP>-dwg` 与独立参考框 `<STEP>-dwg-frame` 同屏微调，导出阶段原生注入 `AC1015` 粗 `LWPOLYLINE` 图框、实心 `DONUT` 圆点、6 层配色与 TrueType 宋体 `TEXT`（高清打印可编辑、自动填 `<料号>-单体图` 与当天日期），并自动归档至 `<版本>\DWG` | [makedwg.md](specs/makedwg.md) |
| 单只处理 | **批量拉边** | `stretch_edge` | **`V1.7`** | 非模态读取当前工作层预选闭合线段框（支持顶栏一键刷新重拉新选区）；`QPainter` 十字方位可点击矩形画布 + 自动贴边容差感知带 + `SegmentedControl` 参考对象切换，免保存实时读取异形 `Profile` 或参考层最边缘，经 `isolated_layer_scope` 保留预选并还原现场，零 `feat_index` 重绘且幂等 | [stretch_edge.md](specs/stretch_edge.md) |
| 单只处理 | **线宽线距检查** | `line_check` | **`V1.16`** | 优先匹配单片 Step，按勾选层统计最小有效线宽和正常异网最小线距。结合 Genesis DFM 核对，单列同网间距及两类超限，支持逐处定位 | [line_check.md](specs/line_check.md) |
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
