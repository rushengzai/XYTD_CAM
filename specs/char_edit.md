# 字符编辑（`char_edit` · V1.1，旧称「转圆点字」）

- **模块实现**：[char_edit.py](../src/xytd_cam/modules/char_edit.py)（前端窗体见 [char_edit_window.py](../src/xytd_cam/ui/char_edit_window.py)）
- **所属分组**：单片处理
- **版本**：`V1.1`

---

## 1. 目标与前置条件

将 Genesis 当前活动工作层中框选的一组文字打散并重建为指定 D 码的圆点阵列字符，按目标字高等比缩放，沿指定方向（`X` 横向 / `Y` 纵向）排版并核对笔画后写回原工作层。

- **前置条件**：
  - 当前 Genesis 编辑器已打开与窗体一致的 `(JOB, STEP)`，且已设定活动工作层；
  - 用户已在活动工作层框选目标文字（`get_select_count > 0`），或点击「连续框选」进入右上角悬浮栏后在 Genesis 中框选并点击「执行修正」。

---

## 2. 参数与交互口径

| 参数 | 字段 | 默认值 | 校验规则 |
| --- | --- | --- | --- |
| 字符高度 | `height` | `0.8` mm | 有限正数（`> 0`），按油墨外轮廓（表面到表面）计算 |
| 字符 D 码 | `dot_diameter` | `0.12` mm | 有限正数（`> 0` 且 `< height`），换算圆点符号 `r{round(d*1000)}`（如 `0.12 -> r120`） |
| 字符间距 | `spacing` | `0.1` mm | 有限非负数（`≥ 0`），按相邻字符油墨外轮廓净空（表面到表面）计算 |
| 字符方向 | `direction` | `"X"` | 仅允许 `"X"`（横向）或 `"Y"`（纵向），前端使用 `SegmentedControl` |

- **紧凑主窗体 + 右上角置顶悬浮连续框选栏（`_SelectionBar`）**：
  - 顶栏分行显示当前层和已选数量、JOB 和 STEP。字符高度、D 码、间距并排输入，方向单独选择。悬停或点击「参数设置」旁的 `?` 查看操作说明。底栏提供「连续框选」「退出」「确定」，「确定」单次处理当前选区。
  - 点击「连续框选」后主窗体隐藏，悬浮栏固定在主屏幕可用区域右上角（顶/右留 `16px`），展示参数摘要、当前工作层徽章与「已修正 N 组」计数；
  - 点击「执行修正」期间禁用按钮防连点，执行后不唤回主窗体、自动同步后端返回的最新 `work_layer` 并递增计数，支持连续多组处理；失败时仅在悬浮栏状态条提示，不弹 `QMessageBox` 阻断；
  - 点击「完成退出」唤回主窗体，仅在底栏汇总已修正组数，不额外下发执行请求。单次执行的结果或错误单独显示在提示条中，窗口按提示高度扩展，保留输入框和方向控件的高度。
  - 完整支持浅/深双主题实时切换，零 `QMessageBox` 业务弹窗，顶栏提供 Step 切换与一键刷新。

---

## 3. 安全护栏与工艺流程

1. **实时上下文与动态工作层校验（防串层）**：
   - `run()` 通过 `client.get_active_context(live=True)` 校验活动工单/Step 与请求一致；
   - 实时调用 `get_work_layer` 读取当前活动工作层并核对矩阵存在性，绝不盲信打开窗体时的旧 `request.work_layer`；将实际处理的 `work_layer` 回传 `CharEditResult.work_layer`。
2. **保留用户框选与唯一临时层隔离**：
   - 工作层核对后，[temporary_names](../src/xytd_cam/modules/origin_common.py) 在分配时独立读取一次实时矩阵，用于本批 `xytd_cesrc_*`、`xytd_cestg_*`、`xytd_ceorg_*` 的大小写无关重名检查。每个用途最多尝试 16 次，失败时不创建任何层。矩阵结果不跨批复用。
   - 首次 `sel_copy_other`（选区 → `src`）之前严禁 `clear_layers` / `affected_layer` / `sel_clear_feat`，完整保留用户框选；
   - `orig` 仅保存未打散原文字备份；`src` 在 `isolated_layer_scope` 内执行 `sel_break` + `sel_change_sym(symbol=rNNN)` 后唯一一次拷入 `stage`，杜绝原字与圆点字双重叠加。
3. **精准 FEATURES 解析与 X/Y 连通聚类**：
   - 剥离行首可选图元序号（如 `#12 #L` / `#12 L`），按类型完整抽取 `#L` 起终点、`#A` 起终点与弧段极值、`#P/#T/#B` 位置点及 `#S/#OB/#OS/#OC` 轮廓顶点；
   - 基于几何连通组件（Union-Find，线段/弧段连通容差与圆点接触容差分离）及主轴投影重叠合并分体笔画，支持 `0.8 mm` 高、`0.1~0.3 mm` 密排丝印及 `Y` 方向竖排文字。
   - [图元配对](../src/xytd_cam/modules/char_edit.py)在 8 个图元以内直接枚举，更多时沿包围盒起点分布较宽的轴扫描。剔除超出最大容差的候选，保留临界接触。分体笔画仍按指定排版轴合并，每轮按新包围盒重新扫描，成员保留原图元序号。
4. **逐字排版和笔画复核**
   - 在 `stage` 隔离作用域内，各字符按含 D 码半径的油墨外轮廓（`#L/#A/#P/#T/#B` 四周外扩 `dot_diameter / 2`，`#S` 轮廓外扩 `0`）计算表面高度与表面净空。因 `sel_transform(oper="scale")` 仅缩放中心坐标不缩放圆点直径，缩放比按 `(height - vertical_ink_pad) / center_height` 计算（零中心高度笔画保持不缩放）；按最终油墨表面宽度或高度计算相邻表面净空（圆点/圆线字等价于中心距 = `spacing + dot_diameter`）。先缩小需要缩小的字，再移动到目标中心，最后放大需要放大的字。向左或向下按字符顺序移动，向右或向上按逆序移动。
   - 每次变换前清空选区，按当前油墨表面包围盒及安全余量框选（避免越界碰触邻居表面），核对选中数量与该字原始笔画数。按原始归属推算各笔画的目标坐标，回读整层核对图元、位置和属性。未通过时停止，保留工作层原字。
5. **原字替换与恢复**
   - 复制前保存工作层和选区快照。删除前核对原字备份、工作层、影响层和 `sel_ref_feat(mode="cover")` 命中的选区。数量相同但图元不符、重叠图元无法区分时也停止。
   - `sel_delete` 后确认剩余图元与预期一致，再追加 `stage`，复核工作层包含原有未选图元和全部加工结果。
   - 从下发删除到确认写回期间出现异常，保留 `xytd_ceorg_*` 原字备份并返回层名。先核对现场，不能直接重跑或盲目叠加备份。核实编辑页后仅清理允许删除的临时层。收尾异常返回 `ok=False` 并附 `cleanup_notes`。

---

## 4. 契约与登记

- `CharEditContext(job, step, layers, steps, work_layer, selected_count)`
- `CharEditRequest(job, step, work_layer, height, dot_diameter, spacing, direction, selected_count)`
- `CharEditResult(ok, work_layer, processed_chars, symbol, message, cleanup_notes)`
- `TOOL_SPECS["char_edit"] = ToolSpec("xytd_cam.modules.char_edit", "CharEditService", ("load_context", "run"))`

---

## 5. 验证范围

- **2026-12-21 离线性能对照**　Python 3.8，40 个字符，每字 4×5 个点，点距 0.1 mm，字符起点间隔 1.2 mm，点径 0.12 mm。旧版与优化版交替运行 11 轮，`_char_boxes_from_features` 耗时中位数横排从 51.48 ms 降至 3.82 ms，竖排从 60.15 ms 降至 3.79 ms。500 组混合与边界输入的包围盒、成员及顺序一致。80 层模拟矩阵下，单批临时层命名的 `info.ROW` 从 3 次降至 1 次。以上均不含真实设备等待。

- **自动化仿真与无头 UI 单测（已通过）**：见 [test_char_edit.py](../tests/test_char_edit.py)、[test_ui_smoke.py](../tests/test_ui_smoke.py)、[test_rpc_codec.py](../tests/test_rpc_codec.py)、[test_runner.py](../tests/test_runner.py)，覆盖行号剥离与线段/弧段坐标解析、0.2mm 密排 X/Y 连通聚类、油墨外轮廓（表面到表面）高度与间距缩放排版、点阵/零高单笔/`#S` 混排与仿真器半径框选判定、无原字叠加、逐字符先清选区再缩放、动态工作层防串层、`mode="cover"` 删原字校验、收尾清理失败返回 `ok=False`、以及悬浮连续框选栏与双主题切换。
- **真实 Genesis E105 实机验收（待实机验证）**：尚未在真实 Genesis E105 料号上验收，上线前需按 [实机清单](release_checklist.md) 在样本副本核对 `sel_break`、`sel_ref_feat(mode="cover")` 与圆点重建效果。
