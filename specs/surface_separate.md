# 行为规格卡：Surface铜皮分离（`surface_separate`）

- **版本**：`V1.0`
- **核验日期**：2026-12-21
- **对应实现**：[copper_separate.py](../src/xytd_cam/modules/copper_separate.py)（公共辅助见 [copper_common.py](../src/xytd_cam/modules/copper_common.py)）
- **对应单测**：[test_copper_separate.py](../tests/test_copper_separate.py)

## 1. 目标与工艺口径

将信号/混合层中的 `surface`（实体铜皮面）移出并**保留**在独立铜皮层 `<layer><suffix>`（默认后缀 `_cu`），使原层仅保留走线与焊盘；当勾选同步外框线选项（`outline=True`）时，一并将被移出铜皮完全包络的外框 `line;arc` 同步移至输出层。

## 2. 参数与前置约束

| 参数/约束 | 口径 |
|---|---|
| 目标层池 | 板内 `signal` / `mixed` 层（排除 `+++` 与 `xytd_` 临时层），支持多选但严格逐层隔离执行 |
| `suffix` | 去除首尾空白；为空回落默认 `_cu`；禁止 `/ \ 空格 , = ; \r \n \0`；最大长度 10 字符 |
| `outline` | 布尔开关（默认 `False`）：开启时以刚生成的 `<layer><suffix>` 为参考层，同步移出原层被完全包络的 `line;arc` 外框线 |
| 冲突预检 | 执行前批量检查全部 `<layer><suffix>` 输出层均未在矩阵中存在（大小写无关），任一占用立即拦截 |

## 3. 执行流程与安全边界

对每个目标层 `layer` 依次独立执行，严禁将多个目标层同时挂入同一个 `isolated_layer_scope`：

1. 进入单层 `isolated_layer_scope(layer, work_layer=layer, clear_selection=True, restore_state=True, strict_snapshot=True)`。
2. 执行 `sel_multi_feat(operation="select", feat_types="surface", include_syms="")` 并读取 `get_select_count`：
   - 数量为 `0`：记录跳过并进入下一层，不调用 `sel_move_other`，不创建空输出层。
   - 数量大于 `0`：执行 `sel_move_other(target_layer=<out_layer>, invert="no", dx="0", dy="0", size="0", x_anchor="0", y_anchor="0", rotation="0", mirror="none")`，将选中铜皮面移出至 `<layer><suffix>`，累加 `selected_count`。
3. 若 `outline=True`，在同一单层隔离作用域内：
   - 先执行 `sel_clear_feat` 清空既有选区；
   - 以 `<layer><suffix>` 为参考层执行 `sel_ref_feat(layers=<out_layer>, use="filter", mode="cover", pads_as="shape", f_types="line;arc", polarity="positive;negative", include_syms="", exclude_syms="")`；
   - 读取 `get_select_count`，**仅当数量大于 0 时**执行 `sel_move_other` 同步移出被包络外框线/弧，并在备注中记录数量；若为 0 则绝不执行 `sel_move_other`。
4. 保留全部已生成的 `<layer><suffix>` 输出层，绝不删除输出层，并在退出作用域时自动恢复原编辑器工作层、显示层与影响层状态。

## 4. 验证范围与待实机验证项

- **已通过仿真单测**（[test_copper_separate.py](../tests/test_copper_separate.py)）：多选层零串层与零空选误删、基础模式仅移出 `surface` 且原层保留走线/焊盘/外框线、`outline=True` 仅同步移出被包络外框线弧且不误移普通走线与焊盘、无 `surface` 层安全跳过且不建空层、输出层占用（含大小写变体）与非法/超长后缀拦截。
- **待实机（真实 Genesis E105）验证项**：
  1. 真实料号多选信号层时，`sel_move_other` 自动创建目标铜皮层的矩阵默认上下文/类型以及极性保持是否符合预期。
  2. `outline=True` 下，外框线略宽于铜皮边界或半压边场景在 `sel_ref_feat(mode="cover", f_types="line;arc")` 中的实际命中率，确认是否满足产线对“不误伤走线、优先准确包络”的口径。
  3. 含负极性铜皮或嵌套孤岛的复杂料号，移出前后与原层叠加比对（`compare_layers`）无漏移或错位。
