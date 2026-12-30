# 行为规格卡：导出 DXF（OutputDxf）

2026-12-22 核对[DXF 服务](../src/xytd_cam/modules/output_dxf.py)和[窗口](../src/xytd_cam/ui/tools/output_dxf_window.py)。当前版本见[工具清单](../README.md#工具清单)。

- **对标旧脚本**：`C:\genesis\AutoCAM.LT\OutPutDxf.LT.exe`
- **日志取证**：
  - `C:\tmp\log-genflex186a1.29100.20261205.1716`（`1s43433a0/pnl`，导出 `cb` 背面镜像 `mirror=yes`，`output_files=multiple`）
  - `C:\tmp\log-genflex186a1.28984.20261205.1024`（`1s43463a0/pnl` 导出 `ct` `mirror=no` `multiple`；以及 `1s43463a0/set` 同时导出 `gko1+mk` 合并 `output_files=single`）
  - `C:\tmp\log-genflex186a1.22672.20261205.1528`（`2s43456a0/pnl` 同时导出 `ct+cb`）
  - `需求采集_未命名需求_20261210_165652`（`2s43437a0-s/pnl`，实机验证 `format=DXF` 忽略 `output_layer_set` 缩放参数，须先 `flatten_layer` 压平至临时层再执行 `sel_transform oper=scale`）
- **默认输出目录规范**：`D:/job/<JOB.upper()>/<JOB.upper()>_DXF/`（支持 `XYTD_JOB_EXPORT_ROOT` 覆盖根目录，默认 `D:/job`）。
- **默认文件前缀与涨缩后缀**：
  - 前缀：`<JOB.upper()>-`。
  - 后缀：
    - 当 `x_scale == 1.0` 且 `y_scale == 1.0`（容差 `1e-9`）：固定 `.dxf`；
    - 当存在涨缩时，通过 [export_format.py](../src/xytd_cam/modules/export_format.py) 中的 `build_dxf_scale_suffix(x_scale, y_scale)`（含 `is_scale_active`）生成万分比标识，拼在 `.dxf` 前。例如 `x_scale=1.0, y_scale=1.0002` 得到 ` X+0.0Y+2.0.dxf`。数值取一位小数并消除负零，两轴均舍入为零时省略标识。

---

## 1. 上下文加载（`load_context`）
1. 通过[公共导出上下文](../src/xytd_cam/core/genesis_client.py)解析工单与 Step，读取 Step 列表和矩阵层属性，不切换编辑器单位。
2. 新任务默认不勾选图层，默认开启「轮廓与去重预处理」。矩阵面别为底面或命中[标准底层名称](../src/xytd_cam/ui/widgets/layer_controls.py)（`is_bottom_layer`，[base_dialog.py](../src/xytd_cam/ui/widgets/base_dialog.py) 保留重导出）时预设镜像，允许逐层切换。
3. 同料号刷新保留仍有效的勾选与镜像设置。切换料号时清空勾选，按新工单重算镜像。手工修改过的前缀会保留，导出前需复核。

---

## 2. 点击「导出 DXF」后的执行步骤（`run`）
1. 校验 `job`、`step`、`output_dir`、`layers` 非空，校验 `output_files` 为 `multiple`/`single`，校验 `x_scale`、`y_scale` 为有限正数。
2. 判定是否需要实体涨缩：`needs_scale = is_scale_active(request.x_scale, request.y_scale)`（即 `abs(x_scale - 1.0) > 1e-9 or abs(y_scale - 1.0) > 1e-9`）。
3. 规划临时层并做大小写不敏感冲突拦截（若与选中层名重叠立即报错）：
   - `needs_scale=False, outline_preprocess=False`：无临时层，导出原层 `<L>`；
   - `needs_scale=False, outline_preprocess=True`：临时层 `<L>-`、`<L>-+++`，导出 `<L>-`；
   - `needs_scale=True, outline_preprocess=False`：临时层 `<L>-`，导出 `<L>-`；
   - `needs_scale=True, outline_preprocess=True`：预处理中间层 `<L>--`、`<L>--+++`，压平缩放层 `<L>-`，导出 `<L>-`。
4. 按[输出分拣规则](export_sorter.md)创建本批独立英文目录，`dir_path` 传该目录的正斜杠路径，末尾不带斜杠。
5. 校验目标 Step 存在及选中原层名在工单矩阵中。这里未逐 Step 读取原层图元，实机仍须核对源数据。工单矩阵存在同名临时层时在同步和编辑前停止。按命令执行前后的矩阵差异登记本次创建的已知临时层，并通过 `EXISTS` 核实实际处理 Step 的预处理层和涨缩层。
   - 解析旋转、翻转从属关系。只读从属 Step 仅支持 1:1 导出，直接涨缩会在同步前被拦截，须切换到源 Step 或非从属拼板。关闭预处理时先同步从属 Step 再打开目标。
6. **轮廓与去重预处理阶段（仅当 `request.outline_preprocess` 为 `True`，全临时层无损执行，绝不修改原层）**：
   - 沿用现有递归 `SR` 相关 Step 遍历（只算一次子板轮廓，避免在 `pnl` 压平后对上百子板重复跑 DFM 与转轮廓），并基于 `core/step_naming.py` 按 `ROLE_EDIT` / `ROLE_PNL` 识别语义角色（兼容 `edit`/`pcs`、`pnl`/`panel` 等别名与变体）：
     - 预处理目标临时层名 `pre_name`：未涨缩时为 `<L>-`，需涨缩时为 `<L>--`；
     - `ROLE_EDIT`（单片步骤）：`flatten_layer(<L> -> pre_name)` → 作用域外 `clear_layers` → 在 `isolated_layer_scope(pre_name, work_layer=pre_name)` 内依次执行 `valor_dfm_nflr`（`chklist_single` 传 `show="yes"`，`pp_layer=.affected`、`pp_delete=Duplicated`、`area=global`，仅删 `0..508 µm` 严格重复线/弧）→ `valor_dfm_nfpr`（`HOLE_DEDUP_PARAMS`：`pp_layer=.affected`、`pp_delete=Duplicate`、`pp_drill=NPTH`、`pp_non_drilled=No`、`area=global`）；随后仅对 `should_convert_outline(name, layer_type)` 命中的开窗/阻焊/电磁膜/绿油/锡膏/线路等面层（如 `ct`/`cb`/`ym-1`/`ym-2`/`gts`/`gbs`/`gtp`/`gbp`/`ly1`/`ly2` 及矩阵 `solder_mask`/`solder_paste`/`signal`/`mixed`/`power_ground`，且排除 `gko*`/`outline*`/`rout*`/`mk*`/`drl*`/`f01*`/`gto*`/`gbo*` 与矩阵 `rout`/`drill`/`silk_screen`）追加 `sel_design2rout(det_tol=25.4, rad_tol=2.54, con_tol=25.4)` → `sel_cut_data(..., con_tol=25.4, det_tol=25.4, rad_tol=2.54)`；其余纯线/外形/补强/Mark 层跳过转轮廓与熔合；
     - `ROLE_PNL`（拼板步骤）：`sel_copy_other(<L> -> pre_name)` → 仅对实际生成的 `pre_name` 在作用域外 `clear_layers` + `isolated_layer_scope(pre_name, work_layer=pre_name)` 内仅执行 `valor_dfm_nflr`（`Duplicated`、`area=global`）→ `valor_dfm_nfpr`（`HOLE_DEDUP_PARAMS`：`Duplicate`、`pp_drill=NPTH`、`pp_non_drilled=No`、`area=global`），不再执行 `sel_design2rout` 与 `sel_cut_data`；
     - 其余中间 Step（如 `set`）：仅执行 `sel_copy_other(<L> -> pre_name)`；
     - 每张检查表以双外层括号 `((...))` 下发，保持连接时在 `finally` 中尝试 `chklist_close(mode=hide)`。检查表失败即中止，不进入 DXF 输出。
   - 对相关 Step 追溯到可写的根源 Step，按名称去重后预处理各辅助源，再同步从属 Step 并打开目标。仅非从属目标直接执行预处理。导出前核实本次临时输出层在目标 Step 存在。单片工单可不含拼板。
7. **压平与实体涨缩阶段（仅当 `needs_scale` 为 `True`）**：
   - 在目标 Step 中，将每个层的压平源层（预处理开启为 `<L>--`，关闭为 `<L>`）通过 `COM flatten_layer, source_layer=<src>, target_layer=<L>-, selective=no` 压平为纯图元临时层 `<L>-`（把 `pnl` 板边与 S&R 子板合并为实图元，避免遗漏子板且原层零污染）。
   - 计算统一共享锚点 `(cx, cy)`（保证多层导出或单文件合并时零错位）：
     1. 优先查询 `DO_INFO -t step -e <JOB>/<STEP> -d PROF_LIMITS`（`units="mm"`），若 `xmin/ymin/xmax/ymax` 有限且存在非零跨度（`xmax > xmin or ymax > ymin`），取 `(0.5 * (xmin + xmax), 0.5 * (ymin + ymax))`；
     2. 兜底依次查询压平临时层 `DO_INFO -t layer -e <JOB>/<STEP>/<L>- -d LIMITS`（`units="mm"`），取首个有效非零跨度中心；
     3. 仍无有效边界时兜底 `(0.0, 0.0)`。
   - 批量一次缩放全部选中临时层：
     1. `COM clear_layers`
     2. `COM filter_reset, filter_name=popup`
     3. `COM affected_layer, affected=no, mode=all`
     4. 对每个 `<L>-` 执行 `COM affected_layer, affected=yes, mode=single, name=<L>-`
     5. `COM sel_clear_feat`（确保无残留局部选区，全层图元完整生效）
     6. `COM sel_transform, mode=anchor, oper=scale, duplicate=no, x_anchor=<cx>, y_anchor=<cy>, angle=0, x_scale=<sx>, y_scale=<sy>, x_offset=0, y_offset=0`
     7. `COM sel_clear_feat` 后执行 `COM affected_layer, affected=no, mode=all`
8. **执行 DXF 导出**：
   1. `COM filter_reset, filter_name=popup`
   2. `COM output_layer_reset`
   3. 逐层配置（由于 `format=DXF` 忽略缩放且实体已完成涨缩，`x_scale`/`y_scale` 统一传 `1` 防止二次缩放）：
      ```text
      COM output_layer_set,mirror=<yes|no>,step_scale=no,angle=0,x_scale=1,line_units=mm,y_scale=1,gscl_file=,layer=<export_layer>,comp=0,setupfile=,setupfiletmp=,polarity=positive
      ```
   4. 计算最终后缀 `suffix = f"{build_dxf_scale_suffix(request.x_scale, request.y_scale)}.dxf"` 并执行 `output`：
      ```text
      COM output,x_offset=0,contour_to_hatch=no,pad_outline=yes,break_sr=yes,override_online=yes,break_symbols=yes,surface_mode=contour,min_brush=25.4,dir_path=<dir_path>,y_offset=0,line_units=mm,x_anchor=0,step=<STEP>,break_arc=no,suffix=<suffix>,y_anchor=0,pads_2circles=yes,scale_mode=all,job=<JOB>,draft=yes,file_ver=autocad2002,format=DXF,output_files=<multiple|single>,prefix=<prefix>,units=mm
      ```
9. **`finally` 安全清理**：
   - `COM clear_layers` + `COM affected_layer,affected=no,mode=all`
   - 仅清理本次登记且矩阵名称、上下文、类型及面别未变的临时层。检查表执行前后仅登记对应的 `<pre_name>+++` 和新增的 `+++`。保留原有和来源不明的图层。命令间没有排他锁，无法区分同时替换的同名同属性层，操作期间应避免并发编辑。
   - 进入毫米操作范围时核实原单位及切换结果，无法确认即停止该段操作。退出时恢复并回读原单位。清理涉及从属关系的临时层后，再同步从属 Step。若发生通信中断则跳过收尾同步，须人工复核临时层和从属内容。
10. 2026-12-21 核对本批 DXF 的文件名和交付条件。
    - 分层模式按前缀、实际输出层名（含适用的末尾 `-`）和完整涨缩后缀逐件匹配，忽略大小写。若仅缺少涨缩标记前的空格，在临时目录中恢复预期名，例如将 `ct-X-2.0Y-5.0.dxf` 恢复为 `ct- X-2.0Y-5.0.dxf`。两种写法同时出现或涨缩值不符时停止交付。
    - 合并模式仅接受本次唯一的非空、可读 DXF。文件名末尾与本次涨缩后缀匹配且仅缺分隔空格时补回空格，保留 Genesis 生成的主名和大小写。其他名称保持原样。
    - 核验和临时层清理均成功后再交付，界面按回执文件数显示结果。[模拟回归](../tests/test_output_dxf.py)覆盖涨缩直出与分拣、同名冲突、跨 Step 缺层、错误回收和缺件。2026-12-27，冻结 V3.46 在本机 E105 实测四层分层输出，未启用外形预处理或自动分拣。原大及 X 1.01、Y 1.02 两组共 8 份，34 个实体的位置符合绕 Profile 中心的变换。圆径与 0.15 mm 多段线宽度保留，0.10 mm 线段导为 `LINE`，文件中未见其显式宽度，不能确认宽度保真。涨缩后有效行不变，尾部空行减少四行。合并命名、CAD 显示和异常恢复仍待核实。
