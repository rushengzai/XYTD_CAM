# 行为规格卡：线性铜皮分离（`linear_separate`）

- **版本**：`V1.0`
- **核验日期**：2026-12-21
- **对应实现**：[copper_separate.py](../src/xytd_cam/modules/copper_separate.py)（公共辅助见 [copper_common.py](../src/xytd_cam/modules/copper_common.py)）
- **对应单测**：[test_copper_separate.py](../tests/test_copper_separate.py)

## 1. 目标与工艺口径

面向由密集走线/弧线填充构成的线性铺铜（Drawn Copper），在不破坏普通走线和焊盘的前提下：

1. 使用 Genesis E105 内置 DFM 检查表 `valor_dfm_fill_to_outline`（Drawn to Outline）识别并提取线性铺铜，生成并**保留**独立铜皮层 `<layer><suffix>`（默认后缀 `_cu`）。
2. 以 `<layer><suffix>` 为参考层，从原层仅移除被产出铜皮完全包络的 `line;arc` 图元，原层保留普通走线与焊盘。

## 2. 参数与前置约束

| 参数/约束 | 口径 |
|---|---|
| 目标层池 | 板内 `signal` / `mixed` 层（排除 `+++` 与 `xytd_` 临时层），支持多选但严格逐层隔离执行 |
| `suffix` | 去除首尾空白；为空回落默认 `_cu`；禁止 `/ \ 空格 , = ; \r \n \0`；最大长度 10 字符（匹配 `valor_dfm_fill_to_outline` 的 `pp_suffix` 上限） |
| 冲突预检 | 执行前批量检查全部 `<layer><suffix>` 输出层与 `<layer>+++` DFM 备份层均未在矩阵中存在（大小写无关），任一占用立即拦截 |
| 检查表参数串 | `((pp_layers=.affected)(pp_suffix=<suffix>)(pp_clean_pinholes=No)(pp_size=76.2)(pp_brk_surface=No))`（`76.2 µm` 对应 `3 mil`） |

## 3. 执行流程与安全边界

对每个目标层 `layer` 依次独立执行，严禁将多个目标层同时挂入同一个 `isolated_layer_scope`：

1. **阶段 A（生成线性铜皮层）**：
   - 进入单层 `isolated_layer_scope(layer, work_layer=layer, clear_selection=True, restore_state=True, strict_snapshot=True)`。
   - 依次执行 `clear_layers` → `chklist_single(show="no", action="valor_dfm_fill_to_outline")` → `chklist_cupd(chklist="valor_dfm_fill_to_outline", nact="1", params=..., mode="regular")` → `chklist_run(chklist="valor_dfm_fill_to_outline", nact="1", area="profile")`。
   - `finally` 中无条件在已打开时执行 `chklist_close(chklist="valor_dfm_fill_to_outline", mode="hide")`，并清理可能生成的 `<layer>+++` 备份层。
   - 若 `chklist_run` 返回非 `"0"`，立即停止并返回失败状态与摘要。
2. **阶段 B（核验产出层与原层回删）**：
   - 检查 `<layer><suffix>` 是否在矩阵中生成；未生成时记录跳过并继续下一层。
   - 在 `<layer><suffix>` 单层隔离作用域内执行 `sel_multi_feat(operation="select", feat_types="surface;line;arc", include_syms="")` 并读取 `get_select_count`：
     - 数量为 `0`：退出隔离作用域后清理空输出层，记录跳过，不改动原层。
     - 数量大于 `0`：保留输出层；切回原层 `layer` 的单层隔离作用域，执行 `sel_ref_feat(layers=<out_layer>, use="filter", mode="cover", pads_as="shape", f_types="line;arc", polarity="positive;negative", include_syms="", exclude_syms="")` 并读取 `get_select_count`；**仅当选中数大于 0 时**在同一词法作用域内执行 `sel_delete`，杜绝 0 选区整层误删。

## 4. 验证范围与待实机验证项

- **已通过仿真单测**（[test_copper_separate.py](../tests/test_copper_separate.py)）：参数串与非法/超长后缀校验、多选层逐层零串层与零空选误删、原层被包络线弧移除且非包络走线/焊盘保留、空产出层清理跳过、未生成输出层跳过、检查表异常/非零返回必关且清理 `+++` 备份层、输出层/备份层占用拦截。
- **待实机（真实 Genesis E105）验证项**：
  1. 真实料号在 `units=mm` 下执行 `valor_dfm_fill_to_outline` 时，`pp_size=76.2` 与默认 ERF 变量（如 `represent_as_outline_or_as_surface`）产出铜皮的几何精度及与原层线性铺铜的对齐度。
  2. `clear_layers` 后 `.affected` 在真实 E105 中是否严格仅作用于当前单影响层而不受已关闭显示层干扰。
  3. 复杂线性铺铜（含负片掏空、圆弧填充与相邻普通走线）在 `sel_ref_feat(mode="cover", f_types="line;arc")` 下是否存在残留边缘线或误包络紧贴细线。
  4. 真实 E105 在空产出或失败退出后 `chklist_close(mode="hide")` 与 `+++` 备份层清理无残留弹窗或锁定。
