# 模板框对齐（`align_frame`）行为规格卡

## 1. 模块定位
- **tool_id**：`align_frame`
- **名称**：`模板框对齐`
- **侧栏分组**：`PNL处理`
- **定位**：针对拼板 `pnl` 中预设模板框，一键将其高度 `Y` 自动对齐至当前拼板外形（Profile）高度（支持拉高、缩矮、二次微调），并在对齐后联动自动填入当前板宽/板高/PCS 规格文字、对顶边 `-FK` 打标文字执行打散与转焊盘（`sel_break` + `sel_line2pad`）。

## 2. 业务边界（已拍板）
1. **仅调高度 `Y`**，不调整宽度 `X`。
2. **五点定位**（2026-12-19 核对 `mb/pnl`、`mb+4/pnl` 保存的模板图元）。模板底边与当前 Profile 底边重合。在每层查找同符号的四角孔或标记，左下另有向右 13 mm 的第五点。左右内缩 2.5 mm，上下对称。底排中心距底边分别约为 2.5 和 3.5 mm，容差 0.02 mm。模板顶 Y 为上排 Y 加实测底边距。多个基准给出的边界或边距相互冲突时禁止移动。没有五点基准时兼容原 `mk` 近外侧贯穿竖框线。
3. **受影响图层**。移动涵盖当前 Step 全部矩阵图层，包括辅助层、资料层和钻孔层。只处理当前 Step 自有图元，不修改 SR 子单元。规格文字与打散的层范围仍按下文执行。
4. **移动与修框**。底部保持原位。默认从模板中线以上框选，如识别到标准中部孔组，必要时将框选下界降到组内最低孔心以下 2 mm，保证整组随顶边移动。无框时不新增线，孤立长线不作为五点模式下的框线。
   - `mb` 中部两标记相差 5 mm，最低中心距顶边约 152.71 mm。`mb+4` 左右中部各两列四排，排距 3 mm，最低中心距顶边约 124.99 mm。按模板相对坐标识别，调整后复核各层中部点位。若预留范围进入已识别的底部固定区（含笔画，分别为底部 94.5 和 62.5 mm），写入前停止。五点识别及复核要求板高至少 50 mm。
   - 仅对与五点边界吻合且四边完整、线型极性一致的矩形调整左右贯穿竖线。多重边或框高冲突时停止。移动前试选，移动后核对所有相关层的新顶边和旧竖线，按原端点方向、线宽、极性重绘到 Profile 顶边。
5. **自动填入板宽 / 板高 / PCS 规格文字（`1A`）**：
   - 自动扫描当前工单中所有含 `PCS/PNL` 规格文字的 `board` 图层（厂内标准为 `t`、`b`、`gto`、`gbo`、`gts`、`gbs`、`ly1`、`ly2`，按实际存在的层动态扫描）。
   - 将文本中 `<宽>*<高>*<PCS>PCS/PNL` 段替换为当前 `PROF_LIMITS` 宽度、高度与确认后的 PCS 数量（如 `250*645*10PCS/PNL $$yyyy -$$mm -$$dd  FW`），保留后续日期变量后缀、原字号、原字体、原线宽与各层自身正/反镜像属性（`mirror=no` / `mirror=yes`）。
   - 宽/高格式化规则：接近整数（误差 `< 0.005 mm`）输出整数，否则保留最多 2 位小数去尾零。
6. **自动打散顶边打标文字（`2A`）**：
   - 仅针对顶边 `-FK` 打标文字（原文如 `$$job $$layer -FK`），范围覆盖 `ct`、`cb`、`ym-1`、`ym-2` 中实际存在未打散文字的非钻孔层（排除 `f01` 及 `layer_type == "drill"` 钻孔层，底边文字保留不打散）。
   - **必须在模板框高度移动完毕后执行**，避免打散后平移漏选；逐层执行 `sel_break` + 紧贴文字条带选线段 + `sel_line2pad`。
7. **PCS 数量计算与已对齐兼容（`3A`）**：
   - 自动通过递归读取当前 Step 的 `DO_INFO -d SR`（`gSRstep` / `gSRnx` / `gSRny`）统计最底层叶节点实例总数，预填至弹窗 `PCS / PNL` 输入框并支持手动修改。
   - 弹窗提供两个默认勾选开关（`自动填入板宽 / 板高 / PCS`、`自动打散顶边文字并转焊盘`）；即使模板框高度已对齐（`delta_y == 0`），只要仍有待更新的规格文字或待打散的顶边文字，依然允许一键执行。

## 3. 核心算法流程（mm 坐标系）

### 3.1 前置检查（`load_context`）
1. 解析当前打开的 `job` / `step`；若未打开任何编辑器窗口则报错。
2. 读取矩阵全部图层，统计总层数与板层数，保留实际存在的非钻孔顶边打散目标层。
3. 读取 Step 的 `PROF_LIMITS`（mm），校验宽高均有效且为正。
4. 逐层读取 `FEATURES -o feat_index`（mm），按第 2 节建立移动和框线计划。差值 `delta_y = prof_ymax - template_ymax`，绝对值小于 0.01 mm 时跳过移动。
5. 递归查询 `DO_INFO -t step -e <job>/<step> -d SR` 计算 `detected_pcs`（无 SR 返回 `0`，防循环引用）。
6. 扫描候选文字层：
   - 扫描全部 `board` 层中存在匹配 `r"(?i)\d+(?:\.\d+)?\*\d+(?:\.\d+)?\*\d+\s*PCS/PNL\b"` 文本图元的层，记录 `spec_text_layers` 与首条原文 `current_spec_sample`；
   - 扫描存在的非钻孔 `ct`/`cb`/`ym-1`/`ym-2` 中存在匹配 `-fk`（大小写不敏感）文本图元的层，记录 `break_text_layers`。
7. 若所选 Step 不符合配置的拼板角色则显示警示。

### 3.2 正式执行（`run`）
1. 重新核查矩阵、Profile、定位基准、框线及文字状态；计算实际待执行动作（`need_align = not already_aligned`、`need_spec = request.update_spec_text and bool(spec_layers)`、`need_break = request.break_top_text and bool(break_layers)`）；三者全为假则直接返回成功提示无需修改。
2. 打开目标 Step 并进入 `metric_units`（`mm`，结束自动还原原单位）：
   - **步骤 A（仅当 `need_align`）**。合并各层 `LIMITS` 确定移动选区范围，按第 2 节设置下界。先逐层试选待重绘的原竖线，再激活全部矩阵层，使用 `inside_area=yes`、`intersect_area=no` 框选。选中数为正才执行一次 `sel_move`。复核定位点、中部组和各层框线后，逐层隔离，重新核对选中线才可删除并重绘。
     - 试选和删除前均仅筛选线段，窄框向外扩 `max(0.1, 线宽 / 2 + 0.01)` mm。同时要求选中数为 1、`FEATURES -o select` 唯一记录的两端坐标、方向、符号和极性与原线相符。不依赖移动前的索引，不按区域批删。
     - 写入后发生异常时报告已移动距离和已修复数量，提示核对现场，不自动重复移动。
   - **步骤 B（仅当 `need_spec`）**：遍历每个 `spec_text_layers`：
     - 重新读取该层 `FEATURES`（`units="mm"`），解析出全部匹配 `PCS/PNL` 的 `#T` 文本图元（兼容 `<angle> <Y|N>` 与单列 `orient 0..7` 两种格式）。
     - 切单层工作并设 `filter_set(feat_types="text")`，以文字起点 `(tx, ty) ± 0.3 mm`（`inside_area="yes", intersect_area="yes"`）精准选中并校验 `get_select_count == 1`。
     - 调用 `sel_change_txt,text=<新文本>,x_size=...,x_space=0,y_size=...,w_factor=...,polarity=...,angle=...,mirror=...,fontname=...` 保留原有样式与镜像。
   - **步骤 C（仅当 `need_break`）**：遍历每个 `break_text_layers`（**在步骤 A 移动之后**重新读取坐标）：
     - 重新读取该层 `FEATURES`（`units="mm"`），找出所有匹配 `-fk` 的 `#T` 文本图元。
     - 切单层工作、`filter_set(feat_types="text")`，以 `(tx, ty) ± 0.3 mm` 选中并校验 `get_select_count == 1` → 执行 `sel_break`。
     - 切 `filter_set(feat_types="line")`，在紧贴该顶边文字的条带框内（非镜像 `[tx - 2.0, max(tx + 120.0, prof_xmax + 5.0)]`，镜像 `[min(tx - 120.0, prof_xmin - 5.0), tx + 2.0]`，`Y = [ty - 2.0, ty + max(y_size, 4.5) + 3.0]`，`inside_area="yes", intersect_area="no"`）框选打散后的笔画线段，校验 `get_select_count > 0` 后执行 `sel_line2pad`。
   - **步骤 D（`finally` 现场清理）**。清除临时选区和筛选器，还原之前的工作层、影响层、显示层及长度单位。
