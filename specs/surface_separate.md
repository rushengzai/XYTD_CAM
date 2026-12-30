# 行为规格卡：分离面铜（`surface_separate`）

- **版本**：见 [tokens.py](../src/xytd_cam/ui/theme/tokens.py) 的 `surface_separate` 登记与[工具清单](../README.md#工具清单)
- **核验日期**：2026-12-28
- **对应实现**：[copper_separate.py](../src/xytd_cam/modules/copper/separate.py)（层池与后缀规则见 [copper_rules.py](../src/xytd_cam/modules/copper/common.py)，公共辅助见 [copper_common.py](../src/xytd_cam/modules/copper/common.py)，前端窗体见 [copper_script_window.py](../src/xytd_cam/ui/tools/copper_script_window.py) / [copper_script_layout.py](../src/xytd_cam/ui/tools/copper_script_layout.py)）
- **对应单测**：[test_copper_separate.py](../tests/test_copper_separate.py)

## 1. 目标与工艺口径

将信号/混合层中的 `surface`（实体铜皮面）移出并**保留**在独立铜皮层 `<layer><suffix>`（默认后缀 `_cu`），使原层仅保留走线与焊盘；当勾选同步外框线选项（`outline=True`）时，一并将被移出铜皮完全包络的外框 `line;arc` 同步移至输出层。

## 2. 参数与前置约束

| 参数/约束 | 口径 |
|---|---|
| 目标层池 | 板内 `signal` / `mixed` 层（排除 `+++` 与 `xytd_` 临时层），支持多选但严格逐层隔离执行 |
| `suffix` | 默认 `_cu`，最长 10 字符，沿用[线性分离的后缀限制](linear_separate.md#2-参数与前置约束)（前端禁止空后缀直接提交，后端空值回退 `_cu`，拼接后不得以 `+++` 结尾） |
| `outline` | 布尔开关（默认 `False`）：开启时以刚生成的 `<layer><suffix>` 为参考层，同步移出原层被完全包络的 `line;arc` 外框线 |
| 冲突预检 | 执行前批量检查全部 `<layer><suffix>` 输出层均未在矩阵中存在（大小写无关），任一占用立即拦截 |

## 3. 执行流程与安全边界

对每个目标层 `layer` 依次独立执行，严禁将多个目标层同时挂入同一个 `isolated_layer_scope`。每次移出前在图层复核后重读选区数量，若数量变化则中止。计数相同无法排除同数量图元被替换。

1. 进入单层 `isolated_layer_scope(layer, work_layer=layer, clear_selection=True, restore_state=True, strict_snapshot=True)`。
2. 执行 `sel_multi_feat(operation="select", feat_types="surface", include_syms="")` 并读取 `get_select_count`：
   - 数量为 `0`：记录跳过并进入下一层，不调用 `sel_move_other`，不创建空输出层。
   - 数量大于 `0` 时，按[通用写入保护](mesh_to_copper.md#通用写入保护)复查原层资格、输出层未被占用、编辑页、工作层、影响层并经 `require_fresh_matrix` 核对矩阵一致。通过后执行 `sel_move_other(target_layer=<out_layer>, invert="no", dx="0", dy="0", size="0", x_anchor="0", y_anchor="0", rotation="0", mirror="none")`，将选中铜皮面移至 `<layer><suffix>`，累加 `selected_count`。
3. 若 `outline=True`，在同一单层隔离作用域内：
   - 先执行 `sel_clear_feat` 清空既有选区；
   - 以 `<layer><suffix>` 为参考层执行 `sel_ref_feat(layers=<out_layer>, use="filter", mode="cover", pads_as="shape", f_types="line;arc", polarity="positive;negative", include_syms="", exclude_syms="")`；
   - 读取 `get_select_count`。仅当数量大于 0，并确认参考层仍存在、原层仍属候选、编辑页与工作层及影响层均符合预期时，才执行第二次 `sel_move_other`，并记录移出的外框线弧数量。
4. 保留已生成的输出层。退出隔离时尝试恢复工作层、显示层及影响层，恢复失败即停止后续图层，即使本层没有铜皮面也同样处理。已移出的图元不会自动移回。

## 4. 验证范围与待实机验证项

- **已通过仿真单测**（[test_copper_separate.py](../tests/test_copper_separate.py)）：多选层零串层与零空选误删、基础模式仅移出 `surface` 且原层保留走线/焊盘/外框线、`outline=True` 仅同步移出被包络外框线弧且不误移普通走线与焊盘、无 `surface` 层安全跳过且不建空层、输出层占用（含大小写变体）与非法/超长后缀拦截。
- **离线故障回归**另覆盖选中后输出层被占用、参考层消失、写前切换 Step，以及首层跳过或已移出后恢复失败停批。尚未在真实 Genesis E105 上验收。
- **待实机（真实 Genesis E105）验证项**：
  1. 真实料号多选信号层时，`sel_move_other` 自动创建目标铜皮层的矩阵默认上下文/类型以及极性保持是否符合预期。
  2. `outline=True` 下，外框线略宽于铜皮边界或半压边场景在 `sel_ref_feat(mode="cover", f_types="line;arc")` 中的实际命中率，确认是否满足产线对“不误伤走线、优先准确包络”的口径。
  3. 含负极性铜皮或嵌套孤岛的复杂料号，移出前后与原层叠加比对（`compare_layers`）无漏移或错位。
