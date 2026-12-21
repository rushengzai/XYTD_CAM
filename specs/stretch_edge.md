# 行为规格卡：批量拉边（`stretch_edge` V1.0）

> 所属侧栏分组：**单只处理**（位于「跑单体图」之后）。
> 需求来源：`需求采集_未命名需求_20261210_155723`（开窗逐边 `move_triplet` 拉伸）、`需求采集_未命名需求_20261210_162243`（`snap_mode=edge` + `snap_layer=gko` 与 `snap_mode=profile`）及实机 `1s43529a0/edit` 只读探查验证。

---

## 1. 功能定位与核心规则

1. **适用场景**：面向 `edit` 等单板编辑环节，对当前工作层中**预先框选的多个闭合线段框**（如阻焊/覆盖膜开窗）批量精准拉伸指定边，消除人工用 `S+E`（`move_triplet`）逐边拖拽的重复劳动与精度误差。
2. **仅处理当前工作层预选闭合线框**：
   - 启动时通过 `COM get_work_layer` 自动获取当前工作层，并通过 `DO_INFO -t layer -e <job>/<step>/<work_layer> -d FEATURES -o select`（`units=mm`）读取已选图元。
   - 未选中任何图元时拦截并提示“请先在当前工作层框选闭合线框”。
   - 若选区包含非 `#L` 图元（焊盘/圆弧/铜皮/文字）或未闭合孤立线段/T 型分叉，**安全拦截中止**，绝不误删任何图元。
3. **零 `feat_index` 几何重绘（遵循 `specs/genesis_pitfalls.md` 第 3 条）**：
   - 严禁透传 `DO_INFO -o feat_index` 给 `move_triplet` / `stretch_feat`；
   - 在 Python 中按端点容差（`0.005 mm`）聚类还原闭合多边形 → 精确计算目标边平移后的新顶点坐标 → 校验选区计数未变后一次性 `sel_delete` 并 `add_line` 原符号/原极性精确重绘（在 Genesis 中可一步 `Ctrl+Z` 整批撤销）。
   - 若全部选中闭合框均已到达目标位置（位移 `<= 0.0005 mm`），**不执行删除与重绘**，直接返回成功并提示已到位。

---

## 2. 拉伸模式与参考对象

### 2.1 拉伸模式（`mode`）
- **`auto_near`（自动贴边，默认）**：
  - 参数：`near_threshold_mm`（默认 `1.0 mm`，须 `> 0`）；
  - 对每个选中闭合框的 `top` / `bottom` / `left` / `right` 边，沿外法向检查：
    1. **防相邻框遮挡**：若同批选中的其他闭合框挡在该边与参考边之间（对应坐标投影重叠且更近），跳过该边不拉；
    2. **贴边命中**：沿外法向投影条带内存在距离当前边 `<= near_threshold_mm` 的参考边缘（含已伸出参考边外侧但在阈值内的边，保证幂等防叠加），命中后按目标位置拉到位。
- **`manual_edges`（手动指定边）**：
  - 参数：`edges` 为 `("top", "bottom", "left", "right")` 的非空子集；
  - 仅对勾选的边执行拉伸；当参考对象为 `profile` 或 `layer` 时**不受贴边距离阈值限制**（即使相距 `3 mm`、`10 mm` 也自动量距一步到位）。

### 2.2 参考对象（`ref_type`）
- **`profile`（板外形，默认）**：
  - **第 1 优先级（免保存实时轮廓）**：通过 `COM profile_to_rout,layer=__xytd_prof_<pid>,width=1` 直接导出 Genesis 内存中最新异形 Profile（含直线、斜边、圆弧 `#A`，即使刚新建/修改 Profile 未保存也可立即获取，且不改变当前工作层与选区）→ `DO_INFO -d FEATURES`（`units=mm`）解析并归零线宽半宽 → `finally` 立即清理临时层，`profile_source = "live_profile"`；
  - **第 2 优先级（非空磁盘兜底）**：若 `profile_to_rout` 不可用，读取非空 ODB++ 磁盘文件 `<genesis_dir>/fw/jobs/<job>/steps/<step>/profile`（`UNITS=MM` 或默认英制 `INCH × 25.4`），`profile_source = "disk_profile"`；
  - **第 3 优先级（外接矩形回退）**：前两者均无有效轮廓时回退 `DO_INFO -t step -e <job>/<step> -d PROF_LIMITS`，并在 `warning_message` 提示。
- **`layer`（指定参考层图形边缘）**：
  - 参数：`ref_layer`（须存在，如 `gko`、`gtl`、`gbl`、`ct`、`mk` 等）；
  - 读取 `DO_INFO -t layer -e <job>/<step>/<ref_layer> -d FEATURES`（`units=mm`），解析 `#L`（含线宽半宽）、`#A`（圆弧离散含线宽半宽）、`#P`（圆/方/矩形/椭圆焊盘包围盒）、`#S`（Surface 多边形边界）。
- **`none`（无基准，仅 `manual_edges` 允许）**：
  - 直接按 `offset_mm`（须 `> 0`）沿勾选边的外法向向外扩（`direction="out"`）或向内缩（`direction="in"`）。

### 2.3 目标方向与最边缘对齐规则
- **`direction = "out"`（向外）**：沿该开窗边的外法向越过参考边缘最外极值再超出 `offset_mm`（`offset_mm >= 0`，`0` 表示齐平）：
  - `left`：`target_x = ref_edge_x - offset_mm`
  - `right`：`target_x = ref_edge_x + offset_mm`
  - `top`：`target_y = ref_edge_y + offset_mm`
  - `bottom`：`target_y = ref_edge_y - offset_mm`
- **`direction = "in"`（向内）**：留在参考边缘内侧 `offset_mm` 处（符号与上式相反）。
- **斜边与圆弧最边缘策略**：
  - 当参考边在选中边的投影区间内包含斜边或圆弧段时，取该局部参考段在投影区间内沿目标方向的最边缘极值作为 `ref_edge`（如 `left` 取最小 X、`right` 取最大 X、`top` 取最大 Y、`bottom` 取最小 Y）。
- **防反转守卫**：拉伸/内缩完成后，任意闭合框的宽度或高度若 `<= 0.01 mm`（发生反转或塌缩），整体中止不写入并返回清晰错误提示。
- **共线分段**　同侧相邻线段共享顶点时，沿该轴只按原坐标平移一次。不同方向相交的顶点分别计算两轴，保持每段符号和极性。2026-12-21，[模拟测试](../tests/test_stretch_edge.py)已复核 10 × 10 mm 框顶边分两段、外拉 0.5 mm 的实际重绘命令，两段三个顶点均为 Y = 10.5 mm。另覆盖内缩、闭环首尾及相邻边，尚未实机验收。

---

## 3. Genesis COM 执行序列

1. `load_context(step=None)`：
   - 解析活动 `(job, step)`；列出 `steps` 与 `layers`；
   - `client.open_step(job, step)`；
   - `COM get_work_layer` 获取当前工作层；
   - 若工作层非空，查询 `DO_INFO -t layer -e <job>/<step>/<work_layer> -d FEATURES -o select`（`units=mm`），解析闭合线框数量与合法性；
   - 探测真实异形 `profile` 可用性（`disk_profile` / `prof_limits`）。
2. `run(request)`：
   - 参数校验与实时重读当前工作层选中图元 + 参考几何；
   - 纯 Python 计算每个闭合框的新线段坐标并校验非反转；
   - 若 `modified_boxes == 0`，直接返回成功（不执行任何写命令）；
   - 进入 `with client.metric_units(cleanup_errors):`：
     - 校验 `get_select_count` 与解析到的选中线段数一致；
     - `affected_layer,affected=no,mode=all` → `display_layer` + `work_layer` + `affected_layer,mode=single,affected=yes`；
     - `sel_delete`；
     - `cur_atr_reset`；
     - 遍历全部选中框重绘每条线段：`add_line,attributes=no,xs=...,ys=...,xe=...,ye=...,symbol=...,polarity=...,dcode=0`；
     - `finally`：`cur_atr_reset` → `affected_layer,affected=no,mode=all`。
