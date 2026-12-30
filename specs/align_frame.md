# 对齐模板框（`align_frame`）行为规格卡

## 1. 模块定位
- **tool_id**：`align_frame`
- **名称**：`对齐模板框`
- **侧栏分组**：`PNL 处理`
- **实现模块**：[align_frame.py](../src/xytd_cam/modules/align_frame.py)（规划、几何与现场守卫见 [align_frame_plan.py](../src/xytd_cam/modules/align_frame_geometry.py)、[_align_frame_geometry.py](../src/xytd_cam/modules/align_frame_geometry.py)、[align_frame_guard.py](../src/xytd_cam/modules/align_frame.py)，窗体见 [align_frame_window.py](../src/xytd_cam/ui/tools/align_frame_window.py)）
- **定位**：针对拼板 `pnl` 中预设模板框，一键将其宽度 `X` 与高度 `Y` 自动对齐至当前拼板外形（Profile）尺寸（支持拉宽、缩窄、拉高、缩矮与二次微调），并在对齐后联动自动填入当前板宽/板高/PCS 规格文字、对顶边 `-FK` 打标文字执行打散与转焊盘（`sel_break` + `sel_line2pad`）。

## 2. 业务边界（已拍板）
1. **支持宽 `X` 与高 `Y` 联动对齐**（2026-12-22 核对 `mb/pnl`、`mb+4/pnl` 全层图元分布）：
   - 仅五点定位模板支持宽度 `X` 自动对齐，要求模板左边与 `profile.xmin` 重合（误差 `<= 0.01 mm`），固定左侧与左下第五点，平移右侧结构使右边界对齐 `profile.xmax`；若仅高度变化则跳过 `X` 步骤，仅宽度变化则跳过 `Y` 步骤。
   - 无五点定位而回退旧 `mk` 竖框线时，仍仅支持调整高度 `Y`；若检测到宽幅不一致则拒绝写入并提示核对定位孔。
2. **五点定位**（2026-12-19 核对 `mb/pnl`、`mb+4/pnl` 保存的模板图元）。模板底边与当前 Profile 底边重合。在每层查找同符号的四角孔或标记，左下另有向右 13 mm 的第五点。左右内缩 2.5 mm，上下对称。底排中心距底边分别约为 2.5 和 3.5 mm，容差 0.02 mm。模板顶 Y 为上排 Y 加实测底边距，模板宽由左右定位孔各外扩 2.5 mm 确定。多个基准给出的边界或边距相互冲突时禁止移动。没有五点基准时兼容原 `mk` 近外侧贯穿竖框线。
3. **受影响图层**。移动涵盖当前 Step 全部矩阵图层，包括辅助层、资料层和钻孔层。只处理当前 Step 自有图元，不修改 SR 子单元。规格文字与打散的层范围仍按下文执行。
4. **移动与修框（先 `X` 后 `Y`）**。
   - **宽度 `X` 调整**：切分线取 `cut_x = max((xmin + xmax) / 2, xmax - 53.0)`（250 宽时为 `197 mm`，处于底边/顶边文字区 `< 195 mm` 与右侧靶标/辅助孔 `>= 200 mm` 之间的纯空白带）。框选 Y 下界收在 `profile.ymin - 15 mm`，严格避开 `mb`/`mb+4` 在 `Y = -40 ~ -80 mm` 的板外备件区。目标板宽须不小于 100 mm，且缩窄后 `cut_x + min(0, delta_x) > xmin + 65 mm`；模板本体范围内若存在跨越 `cut_x` 的非框线线段或完全落入右侧移动区的文字，写入前停止。平移后复核五点定位、右侧中部孔组、新右竖线及原横框线，再逐层隔离删旧重绘顶/底贯通横框线至 `profile.xmax`（保留原端点方向、线宽、极性）。
   - **高度 `Y` 调整**：底部保持原位。若已执行 `X` 移动，先将待核验/重绘的右竖框线与右侧中部孔组同步偏移 `delta_x`。默认从模板中线以上框选，如识别到标准中部孔组，必要时将框选下界降到组内最低孔心以下 2 mm，保证整组随顶边移动。无框时不新增线，孤立长线不作为五点模式下的框线。
   - `mb` 中部两标记相差 5 mm，最低中心距顶边约 152.71 mm。`mb+4` 左右中部各两列四排，排距 3 mm，最低中心距顶边约 124.99 mm。按模板相对坐标识别，调整后复核各层中部点位。若预留范围进入已识别的底部固定区（含笔画，分别为底部 94.5 和 62.5 mm），写入前停止。五点识别及复核要求板高至少 50 mm。
   - 仅对与五点边界吻合且四边完整、线型极性一致的矩形调整贯穿横/竖框线。多重边、未闭合或框高冲突时停止。移动前试选，移动后核对所有相关层的新边界和旧框线，按原端点方向、线宽、极性重绘到目标 Profile 边界。
5. **自动填入板宽 / 板高 / PCS 规格文字（`1A`）**：
   - 自动扫描当前 Step 全部矩阵图层（不限 `board` / `misc` 属性，经 `FEAT_HIST` 快速跳过无文字层）中含 `PCS/PNL` 规格文字的图层（厂内常见为 `t`、`b`、`gto`、`gbo`、`gts`、`gbs`、`ly1`、`ly2` 及未设为 `board` 的工艺/模板层，按实际存在且命中规则的层动态扫描）。
   - 将文本中 `<宽>*<高>*<PCS>PCS/PNL` 段替换为当前 `PROF_LIMITS` 宽度、高度与确认后的 PCS 数量（如 `250*645*10PCS/PNL $$yyyy -$$mm -$$dd  FW`），保留后续日期变量后缀、原字号、原字体、原线宽与各层自身正/反镜像属性（`mirror=no` / `mirror=yes`）。
   - 宽/高格式化规则：接近整数（误差 `< 0.005 mm`）输出整数，否则保留最多 2 位小数去尾零。
6. **自动打散顶边打标文字（`2A`）**：
   - 仅针对顶边 `-FK` 打标文字（原文如 `$$job $$layer -FK`），范围覆盖 `ct`、`cb`、`ym-1`、`ym-2` 中实际存在未打散文字的非钻孔层（排除 `f01` 及 `layer_type == "drill"` 钻孔层，底边文字保留不打散）。
   - **必须在模板框高度移动完毕后执行**，避免打散后平移漏选；逐层执行 `sel_break` + 紧贴文字条带选线段 + `sel_line2pad`。
7. **PCS 数量计算与已对齐兼容（`3A`）**：
   - 自动通过递归读取当前 Step 的 `DO_INFO -d SR`（`gSRstep` / `gSRnx` / `gSRny`）统计最底层叶节点实例总数，预填至弹窗 `PCS / PNL` 输入框并支持手动修改。
   - 弹窗提供两个默认勾选开关（`自动填入板宽 / 板高 / PCS`、`自动打散顶边文字并转焊盘`）；即使模板框宽高已对齐（`already_aligned`，即 `abs(delta_x) < 0.01 and abs(delta_y) < 0.01`），只要仍有待更新的规格文字或待打散的顶边文字，依然允许一键执行。

## 3. 核心算法流程（mm 坐标系）

### 3.1 前置检查（`load_context`）
1. 首次打开和刷新时按[当前页绑定规则](../docs/context/MAP.md#调用链)读取 Genesis 当前料号与 Step。手选同一料号的其他 Step 时重新检测所选页。读取失败、结果不可用或返回的 Step 不符时，不能用旧检测结果提交对齐或文字修改。2026-12-28 [离屏窗口测试](../tests/smoke_cam_tools.py)覆盖切页失败、刷新恢复及手选提交。
2. 读取矩阵全部图层，统计总层数与板层数，保留实际存在的非钻孔顶边打散目标层。
3. 读取 Step 的 `PROF_LIMITS`（mm），校验宽高均有效且为正。
4. 逐层读取 `FEATURES -o feat_index`（mm），按第 2 节建立宽度与高度移动和框线计划。差值 `delta_x = prof_xmax - template_xmax`、`delta_y = prof_ymax - template_ymax`，两轴绝对值均小于 0.01 mm 时记为已对齐（跳过移动）。
5. 递归查询 `DO_INFO -t step -e <job>/<step> -d SR` 计算 `detected_pcs`（无 SR 返回 `0`，防循环引用）。
6. 扫描候选文字层：
   - 扫描全部矩阵图层（不限 `board` / `misc` 属性，先查 `FEAT_HIST` 跳过无文字层）中存在匹配 `r"(?i)\d+(?:\.\d+)?\*\d+(?:\.\d+)?\*\d+\s*PCS/PNL\b"` 文本图元的层，记录 `spec_text_layers` 与首条原文 `current_spec_sample`；
   - 扫描非钻孔 `ct`/`cb`/`ym-1`/`ym-2` 中匹配 `-fk`（大小写不敏感）且起点严格高于原模板中线的文字，记录 `break_text_layers`。中部孔组下调移动选区不改变文字的上下半区判定。
7. 若所选 Step 不符合配置的拼板角色则显示警示。

### 3.2 正式执行（`run`）
1. 重新核查矩阵、Profile、定位基准、框线及文字状态；计算实际待执行动作（`need_align = not already_aligned`、`need_spec = request.update_spec_text and bool(spec_layers)`、`need_break = request.break_top_text and bool(break_layers)`）；三者全为假则直接返回成功提示无需修改。
2. 打开目标 Step 后通过 [metric_units](../src/xytd_cam/core/genesis_client.py) 读取原单位。若需切换则回读确认毫米，未确认时禁止平移、重绘和修改文字。退出时复核原单位，恢复失败时须核对已完成的操作。2026-12-21 [模板模拟回归](../tests/test_align_frame_templates.py)覆盖切换返回成功但仍为英寸的情况。
   - **步骤 A（仅当 `abs(delta_x) >= 0.01` 或 `abs(delta_y) >= 0.01`，先 `X` 后 `Y`）**。合并各层 `LIMITS` 确定选区边界，按第 2 节执行：
     - `X` 阶段：逐层试选顶/底横框线 → 激活全部矩阵层，以 `intersect_area=no` 核对移动区无完整落入的文字 → 框选 `[cut_x, xmax + 500]` × `[profile.ymin - 15, ymax + 500]`（`inside_area=yes, intersect_area=no`）执行 `sel_move(dx=delta_x, dy=0)` → 复核五点、中部孔组、新右竖线与原横框线 → 逐层隔离复核后删旧重绘顶/底横框线至 `profile.xmax`。
     - `Y` 阶段：若已移动 `X` 则同步更新右竖线与右侧中部孔组 X 坐标 → 逐层试选左右竖框线 → 激活全部矩阵层框选上半区执行 `sel_move(dx=0, dy=delta_y)` → 复核定位点、中部组、新顶横线与旧竖线 → 逐层隔离复核后删旧重绘左右竖框线至 `profile.ymax`。
     - 试选和删除前均仅筛选线段，窄框向外扩 `max(0.1, 线宽 / 2 + 0.01)` mm。同时要求选中数为 1、`FEATURES -o select` 唯一记录的两端坐标、方向、符号和极性与原线相符。不依赖移动前的索引，不按区域批删。
     - 写入后发生异常时报告已移动距离（`dx`/`dy`）和已修复横/竖框线数量，提示核对现场，不自动重复移动。
   - **步骤 B（仅当 `need_spec`）**：遍历每个 `spec_text_layers`：
     - 重新读取该层 `FEATURES`（`units="mm"`），解析出全部匹配 `PCS/PNL` 的 `#T` 文本图元（兼容 `<angle> <Y|N>` 与单列 `orient 0..7` 两种格式）。
     - 切单层工作并设 `filter_set(feat_types="text")`，以文字起点 `(tx, ty) ± 0.3 mm`（`inside_area="yes", intersect_area="yes"`）精准选中并校验 `get_select_count == 1`。
     - 调用 `sel_change_txt,text=<新文本>,x_size=...,x_space=0,y_size=...,w_factor=...,polarity=...,angle=...,mirror=...,fontname=...` 保留原有样式与镜像。
   - **步骤 C（仅当 `need_break`）**：遍历每个 `break_text_layers`（**在步骤 A 移动之后**重新读取坐标）：
     - 移动后重新读取该层 `FEATURES`（`units="mm"`），若原本已对齐则使用执行前读到的文字。只处理起点在当前 Profile 中线以上、原文相同且起点与原上半区文字按移动量推算的位置各轴相差不超过 0.01 mm 的图元。底边同文保留。2026-12-21 [模拟测试](../tests/test_align_frame.py)已覆盖上下同文及只有底边文字的情况，真实模板仍需验收。
     - 切单层工作后，先以 `filter_set(feat_types="line")` 框选下述文字条带做线段占用预检：若 `get_select_count != 0` 则中止打散以防后续 `sel_line2pad` 误转已有线段；确认无占用后切 `filter_set(feat_types="text")`，以 `(tx, ty) ± 0.3 mm` 选中并校验 `get_select_count == 1` → 执行 `sel_break`。
     - 切 `filter_set(feat_types="line")`，在紧贴该顶边文字的条带框内（非镜像 `[tx - 2.0, max(tx + 120.0, prof_xmax + 5.0)]`，镜像 `[min(tx - 120.0, prof_xmin - 5.0), tx + 2.0]`，`Y = [ty - 2.0, ty + max(y_size, 4.5) + 3.0]`，`inside_area="yes", intersect_area="no"`）框选打散后的笔画线段，校验 `get_select_count > 0` 后执行 `sel_line2pad`。
     - **源头安全统一 `r400`**：打散前先记录该条带原有焊盘数 `existing_pads` 及原 `.canned_text` 焊盘数 `existing_canned`。`sel_line2pad` 完成后：若 `existing_pads == 0`，选条带内焊盘校验新增 `> 0` 后执行 `sel_change_sym(symbol="r400", reset_angle="no")`；若 `existing_pads > 0`，仅当 `existing_canned == 0` 且按 `.canned_text` 属性选中的焊盘数严格等于本次新增数 `added` 时才改符号，否则记录日志跳过源头改符号（由 `output_drl` 临时层规范化兜底，绝不误改既有正式孔）。
   - **步骤 D（`finally` 现场清理）**。原页确认后清除临时选区和筛选器，还原之前的工作层、影响层、显示层及长度单位。[现场核验](../src/xytd_cam/modules/align_frame.py)在写入前比对活动工单、Step、工作层、影响层和毫米单位。页面变化时停止写入和跨页恢复，若已删旧线或移动模板则核对实际进度后再处理。
