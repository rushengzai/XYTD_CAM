# 行为规格卡：计算金面积（Gold Area）

2026-12-21 核对[面积服务](../src/xytd_cam/modules/gold_area.py)和[窗口](../src/xytd_cam/ui/gold_area_window.py)。当前版本见[工具清单](../README.md#工具清单)。

- **需求来源**：
  - 原始：`C:\Users\Administrator\Desktop\算金面积`（2026-12-13 09:58，JOB=`2s41170a0-s`、`STEP=pnl`）。
  - 口径纠正：`需求采集_对比_20261213_210925.zip`（21:09）指出 `dist_map=yes`；`需求采集_未命名需求_20261213_221819.zip`（22:16）给出「先把阻焊层填铜拍平，再以拍平层作 mask 跑 `exposed_area`」。
  - **填铜隔离要求（2026-12-13 22:44 采集包后）**：现场确认整板面积只能在拼板 Step 计算。双面示例中 CT、CB 的拍平层必须各跑一次 `sel_cut_data` 填实心铜。单面和 `1S` 顶面特例按第 3 节确定参与面。
- **目标**：一键给出 PNL 的「阻焊开窗露铜」总面积（沉金/化金受镀面积），产出**单一数字**。
- **非目标**：不折算金盐/金厚用量、不生成产物图层、不做批量/历史/导出、**绝不改动任何线路层图元**。

---

## 0. 只读红线（最高优先级，不得违反）

**GTL/GBL 线路层绝不可改动。仅对各参与面的临时阻焊拍平层填一次实心铜。**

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
- **图层操作要求**
  - `flatten_layer` 只读源层、新建 `<源层>-` 临时层，**不改源层**；
  - `sel_cut_data` 只在影响层=目标拍平层、`sel_all_feat` 只选中目标层的前提下发；
  - `exposed_area` 计算后可能生成距离图。仅清理本次登记并复核通过的辅助层，见第 4 节。
  - 显示/工作层切换只改视图状态，不改图元。
- **禁止**：`sel_delete`、`matrix_delete_row`，以及任何**未做上述隔离**的 transform/选区编辑命令。
- 事故现场证据：`edit/layers/gtl/features` mtime 停在 22:12:21，早于 22:30/22:31 的运行——
  说明改动只在 Genesis 内存、未写盘；用户当场**不要存盘、重开 Step** 即可恢复。

---

## 1. 面积口径

### 1.1 先「填铜」：flatten + sel_cut_data（作用层锁死）

以双面拼板的顶面为例，列出填铜关键命令。单面只执行对应的一套。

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
# 底面参与时同样处理 cb → cb-
# 收尾尝试恢复原工作层、显示层和影响层
```

- `flatten_layer` 把 `ct`/`cb` **拍平**成 `ct-`/`cb-`（现场称「填铜」第一步）；拍平层才是阻焊开窗的真实形状。
- **`sel_cut_data` 填实心铜**：把选中图元转成多边形/轮廓并连成实心铜。每个参与面执行一次，参数沿用 22:44 采集包。
- **隔离是硬要求**：`sel_cut_data` 前必须 `affected_layer` 只锁目标层 + `sel_clear_feat` + `sel_all_feat`
  （见第 0 节）；否则会拿界面残留的 GTL/GBL 选中集去切，重演改线路事故。

### 1.2 再跑 `exposed_area`（mask 用拍平层，自适应单/双面）

按第 3 节确定为双面计算时，命令如下。

```
COM exposed_area,layer1=gtl,mask1=ct-,layer2=gbl,mask2=cb-,mask_mode=or,
    drills=yes,consider_rout=no,ignore_pth_no_pad=no,drills_source=matrix,
    thickness=0,resolution_value=25.4,x_boxes=3,y_boxes=3,area=no,dist_map=yes
```

单面计算（含 `1S` 顶面特例）时使用 `layer1=<线路层>,mask1=<阻焊层>-`，`layer2=`、`mask2=` 留空，其余参数不变。下表中的层名仅示例双面情况。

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
| `dist_map` | **`yes`** | 与录制一致，辅助层清理边界见第 4 节 |

- **面积取值不靠 `area` 参数**：官方 Response 语法为 `ccccc ppppp`（面积 + 铜占比），命令执行完即回报。
- 输出换算：`area_dm2 = area_mm2 / 10000`。

---

## 2. 上下文与 STEP 语义

1. `load_context(step=None)`：`resolve_context()` 取当前活动 `(job, step)`，`list_steps(job)` 与 `list_layers(job)`。
2. **当前实现**优先按配置解析拼板角色（如 `pnl`、`panel`）。未匹配时沿用上下文解析结果，可能回退到活动 Step。窗口允许手选其他 Step。
3. **2026-12-21 已确认的工艺口径**：沿用仅 PNL 可作生产依据，其他 Step 结果待确认。服务校验 Step 存在，未强制限制拼板角色。窗口提示未找到拼板或可切换拼板时，需核对实际计算 Step。
4. 预检通过后打开指定 Step，回读确认单位为毫米后才开始拍平。结束时尝试恢复原单位。

---

## 3. 校验与拦截（fail-closed）

- `job` / `step` 为空、Step 不在 `STEPS_LIST` → 直接返回失败。
- **单/双面按配对校验**：有效面配对为 `(gtl, ct)` 与 `(gbl, cb)`（大小写不敏感匹配并保留矩阵原层名）。
  - **优先规则**：料号以 `1S` 开头（忽略大小写）且 `gtl/ct` 齐全时，只算顶面，即使矩阵保留底面全部或部分层。
  - 未命中优先规则时，双面配对齐全则算双面。仅一面齐全且另一面两层皆不存在时算单面。
  - 其余情况任一面有线路缺阻焊或有阻焊缺线路（如双面板缺 `cb`、单面板缺 `ct`）→ 返回 `缺少必需层：…`，杜绝漏算；
  - 四层全缺失：返回 `缺少必需层：gtl、ct、gbl、cb`，提示至少需 `gtl/ct` 或 `gbl/cb` 任一面齐备。
- **禁止自动回退 `gts`/`gbs`**：厂内 `gts`/`gbs` = 阻焊油墨，与 `ct`/`cb` 阻焊语义不同。
- `flatten_layer` 失败直接中止（面积口径会错）。

---

## 4. 辅助层清理与归属风险

1. 打开 Step 前检查参与面的拍平层（`ct-`、`cb-`）、填铜备份层（`ct-+++`、`cb-+++`）和距离图 `dist_map`。已占用即停止，忽略大小写。单面计算保留未参与面的同名层。
2. 每次拍平前再确认源层存在且拍平层名、备份层名空闲。命令成功后复读矩阵，只有目标层名称完全一致、唯一、上下文和面非空且类型为 `solder_mask` 或 `document` 才登记并进入填铜。目标无法确认时停止，保留归属不明的层。
3. 拍平后复查该面备份层名仍空闲。`sel_cut_data` 成功后确认拍平层属性未变，仅登记该次新增且名称完全匹配的 `<拍平层>+++`。要求上下文为 `misc` 或 `board`、类型为 `document` 或 `solder_mask`、面非空。备份不参与面积计算，不按后缀批量清理。
4. `exposed_area` 前复查距离图名仍空闲，前后复核已登记拍平层，发现缺失或元数据变化即停止。仅在命令成功后新增唯一 `dist_map` 且上下文、类型、面分别为 `misc/document/none` 时登记该距离图。其他新增层一律保留。
5. 收尾按登记清单逐项比对矩阵中的名称、上下文、类型和面，仅尝试删除完全相符的层。辅助层核对使用[严格矩阵读取](../src/xytd_cam/core/genesis_client.py)，缺失属性不可用默认值代替。删除前复读失败时跳过清理。删除命令均成功后复读矩阵，若仍有同名层则记录异常，不重试。变化或删除异常记录在 `GoldAreaResult.cleanup_notes`。中断时可能残留未确认的层，须先核对归属。矩阵元数据无法区分同名同属性的替换，计算期间避免并发编辑。

---

## 5. 数值解析策略（不猜）

`parse_area_answer(text) -> (value_mm2, unit_hint)`：

1. **带标签**。全文仅有一个 `Area`、`Total Area` 或 `Exposed Area` 标签及对应的正数，大小写不敏感。
2. **官方二元响应**。无标签，空白分隔面积和铜占比。面积非负，占比在 0 到 100 之间，`0 0` 有效。
3. **无标签单值**。接受一个非负面积。各形式均支持小数点、科学计数和每三位一组的英文千分位。模拟回显 `Area = 1,234.56 mm²` 解析为 1234.56 mm²。
4. **整条回显必须匹配**。重复标签、分组错误、参数回显、残余文字、额外数值、换算溢出或数值非有限时拒绝给出面积。
5. **单位**。默认 `mm²`（调用期 `units=mm`）。先识别单位再扫描数字，兼容前置、括号和后缀形式，`cm²`、`cm2` 与 `cm^2` 等价。识别到互相冲突的单位或不支持的平方单位时停止解析。2026-12-21 [模拟回显测试](../tests/test_gold_area.py)中 `Area (cm²): 12.5`、`Area cm² = 12.5` 和 `Area = 12.5 cm²` 均换算为 1,250 mm²，现场回显仍待验证。
6. 解析失败 → `ok=False`，`raw_text` 回传原文（截断 400 字）供排障。

---

## 6. 界面

- 头部：标题「计算金面积」+ `JOB` 徽章 + `STEP` 下拉 + 刷新。
- 主体显示参与面、Step 提示和口径说明，主值为 `dm²`（4 位小数），副值为 `mm²`（2 位小数），支持「复制结果」。
- 底部：`计算面积` / `关闭`（`Ctrl+Enter` 计算、`Esc` 关闭）；忙时全控件置灰。
- 打开窗体、切换 Step 或刷新后，上下文就绪即自动计算。缺层时先提示补齐。

---

## 7. 测试要点

| 类型 | 用例 |
| :--- | :--- |
| 参数拼装 | `mask1=ct-` / `mask2=cb-`、`dist_map=yes`、`area=no` 且不带 `x1/y1/x2/y2`、其余参数与录制逐字一致 |
| **填铜与隔离** | 每个参与面执行一次 `sel_cut_data`。填铜前仅影响该面的拍平层，先清选再全选，操作后清选并解除影响。单面仅一次，双面两次 |
| 填铜失败中止 | `sel_cut_data` 返回非零 → 直接失败，不继续发 `exposed_area`（避免错误口径面积） |
| 填铜顺序 | 参与面的 `flatten_layer` 与 `sel_cut_data` 均在 `exposed_area` 之前 |
| 辅助层清理 | 同名层拦截、第二面出现冲突、拍平回执成功但目标缺失或类型异常、仅清理参与面本次登记的备份、保留无关新增层与变化层、删除后复查残留 |
| 解析 | 标签式、官方二元式、单值、`0 0`、千分位与面积单位换算，拒绝重复标签、错误分组、占比越界和溢出 |
| 守卫 | `1S` 顶面齐全时忽略底面；其余半边缺层拦截且不发编辑命令；Step 不存在拦截 |
| 上下文 | `pnl` 存在时优先；`pnl` 缺失退回活动 Step |
| 界面 | 拼板优先、参与面提示、未就绪状态、面积显示与复制按钮 |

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
- 在隔离副本确认拍平层、填铜备份层和距离图的生成时机、命名及矩阵属性，核对现场千分位、单位和占比回显。用同名层场景验证未修改已有层。
