# 行为规格卡：批量拉边（`stretch_edge`）

2026-12-28 核对[拉边服务](../src/xytd_cam/modules/stretch_edge.py)（纯几何解析与拉伸规划见 [stretch_plan.py](../src/xytd_cam/modules/stretch_plan.py)）和[窗口](../src/xytd_cam/ui/stretch_edge_window.py)（布局与画布拆至 [stretch_edge_layout.py](../src/xytd_cam/ui/stretch_edge_layout.py)、[stretch_edge_canvas.py](../src/xytd_cam/ui/stretch_edge_canvas.py)、[stretch_edge_paint.py](../src/xytd_cam/ui/stretch_edge_paint.py)）。当前版本见[工具清单](../README.md#工具清单)。

> 所属侧栏分组：**单片处理**（位于「生成贴片图」之后）。
> 需求来源：`需求采集_未命名需求_20261210_155723`（开窗逐边 `move_triplet` 拉伸）、`需求采集_未命名需求_20261210_162243`（`snap_mode=edge` + `snap_layer=gko` 与 `snap_mode=profile`）及实机 `1s43529a0/edit` 只读探查验证。

---

## 1. 功能定位与核心规则

1. **适用场景**：面向 `edit` 等单板编辑环节，对当前工作层中**预先框选的多个闭合线段框**（如阻焊/覆盖膜开窗）批量精准拉伸指定边，消除人工用 `S+E`（`move_triplet`）逐边拖拽的重复劳动与精度误差。
2. **仅处理当前工作层预选闭合线框**：
   - 启动时通过 `COM get_work_layer` 自动获取当前工作层，并通过 `DO_INFO -t layer -e <job>/<step>/<work_layer> -d FEATURES -o select`（`units=mm`）读取已选图元。
   - 未选中任何图元时后端拦截并提示“当前工作层未选中闭合线框，请先框选闭合线段框。”（前端未就绪时兜底提示“请先在当前工作层框选闭合线框”）。
   - 识别到焊盘、圆弧、铜皮、文字等非线段图元，或线段端点构成开链、分叉、退化边时中止。闭合判断依据端点连接关系，未全面检查线段内部交叉。
3. **按几何重绘，不使用 `feat_index`**
   - 严禁透传 `DO_INFO -o feat_index` 给 `move_triplet` / `stretch_feat`；
   - 在 Python 中按端点容差（`0.005 mm`）聚类还原闭合多边形，计算各顶点坐标。至少一个框有变化时，删除全部预选线段，再按原符号、原极性逐段重绘全部选中框，包含未移动的框。
   - 未找到可拉边、被相邻框遮挡或位移均 `<= 0.0005 mm` 等情况下，若没有框发生变化则跳过删除与重绘。成功提示「已到位」不能证明所有边都命中了参照。

---

## 2. 拉伸模式与参考对象

### 2.1 拉伸模式（`mode`）
- **`auto_near`（自动贴边，默认）**：
  - 参数：`near_threshold_mm`（默认 `1.0 mm`，须 `> 0`，前端范围 `0.05~50.0 mm`）；
  - 对每个选中闭合框的 `top` / `bottom` / `left` / `right` 边，沿外法向检查：
    1. **防相邻框遮挡**：若同批选中的其他闭合框挡在该边与参考边之间（对应坐标投影重叠且更近），跳过该边不拉；
    2. **贴边命中**：沿外法向投影条带内最近候选距离 `<= near_threshold_mm`（含已伸出参考边外侧但在阈值内的边）时，按第 2.3 节取目标位置。
- **`manual_edges`（手动指定边）**：
  - 参数：`edges` 为 `("top", "bottom", "left", "right")` 的非空子集（前端默认勾选 `left` 边）；
  - 仅对勾选的边执行拉伸；当参考对象为 `profile` 或 `layer` 时**不受贴边距离阈值限制**（即使相距 `3 mm`、`10 mm` 也自动量距一步到位）；
  - 前端在「自动贴边 ↔ 固定增量（无基准）」之间互斥自动切换并给出状态提示。

### 2.2 参考对象（`ref_type`）
- **`profile`（板外形，默认）**：
  - **第 1 优先级（免保存实时轮廓）**。通过 `COM profile_to_rout,layer=<本次独立层名>,width=1` 导出内存中的异形 Profile，读取毫米 `FEATURES` 并归零线宽半宽，`profile_source = "live_profile"`。按[轮廓归属规则](../src/xytd_cam/modules/origin_profile_temp.py)确认新层及其清理。旧同名层不删除。回执不明、页面变化或清理失败时停止，核对现场后手动刷新。
  - **第 2 优先级（非空磁盘兜底）**。若 `profile_to_rout` 不可用，按[只读查找顺序](../src/xytd_cam/modules/profile_path.py)读取非空 ODB++ 磁盘文件 `<genesis_dir>/fw/jobs/<job>/steps/<step>/profile`（`UNITS=MM` 或默认英制 `INCH × 25.4`），`profile_source = "disk_profile"`。
  - **第 3 优先级（外接矩形回退）**：前两者均无有效轮廓时回退 `DO_INFO -t step -e <job>/<step> -d PROF_LIMITS`，并在 `warning_message` 提示。
- **`layer`（指定参考层图形边缘）**：
  - 参数：`ref_layer`（须存在，如 `gko`、`gtl`、`gbl`、`ct`、`mk` 等）；
  - 读取 `DO_INFO -t layer -e <job>/<step>/<ref_layer> -d FEATURES`（`units=mm`），解析 `#L`（含线宽半宽）、`#A`（圆弧离散含线宽半宽）、`#P`（圆/方/矩形/椭圆焊盘包围盒）、`#S`（Surface 多边形边界）。
- **`none`（无基准，仅 `manual_edges` 允许）**：
  - 直接按 `offset_mm`（须 `> 0`）沿勾选边的外法向向外扩（`direction="out"`）或向内缩（`direction="in"`）。无基准时每次按当前坐标增量拉伸，重复执行会累加。

### 2.3 目标方向与最边缘对齐规则
- **`direction = "out"`（向外，默认）**：沿该开窗边的外法向越过参考边缘最外极值再超出 `offset_mm`（默认 `0.3 mm`，`>= 0`，`0` 表示齐平；前端范围 `0.0~100.0 mm`，提供快捷芯片 `0 / 0.1 / 0.2 / 0.3`）：
  - `left`：`target_x = ref_edge_x - offset_mm`
  - `right`：`target_x = ref_edge_x + offset_mm`
  - `top`：`target_y = ref_edge_y + offset_mm`
  - `bottom`：`target_y = ref_edge_y - offset_mm`
- **`direction = "in"`（向内）**：留在参考边缘内侧 `offset_mm` 处（符号与上式相反）。
- **参考边取值**：将参考段（圆弧先离散）裁到投影区间，取各段沿目标方向的极值并排除未越过对边容差的候选。设最近距离为 `d_min`，仅在距离不超过 `d_min + 0.25 mm` 的候选中取最外极值（左、下取最小，右、上取最大）。
- **防反转守卫**：任一变动框的有向面积非正、宽度或高度 `<= 0.01 mm` 时，整体中止，不删除原线段。
- **共线分段**　同侧相邻线段共享顶点时，沿该轴只按原坐标平移一次。不同方向相交的顶点分别计算两轴，保持每段符号和极性。2026-12-21，[模拟测试](../tests/test_stretch_edge.py)已复核 10 × 10 mm 框顶边分两段、外拉 0.5 mm 的实际重绘命令，两段三个顶点均为 Y = 10.5 mm。另覆盖内缩、闭环首尾及相邻边，尚未实机验收。

---

## 3. Genesis COM 执行序列

1. `load_context(step=None)`：
   - 解析活动 `(job, step)`；列出 `steps` 与 `layers`；
   - `client.open_step(job, step)`；
   - `COM get_work_layer` 获取当前工作层；
   - 若工作层非空，查询 `DO_INFO -t layer -e <job>/<step>/<work_layer> -d FEATURES -o select`（`units=mm`），解析闭合线框数量与合法性；
   - 2026-12-27 更新。未取得合法闭合选框时，跳过 Profile 探测，界面显示“Profile 未检测”。先核对工作层、框选闭合线框再刷新。其他层已有闭框或 Step 已有 Profile 均不能代替当前选区。
   - 有合法选框才按第 2.2 节探测 Profile（`live_profile` / `disk_profile` / `prof_limits`）。探测后仍无有效参考时显示“Profile 不可用”。选择 Profile 作为参考时，未检测或不可用均不得执行拉边。
   - 加载会打开 Step，实时探测可能创建和删除临时层。按[通信规则](../docs/context/MAP.md#调用链)保留查询超时，禁止自动重发。回执不明时先按[安装与排障](../docs/context/RUNBOOK.md#安装与排障)复核现场。
2. `run(request)`：
   - 参数校验与实时重读当前工作层选中图元 + 参考几何；
   - 纯 Python 计算每个闭合框的新线段坐标并校验非反转；
   - 若 `modified_boxes == 0`，直接返回成功，不改选中图元。实时 Profile 探测仍可能创建和删除临时层。
   - 重绘前通过 [metric_units](../src/xytd_cam/core/genesis_client.py) 核实原单位和毫米切换结果。2026-12-21 [模拟回归](../tests/test_stretch_edge.py)覆盖切换后仍是英寸时保留选区、不删除或重绘线段。
     - 核对工单、Step、工作层、影响层、单位、选中数量和选中图元内容。内容变化时保留现场。复核到写入之间仍需避免切页或换选区。
     - 由外层 `preserve_editor_state` 严格读取和恢复现场，内层 `isolated_layer_scope(clear_selection=False, restore_state=False)` 保留预选，仅影响请求的工作层。
     - 发出 `sel_delete` 后复核选中数为零，否则不追加线段。
     - `cur_atr_reset`；
     - 逐段执行 `add_line,attributes=no,xs=...,ys=...,xe=...,ye=...,symbol=...,polarity=...`，坐标保留六位小数，不传 `dcode`，不复制原图元属性。
     - 逐段写入及收尾时复核目标页。仅在原页确认后尝试恢复现场与单位。失败时区分已回复、未确认和已完整重绘的范围，窗口需先刷新才能继续。见[切页与部分重绘测试](../tests/test_stretch_edge_protection.py)。

**异常边界**　删除后若重绘中断，工作层可能只剩部分新线段。恢复编辑器状态不会补回已删图元。先核对实际线框和选区，再决定恢复方式。真实 Genesis 能否一次撤销整批操作仍待实机验证。
