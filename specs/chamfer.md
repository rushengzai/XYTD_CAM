# 倒角（铜皮工具 · `chamfer`）

> 版本见 [tokens.py](../src/xytd_cam/ui/tokens.py) 与[工具清单](../README.md#工具清单) · 实现：[copper_dfm.py](../src/xytd_cam/modules/copper_dfm.py) · 规则与公共校验：[copper_rules.py](../src/xytd_cam/modules/copper_rules.py) / [copper_common.py](../src/xytd_cam/modules/copper_common.py) · 契约：[contracts.py](../src/xytd_cam/ui/contracts.py) / [contract_records.py](../src/xytd_cam/ui/contract_records.py) · 窗体：[copper_script_window.py](../src/xytd_cam/ui/copper_script_window.py) / [copper_script_layout.py](../src/xytd_cam/ui/copper_script_layout.py) · 单测：[test_copper_dfm.py](../tests/test_copper_dfm.py)

## 1. 目标与适用范围

- 对当前 Step 中选定的板内信号/混合层（`context=board`、`layer_type ∈ {signal, mixed}`，排除 `+++` 与 `xytd_` 临时层）批量执行 Genesis DFM 转角与瓶颈优化检查表 `smooth_joints`。
- 仅支持整层模式（`whole`），通过 `.affected` 一次作用于用户勾选的全部目标信号层；直接运行 GenFlex/Genesis 原生命令链，不调用任何外部脚本。

## 2. 工艺参数与校验规则

所有数值参数单位为 **µm**（调用方在进入 DFM 前通过公制单位上下文确保当前单位为 `mm`），统一由 `parse_positive_number` 校验（仅接受正十进制数，拒绝 `0`、负数、`NaN`/`Inf`、科学计数法及非法分隔符）：

| 界面标签 | 请求字段 | 默认值 | 上限 | 映射 DFM 键 | 说明 |
| --- | --- | --- | --- | --- | --- |
| 倒角半径 (µm) | `chamfer_radius` | `300` µm | `5080.0` µm（200 mil） | `pp_optimal_radius` | 前端下限 `1.0 µm` 且禁空，快捷预设 `150 / 200 / 300 / 500`；tooltip 注明对应原工具「倒角角度」与 `pp_optimal_radius` |

固定工艺参数（经 `format_dfm_params` 拼装为外层双括号参数串）：

```text
((pp_layer=.affected)(pp_selected=All)(pp_fix=Fix angles ; Fix bottlenecks)(pp_max_angle=179)(pp_min_spacing=70)(pp_drill_spacing=70)(pp_rout_spacing=70)(pp_optimal_radius=<chamfer_radius>))
```

## 3. E105 约束与命令序列

复用 `copper_dfm.run_profile_checklist` 统一引擎执行：

| # | 命令 | 说明 |
| --- | --- | --- |
| 1 | `require_copper_targets`、`ensure_layers_absent` | 复核全部目标层仍属信号/混合层，检查同一矩阵内 `<层名>+++` 均未被占用（不区分大小写） |
| 2 | `isolated_layer_scope` | 快照并隔离影响层（`clear_selection=False, restore_state=True, strict_snapshot=True`） |
| 3 | `clear_layers` | 清空显示层与工作层，保持 DFM 执行视图干净 |
| 4 | `chklist_single,show=no,action=smooth_joints` | 静默打开检查表并置 `opened=True` |
| 5 | `chklist_cupd,params=((...)),mode=regular,nact=1,chklist=smooth_joints` | 更新参数组；**必须带外层双括号**（参见 [删除重孔 58010 实机记录](delete_dup_hole.md#4-安全与收尾)） |
| 6 | `require_copper_targets`、`ensure_layers_absent`、`verify_write_scope`、`require_fresh_matrix` | 配置后再核对目标层资格与 `+++` 占用，确认工单、Step 与实际影响层并校验实时矩阵一致 |
| 7 | `chklist_run,area=profile,nact=1,chklist=smooth_joints` → `list_layers(fresh=True)` | 置 `attempted=True` 后按板外形 `profile` 执行倒角；返回后立即读取运行后矩阵快照 `after_run` 锁定本次新增 `+++` 备份层 |
| 8 | `chklist_close,mode=hide,chklist=smooth_joints` | 退出图层隔离并恢复编辑器后，关闭已打开的检查表 |
| 9 | `delete_layer,layer=<层名>+++` | 仅在本批已尝试运行时核实并清理 `+++` 备份层，删除后回读矩阵 |

## 4. 安全边界与异常处理

- `chamfer_radius` 非正数、格式非法或超过 `5080.0` µm 时在接触 Genesis 前直接拦截。
- 其余按 [批量 DFM 的异常处理](teardrop.md#4-安全边界与异常处理) 和 [通用写入保护](mesh_to_copper.md#通用写入保护) 执行：配置期间发现同名 `+++` 层时保留该层并停止；任一收尾或清理失败绝不返回 `ok=True`。

## 5. 验证状态与待实机验证点

- **2026-12-21 离线核验**：[DFM 仿真单测](../tests/test_copper_dfm.py)、[分派单测](../tests/test_copper_script.py) 与 [窗体单测](../tests/test_copper_window.py) 通过，覆盖参数拼装、边界越界拦截、配置期间 `+++` 占用保护、检查表关闭与清理验证、浅/深双主题窗体与 tooltip。尚未在真实 Genesis E105 上验收。
- **待实机验证项**（须在授权隔离料号副本按 [实机清单](release_checklist.md) 核验）：
  1. E105 环境下 `smooth_joints` 检查表名称与全部 `pp_*` 键名是否返回状态码 `0`；
  2. `pp_optimal_radius` 在公制单位（`mm`）下按 µm 生效后的倒角几何质量与间距合规性；
  3. 检查表运行后 `<层名>+++` 的生成与自动清理表现。
