# 行为规格卡：加尾孔（Endhole V1.0）

- **对标旧脚本**：`C:\genesis\sys\endhole.csh` → `C:\genesis\sys\endhole.exe`
- **日志取证**（6 份跨料号历史日志 + 本机实测 `-d TOOL -o break_sr` 100% 吻合）：
  - `C:\tmp\log-genflex186a1.29328.20261204.2026`（`2s43462a0/pnl/f01`，6 把刀 `r200..r2010`）
  - `C:\tmp\log-genflex186a1.26020.20261204.1415`（`2s43456a0/pnl/f01`，9 把刀 `r200..r2010`）
  - `C:\tmp\log-genflex186a1.15944.20261203.1955`（`2s43446a0/pnl/f01`）
  - `C:\tmp\log-genflex186a1.6800.20261202.1506`（`2s43424a0/pnl/f01`，7 把刀 `r201..r2010`）
  - 实测 `DO_INFO -t layer -e <JOB>/<STEP>/<layer> -d TOOL -o break_sr`（`units=mm`）返回 `gTOOLdrill_size` 单位为 **微米（µm）**（直接对应 `symbol=r<size>`）。

---

## 1. 排孔几何公式（100% 精确对齐实测日志）
设选中钻孔层去重升序后的有效刀径列表为 $d_0, d_1, \dots, d_{n-1}$（单位 µm，均 $> 0$），起始坐标 $(x_0, y_0)$（默认 `start_x = 20.0 mm`, `start_y = -10.0 mm`），孔边净间距 `gap_mm = 1.0 mm`：
- 符号名：`symbol_i = f"r{d_i:g}"`（整数如 `200.0` → `r200`）
- 水平方向（`direction="horizontal"`，默认）：
  - $x_0 = \text{start\_x}$，$y_i = \text{start\_y}$
  - $x_i = \text{round}\!\left(x_{i-1} + \frac{d_{i-1} + d_i}{2000.0} + \text{gap\_mm},\; 6\right)$
- 垂直方向（`direction="vertical"`）：
  - $x_i = \text{start\_x}$，$y_0 = \text{start\_y}$
  - $y_i = \text{round}\!\left(y_{i-1} + \frac{d_{i-1} + d_i}{2000.0} + \text{gap\_mm},\; 6\right)$
- 验算示例（`r200, r201, r400, r1000, r2000, r2010`，`start_x=20, gap=1`）：
  `x = 20, 21.2005, 22.501, 24.201, 26.701, 29.706`，与历史日志小数点后 4 位逐字吻合。

---

## 2. 上下文与刀径查询
1. `load_context()`：
   - 获取当前活动 `(job, step)`，切 `units=mm`（`finally` 还原 `inch`）查询 `STEPS_LIST` 与 `matrix`（返回全部 `LayerMeta`）；
   - 自动推荐默认钻孔层：优先 `f01`（若存在且为钻孔或存在矩阵中），否则取首个 `layer_type == "drill"` 的层；
   - 查询默认钻孔层当前刀径列表 `load_tools(job, step, drill_layer) -> Tuple[float, ...]`（执行 `DO_INFO -t layer -e <JOB>/<STEP>/<layer> -d TOOL -o break_sr`, `units="mm"`，提取 `gTOOLdrill_size` 中所有有限正数去重升序返回）。
2. `load_tools(job, step, layer)`：用户在界面切换 Step 或切换钻孔层时调用，实时刷新该层刀径列表与排孔坐标预览。

---

## 3. 预览与写入流程（`preview` / `apply` / `cleanup_preview`）
- 临时预览层名固定为 `f"endhole.{pid}"`（与原版一致）。
- **步骤 A：`preview(request)`（创建临时预览层并叠亮显示）**：
  1. 校验参数与目标钻孔层存在；查 `load_tools` 获取有效刀径列表（若为空返回失败提示「该层未检测到有效钻孔刀径」）。
  2. 打开并锁定目标 Step（`open_entity` + `AUX set_group`），记录原单位并切 `units,type=mm`。
  3. 重置编辑器选择状态（`affected_layer(no, all)`、`clear_highlight`、`sel_clear_feat`、`filter_reset(popup)`、`snap_mode(off)`、`display_grid(off)`、`clear_layers`、`units=mm`）。
  4. `VOF` 下清理可能残留的 `endhole.<pid>`，随后 `VON`；新建临时层：
     `COM create_layer,ins_layer=,layer=endhole.<pid>,location=before,context=misc,polarity=positive,type=document`
  5. 设 `endhole.<pid>` 为唯一影响层，按排孔坐标逐颗添加带尾孔属性的孔：
     ```text
     COM cur_atr_reset
     COM cur_atr_set,attribute=.drill_first_last,option=last
     COM add_pad,xscale=1,symbol=<symbol>,nx=1,yscale=1,mirror=no,dx=0,angle=0,x=<x:g>,y=<y:g>,ny=1,dy=0,polarity=positive,attributes=yes
     ```
  6. 清除选择与影响层，多图层叠亮预览：
     - `display_layer(number=1, name=endhole.<pid>, display="yes")` → `work_layer(name=endhole.<pid>)`
     - `display_layer(number=2, name=<drill_layer>, display="yes")`
     - 若 `gtl` 存在则 `display_layer(number=3, name="gtl", display="yes")`
     - `multi_layer_disp(mode="many", show_board="no")` → `zoom_home`
- **步骤 B：`apply(request)`（正式写入钻孔层并清理临时层）**：
  1. 若 `request.save_before_apply` 为 `True`，执行 `COM check_inout,mode=out,type=job,job=<JOB>` 与 `COM save_job,override=no,job=<JOB>`（若 `save_job` 返回未改动或忽略非致命提示可做日志记录；若因锁/IO 失败则终止）。
  2. 先执行 `preview(request)`（或直接使用最新参数重新生成 `endhole.<pid>`，确保参数与画布完全一致）。
  3. 清除状态后单选 `endhole.<pid>`，执行：
     `COM sel_copy_other,dest=layer_name,target_layer=<drill_layer>,invert=no,size=0`
  4. `finally` 中删除 `endhole.<pid>`、清除影响层、显示并切换工作层回 `<drill_layer>`、还原原单位（若为 `inch`）。
- **步骤 C：`cleanup_preview(job, step)`**：
  - 用户点击「预览尾孔」后若直接点「关闭/取消」，在关闭弹窗前自动调用清理 `endhole.<pid>` 并还原原单位，确保矩阵不留临时层。

---

## 4. 前端 UI（V1.4 起）

- **目标钻孔层为平铺单选列表（不再是下拉框）**：`_EndholeDialog` 只把 `LayerMeta.layer_type.lower() == "drill"`（**DRILL 是层属性**，不是文件后缀）的层放入列表 `self._layers`；`pb.dxf`/`gto`/`gko` 等非钻孔层一律不显示。
  - 行组件 `_DrillLayerRow`：左侧制程指示条 + 统一勾选框 + 层名 + 选中态徽标（`目标层`）；点击行触发 `_on_select_layer(name)`；
  - **单选语义**：点选某层即勾选它并取消其它层勾选（`_selected_layer` 保存唯一选中层），默认不选层；重复点同一层不重复加载；
  - 点选后调用 `_reload_tools()` 实时刷新该层刀径与排孔坐标预览；`_current_layer()` 返回 `_selected_layer`，`_build_request()` 用它作 `drill_layer`；
  - 写入逻辑不变：`apply()` 仍一次只向一个钻孔层写入尾孔。
- 常量与导入：`QListView` 用 `QSize`/`QListWidget`；勾选框复用 `base_dialog.make_checkbox_badge`/`style_checkbox_badge`。
