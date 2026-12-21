# 网格转铜皮（`mesh_to_copper` · V1.0）

- **模块实现**：[copper_mesh.py](../src/xytd_cam/modules/copper_mesh.py)（公共辅助见 [copper_common.py](../src/xytd_cam/modules/copper_common.py)）
- **所属分组**：单只处理 · 网格互转组
- **版本**：`V1.0`

---

## 1. 目标与适用层

将目标板层中的网格图元合成正片实心铜皮（`surface`），同时根据「最大填孔阈值」过滤小网格孔并保留大于阈值的真实大开窗（如器件避让窗、安装孔开窗）。

- **候选层池（`interchange`）**：矩阵中 `context=board` 且 `layer_type` 不为 `drill` / `rout` 的板层（自动排除 `+++` 与 `xytd_` 临时层）。
- **支持模式**：
  - **整板模式（`whole`）**：可勾选一层或多层，逐层独立隔离转换并替换原层。
  - **局部模式（`partial`）**：仅允许单选当前激活工作层，仅转换用户在 Genesis 中已预选的网格图元，原层其余走线/焊盘不受影响。

---

## 2. 参数与约束

| 参数 | 字段 | 默认值 | 上限 | 规则 |
| --- | --- | --- | --- | --- |
| 最大填孔阈值 | `hole_threshold` | `500` µm | `50000` µm（`HOLE_THRESHOLD_MAX`） | 正十进制数，拒绝 `<= 0`、非数字、科学计数法或越界 |

---

## 3. 局部模式防呆

进入执行前对 `mode == "partial"` 强制校验：

1. 勾选层数必须恰好为 `1`，否则拦截返回提示，不触碰任何层。
2. 实时调用 `get_work_layer` 核对 Genesis 当前激活工作层非空且不区分大小写等于所选层，否则提示用户先在 Genesis 切到目标工作层。
3. 凡涉及读取或删除原层用户预选图元的 `isolated_layer_scope`，**强制传 `clear_selection=False`**，禁止进门清零预选。
4. 预选计数为 `0` 时直接返回“局部模式请先在 Genesis 选中要转换的网格图元。”，不执行写操作。

---

## 4. 工艺流程（逐层独立隔离）

写前对全部待用临时层（每层 4 个隔离前缀层：`xytd_m2c_tmp_<layer>`、`xytd_m2c_isl_<layer>`、`xytd_m2c_hol_<layer>`、`xytd_m2c_shr_<layer>`）执行 `ensure_layers_absent` 重名预检；若已有同名层直接拦截且绝不误删。随后进入 `try ... finally` 闭环，无论成功或异常均由 `cleanup_layers` 清理全部临时层。

每层步骤均运行在独立的 `with client.isolated_layer_scope(..., strict_snapshot=True, errors=errors):` 作用域内，严禁同时影响原层与临时层：

1. **源图元采集到 `temp`**：
   - 局部模式（`clear_selection=False`）：读取 `get_select_count`，`> 0` 时 `sel_copy_other` 复制到 `temp`（先在临时层试算，中途失败原层零损失）。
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
   - 局部模式：在 `work` 独立隔离（`clear_selection=False`）复核 `get_select_count > 0` 后，在该词法块内 `sel_delete` 删除旧网格，再从 `islands` 全选 `sel_copy_other` 追加写回 `work`。

---

## 5. 验证范围

- **自动化仿真单测（已通过）**：见 [test_copper_mesh.py](../tests/test_copper_mesh.py)（基于 [copper_fakes.py](../tests/copper_fakes.py) 高保真仿真客户端），覆盖：
  - 局部模式多选层、非当前工作层、0 预选拦截及预选保留与未选中走线/焊盘保护；
  - 默认 500 µm 阈值过滤 200 µm 网格孔并保留 1200 µm 真实大开窗，以及自定义 1500 µm / 100 µm 阈值分支；
  - 多层整板零 `multi_layer_sel_ops`、零 `zero_selection_destructive_ops`；
  - 临时层重名拦截不误删、空产物中止写回、命令异常 `finally` 清理临时层且原层无损。
- **真实 E105 实机验收（待实机验证）**：尚未在真实 Genesis E105 料号上验收，后续需按 [实机清单](release_checklist.md) 在隔离副本核对实机 `sel_break_isl_hole`、`sel_resize` 负值缩孔与局部模式预选区保留表现。
