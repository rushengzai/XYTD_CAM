# 行为规格卡：槽孔尾数+1（Slot Add One V1.0）

- **需求来源**：需求采集器两次录制（`_20261213_181220` 与 `_20261213_182041`），`JOB=2p43217a0`、`STEP=edit`
- **旧流程**：`script_run,name=C:/genesis/AutoCAM.LT/SlotAddOne.LT.exe,env1=JOB=…,env2=STEP=…,params=SlotAddOne`（逻辑封闭在 exe 内，返回 `-1`），随后 12 条 `info / tools_tab_*` 指令由该 exe 回写刀具表
- **目标**：在 `钻孔处理` 分组内，按用户勾选的钻孔层，把**槽孔刀**（`shape=slot`）的 `drill_size` 末位 **+1 µm**
- **非目标**：不调用旧 LT exe、不改图形、不改 `finish_size`、不改圆孔刀、不处理 `slot_len`/槽长

---

## 1. 口径（由两次录制对比确定）

第二次录制（18:20）比第一次多出一把真实槽孔刀，刀具表回读为：

| 层 | 刀号 | shape | finish_size | drill_size |
| :--- | :--- | :--- | :--- | :--- |
| `f01` | 1 | `hole` | 200 | 200 |
| `f01` | 2 | `hole` | 0 | 2000 |
| `f01` | 3 | **`slot`** | **500** | **501** |

→ **槽孔刀的 `drill_size = finish_size + 1 µm`**，其余字段不变；圆孔刀 `drill_size` 未被动过。
录制中两层（`1.txt`、`f01`）均被 `tools_set …,slots=yes` 整层标记为槽孔层，但 `1.txt` 内只有圆孔刀、未被改尺寸 —— 因此**判据是单把刀的 `shape`，不是层的 `slots` 标志**。

| 参数 | 取值 |
| :--- | :--- |
| 作用对象 | 所选层内 `shape=slot` 且 `drill_size>0` 的刀 |
| 改写方式 | `drill_size + 1`（µm；500→501、2000→2001、2009→2010） |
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
2. **刀径撞车**：某槽孔刀 +1 后与同层任一已有刀径重复 → **整体中止，一层都不写**，消息列出层名 + 刀号 + 新旧尺寸。
3. `drill_size` 缺失或非正 → 同样中止。
4. 所选层均无 `shape=slot` 刀 → 失败并提示「未做任何改写」，不写空表。
5. `tools_tab_add` 属性含空白/逗号（无法安全写入命令串）、`type` 无映射 → 该层写入中止。
6. 写入过程按层顺序进行；某层失败时停止后续层，并在消息中说明「已完成的层」。
7. **写后复核**：逐层重读刀具表，`drill_size` 序列与计划不一致即判失败（不谎报成功）。

---

## 4. 零残留

- 只重建所选层的刀具表，不新建/不删除图层，不写属性，不保存料号。
- `metric_units()` 在 `finally` 还原原单位；还原失败计入失败消息。

---

## 5. 界面

- 头部：标题「槽孔尾数+1」+ `JOB` 徽章 + `STEP` 下拉 + 刷新。
- 左卡「钻孔层」：逐层复选框行（层名 + `槽孔 N` / `无槽孔刀` 徽标 + `N 把刀`），支持「只选槽孔层」「清空」。
- 右卡「刀具预览」：点层名即读取该层刀具，逐行显示 `#刀号 shape finish/drill µm`，槽孔刀显示 `→ 501 µm` 改动值，圆孔刀不显示箭头。
- 底部：`执行尾数 +1` / `关闭`（`Ctrl+Enter` 执行、`Esc` 关闭）；忙时全置灰。
- 执行成功后弹结果框（层数、改动刀数、逐刀 `旧 → 新`）并自动重读上下文刷新计数。

---

## 6. 测试要点

| 类型 | 用例 |
| :--- | :--- |
| 解析 | 刀具表列对齐、缺失列容错、`plated → plate` 映射 |
| 计划 | 只动 `slot`、`2009→2010`、撞车报冲突、`drill_size=0` 报错 |
| 写入 | `tools_tab_reset/add/set` 顺序与参数、`slots=yes`、原单位还原 |
| 原子性 | 任一层冲突 → 所有层表不变、无 `tools_tab_*` 调用 |
| 跳过 | 无槽孔刀层不计入写入 |
| 复核 | 写后不一致 / 属性不安全 / 类型未知 → 判失败 |
| 界面 | 默认只勾槽孔层、逐层勾选与预览切换、清空后按钮置灰 |

---

## 7. 实机验证待办

- 本机 `JOB=2p43217a0 / STEP=edit` 的 `f01` 已含 `slot 501`（旧 LT 已跑过），**再次执行会得到 502**，验证时需注意先用备份料号或接受顺延一位。
- 待验证项：`tools_set` 后 Genesis 是否会按 `finish_size` 重算 `drill_size`（若重算回 500，则需追加 `freeze=yes`，录制中旧 LT 未用该参数）。
