# 行为规格卡：槽孔+2

- **需求来源**：需求采集器两次录制（`_20261213_181220` 与 `_20261213_182041`），`JOB=2p43217a0`、`STEP=edit`
- **旧流程**：`script_run,name=C:/genesis/AutoCAM.LT/SlotAddOne.LT.exe,env1=JOB=…,env2=STEP=…,params=SlotAddOne`（逻辑封闭在 exe 内，返回 `-1`），随后 12 条 `info / tools_tab_*` 指令由该 exe 回写刀具表
- **目标**：在 `钻孔处理` 分组内，按用户勾选的钻孔层，把**槽孔刀**（`shape=slot`）的 `drill_size` 增加 **2 µm**
- **非目标**：不调用旧 LT exe、不改图形、不改 `finish_size`、不改圆孔刀、不处理 `slot_len`/槽长

---

## 1. 原始录制与当前规则

第二次录制（18:20）比第一次多出一把真实槽孔刀，刀具表回读为：

| 层 | 刀号 | shape | finish_size | drill_size |
| :--- | :--- | :--- | :--- | :--- |
| `f01` | 1 | `hole` | 200 | 200 |
| `f01` | 2 | `hole` | 0 | 2000 |
| `f01` | 3 | **`slot`** | **500** | **501** |

以上为旧流程的录制结果。当前功能每次在现有 `drill_size` 上增加 2 µm，保持 `finish_size` 和圆孔刀不变。
录制中两层（`1.txt`、`f01`）均被 `tools_set …,slots=yes` 整层标记为槽孔层，但 `1.txt` 内只有圆孔刀、未被改尺寸 —— 因此**判据是单把刀的 `shape`，不是层的 `slots` 标志**。

| 参数 | 取值 |
| :--- | :--- |
| 作用对象 | 所选层内 `shape=slot` 且 `drill_size>0` 的刀 |
| 改写方式 | `drill_size + 2`（µm；500→502、2000→2002、2009→2011） |
| 保留字段 | `shape`、`type`、`type2`、`min_tol`、`max_tol`、`bit`、`user_des`、`finish_size`、`slot_len` |
| 层写入 | `tools_tab_reset` → 逐刀 `tools_tab_add` → `tools_set(layer, thickness=0, slots=yes, user_params="")` |

`tools_tab_add` 的 `type` 只认 `plate/nplate/via`（官方帮助第 291 条），而刀具表 info 回显为 `plated` 一类，映射表见 `modules/slot_add_one.py::_TYPE_PARAM`；未知取值一律 fail-closed。

---

## 2. 上下文与层选取

1. `load_context(step=None)`：`resolve_context()` 取当前 `(job, step)`，`list_steps()` + `list_layers()`（走矩阵 `ROW`）。
2. **只列钻孔层**（`layer_type == "drill"`），逐层读刀具表（`info -t layer -e <job>/<step>/<layer> -d TOOL -o break_sr`），统计 `tool_count` 与 `slot_count`。
   - **识别口径只看矩阵 `gROWlayer_type`，不看层名**：现场钻孔层的层名可以是任意名字（实机 `2p43217a0/edit` 的钻孔层是 `1.txt` 与 `f01`），矩阵里它们的 `layer_type` 都是 `drill`（`gROWlayer_base_type` 亦为 `drill`）；反之 `gko`/`gko-h` 这类层名带 `gko` 但是 `document`，**不可按名字前缀判断**。
3. **默认勾选含槽孔刀的层**（`default_layers`）；无槽孔刀的层默认不勾，但仍可手动勾选（执行时按「跳过」处理，不写表）。
4. 顶栏 STEP 下拉切换即整表重读（红线：按 Step 执行的窗体必须带 `STEP` 下拉）。

---

## 3. 校验与拦截（fail-closed，先全量校验再写）

1. `job/step` 为空、Step 不在 `STEPS_LIST`、所选层不是钻孔层 → 直接失败。
2. **刀径撞车**：某槽孔刀增加 2 µm 后与同层任一已有刀径重复 → **整体中止，一层都不写**，消息列出层名 + 刀号 + 新旧尺寸。
3. `drill_size` 缺失或非正 → 同样中止。
4. 所选层均无 `shape=slot` 刀 → 失败并提示「未做任何改写」，不写空表。
5. 在首层写入前校验所选层的刀具属性。窗口用现有 RPC 的可选关键字参数 `preview` 传入所选层刀表。执行器重读后按行核对预览，若刀型或尺寸变化则整批停止。原有 `apply(request)` 调用仍可用。
6. **逐层复核**。每层 `tools_set` 后立即重读，核对行数、行序、`shape`、`finish_size` 和 `drill_size`。刀号按表中行序计数。两列尺寸须为非负整数 µm，允许 `502.0`，缺列、缺值或 `502.6` 等小数不能靠补零或取整通过。复核失败时停止后续层，提示已下发写入的层，不自动重试或回滚。
7. **刷新复核**。写入请求返回后，工作台另发只读 `load_context(step)` 请求，核对工单、Step、写入层和各刀实际尺寸。比较的是本次的 `drill_size`，界面箭头是再次执行时的预期值。

---

## 4. 零残留

- 只重建所选层的刀具表，不新建/不删除图层，不写属性，不保存料号。
- `metric_units()` 在 `finally` 还原原单位；还原失败计入失败消息。

---

## 5. 界面

- 头部：标题「槽孔+2」+ `JOB` 徽章 + `STEP` 下拉 + 刷新。
- 左卡「钻孔层」：逐层复选框行（层名 + `槽孔 N` / `无槽孔刀` 徽标 + `N 把刀`），支持「只选槽孔层」「清空」。
- 右卡「刀具预览」：点层名即读取该层刀具，逐行显示 `#刀号 shape finish/drill µm`，槽孔刀显示 `→ 502 µm` 改动值，圆孔刀不显示箭头。
- 底部：`执行槽孔+2` / `关闭`（`Ctrl+Enter` 执行、`Esc` 关闭）；忙时全置灰。
- 读取失败的层标记为「读取失败」。两次复核通过后刷新预览、显示完成结果。写入结果无法确认时先核对 Genesis 刀具表，切勿直接重复执行。
- 在[应用日志](../src/xytd_cam/core/logging_utils.py) `xytd_cam_YYYYMMDD.log` 中搜索「槽孔+2」，按工单、Step、层、刀序查看写后及刷新复核记录。保留故障时间、提示框和同层 Drill Size 截图，分别核实写入后、刷新后及随后操作后的值。

---

## 6. 测试要点

| 类型 | 用例 |
| :--- | :--- |
| 解析 | 刀具表列对齐、缺失列容错、`plated → plate` 映射 |
| 计划 | 只动 `slot`、`2009→2011`、撞车报冲突、`drill_size=0` 报错 |
| 写入 | `tools_tab_reset/add/set` 顺序与参数、`slots=yes`、原单位还原 |
| 原子性 | 任一层冲突 → 所有层表不变、无 `tools_tab_*` 调用 |
| 跳过 | 无槽孔刀层不计入写入 |
| 复核 | 预览过期、刀型变化、尺寸缺失或取整掩盖偏差、刷新后值恢复、工单或 Step 错位均不能提示成功 |
| 界面 | 默认只勾槽孔层、逐层勾选与预览切换、清空后按钮置灰 |

---

## 7. 实机验证待办

- 2026-12-19 复核范围为槽孔+2 源码与模拟刀具表。另一台电脑报告成功后 Drill Size 与预期不符，实际数值和原因待现场核实。
- 在获授权的备份料号上单次验证。例如已有刀径 501 µm，本次期望 503 µm。对照两次复核日志和 Genesis 同工单、同 Step、同层的刀具表，确认切换 Step 后是否保持。当前不改变 `tools_set` 参数。
