# 加 MARK 点与定位孔（`add_mark_smt`）行为规格

> 基于 `C:\Users\Administrator\Desktop\需求采集_一键加MARK点和SMT孔_20261208_145850` 录制操作，并结合本机 `C:\genesis\fw\jobs\mb\steps\set` 标准模板图层数据核验确认。

## 1. 功能定位与核心规则

1. **适用对象**：默认面向 `set` Step，在板四角自动生成 4 组 **SMT 定位孔 + 光学 MARK 点**，默认向 `t` / `b` 层写入 `SMT` / `M` 字符标注，并可开启在 `gko` 层按板框 Profile 四边绘制 `r1` 外形框（默认开启）。
2. **精确坐标生成**：不依赖板外预先放置图形；直接读取当前 Step 的 `PROF_LIMITS`（毫米）按四角精确计算中心坐标，消除人工拖拽误差。
3. **内置标准符号**：全部采用 Genesis 标准内置圆盘与圆环符号（`r...` / `donut_r...`），图形与 `mb` 模板 100% 等效，且不依赖 `mb` 私有符号库（`mjk`、`mk-1`）。
4. **工艺边方向**：
   - `left_right`（默认，左右工艺边）：4 个 SMT 孔位于四角内缩 `(edge_x, edge_y)`；4 个 MARK 点紧贴左右边沿 **Y 方向** 位于 SMT 孔内侧 `mark_spacing_mm` 处；右下角 MARK 点再沿 `+Y` 额外偏移 `asymmetric_offset_mm` 做防呆。
   - `top_bottom`（上下工艺边）：4 个 SMT 孔位于四角内缩 `(edge_x, edge_y)`；4 个 MARK 点紧贴上下边沿 **X 方向** 位于 SMT 孔内侧 `mark_spacing_mm` 处；右下角 MARK 点再沿 `-X` 额外偏移 `asymmetric_offset_mm` 做防呆。
5. **目标层严格匹配策略**：
   - 仅写入当前料号矩阵中**实际存在**的目标层，缺失层自动跳过并在界面与结果中列出，不报错、不擅自建层。
   - 顶/底原稿线路层**严格只匹配 `t`、`b`**，不自动回退写入 `gtl`/`gbl`。
   - 若存在 `f01`，其类型必须为 `drill`。即使另有 `pth` 等钻孔层，`f01` 类型冲突也要停止整次操作。仅当 `f01` 缺失时，按矩阵顺序取首个 `drill` 层。
   - 第 2 节中其余八个标准层按名称匹配。任一层标为 `drill` 都停止整次操作。例如 `mk` 标为钻孔层时，即使另有有效的 `f01`，所有层均不写入。名称匹配忽略大小写，写入使用矩阵原名。
   - 层名重复、层型列缺失或错位、目标层类型为空、无法确定首个钻孔层时停止。确认没有任何钻孔层时，仍可处理其他命中层。
6. **非 `set` 防护与重复执行**：
   - 首次打开和刷新时按[当前页绑定规则](../docs/context/MAP.md#调用链)读取 Genesis 当前页。手选同一料号的其他 Step 时重新读取板框和图层。读取失败或返回的 Step 不符时禁用提交。重新加载后须重新确认非连片 Step。
   - 依据当前 Step 命名配置判定连片角色，含 `set-1` 等变体和配置的别名。非连片 Step 在前端弹窗中展示琥珀色警示条，要求用户手动勾选确认后才允许执行。
   - 本模块直接追加图元；如需调整参数，在 Genesis 中撤销（Undo）后重新执行即可。

## 2. 9 大标准目标层与公制 Symbol 规格（`units=mm` 下单位为微米 µm）

> 重要：在 `COM units,type=mm` 模式下，Genesis `add_pad` 符号数字单位为 **µm（1/1000 mm）**，不可直接复用 `mb` 英制文件（`UNITS=INCH`）中的 mil 符号名（否则会缩小 25.4 倍）。

| 角色 (`role`) | 匹配层名 | SMT 孔 Symbol | MARK 点 Symbol | 字符标注 (`t`/`b`) | 外形框 (`gko`) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `drill` | `f01`（无则首个 `drill` 层） | `r2000`（Ø2.0 mm） | 无 | 无 | 无 |
| `copper` | `t`、`b`（严格不回退 `gtl`/`gbl`） | `donut_r3200x2900`（Ø3.2/2.9 mm 环） | `donut_r2000x1000`（Ø2.0/1.0 mm 环） | 默认写入：`SMT` + `M` | 无 |
| `solder_mask` | `ct`、`cb` | `r2500`（Ø2.5 mm） | `r1500`（Ø1.5 mm） | 无 | 无 |
| `emi` | `ym-1`、`ym-2` | `r2500`（Ø2.5 mm） | `r2500`（Ø2.5 mm） | 无 | 无 |
| `outline` | `gko` | `r2000`（Ø2.0 mm） | `r1000`（Ø1.0 mm） | 无 | 可选（默认开启）：4 条 `r1` 直线 |
| `outline` | `mk` | `r2000`（Ø2.0 mm） | `r1000`（Ø1.0 mm） | 无 | 无 |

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

1. 加载窗口与执行时分别读取矩阵，严格检查层型。执行时重读板框并校验参数，确认活动料号仍与目标一致后调用 `client.open_step(job, step)`，再核对矩阵。若打开 Step 期间目标列表变化或出现冲突，要求刷新，写入图元数为零。
2. 进入 `client.working_units("mm", cleanup_errors, guard=guard)`，确认原单位，若需切换至毫米则回读。用 `preserve_editor_state(strict_snapshot=True, guard=guard)` 保存工作层、影响层与显示层。单位或快照读取失败时停止写入。
3. 遍历每个 `exists=True` 的目标层 `target`：
   - `clear_layers`
   - `affected_layer,mode=all,affected=no`
   - `display_layer,name=<layer>,display=yes,number=1`
   - `work_layer,name=<layer>`
   - `affected_layer,name=<layer>,mode=single,affected=yes`
   - `cur_atr_reset`
   - 对 4 个角点写入 SMT 孔：`add_pad,attributes=no,x=...,y=...,symbol=<smt_symbol>,polarity=positive,angle=0,mirror=no,nx=1,ny=1,dx=0,dy=0,xscale=1,yscale=1`
   - 若 `target.mark_symbol` 非空，对 4 个角点写入 MARK 点（同 `add_pad`）
   - 若 `request.include_labels`（UI 默认固定为 `True`）且 `target.add_labels` 为 `True`，对 4 个角点分别写入 `SMT` 与 `M`（`add_text,attributes=no,type=string,x=...,y=...,text=...,x_size=...,y_size=...,w_factor=...,polarity=positive,angle=...,mirror=no,fontname=simple,ver=1`）
   - 若 `request.add_gko_frame`（UI 开关默认开启）且 `target.add_frame` 为 `True`（仅 `gko` 层），沿 `PROF_LIMITS` 四边 `(xmin, ymin) -> (xmax, ymin) -> (xmax, ymax) -> (xmin, ymax) -> (xmin, ymin)` 依次写入 4 条直线：`add_line,attributes=no,xs=...,ys=...,xe=...,ye=...,symbol=r1,polarity=positive`（公制 `units=mm` 下 `r1` = 0.001 mm；缺失 `gko` 层时自动跳过，不建层）
   - 退出该层的隔离范围时取消影响层。
4. [执行服务](../src/xytd_cam/modules/add_mark_smt.py)在每次 `add_pad`、`add_text`、`add_line` 前核对活动料号和 Step。收尾时确认原页后复位属性，恢复编辑器状态和原单位并回读。核页失败后停止后续写入与原状态恢复，即使切回同名页也不继续本次操作。中途写入或收尾失败时，返回已收到成功回复的层名与图元数。现场可能已有部分写入，应先核对再决定如何处理。

## 5. 验证范围

- 2026-12-31，[后端模拟测试](../tests/test_add_mark_smt.py)与[离屏窗口测试](../tests/smoke_cam_tools.py)覆盖层型冲突、缺层回退、打开 Step 时目标变化、两种工艺边四角与右下角防呆、`gko` 层四边 `r1` 外形框（开启/关闭/缺 `gko`/大小写/切页保护）、默认 `t/b` 字符标注、手选 Step、刷新失败后禁止提交和非连片确认重置，全量 `scripts/check_release.py`（含 42 组 `ui_layout` 巡检）通过。
- 2026-12-31，在断网隔离测试机 `XYTD-AUTO-W10` 的 Genesis E105（脱敏工单样本 `2s43791a0.tgz`，`set` Step，`240 × 125 mm`）完成三场景源码实机验收：默认开启加框（`gko` 实增 4 条公制 `r1` 正极性直线精确匹配 `PROF_LIMITS` + 8 个焊盘、`mk` 0 条直线、`t/b` 默认各 8 个字符）、关闭加框（`gko` 0 条直线 + 8 个焊盘、`t` 仍写 8 个字符）、缺失 `gko` 层开启加框（自动跳过 `gko` 且未新建层，其余层正常写入），执行后原 `Inch` 单位自动还原。中断恢复实机场景仍以模拟测试覆盖为主。
