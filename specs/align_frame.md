# 模板框对齐（`align_frame`）行为规格卡

## 1. 模块定位
- **tool_id**：`align_frame`
- **名称**：`模板框对齐`
- **侧栏分组**：`PNL处理`
- **定位**：针对拼板 `pnl` 中预设模板框，一键将其高度 `Y` 自动对齐至当前拼板外形（Profile）高度（支持拉高、缩矮、二次微调），并在对齐后联动自动填入当前板宽/板高/PCS 规格文字、对顶边 `-FK` 打标文字执行打散与转焊盘（`sel_break` + `sel_line2pad`）。

## 2. 业务边界（已拍板）
1. **仅调高度 `Y`**，不调整宽度 `X`。
2. **自动识别原模板高度**：以 `mk` 层左右贯穿竖框线的当前顶端坐标 `template_ymax` 为准，而非硬编码 `350 mm`，防止重复点击导致叠加移飞。
3. **受影响图层（高度移动）**：全部 `board` 类型图层 + `mk` 层；不涉及其他非 `board` 层。
4. **上半区移动与贯穿竖线重绘**：拼板内单板单元均为 SR 引用，不受当前 Step 平移影响；先平移模板中线以上物件，再对 `mk` 层左右贯穿竖线零索引窄框删除并按原线宽/极性重绘至 `prof_ymax`。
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
2. 一次矩阵查询获取全部图层，核查 `mk` 层是否存在、统计 `board` 层数量，并定位矩阵中实际存在的顶边打散目标层（`ct`/`cb`/`ym-1`/`ym-2`，且非 `drill` 类型）。
3. 查询 `DO_INFO -t step -e <job>/<step> -d PROF_LIMITS`（`units="mm"`），校验 `width > 0`、`height > 0`。
4. 查询 `mk` 层 `DO_INFO -d FEATURES -o feat_index`（`units="mm"`），识别从底边延伸的贯穿竖线，计算 `template_ymax`、`delta_y` 与 `already_aligned = abs(delta_y) < 0.01`。
5. 递归查询 `DO_INFO -t step -e <job>/<step> -d SR` 计算 `detected_pcs`（无 SR 返回 `0`，防循环引用）。
6. 扫描候选文字层：
   - 扫描全部 `board` 层中存在匹配 `r"(?i)\d+(?:\.\d+)?\*\d+(?:\.\d+)?\*\d+\s*PCS/PNL\b"` 文本图元的层，记录 `spec_text_layers` 与首条原文 `current_spec_sample`；
   - 扫描存在的非钻孔 `ct`/`cb`/`ym-1`/`ym-2` 中存在匹配 `-fk`（大小写不敏感）文本图元的层，记录 `break_text_layers`。
7. 若当前 `step.lower()` 不含 `"pnl"`，设置温和警示 `warning_message`。

### 3.2 正式执行（`run`）
1. 重新核查 `mk` 层、Profile、竖线及文字状态；计算实际待执行动作（`need_align = not already_aligned`、`need_spec = request.update_spec_text and bool(spec_layers)`、`need_break = request.break_top_text and bool(break_layers)`）；三者全为假则直接返回成功提示无需修改。
2. 打开目标 Step 并进入 `metric_units`（`mm`，结束自动还原原单位）：
   - **步骤 A（仅当 `need_align`）**：平移 `board` + `mk` 上半区 `dy`，并零索引窄框删旧竖线 + `add_line` 原线宽极性重绘 `mk` 层贯穿竖线至 `prof_ymax`。
   - **步骤 B（仅当 `need_spec`）**：遍历每个 `spec_text_layers`：
     - 重新读取该层 `FEATURES`（`units="mm"`），解析出全部匹配 `PCS/PNL` 的 `#T` 文本图元（兼容 `<angle> <Y|N>` 与单列 `orient 0..7` 两种格式）。
     - 切单层工作并设 `filter_set(feat_types="text")`，以文字起点 `(tx, ty) ± 0.3 mm`（`inside_area="yes", intersect_area="yes"`）精准选中并校验 `get_select_count == 1`。
     - 调用 `sel_change_txt,text=<新文本>,x_size=...,x_space=0,y_size=...,w_factor=...,polarity=...,angle=...,mirror=...,fontname=...` 保留原有样式与镜像。
   - **步骤 C（仅当 `need_break`）**：遍历每个 `break_text_layers`（**在步骤 A 移动之后**重新读取坐标）：
     - 重新读取该层 `FEATURES`（`units="mm"`），找出所有匹配 `-fk` 的 `#T` 文本图元。
     - 切单层工作、`filter_set(feat_types="text")`，以 `(tx, ty) ± 0.3 mm` 选中并校验 `get_select_count == 1` → 执行 `sel_break`。
     - 切 `filter_set(feat_types="line")`，在紧贴该顶边文字的条带框内（非镜像 `[tx - 2.0, max(tx + 120.0, prof_xmax + 5.0)]`，镜像 `[min(tx - 120.0, prof_xmin - 5.0), tx + 2.0]`，`Y = [ty - 2.0, ty + max(y_size, 4.5) + 3.0]`，`inside_area="yes", intersect_area="no"`）框选打散后的笔画线段，校验 `get_select_count > 0` 后执行 `sel_line2pad`。
   - **步骤 D（`finally` 现场清理）**：恢复 `sel_clear_feat`、`filter_reset`、`affected_layer,mode=all,affected=no` 及原始长度单位。
