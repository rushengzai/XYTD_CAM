# 铜皮转网格（`copper_to_mesh`）

- **模块实现**：[copper_mesh.py](../src/xytd_cam/modules/copper/mesh_smooth.py)（层池规则见 [copper_rules.py](../src/xytd_cam/modules/copper/common.py)，公共辅助与写回核验见 [copper_common.py](../src/xytd_cam/modules/copper/common.py) / [copper_writeback.py](../src/xytd_cam/modules/copper/common.py)，前端窗体见 [copper_script_window.py](../src/xytd_cam/ui/tools/copper_script_window.py) / [copper_script_layout.py](../src/xytd_cam/ui/tools/copper_script_layout.py)）
- **所属分组**：单片处理 · 网格互转组
- **版本**：见 [tokens.py](../src/xytd_cam/ui/theme/tokens.py) 的 `copper_to_mesh` 登记与[工具清单](../README.md#工具清单)

---

## 1. 目标与适用层

将目标图层中的实心铜皮（`surface`）按指定线宽与步距转换为 45° 交叉描边网格，同时完整保留原层走线（`line`）与焊盘（`pad`）。

- **候选层池（`interchange`）**：2026-12-23 V1.3 起放开层属性与 `board`/`misc` 限制，矩阵中任意图层均可处理（仅自动排除本工具自用的 `xytd_` 前缀临时层）。
- **支持模式**：
  - **整板模式（`whole`）**：可勾选一层或多层，**仅选取 `surface`** 进行网格化并原地替换，原层走线与焊盘毫发无损。
  - **局部模式（`partial`）**：仅处理 Genesis 当前激活工作层上已点选或框选的铜皮图元，未选中的铜皮、走线与焊盘完整保留；直接忽略其他非工作层的残留选区（隔离作用域入口清空非目标层影响状态，不触碰其他层）。采图时仅对原层执行一次 `sel_copy_other` 到加工临时层，再通过 `copy_layer` 复制为选区镜像层 `xytd_sel_ref_<layer>`；写回前先通过 `filter_reset` + `filter_set(filter_name="popup")` 锁定目标层过滤并按原始选区快照同步收敛 `sel_ref_feat(use="filter", mode="cover")` 的 `f_types`、`polarity` 与 `include_syms`（例如仅选正片铜皮时收窄为 `feat_types="surface", polarity="positive"`，避免大铜皮误选下压的焊盘、走线、圆弧或负片铜皮），执行后必复位过滤器并完整核对快照后写回。支持右上角置顶「连续框选」悬浮栏。

2026-12-23 V1.2 起工作台移除左侧板层勾选列表与「整板 / 局部」切换：打开后仅显示参数设置与当前工作层提示，执行时以 Genesis 实时激活工作层为准（不依赖窗口打开时缓存层）。V1.3 放开 `misc` 杂项层及全部层属性并修复同层采集清选区故障。后端整板模式与显式单层防呆规则保持不变。

---

## 2. 参数与填充口径

| 参数 | 字段 | 默认值 | 上限 | 规则 |
| --- | --- | --- | --- | --- |
| 网格线宽 | `grid_width` | `200` µm | `10000` µm（`GRID_WIDTH_MAX`） | 正十进制数，用于 `std_line_width` 与 `outline_width`；前端下限 `1.0 µm` 且禁空，快捷预设 `100 / 150 / 200 / 250` |
| 网格步距 | `grid_spacing` | `400` µm | `50000` µm（`GRID_SPACING_MAX`） | 正十进制数，**必须严格大于网格线宽**（`grid_spacing > grid_width`），用于 `std_step_dist`；前端下限 `1.0 µm` 且禁空，快捷预设 `300 / 400 / 500 / 600` |

默认 `fill_params` 模板（`FILL_GRID`，45° 交叉网格 + 描外框）：

- `type="standard"`, `std_type="cross"`, `std_angle="45"`, `outline_draw="yes"`, `outline_invert="no"`
- `origin_type="datum"`, `solid_type="surface"`, `min_brush="25.4"`, `use_arcs="yes"`, `symbol=""`
- `dx="2.54"`, `dy="2.54"`, `std_indent="odd"`, `break_partial="yes"`, `cut_prims="no"`

---

## 3. 局部模式防呆

与 [网格转铜皮](mesh_to_copper.md#3-局部模式防呆) 共用防呆规则：

1. 勾选层数必须恰好为 `1`。
2. `get_work_layer` 返回的活体当前工作层必须非空且不区分大小写等于所选层。
3. 操作原层预选区的 `isolated_layer_scope` **必须传 `clear_selection=False`**。
4. 预选计数为 `0` 时返回“局部模式请先在 Genesis 选中要转换的铜皮图元。”，不执行写操作。

---

## 4. 工艺流程（逐层独立隔离）

2026-12-21 核对。加工层为 `xytd_c2m_tmp_<layer>`，与网格转铜皮共用[写入保护](mesh_to_copper.md#通用写入保护)及[备份与恢复规则](mesh_to_copper.md#互转写回与恢复)。整板模式对照原层快照确认选中全部且仅有 Surface 图元。

1. **源铜皮复制到 `temp`**：
   - 局部模式（`clear_selection=False`）：读取 `get_select_count`，`> 0` 时仅调用一次 `sel_copy_other` 复制到 `temp` 并核对快照，再以 `copy_layer` 将 `temp` 完整复制为选区镜像层 `xytd_sel_ref_<layer>`。
   - 整板模式（`clear_selection=True`）：**仅选中 `surface`**（`sel_multi_feat(operation="select", feat_types="surface", include_syms="")`）；`count == 0` 记录跳过，绝不触碰走线/焊盘；`> 0` 时复制到 `temp`。
2. **临时层 `temp` 独立隔离转网格**：
   - `sel_contourize` → 配置 `fill_params(**grid)` → `sel_fill()`；
   - 读取 `get_select_count`：仅在 `> 0` 时于同一 `isolated_layer_scope` 词法块内执行 `sel_delete` 清除残留旧轮廓，兼容不同版本 `sel_fill` 是否保持原轮廓选中，**杜绝 0 选区调用 `sel_delete`**；
   - `sel_clear_feat` → `sel_multi_feat(operation="select", feat_types="line;arc;surface", include_syms="")` 校验 `mesh_count > 0`；为 `0` 时抛出 `RuntimeError("临时层未生成有效网格，已中止写回以保护原层。")`。
3. **写回原层 `work`**：
   - 整板模式：在 `work` 独立隔离（`clear_selection=True`）重选 `surface` 并确认 `count > 0` 后在该词法块内 `sel_delete` 删除旧铜皮；
   - 局部模式在 `work` 独立隔离（`clear_selection=False`）检查 `get_select_count`：若因采图 `sel_copy_other` 导致选区归零（`== 0`），先调用 `_restore_partial_selection` 经 `filter_reset` + `filter_set(filter_name="popup")` + `sel_ref_feat(layers=xytd_sel_ref_<layer>, use="filter", mode="cover", ...)` 还原选区并复位过滤器；复核预选内容及数量与原始快照一致后，在该词法块内 `sel_delete` 删除所选旧铜皮；
   - 在 `temp` 独立隔离全选 `line;arc;surface`，`sel_copy_other(target_layer=work, **COPY_OTHER)` 追加写回 `work`。

---

## 5. 验证范围

- **自动化仿真单测（已通过）**：见 [test_copper_mesh.py](../tests/test_copper_mesh.py) 与 [test_copper_script.py](../tests/test_copper_script.py)（基于 [copper_fakes.py](../tests/copper_fakes.py)，已真实模拟 `sel_copy_other` 执行后清除源层选区），覆盖：
  - 整板模式仅转 `surface`、保留走线与焊盘；
  - 混有未选走线/焊盘/铜皮的原层同层局部转换（仅一次 `sel_copy_other` + `copy_layer` 建镜像）、`misc`/`drill`/`rout`/`+++` 层放行、`xytd_` 拦截及忽略其他层残留选区；
  - `fill_leaves_original_selected=True` 与 `False` 两种行为均零 `zero_selection_destructive_ops`；
  - 局部模式保护预选且保留未选铜皮、走线与焊盘，以及多选层/非当前工作层/0 预选拦截；
  - `grid_spacing <= grid_width`、越界与非正数参数拦截；
  - 多层整板零 `multi_layer_sel_ops`、无 `surface` 层跳过、临时层重名拦截、空网格中止写回、写回失败保留原图备份并阻止继续处理。
- **真实 E105 实机验收（待实机验证）**：尚未在真实 Genesis E105 料号上验收，后续需按 [实机清单](release_checklist.md) 在隔离副本核对 `fill_params` 与 `sel_fill` 在公制单位下的实机成网结果及旧轮廓清理行为。
