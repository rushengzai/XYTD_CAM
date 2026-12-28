# 删除重孔（钻孔处理 · `delete_dup_hole`）

> 需求来源：`需求采集_删除重孔_20261213_192252.zip`（2026-12-13 19:22 现场录制，JOB `2p43217a0` / STEP `edit`）。
> 对标旧脚本 `C:/genesis/AutoCAM.LT/deletedup.LT.exe`，本模块不再依赖 LT，直接驱动 Genesis 的 DFM 检查表。

## 1. 目标

对**当前 STEP 中被勾选的钻孔层**执行一次 DFM「删除重孔」检查：把 `pp_delete=Duplicate` 指定的重复孔特征删除。
只处理钻孔图元（PTH / NPTH / Via / PTH - Pressfit / Via - Laser / Via - Photo），非钻孔图元与层本身不动。

## 2. 录制口径（逐条对齐，见 `commands_clean.txt`）

| # | 命令 | 说明 |
| --- | --- | --- |
| 1 | `units,type=mm` | 公制执行（结束后按原单位还原） |
| 2 | `affected_layer,affected=no,mode=all` | 清空 affected 标记 |
| 3 | `clear_layers` | 清空编辑器显示层（仅为 DFM 视图干净，不改数据） |
| 4 | `affected_layer,affected=yes,mode=single,name=<钻孔层>` | 逐个标记参与检查的钻孔层 |
| 5 | `chklist_single,show=no,action=valor_dfm_nfpr` | 载入 DFM 检查表（不弹窗）。`58010` 的实测原因见第 4 节 |
| 6 | `chklist_cupd,params=...,mode=regular,nact=1,chklist=valor_dfm_nfpr` | 设置检查项（见下） |
| 7 | `chklist_run,area=global,nact=1,chklist=valor_dfm_nfpr` | 执行删除，**区域=global** |
| 8 | `chklist_close,mode=hide,chklist=valor_dfm_nfpr` | 关闭检查表 |
| 9 | `affected_layer,affected=no,mode=single,name=<钻孔层>` | 撤销 affected 标记 |
| 10 | `delete_layer,layer=<钻孔层>+++` | 删除 DFM 生成的临时层 |

`chklist_cupd` 参数（录制原文，逐字保留）：

```text
((pp_layer=.affected)(pp_delete=Duplicate)(pp_work=Features)
 (pp_drill=PTH;NPTH;Via;PTH - Pressfit;Via - Laser;Via - Photo)
 (pp_non_drilled=No)(pp_in_selected=All)(pp_remove_mark=Remove))
```

## 3. 层识别

- **只认矩阵 `gROWlayer_type == "drill"`，不看层名**：实机 `2p43217a0/edit` 的钻孔层是 `1.txt` 与 `f01`（`gko`/`gko-h` 是 `document`）。
- 无钻孔层时 `load_context` 直接返回错误文案，不执行。
- **参与检查的层由用户在窗体里逐层勾选**（**默认一个都不勾**，需显式指定；可「全选 / 清空」）：只把勾选的层标 `affected=yes`、只清理这些层的 `+++` 临时层；未勾选的层完全不参与，也不会被标记或清理。

## 4. 安全与收尾

- **不可撤销**。护眼确认框列出料号、Step 和勾选的钻孔层，按钮为「确认删除」/「取消」且默认聚焦「取消」。取消或确认期间目标发生变化时不下发请求。
- 独立窗口刷新读取当前活动编辑页。执行前复核活动料号，打开所选 Step 后核对活动料号与 Step。[钻带导出](output_drl.md#15-导出前检查与删除重孔)按批次确定跨 Step 目标。 普通钻带批次另核对组号和实际页面。组号 `0` 有效，缺失、非数字或切组失败均停止。影响层、检查表、还原及清理每个临时层前均复核，首次失页后不再向原页发送恢复命令。隔离站的固定命令序列不变。
- 两个入口都在打开 Step 前和配置检查表后、下发 `chklist_run` 前读取矩阵，复核所选层的钻孔属性。任一对应 `<层名>+++` 已存在时按不区分大小写的规则拦截，保留原层。原单位不明、切换后未回读到 mm 或读取工作层、影响层、显示层失败时，不执行清孔。
- 复用 `command_scope`，在 VOF 下检查命令状态。即使 `chklist_cupd` 或 `chklist_run` 失败，仍尽力还原编辑器、恢复并回读原单位、关闭已打开的检查表。只有已尝试 `chklist_run` 才复查矩阵，清理本次所选层对应且执行前不存在的 `<层名>+++`，删除后再次读取矩阵确认。其余新增层不动。最终矩阵检查与执行之间没有排他锁，操作期间应避免并发创建同名层。
- `chklist_run` 一次提交全部勾选层。非零时保留状态和回显，列出本次提交的工单、Step 及层名，提示可能已部分处理。未收到回复时标明结果未知。没有逐层回执，无法判定每一层已删除的数量。
- 单位、编辑器、检查表或临时层收尾失败时返回 `ok=False`，原因随主错误一并返回并保留在 `cleanup_notes`。检查表已返回成功时，明确提示哪些层已执行。断管后停止向该连接发送命令。失败不会撤销已执行的删除重孔。
- **`chklist_cupd` 的 `params` 必须整体再套一层括号**：`params=((pp_layer=…)(pp_delete=…)…(pp_remove_mark=Remove))`。少这层外层括号（V1.30/V1.31 的写法）会被 Genesis 判为参数串不合法，稳定返回 **`58010`**；补上外层括号后同一条命令返回 `0`（实机 19:57 验证：单括号 `58010`、双括号 `0`，与间隔时间无关）。

## 5. 前端

- 顶栏 `JOB` + `STEP` 下拉（切换即重读）+ 刷新；红线：按 Step 执行的窗体必须带 `STEP` 下拉。
- 卡片列出**全部钻孔层并逐层勾选**（统一复选框 + 制程指示条 + 层名 + 「参与检查 / 不参与」徽标），顶部有「全选 / 清空」与「已选 N / M 层」计数；点行任意位置切换。
- **默认全不勾**。打开即 `已选 0 / M 层`、主按钮禁用、状态行「请至少勾选一个钻孔层」。同一工单刷新或切换 Step 只保留用户已勾且仍存在的层。换料号时即使层名相同也清空勾选。
- 刷新失败、清孔失败或写入响应超时时，清空勾选并禁用执行按钮和快捷键。先核对现场，再手动刷新并重新选层。
- 底部「执行删除重孔」为主按钮；无钻孔层/上下文异常时禁用。
- `_PreviewDeleteDupHoleService` 供无 Genesis 环境的离屏回归（`XYTD_UI_PREVIEW=1`）。

## 6. 验证

- 2026-12-21，模拟工单和离屏窗口验证见[删除重孔单测](../tests/test_delete_dup_hole.py)、[窗口回归](../tests/test_delete_dup_hole_window.py)和[钻带前置测试](../tests/test_output_drl_preflight.py)。涵盖料号与目标切换、二次确认、浅深主题最小窗口、单位切换与恢复假成功、检查表准备期间新增同名层、非零状态、断管、收尾失败及中止后续导出。
- `tests/test_ui_smoke.py`：预览窗体层数、**默认 0 勾选（按钮禁用 + 刷新不补勾）**、勾一层后按钮才可用、全清禁用、点「取消」不下发、点「确认删除」只带勾选层跑通并回报。
- 实机只读核对：`2p43217a0/edit` 矩阵钻孔层 = `1.txt`、`f01`；`deletedup.LT.exe` 录制命令序列与本模块一致。
- **独立窗口写入仍待实机验收**。2026-12-20 的[钻带服务副本试验](output_drl.md#正式服务导出与失败保护)执行过清孔检查表，不能据此确认本次独立窗口、活动页校验和中断收尾通过。按[实机清单](release_checklist.md)使用授权的隔离副本复核。
- 实机已确认 58010 的成因：`params` 少一层外层括号 → `58010`；同一会话补上外层括号后同一条命令 → `0`（19:57 对照实验，两个检查表名都成立）。
