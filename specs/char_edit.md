# 字符编辑（`char_edit`，旧称「转圆点字」）

- **模块实现**：[char_edit.py](../src/xytd_cam/modules/char_edit.py)（图元解析见 [char_features.py](../src/xytd_cam/modules/char_features.py)，包围盒见 [char_boxes.py](../src/xytd_cam/modules/char_boxes.py)，分组与角度识别见 [char_groups.py](../src/xytd_cam/modules/char_groups.py)，逐组变换引擎见 [char_arrange.py](../src/xytd_cam/modules/char_arrange.py)，前端窗体与自绘控件见 [char_edit_window.py](../src/xytd_cam/ui/char_edit_window.py) / [char_controls.py](../src/xytd_cam/ui/char_controls.py)）
- **所属分组**：单片处理
- **版本**：见 [tokens.py](../src/xytd_cam/ui/tokens.py) 的 `char_edit` 登记与[工具清单](../README.md#工具清单)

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
| 字符高度 | `height` | `0.8` mm | 有限正数（`> 0`），前端范围 `0.05~50.0 mm`，按油墨外轮廓（表面到表面）计算 |
| 字符 D 码 | `dot_diameter` | `0.12` mm | 有限正数（`> 0` 且 `< height`），前端范围 `0.01~5.0 mm`，换算圆点符号 `r{round(d*1000)}`（如 `0.12 -> r120`） |
| 字符间距 | `spacing` | `0.1` mm | 有限非负数（`≥ 0`），前端范围 `0.0~50.0 mm`，按相邻字符油墨外轮廓净空（表面到表面）计算 |
| 字符方向 | `direction` | `"AUTO"` | 支持 `"AUTO"`（自动识别任意角度、竖排朝向与多组混选）、`"X"`（横向）或 `"Y"`（纵向），前端使用 `SegmentedControl` |

- **参数持久化**：每次成功执行后自动将 `height`、`dot_diameter`、`spacing`、`direction` 持久化写入工作台偏好的 `char_edit_params`，下次打开自动回填。
- **紧凑主窗体 + 置顶悬浮连续框选 HUD（`_SelectionBar`）**：
  - 顶栏分行显示当前层和已选数量、JOB 和 STEP。字符高度、D 码、间距并排输入，方向单独选择；参数卡底部提供「连续框选」独立按钮，参数卡外部下方放置 52px 实时圆点阵「A1」粘连预警预览条（`_DotMatrixPreview`）。底栏保留状态摘要、「关闭」与「确定」（「确定」单次处理当前选区）。
  - 点击「连续框选」后主窗体隐藏，HUD 悬浮栏优先停靠在当前光标所在屏角落并记住会话拖拽位置，展示参数摘要、字高预设快切、当前工作层徽章与「已修正 N 组」计数，支持 `Space / Ctrl+Enter / Esc` 快捷流；
  - 点击「执行修正」期间禁用按钮防连点，执行后不唤回主窗体、自动同步后端返回的最新 `work_layer` 并递增计数，支持连续多组处理；主窗体返回业务失败（`CharEditResult(ok=False)`）时通过窗内折叠横幅反馈，仅未捕获异常走统一 `show_error()`（支持复制报错与导出诊断包），悬浮栏模式仅在状态条提示，不弹 `QMessageBox` 阻断；
  - 点击「完成退出」唤回主窗体，仅在底栏汇总已修正组数，不额外下发执行请求。单次执行结果与提示经 `CollapsibleReveal` 平滑展开。
  - 完整支持浅/深双主题实时切换，零 `QMessageBox` 业务弹窗，顶栏提供 Step 切换与一键刷新。

---

## 3. 安全护栏与工艺流程

1. **实时上下文与动态工作层校验（防串层）**：
   - `run()` 通过 `client.get_active_context(live=True)` 校验活动工单/Step 与请求一致；
   - 实时调用 `get_work_layer` 读取当前活动工作层并核对矩阵存在性，绝不盲信打开窗体时的旧 `request.work_layer`；将实际处理的 `work_layer` 回传 `CharEditResult.work_layer`。
2. **保留用户框选与唯一临时层隔离**：
   - 工作层核对后，[temporary_names](../src/xytd_cam/modules/origin/common.py) 在分配时独立读取一次实时矩阵，用于本批 `xytd_cesrc_*`、`xytd_cestg_*`、`xytd_ceorg_*` 的大小写无关重名检查。每个用途最多尝试 16 次，失败时不创建任何层。矩阵结果不跨批复用。
   - 首次 `sel_copy_other`（选区 → `src`）之前严禁 `clear_layers` / `affected_layer` / `sel_clear_feat`，完整保留用户框选；
   - `orig` 仅保存未打散原文字备份；`src` 在 `isolated_layer_scope` 内执行 `sel_break` 打散后，按第 3 步先仅对 `line;pad;arc` 换为加工期极细符号 `r10`（单组拷入 `stage`，多组经 `xytd_cegrp_*` 隔离加工后汇总到 `stage`），待全部变换复核通过后再统一换回目标 `rNNN`，杜绝原字与圆点字双重叠加。
3. **自动分组、任意角度识别与 `surface` 保护**：
   - 打散原文字（`#T`）后回读图元类型，加工期先仅对 `line;pad;arc` 换为极细符号 `r10`（`0.01 mm`，若目标 `dot_diameter ≤ 0.01` 则直接用目标符号），彻底杜绝目标 D 码较粗时密排文字中间态粘连串选；待全部缩放、排间距与旋转还原复核完毕后，最后一步再统一换回目标 `rNNN` 并复核；全程完整保留 `surface`（`#S`）实体不变（油墨外扩按 `0` 计）。
   - 剥离行首可选图元序号（如 `#12 #L` / `#12 L`），按类型完整抽取 `#L` 起终点、`#A` 起终点与弧段极值、`#P/#T/#B` 位置点及 `#S/#OB/#OS/#OC` 轮廓顶点，并解析原选区 `#T` 的精确顺时针旋转角（兼容 `0..7` 枚举与任意小数角）。
   - 先按旋转不变的欧氏连通距离聚合组件，并在分组前合并内嵌套/高覆盖重叠组件（覆盖率 ≥ 85% 且质心落入大组件内，避免带内笔画的字把整行劈断，同时不误合 45° 斜排相邻字）；在 `AUTO` 模式下通过共线近邻链式分组自动拆分单次框选中的 `1..N` 组不同角度/排向文字，结合主轴拟合与直笔画 `mod 90°` 主导方向精修排向角，并在竖排时按字符纵横比与尺寸齐整度自动区分「旋转 90°/270° 躺排」与「正立上下排」。
   - [图元配对](../src/xytd_cam/modules/char_boxes.py)在 8 个图元以内直接枚举，更多时沿包围盒起点分布较宽的轴扫描。分体笔画在每组摆正后按排版轴合并，成员保留原图元序号。
4. **逐组旋转摆平、整组统一等比缩放与笔画复核**
   - 单组直接在 `stage` 加工；多组时临时申请 `xytd_cegrp_*` 逐组隔离加工并汇总至 `stage`。旋转竖排或任意斜角组先用 `sel_transform(oper="rotate")`（角度统一归一化至 `[0.0, 360.0)` 满足 E105 协议范围）绕组中心摆正到 `0°` 水平，处理复核后再绕同一锚点旋转精确逆角还原并复核坐标。
   - 每组按正常全高基准字符的表面高度计算**整组统一等比缩放比** `(height - vertical_ink_pad) / ref_center_height`（`#L/#A/#P/#T/#B` 四周外扩 `dot_diameter / 2`，`#S` 外扩 `0`），缩放锚点沿副轴采用整组统一中心（基线/中线对齐），保护 `-`、`.`、`=`、`:` 与大小写比例且杜绝单字畸变；按最终油墨表面宽度或高度计算相邻表面净空（圆点/圆线字等价于中心距 = `spacing + dot_diameter`）。先缩、防碰撞移位、后放。
   - 每次变换前清空选区，按当前加工期物理包围盒（`min(pad, work_radius)`）及安全余量框选，核对选中数量与该字原始笔画数。按原始归属推算各笔画的目标坐标，回读整层核对图元、位置和属性。未通过时停止，保留工作层原字。
5. **原字替换与恢复**
   - 复制前保存工作层和选区快照。删除前复核原字备份、加工层、原层、活动页与影响层，最后复读 `sel_ref_feat(mode="cover")` 命中的选区摘要。数量相同但内容变化或重叠图元无法区分时停止。[删前回读](../tests/test_char_edit_guard.py)与删除之间仍需避免换页、换选区或并发编辑。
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

- **自动化仿真与无头 UI 单测（已通过）**：见 [test_char_edit.py](../tests/test_char_edit.py)、[test_char_edit_groups.py](../tests/test_char_edit_groups.py)、[test_char_edit_guard.py](../tests/test_char_edit_guard.py)、[test_ui_smoke.py](../tests/test_ui_smoke.py)、[test_rpc_codec.py](../tests/test_rpc_codec.py)、[test_runner.py](../tests/test_runner.py)，覆盖行号剥离与线段/弧段坐标解析、0.2mm 密排 X/Y 连通聚类、油墨外轮廓（表面到表面）高度与间距缩放排版、点阵/零高单笔/`#S` 混排与仿真器半径框选判定、无原字叠加、逐字符先清选区再缩放、动态工作层防串层、`mode="cover"` 删原字校验、收尾清理失败返回 `ok=False`、以及悬浮连续框选栏与双主题切换。
- **真实 Genesis E105 实机验收（待实机验证）**：尚未在真实 Genesis E105 料号上验收，上线前需按 [实机清单](release_checklist.md) 在样本副本核对 `sel_break`、`sel_ref_feat(mode="cover")` 与圆点重建效果。
