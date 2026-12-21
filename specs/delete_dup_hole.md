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
| 5 | `chklist_single,show=no,action=valor_dfm_nfpr` | 载入 DFM 检查表（不弹窗）；**异步开窗**，动作注册前 `chklist_cupd` 会 58010 |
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

- **不可撤销**：重复孔图元被删除后无回退通道，窗体在执行前弹二次确认，默认按钮为「否」。
- 执行前校验工单、Step 与勾选层。即使由钻带导出批量调用，每次仍重新读取矩阵，复核所选层的钻孔属性。任一对应 `<层名>+++` 已存在时按不区分大小写的规则拦截，保留原层。打开 Step 后若 `get_units` 失败、单位不明或读取工作层、影响层、显示层时出错，停止执行。
- 复用 `command_scope`，在 VOF 下检查命令状态。检查表载入成功后，即使 `chklist_cupd` 或 `chklist_run` 失败，仍尽力还原编辑器和单位、关闭检查表。只有已尝试 `chklist_run` 才复查矩阵，清理本次所选层对应且执行前不存在的 `<层名>+++`，删除后再次读取矩阵确认。其余新增层不动。需避免其他操作在执行期间创建同名层。
- `chklist_run` 非零时保留状态和回显。单位、编辑器、检查表或临时层收尾失败会返回 `ok=False`，原因随主错误一并返回，并保留在 `cleanup_notes`。断管后停止向该连接发送命令，提示需核对的现场状态。失败不会撤销已执行的删除重孔。
- **`chklist_cupd` 的 `params` 必须整体再套一层括号**：`params=((pp_layer=…)(pp_delete=…)…(pp_remove_mark=Remove))`。少这层外层括号（V1.30/V1.31 的写法）会被 Genesis 判为参数串不合法，稳定返回 **`58010`**；补上外层括号后同一条命令返回 `0`（实机 19:57 验证：单括号 `58010`、双括号 `0`，与间隔时间无关）。

## 5. 前端

- 顶栏 `JOB` + `STEP` 下拉（切换即重读）+ 刷新；红线：按 Step 执行的窗体必须带 `STEP` 下拉。
- 卡片列出**全部钻孔层并逐层勾选**（统一复选框 + 制程指示条 + `drill` 徽标 + 「参与检查 / 不参与」），顶部有「全选 / 清空」与「已选 N / M 层」计数；点行任意位置切换。
- **默认全不勾**：打开即 `已选 0 / M 层`、主按钮禁用、状态行「请至少勾选一个钻孔层（共 M 层）」；刷新或切换 STEP 只保留用户已勾且仍存在的层，**不会自动补勾**新出现的层（V1.33）。零勾选时按钮不可点，`_on_run` 另有兜底提示。
- 底部「执行删除重孔」为主按钮；无钻孔层/上下文异常时禁用。
- `_PreviewDeleteDupHoleService` 供无 Genesis 环境的离屏回归（`XYTD_UI_PREVIEW=1`）。

## 6. 验证

- 2026-12-19 源码模拟验证见 [删除重孔单测](../tests/test_delete_dup_hole.py)，涵盖层筛选、命令顺序、参数串外层括号、同名层冲突、临时层归属、非零状态、断管和收尾失败。
- `tests/test_ui_smoke.py`：预览窗体层数、**默认 0 勾选（按钮禁用 + 刷新不补勾）**、勾一层后按钮才可用、全清禁用、确认「否」不下发、确认「是」只带勾选层跑通并回报。
- 实机只读核对：`2p43217a0/edit` 矩阵钻孔层 = `1.txt`、`f01`；`deletedup.LT.exe` 录制命令序列与本模块一致。
- **写入实机尚未执行**（会真实删除重复孔），需用户指定可随意改的料号。
- 实机已确认 58010 的成因：`params` 少一层外层括号 → `58010`；同一会话补上外层括号后同一条命令 → `0`（19:57 对照实验，两个检查表名都成立）。
