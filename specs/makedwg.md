# 行为规格卡：跑单体图（MakeDwg V1.0）

- **对标旧脚本**：`C:/Genesis/AutoCAM.LT/makedwg.LT.exe`（`autocam.db` `Id=218`, `ItemName=makedwg`）
- **证据来源**：`C:\tmp\log-genflex186a1.15944.20261203.1955`（双面 `2s43446a0`）、`C:\tmp\log-genflex186a1.12644.20261201.1556`（单面 `1s43401a0`）、`C:\tmp\log-genflex186a1.15748.20261008.1856`（`solder_mask` 轮廓化分支）、`C:\tmp\log-genflex186a1.14112`（当前 `2s43462a0` 启动日志）
- **一期策略**：100% 严格复刻原版算法与交互，抬头更换为「鑫盈通达工程自动化」+ XYTD Logo；参数增减留待二期迭代。

## 1. 启动前置检查与列表装载
1. 从环境变量读取 `JOB`、`STEP`（大小写保持 Genesis 传入值，内部实体名按实际值调用）。
2. `COM delete_unused_sym,job=<JOB>`
3. `DO_INFO -t layer -e <JOB>/<STEP>/gko -d EXISTS`：若 `gko` 不存在，弹窗提示并中止。
4. `DO_INFO -t matrix -e <JOB>/matrix -d ROW`：获取所有有效层（`gROWname` 列表，过滤空行）。
5. 逐层获取 `CONTEXT`（以及 `TYPE`、`SIDE`，可直接由 matrix `ROW` 返回的 `gROWcontext` / `gROWlayer_type` / `gROWside` 或逐层 `DO_INFO` 取得），初始化界面列表并默认选中 `context == board` 的层。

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
8. 遍历用户选中的每一层 `L`（按列表顺序，索引 `i = 0, 1, 2, ...`）：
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
   8. 3 列网格排版（每行固定 `3` 列，行列间距 `20.0 mm`）：
      - `col = i % 3`，`row = i // 3`
      - `dx = col * (cell_w + 20.0)`
      - `dy = row * (cell_h + 20.0)`
   9. 选 `<PID>` -> `COM sel_move_other,rotation=0,x_anchor=0,dy=<dy>,mirror=none,target_layer=<STEP>-dwg,dx=<dx>,invert=no,y_anchor=0,size=0`
   10. `affected_layer,affected=no,mode=all` + `clear_layers`
9. 收尾清理与显示（用 `try ... finally` 确保异常也尽量清理临时层）：
   - `COM delete_layer,layer=<PID>gko`
   - `COM delete_layer,layer=<PID>`
   - `COM display_layer,number=1,name=<STEP>-dwg,display=yes`
   - `COM work_layer,name=<STEP>-dwg`
   - `COM zoom_home`
