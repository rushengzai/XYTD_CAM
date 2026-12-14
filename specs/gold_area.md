# 行为规格卡：算金面积（Gold Area V1.3）

- **需求来源**：`C:\Users\Administrator\Desktop\算金面积`（需求采集器录制，2026-12-13 09:58:08 → 09:59:17，`JOB=2s41170a0-s`、`STEP=pnl`；原始 16 条指令，核心 14 条，折叠视图噪音 2 条 `zoom_area`/`set_group`）
- **目标**：一键获取当前整板「阻焊开窗露铜」的总面积（沉金/化金受镀面积），产出**单一数字**
- **非目标**：不折算金盐/金厚用量、不生成 `dist_map` 图层、不做批量/历史/导出

---

## 1. 面积口径（严格照实机录制参数）

| 参数 | 值 | 含义 |
| :--- | :--- | :--- |
| `layer1` / `mask1` | `gtl` / `ct` | 顶层线路 + 顶层阻焊开窗 |
| `layer2` / `mask2` | `gbl` / `cb` | 底层线路 + 底层阻焊开窗 |
| `mask_mode` | `or` | 正反面取并集（不重复计算） |
| `drills` | `yes` | 孔（含孔壁）计入面积 |
| `drills_source` | `matrix` | 孔径来源走矩阵 |
| `consider_rout` | `no` | 不扣铣槽 |
| `ignore_pth_no_pad` | `no` | 无焊盘 PTH 不忽略 |
| `thickness` | `0` | 只算面积，不按金厚折算 |
| `resolution_value` | `25.4` | 与录制一致（1 mil） |
| `x_boxes` / `y_boxes` | `3` / `3` | 与录制一致 |
| `area` | **`no`** | **整层统计**（`yes` 表示只算指定矩形，必须带 `x1/y1/x2/y2`） |
| `dist_map` | **`no`** | 零残留，不生成距离图（录制为 `yes`） |

- 录制中两次 `sel_cut_data`（`ct`、`cb` 各一次）判定为**操作习惯噪音**：`exposed_area` 由 `mask1/mask2` 直接取开窗，不消费当前选区，后端不调用该命令。
- **面积取值不靠 `area` 参数**：官方 Response 语法为 `ccccc ppppp`（面积 + 铜占比），命令执行完即回报，参数只需决定「算哪块、怎么算」。
- 输出换算：`area_dm2 = area_mm2 / 10000`。

---

## 2. 上下文与 STEP 语义

1. `load_context(step=None)`：
   - `resolve_context()` 取当前活动 `(job, step)`；`list_steps(job)` 与 `list_layers(job)`（单次 `DO_INFO -t matrix ... -d ROW`）。
   - **默认 Step 优先 `pnl`（整板）**：按大小写不敏感匹配 `STEPS_LIST` 并保留列表中的原始大小写名称（如 `PNL`）；`pnl` 存在则优先选用，否则退回当前活动 Step 并在界面标注「未找到整板 pnl，按当前 Step 计算」。
2. 顶栏 **STEP 下拉与刷新**（红线 8）：切换 Step 即清空旧结果并在就绪态按新 Step 重算；点击「刷新」进入忙态并重拉最新工单与 Step 下拉列表（同工单保留当前选中 Step，切换新工单自动切到新工单默认 Step）；若缺层或上下文未就绪，打开与刷新均只做卡片内提示，不再额外发起必败 RPC 或弹出模态报错框。
3. 计算前 `open_step(job, step)`；全程 `units=mm`（`metric_units()` 在 `finally` 还原 `inch`）。

---

## 3. 校验与拦截（fail-closed）

- `job` / `step` 为空、Step 不在 `STEPS_LIST` → 直接返回失败。
- **必需层缺任一层即拦截**：`gtl`、`ct`、`gbl`、`cb`，逐层校验存在性（`DO_INFO -t layer -e <job>/<step>/<layer> -d EXISTS`），缺失时返回 `缺少必需层：…`。
- **禁止自动回退 `gts`/`gbs`**：厂内 `gts`/`gbs` = 阻焊油墨，与 `ct`/`cb` 阻焊语义不同，回退会静默算错面积。

---

## 4. 零残留

1. 调用 `exposed_area` 前后各快照一次矩阵图层集合（`list_layers`）。
2. 若本次新增图层（Genesis 不受控地生成 `dist_map` 等），在 `finally` 内以 `delete_layers_quietly` 删除，删除清单写入 `GoldAreaResult.cleanup_notes` 并在界面状态行提示。
3. 不改动任何既有图层、不写属性、不保存料号。

---

## 5. 数值解析策略（不猜）

`parse_area_answer(text) -> (value_mm2, unit_hint)`：

1. **优先带标签**：匹配 `area`（大小写不敏感）之后出现的首个有限正数。
2. **官方二元响应**：文本恰好两个数值且第二个落在 `0~100`（铜占比）时，取**第一个**为面积。
3. **单值容忍**：全文恰好只有一个数值时采用。
4. **其余一律判失败**（出现 ≥3 个数值、或第二个数不是占比、或把参数回显当答案）——先把 `key=value` 回显片段剔除再扫描，避免把 `resolution_value=25.4` 当面积。
5. **单位**：默认按 `mm²`（调用期 `units=mm`）；若回显含 `cm2`/`dm2`/`inch2`/`sq` 提示则换算为 `mm²`。
6. 解析失败 → `ok=False`，`message="未从 Genesis 回显解析到面积数值，请核对 exposed_area 参数"`，并在 `raw_text` 回传原文（截断 400 字）供排障。

---

## 6. 界面

- 头部：logo + 标题「算金面积」+ `JOB` 徽章 + `STEP` 下拉 + 刷新。
- 主体单卡片：口径说明（一行小字）、**大号 `dm²` 数字（4 位小数）**、`mm²` 副值（2 位小数）、「复制结果」。
- 主显单位取 `dm²`（V1.2 起，与工程/报价口径一致），内部与契约仍以 `mm²` 为准（`area_mm2` 为真源）。
- 底部：`计算面积` / `关闭`（`Ctrl+Enter` 计算、`Esc` 关闭）；忙时全控件置灰、按钮文案切「计算中…」。
- 打开窗体即自动算一次；错误统一走 `show_error`（复制报错 / 打开日志目录）。

---

## 7. 测试要点

| 类型 | 用例 |
| :--- | :--- |
| 参数拼装 | `exposed_area` 14 个参数逐字与录制一致，仅 `dist_map` 改为 `no`；`area` 保持 `no` 且不带 `x1/y1/x2/y2` |
| 解析 | 标签式、官方 `面积 占比` 二元式、唯一数值、`0 0` 零面积、≥3 个数值与占比越界判失败、带 `cm2` 换算 |
| 守卫 | 缺 `ct`、缺 `cb` 分别拦截且消息含层名；Step 不存在拦截 |
| 上下文 | `pnl` 存在时优先；`pnl` 缺失时退回活动 Step |
| 零残留 | 新增图层被删除并记入 `cleanup_notes` |
| 界面 | `test_ui_smoke.py` 构造窗体、STEP 下拉存在、大数字控件存在、复制按钮可用 |

---

## 8. 实机验证记录

**2026-12-13 15:56 首次实机（V1.21 接入本机 Genesis 后）**：`exposed_area` 返回 **status=214001**，回显为空，`D:\XYTD_CAM\logs\xytd_cam_20261213.log` 有完整记录。

**根因（已在官方帮助库定位）**：`C:\genesis\e105\all\helps\line\editor` 第 275 条给出 `exposed_area` 完整参数表，其中

```
| area | yes - use the specified area (x1, y1, x2, y2)
       | no  - copper area for the whole layer
```

即 `area` 控制「算整层还是算指定矩形」，**不是**「是否输出面积值」；V1.21 误改为 `area=yes` 却没给 `x1/y1/x2/y2` → 参数非法 → `214001`。同一张表还写明：

```
| Response : Contains the total exposed value + the copper percentage.
|            Syntax : ccccc ppppp (ccccc - exposed area, ppppp - percentage)
```

面积本来就随 Response 返回，故 V1.1 撤回该改动，`area` 恢复录制值 `no`。

**参数表同时确认**（与录制一致，无需改动）：`layer1/mask1/layer2/mask2`、`mask_mode`、`edges`、`copper_thickness`、`drills`、`consider_rout`、`drills_source`、`drills_list`、`resolution`/`resolution_value`、`thickness`、`x_boxes`/`y_boxes`、`dist_map`、`f_type`、`out_file`/`out_layer`；`ignore_pth_no_pad` 虽未出现在帮助表，但在 `get.exe` 参数字符串表中确实存在（录制实测使用），保留。

**仍待确认**：`214001` 的官方文本定义未在任何本地文件中找到（`genesis_kb` 与帮助库均无错误码表），当前按「参数非法」处理；若后续拿到错误码手册再回填。

## 9. 实机通过记录（V1.1 / 源码级，2026-12-13 16:20）

**环境**：本机 Genesis 会话 `1@DESKTOP-7DO4V7D`，`JOB=2s41170a0-s`，`STEP` 含 `orig/edit/set/pnl`，`gtl/ct/gbl/cb` 齐备（矩阵 42 层）。

**连接方式**：源码不经打包，由 `gateway.exe … COM script_run,name=C:/Python38/python.exe,params=<探针>` 注入 Genesis 内部管道（`PipeTransport`），与生产链路同一条通道。

| 校验项 | 实测结果 |
| :--- | :--- |
| `exposed_area` 状态码 | **`0`**（V1.21 的 `214001` 已消失，`area=no` 修正生效） |
| 原始回显 | **`2004.56155 1.084`** —— 与官方语法 `ccccc ppppp`（面积 + 铜占比）完全一致 |
| 解析结果 | `2004.56155 mm²` = **`0.200456 dm²`**，`unit_hint=mm2` |
| 整板/单片比例 | `pnl` = 2004.56155 mm²，`edit` = 13.48279 mm²（≈148 拼，与整板拼数吻合） |
| 单位还原 | 调用前 `('m','m')` → 调用后 `('m','m')`，`restored=True` |
| 零残留 | 调用前后矩阵层数均 42，`layers_added=[]`、`layers_removed=[]`、`cleanup_notes=()` |
| 端到端 RPC | 主机编码 → `gateway` → 源码 `app_runner` → `GoldAreaService` → Genesis → 解码，`load_context` 与 `compute` 均 `ok=True`，`message` = `pnl 裸露铜面积 0.2005 dm²（2,004.56 mm²）` |

**结论**：解析规则在真实回显上直接命中二元格式（无需依赖标签分支）；`dist_map=no` 下 Genesis 不建层，零残留守卫无触发；`area=no` 为整板口径的正确取值。

**口径提醒**：`pnl` 与 `edit` 相差拼数倍，故默认定位整板 `pnl` 的设计是必要的；顶栏 `STEP` 切换后需提示当前计的是整板还是单片。
