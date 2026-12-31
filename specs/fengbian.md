# 行为规格卡：PNL封边 / 网格PNL封边 / 排气槽PNL封边 / 复杂产品封边 / SET封边（Fengbian）

2026-12-31 核对[封边服务](../src/xytd_cam/modules/fengbian.py)（拆分参数 [fengbian_params.py](../src/xytd_cam/modules/fengbian.py)、填铜与修剪 [fengbian_fill.py](../src/xytd_cam/modules/fengbian_fill.py)、文字分流与局部铜底 [fengbian_text.py](../src/xytd_cam/modules/fengbian_fill.py)，窗体见 [fengbian_window.py](../src/xytd_cam/ui/tools/fengbian_window.py) 与 [fengbian_controls.py](../src/xytd_cam/ui/tools/fengbian_controls.py)）。五种模式的当前版本见[工具清单](../README.md#工具清单)。

- **对标旧脚本**：
  - 2 层封边：`C:\genesis\sys\C+F3-FB`（明文 24 行）
  - 4 层封边：`C:\genesis\sys\C+F4-FB`（明文 34 行）

## 1. 模式与 2~10 层自动适配定义

| 模式 | `tool_id` | 目标 Step 角色 | `sr_margin_x / y` | 启动策略 | 候选层对（`源层 → 目标层`） |
|---|---|---|---|---|---|
| PNL封边（`pnl`） | `fengbian_pnl` | 唯一 `ROLE_PNL` | `0.3 mm` | 就绪直跑 | `t→gtl`, `2→l2` .. `9→l9`, `b→gbl` |
| 网格PNL封边（`mesh_pnl`） | `fengbian_mesh_pnl` | 唯一 `ROLE_PNL` | 网格 `0.3` / 四周实心 `0` | 就绪直跑 | `t→gtl`, `2→l2` .. `9→l9`, `b→gbl` |
| 排气槽PNL封边（`vent_pnl`） | `fengbian_vent_pnl` | 唯一 `ROLE_PNL` | `0.3 mm` | 始终弹窗 | `t→gtl`, `2→l2` .. `9→l9`, `b→gbl` |
| 复杂产品封边（`complex`） | `fengbian_complex` | 唯一 `ROLE_PNL` | 按层样式复用 | 始终弹窗 | `t→gtl`, `2→l2` .. `9→l9`, `b→gbl` |
| SET封边（`set`） | `fengbian_set` | 唯一 `ROLE_SET` | `0.3 mm` | 就绪直跑 | `t→gtl`, `2→l2` .. `9→l9`, `b→gbl` |

- 按当前 Step 实际存在的层自动计算 `active_pairs`：源层与目标层整对缺失自动跳过；仅单端存在的不成对异常拦截报错；`active_pairs` 为空拦截报错。
- 保留上下文映射中的 `t++`、`2++`..`9++`、`b++` 兼容字段；实际执行在事务内复用单次 Matrix 列表分配独立临时层（`fb/fs/fedge/fc/fl/fe/ff/fi/ft/ftxt/fx/fpool/ftest/fcu/fbase/fbox/fhole/fz/fbak`），既有同名层保持原样。

## 2. 上下文加载、前置检查与界面交互

1. 读取活动工单与 Step。`set` 模式下若当前活动 Step 不是唯一 `ROLE_SET`，自动从 `list_steps(job)` 解析唯一 `ROLE_SET`。
2. `FengbianWindow` 支持顶栏 `step_combo` 切换、一键刷新、`CollapsibleReveal` 跳过层折叠、结果横幅与双主题实时换肤；所有勾选、开关与样式切换均**就地更新行控件状态**，不销毁重建行列表。
3. **`vent_pnl`**：默认开启「仅所选层填铜」、打开默认全不勾选，支持逐层勾选 / 全选 / 全不选与逐层 `45°`/`135°` 角度切换（默认 `gtl/l2..l5` 为 `45°`、`l6..l9/gbl` 为 `135°`）；未勾选层零临时层、零备份、零清空、零写回；空选拦截。
4. **`complex`**：每层四选一（`不填铜 / 实心铜 / 网格铜 / 排气槽`），默认全「不填铜」，选「排气槽」时就地展开 `45°`/`135°` 角度（非排气槽行保留等宽隐藏占位保持列对齐）；支持顶部批量按钮；空选拦截，未选层零改动。
5. 写入前再次校验 `request.step` 唯一属于目标角色；打开 Step 后核对活动上下文，并在 `working_units("mm")` 与 `preserve_editor_state(..., strict_snapshot=True)` 下运行。

## 3. 各模式填铜、外扩与 PROFILE 修剪口径

1. **SET封边（`set`）与 PNL封边（`pnl`）直通**：先统一下发实心 `fill_params`（防编辑器残留网格/斜线参数），再一次性对全部 `fs` 执行 `sr_fill`（两种模式的 `sr_margin_x/y` 均为 `0.3 mm`）并逆序直接 `merge_layers(fb→fs, invert=yes)`；不创建 PROFILE 裁剪层，不做 `contourize_layer` 与文字局部铜底。
   - 仅 `set`（V1.5）将 `step_margin_x/y` 均设为 `0.15 mm`，并指定 `fill_overlap_areas=no` 跳过重叠区。其余四种模式沿用原参数。
2. **网格PNL封边（`mesh_pnl`）**：
   - 先 45° 交叉网格 `fill_params`（`std_type=cross`、`std_line_width=200`、`std_step_dist=500`、`outline_draw=yes`、`outline_width=200`）+ `sr_fill`（`step_margin=1.5`、`sr_margin=0.3`、`nest_sr=yes`）。
   - **全局单层 `fedge` 四周实心铜复用**：切实心 `fill_params`，在单个独立空层 `fedge` 上执行锁死参数 `_MESH_SOLID_SR_FILL`（`step_margin=1.5/1.5`、`sr_margin=0/0`、`nest_sr=no`、`fill_overlap_areas=no`），校验非空后依次 `merge_layers(fedge→fs, invert=no)` 复用于全部网格层。
   - **负层外扩（不含文字）**：PAD 复制到 `fc` 后 `sel_contourize(clean_hole_size=8000, clean_hole_mode=x_and_y)` 清内孔实心化并原地 `sel_resize(500)`（单边 +0.25 mm）；`line;arc;surface` 复制到 `fl` 轮廓化后原地 `sel_resize(500)`；单组外扩直接修剪，两组并存时合并至 `fe` 后经 `ft` 修剪归一化并入 `fs`。
3. **排气槽PNL封边（`vent_pnl`）**：
   - 按 `45°` / `135°` 分组下发表格式斜线 `fill_params`（`std_type=line`、线宽 `8000 µm` / 8 mm、线距 `10000 µm` / 10 mm、`outline_draw=no`）+ `_MESH_SR_FILL`，**不铺四周实心铜**；结束后切实心 `fill_params` 供 PROFILE 修剪层复用。
   - 外扩仅包含 PAD 与 `surface`，**`line`、`arc`、`text` 均不外扩**。
4. **复杂产品封边（`complex`）**：按层样式将参与层分组，`solid` 组直接走实心直通（全选 `solid` 时跳过 PROFILE 修剪层生成）；`mesh`、`vent:45`、`vent:135` 复用对应口径并共用同一把 PROFILE 修剪层。
5. **PROFILE 0.6 mm 原地修剪与纯正片归一化（仅非实心层）**：临时层 `ff` 零边距实心 `sr_fill` → `sel_break_isl_hole(fi, ft)` 提取真实 PROFILE 实心面 → `ft` `sel_resize(600)`；先完成外扩提取与文字剥离，随后对外扩层与展平原图 `fb`（若有文字则先删文字并核对剩余原图无损，再合并 `ft`）原地执行 `merge_layers(ft→layer, invert=yes)` → `contourize_layer` 并校验无负极性图元，非空时按既有叠绘顺序并入/反相掏空 `fs`（删字后无非文字图元直接跳过）。

## 4. 全格式 `#T` 解析、字符局部实铜底与 `$$` 动态文字

1. **兼容全格式 `#T`**：支持 `#T`、`#15 T`、`#15 #T`、8 列 `orient(0..7)`、9 列 `angle + mirror(N/Y)` 及 `'text' 1;.attr` / `'text';.attr` 变体。
2. **文字精准分流**：全层静态与全层动态直接按 `sel_multi_feat(feat_types="text")` 整体剥离；静/动混排时在独立纯文字池 `fpool` 中逐组筛选并校验同类纯子集，确保 `fx` 严格只含 `$$` 动态文字、`ftxt` 严格只含静态文字。
3. **字符局部实铜底（仅非实心层：网格全部文字 + 排气槽静态文字）**：按字形参数与求值后文本跨层缓存相对 `LIMITS` 偏移（动态文字先按目标层名 `get_dynamic_text_value` 求值），四边各外扩 `0.25 mm` 后按互不相交分组（间隙 `> 0.01 mm`）批量建闭合实心铜底（无字符区域绝不铺铜），经 `ft` 原地修剪归一化（允许 PROFILE 内裁空跳过）后并入 `fs`；静态文字由 `ftxt` 在 `prepare()` 阶段 `invert=yes` 反相掏空。
4. **排气槽 `$$` 动态文字 3 mm 开窗与写回前移**：在 **`prepare()` 阶段**按目标层名 `get_dynamic_text_value` 求值，于独立层 `fz` 重建文字、`sel_contourize` 打散、`sel_resize(3000)` 加粗 3 mm（单边 1.5 mm），直接 `merge_layers(fz→fs, invert=yes)` 负性掏空开窗。
5. **轻量中间校验与原子写回恢复（`commit` / `recover` / `cleanup`）**：空层判空与私有临时层中间合并改用 `FEAT_HIST` 校验，展平源层 `fb` 与试算层 `fs` 均复用单次 `FEATURES` 读取；写回边界仍完整保留原目标层备份（非空层 SHA-256 + `FEAT_HIST` 核对）→ 逐层清空并复制 `fs→target` → 仅当非实心层含 `$$` 动态文字时合入 `fx`（排气槽正极性 `P` / 网格负极性 `N`）并校验动态文字与非动态图元零漂移 → 多层整批回读防并发改动；任何失败逆序恢复并清理本次确认创建的全部临时层。

## 5. 验证范围

- **模拟单测与离屏巡检**：[test_fengbian.py](../tests/test_fengbian.py)、[test_fengbian_modes.py](../tests/test_fengbian_modes.py)、[test_fengbian_text.py](../tests/test_fengbian_text.py)、[test_fengbian_ui.py](../tests/test_fengbian_ui.py) 覆盖 2~10 层适配、五模式参数、锁死 `fedge` 四周实心铜、全格式 `#T` 解析、混排静/动文字分流、逐条局部实铜底与裁空跳过、排气槽 8/10 mm 与 `fz` 3 mm 开窗前移、就地 UI 更新与 `check_ui_layout.py` 双主题多视口零告警巡检。
- **真实 E105 验收**：按[实机清单](release_checklist.md)在 Hyper-V 断网虚拟机样本副本（先清除目标线路层原有旧封边）上实测确认几何效果、字形清晰度与临时层零残留。
