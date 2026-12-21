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
1. 复核矩阵、选层、`gko` 和活动料号。输出层为 `<STEP>-dwg`，参考框层为 `<STEP>-dwg-frame`。选中输出层、临时层或遇到大小写不明的旧图时停止。常规临时层前缀为进程号，已有同名层时换用独立前缀，不预删原层。
2. 打开目标 Step，核实毫米单位，清空影响层及显示层。已有画布或参考框时，先在独立临时层生成新图和可选图框。首次生成仍使用正式层名。
3. 复制 `gko` 到临时外形层，改线宽为 `r10`。在毫米单位下查询 `LIMITS` 并用外形中心作为变换锚点。边界缺失、非有限、宽高不为正时中止。高度大于宽度时自动旋转 90°。
4. 按原始层名分组排序，每个选中层复制到独立单元层，叠加临时外形。底面先镜像，再按需旋转。阻焊层执行 `sel_surf2outline,width=0`。查询变换后各单元实际边界，按[自适应排版](../src/xytd_cam/modules/makedwg.py)计算相对于首个单元的偏移，逐层用 `sel_move_other` 移入画布。
5. 若启用图框，根据画布范围生成临时 DXF，导入后仅合并本次导入层名及其后缀层。其余来源新增的层不参与合并或清理。清理本次创建的外形、单元、图框导入层，恢复并核实原单位。该阶段出错不替换已有画布或参考框。
6. 重新生成前记录本 Step 的旧图和旧框，排版后复核并建立独立备份。用毫米 `FEATURES` 及 `FEAT_HIST` 核对层名、数量和有序图元，保留属性和正负片次序，忽略图元编号。备份不符、新图为空或目标在排版及备份期间出现微调时停止。清空前复核目标图元及 `get_affect_layer`，只清除当前 Step 的目标图元，再复制新内容并回读。关闭图框时清空本 Step 的旧框，保留其他 Step 可能共用的矩阵层。
7. 显示输出层及可选参考框，工作层切到画布，执行 `zoom_home`。替换或显示失败时逆序检查已触及的层，仅对空层或内容仍与本次新图一致的目标执行恢复，回读核实原图。遇到额外微调、断管、工作台活动页切换或恢复无法确认时保留现场及可用备份，列出层名，须先核对现场。新图已核实但清理失败时报告残留。更新过程中避免其他人并发编辑同一目标。
8. 2026-12-21，[服务模拟测试](../tests/test_makedwg.py)覆盖 GKO 无效、备份换序、排版与回滚期间微调、影响层不符、切页、图框导入与写回失败、恢复失败和断管。[窗口测试](../tests/test_ui_smoke.py)确认失败后不能沿用旧图的导出资格。尚待真实 E105 验证图元回显、同名层隔离和异常恢复。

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
