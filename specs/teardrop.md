# 加泪滴（铜皮工具 · `teardrop` · V1.0）

> 实现位置：[copper_dfm.py](../src/xytd_cam/modules/copper_dfm.py) · 公共校验：[copper_common.py](../src/xytd_cam/modules/copper_common.py) · 契约：[contracts.py](../src/xytd_cam/ui/contracts.py) · 单测：[test_copper_dfm.py](../tests/test_copper_dfm.py)

## 1. 目标与适用范围

- 对当前 Step 中选定的板内信号/混合层（`context=board`、`layer_type ∈ {signal, mixed}`，排除 `+++` 与 `xytd_` 临时层）批量执行 Genesis DFM 加泪滴检查表 `frontline_dfm_tear_drop`。
- 仅支持整层模式（`whole`），通过 `.affected` 一次作用于用户勾选的全部目标信号层。

## 2. 工艺参数与校验规则

所有数值参数单位为 **µm**（调用方在进入 DFM 前通过公制单位上下文确保当前单位为 `mm`），统一由 `parse_positive_number` 校验（仅接受正十进制数，拒绝 `0`、负数、`NaN`/`Inf`、科学计数法及非法分隔符）：

| 参数 | 请求字段 | 默认值 | 上限 | 映射 DFM 键 |
| --- | --- | --- | --- | --- |
| 泪滴到铜间距 | `teardrop_copper` | `100` µm | `508.0` µm（20 mil） | `pp_spacing` |
| 泪滴到孔间距 | `teardrop_hole` | `100` µm | `6858.0` µm（270 mil） | `pp_hole_spacing` |

固定工艺参数（结构化拼装外层双括号参数串）：

```text
((pp_layer=.affected)(pp_type=Filleted)(pp_target=Drilled Pads;Undrilled Pads)(pp_ar=200)(pp_min_hole=0)(pp_max_hole=3175)(pp_spacing=<tear_copper>)(pp_hole_spacing=<tear_hole>)(pp_del_old=No)(pp_selected=All)(pp_work_mode=Repair))
```

- `pp_type=Filleted`：圆角泪滴；`pp_target=Drilled Pads;Undrilled Pads`：覆盖有孔与无孔焊盘。
- `pp_ar=200`、`pp_min_hole=0`、`pp_max_hole=3175`（3.175 mm 孔径上限）、`pp_del_old=No`、`pp_selected=All`、`pp_work_mode=Repair`。

## 3. E105 约束与命令序列

| # | 命令 | 说明 |
| --- | --- | --- |
| 1 | `ensure_layers_absent` | 预检 `<层名>+++` 不存在（不区分大小写） |
| 2 | `isolated_layer_scope` | 快照并隔离影响层（`clear_selection=False, restore_state=True, strict_snapshot=True`） |
| 3 | `clear_layers` | 清空显示层与工作层，保持 DFM 执行视图干净 |
| 4 | `chklist_single,show=no,action=frontline_dfm_tear_drop` | 静默打开检查表并置 `opened=True` |
| 5 | `chklist_cupd,params=((...)),mode=regular,nact=1,chklist=frontline_dfm_tear_drop` | 更新参数组；**必须带外层双括号**（参见 [删除重孔 58010 实机记录](delete_dup_hole.md#4-安全与收尾)） |
| 6 | `ensure_layers_absent` | 二次复核 `<层名>+++` 未在配置期间被并发创建 |
| 7 | `chklist_run,area=profile,nact=1,chklist=frontline_dfm_tear_drop` | 置 `attempted=True` 后按板外形 `profile` 执行修复 |
| 8 | `chklist_close,mode=hide,chklist=frontline_dfm_tear_drop` | `finally` 强制关闭检查表（`opened=True` 时执行） |
| 9 | `delete_layer,layer=<层名>+++` | `finally` 清理本次新产生的 `+++` 临时层（仅 `attempted=True` 时执行） |

## 4. 安全边界与异常处理

- **参数拦截**：参数非法时立即返回 `("", False, "参数设置错误：...")`，不下发任何 Genesis 命令。
- **临时层保护**：若运行前或配置检查表期间发现任一 `<层名>+++` 已存在，立即中止且不删除已有图层，防止误删用户层。
- **零泄漏收尾**：无论 `chklist_cupd` 失败、`chklist_run` 返回非零还是抛出 `(OSError, RuntimeError, EOFError, ValueError)`，`finally` 都会关闭已打开的检查表并还原编辑器图层状态；若 `attempted=True`，尝试清理本次产生的 `+++` 临时层并在 `notes` 记录。
- **断管保护**：管道断开（`client.communication_failed`）后停止继续下发收尾命令，在 `errors` 中如实报告未能关闭检查表与未能核实/清理临时层，并保留 `attempted=True` 供上层提示用户核对现场。

## 5. 验证状态与待实机验证点

- **已通过离线单测**：[test_copper_dfm.py](../tests/test_copper_dfm.py) 基于 [copper_fakes.py](../tests/copper_fakes.py) 覆盖默认/自定义/边界参数拼装、异常参数拦截、`+++` 占用拦截与自动清理、非零/异常/断管下的 `chklist_close` 零泄漏与 `attempted` 状态保留。
- **待实机验证项**（须在授权隔离料号副本按 [实机清单](release_checklist.md) 核验）：
  1. E105 环境下 `frontline_dfm_tear_drop` 检查表名称与全部 `pp_*` 键名是否返回状态码 `0`；
  2. `area=profile` 与 `pp_spacing` / `pp_hole_spacing` 在公制单位（`mm`）下是否按 µm 生效；
  3. 检查表运行后是否实际生成 `<层名>+++` 备份层以及 `delete_layer` 自动清理后矩阵是否干净；
  4. 多层同时加泪滴后的实际泪滴形态与耗时表现。
