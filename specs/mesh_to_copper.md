# 网格转铜皮（`mesh_to_copper`）

- **模块实现**：[copper_mesh.py](../src/xytd_cam/modules/copper/mesh_smooth.py)（层池规则见 [copper_rules.py](../src/xytd_cam/modules/copper/common.py)，公共辅助与写回核验见 [copper_common.py](../src/xytd_cam/modules/copper/common.py) / [copper_writeback.py](../src/xytd_cam/modules/copper/common.py)，前端窗体见 [copper_script_window.py](../src/xytd_cam/ui/tools/copper_script_window.py) / [copper_script_layout.py](../src/xytd_cam/ui/tools/copper_script_layout.py)）
- **所属分组**：单片处理 · 网格互转组
- **版本**：见 [tokens.py](../src/xytd_cam/ui/theme/tokens.py) 的 `mesh_to_copper` 登记与[工具清单](../README.md#工具清单)

---

## 1. 目标与适用层

将目标图层中的网格图元合成正片实心铜皮（`surface`），同时根据「最大填孔阈值」过滤小网格孔并保留大于阈值的真实大开窗（如器件避让窗、安装孔开窗）。

- **候选层池（`interchange`）**：2026-12-23 V1.3 起放开层属性与 `board`/`misc` 限制，矩阵中任意图层均可处理（仅自动排除本工具自用的 `xytd_` 前缀临时层）。
- **支持模式**：
  - **整板模式（`whole`）**：可勾选一层或多层，逐层独立隔离转换并替换原层。
  - **局部模式（`partial`）**：仅处理 Genesis 当前激活工作层上已点选或框选的网格图元，原层其余走线与焊盘不受影响；直接忽略其他非工作层的残留选区（隔离作用域入口清空非目标层影响状态，不触碰其他层）。采图时仅对原层执行一次 `sel_copy_other` 到加工临时层，再通过 `copy_layer` 复制为选区镜像层 `xytd_sel_ref_<layer>`；写回前先通过 `filter_reset` + `filter_set(filter_name="popup")` 锁定目标层过滤并按原始选区快照同步收敛 `sel_ref_feat(use="filter", mode="cover")` 的 `f_types`、`polarity` 与 `include_syms`，执行后必复位过滤器并完整核对快照后写回。支持右上角置顶「连续框选」悬浮栏。

2026-12-23 V1.2 起工作台移除左侧板层勾选列表与「整板 / 局部」切换：打开后仅显示参数设置与当前工作层提示，执行时以 Genesis 实时激活工作层为准（不依赖窗口打开时缓存层）。V1.3 放开 `misc` 杂项层及全部层属性并修复同层采集清选区故障。后端整板模式与显式单层防呆规则保持不变。

---

## 2. 参数与约束

| 参数 | 字段 | 默认值 | 上限 | 规则 |
| --- | --- | --- | --- | --- |
| 最大填孔阈值 | `hole_threshold` | `500` µm | `50000` µm（`HOLE_THRESHOLD_MAX`） | 正十进制数，拒绝 `<= 0`、非数字、科学计数法或越界；前端下限 `1.0 µm` 且禁空，快捷预设 `300 / 500 / 800 / 1000` |

---

## 3. 局部模式防呆

进入执行前对 `mode == "partial"` 强制校验：

1. 勾选层数必须恰好为 `1`，否则拦截返回提示，不触碰任何层。
2. 实时调用 `get_work_layer` 核对 Genesis 当前激活工作层非空且不区分大小写等于所选层，否则提示用户先在 Genesis 切到目标工作层。
3. 凡涉及读取或删除原层用户预选图元的 `isolated_layer_scope`，**强制传 `clear_selection=False`**，禁止进门清零预选。
4. 预选计数为 `0` 时直接返回“局部模式请先在 Genesis 选中要转换的网格图元。”，不执行写操作。

---

## 通用写入保护

2026-12-28 核对八个铜皮及 DFM 入口（含[倒角](chamfer.md)与[铜皮平滑](smooth_copper.md)）。2026-12-27 补核开发树的共用 DFM 检查表保护，离线回归通过。在本机 E105 的合成工单上，隔离开发补丁验证了[分离线性铜皮](linear_separate.md#4-验证范围与待实机验证项)的异常停批，并与冻结 V3.46 对照填缝、加泪滴和倒角。受测三组的输出图元一致。异常层型、大小写变体及中断清理仍需在独立副本上验证。

- 服务在请求 Genesis 前检查工艺参数。加载和执行时按矩阵原序核实板层，拒绝重名、列缺失、错位或板层类型为空。打开 Step 后复查目标。影响层、编辑页或需要的工作层不符时停止写入。
- 选区数只接受非负十进制整数。删除或移出选中图元前再核对正数及数量。收尾失败后停止后续处理，已完成层不会自动撤销。
- [共用 DFM 检查表](../src/xytd_cam/modules/copper/dfm.py)在核对编辑页和影响层后以 `fresh=True` 复读矩阵，检查一致才运行。通信正常时，运行后立即记录矩阵。清理前再比对，只处理运行后快照中精确匹配的本次 `+++` 层。首次回读发现仅大小写不同的备份时保留并报错，停止本批。无法取得快照或关表、恢复期间矩阵变化时停止，保留未核实的层。线性分离另有[输出层预留与跨 Step 保护](linear_separate.md#3-执行流程与安全边界)。
- 派生层整批预检，创建前复查占用。只清理本次已尝试产生的临时层，删除后回读矩阵。通信中断或无法确认活动页时，按结果中的层名核对残留。检查与实际命令之间仍有时间间隔，执行中不要并行修改图层。

### 互转写回与恢复

1. 两个互转工具均读取原层的毫米 `FEATURES` 和 `FEAT_HIST`，按 `FEATURES -o select` 核对选区和采集副本。面摘要缺少边界、相同图元部分入选而无法区分、回读数量不符时中止。比较保留图元属性及正负片顺序，允许连续同极性段内换序。
2. 产物验证后，以 `copy_layer` 将原层完整复制至 `xytd_cu_bak_<layer>` 并复核。该名称参与整批重名预检。写入前再核对原层、目标层型及适用的选区。局部和整板铜皮转网格采用删除后追加，追加前核对未选图元。整板网格转铜皮沿用整层替换。
3. 核对写回后图元与预期一致才清理恢复副本。原层已尝试写入但结果未确认时保留副本，在返回信息中列出料号、Step、原层及备份名。先在隔离副本比较现场与备份，再决定如何恢复，不自动覆盖原层或重试。若备份创建本身未确认，也应先核对该名称，不能据此认定可恢复。

## 4. 工艺流程（逐层独立隔离）

每层使用 `xytd_m2c_tmp_<layer>`、`xytd_m2c_isl_<layer>`、`xytd_m2c_hol_<layer>`、`xytd_m2c_shr_<layer>` 四个加工层，按[通用写入保护](#通用写入保护)逐层清理。

每层步骤均运行在独立的 `with client.isolated_layer_scope(..., strict_snapshot=True, errors=errors):` 作用域内，严禁同时影响原层与临时层：

1. **源图元采集到 `temp`**：
   - 局部模式（`clear_selection=False`）：读取 `get_select_count`，`> 0` 时仅调用一次 `sel_copy_other` 复制到 `temp` 并核对快照（先在临时层试算，中途失败原层零损失），再以 `copy_layer` 将 `temp` 完整复制为选区镜像层 `xytd_sel_ref_<layer>`。
   - 整板模式（`clear_selection=True`）：`sel_multi_feat(operation="select", feat_types="line;pad;surface;arc;text", include_syms="")`，`count == 0` 记录跳过，`> 0` 时复制到 `temp`。
2. **轮廓化与分离岛孔（`temp`）**：
   - `sel_contourize`（`accuracy=6.35, break_to_islands=yes, clean_hole_size=76.2, clean_hole_mode=x_and_y`）→ `sel_break_isl_hole(islands_layer=islands, holes_layer=holes)`。
3. **过滤小网格孔并保留大开窗（`holes` → `shrunk` → `holes` → `islands`）**：
   - 在 `holes` 全选 `surface;line;arc;pad`；若 `hole_count > 0`，复制到 `shrunk`；
   - 在 `shrunk` 执行 `sel_resize(size="-<threshold>", corner_ctl="no")`，使小于等于阈值的网格小孔消失、大于阈值的大开窗存活；
   - 切回 `holes` 执行 `sel_ref_feat(layers=shrunk, mode="touch", ...)` 匹配存活大开窗；
   - 若匹配数 `big_holes > 0`，以 `invert="yes"` 复制回 `islands`，并在 `islands` 执行 `sel_contourize` 合成带真实大开窗的正片实心铜皮。
4. **产物校验与写回原层**：
   - 在 `islands` 全选核对 `out_count > 0`；若为 `0` 立即抛出 `RuntimeError` 中止写回，原层零损失。
   - 整板模式：`copy_layer(..., source_layer=islands, dest="layer_name", dest_layer=work, mode="replace", invert="no")`。
   - 局部模式在 `work` 独立隔离（`clear_selection=False`）检查 `get_select_count`：若因采图 `sel_copy_other` 导致选区归零（`== 0`），先调用 `_restore_partial_selection` 经 `filter_reset` + `filter_set(filter_name="popup")` + `sel_ref_feat(layers=xytd_sel_ref_<layer>, use="filter", mode="cover", ...)` 还原选区并复位过滤器；复核原选区图元和数量与原始快照一致后在该词法块内 `sel_delete` 删除旧网格，再从 `islands` 全选 `sel_copy_other` 追加写回 `work`。

---

## 5. 验证范围

- **自动化仿真单测（已通过）**：见 [test_copper_mesh.py](../tests/test_copper_mesh.py) 与 [test_copper_script.py](../tests/test_copper_script.py)（基于 [copper_fakes.py](../tests/copper_fakes.py) 高保真仿真客户端，已真实模拟 `sel_copy_other` 执行后清除源层选区），覆盖：
  - 混有未选走线/焊盘的原层同层局部转换（仅一次 `sel_copy_other` + `copy_layer` 建镜像）、`misc`/`drill`/`rout`/`+++` 层放行、`xytd_` 拦截及忽略其他层残留选区；
  - 局部模式多选层、非当前工作层、0 预选拦截及预选保留与未选中走线/焊盘保护；
  - 默认 500 µm 阈值过滤 200 µm 网格孔并保留 1200 µm 真实大开窗，以及自定义 1500 µm / 100 µm 阈值分支；
  - 多层整板零 `multi_layer_sel_ops`、零 `zero_selection_destructive_ops`；
  - 临时层重名、缩孔副本缺失、空产物及选区漂移时停止，写回失败或回读不符时保留整层备份，清理失败停止后续层。
- **真实 E105 实机验收（待实机验证）**：尚未在真实 Genesis E105 料号上验收，后续需按 [实机清单](release_checklist.md) 在隔离副本核对实机 `sel_break_isl_hole`、`sel_resize` 负值缩孔与局部模式预选区保留表现。
