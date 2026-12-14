# 行为规格卡：网络对比（Netlist Compare V1.0）

- **需求来源**：`需求采集_网络对比_20261213_222645.zip`（2026-12-13 22:26，JOB=`2p43217a0`，STEP=`orig`/`edit`，16 条核心指令）。
- **目标**：在「单只处理」菜单新增「网络对比」工具，一键按录制命令链打开 Genesis 自带的 Netlist Compare 窗口，对比 orig（原稿）与 edit（编辑后）网络。
- **非目标**：不在本工具窗体里复刻/解析对比结果表（结果由 Genesis 窗口显示）；不改任何图元；不擅自增删录制里的命令或参数。

---

## 1. 命令链（逐字照录制，顺序固定）

| # | 命令 | 关键参数 |
| :-- | :--- | :--- |
| 1 | `script_run` | `name=C:/genesis/AutoCAM.LT/NetList.LT.exe`，`env1=JOB=<job>`，`env2=STEP=edit`，`env3=ver=<ver>`，`params=netlist` |
| 2 | `units` | `type=mm` |
| 3 | `info` | `-t step -e <job>/orig -d EXISTS` |
| 4 | `info` | `-t step -e <job>/edit -d EXISTS` |
| 5 | `info` | `units=mm`，`-t matrix -e <job>/matrix -d ROW` |
| 6 | `open_entity` | `name=matrix,type=matrix,iconic=no,job=<job>` |
| 7 | `matrix_layer_context` | `layer=gko,context=misc,matrix=matrix,job=<job>` |
| 8 | `matrix_page_close` | `matrix=matrix,job=<job>` |
| 9 | `netlist_page_open` | `job1=<job>,job2=<job>,set=yes` |
| 10 | `netlist_recalc` | `step=orig,layer_list=,type=cur,display=top` |
| 11 | `netlist_ref_update` | `source=cur,step=orig,radius=0,reduce=yes` |
| 12 | `netlist_recalc` | `step=edit,layer_list=,type=cur,display=bottom` |
| 13 | `netlist_ref_update` | `source=cur,step=edit,radius=0,reduce=yes` |
| 14 | `netlist_recalc` | `step=orig,layer_list=,type=ref,display=top` |
| 15 | `netlist_recalc` | `step=edit,layer_list=,type=ref,display=bottom` |
| 16 | `netlist_compare` | 全部 filter 参数照录制固定（见 1.2），`display=yes` |

- 每个命令都走 `checked_com`：非 `0` 状态码立即中止，不继续发后续命令。
- 全程 `units=mm`（`metric_units` 在 `finally` 恢复原单位）；命令 2 是录制里显式的一次 `units=mm`，照抄保留。

### 1.1 Genesis 通信铁律

- `script_run` 的 `name` **必须直传 EXE 路径**，绝不套 `.csh`（见 `genesis_pitfalls.md` 第 13 条）——否则子进程拿不到 COM 管道，全线失败。
- `env3=ver=<ver>`：`ver` 由界面输入框传入，录制中为空，默认留空。

### 1.2 netlist_compare 固定参数

`filter_attr_diff=no`、`type1=ref`、`step1=orig`、`filter_ignore_net_names=no`、`type2=ref`、
`filter_extra_on_pad=no`、`display=yes`、`filter_nfp=no`、`filter_cad_problem=no`、`step2=edit`、
`job1=<job>`、`job2=<job>`（录制中 job1/job2 是当前料号，运行时替换为实际 job）。

录制回显的配置文本仅存档，不作为命令参数发送：
`net_report_missing_extra=false`、`net_compare_ignore_inner_net_points=false`、
`net_report_cad_net_point_with_no_copper=false`、`net_filter_short_broken_options=No Filter`、
`net_enable_calculation_report=true`、`net_compare_to_consider_sm=false`。

---

## 2. 校验与拦截（fail-closed）

- `job` 为空 → 直接失败。
- 工单缺 `orig` 或 `edit` Step → 拦截，不发任何命令。
- 任一命令失败 → 中止，如实回报，不继续发对比命令。

---

## 3. 界面

- 「单只处理」组下新增「网络对比」子菜单项。
- 窗体：JOB 徽章 + `ver` 输入框（默认空）+ 对比 Step 提示（orig ↔ edit，固定不可改）+「开始对比 / 关闭」。
- 一键运行后状态行提示「已打开 Genesis 网络对比窗口（orig ↔ edit）」；失败走 `show_error`。

---

## 4. 测试要点

| 类型 | 用例 |
| :--- | :--- |
| 命令链 | 16 条命令顺序与录制一致（含首次 `get_units` 与末尾单位恢复） |
| 脚本直传 | `script_run.name` 为 NetList.LT.exe 且不含 `.csh`；`env1/2/3` 与 `params=netlist` 正确 |
| ver 透传 | 输入 ver 时 `env3=ver=<ver>`；留空为 `ver=` |
| 参数固定 | info 三条、matrix context=gko、recalc 的 step/type/display 四组合、ref_update 两组、compare 全部参数逐字 |
| 守卫 | 缺 Step / 空 job 拦截且不发命令；中途命令失败中止 |
| 上下文 | `metric_units` 恢复原单位；`load_context` 标记缺失 Step |

---

## 5. 历史实机记录

- **2026-12-13 22:26**：现场录制（JOB=2p43217a0），本规格据此定稿。
