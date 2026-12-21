# 字符编辑（`char_edit` · V1.0）

- **模块实现**：[char_edit.py](../src/xytd_cam/modules/char_edit.py)（前端窗体见 [char_edit_window.py](../src/xytd_cam/ui/char_edit_window.py)）
- **所属分组**：单只处理
- **版本**：`V1.0`

---

## 1. 目标与前置条件

将 Genesis 当前活动工作层中框选的一组文字打散并重建为指定 D 码的圆点阵列字符，按目标字符高度逐字等比缩放，再沿指定方向（`X` 横向 / `Y` 纵向）与间距逐字精准重排写回原工作层。

- **前置条件**：
  - 当前 Genesis 编辑器已打开与窗体一致的 `(JOB, STEP)`，且已设定活动工作层；
  - 用户已在活动工作层框选目标文字（`get_select_count > 0`），或点击「框选」进入右上角悬浮连续框选栏后在 Genesis 中框选并点击「执行修正」。

---

## 2. 参数与交互口径

| 参数 | 字段 | 默认值 | 校验规则 |
| --- | --- | --- | --- |
| 字符高度 | `height` | `0.8` mm | 有限正数（`> 0`） |
| 字符 D 码 | `dot_diameter` | `0.12` mm | 有限正数（`> 0` 且 `≤ height`），换算圆点符号 `r{round(d*1000)}`（如 `0.12 -> r120`） |
| 字符间距 | `spacing` | `0.1` mm | 有限非负数（`≥ 0`） |
| 字符方向 | `direction` | `"X"` | 仅允许 `"X"`（横向）或 `"Y"`（纵向），前端使用 `SegmentedControl` |

- **紧凑主窗体 + 右上角置顶悬浮连续框选栏（`_SelectionBar`）**：
  - 点击「框选」主窗体让位隐藏，悬浮栏固定在主屏幕可用区域右上角（顶/右留 `16px`），展示参数摘要、当前工作层徽章与「已修正 N 组」计数；
  - 点击「执行修正」期间禁用按钮防连点，执行后不唤回主窗体、自动同步后端返回的最新 `work_layer` 并递增计数，支持连续多组处理；失败时仅在悬浮栏状态条提示，不弹 `QMessageBox` 阻断；
  - 点击「完成退出」唤回主窗体并汇总已修正组数，不额外下发执行请求；
  - 完整支持浅/深双主题实时切换，零 `QMessageBox` 业务弹窗，顶栏提供 Step 切换与一键刷新。

---

## 3. 安全护栏与工艺流程

1. **实时上下文与动态工作层校验（防串层）**：
   - `run()` 通过 `client.get_active_context(live=True)` 校验活动工单/Step 与请求一致；
   - 实时调用 `get_work_layer` 读取当前活动工作层并核对矩阵存在性，绝不盲信打开窗体时的旧 `request.work_layer`；将实际处理的 `work_layer` 回传 `CharEditResult.work_layer`。
2. **保留用户框选与唯一临时层隔离**：
   - 使用 `origin_common.temporary_name` 分配 3 个唯一随机临时层（`xytd_cesrc_*`、`xytd_cestg_*`、`xytd_ceorg_*`，无固定前缀、无多余死层）；
   - 首次 `sel_copy_other`（选区 → `src`）之前严禁 `clear_layers` / `affected_layer` / `sel_clear_feat`，完整保留用户框选；
   - `orig` 仅保存未打散原文字备份；`src` 在 `isolated_layer_scope` 内执行 `sel_break` + `sel_change_sym(symbol=rNNN)` 后唯一一次拷入 `stage`，杜绝原字与圆点字双重叠加。
3. **精准 FEATURES 解析与 X/Y 连通聚类**：
   - 剥离行首可选图元序号（如 `#12 #L` / `#12 L`），按类型完整抽取 `#L` 起终点、`#A` 起终点与弧段极值、`#P/#T/#B` 位置点及 `#S/#OB/#OS/#OC` 轮廓顶点；
   - 基于几何连通组件（Union-Find，线段/弧段连通容差与圆点接触容差分离）及主轴投影重叠合并分体笔画，支持 `0.8 mm` 高、`0.1~0.3 mm` 密排丝印及 `Y` 方向竖排文字。
4. **逐字符清选缩放与防碰撞重排**：
   - 在 `with client.isolated_layer_scope(stage, ...)` 词法块内，缩放每个字符前先 `sel_clear_feat`，按动态防侵邻框选矩形 `filter_area_*` 选中并校验 `get_select_count > 0`，仅对单字符以包围盒中心执行 `sel_transform(oper="scale")`；
   - 缩放完成后按缩放后的新包围盒位置，从索引 `1` 起计算单次目标位移 `delta = target_edge - current_edge`（`X` 对齐前一字符右缘 + `spacing`，`Y` 对齐前一字符上缘 + `spacing`），按防碰撞拓扑序（负位移升序、正位移降序）逐字符先 `sel_clear_feat` 再精确框选并校验 `get_select_count > 0`，单次 `sel_move`。
5. **精准替换原字与零静默收尾**：
   - 在 `with client.isolated_layer_scope(work, ...)` 词法块内以 `sel_ref_feat(layers=orig, mode="cover")` 精准匹配原文字，核验 `get_select_count > 0` 后再 `sel_delete` 并将 `stage` 写回 `work`；
   - `finally` 清理全部已建临时层，配合 `preserve_editor_state` 与 `metric_units` 恢复现场；任何收尾清理异常均返回 `ok=False` 并附 `cleanup_notes`，严禁静默亮绿灯。

---

## 4. 契约与登记

- `CharEditContext(job, step, layers, steps, work_layer, selected_count)`
- `CharEditRequest(job, step, work_layer, height, dot_diameter, spacing, direction, selected_count)`
- `CharEditResult(ok, work_layer, processed_chars, symbol, message, cleanup_notes)`
- `TOOL_SPECS["char_edit"] = ToolSpec("xytd_cam.modules.char_edit", "CharEditService", ("load_context", "run"))`

---

## 5. 验证范围

- **自动化仿真与无头 UI 单测（已通过）**：见 [test_char_edit.py](../tests/test_char_edit.py)、[test_ui_smoke.py](../tests/test_ui_smoke.py)、[test_rpc_codec.py](../tests/test_rpc_codec.py)、[test_runner.py](../tests/test_runner.py)，覆盖行号剥离与线段/弧段坐标解析、0.2mm 密排 X/Y 连通聚类、无原字叠加、逐字符先清选区再缩放、逐字符精准重排、动态工作层防串层、`mode="cover"` 删原字校验、收尾清理失败返回 `ok=False`、以及悬浮连续框选栏与双主题切换。
- **真实 Genesis E105 实机验收（待实机验证）**：尚未在真实 Genesis E105 料号上验收，上线前需按 [实机清单](release_checklist.md) 在样本副本核对 `sel_break`、`sel_ref_feat(mode="cover")` 与圆点重建效果。
