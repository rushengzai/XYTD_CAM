# 行为规格卡：钻孔分析检查

- **目标**：作为[钻孔取整](drill_resize.md)的只读检查与定位支撑模块，驱动 Genesis 钻孔分析检查表 `valor_analysis_brd_drill`，显示孔到孔最小距离及来源分类（mm，三位小数），并提供打开目标钻孔层、绘制临时虚拟双端标尺（复用 `line_ruler.py`）与一键清理能力。
- **依赖边界**：仅依赖零 `shapely`、零 Qt 的公共辅助模块 `core/chklist_utils.py` 与 `modules/line_ruler.py`，严禁跨模块导入 `line_check.py`。快照解析、分类常量、严重度选择与定位/清标尺已拆至 [drill_spacing.py](../src/xytd_cam/modules/drill/analysis.py)（由 [drill_analysis.py](../src/xytd_cam/modules/drill/analysis.py) 导入复用）。

## 1. 检查表与分类口径

- 检查表：`valor_analysis_brd_drill`（参数组外层双括号，防 58010）。
- 取整窗口只请求 Via、PTH、NPTH 之间的六类孔距。即使返回了 Rout 分类，仍在检查计数和选分类前排除。独立分析服务默认保留以下九项长度分类（内部名 → 屏幕名）：
  `via2via`（Via to Via）、`via2pth`（Via to PTH）、`via2npth`（Via to NPTH）、`via2rout`（Via to Rout）、
  `pth2pth`（PTH to PTH）、`pth2npth`（PTH to NPTH）、`pth2rout`（PTH to Rout）、
  `npth2npth`（NPTH to NPTH）、`npth2rout`（NPTH to Rout）。
- **排除百分比分类**：剔除 `npth2rout_p`（`NPTH to Rout %`），严禁百分比数值混入微米最小距离竞争。

2026-12-21 在 E105 的一个编辑页实测，传屏幕名 `PTH to PTH` 时选择命令返回成功，快照却属于 `pth2rout`。选择分类必须传内部名，快照仍须逐条核对内部名。用 `chklist_res_goto_measure` 定位首条后，用 `chklist_next_meas` 逐条前进。按分类内序号反复跳转曾连续返回首条。同一分类的原始层名、坐标和距离重复时，停止该分类并报告结果不完整。

2026-12-23 在 E105 `2s43732a0 / edit` 实测，检查表打开结果窗口后默认仅显示红档（R），但 `chklist_report_cat` 返回各严重度档位计数（如 `1 33 55 0 0 0` 对应红 1 / 黄 33 / 绿 55）。同分类 ERF 区间严格递增（R < Y < G），因此按分类选取**最严重的非空档**并先调用 `chklist_res_set_severity` 切档（有红档用 `3` 仅读红档计数，无红有黄用 `2` 仅读黄档计数，无红无黄用 `0` 读全档计数），再调用 `chklist_res_sel_category` 选分类并按该档计数遍历；切档返回非零时标记 `incomplete=True` 并跳过该分类。

## 2. 严格解析、不完整拦截与清理

2026-12-21 核对分类清单与测量结果的处理规则。按当前范围内返回的孔距长度分类逐行检查，不要求所有类别同时出现。只有至少一条有效目标分类、所有返回的目标分类计数都明确为零且没有损坏或重复项时，才显示「未检出」。各档计数须为非负十进制整数。

没有可识别的孔距长度分类、无法识别分类内部名、目标行缺少屏幕名或计数、计数损坏、同一目标分类重复时，均标记「结果不完整」。跳过有疑问的分类，保留其他分类已核实的测量。读取途中发生异常时停止取数，已有读数只作局部参考，未取得有效读数时显示「—」。

1. 快照解析（[drill_spacing.py](../src/xytd_cam/modules/drill/analysis.py) 的 `parse_spacing_snapshot`）严格校验坐标与距离字段为纯十进制数，拒绝未知单位后缀（如 `mil`/`mm`/`%`）、负数及 `NaN`/`Inf`。
2. **不完整结果显式拦截**：单分类测量数超过上限（`MAX_MEASUREMENTS_PER_CATEGORY = 64`）被截断，或任意分类选择、跳转测量、快照导出、快照解析失败时，显式返回 `ok=False, incomplete=True` 并在 `notes` 与 `message` 中标明原因，绝不静默亮绿灯宣称已确认全局最小距离。
3. **限定清理范围**。仅关闭本轮打开的检查表和已启动的检查结果，按 `stamp` 清理本轮探针。只将 `chklist_run` 前后新增、名称为钻孔层名加 `+++` 或 `xytd+++`、类型为 `misc` 的层列为候选。清理前复核活动工单、Step 和矩阵元数据。保留既有层、其他新增层、同名属性变化或无法确认归属的层。现场名称和类型仍需按[实机清单](release_checklist.md)确认。

## 3. 界面

2026-12-21 起工作台只显示合并入口，独立分析窗体已下线（2026-12-23 V3.14 历史定名为[钻孔取整](drill_resize.md)，当前版本见[工具清单](../README.md#工具清单)）。[钻孔取整窗口](../src/xytd_cam/ui/tools/drill_resize_window.py)顶部放大展示最小孔距并支持打开目标钻孔层绘制虚拟双端标尺定位及一键/关窗清除，保持双主题联动与零 `QMessageBox`。

## 4. 测试要点

| 类型 | 用例 |
| :--- | :--- |
| 独立导入 | 无 `shapely` / 屏蔽 `line_check` 时可独立导入 `drill_analysis` |
| 分类净化 | 9 项长度分类，`npth2rout_p` 即使存在极小数值（如 `5`）也不会污染最小距离 |
| 清单与界面 | [回归测试](../tests/test_drill_tools.py)覆盖空清单、仅百分比、合法零处、损坏或重复行与有效行混合、快照中断、旧读数清空和下次检查恢复 |
| 严格解析 | 拒绝 `120mil`、`50%`、`-10`、`NaN` 等非法距离值 |
| 不完整拦截 | 单档超 64 处截断、严重度切换失败、选分类失败、快照失败/损坏/重复均返回 `ok=False, incomplete=True` |
| 严重度分档 | 混档仅读最严重非空档（红 `3` / 黄 `2` / 绿 `0`），避免红档走完后步进卡死及海量绿档误截断 |
| 探针清理 | 正常与异常退出均彻底清理 `xytd_brddrill_{stamp}_*` 目录及分类清单文件 |
