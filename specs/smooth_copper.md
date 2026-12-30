# 铜皮平滑（铜皮工具 · `smooth_copper`）

> 版本见 [tokens.py](../src/xytd_cam/ui/theme/tokens.py) 与[工具清单](../README.md#工具清单) · 实现：[copper_smooth.py](../src/xytd_cam/modules/copper/mesh_smooth.py) · 规则与写回核验：[copper_rules.py](../src/xytd_cam/modules/copper/common.py) / [copper_common.py](../src/xytd_cam/modules/copper/common.py) / [copper_writeback.py](../src/xytd_cam/modules/copper/common.py) · 契约：[contracts/](../src/xytd_cam/contracts/) · 窗体：[copper_script_window.py](../src/xytd_cam/ui/tools/copper_script_window.py) / [copper_script_layout.py](../src/xytd_cam/ui/tools/copper_script_layout.py) · 单测：[test_copper_smooth.py](../tests/test_copper_smooth.py)

## 1. 目标与适用范围

- 对当前 Step 中选定的板内信号/混合层（`context=board`、`layer_type ∈ {signal, mixed}`，排除 `+++` 与 `xytd_` 临时层）中的实心铜皮（`surface`）执行圆滑处理，同时完整保留原层走线（`line`）与焊盘（`pad`）。
- 仅支持整板模式（`whole`），支持一次勾选多个信号/混合层逐层独立隔离处理；直接执行 GenFlex/Genesis 原生命令链，不调用任何外部脚本。

## 2. 模式参数与校验规则

右栏「平滑档位 (µm)」使用 `SegmentedControl` 三档互斥切换（按钮文案为 `100 µm` / `200 µm` / `300 µm`，档位说明「较小 / 适中 / 较大」展示于 tooltip 与下方说明框），由 `smooth_parameters` 严格校验枚举（非法值直接拦截，空值回退默认 `small`）：

| 界面按钮（档位说明） | `smooth_mode` | 参数值 `S` (µm) | 作用位置 |
| --- | --- | :---: | --- |
| `100 µm`（较小，默认） | `small` | `100` | `std_line_width` / `std_step_dist` / `outline_width` 及 `sel_resize(+S / -S)` |
| `200 µm`（适中） | `medium` | `200` | 同上 |
| `300 µm`（较大） | `large` | `300` | 同上 |

交叉填充参数模板与录制保持一致：
- `type="standard"`, `origin_type="datum"`, `solid_type="surface"`, `std_type="cross"`, `min_brush="25.4"`, `use_arcs="yes"`, `symbol=""`, `dx="2.54"`, `dy="2.54"`, `std_angle="45"`, `std_indent="odd"`, `break_partial="yes"`, `cut_prims="no"`, `outline_draw="yes"`, `outline_invert="no"`，并将 `std_line_width`、`std_step_dist`、`outline_width` 设为 `S`。

## 3. 不丢铜安全流程（逐层独立隔离）

本实现采用隔离临时加工层 `xytd_smt_tmp_<layer>` 与独立备份层 `xytd_smt_bak_<layer>`，彻底修复原录制方案“先移走原铜皮、异常时无条件删备份导致整板铜皮永久丢失”的缺陷：

1. **全批预检**：`validate_command_tokens`、`require_copper_targets` 与 `ensure_layers_absent` 检查全部目标层为合法信号/混合层，且本批所有 `xytd_smt_tmp_*` 与 `xytd_smt_bak_*` 均不存在（不区分大小写）。
2. **只读筛选并复制到加工层 `tmp`（原层毫发无损）**：
   - 在 `work` 的 `isolated_layer_scope` 内选中 `surface` 并读取 `get_select_count`；计数为 `0` 时记录说明并安全跳过该层。
   - 读取原层与选区图元快照，核对选区全部且仅有 `surface` 后，`sel_copy_other` 复制到 `xytd_smt_tmp_<layer>` 并回读一致性。
3. **在隔离加工层 `tmp` 上执行完整圆滑链**：
   - 进入 `xytd_smt_tmp_<layer>` 独立 `isolated_layer_scope`，校验写入作用域后依次执行：`fill_params` → `sel_fill` → `sel_resize(+S)` → `sel_contourize` → `sel_resize(-S)`（移除冗余重复 `work_layer` 调用）。
   - 清空选区并选中 `surface;line;arc;pad` 校验产物非空；若为空或中途任一步异常，直接中止写回并仅清理 `tmp`，**原层 `work` 铜皮与走线/焊盘 100% 未动**。
4. **备份移出并写回确认**：
   - 在 `work` 独立 `isolated_layer_scope` 内核对原层图元未变、选区一致与写作用域后，置 `attempted=True` 并将原层 `surface` 经 `sel_move_other` 移入 `xytd_smt_bak_<layer>`，复核备份层与原 `surface` 一致。
   - 在 `tmp` 独立 `isolated_layer_scope` 内确认 `work` 剩余非铜皮图元无误，全选 `tmp` 产物经 `sel_copy_other` 写回 `work`，随后回读复核 `work` 等于“原保留图元 + 圆滑产物”。
5. **收尾与零静默失败**：
   - 写回未确认（`attempted and not verified`）时不删除 `xytd_smt_bak_<layer>`。按[备份核验](../tests/test_copper_smooth.py)区分已确认存在、未生成与无法复核。提示中的待核层名不能证明备份存在或内容完整。
   - 仅在写回复核确认成功后，才将 `xytd_smt_bak_<layer>` 加入清理列表与 `xytd_smt_tmp_<layer>` 一并删除并回读矩阵；任何清理或单位恢复失败写入 `errors`，配合 `stop_on_cleanup` 绝不返回 `ok=True`。

## 4. 验证状态与待实机验证点

- **2026-12-21 离线核验**：[铜皮平滑单测](../tests/test_copper_smooth.py)、[分派单测](../tests/test_copper_script.py) 与 [窗体单测](../tests/test_copper_window.py) 通过，覆盖三档模式映射、非法模式拦截、0 `surface` 跳过、加工异常原层零丢失、写回异常保留备份层不删除、清理失败不返回 `ok=True` 与双主题窗体交互。尚未在真实 Genesis E105 上验收。
- **待实机验证项**（须在授权隔离料号副本按 [实机清单](release_checklist.md) 核验）：
  1. E105 公制单位下 `fill_params` + `sel_fill` + `sel_resize(+S)` + `sel_contourize` + `sel_resize(-S)` 在三种档位（100/200/300 µm）的实际圆滑效果；
  2. 多层大面积铜皮与带负片挖孔铜皮经 `sel_move_other` 备份与 `sel_copy_other` 写回后的极性与层序一致性；
  3. 临时加工层与备份层清理后矩阵是否完全干净。
