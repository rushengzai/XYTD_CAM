# 加泪滴（铜皮工具 · `teardrop`）

> 版本见 [tokens.py](../src/xytd_cam/ui/tokens.py) 与[工具清单](../README.md#工具清单) · 实现：[copper_dfm.py](../src/xytd_cam/modules/copper_dfm.py) · 规则与公共校验：[copper_rules.py](../src/xytd_cam/modules/copper_rules.py) / [copper_common.py](../src/xytd_cam/modules/copper_common.py) · 契约：[contracts.py](../src/xytd_cam/ui/contracts.py) / [contract_records.py](../src/xytd_cam/ui/contract_records.py) · 窗体：[copper_script_window.py](../src/xytd_cam/ui/copper_script_window.py) / [copper_script_layout.py](../src/xytd_cam/ui/copper_script_layout.py) · 单测：[test_copper_dfm.py](../tests/test_copper_dfm.py)

## 1. 目标与适用范围

- 对当前 Step 中选定的板内信号/混合层（`context=board`、`layer_type ∈ {signal, mixed}`，排除 `+++` 与 `xytd_` 临时层）批量执行 Genesis DFM 加泪滴检查表 `frontline_dfm_tear_drop`。
- 仅支持整层模式（`whole`），通过 `.affected` 一次作用于用户勾选的全部目标信号层。

## 2. 工艺参数与校验规则

所有数值参数单位为 **µm**（调用方在进入 DFM 前通过公制单位上下文确保当前单位为 `mm`），统一由 `parse_positive_number` 校验（仅接受正十进制数，拒绝 `0`、负数、`NaN`/`Inf`、科学计数法及非法分隔符）：

| 界面标签 | 请求字段 | 默认值 | 上限 | 映射 DFM 键 | 前端约束与预设 |
| --- | --- | --- | --- | --- | --- |
| 泪滴到铜-单边 (µm) | `teardrop_copper` | `100` µm | `508.0` µm（20 mil） | `pp_spacing` | 下限 `1.0 µm` 且禁空，快捷预设 `75 / 100 / 125 / 150` |
| 泪滴到孔-单边 (µm) | `teardrop_hole` | `100` µm | `6858.0` µm（270 mil） | `pp_hole_spacing` | 下限 `1.0 µm` 且禁空，快捷预设 `75 / 100 / 125 / 150` |

固定工艺参数（结构化拼装外层双括号参数串）：

```text
((pp_layer=.affected)(pp_type=Filleted)(pp_target=Drilled Pads;Undrilled Pads)(pp_ar=200)(pp_min_hole=0)(pp_max_hole=3175)(pp_spacing=<tear_copper>)(pp_hole_spacing=<tear_hole>)(pp_del_old=No)(pp_selected=All)(pp_work_mode=Repair))
```

- `pp_type=Filleted`：圆角泪滴；`pp_target=Drilled Pads;Undrilled Pads`：覆盖有孔与无孔焊盘。
- `pp_ar=200`、`pp_min_hole=0`、`pp_max_hole=3175`（3.175 mm 孔径上限）、`pp_del_old=No`、`pp_selected=All`、`pp_work_mode=Repair`。

## 3. E105 约束与命令序列

| # | 命令 | 说明 |
| --- | --- | --- |
| 1 | `require_copper_targets`、`ensure_layers_absent` | 复核全部目标层仍属候选，检查同一矩阵内 `<层名>+++` 均未被占用（不区分大小写） |
| 2 | `isolated_layer_scope` | 快照并隔离影响层（`clear_selection=False, restore_state=True, strict_snapshot=True`） |
| 3 | `clear_layers` | 清空显示层与工作层，保持 DFM 执行视图干净 |
| 4 | `chklist_single,show=no,action=frontline_dfm_tear_drop` | 静默打开检查表并置 `opened=True` |
| 5 | `chklist_cupd,params=((...)),mode=regular,nact=1,chklist=frontline_dfm_tear_drop` | 更新参数组；**必须带外层双括号**（参见 [删除重孔 58010 实机记录](delete_dup_hole.md#4-安全与收尾)） |
| 6 | `require_copper_targets`、`ensure_layers_absent`、`verify_write_scope`、`require_fresh_matrix` | 配置后再核对目标层资格、备份层占用，确认工单、Step 与实际影响层并校验实时矩阵一致 |
| 7 | `chklist_run,area=profile,nact=1,chklist=frontline_dfm_tear_drop` → `list_layers(fresh=True)` | 置 `attempted=True` 后按板外形 `profile` 执行修复；返回后立即读取运行后矩阵快照 `after_run` 锁定本次新增 `+++` 备份层 |
| 8 | `chklist_close,mode=hide,chklist=frontline_dfm_tear_drop` | 退出图层隔离并尝试恢复编辑器后，关闭已打开的检查表 |
| 9 | `delete_layer,layer=<层名>+++` | 仅在本批已尝试运行时核实并清理备份层，删除后回读矩阵 |

## 4. 安全边界与异常处理

加泪滴和填充网络间隙共用 [run_profile_checklist](../src/xytd_cam/modules/copper_dfm.py)，遵循[通用写入保护](mesh_to_copper.md#通用写入保护)。

- 参数非法时不启动检查表。预检或配置期间发现任一同名备份层即中止，保留已有层。多层一次执行，不能用批次回执推断每层的实际修复数量。
- 只有准备发出 `chklist_run` 时才设置 `attempted=True`。运行失败或未收到回执时保留该状态，提示核对现场，禁止盲目重试。
- 仅将回读确认已删除的备份层写入清理记录。收尾失败或无法核实时报告错误。通信中断后停止发送收尾命令，关表、临时层及编辑器状态需现场核对。

## 5. 验证状态与待实机验证点

- **2026-12-21 离线核验**：[DFM 仿真单测](../tests/test_copper_dfm.py)通过，覆盖参数边界、配置期间目标层变为钻孔层、删除回执成功但备份层仍存在、断管时保留执行状态。尚未在真实 Genesis E105 上验收。
- **待实机验证项**（须在授权隔离料号副本按 [实机清单](release_checklist.md) 核验）：
  1. E105 环境下 `frontline_dfm_tear_drop` 检查表名称与全部 `pp_*` 键名是否返回状态码 `0`；
  2. `area=profile` 与 `pp_spacing` / `pp_hole_spacing` 在公制单位（`mm`）下是否按 µm 生效；
  3. 检查表运行后是否实际生成 `<层名>+++` 备份层以及 `delete_layer` 自动清理后矩阵是否干净；
  4. 多层同时加泪滴后的实际泪滴形态与耗时表现。
