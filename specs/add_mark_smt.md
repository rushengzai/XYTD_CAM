# 加 MARK/SMT（`add_mark_smt`）行为规格

> 基于 `C:\Users\Administrator\Desktop\需求采集_一键加MARK点和SMT孔_20261208_145850` 录制操作，并结合本机 `C:\genesis\fw\jobs\mb\steps\set` 标准模板图层数据核验确认。

## 1. 功能定位与核心规则

1. **适用对象**：默认面向 `set` Step，在板四角自动生成 4 组 **SMT 定位孔 + 光学 MARK 点**（可选附带 `SMT` / `M` 字符标注）。
2. **精确坐标生成**：不依赖板外预先放置图形；直接读取当前 Step 的 `PROF_LIMITS`（毫米）按四角精确计算中心坐标，消除人工拖拽误差。
3. **内置标准符号**：全部采用 Genesis 标准内置圆盘与圆环符号（`r...` / `donut_r...`），图形与 `mb` 模板 100% 等效，且不依赖 `mb` 私有符号库（`mjk`、`mk-1`）。
4. **工艺边方向**：
   - `left_right`（默认，左右工艺边）：4 个 SMT 孔位于四角内缩 `(edge_x, edge_y)`；4 个 MARK 点紧贴左右边沿 **Y 方向** 位于 SMT 孔内侧 `mark_spacing_mm` 处；右下角 MARK 点再沿 `+Y` 额外偏移 `asymmetric_offset_mm` 做防呆。
   - `top_bottom`（上下工艺边）：4 个 SMT 孔位于四角内缩 `(edge_x, edge_y)`；4 个 MARK 点紧贴上下边沿 **X 方向** 位于 SMT 孔内侧 `mark_spacing_mm` 处；右下角 MARK 点再沿 `-X` 额外偏移 `asymmetric_offset_mm` 做防呆。
5. **目标层严格匹配策略**：
   - 仅写入当前料号矩阵中**实际存在**的目标层，缺失层自动跳过并在界面与结果中列出，不报错、不擅自建层。
   - 顶/底原稿线路层**严格只匹配 `t`、`b`**，不自动回退写入 `gtl`/`gbl`。
   - 钻孔层优先匹配 `f01`，若 `f01` 不存在则回退匹配矩阵中首个 `layer_type == "drill"` 的层。
6. **非 `set` 防护与重复执行**：
   - 当前 Step 名称不等于 `set`（忽略大小写）时，前端弹窗展示琥珀色警示条，要求用户手动勾选确认后才允许执行。
   - 本模块直接追加图元；如需调整参数，在 Genesis 中撤销（Undo）后重新执行即可。

## 2. 9 大标准目标层与公制 Symbol 规格（`units=mm` 下单位为微米 µm）

> 重要：在 `COM units,type=mm` 模式下，Genesis `add_pad` 符号数字单位为 **µm（1/1000 mm）**，不可直接复用 `mb` 英制文件（`UNITS=INCH`）中的 mil 符号名（否则会缩小 25.4 倍）。

| 角色 (`role`) | 匹配层名 | SMT 孔 Symbol | MARK 点 Symbol | 字符标注 (`t`/`b`) |
| :--- | :--- | :--- | :--- | :--- |
| `drill` | `f01`（无则首个 `drill` 层） | `r2000`（Ø2.0 mm） | 无 | 无 |
| `copper` | `t`、`b`（严格不回退 `gtl`/`gbl`） | `donut_r3200x2900`（Ø3.2/2.9 mm 环） | `donut_r2000x1000`（Ø2.0/1.0 mm 环） | 可选：`SMT` + `M` |
| `solder_mask` | `ct`、`cb` | `r2500`（Ø2.5 mm） | `r1500`（Ø1.5 mm） | 无 |
| `emi` | `ym-1`、`ym-2` | `r2500`（Ø2.5 mm） | `r2500`（Ø2.5 mm） | 无 |
| `outline` | `gko`、`mk` | `r2000`（Ø2.0 mm） | `r1000`（Ø1.0 mm） | 无 |

## 3. 坐标与字符排布规则（毫米）

设 Profile 范围为 `(xmin, ymin, xmax, ymax)`，`width = xmax - xmin`，`height = ymax - ymin`，参数为 `ex = edge_x_mm`（默认 `2.5`）、`ey = edge_y_mm`（默认 `2.5`）、`sp = mark_spacing_mm`（默认 `5.0`）、`asym = asymmetric_offset_mm`（默认 `5.0`）。

### 3.1 参数合法性边界
- `ex > 0`，`ey > 0`，`sp > 0`，`asym >= 0`
- `2 * ex < width` 且 `2 * ey < height`
- 若 `edge_side == "left_right"`：`2 * (ey + sp) + asym < height`
- 若 `edge_side == "top_bottom"`：`2 * (ex + sp) + asym < width`

### 3.2 四角中心坐标
- **`left_right`（左右工艺边）**：
  - `BL`（左下）：SMT `(xmin + ex, ymin + ey)`，MARK `(xmin + ex, ymin + ey + sp)`
  - `TL`（左上）：SMT `(xmin + ex, ymax - ey)`，MARK `(xmin + ex, ymax - ey - sp)`
  - `TR`（右上）：SMT `(xmax - ex, ymax - ey)`，MARK `(xmax - ex, ymax - ey - sp)`
  - `BR`（右下防呆）：SMT `(xmax - ex, ymin + ey)`，MARK `(xmax - ex, ymin + ey + sp + asym)`
- **`top_bottom`（上下工艺边）**：
  - `BL`（左下）：SMT `(xmin + ex, ymin + ey)`，MARK `(xmin + ex + sp, ymin + ey)`
  - `TL`（左上）：SMT `(xmin + ex, ymax - ey)`，MARK `(xmin + ex + sp, ymax - ey)`
  - `TR`（右上）：SMT `(xmax - ex, ymax - ey)`，MARK `(xmax - ex - sp, ymax - ey)`
  - `BR`（右下防呆）：SMT `(xmax - ex, ymin + ey)`，MARK `(xmax - ex - sp - asym, ymin + ey)`

### 3.3 `t` / `b` 层字符 `SMT` 与 `M`（`fontname=simple`, `polarity=positive`, `mirror=no`, `ver=1`）
- `SMT`：`x_size=0.8`, `y_size=0.8`, `w_factor=0.42651`
- `M`：`x_size=1.0`, `y_size=1.0`, `w_factor=0.49213`
- **`left_right`**（全部 `angle=0` 正立居中）：
  - 下两角（`BL`、`BR`）：`SMT` 在 `(smt_x - 1.1, smt_y + 2.15)`；`M` 在 `(mark_x - 0.5, mark_y + 1.51)`
  - 上两角（`TL`、`TR`）：`SMT` 在 `(smt_x - 1.1, smt_y - 2.95)`；`M` 在 `(mark_x - 0.5, mark_y - 2.51)`
- **`top_bottom`**（紧贴上下工艺边，不向板内突出）：
  - `SMT` 置于 SMT 孔与相邻标称间距 `sp` 之间外环外侧居中（`angle=90`，顺时针 90° 沿 `-Y` 展开）：
    - 左两角（`BL`、`TL`）：`(smt_x + 2.4, smt_y + 1.1)`
    - 右两角（`TR`、`BR`）：`(smt_x - 3.2, smt_y + 1.1)`
  - `M` 置于 MARK 远离 SMT 的一侧外环外 `0.51 mm`（`angle=0` 正立）：
    - 左两角（`BL`、`TL`）：`(mark_x + 1.51, mark_y - 0.5)`
    - 右两角（`TR`、`BR`）：`(mark_x - 2.51, mark_y - 0.5)`

## 4. Genesis COM 执行序列

1. `client.open_step(job, step)`
2. 进入 `with client.metric_units(cleanup_errors):`
3. 遍历每个 `exists=True` 的目标层 `target`：
   - `affected_layer,mode=all,affected=no`
   - `clear_layers`
   - `display_layer,name=<layer>,display=yes,number=1`
   - `work_layer,name=<layer>`
   - `affected_layer,name=<layer>,mode=single,affected=yes`
   - `cur_atr_reset`
   - 对 4 个角点写入 SMT 孔：`add_pad,attributes=no,x=...,y=...,symbol=<smt_symbol>,polarity=positive,angle=0,mirror=no,nx=1,ny=1,dx=0,dy=0,xscale=1,yscale=1`
   - 若 `target.mark_symbol` 非空，对 4 个角点写入 MARK 点（同 `add_pad`）
   - 若 `request.include_labels` 且 `target.add_labels` 为 `True`，对 4 个角点分别写入 `SMT` 与 `M`（`add_text,attributes=no,type=string,x=...,y=...,text=...,x_size=...,y_size=...,w_factor=...,polarity=positive,angle=...,mirror=no,fontname=simple,ver=1`）
4. `finally` 收尾：`cur_atr_reset` → `affected_layer,mode=all,affected=no`（收尾失败须明确反馈并附已写入层数）。
