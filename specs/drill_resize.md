# 行为规格卡：钻孔补整（钻孔补偿）

- **目标**　在 `钻孔处理` 分组按 0.05 mm（50 µm）进制向上补整所勾选钻孔刀的 `drill_size`，与槽孔加量共用[刀具表读写及全字段复核](../src/xytd_cam/modules/drill_table.py)。
- **非目标**：不修改 `finish_size`、刀型、公差、加工数、`bit`、`user_des`、`slot_len` 等非目标属性，不修改图形。

## 1. 参数与安全口径

| 项目 | 取值 |
| :--- | :--- |
| 孔径进制 | `COMPENSATION_GRID_UM = 50` µm（0.05 mm）；`needs_compensation(um) = um > 0 and um % 50 != 0` |
| 向上取整 | `compensated_size(um) = ((um + 49) // 50) * 50`（如 0.220→0.250、0.270→0.300、0.125→0.150 mm；0.200/2.000 mm 保持原值） |
| 读取口径 | 本层 `-t layer -e <job>/<step>/<layer> -d TOOL`（不带 `-o break_sr`），复用 `_local_tool_rows` 与 `_check_dimensions` |
| 上下文报错透出 | 读取失败层不静默当空表填入 `tools_by_layer`，记录 `unread_layers` 与 `warning_message`（全层失败则 `error_message` 拦截） |
| 冲突拦截 | 同一层内补偿后最终刀径与同层任意其他有效刀撞径（含多刀同档），整批中止、一层不写 |
| 写回与复核 | 在 `working_units("mm", ...)` 内逐层写前二次回读防漂移 → `tools_tab_reset / tools_tab_add / tools_set` → 写后 `verify_tool_table` + `_verify_preserved_fields` 全字段复核。窗口独立刷新沿用 `verify_slot_table`。 |

## 2. 界面与交互安全

- 继承 `BaseToolDialog`，严格使用 `tokens.py` 全局 Token（无硬编码色值），支持浅/深双主题实时刷新。
- [预览索引](../src/xytd_cam/ui/drill_resize_window.py) 仅用于当前窗口的不可变上下文。刷新、单层重读或写后更换上下文时重新索引，即使工单和 Step 同名也不沿用旧数据。未读层和已读空表分别处理。勾选状态独立维护，执行时按矩阵层序、数字刀号排序。
- **零 `QMessageBox`**：
  - 首次点击「执行补偿」进入内联待确认态（显示 `ruleBox` 确认条与「不可撤销」警示，按钮切为「确认写入」并可「取消确认」）；
  - 执行结果、读取告警与失败锁定全部通过内联 `StatusBanner` 与底栏状态条反馈。
- **失败锁定保护**。确认写入后携带预览快照调用一次 `apply`。即使抛出 `TypeError` 也不去掉快照重新执行。写入失败、通信异常或独立刷新复核失败后锁定执行按钮与勾选区（`_needs_refresh = True`），提示先在 Genesis 核对刀具表并点击「刷新」解锁。切换料号/Step 或刷新时清空已勾选集合。

## 3. 测试要点

| 类型 | 用例 |
| :--- | :--- |
| 补整算法 | 0.220→0.250 / 0.270→0.300 / 0.125→0.150 / 0.200→0.200；撞径（撞已有刀/多刀同档）整批中止零写入 |
| 安全读写 | 保留真实刀号、`non_plated` 镀别、`min_tol`/`max_tol`/`bit`/`user_des`/`slot_len`/`count`；全字段复核捕获任意属性篡改 |
| 上下文透出 | 单层读取失败不填为空表并暴露 `unread_layers` / `warning_message`；全层失败 `ready=False` |
| 前端保护 | 无 `QMessageBox`、内联二次确认、失败后锁定并要求刷新解锁、切 Step 清空勾选、双主题刷新 |
| [索引回归](../tests/test_drill_tools.py) | 同名上下文换表、失败层恢复、跳号排序、重复刷新不重扫刀表、写后独立刷新显示实测刀径 |

2026-12-21 离屏 Qt 对照。40 层各 80 把刀，刀号 1–80，刀径为 `200 + 5 × 刀号` µm，勾选刀号为 3 的倍数的刀。旧版与优化版交替运行 11 轮，每轮连续调用 10 次 `_refresh_summary`，单次耗时中位数从 3.44 ms 降至 0.22 ms。仅计已加载后的摘要刷新，未计初次加载、索引构建与 Genesis 写入。
