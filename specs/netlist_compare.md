# 行为规格卡：网络对比（Netlist Compare V1.1）

- **需求来源**：`需求采集_网络对比_20261213_222645.zip`（2026-12-13 22:26，JOB=`2p43217a0`，STEP=`orig`/`edit`）。
- **目标**：在「单只处理」菜单提供「网络对比」工具，使用纯原生 Genesis COM 命令打开 Genesis 自带 Netlist Compare 窗口对比 `orig` 与 `edit` 网络，摆脱对外部 `C:/genesis/AutoCAM.LT/NetList.LT.exe` 的强依赖与重复执行。
- **非目标**：不在本工具窗体里复刻/解析对比结果表（结果由 Genesis 窗口显示）；不改任何铜皮/线路图元。

---

## 1. 原生命令链（去壳自研，零外部脚本依赖）

| # | 命令 | 关键参数 | 说明 |
| :-- | :--- | :--- | :--- |
| 1–3 | `open_entity` / `matrix_layer_context` / `matrix_page_close` | `layer=<gko>, context=misc` | 仅当料号存在 `gko`（大小写不敏感匹配原名）时执行；无 `gko` 时跳过并记录说明 |
| 4 | `netlist_page_open` | `job1=<job>, job2=<job>, set=yes` | 打开 Genesis 网络对比窗口 |
| 5 | `netlist_recalc` | `step=<orig>, layer_list=, type=cur, display=top` | 重算 `orig` 当前网络 |
| 6 | `netlist_ref_update` | `source=cur, step=<orig>, radius=0, reduce=yes` | 更新 `orig` 参考网络 |
| 7 | `netlist_recalc` | `step=<edit>, layer_list=, type=cur, display=bottom` | 重算 `edit` 当前网络 |
| 8 | `netlist_ref_update` | `source=cur, step=<edit>, radius=0, reduce=yes` | 更新 `edit` 参考网络 |
| 9 | `netlist_recalc` | `step=<orig>, layer_list=, type=ref, display=top` | 载入 `orig` 参考网络 |
| 10 | `netlist_recalc` | `step=<edit>, layer_list=, type=ref, display=bottom` | 载入 `edit` 参考网络 |
| 11 | `netlist_compare` | 全部 filter 参数照录制固定（见 1.1），`display=yes` | 执行对比并由 Genesis 窗口高亮展示 |

- 每个命令均走 `checked_com`，遇到非 `0` 状态码立即中止。
- Step 名按大小写不敏感匹配 `STEPS_LIST` 并全程保留真实大小写名称（如 `ORIG` / `EDIT`）。

### 1.1 netlist_compare 固定参数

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
- 加载和执行分别按[当前命名配置](../docs/context/MAP.md#配置与日志)及工单实际 Step 解析原稿与单片。自定义原稿为 `pcs`、单片为 `unit` 时，只有 `PCS` 和 `pnl` 的工单按缺少 `unit` 停止。旧配置中两端显式指定同一 Step 时也停止，不改矩阵、不更新参考网络。2026-12-21，[模拟测试](../tests/test_netlist_compare.py)已覆盖两种情况及加载后配置变化，尚未实机验收。
- 任一命令失败 → 中止，如实回报，不继续发对比命令。

---

## 3. 界面

- 「单只处理」组下提供「网络对比」子菜单项。
- 窗体：JOB 徽章 + 顶栏刷新 + 对比 Step（`orig ↔ edit`）+ 就绪/缺 Step 提示 + 「开始对比 / 关闭」。
- 缺 `orig` 或 `edit` 时主按钮自动禁用并标红提示，补齐后点顶栏「刷新」即可解锁运行；一键运行后状态行提示「已打开 Genesis 网络对比窗口」，失败走 `show_error`。

---

## 4. 测试要点

| 类型 | 用例 |
| :--- | :--- |
| 命令链 | 有 gko 时按上表发送 11 条原生命令，英寸模式下也无需绑定 Graphic Editor Step 组 |
| 脚本直传 | `script_run.name` 为 NetList.LT.exe 且不含 `.csh`；`env1/2/3` 与 `params=netlist` 正确 |
| ver 透传 | 输入 ver 时 `env3=ver=<ver>`；留空为 `ver=` |
| 参数固定 | info 三条、matrix context=gko、recalc 的 step/type/display 四组合、ref_update 两组、compare 全部参数逐字 |
| 守卫 | 缺 Step / 空 job 拦截且不发命令；中途命令失败中止 |
| 上下文 | `load_context` 标记缺失 Step |

---

## 5. 历史实机记录

- **2026-12-13 22:26**：现场录制（JOB=2p43217a0），本规格据此定稿。
