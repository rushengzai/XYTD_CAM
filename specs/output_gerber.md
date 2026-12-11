# 行为规格卡：输出 GBR（OutputGerber V1.1）

- **对标旧脚本**：`C:\genesis\AutoCAM.LT\OutPutGerber.LT.exe`
- **日志取证**（12 份跨料号、跨 Step 历史日志实锤）：
  - `C:\tmp\log-genflex186a1.29100`（`2s43456a0/pnl`，导出 `gtl`，`prefix=2S43456A0-`）
  - `C:\tmp\log-genflex186a1.29100.20261205.1716`（`1s43433a0/pnl`，导出 `cb`，`prefix=1S43433A0-`）
  - `C:\tmp\log-genflex186a1.22672.20261205.1528`（`2s43456a0/edit`，批量导出 8 层 `gto..gko`，`prefix=` 为空）
  - 含涨缩系数实测：`x_scale=0.9998, y_scale=0.9995`（4 位小数，常见于 `gto` 丝印等层）
- **默认输出目录规范**：`D:/job/<JOB.upper()>/<JOB.upper()>/`（支持 `XYTD_JOB_EXPORT_ROOT` 覆盖根目录，默认 `D:/job`）。
- **默认文件前缀规范**：`step.lower() == "pnl"` 时默认 `<JOB.upper()>-`，其余 Step（`edit`/`set` 等）默认空字符串 `""`；默认基础后缀 `.gbr`。
- **涨缩后缀命名规范（V1.1 新增，与 `OutputDxf V1.2` 单源一致）**：
  - 复用 `xytd_cam.modules.output_dxf` 的 `is_scale_active` 与 `build_dxf_scale_suffix`，提供公共纯函数 `build_gerber_output_suffix(x_scale, y_scale, base_suffix=".gbr") -> str`（并重导出 `is_scale_active` 供前端统一调用）：
    - 基础后缀归一化：`base = base_suffix.strip() or ".gbr"`；
    - 1:1（`abs(x_scale - 1.0) <= 1e-9 and abs(y_scale - 1.0) <= 1e-9` 或万分比四舍五入均为 0）：返回 `base`（如 `.gbr`、`.art`）；
    - 非 1:1：按万分比 1 位小数（带正负号、消除 `-0.0`）拼接至基础后缀之前：`f"_X{x_ppm:+.1f}Y{y_ppm:+.1f}{base}"`（例如 `x=1.0, y=1.0002` → `_X+0.0Y+2.0.gbr`；`x=0.9998, y=0.9995, base=".art"` → `_X-2.0Y-5.0.art`）。

---

## 1. 上下文加载（`load_context`）
1. 通过 `client.get_active_context()` 获取当前活动 `(job, step)`。
2. 记下原单位，切 `units,type=mm` 查询：
   - `DO_INFO -t job -e <JOB> -d STEPS_LIST` 获取 Step 列表；
   - `DO_INFO -t matrix -e <JOB>/matrix -d ROW` 获取全部矩阵层元数据 `LayerMeta(name, context, layer_type, side)`；
   - 恢复原单位（若为 `inch`）。
3. 返回 `OutputGerberContext(job, step, steps, layers, default_output_dir, default_prefix)`。

---

## 2. 点击「导出 GBR」后的执行步骤（`run`）
1. 参数校验：
   - `job`、`step`、`output_dir` 非空，`request.layers` 非空；
   - 每层 `polarity` 仅允许 `"positive"` 或 `"negative"`；
   - 每层 `x_scale > 0`、`y_scale > 0` 且为有限浮点数；
   - 校验目标 Step 存在，且所选每一层在 `<JOB>/<STEP>` 中均存在。
2. 创建输出目录 `Path(output_dir).mkdir(parents=True, exist_ok=True)`，规范化 `dir_path = Path(output_dir).as_posix().rstrip("/")`（无尾斜杠），规范化 `base_suffix = request.suffix.strip() or ".gbr"`，并按 `base_suffix` 拍摄导出前文件快照（因所有分组输出文件均以 `base_suffix` 结尾，可完整覆盖全部批次）。
3. 记录原单位 `COM get_units`，打开目标 Step `COM open_entity` + `AUX set_group`（非空时）+ `COM units,type=mm`。
4. 按最终生效后缀 `eff_suffix = build_gerber_output_suffix(option.x_scale, option.y_scale, base_suffix)` 对 `request.layers` **保序分组**（全部层涨缩相同时仅 1 组、仅调用 1 次 `COM output`；存在单层差异涨缩时按首次出现顺序分批导出），对每组 `(eff_suffix, group_layers)` 依次执行 Gerber 274X 导出（逐字对齐实测日志）：
   1. `COM output_layer_reset`
   2. 逐层配置该组图层：
      ```text
      COM output_layer_set,mirror=<yes|no>,step_scale=no,angle=<angle>,x_scale=<x_scale:.4f>,line_units=mm,y_scale=<y_scale:.4f>,gscl_file=,layer=<L>,comp=0,setupfile=,setupfiletmp=,polarity=<positive|negative>
      ```
   3. 执行 `output`：
      ```text
      COM output,x_offset=0,coordinates=absolute,break_sr=yes,override_online=yes,break_symbols=yes,surface_mode=contour,min_brush=25.4,dir_path=<dir_path>,film_size_along_scan=0,y_offset=0,line_units=mm,x_anchor=0,zeroes=leading,step=<STEP>,break_arc=no,suffix=<eff_suffix>,nf1=3,y_anchor=0,film_size_cross_scan=0,scale_mode=all,ds_model=RG6500,job=<JOB>,format=Gerber274x,nf2=5,wheel=,prefix=<prefix>,units=mm
      ```
5. `finally` 还原原单位（若为 `inch`）。
6. 统计目录内新增或更新的输出文件列表，返回 `OutputGerberResult`。
