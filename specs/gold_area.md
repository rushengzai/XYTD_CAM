# 行为规格卡：沉镀金面积计算（Gold Area V1.11）

- **需求来源**：
  - 原始：`C:\Users\Administrator\Desktop\算金面积`（2026-12-13 09:58，JOB=`2s41170a0-s`、`STEP=pnl`）。
  - 口径纠正：`需求采集_对比_20261213_210925.zip`（21:09）指出 `dist_map=yes`；`需求采集_未命名需求_20261213_221819.zip`（22:16）给出「先把阻焊层填铜拍平，再以拍平层作 mask 跑 `exposed_area`」。
  - **填铜隔离定稿（现行，2026-12-13 22:44 采集包后）**：现场确认 **只能在 PNL 里算**，**CT/CB 必须各跑一次 `sel_cut_data` 填实心铜**（不填铜面积不对），且 **GTL/GBL 线路层绝不可改动**。解法不是禁用命令，而是在发 `sel_cut_data` 前把影响层/选中集严格锁定到目标拍平层（详见第 0 节）。
- **目标**：一键给出 PNL 的「阻焊开窗露铜」总面积（沉金/化金受镀面积），产出**单一数字**。
- **非目标**：不折算金盐/金厚用量、不生成产物图层、不做批量/历史/导出、**绝不改动任何线路层图元**。

---

## 0. 只读红线（最高优先级，不得违反）

**GTL/GBL 线路层绝不可改动；CT/CB 的临时拍平层必须各填一次实心铜。**

- **事故根因（V1.45，22:30/22:31）**：录制里两条 `sel_cut_data` 被照抄进程序，但它帮助明确写
  `Description : Transforms selected features to polygones / contours`——作用于**当前选中集**。
  事故版在 `flatten → work_layer=ct-/cb-` 后**直接**发 `sel_cut_data`，没隔离选中集；界面上残留的
  GTL/GBL 选中项被一起转成多边形，改了线路。现场 09:38 的安全日志则显示填铜前多一步
  `sel_design2rout`，差别就在这里。
- **现行解法（V1.47）**：不禁用命令，而是**在发 `sel_cut_data` 前把作用集严格锁定到目标拍平层**：
  `affected_layer(affected=no,mode=all)` → `affected_layer(affected=yes,mode=single,name=<ct-/cb->)` →
  `sel_clear_feat` → `sel_all_feat` → `sel_cut_data` → `sel_clear_feat` +
  `affected_layer(affected=no,mode=all)` 复位。Genesis 帮助明确 `sel_clear_feat` / `sel_all_feat`
  作用于「**all the affected layers**」，因此影响层锁死为目标层后，GTL/GBL 既不会被选中、
  也不会被转成多边形。
- **程序允许发的命令**：`get_units` / `units` / `display_layer` / `work_layer` / `flatten_layer` /
  `affected_layer` / `sel_clear_feat` / `sel_all_feat` / `sel_cut_data` / `exposed_area` / `delete_layer`。
  - `flatten_layer` 只读源层、新建 `<源层>-` 临时层，**不改源层**；
  - `sel_cut_data` 只在影响层=目标拍平层、`sel_all_feat` 只选中目标层的前提下发；
  - `exposed_area` 只读计算；`delete_layer` 只删本次新增/上次残留的临时层；
  - 显示/工作层切换只改视图状态，不改图元。
- **禁止**：`sel_delete`、`matrix_delete_row`，以及任何**未做上述隔离**的 transform/选区编辑命令。
- 事故现场证据：`edit/layers/gtl/features` mtime 停在 22:12:21，早于 22:30/22:31 的运行——
  说明改动只在 Genesis 内存、未写盘；用户当场**不要存盘、重开 Step** 即可恢复。

---

## 1. 面积口径

### 1.1 先「填铜」：flatten + sel_cut_data（作用层锁死）

在 PNL 里对 ct、cb 各执行一遍（现场 22:44 采集包口径，已加隔离）：

```
display_layer,name=ct,display=yes,number=1
work_layer,name=ct
flatten_layer,source_layer=ct,target_layer=ct-,selective=no
display_layer,name=ct,display=no,number=1
display_layer,name=ct-,display=yes,number=1
work_layer,name=ct-
# ---- 填铜：把选中/影响集锁死到 ct-，绝不碰 GTL/GBL ----
affected_layer,affected=no,mode=all
affected_layer,affected=yes,mode=single,name=ct-
sel_clear_feat
sel_all_feat
sel_cut_data,det_tol=25.4,con_tol=25.4,rad_tol=2.54,filter_overlaps=no,
    delete_doubles=no,use_order=yes,ignore_width=yes,ignore_holes=none,
    start_positive=yes,polarity_of_touching=same
sel_clear_feat
affected_layer,affected=no,mode=all
# cb 层同样一遍 → cb-
# 最后切回 gtl 作工作层
```

- `flatten_layer` 把 `ct`/`cb` **拍平**成 `ct-`/`cb-`（现场称「填铜」第一步）；拍平层才是阻焊开窗的真实形状。
- **`sel_cut_data` 填实心铜**：把选中图元转成多边形/轮廓并连成实心铜。CT、CB **各一次**，
  参数逐字照 22:44 采集包。**不填铜面积口径不对**。
- **隔离是硬要求**：`sel_cut_data` 前必须 `affected_layer` 只锁目标层 + `sel_clear_feat` + `sel_all_feat`
  （见第 0 节）；否则会拿界面残留的 GTL/GBL 选中集去切，重演改线路事故。
- 上次手工跑残留的 `ct-`/`cb-` 先删除再 flatten，避免用旧数据算面积。

### 1.2 再跑 `exposed_area`（mask 用拍平层，自适应单/双面）

双面板（`gtl+ct` 与 `gbl+cb` 均存在）：

```
COM exposed_area,layer1=gtl,mask1=ct-,layer2=gbl,mask2=cb-,mask_mode=or,
    drills=yes,consider_rout=no,ignore_pth_no_pad=no,drills_source=matrix,
    thickness=0,resolution_value=25.4,x_boxes=3,y_boxes=3,area=no,dist_map=yes
```

单面板（仅存在 `gtl+ct` 或仅存在 `gbl+cb`）：只对实际存在的阻焊层执行一次隔离拍平与填铜，主面填入 `layer1=<线路层>,mask1=<阻焊层>-`，`layer2=`、`mask2=` 留空，其余参数不变。

| 参数 | 值 | 含义 |
| :--- | :--- | :--- |
| `layer1` / `mask1` | `gtl` / **`ct-`** | 顶层线路 + **拍平后**的顶层阻焊开窗 |
| `layer2` / `mask2` | `gbl` / **`cb-`** | 底层线路 + **拍平后**的底层阻焊开窗 |
| `mask_mode` | `or` | 正反面取并集（不重复计算） |
| `drills` | `yes` | 孔（含孔壁）计入面积 |
| `drills_source` | `matrix` | 孔径来源走矩阵 |
| `consider_rout` | `no` | 不扣铣槽 |
| `ignore_pth_no_pad` | `no` | 无焊盘 PTH 不忽略 |
| `thickness` | `0` | 只算面积，不按金厚折算 |
| `resolution_value` | `25.4` | 与录制一致（1 mil） |
| `x_boxes` / `y_boxes` | `3` / `3` | 与录制一致 |
| `area` | **`no`** | 整层统计；`yes` 表示只算指定矩形（须带 `x1/y1/x2/y2`，实机曾因此返回 214001） |
| `dist_map` | **`yes`** | 与录制一致；生成的辅助层在面积回报后立即删除 |

- **面积取值不靠 `area` 参数**：官方 Response 语法为 `ccccc ppppp`（面积 + 铜占比），命令执行完即回报。
- 输出换算：`area_dm2 = area_mm2 / 10000`。

---

## 2. 上下文与 STEP 语义

1. `load_context(step=None)`：`resolve_context()` 取当前活动 `(job, step)`，`list_steps(job)` 与 `list_layers(job)`。
2. **默认 Step 优先 `pnl`**：现场确认只能在 PNL 里算（EDIT 结果不对）。`pnl` 存在则用它，否则退回当前活动 Step；顶栏保留 STEP 下拉可切。
3. 顶栏提示行区分当前口径：`当前按 PNL 计算：先填铜 ct→ct-、cb→cb- 再取面积（不改线路层）` / `当前按 <step> 计算（料号含 PNL，可切换）`。
4. 计算前 `open_step(job, step)`；全程 `units=mm`（`metric_units()` 在 `finally` 还原）。

---

## 3. 校验与拦截（fail-closed）

- `job` / `step` 为空、Step 不在 `STEPS_LIST` → 直接返回失败。
- **单/双面按配对校验**：有效面配对为 `(gtl, ct)` 与 `(gbl, cb)`（大小写不敏感匹配并保留矩阵原层名）。
  - 双面齐全：按双面口径计算；
  - 仅单面齐全且另一面两层皆不存在：按单面口径计算；
  - 料号以 `1S` 开头（忽略大小写）且 `gtl/ct` 齐全时，优先只算顶面，即使矩阵保留 `gbl` 或 `gbl/cb`；
  - 其余情况任一面有线路缺阻焊或有阻焊缺线路（如双面板缺 `cb`、单面板缺 `ct`）→ 返回 `缺少必需层：…`，杜绝漏算；
  - 四层全缺失：返回 `缺少必需层：gtl、ct、gbl、cb`，提示至少需 `gtl/ct` 或 `gbl/cb` 任一面齐备。
- **禁止自动回退 `gts`/`gbs`**：厂内 `gts`/`gbs` = 阻焊油墨，与 `ct`/`cb` 阻焊语义不同。
- `flatten_layer` 失败直接中止（面积口径会错）。

---

## 4. 零残留：面积出来后删辅助层

1. 调用前快照矩阵图层集合；调用后在 `finally` 对比。
2. 本次新增的 `ct-`、`cb-`、`dist_map` 图层一律用 `delete_layers_quietly` 删除（VOF/VON 包住），删除清单写入 `GoldAreaResult.cleanup_notes` 并在界面状态行提示。
3. 上次残留的 `ct-`/`cb-` 在填铜前先删并从基线移除，保证本次生成的同名层也会被清理。
4. 既有图层一律不动、不写属性、不保存料号；**不执行录制的 `sel_delete` / `matrix_delete_row`**（会误删既有数据，用更安全的删层封装替代）。

---

## 5. 数值解析策略（不猜）

`parse_area_answer(text) -> (value_mm2, unit_hint)`：

1. **优先带标签**：匹配 `area`（大小写不敏感）之后出现的首个有限正数。
2. **官方二元响应**：文本恰好两个数值且第二个落在 `0~100`（铜占比）时，取第一个为面积。
3. **单值容忍**：全文恰好只有一个数值时采用。
4. **其余一律判失败**（≥3 个数值、第二个数不是占比、把参数回显当答案）——先剔除 `key=value` 片段再扫描。
5. **单位**。默认 `mm²`（调用期 `units=mm`）。先识别单位再扫描数字，兼容前置、括号和后缀形式，`cm²`、`cm2` 与 `cm^2` 等价。识别到互相冲突的单位或不支持的平方单位时停止解析。2026-12-21 [模拟回显测试](../tests/test_gold_area.py)中 `Area (cm²): 12.5`、`Area cm² = 12.5` 和 `Area = 12.5 cm²` 均换算为 1,250 mm²，现场回显仍待验证。
6. 解析失败 → `ok=False`，`raw_text` 回传原文（截断 400 字）供排障。

---

## 6. 界面

- 头部：标题「沉镀金面积计算」+ `JOB` 徽章 + `STEP` 下拉 + 刷新。
- 主体单卡片：口径说明（写明**只能在 PNL、只读不改线路**）、Step 提示行、**大号 `dm²`（4 位小数）**、`mm²` 副值（2 位小数）、「复制结果」。
- 底部：`计算面积` / `关闭`（`Ctrl+Enter` 计算、`Esc` 关闭）；忙时全控件置灰。
- 打开窗体即自动算一次；错误统一走 `show_error`。

---

## 7. 测试要点

| 类型 | 用例 |
| :--- | :--- |
| 参数拼装 | `mask1=ct-` / `mask2=cb-`、`dist_map=yes`、`area=no` 且不带 `x1/y1/x2/y2`、其余参数与录制逐字一致 |
| **填铜+隔离红线** | `sel_cut_data` 恰好 2 次、参数逐字等于采集包；每次前都有 `affected_layer(no,all)`+`affected_layer(yes,single,target)`+`sel_clear_feat`+`sel_all_feat`，且 `sel_all_feat` 紧邻其前；紧随其后 `sel_clear_feat`+`affected_layer(no,all)` 复位；任何 `affected=yes` 目标只能是 ct-/cb-，GTL/GBL 从不进选中集；回显注明「GTL/GBL 未选中、未改动」 |
| 填铜失败中止 | `sel_cut_data` 返回非零 → 直接失败，不继续发 `exposed_area`（避免错误口径面积） |
| 填铜顺序 | 两次 `flatten_layer(ct→ct-, cb→cb-)` 与两次 `sel_cut_data` 均在 `exposed_area` 之前 |
| 辅助层清理 | `ct-`/`cb-`/`dist_map` 在回报后删除并写入 `cleanup_notes`；上次残留的 `ct-` 先删再生成 |
| 解析 | 标签式、官方 `面积 占比` 二元式、唯一数值、`0 0` 零面积、≥3 个数值与占比越界判失败、带 `cm2` 换算 |
| 守卫 | `1S` 顶面齐全时忽略底面；其余半边缺层拦截且不发编辑命令；Step 不存在拦截 |
| 上下文 | `pnl` 存在时优先；`pnl` 缺失退回活动 Step |
| 界面 | 构造窗体、默认 Step=`pnl`、提示含「填铜」「不改线路层」、大数字与复制按钮就位 |

---

## 8. 历史实机记录

- **2026-12-13 15:56**：`area=yes` 且未给矩形 → `exposed_area` 返回 `214001`。根因：`area` 控制「算整层还是算指定矩形」，已恢复 `no`。
- **2026-12-13 16:20**：`pnl` 回显 `2004.56155 1.084`（= 0.2005 dm²）、`edit` = 13.48 mm²（约 148 拼）；`dist_map=no` 时零新增层。旧口径（`mask1=ct`、`dist_map=no`），仅存档。
- **2026-12-13 22:30/22:31**：V1.45 实机在 pnl/edit 各跑一次，命令都返回 status=0，但用户报告 GTL/GBL 线路被改。根因锁定为 `sel_cut_data`（会转选中图元为多边形）**未隔离选中集**。22:12:21 的 `gtl/features` 改动早于运行、未写盘；现场不存盘即可恢复。V1.46 临时一刀切移除该命令并锁定 PNL。
- **2026-12-13 22:44**：用户新采集包（仅一条 `sel_cut_data`，全参数）明确 CT/CB **都要填铜**才对；对比 09:38 安全日志（`flatten → work_layer → sel_design2rout → sel_cut_data`）与 22:30 事故日志（缺隔离），确认正解是**加回命令但把作用集锁死到目标拍平层**。V1.47 用 `affected_layer` + `sel_clear_feat` + `sel_all_feat` 实现隔离。

---

## 9. 待实机确认

- V1.47 隔离口径（PNL + flatten 拍平 + 锁目标层填铜 + `ct-`/`cb-` mask）的面积数值与现场手工值是否一致。
- 实机确认填铜只改 CT/CB 临时层、GTL/GBL 线路完好（不存盘重开 Step 可复核）。
- `flatten_layer` 生成层的命名是否恒为 `<源层>-`；若现场另有命名规则需调整 `MASK_SUFFIX`。
