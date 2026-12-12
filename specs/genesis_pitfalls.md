# Genesis 2000 实机协议红线与防坑清单

> 本清单全部沉淀自 `D:\XYTD_CAM` 实机踩坑与本机 `C:\genesis\fw\jobs\mb`、`C:\tmp\log-genflex*` 真实日志验证。
> **规范要求**：每开发一个新模块或出具一份后端施工单前，必须逐条对照核查，避免仅靠 Mock 单测漏掉 Genesis 隐性行为。

---

## 1. 单位与 Symbol 陷阱

1. **公制 `units=mm` 下 `add_pad` 符号数字单位是微米（µm），不是英制 mil**（实机血泪：`V1.4 → V1.5`）
   - 磁盘文件 `layers/*/features` 默认 `UNITS=INCH`，其中的 `r78.74`（78.74 mil = Ø2.0 mm）、`donut_r125.984x114.173` 是英制 mil 符号名。
   - 当脚本进入 `with client.metric_units():`（`COM units,type=mm`）后，`add_pad` 里的符号数字会被 Genesis 当成 **µm（1/1000 mm）**；若直接传 `r78.74` 会缩小 **25.4 倍**成 `0.079 mm` 针尖红点！
   - **正确写法**：公制下必须使用微米符号，如 `r2000`（Ø2.0 mm）、`r2500`（Ø2.5 mm）、`r1500`（Ø1.5 mm）、`r1000`（Ø1.0 mm）、`donut_r3200x2900`、`donut_r2000x1000`。
   - 坐标参数（`x`/`y`/`xs`/`ys`/`xe`/`ye`）与 `add_text` 的 `x_size`/`y_size` 在 `units=mm` 下单位为 **mm**。

2. **严禁硬依赖 `mb` 模板私有 Symbol**
   - `C:\genesis\fw\jobs\mb\symbols\` 中的 `mjk`、`mk-1` 属于 Job 私有符号，非 `mb` 拷贝料号不存在，调用会报错。
   - **正确写法**：使用 Genesis 内置标准符号（如 `mjk` 等效 `donut_r3200x2900`，`mk-1` 等效 `donut_r2000x1000`）。

---

## 2. 特征选择与索引陷阱

3. **禁止透传 `DO_INFO -d FEATURES -o feat_index` 序号给 `stretch_feat` 等索引类命令**（实机血泪：`V1.1 → V1.2`）
   - `DO_INFO -d FEATURES -o feat_index` 返回 **1-based** 索引，而 `stretch_feat` 等编辑命令接收 **0-based** 索引，且删改后存在空洞错位，直接透传会误改相邻图元（如把顶横线扭成竖线）。
   - **正确写法**：采用**零索引依赖方案**——单层工作 + `filter_set(feat_types=...)` + 紧贴窄框选区 + `get_select_count` 严格守卫（如 `selected != 1` 立即中止）+ `sel_delete` / 原位重绘或 `sel_change_txt`。

4. **`#T` 文本图元双格式兼容**
   - `DO_INFO -d FEATURES` 输出的文本行可能为两列 `<angle> <Y|N>`，也可能为单列 `orient (0..7)`（`0..3` 不镜像，`4..7` 镜像）。解析器必须同时兼容两种格式，禁止写死单列或双列。

5. **`sel_break` 后选中状态会清空，转焊盘前须做条带清净校验**
   - `sel_break` 执行完后必须切 `filter_set(feat_types="line")` 重新框选笔画线段再执行 `sel_line2pad`；打散前先校验目标条带内原有线段数为 `0`，防止把无关线路误转焊盘。

6. **`COM add_line` 严禁传递 `dcode` 参数，且实时异形 Profile 须优先走 `profile_to_rout`**（实机血泪：`V1.10 → V1.11`）
   - `DO_INFO -d FEATURES` 输出的 `#L` 行尾包含 `dcode` 字段，但 `COM add_line` **不接受 `dcode` 参数**，传入 `dcode=0` 会直接触发状态码 **`8007`**；合法参数仅限 `attributes, xs, ys, xe, ye, symbol, polarity`。
   - 新建或修改 Profile 后未执行 Save 时，磁盘 `steps/<step>/profile` 为 0 字节空文件或旧数据；**实机已验证**使用 `COM profile_to_rout,layer=<tmp>,width=1` 可直接导出内存中最新未保存的完整异形 Profile（含 `#L` 直线与 `#A` 圆弧），不改变当前工作层与选区，读取后在 `finally` 中 `delete_layers_quietly` 清理即可。

7. **`COM output` 导出 `format=DXF` 会忽略 `output_layer_set` 的 `x_scale`/`y_scale`**（实机验证：`V1.11 → V1.12`）
   - Gerber 274X 与 Excellon 钻带（`ncd_register`）原生支持缩放参数，但 Genesis 2000 的 DXF 输出引擎会忽略 `output_layer_set` 里的 `x_scale`/`y_scale`，直接输出 1:1 图形。
   - **正确写法**：在目标 Step 将待导出层通过 `COM flatten_layer` 压平到临时层（先按子 Step 做完轮廓预处理再在目标 Step 压平，避免遗漏 S&R 子板），用 `affected_layer` 批量选中后绕统一锚点（优先 `PROF_LIMITS` 中心）执行一次 `COM sel_transform,mode=anchor,oper=scale,duplicate=no,...`，随后 `output_layer_set` 固定传 `x_scale=1,y_scale=1` 导出并在 `finally` 删除临时层。

---

## 3. 上下文、Gateway 与 `DO_INFO` 陷阱

8. **`gateway.exe -> COM script_run` 存在旧窗口组 `group` 残留**（实机血泪：`V1.6 → V1.7`）
   - 通过外部侧栏触发 `COM script_run` 时，Genesis 不注入 `JOB`/`STEP` 环境变量，且默认脚本组可能停留在用户已关闭（`editor_page_close`）的旧 `group` 上，导致裸调 `COM display_get_conf` 反复返回旧 Step（如关掉 `pnl` 新开 `edit` 仍认成 `pnl`）。
   - **正确写法**：统一走 `GenesisClient.get_active_context()`（内置活跃日志状态机 + `DO_INFO -d EXISTS` 交叉纠偏），且所有按 Step 执行的业务弹窗顶栏均须提供可切换 `STEP` 下拉框兜底。

9. **严禁执行无 `-d` 参数的全量 `DO_INFO -t job`**（实机挂起教训）
   - 不带 `-d` 的 `DO_INFO -t job -e <job>` 在实机 Genesis 中极易长时间阻塞甚至挂起网关通道。
   - **正确写法**：所有 `DO_INFO` 查询必须精确指定 `-d` 字段（如 `-d ROW`、`-d STEPS_LIST`、`-d PROF_LIMITS`、`-d LIMITS`、`-d EXISTS`、`-d SR`、`-d FEATURES`）。

10. **Windows NTFS 活跃日志目录项缓存滞后**（实机排查教训）
    - Genesis 持续写入 `C:\tmp\log-genflex*.<PID>` 不关闭句柄时，`os.scandir` / `Get-ChildItem` 返回的大小和时间戳可能严重滞后。
    - **正确写法**：定位或轮询活跃日志必须对文件显式调用 `os.stat()`，并以只读共享打开读取，绝不锁句柄或重命名。

11. **`gateway.exe WHO` 并发查询会暴露临时 `gateway<PID>@<HOST>` 句柄**（实机血泪：`V1.18 → V1.19`）
    - 当侧栏定时心跳与工具 RPC 瞬态并发调用 `gateway.exe` 时，`WHO` 列表会把另一个临时 `gateway.exe` 自身客户端句柄（如 `gateway24716@HOST`）排在真实会话 `1@HOST` 之前；直接向其发送 `COM script_run` 会死等超时。
    - **正确写法**：`GatewayClient.list_sessions()` 必须忽略大小写过滤 `^gateway\d+@`，仅保留真实 Genesis 编辑器会话。

12. **旋转/翻转从属 Step（Dependent Step）导致 `48025` 与 `40025`**（实机血泪：`V1.19 → V1.20`）
    - 拼板包含由源 Step 旋转或翻转派生的从属 Step（系统属性 `.rotated_of` / `.flipped_of` 非空，如 `edit_rot10`）时：若从属 Step 处于过期未同步状态，执行 `COM output` 报 **`48025`**（`Dependent step error`）；若直接对从属 Step 写临时层（如 `sel_copy_other` / `flatten_layer`），报 **`40025`**（`Changing a dependent entity is not allowed`）。
    - **正确写法**：统一调用 `GenesisClient.resolve_dependent_steps()` 与 `sync_dependent_steps()`（按源在前的拓扑序执行 `COM update_dependent_step,job=<job>,step=<dep>`）；DXF 轮廓预处理绝不直接编辑从属 Step，而是改对其源 Step（如 `edit`）预处理后再调用 `update_dependent_step` 将临时轮廓层精准旋转投影到从属 Step，删完临时层后再次同步不留过期态。

---

## 4. 厂内标准层名语义对照（严禁再用“防焊”）

11. **矩阵 `TYPE` 不等于厂内真实工艺名称**（`V1.3` 全仓纠偏）
    - 矩阵里 `ct`/`cb` 与 `ym-1`/`ym-2` 同标为 `SOLDER_MASK`，`ly1`/`ly2` 标为 `SILK_SCREEN`，`gts`/`gbs` 标为 `DOCUMENT`。
    - **厂内唯一权威映射（维护于 `src/xytd_cam/ui/base_dialog.py`）**：
      - `ct` / `cb` → **阻焊**（严禁写成“防焊”）
      - `gts` / `gbs` → **阻焊油墨**
      - `ly1` / `ly2` → **绿油**
      - `ym-1` / `ym-2` → **电磁膜**（不属于阻焊快捷筛选）
    - **底层镜像默认识别**：`side == "bottom"` 或层名属于 `cb`/`ym-2`/`ly2`/`gbl`/`gbs`/`gbo`/`gbp`/`b`/`cad-b`/`gw-gbo`/`gw-gbp`/`gko-gbl`。

---

## 5. 打包、系统兼容与部署红线

12. **PE 子系统绝对不可搞反**：
    - `XYTD_Runner.exe`（由 Genesis `COM script_run` 管道拉起）必须为 **Console (`Subsystem == 3`)**；若误用 GUI (`Subsystem == 2`) 会导致 Genesis `tcsh` 管道死锁。
    - `XYTD_Dock.exe` 与 `XYTD_CAM_Setup_*.exe` 为 **GUI (`Subsystem == 2`)**；`xytd_dock.csh` 必须纯 **LF** 换行且带 `&` 后台启动后 `exit`。
13. **Windows 7 64 位兼容红线**：
    - 锁定 **Python 3.8 64-bit (`py -3.8`) + PyQt5 5.15**；
    - 禁止使用 `WA_TranslucentBackground` 无边框透明窗体；
    - Win32 `ctypes` 调用显式声明 `wintypes.HWND` 防 64 位句柄截断；
    - 严禁修改 `C:\genesis\e105\`，安装路径与源码路径严禁含中文或空格。
