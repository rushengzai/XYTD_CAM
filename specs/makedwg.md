# 行为规格卡：跑单体图（MakeDwg V1.5）

- **对标旧脚本**：`C:/Genesis/AutoCAM.LT/makedwg.LT.exe`（`autocam.db` `Id=218`, `ItemName=makedwg`）
- **证据来源**：`C:\tmp\log-genflex186a1.15944.20261203.1955`（双面 `2s43446a0`）、`C:\tmp\log-genflex186a1.12644.20261201.1556`（单面 `1s43401a0`）、`C:\tmp\log-genflex186a1.15748.20261008.1856`（`solder_mask` 轮廓化分支）、`C:\tmp\log-genflex186a1.14112`（当前 `2s43462a0` 启动日志）
- **当前版本演进**：`V1.4` 保持 **选层弹窗列表严格按 Genesis Matrix 原始顺序展示（不分组、不重排）**；生成 `<STEP>-dwg` 画布时严格按 **10 大常规工艺命名分组 + 按组分行（每组最多 4 列折行）+ 从左到右、从上到下排布**，不再按矩阵 `layer_type` 模糊回退，凡不在常规命名内的自命名层（如 `fr4-b`、钢片、双面胶等）一律归入第 10 组排在最后一排。

## 1. 启动前置检查与画布分组排序规则
1. 首次打开时按环境变量和活动编辑器解析 `(JOB, STEP)`，顶栏支持手动切换 `STEP`。有待恢复进度时，工作台从当前编辑器读取料号和 Step，忽略环境变量和历史日志。
2. 常规加载执行 `COM delete_unused_sym,job=<JOB>`。恢复进度时跳过清理。
3. 通过 `DO_INFO -t matrix -e <JOB>/matrix -d ROW` 获取有效层。生成必须有 `gko`。同一料号、Step 的既有画布可在原始外形层缺失时继续导出。
4. **前端选层列表**按 Genesis Matrix 原始行序展示。新任务默认 0 选中。[恢复进度](../README.md#误关页面后继续)时仅勾选仍存在的图层，同时恢复图框配置、导出目录及自动分拣开关。只有本次工作台生成成功且目标层仍在时才进入导出阶段。选层发生变化时提示导出仍使用现有图，重新生成失败后须再次生成成功才能导出。
5. **画布输出 10 大工艺分组排序（仅按常规标准层名归入前 9 组；严禁按矩阵 `layer_type` 模糊回退，防止默认 `type=signal` 的 `fr4-b` 等自命名层混入线路组）**：
   1. **线路层**（`signal`）：顶层（`gtl`/`t`/`top`/`l1`/`g1`/`comp`/`component`）→ 内层（`l2..`、`g2..`、纯数字 `2..99`、`in*`/`inner*`/`mid*`/`sig*` 按数字递增，`vcc`/`gnd`/`pwr`/`plane` 排后）→ 底层（`gbl`/`b`/`bot`/`bottom`/`sold`/`solder`）。
   2. **阻焊（覆盖膜）**（`solder_mask_cover`）：`ct`（顶）→ `cb`（底）。
   3. **阻焊油墨**（`solder_mask_ink`）：`gts`/`tsm`/`sm-t`/`mask-t`/`solder_mask_top` → `gbs`/`bsm`/`sm-b`/`mask-b`/`solder_mask_bottom`。
   4. **绿油**（`green_oil`）：`ly1`/`ly-1`/`ly_1` → `ly2`/`ly-2`/`ly_2`。
   5. **丝印**（`silk_screen`）：`gto`/`to`/`sst`/`ss-t`/`silk-t`/`gw-gto` → `gbo`/`bo`/`ssb`/`ss-b`/`silk-b`/`gw-gbo`。
   6. **锡膏**（`solder_paste`）：`gtp`/`tp`/`spt`/`sp-t`/`paste-t`/`gw-gtp` → `gbp`/`bp`/`spb`/`sp-b`/`paste-b`/`gw-gbp`。
   7. **电磁膜**（`emi`）：`ym-1`/`ym1`/`ym_1` → `ym-2`/`ym2`/`ym_2`。
   8. **钻孔**（`drill`）：`drl`/`drill`/`pth`/`npth`/`slot`/`via`/`f01..`/`drl*`/`drill*`（按编号递增）。
   9. **外形 / 成型**（`rout`）：`gko` → `mk` → `ko`/`outline`/`rout`/`profile`/`mill`/`vcut`/`gm1..`。
   10. **其他 / 辅料**（`other`）：`fr4-b`、钢片、双面胶、补强、PI、纯胶、碳油、`cad-t`/`cad-b`、`gko1`、`notes` 及一切未命中上述常规标准命名的自命名层，无论其 Genesis 矩阵 `layer_type` 为何值，均统一排在最后一排并保持原 Matrix 相对顺序。

## 2. 点击「确定」后的完整执行步骤
1. `COM open_entity,name=<STEP>,type=step,iconic=no,job=<JOB>`
2. `COM affected_layer,affected=no,mode=all`
3. `COM clear_layers`
4. `COM units,type=mm`
5. 目标输出层 `<STEP>-dwg`：
   - 查 `EXISTS`；若已存在则先 `COM delete_layer,layer=<STEP>-dwg`
   - `COM create_layer,ins_layer=,layer=<STEP>-dwg,context=misc,polarity=positive,type=signal`
6. 临时工作层 `<PID>`（`str(os.getpid())`）与外形临时层 `<PID>gko`：
   - 若 `<PID>` 或 `<PID>gko` 已存在先删除
   - `COM create_layer,ins_layer=,layer=<PID>,context=misc,polarity=positive,type=signal`
   - 选 `gko` -> `COM sel_copy_other,dest=layer_name,target_layer=<PID>gko,invert=no,size=0` -> 取消 `gko`
   - 选 `<PID>gko` -> `COM sel_change_sym,symbol=r10,reset_angle=no` -> 取消 `<PID>gko`
7. 计算外形边界与旋转判定：
   - 查询 `-t step -e <JOB>/<STEP> -d PROF_LIMITS` 与 `-t layer -e <JOB>/<STEP>/<PID>gko -d LIMITS`
   - 以 `<PID>gko` 的 `LIMITS`（`gLIMITSxmin/xmax/ymin/ymax`）计算中心锚点：
     `cx = (xmin + xmax) / 2`，`cy = (ymin + ymax) / 2`
     `width = xmax - xmin`，`height = ymax - ymin`
   - 若 `height > width`，则 `rotate_90 = True`（自动横排），否则 `False`。
8. 将用户选中的图层经 `build_layout_plan(..., max_cols=4)` 生成 `(layer, row, col)` 排布计划（按组分行，每组从 `col = 0` 新起一行，单组超过 `4` 个自动折行），逐个遍历：
   1. `affected_layer` 单选 `L` -> `sel_copy_other` 到 `<PID>` -> 取消 `L`
   2. `affected_layer` 单选 `<PID>gko` -> `sel_copy_other` 到 `<PID>` -> 取消全部 + `clear_layers`
   3. `affected_layer` 单选 `<PID>`
   4. 查询 `L` 的 `SIDE`：若 `SIDE == "bottom"`，执行镜像：
      `COM sel_transform,x_offset=0,mode=anchor,angle=0,x_scale=1,y_offset=0,y_scale=1,x_anchor=<cx>,oper=mirror,duplicate=no,y_anchor=<cy>`
   5. 若 `rotate_90 == True`，执行 90° 旋转：
      `COM sel_transform,x_offset=0,mode=anchor,angle=90,x_scale=1,y_offset=0,y_scale=1,x_anchor=<cx>,oper=rotate,duplicate=no,y_anchor=<cy>`
   6. 查询 `L` 的 `TYPE`：若 `TYPE == "solder_mask"`，执行轮廓化：
      `COM sel_surf2outline,width=0`
   7. 查询 `<PID>` 当前 `LIMITS`，计算变换后的包围盒宽高 `cell_w = xmax - xmin`、`cell_h = ymax - ymin`。
   8. 按组分行、从左到右、从上到下排版（行列间距 `20.0 mm`，`row = 0` 位于最顶行）：
      - `dx = 0.0 if col == 0 else round(col * (cell_w + 20.0), 6)`
      - `dy = 0.0 if row == 0 else round(-row * (cell_h + 20.0), 6)`
   9. 选 `<PID>` -> `COM sel_move_other,rotation=0,x_anchor=0,dy=<dy>,mirror=none,target_layer=<STEP>-dwg,dx=<dx>,invert=no,y_anchor=0,size=0`
   10. `affected_layer,affected=no,mode=all` + `clear_layers`
9. 收尾清理与显示（用 `try ... finally` 确保异常也尽量清理临时层）：
   - `COM delete_layer,layer=<PID>gko`
   - `COM delete_layer,layer=<PID>`
   - `COM display_layer,number=1,name=<STEP>-dwg,display=yes`
   - `COM work_layer,name=<STEP>-dwg`
   - `COM zoom_home`

## 3. 生成后导出单体图 DXF（V1.5 新增）
- **交互约定**：生成 `<STEP>-dwg` 成功后弹窗**保持不关闭**，在界面展开「导出单体图 DXF」区（方便工程师先在 Genesis 中检查或微调 `<STEP>-dwg`，调好后一键导出，可重复导出覆盖）。
- **实机取证**（`2s43517a0-s / edit`，`commands_clean.txt` 第 146–148 行）：
  1. 核对活动料号、目标 Step 和矩阵中的 `<STEP>-dwg`，通过 `FEAT_HIST` 确认该 Step 的目标层仍有图元后打开 `<STEP>`。允许手动微调，不要求图形与生成时完全一致。
  2. 准备纯英文中转目录（见 `specs/export_sorter.md`）；
  3. 执行导出：
     ```text
     COM output_layer_reset
     COM output_layer_set,layer=<OUTPUT_LAYER>,angle=0,mirror=no,x_scale=1,y_scale=1,comp=0,polarity=positive,setupfile=,setupfiletmp=,line_units=inch,gscl_file=,step_scale=no
     COM output,job=<JOB>,step=<STEP>,format=DXF,dir_path=<STAGING_DIR>,prefix=,suffix=.dxf,break_sr=yes,break_symbols=yes,break_arc=no,scale_mode=all,surface_mode=fill,min_brush=1,units=mm,x_anchor=0,y_anchor=0,x_offset=0,y_offset=0,line_units=inch,override_online=yes,pads_2circles=no,draft=no,contour_to_hatch=no,pad_outline=no,output_files=multiple,file_ver=autocad2002
     ```
  4. 调用公共分拣引擎 `sort_exported_files(..., kind="dwg", auto_sort=request.auto_sort)`：开启自动分拣时归档至 `<料号>\<版本>\DWG\<STEP>-dwg.dxf`；关闭时直接落盘至 `request.output_dir`。
