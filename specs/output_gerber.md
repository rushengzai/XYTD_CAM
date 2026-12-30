# 行为规格卡：导出 GBR（OutputGerber）

2026-12-21 核对[GBR 服务](../src/xytd_cam/modules/output_gerber.py)和[窗口](../src/xytd_cam/ui/tools/output_gerber_window.py)。当前版本见[工具清单](../README.md#工具清单)。

- **对标旧脚本**：`C:\genesis\AutoCAM.LT\OutPutGerber.LT.exe`
- **日志取证**（12 份跨料号、跨 Step 历史日志实锤）：
  - `C:\tmp\log-genflex186a1.29100`（`2s43456a0/pnl`，导出 `gtl`，`prefix=2S43456A0-`）
  - `C:\tmp\log-genflex186a1.29100.20261205.1716`（`1s43433a0/pnl`，导出 `cb`，`prefix=1S43433A0-`）
  - `C:\tmp\log-genflex186a1.22672.20261205.1528`（`2s43456a0/edit`，批量导出 8 层 `gto..gko`，`prefix=` 为空）
  - 含涨缩系数实测：`x_scale=0.9998, y_scale=0.9995`（4 位小数，常见于 `gto` 丝印等层）
- **默认输出目录规范**：`D:/job/<JOB.upper()>/<JOB.upper()>/`（支持 `XYTD_JOB_EXPORT_ROOT` 覆盖根目录，默认 `D:/job`）。
- **默认文件前缀规范**：按命名配置识别为拼板角色时默认 `<JOB.upper()>-`，包含别名和拼板变体。其余 Step 默认空前缀。手动修改前缀后，同料号切换 Step 会保留该前缀。默认基础后缀 `.gbr`。
- **常用涨缩一键按钮（V2.0 新增）**：现场高频涨缩系数 `x=0.9998, y=0.9995`（见上方日志实测）。右侧「命名与涨缩设置」区采用两行呼吸排布——第一行并排「常用 0.9998/0.9995」与「重置 1.0」，第二行放「锁定当前涨缩到已选层」。点击「常用 0.9998/0.9995」后：
  - 填入全局 `x_scale_spin`/`y_scale_spin`（连续设值屏蔽中间态信号，只刷新一次后缀预览）；
  - 与「重置 1.0」对称，同步应用到已勾选层（无勾选则应用到已有自定义涨缩层），这些层标记为自定义涨缩并各自带 ` X-2.0Y-5.0` 后缀；
  - **不改默认值**：spin 默认仍为 `1.0`，需手工点击按钮才应用，可与「重置 1.0」来回切换。常量 `COMMON_SCALE_X/COMMON_SCALE_Y/COMMON_SCALE_LABEL` 定义在 [output_gerber_layout.py](../src/xytd_cam/ui/tools/output_gerber_layout.py)。
  - 2026-12-21 [窗口回归测试](../tests/test_ui_ux_batch3_outputs.py)覆盖「常用」「重置 1.0」及手动修改 X/Y。标题行预留后缀预览高度，预览显隐时下方输入框、按钮和网络检测区保持原位。
- **涨缩后缀命名规范（V1.1 新增，与 `OutputDxf` 单源一致）**：
  - 公共纯函数 `is_scale_active`、`build_dxf_scale_suffix` 与 `build_gerber_output_suffix(x_scale, y_scale, base_suffix=".gbr") -> str` 均已收口至 [export_format.py](../src/xytd_cam/modules/export_format.py)（供前后端统一调用）：
    - 基础后缀归一化：`base = base_suffix.strip() or ".gbr"`；
    - 1:1（`abs(x_scale - 1.0) <= 1e-9 and abs(y_scale - 1.0) <= 1e-9` 或万分比四舍五入均为 0）：返回 `base`（如 `.gbr`、`.art`）；
    - 非 1:1：按万分比 1 位小数（带正负号、消除 `-0.0`）拼接至基础后缀之前：`f" X{x_ppm:+.1f}Y{y_ppm:+.1f}{base}"`（例如 `x=1.0, y=1.0002` → ` X+0.0Y+2.0.gbr`；`x=0.9998, y=0.9995, base=".art"` → ` X-2.0Y-5.0.art`）。

---

## 1. 上下文加载（`load_context`）
1. 通过[公共导出上下文](../src/xytd_cam/core/genesis_client.py)解析工单与 Step。
2. 查询 Step 列表和矩阵层元数据 `LayerMeta(name, context, layer_type, side)`，加载期间不切换编辑器单位。
3. 返回 `OutputGerberContext(job, step, steps, layers, default_output_dir, default_prefix)`。
4. 2026-12-21 起，刷新换料号时先设置新默认目录，再载入该工单的目录记忆。清空勾选、镜像、负片和固定涨缩，重置前后缀及全局涨缩，恢复默认开启的网络检测。刷新同一工单保留有效图层参数。显式固定 1.0000 的层仍显示锁定标记，手动调整全局涨缩不会改变它，解除固定后恢复跟随。见[离屏窗口测试](../tests/test_output_gerber_window.py)。

---

## 2. 点击「导出 GBR」后的执行步骤（`run`）
1. 参数校验：
   - `job`、`step`、`output_dir` 非空，`request.layers` 非空；
   - 每层 `polarity` 仅允许 `"positive"` 或 `"negative"`；
   - 每层 `x_scale > 0`、`y_scale > 0` 且为有限浮点数；
   - 校验目标 Step 存在及所选层名在工单矩阵中。该检查未逐 Step 核实原层图元，仍需在实机复核选定 Step 的图形与交付文件内容。
2. 规范化 `base_suffix = request.suffix.strip() or ".gbr"`。启用网络检测时须先通过检测，再按[输出分拣规则](export_sorter.md)创建本批独立英文目录，作为 `dir_path`（无尾斜杠）。
3. 同步旋转、翻转从属 Step，打开目标 Step，确认原单位并在切换后回读毫米。无法确认时停止输出。启用网络检测时，检测先于从属同步。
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
5. 退出时复核并按需恢复原单位，恢复失败停止交付。见[毫米单位处理](../src/xytd_cam/core/genesis_client.py)和[输出回归](../tests/test_output_gerber.py)。
6. 按前缀、层名和生效后缀逐层核对，忽略大小写。若 Genesis 省略涨缩标记前的一个空格，仅在本批临时目录内恢复预览名，例如将 `gtlX-2.0Y-5.0.gbr` 恢复为 `gtl X-2.0Y-5.0.gbr`。若无空格写法与另一层文件名冲突，导出前即停止。两种写法同时出现、涨缩值不符、缺件、多件、空文件或不可读时均不交付。
7. 界面使用实际文件清单计数。[模拟回归](../tests/test_output_gerber.py)覆盖普通与自定义后缀、分组、三层涨缩直出与分拣、命名冲突、缺件和网络检测。2026-12-27，冻结 V3.46 在本机 E105 的四层合成单片实导原大和 X 1.01、Y 1.02 两组，8 个 274X 文件的 34 个图元符合坐标涨缩，线宽和盘径保持原值。该组关闭网络检测和自动分拣。生产板、自定义后缀、镜像及异常恢复待验收。

---

## 3. 导出前网络检测门禁（V1.2 新增）

2026-12-27，冻结 V3.46 在本机 E105 用两组网络、四个镀孔的四层试件复核。原稿与单片相同时输出四份 GBR。仅在单片顶层加一条跨接线后，正向检出一处短路，反向检出一处开路。两次均可查看原生比对明细且目标目录为空。

**关比对页后要重新核实目标。** 本例短路比对后，唯一可见编辑页为 `edit`，一次未指定组的脚本查询及多次独立 `display_get_conf` 回显 `orig`。显式打开 `edit` 并设置组号只证实当次连接。可见页、请求目标和新连接回显不一致时，停止后续写入、自动清理与保存。没有确认故障根因或在其他宿主上的发生范围。

- **实机取证**（`2s43556a0`，`orig` vs `edit` 真实短路实测）：
  - `COM netlist_recalc,job=<JOB>,step=<REF>,type=cur,display=top,layer_list=`（返回 `0`）
  - `COM netlist_recalc,job=<JOB>,step=<CUR>,type=cur,display=bottom,layer_list=`（返回 `0`）
  - `COM netlist_compare,job1=<JOB>,step1=<REF>,type1=cur,job2=<JOB>,step2=<CUR>,type2=cur,display=no,filter_ignore_net_names=no,filter_cad_problem=no,filter_nfp=no,filter_attr_diff=no,filter_extra_on_pad=no,filter_backdrill=no`（返回 `0`）
  - `COM netlist_save_compare_results,output=file,out_file=<POSIX_TEMP_PATH>`（返回 `0`，输出 `MISMATCH SUMMARY REPORT`）
- **触发条件与比对对象**：
  - `OutputGerberRequest.netlist_check=True`（前端默认开启开关，允许用户手动关闭）时，**无论选择何种图层**，均在执行 `output_layer_reset` / `output` 之前先执行一次网络检测；`netlist_check=False` 时跳过检测直接导出。
  - 比对 `netlist_ref_step` 和 `netlist_cur_step` 的 `cur` 网络表。界面按原稿、单片角色预选（如 `orig ↔ edit` 或 `net ↔ pcs`），未匹配时留空，可手动指定。
  - 若 `netlist_ref_step` 或 `netlist_cur_step` 为空、相同、或不存在于 `list_steps(job)`，立即返回失败提示（不导出任何文件）。
- **报告解析与 Fail-Closed 红线（纯函数 `parse_netlist_compare_report`）**：
  - 解析 `Mismatch Type: Shorted` 与 `Mismatch Type: Broken` 区块：
    - 读取各区块 `Total : <N>` 作为权威计数；
    - 解析每个 `left - right` 映射行，支持 Genesis `"` 续行符号（右侧 `"` 继承上一行目标网络表示多个参考网络短接；左侧 `"` 继承上一行参考网络表示单个参考网络开路分裂），分别归并为 `NetlistMismatchGroup(kind="short"|"broken", ref_nets=..., target_nets=...)`。
  - 仅以 **`short_count > 0` 或 `broken_count > 0`** 为阻断条件（不拦截 Missing/Extra 或纯网络名差异）。
  - **Fail-Closed**：临时报告文件不存在、读取失败，或 `Shorted`、`Broken` 任一区块的 `Total` 缺失、重复、非十进制非负整数时，阻断导出。
- **分流执行**：
  - **0 短路且 0 开路**：静默通过，不弹额外比对页，继续执行 Gerber 274X 导出，并在 `OutputGerberResult.netlist_report` 附带检测摘要。
  - **短路 > 0 或开路 > 0**：**中止导出（零 `.gbr` 产出，甚至不创建输出目录或不在目标目录生成新文件）**，随后自动执行：
    ```text
    COM netlist_page_open,set=check,job1=<JOB>,step1=<REF>,type1=cur,job2=<JOB>,step2=<CUR>,type2=cur
    COM netlist_recalc,job=<JOB>,step=<REF>,type=cur,display=top,layer_list=
    COM netlist_recalc,job=<JOB>,step=<CUR>,type=cur,display=bottom,layer_list=
    COM netlist_compare,job1=<JOB>,step1=<REF>,type1=cur,job2=<JOB>,step2=<CUR>,type2=cur,display=yes,filter_ignore_net_names=no,filter_cad_problem=no,filter_nfp=no,filter_attr_diff=no,filter_extra_on_pad=no,filter_backdrill=no
    ```
    （保留 Genesis 比对高亮页面不关闭；若打开高亮页偶发失败，仅记录日志并标记 `genesis_page_opened=False`，**仍必须阻断导出**并返回 `OutputGerberResult(ok=False, ..., netlist_report=report)`）。
