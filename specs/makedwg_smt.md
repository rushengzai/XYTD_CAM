# 行为规格卡：生成贴片图（MakeDwgSmt）

2026-12-30 核对[单体图与贴片图服务](../src/xytd_cam/modules/makedwg/service.py)和[贴片图主窗口](../src/xytd_cam/ui/tools/makedwg_smt_window.py)。当前版本见[工具清单](../README.md#工具清单)。

本工具与[生成单体图](makedwg.md)共用 `MakeDwgService`、[绘图与外形](../src/xytd_cam/modules/makedwg/drawing.py)、[分组与受保护层](../src/xytd_cam/modules/makedwg/rules.py)、[排版模块](../src/xytd_cam/modules/makedwg/layout.py)、[预览窗口](../src/xytd_cam/ui/tools/makedwg_preview.py)、[图层发布与回滚](../src/xytd_cam/modules/makedwg/publish.py)及[图框与 DXF 校验](../src/xytd_cam/modules/makedwg/layout.py)（含 [frame_geometry.py](../src/xytd_cam/modules/makedwg/frame_geometry.py)、[frame_geometry.py](../src/xytd_cam/modules/makedwg/frame_geometry.py)、[frame_inspection.py](../src/xytd_cam/modules/makedwg/frame_inspection.py)），通过 `frame_variant="smt"` 隔离画布、排版合并规则、原生图框与分拣交付。

2026-12-28 核对[当前页绑定规则](../docs/context/MAP.md#调用链)与[离线用例](../tests/test_rpc_active_editor.py)。贴片图沿用[单体图加载检查](makedwg.md#1-启动前置检查与画布分组排序规则)。常规加载须先确认编辑页才能清理符号，恢复进度时跳过清理。可手选同一料号的其他 Step。刷新失败或会话变化后，须重新加载再预览、生成或导出。

## 1. 固定源层与两组合并排版

1. **固定四层**：仅展示与处理 `GW-GTP`、`GW-GTO`、`GW-GBP`、`GW-GBO`（大小写不敏感）。缺失部分层时自动跳过，四层全部缺失时在界面内联横幅提示并在服务端明确拦截报错；传入非固定源层时直接拒绝。
2. **两组同位置叠放与按工艺分层**：
   - 顶层单元：`GW-GTP + GW-GTO` 作为同一排版单元共享一份外形框（优先实时 `PROFILE`，长度明确为零时回退 `gko` 并改线宽为 `r10`），丝印与锡膏内容叠放在同一坐标位置。
   - 底层单元：`GW-GBP + GW-GBO` 作为同一排版单元共享一份外形框；组内任一层满足底层判定（`side="bottom"` 或层名为 `GW-GBP`/`GW-GBO`）则整组先镜像（默认左右翻转 `mirror`，可选上下翻转 `y_mirror`），再顺时针旋转。预览轮廓和板外偏移遵循相同顺序。
   - **按工艺分两层与负片消除**：同一单元内 `GW-GTO`/`GW-GBO` 进入丝印层，`GW-GTP`/`GW-GBP` 进入锡膏层；每个工艺层使用独立临时层与独立草稿层，叠加外形前对非空工艺临时层执行负片消除，共享相同的镜像、旋转、外形与排版位移，因此顶层与底层成对内容严格叠放于同一坐标同时保持独立图层属性。
3. **只读预览**：打开「排版与预览」时按两组合并单元与左半图框净空区计算等比预览，贴片图保留「裁剪外形以外图元」开关，默认开启时按外形估算，关闭时取组内所有成员层与外形的并集估算边界，不打开编辑器也不写入任何临时层。回车刷新与[参数记忆](makedwg.md#排版与预览)沿用共同规则，贴片图单独保存行列间距和列数。

## Excel BOM 导入与框选

1. 可直接生成无 BOM 贴片图，也可在「导入 Excel BOM」中选择工作簿。[读取器](../src/xytd_cam/modules/makedwg/smt_bom.py)支持常见 XLSX、XLSM 及 [Excel 97–2003 XLS](../src/xytd_cam/modules/makedwg/smt_bom.py)。只读本地值和合并区域，不运行宏、公式或外链。公式取保存的缓存，错误值或无缓存的公式会阻止导入选区。数值按原值显示，日期、补零等显示格式不复刻，料号请核对前导零。文件限 16 MB，解压限 32 MB，每张可见表预览上限为 5000 行、256 列和 15 万格。
2. [导入窗口](../src/xytd_cam/ui/tools/smt_bom_dialog.py)优先选中能识别物料表头的工作表，跳过空表与隐藏表。按位号、名称、数量、封装、料号等字段定位，遇到空行、备注或发行记录等结束。可切换工作表，拖动框选含表头的矩形，或点「自动识别」恢复。核对隐藏行列、空位号、替代料和选区外的内容。选区不能切开合并区域。表尾识别出的工艺备注默认附在表下，可关闭。原有替代料行和数量原样保留，不相加。
3. 确认后锁定本任务的标准图框。Excel 有变动时重新导入。已生成后换表或移除需重新生成。只在当前料号和 Step 的工作台会话内保留选区快照，成功交付、重新开始或退出后清除。前端提供三段模式切换「无 BOM / 导入 Excel / 上方留白」；要在 CAD 手工贴表，改选「上方留白」并在下拉框选择「预留 30%」至「预留 70%」（步长 10%，默认 40%）的净空高度。
4. [表格排版](../src/xytd_cam/modules/makedwg/smt_bom.py)按列宽、合并区域和换行紧凑计算行高（单行约 `1.45×` 字高 + 内边距），单页硬上限为最多 `64` 行、`32` 列且总字符数 `<= 30000`。支持「上表下宽图（`top`）」与「左全高图 + 右表（`right`）」两种单页格局：上方格局优先压在净空高 `40%` 内（弹性上限 `340`），右侧格局按列宽自适应占右侧 `300～500` 模板宽（`27%～45%` 净空宽）并为下方工艺说明硬留高度带；字号均优先舒适可读档（`9.5 → 7.0`），放不下再降紧凑档（`6.5 → 5.0`）。导入框选时只要两种格局之一可清晰排下即放行，均超限时提示缩小选区或分表，不自动分页。
5. 带框时采用图形优先单页重排：右侧 5 行工艺说明窄栏化至约 `27%` 净空宽（字高 `15` 模板单位），无 BOM、上方留白及 `top` 格局下产品区横向宽度由 `50%` 扩展至约 `72%`；`right` 格局下产品区享左侧 `100%` 净空全高，工艺说明在右侧 BOM 下方垂直居中。导入 Excel BOM 默认 `bom_placement="auto"`，分别试排 `top` 与 `right` 并以纸面图形更大（`frame_scale` 更小，差距 `<2%` 时选 BOM 字号更大）自动择优；预览窗口提供 `BOM 位置`（`自动 / 上方 / 右侧`）三段切换并持久化偏好，生成时锁定实际格局透传给导出，避免微调边界后导出格局突变。模型空间产品保持 1:1；自动列间距取单元平均宽度的 6%，行间距取平均高度的 16%，手动间距和列数优先。无框沿用原排版。
6. 预览展示表格和文字，Genesis 参考框只含线条，导出时按微调后的产品边界和锁定格局重新套框，在 `XYTD_BOM_LINE` 与 `XYTD_BOM_TEXT` 层写入可编辑的表格线与文字。

2026-12-30 在断网隔离虚拟机 `XYTD-AUTO-W10` 的真实 Genesis E105 中完成四组端到端实测（`2s43791a0.tgz` 无 BOM / 18 行 BOM 自动择优与强制上方对比、`4p43483a0-s.tgz` 32 行长位号大 BOM 自动择优）：双层 T 型板自动命中 `right` 格局（缩放 `0.0942` 与无 BOM 持平，较强制上方 `0.1419` 打印面积增大约 `2.27×`），四层扁长板自动命中 `top` 格局，四份原生 AC1015 DXF 均通过结构及 `smt-silk` / `smt-paste` / `XYTD_BOM_LINE` / `XYTD_BOM_TEXT` / `XYTD_FRAME_NOTE` 图层核验，导出后画布与临时层自动清零；离线单测与预览窗口离屏渲染覆盖全状态。实际客户工单与车间纸面打印效果待现场复核。

## 2. 独立画布与发布保护

1. **独立输出画布**：固定生成丝印层 `<STEP>-smt-silk`（含 `GTO`/`GBO` 内容）与锡膏层 `<STEP>-smt-paste`（含 `GTP`/`GBP` 内容），以及可选参考框 `<STEP>-smt-frame`，与同 Step 的单体图 `<STEP>-dwg` / `<STEP>-dwg-frame` 完全隔离，互不覆盖。
2. **复用发布安全加固**：完整沿用 `DrawingPublisher` 的临时层制作、活动编辑器核对、既有图层独立备份、`FEATURES` 与 `FEAT_HIST` 逐元回读校验、异常逆序回滚及[交付后自动删层规则](makedwg.md#3-生成后导出单体图-dxfv15-新增)。只处理本任务新建的 `<STEP>-smt-silk`、`<STEP>-smt-paste` 与 `<STEP>-smt-frame`；删除输出层前先全量预检两层均无跨 Step 占用以防半删，逐层比对导出摘要精准报告变更层，保留手动修改的参考框。

## 3. 原生 AC1015 贴片图框与导出分拣

1. **A4 横向图框**　2026-12-21 核对 `variant="smt"` 的预览、参考框和 DXF，沿用[单体图的纸面比例、填充率和打印方式](makedwg.md#排版与预览)，保留贴片图原有分区。预览表格文字和导出表格线按对应轴换算。右半与左下角在导出 DXF 时写入原生 AC1015 可编辑 `TEXT`（`XYTD_CN` / `simsun.ttc` 与 `encode_dxf_unicode`，落于 `XYTD_FRAME_NOTE` 层），标题栏产品号为 `<JOB>-贴片图`、零件名称为「贴片图」，完整维护表项计数与 `$HANDSEED` 并通过 `inspect_makedwg_dxf` 结构校验。
2. **导出命名与分拣**：导出 DXF 统一命名为 `<JOB>-贴片图.dxf`（料号大写）。导出时对丝印层与锡膏层同时调用 `output_layer_set`（按矩阵实际大小写层名还原）并以 `output_files="single"` 输出单文件，交付前校验 DXF 的 `LAYER` 表与 `ENTITIES` 实体均包含这两个独立图层，缺失任一层属性或实体即失败且不替换既有文件。开启自动分拣时经 `sort_exported_files(..., kind="smt")` 交付至 `<版本目录>/SMT/<JOB>-贴片图.dxf`；关闭自动分拣时交付至所选目录。两种模式均沿用独立英文中转目录与原子替换/失败恢复保护。
3. **前端交互约束**：继承 `MakeDwgWindow` 双主题与异步忙碌态保护，全程零 `QMessageBox` 业务弹窗（未选输出目录与缺层告警统一以 `StatusBanner` 与状态栏反馈）。
