# 行为规格卡：钻孔分析检查

- **目标**：在 `钻孔处理` 分组提供只读钻孔间距分析工具，驱动 Genesis 钻孔分析检查表 `valor_analysis_brd_drill` 并报出两孔之间最小距离（mm，三位小数）。
- **依赖边界**：仅依赖零 `shapely`、零 Qt 的公共辅助模块 `core/chklist_utils.py`，严禁跨模块导入 `line_check.py`。

## 1. 检查表与分类口径

- 检查表：`valor_analysis_brd_drill`（参数组外层双括号，防 58010）。
- 仅保留 9 项真实长度间距分类（内部名 → 屏幕名）：
  `via2via`（Via to Via）、`via2pth`（Via to PTH）、`via2npth`（Via to NPTH）、`via2rout`（Via to Rout）、
  `pth2pth`（PTH to PTH）、`pth2npth`（PTH to NPTH）、`pth2rout`（PTH to Rout）、
  `npth2npth`（NPTH to NPTH）、`npth2rout`（NPTH to Rout）。
- **排除百分比分类**：剔除 `npth2rout_p`（`NPTH to Rout %`），严禁百分比数值混入微米最小距离竞争。

## 2. 严格解析、不完整拦截与清理

1. 快照解析（`parse_spacing_snapshot`）严格校验坐标与距离字段为纯十进制数，拒绝未知单位后缀（如 `mil`/`mm`/`%`）、负数及 `NaN`/`Inf`。
2. **不完整结果显式拦截**：单分类测量数超过上限（`MAX_MEASUREMENTS_PER_CATEGORY = 64`）被截断，或任意分类选择、跳转测量、快照导出、快照解析失败时，显式返回 `ok=False, incomplete=True` 并在 `notes` 与 `message` 中标明原因，绝不静默亮绿灯宣称已确认全局最小距离。
3. **彻底清理**：`finally` 中关闭结果窗口（`chklist_res_close`）、隐藏检查表（`chklist_close`）、按 `stamp` 前缀清理残留的 `xytd_brddrill_{stamp}_*` 探针目录及分类清单 `xytd_brddrill_cat_{stamp}.txt`，并清理本次新增临时层（`cleanup_new_layers`）。

## 3. 界面

- 继承 `BaseToolDialog`，双主题联动，零 `QMessageBox`。
- 所有 `result_badge` 状态变更均调用 `repolish`。
- 当 `incomplete=True` 时展示琥珀色 `StatusBanner` 告警、`result_badge` 切为 `warn`（「结果不完整」），并将参考数值以警示色区分正常确认态。

## 4. 测试要点

| 类型 | 用例 |
| :--- | :--- |
| 独立导入 | 无 `shapely` / 屏蔽 `line_check` 时可独立导入 `drill_analysis` |
| 分类净化 | 9 项长度分类，`npth2rout_p` 即使存在极小数值（如 `5`）也不会污染最小距离 |
| 严格解析 | 拒绝 `120mil`、`50%`、`-10`、`NaN` 等非法距离值 |
| 不完整拦截 | 超 64 处截断、选分类失败、快照失败/损坏均返回 `ok=False, incomplete=True` |
| 探针清理 | 正常与异常退出均彻底清理 `xytd_brddrill_{stamp}_*` 目录及分类清单文件 |
