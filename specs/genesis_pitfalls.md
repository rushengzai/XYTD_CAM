# Genesis 2000 实机隐式行为与运行期防坑清单

> 本清单仅保留**无法由静态门禁自动拦截**的 Genesis e105 运行期行为与实机口径（已被 `scripts/check_release.py` 或 `tests/test_installer.py` 强制执行的红线——如禁用词、`WA_TranslucentBackground`、`add_line` 禁 `dcode`、无 `-d` 的 `DO_INFO -t job`、禁 `mb` 私有符号、`hiddenimports` 同步、PE 子系统、`.csh` 纯 LF——已移除，不再重复维护）。

---

## 1. 单位与图元寻址（Anti-Corruption Layer / Semantic Locator）

1. **公制 `units=mm` 下 `add_pad` 符号数字单位是微米（µm），不是英制 mil**（实机：`V1.4 → V1.5`）
   - 磁盘 `layers/*/features` 默认 `UNITS=INCH`，其中 `r78.74`（78.74 mil = Ø2.0 mm）为英制符号名；进入 `with client.metric_units():`（`COM units,type=mm`）后，`add_pad` 符号数字按 **µm** 解析，透传 `r78.74` 会缩小 **25.4 倍**。
   - **正确写法**：公制下使用微米符号（如 `r2000`、`donut_r3200x2900`）；坐标与 `add_text` 尺寸单位为 **mm**。

2. **禁止透传 `DO_INFO -d FEATURES -o feat_index` 给 `stretch_feat` 等索引命令**（实机：`V1.1 → V1.2`）
   - `feat_index` 返回 1-based，编辑命令吃 0-based 且删改后产生空洞错位。
   - **正确写法（Semantic Locator）**：单层工作 + `filter_set(feat_types=...)` + 紧贴窄框选区 + `get_select_count` Fail-Closed 守卫（如 `selected != 1` 立即中止）+ 原位重绘或 `sel_change_txt`。

3. **`#T` 文本图元双格式兼容**
   - `DO_INFO -d FEATURES` 的文本行可能为两列 `<angle> <Y|N>`，也可能为单列 `orient (0..7)`（`0..3` 不镜像，`4..7` 镜像）；解析器必须双兼容。

4. **实时异形 Profile 优先走 `profile_to_rout`**（实机：`V1.10 → V1.11`）
   - 新建/修改 Profile 未 Save 时磁盘 `steps/<step>/profile` 为空或旧值；使用 `COM profile_to_rout,layer=<tmp>,width=1` 读取内存中最新 `#L`/`#A` 轮廓，并在 `finally` 中 `delete_layers_quietly` 清理。

5. **`COM output` 导出 `format=DXF` 忽略 `output_layer_set` 缩放参数**（实机：`V1.11 → V1.12`）
   - 非 1:1 涨缩 DXF 须先按子 Step 轮廓预处理、在目标 Step `flatten_layer` 压平至临时层，再经 `affected_layer` 绕统一锚点（优先 `PROF_LIMITS` 中心）批量 `sel_transform(..., oper=scale, duplicate=no)`，导出后在 `finally` 删除临时层。

---

## 2. 隐式全局状态与作用域隔离（Implicit Global State / Scoped Isolation）

6. **编辑/选中命令必须先做重置前导（Reset Preamble），严防状态泄露（State Bleed）**（实机：`V1.45 → V1.47`）
   - `sel_cut_data`、`sel_delete`、`sel_line2pad` 等作用于 Genesis 全局选中集与 `affected_layer`；界面残留 GTL/GBL 选中项会被静默改写。
   - **正确写法**：执行前严格做 `affected_layer(no,all)` → `affected_layer(yes,single,<target>)` → `sel_clear_feat` → `sel_all_feat`，并在 `try...finally` 复位 `sel_clear_feat` + `affected_layer(no,all)`；`sel_break` 会清空选中态，转焊盘前须校验条带清净（原有线段数为 `0`）并重新框选。

7. **`gateway.exe -> COM script_run` 旧 `group` 残留与日志状态重建**（实机：`V1.6 → V1.7`）
   - 外部拉起脚本不注入 `JOB`/`STEP`，默认脚本组可能滞留已关闭的旧 `group`；统一走 `GenesisClient.get_active_context()`（Event-Sourced 活跃日志状态机 + `DO_INFO -d EXISTS` 纠偏），且按 Step 执行的窗体顶栏须提供 `STEP` 下拉切换兜底。

8. **Windows NTFS 活跃日志目录项缓存滞后**
   - Genesis 持续写入 `C:\tmp\log-genflex*.<PID>` 不关句柄时，`scandir` 返回的大小/时间戳会滞后；定位活跃日志必须显式 `os.stat()` 并以共享读/删方式打开，绝不锁句柄或重命名。

9. **`gateway.exe WHO` 并发污染临时 `gateway<PID>@<HOST>` 句柄**（实机：`V1.18 → V1.19`）
   - `GatewayClient.list_sessions()` 必须过滤 `^gateway\d+@`，仅保留真实编辑器会话。

---

## 3. 管道契约、DAG 拓扑与 DFM 检查表协议

10. **旋转/翻转从属 Step（Dependent Step）导致 `48025` 与 `40025`**（实机：`V1.19 → V1.20`）
    - 过期从属 Step 导出报 `48025`，直接写入从属 Step 报 `40025`。
    - **正确写法（DAG Topological Invalidation）**：统一调用 `GenesisClient.resolve_dependent_steps()` 与 `sync_dependent_steps()` 按源在前拓扑序更新；DXF 轮廓预处理改对源 Step 执行后再 `update_dependent_step` 投影，清理临时层后再次同步。

11. **`COM script_run` 必须直传 `.exe`，禁套 `.csh` 包装**（实机：`V1.27 → V1.29`）
    - `script_run` 把被调进程 `stdin/stdout` 直连 Genesis `@%#%@` 管道；套 `.csh` 重定向会立刻切断管道导致全线 `EOF`，无重定向后台 `&` 则会让 `get.exe` 单线程死锁。
    - `10004` 是脚本执行失败码（常见于 Genesis 存在未关闭交互弹窗），遇错先查弹窗与参数，切勿改启动方式。

12. **任何非零错误码都会令 Genesis 单方面关闭 `script_run` 管道（`[Errno 22]`）**（实机：`V1.30 → V1.37`）
    - 一次失败后**禁止在同一会话内循环重试**；`finally` 补偿清理（`chklist_close`、`affected_layer(no,all)`、删临时层）仍须执行并如实记录因断管失败的清理项。

13. **DFM 检查表参数语法与调用时序**（实机：`V1.30 → V1.41`）
    - `chklist_cupd` 的 `params` 必须整体再套一层外层括号（`params=((a=1)(b=2))`），单括号稳定报 `58010`。
    - `chklist_res_exp` 必须在 `chklist_res_show` 打开结果窗口之后执行，否则报 `58001`；导出文件同时在 `C:/genesis/tmp` 与 `C:/genesis/share/tmp`（按 `genesis_roots()` 动态解析）兜底查找；收尾先 `chklist_res_close(mode=close)` 再 `chklist_close`。

14. **读层 `features` 路径、目录优先级与字段口径**（实机：`V1.41 → V1.42`）
    - `GENESIS_EDIR` 指向程序目录（如 `C:/genesis/e105`），数据根为上一级（`fw/jobs` 所在目录），统一走 `genesis_roots()` 解析。
    - 同层存在 `layers/gtl` 与旧备份 `layers/1.gtl` 时优先同名目录，仅带前缀时取最新修改。
    - `features` 行尾 `<dcode>` 是孔径编号，符号索引在线段第 6 列、圆弧第 8 列；最小线宽按全部线路层 Lines List 最小 D 码跨层取最小（不以 `Conductor width` 首处测量替代）。

---

## 4. 厂内标准层名业务语义（唯一代码真源：`src/xytd_cam/ui/base_dialog.py`）

- 矩阵 `gROWlayer_type` 不等于厂内工艺名（`ct/cb` 与 `ym-1/ym-2` 同标 `SOLDER_MASK`，`ly1/ly2` 标 `SILK_SCREEN`，`gts/gbs` 标 `DOCUMENT`）：
  - `ct` / `cb` → **阻焊**；`gts` / `gbs` → **阻焊油墨**；`ly1` / `ly2` → **绿油**；`ym-1` / `ym-2` → **电磁膜**（不归入阻焊快捷筛选）。
- 底层镜像识别与层徽章映射直接复用 `base_dialog.py`，禁止业务模块另写一份。
