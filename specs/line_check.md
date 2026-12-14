# 线宽线距检查（`line_check`）

单只处理 · 自研重写。按现场录制（2026-12-13 20:24）驱动 Genesis 的**信号层分析检查表**
`valor_analysis_signal`，跑完导出 DFM 报告，解析并并列显示**最小线距**与**最小线宽**及其出现处数。

## 1. 可选层范围

- 固定白名单：`GTL`、`GBL`、`L2` … `L11`（顺序即显示顺序），**其他层不显示**。
- 同时要求矩阵 `layer_type` 为 `signal` 或 `mixed`；层名大小写不敏感，但回传用矩阵里的真实层名。
- 默认全选（只读检查无风险，与「删除重孔」默认全不勾相反）。

## 2. 命令序列（逐条对齐录制）

```text
COM chklist_single,action=valor_analysis_signal,show=no
COM chklist_erf,chklist=valor_analysis_signal,nact=1,erf=Outer (Mils)
COM chklist_cupd,chklist=valor_analysis_signal,nact=1,params=((pp_layer=GTL;GBL;L2)(pp_spacing=254)…),mode=regular
COM chklist_run,chklist=valor_analysis_signal,nact=1,area=profile
# 必须先 res_show 打开结果窗口，结果才处于可读状态
COM chklist_res_show,chklist=valor_analysis_signal,nact=1,x=0,y=0,w=0,h=0
# 逐层取 D 码（打开直方图 → 读 features → 关掉；**全部线路层**，不只勾选的层）
COM feat_hist_open,layer=<层>,type=features
COM feat_hist_close,layer=<层>,type=features
# 取线距：先导分类清单，再逐分类取第一处测量
COM chklist_report_cat,chklist=valor_analysis_signal,out_file=<分类清单路径>
COM chklist_res_sel_category,chklist=valor_analysis_signal,nact=1,category=<分类屏幕名>
COM chklist_res_goto_measure,chklist=valor_analysis_signal,nact=1,ind=1
COM chklist_res_snapshot,chklist=valor_analysis_signal,nact=1,mode=txt,note=xytd,dir_path=<快照路径>
COM chklist_res_close,chklist=valor_analysis_signal,nact=1,mode=close
COM chklist_close,chklist=valor_analysis_signal,mode=hide
```

> **`chklist_res_exp` 现场走不通**：两次实机都返回 `58001`（先 `res_show` 也一样）。
> 错误码会让 Genesis 关闭 `script_run` 管道，后续所有命令（含 `chklist_close`、图层复核）
> 都会变成 `[Errno 22] Invalid argument`。**不要再用报告导出这条路**。

要点：

1. **`params` 必须整体再套一层外层括号**（`((pp_layer=…)…(pp_sm_spacing=No))`）。少这层 Genesis 返回 `58010`，见 `genesis_pitfalls.md` 第 14 条。
2. **`pp_layer` 用层名分号列表**：Genesis 层过滤器语法允许 `comp;sold;il1;il2` 直接列层名，比 `.type=signal&context=board&side=top|bottom` 更精确——后者会把不在白名单里的 signal 层也查了。
3. `chklist_run` 的 `area` 用录制里的 `profile`（现场旧脚本 `CheckSig.csh` 用的是 `global`，本次以录制为准）。
4. `chklist_single` 用 `show=no`：参数窗口不弹，结果窗口由 `chklist_res_show` 弹出。

## 3. 结果来源

### 3.1 最小线距：DFM 报告

**不再导出报告**。线距从结果窗口的分类里取：

1. `chklist_report_cat` 导出分类清单，格式 `.category "<int_name>" "<screen_name>" n1 n2 n3 n4 n5`，
   取 `screen_name` 作为可选分类（清单取不到时退回内置的六个分类名）。
2. 对每个分类：`chklist_res_sel_category` 选中 → `chklist_res_goto_measure(ind=1)`
   跳到第一处（结果列表按严重度排序，第一处即该分类最小间距）→
   `chklist_res_snapshot(mode=txt)` 导出该处详情。
3. 快照 txt 一行字段：`chklist,act#,act name,category,layer,x/y,size,sev level,ERF value`，
   取第 7 个字段（`size`，现场形如 `84.86micron`）折算成 mm。
4. **最小线距 = 各分类里的最小值**，同时记录来源分类名，并把各分类的值全部列进结果说明。
5. **同网络间距完全不取**：`Same Net Spacing`（内部名 `self_spacing`）是同一网络内部的间距
   （实测 `2p43217a0`/`edit` 只有 `3.43 micron`），不是不同网络之间的线距，
   **既不参与最小值，也不列进结果**（现场明确要求）。

参与最小值的分类（截图红框那 5 项）：`p2p` Pad to pad、`p2c` Pad to circuit、
`c2c` Circuit to circuit、`l2l` Line to Line、`c2l` Circuit to Line。

**实测样例**（`2p43217a0` / `edit` / `gtl+gbl`，单位 micron）：

| 分类 | 处数 | 第一处 |
|:--|--:|--:|
| Pad to pad | 14 | 84.86 |
| Pad to circuit | 16 | 62.00 |
| Circuit to circuit | 97 | 45.00 |
| Line to Line | 83 | 45.00 |
| Circuit to Line | 18 | 129.59 |
| Same Net Spacing | 49 | 3.43（不计入） |

→ 最小线距 `0.045 mm`（Circuit to circuit 与 Line to Line 并列）。

失败处理：分类选择或快照导出返回非 0 即**停止后续命令**并如实回报状态码——
Genesis 返错后会关管道，连环发命令只会全失败。

解析口径（`parse_report`）：

- 逐行扫描，含 `spacing` / `间距` / `线距` 的行归入线距桶，含 `width` / `线宽` 的行归入线宽桶；
- 每行取第一个数值；
- 桶内最小值即「最小线距 / 最小线宽」，与该最小值相等的行数即「出现处数」。

报告格式随 Genesis 版本差异较大，解析不到时保留原始报告文本并在界面提示人工确认，不阻断检查本身。

### 3.2 最小线宽：全部线路层的 D 码最小值（首选）

口径（现场 2026-12-13 定稿）：**最小线宽取全部线路层特征直方图 Lines List 的最小 D 码，跨层取最小**。
勾选只决定 DFM 检查范围，不限制线宽取数范围（`width_layers` 恒为 `line_layers(job)`）。

实测 `2p43217a0`/`edit`：

| 层 | Lines List（符号 → 条数） | 最小 |
|:--|:--|:--|
| gtl | `r2.754` 81 / `r4.334` 135 / `r6.304` 18 / `r7.874` 5 | `r2.754` = 69.95 micron = **0.070 mm** |
| gbl | `r4.334` 139 / `r6.304` 17 / `r7.874` 3 | `r4.334` = 110.1 micron = 0.110 mm |

→ 最小线宽 **0.070 mm，出现 81 处**（gtl）。

**为什么不用结果窗口的 `Conductor width`**：同一份结果窗口里它的第一处测量是 `45.07 micron`
（4826 处），与该层 Lines List 的最小值 `69.95 micron` 对不上——它不是「线条本身的宽度」，
只能当兜底。旧版把它当首选，现场就报出了 0.045 mm 的错误值（2026-12-13 截图）。

**旧版「features 是补偿前值」的结论作废**：那次读到的是 `layers/1.gtl`（`<矩阵行>.<层名>` 的旧目录，
符号是 `r2.36`），不是当前层目录 `layers/gtl`。当前目录里符号已经是 `r2.754`，
与特征直方图显示值一致。定位顺序必须是**先同名目录，再取带前缀目录中最新修改的那个**。

### 3.3 D 码（特征符号）表的解析

`feat_hist_open(layer, type=features)` 打开的是**特征直方图**，界面上按 D 码（符号）统计。
程序不去读窗口，而是直接解析该层的 ODB++ features 文件：

```
<数据根>/fw/jobs/<job>/steps/<step>/layers/<layer>/features
```

`<数据根>` 是 `fw/jobs` 所在目录（现场 `C:/genesis`）。**不能直接用 `GENESIS_EDIR`**：
它指的是程序目录 `C:/genesis/e105`，拼出来是 `e105/fw/jobs/...`，永远找不到。
`genesis_roots()` 依次尝试 `GENESIS_DIR`、`GENESIS_EDIR` 及其上一级、`C:/genesis`、`D:/genesis`、`E:/genesis`。

文件结构：

```
$0 r2.754                    # 符号表：索引 0 = 圆，直径 2.754 mil
$10 rect12.204x45.669        # 矩形，短边 12.204 mil
L x1 y1 x2 y2 <sym> P <dcode>              # 线段：符号在第 6 列
A x1 y1 x2 y2 xc yc <sym> P <dcode>        # 圆弧：符号在第 8 列
```

取法：

1. 只统计 `L`（线段）与 `A`（圆弧）引用的符号，`P`（pad）等不计入线宽；
   **行尾 `<dcode>` 是孔径 D 码编号，不是符号索引**，取错会算出完全不同的线宽；
2. 符号尺寸：`r<d>`/`s<d>` 取 d，`rect<w>x<h>` 取短边，`construct+…` 与认不出的厂商符号
   （如 `i274x.rotatedrectd15.d15`）跳过；
3. 所有线路层里最小尺寸即**最小线宽**，同时给出符号名与**线段**条数
   （线段条数对齐 Lines List 的计数，圆弧同符号时不计入；该符号只有圆弧时才退回圆弧条数）；
4. 单位：features 符号名是 **mil**，界面统一折算成 **mm**（×0.0254，三位小数）。

读不到任何一层的 features 文件时，才退回结果窗口的 `Conductor width`，再退回 DFM 报告解析值，
并在结果里注明来源。

### 3.4 单位

- 界面与回显统一 **mm**，三位小数（如 `0.152`、`0.060`）。
- 报告按 ERF `Outer (Mils)` 口径视为 mil 折算；行内显式带 `mm` 的不再折算。

### 3.5 位置查看栏：在 Genesis 线路层显示具体位置

现场要求「不需要显示坐标，要显示在线路层的具体位置，这样才好查看」——
界面**不摊坐标**，两栏各给一个「查看」按钮，点一下让 Genesis 图形窗口切到对应线路层、
缩放到那一处，直接看到那根线/那处间距，用来判定 `chklist_cupd` 层范围、
快照分类与取数口径是否跑对。

点「查看」时后端 `LineCheckService.locate` 发的命令（`display_layer` → `zoom_area`）：

```
COM units,type=mm                                  # metric_units 上下文，退出自动恢复原单位
COM display_layer,name=<层>,display=yes,number=1     # 把所在线路层显示到图形平面 1
COM zoom_area,x1=<x-0.5>,y1=<y-0.5>,x2=<x+0.5>,y2=<y+0.5>
```

- 半窗 `LOCATE_HALF_SPAN_MM = 0.5`，即 1mm × 1mm 窗口：0.045mm 间距 / 0.070mm 线宽
  看得清，又保留一点周边走线作参照；
- 整段放在 `metric_units` 里（快照 x/y 是 mm），退出恢复原单位；
- **只读**：只改显示状态与视图，不改图元、不动检查表结果；检查表收尾仍是 `mode=close`。

| 项 | 位置来源 | 坐标口径 |
|:--|:--|:--|
| 最小线距 | 该最小值所属分类的 `chklist_res_snapshot` 首行（字段 4=层、5=x、6=y） | **mm**（检查表期间单位切到 mm） |
| 最小线宽 | 最小 D 码对应符号的**第一条线段/圆弧**起始坐标（features 文件） | features 是 **inch**，×25.4 转 mm |

`LineCheckPlace(category, layer, x, y)` 随 `LineCheckResult` 一起过 RPC，坐标只作内部定位用；
`ready` 要求层与坐标齐全，取不到时「查看」按钮置灰。`LineCheckLocateRequest(kind, place)` /
`LineCheckLocateResult` 走同一套 RPC 编解码与执行器动作表（`locate`）。

现场实测（`2p43217a0`/`edit`）：最小线距 `Circuit to circuit` → `gtl` 层；最小线宽
`r2.754` → `gtl` 层。两处都在同一层、相距约 1.3 mm，
与特征直方图里该板上方密集走线区域一致。

## 4. 收尾与零残留

- 先 `chklist_res_close(mode=close)` 关结果窗口，再 `chklist_close(mode=hide)` 关检查表；
- 检查前后对比矩阵图层，删除本次新增的临时层（如 `GTL+++`）；
- 删掉本次导出的 `xytd_cat_*.txt` 与 `xytd_snap_*` 快照目录；
- 恢复原始单位（进检查前切 `mm`，结束时恢复）；
- 检查过程**不修改任何图元**，只读。

## 5. 已知待确认

- features 文件是 ODB++ 落盘数据，若 Genesis 有未保存的改动，读到的可能是上一次保存的状态。
- 同一层目录可能有多份（`gtl` 与 `1.gtl`），当前策略是「同名优先，带前缀取最新」，
  若现场出现同名目录也是旧数据的情况，需要再按 `st_mtime` 复核。
