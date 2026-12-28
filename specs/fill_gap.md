# 填充网络间隙（铜皮工具 · `fill_gap`）

> 版本见 [tokens.py](../src/xytd_cam/ui/tokens.py) 与[工具清单](../README.md#工具清单) · 实现：[copper_dfm.py](../src/xytd_cam/modules/copper_dfm.py) · 规则与公共校验：[copper_rules.py](../src/xytd_cam/modules/copper_rules.py) / [copper_common.py](../src/xytd_cam/modules/copper_common.py) · 契约：[contracts.py](../src/xytd_cam/ui/contracts.py) / [contract_records.py](../src/xytd_cam/ui/contract_records.py) · 窗体：[copper_script_window.py](../src/xytd_cam/ui/copper_script_window.py) / [copper_script_layout.py](../src/xytd_cam/ui/copper_script_layout.py) · 单测：[test_copper_dfm.py](../tests/test_copper_dfm.py)

## 1. 目标与适用范围

- 对当前 Step 中选定的板内信号/混合层（`context=board`、`layer_type ∈ {signal, mixed}`，排除 `+++` 与 `xytd_` 临时层）批量执行 Genesis DFM 填充窄间隙检查表 `valor_dfm_clean_holes`。
- 仅支持整层模式（`whole`），通过 `.affected` 一次作用于用户勾选的全部目标信号层。

## 2. 工艺参数与校验规则

所有数值参数单位为 **µm**（调用方在进入 DFM 前通过公制单位上下文确保当前单位为 `mm`），统一由 `parse_positive_number` 校验（仅接受正十进制数，拒绝 `0`、负数、`NaN`/`Inf`、科学计数法及非法分隔符）：

| 界面标签 | 请求字段 | 默认值 | 上限 | 映射 DFM 键 | 前端约束与预设 |
| --- | --- | --- | --- | --- | --- |
| 网络间隙 (µm) | `gap_size` | `100` µm | `5080.0` µm（200 mil） | `pp_size` | 下限 `1.0 µm` 且禁空，快捷预设 `50 / 100 / 150 / 200` |

固定工艺参数（结构化拼装外层双括号参数串）：

```text
((pp_layer=.affected)(pp_size=<gap_size>)(pp_overlap=20)(pp_mode=Width)(pp_hi=Cover holes)(pp_cover_f=Lines))
```

- `pp_overlap=20`（20 µm 重叠量）、`pp_mode=Width`（按宽度判定窄缝）、`pp_hi=Cover holes`、`pp_cover_f=Lines`（以线段覆盖）。

## 3. E105 约束与命令序列

| # | 命令 | 说明 |
| --- | --- | --- |
| 1 | `require_copper_targets`、`ensure_layers_absent` | 复核全部目标层仍属候选，检查同一矩阵内 `<层名>+++` 均未被占用（不区分大小写） |
| 2 | `isolated_layer_scope` | 快照并隔离影响层（`clear_selection=False, restore_state=True, strict_snapshot=True`） |
| 3 | `clear_layers` | 清空显示层与工作层，保持 DFM 执行视图干净 |
| 4 | `chklist_single,show=no,action=valor_dfm_clean_holes` | 静默打开检查表并置 `opened=True` |
| 5 | `chklist_cupd,params=((...)),mode=regular,nact=1,chklist=valor_dfm_clean_holes` | 更新参数组；**必须带外层双括号**（参见 [删除重孔 58010 实机记录](delete_dup_hole.md#4-安全与收尾)） |
| 6 | `require_copper_targets`、`ensure_layers_absent`、`verify_write_scope`、`require_fresh_matrix` | 配置后再核对目标层资格、备份层占用，确认工单、Step 与实际影响层并校验实时矩阵一致 |
| 7 | `chklist_run,area=profile,nact=1,chklist=valor_dfm_clean_holes` → `list_layers(fresh=True)` | 置 `attempted=True` 后按板外形 `profile` 执行填充；返回后立即读取运行后矩阵快照 `after_run` 锁定本次新增 `+++` 备份层 |
| 8 | `chklist_close,mode=hide,chklist=valor_dfm_clean_holes` | 退出图层隔离并尝试恢复编辑器后，关闭已打开的检查表 |
| 9 | `delete_layer,layer=<层名>+++` | 仅在本批已尝试运行时核实并清理备份层，删除后回读矩阵 |

## 4. 安全边界与异常处理

`gap_size` 超限或格式非法时不启动检查表。其余按[批量 DFM 的异常处理](teardrop.md#4-安全边界与异常处理)和[通用写入保护](mesh_to_copper.md#通用写入保护)执行。配置期间发现同名备份层时保留该层并停止，不能将收尾失败报告为已完成。

## 5. 验证状态与待实机验证点

- **2026-12-21 离线核验**：[DFM 仿真单测](../tests/test_copper_dfm.py)通过，覆盖参数边界、配置期间备份层被占用、目标层类型变化、批量执行时保留选区和先恢复图层再关表。尚未在真实 Genesis E105 上验收。
- **待实机验证项**（须在授权隔离料号副本按 [实机清单](release_checklist.md) 核验）：
  1. E105 环境下 `valor_dfm_clean_holes` 检查表名称与全部 `pp_*` 键名是否返回状态码 `0`；
  2. `area=profile` 与 `pp_size`、`pp_overlap=20` 在公制单位（`mm`）下是否按 µm 生效且不引起跨网短路；
  3. 检查表运行后是否实际生成 `<层名>+++` 备份层以及 `delete_layer` 自动清理后矩阵是否干净；
  4. 大面积多层铜皮执行填充后的图形质量与耗时表现。
