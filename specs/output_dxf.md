# 行为规格卡：DXF 输出（OutputDxf V1.0）

- **对标旧脚本**：`C:\genesis\AutoCAM.LT\OutPutDxf.LT.exe`
- **日志取证**：
  - `C:\tmp\log-genflex186a1.29100.20261205.1716`（`1s43433a0/pnl`，导出 `cb` 背面镜像 `mirror=yes`，`output_files=multiple`）
  - `C:\tmp\log-genflex186a1.28984.20261205.1024`（`1s43463a0/pnl` 导出 `ct` `mirror=no` `multiple`；以及 `1s43463a0/set` 同时导出 `gko1+mk` 合并 `output_files=single`）
  - `C:\tmp\log-genflex186a1.22672.20261205.1528`（`2s43456a0/pnl` 同时导出 `ct+cb`）
- **默认输出目录规范**：`D:/job/<JOB.upper()>/<JOB.upper()>_DXF/`（支持 `XYTD_JOB_EXPORT_ROOT` 覆盖根目录，默认 `D:/job`）。
- **默认文件前缀**：`<JOB.upper()>-`，后缀固定 `.dxf`。

---

## 1. 上下文加载（`load_context`）
1. 通过 `client.get_active_context()` 获取当前活动 `(job, step)`。
2. `COM units,type=mm`
3. `DO_INFO -t job -e <JOB> -d STEPS_LIST` 获取工单所有 Step 列表（`gSTEPS_LIST`）。
4. `DO_INFO -t matrix -e <JOB>/matrix -d ROW` 获取全部矩阵层及属性（`gROWname`、`gROWcontext`、`gROWlayer_type`、`gROWside`）。
5. 返回 `OutputDxfContext(job, step, steps, layers, default_output_dir, default_prefix)`：
   - 界面默认勾选当前常用层策略：不强行全选以免误导，默认按 `side == "bottom"` 预设该层 `mirror=True`，其余 `mirror=False`（用户可逐层点击切换）。

---

## 2. 点击「导出 DXF」后的执行步骤（`run`）
1. 校验 `job`、`step`、`output_dir`、`layers` 非空，校验 `x_scale > 0`、`y_scale > 0`。
2. 创建输出目录 `Path(output_dir).mkdir(parents=True, exist_ok=True)`，规范化 `dir_path = Path(output_dir).as_posix().rstrip("/")`。
3. 校验目标 Step 存在（`DO_INFO -t step -e <JOB>/<STEP> -d EXISTS`），记录原始单位 `COM get_units`，打开目标 Step 并 `AUX set_group` + `COM units,type=mm`。
4. **若 `request.outline_preprocess` 为 `True`（默认开启，100% 复刻原版 `OutPutDxf.LT.exe`）**：
   - 获取工单所有 Step 列表 `steps_list`（`DO_INFO -t job -e <JOB> -d STEPS_LIST`）。
   - 为每个选中层 `L` 分配临时层名 `tmp = f"{L}-"`（先在 `VOF` 下清理可能残留的 `tmp` 与 `f"{tmp}+++"`）。
   - 遍历 `steps_list` 中的每个 Step `s`：
     - 打开 `s`：`group = COM open_entity,name=<s>,type=step,iconic=no,job=<JOB>` → 若 `group` 非空则 `AUX set_group,group=<group>` → `COM units,type=mm`。
     - 对每个选中层 `L`：
       - 若 `s.lower() == "edit"`：
         1. `COM display_layer,number=1,name=<L>,display=yes`
         2. `COM work_layer,name=<L>`
         3. `COM flatten_layer,target_layer=<L>-,source_layer=<L>`
         4. `COM display_layer,number=1,name=<L>-,display=yes`
         5. `COM work_layer,name=<L>-`
         6. `COM sel_design2rout,det_tol=25.4,rad_tol=2.54,con_tol=25.4`
         7. `COM sel_cut_data,ignore_width=yes,filter_overlaps=no,use_order=yes,start_positive=yes,polarity_of_touching=same,con_tol=1,det_tol=1,rad_tol=0.1,delete_doubles=no,ignore_holes=none`
         8. 查询 `<L>-+++` 是否存在，若存在则 `COM delete_layer,layer=<L>-+++`。
       - 若 `s.lower() != "edit"`：
         1. `COM display_layer,number=1,name=<L>,display=yes`
         2. `COM work_layer,name=<L>`
         3. `COM sel_copy_other,dest=layer_name,target_layer=<L>-,invert=no,size=0`
     - `COM editor_page_close` 关闭当前辅助 Step 窗口。
   - 重新打开目标 Step `request.step` 并 `AUX set_group` + `COM units,type=mm`。
   - 导出目标层名取 `<L>-`。
5. **若 `request.outline_preprocess` 为 `False`**：
   - 直接以原层名 `<L>` 导出，不遍历其他 Step、不创建临时层。
6. **执行 DXF 导出（参数与实测日志逐字对齐）**：
   1. `COM filter_reset,filter_name=popup`
   2. `COM output_layer_reset`
   3. 逐层配置：
      ```text
      COM output_layer_set,mirror=<yes|no>,step_scale=no,angle=0,x_scale=<x_scale>,line_units=mm,y_scale=<y_scale>,gscl_file=,layer=<export_layer>,comp=0,setupfile=,setupfiletmp=,polarity=positive
      ```
   4. 执行 `output`：
      ```text
      COM output,x_offset=0,contour_to_hatch=no,pad_outline=yes,break_sr=yes,override_online=yes,break_symbols=yes,surface_mode=contour,min_brush=25.4,dir_path=<dir_path>,y_offset=0,line_units=mm,x_anchor=0,step=<STEP>,break_arc=no,suffix=.dxf,y_anchor=0,pads_2circles=yes,scale_mode=all,job=<JOB>,draft=yes,file_ver=autocad2002,format=DXF,output_files=<multiple|single>,prefix=<prefix>,units=mm
      ```
7. **`finally` 安全清理**：
   - `COM clear_layers` + `COM affected_layer,affected=no,mode=all`
   - 若创建了 `<L>-` / `<L>-+++` 临时层，在 `VOF` 下逐个校验存在并 `delete_layer`，随后 `VON`；
   - 若原单位为 `inch`，恢复 `COM units,type=inch`。
8. 统计输出目录内实际生成或更新的 `.dxf` 文件列表，返回 `OutputDxfResult`。
