# 行为规格卡：钻带输出（OutputDrl V1.8）

- **对标旧脚本**：`C:\Genesis\AutoCAM.LT\OutPutDrl.LT.exe`
- **日志取证**（15 份跨料号、跨钻孔层历史日志实锤）：
  - `C:\tmp\log-genflex186a1.22672.20261205.1528`（`2s43456a0/pnl/f01`，原大 `1.0000/1.0000` 与涨缩 `1.0001/1.0003`）
  - `C:\tmp\log-genflex186a1.26020.20261204.1415`（`2s43456a0/pnl/f01`）
  - 其余跨料号日志含 `fr4-f01`、`2s43446a0`、`2s43424a0`、`2s43412a0`、`2s43393a0`、`2s43334a0`
- **默认输出目录规范**：`D:/job/<JOB.upper()>/<JOB.upper()>_DRILL/`（支持 `XYTD_JOB_EXPORT_ROOT` 覆盖根目录，默认 `D:/job`）。
- **默认机台名**：`lt_excellon`。
- **文件名自动规则（100% 对齐实测日志）**：
  - `x_ppm = round((x_scale - 1.0) * 10000.0, 1)`、`y_ppm = round((y_scale - 1.0) * 10000.0, 1)`
  - 无涨缩（`abs(x_ppm) < 1e-6 and abs(y_ppm) < 1e-6`）：`f"{job.upper()} {layer.upper()}_.DRL"`（如 `2S43456A0 F01_.DRL`）
  - 带涨缩：`f"{job.upper()} {layer.upper()} X{x_ppm:+.1f}Y{y_ppm:+.1f}.DRL"`（如 `2S43456A0 F01 X+1.0Y+3.0.DRL`）

---

## 1. 上下文加载（`load_context`）
1. 通过 `client.get_active_context()` 获取当前活动 `(job, step)`。
2. 记原单位，切 `units,type=mm` 查询 `STEPS_LIST` 与 `matrix`（构造全部 `LayerMeta`），`finally` 还原 `inch`。
3. 返回 `OutputDrlContext(job, step, steps, layers, default_output_dir, default_machine="lt_excellon")`。

---

## 1.5 导出前的「删除重孔」前置（V1.9，默认必执行，无开关，只动所选层）
1. 顺序固定：`edit` → `pnl`（`DEDUP_STEPS`）。工单里没有的 Step 记一条「工单无此 Step，跳过删除重孔」并继续。
2. 每个 Step 先 `open_entity` 打开，再按矩阵 `gROWlayer_type=drill` 取该 Step 的钻孔层。
3. **参与层 = `request.layers` ∩ 该 Step 钻孔层**：只处理用户勾选要导出的层，未勾选的钻孔层一律不碰（V1.34 曾误用全部钻孔层，导致只勾 `f01` 时 `1.txt` 也被删）。交集为空时记「所选图层无钻孔层，跳过删除重孔」，导出照常进行。
4. 逐 Step 调用 `DeleteDupHoleService.run(job, step, 参与层)`，与「钻孔处理 → 删除重孔」完全同一套实现（`affected_layer` → `clear_layers` → `chklist_single` → `chklist_cupd` → `chklist_run` → 收尾清 `+++`）。
5. **fail-closed**：任一 Step 删除重孔失败（非零状态码 / 通信异常）立即返回失败，**不创建输出目录、不导出任何钻带**，回显里带上已完成步骤与失败原因。
6. 成功后把「`<step>：<层列表> 已删除重孔`」追加到结果消息，便于现场核对跑了哪些层。
7. 只清重孔，不改图层名、不改矩阵结构，因此不影响后续 `snapshot_export_files` 的差集判断。

---

## 2. 点击「导出钻带」后的执行步骤（`run`）
1. 参数校验（`step` 是否存在、所选层是否存在、层名是否与 `<L>_` 冲突）——**校验通过才进入删除重孔前置**：
   - `job`、`step`、`output_dir`、`machine`、`layers` 非空；
   - `x_scale > 0`、`y_scale > 0` 且均为有限浮点数；`angle` 在 `(0, 90, 180, 270)` 中；
   - 校验目标 Step 存在与所选全部层存在；检查所选层名不与 `<L>_` 临时层冲突。
2. 创建输出目录 `Path(output_dir).mkdir(parents=True, exist_ok=True)`，规范化 `dir_path = Path(output_dir).as_posix().rstrip("/")`。
3. 记录原单位 `COM get_units`，打开目标 Step `COM open_entity` + `AUX set_group`（非空时）。
4. 对每个选中的钻孔层 `L` 依次执行（严格对齐实测日志）：
   1. `COM units,type=inch`
   2. `COM display_layer,number=1,name=<L>,display=yes` → `COM work_layer,name=<L>`
   3. 定义临时平铺钻孔层 `tmp = f"{L}_"`；若 `<L>_` 已存在先在 `VOF` 下 `delete_layer` 再 `VON`。
   4. `COM create_layer,ins_layer=,layer=<L>_,context=misc,polarity=positive,type=signal`
   5. `COM matrix_layer_type,layer=<L>_,type=drill,matrix=matrix,job=<JOB>`
   6. `COM flatten_layer,target_layer=<L>_,source_layer=<L>`
   7. `COM display_layer,number=1,name=<L>_,display=yes` → `COM work_layer,name=<L>_`
   8. `COM ncset_cur,ncset=,layer=<L>_,step=<STEP>,job=<JOB>`
   9. 查 `DO_INFO -t ncset -e <JOB>/<STEP>/<L>_/<L>_ -d EXISTS`
   10. `COM ncset_cur,ncset=<L>_,layer=<L>_,step=<STEP>,job=<JOB>`（Genesis 内部自动创建同名 ncset）
   11. `COM ncd_set_machine,thickness=0,machine=<machine>`
   12. `COM ncset_units,units=mm`
   13. `COM ncd_auto_all,create_drill=no`
   14. `COM ncset_units,units=mm`
   15. `COM ncd_register,xscale=<x_scale:.4f>,yorigin=0,yoff=0,yscale_o=0,xorigin=0,xoff=0,yscale=<y_scale:.4f>,version=1,mirror=<yes|no>,angle=<angle>,xscale_o=0`
   16. `COM ncd_cre_drill`
   17. `COM ncset_units,units=mm`
   18. `COM ncd_ncf_export,stage=1,name=<export_filename>,dir=<dir_path>,split=1`
   19. 每层 `finally` 安全清理：
       - `COM display_layer,number=1,name=<L>,display=yes` → `COM work_layer,name=<L>`
       - `VOF` 下若 `<L>_` 存在则 `COM delete_layer,layer=<L>_`，随后 `VON`
       - `COM units,type=mm`
5. 最外层 `finally`：若原始单位为 `inch`，恢复 `COM units,type=inch`。
6. 统计实际产出 `.DRL` 文件列表，返回 `OutputDrlResult`。
