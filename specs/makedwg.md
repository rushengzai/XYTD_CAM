# 行为规格卡：跑单体图（MakeDwg）

2026-12-21 核对[单体图服务](../src/xytd_cam/modules/makedwg.py)和[主窗口](../src/xytd_cam/ui/makedwg_window.py)。当前版本见[工具清单](../README.md#工具清单)。

维护入口见[分类和排版](../src/xytd_cam/core/makedwg_layout.py)、[预览窗口](../src/xytd_cam/ui/makedwg_preview.py)、[图层发布与回滚](../src/xytd_cam/modules/makedwg_publish.py)及[图框与 DXF 校验](../src/xytd_cam/core/makedwg_frame.py)。预览和生成共享分组和排版，每次操作各自读取现场。旧排版函数保留兼容入口。

- **对标旧脚本**：`C:/Genesis/AutoCAM.LT/makedwg.LT.exe`（`autocam.db` `Id=218`, `ItemName=makedwg`）
- **证据来源**：`C:\tmp\log-genflex186a1.15944.20261203.1955`（双面 `2s43446a0`）、`C:\tmp\log-genflex186a1.12644.20261201.1556`（单面 `1s43401a0`）、`C:\tmp\log-genflex186a1.15748.20261008.1856`（`solder_mask` 轮廓化分支）、`C:\tmp\log-genflex186a1.14112`（当前 `2s43462a0` 启动日志）
- **历史区别**：`V1.4` 曾按组分行、每行最多四列。当前保留分组顺序，按实际尺寸自适应排版。

## 1. 启动前置检查与画布分组排序规则
1. 首次打开时按环境变量和活动编辑器解析 `(JOB, STEP)`，顶栏支持手动切换 `STEP`。有待恢复进度时，工作台从当前编辑器读取料号和 Step，忽略环境变量和历史日志。
2. 常规加载执行 `COM delete_unused_sym,job=<JOB>`。恢复进度时跳过清理。
3. 通过 `DO_INFO -t matrix -e <JOB>/matrix -d ROW` 获取有效层。预览与生成复核名称、上下文、类型和面的矩阵列长度及重名，选中层类型为空时停止。无方向层允许空的面属性。生成必须有 `gko`。同一料号、Step 的既有画布可在原始外形层缺失时继续导出。
4. **前端选层列表**按 Genesis Matrix 原始行序展示。新任务默认 0 选中。[恢复进度](../README.md#误关页面后继续)时仅勾选仍存在的图层，同时恢复排版、裁剪、底层镜像、图框配置、导出目录及自动分拣开关。只有本次工作台生成成功且目标层仍在时才进入导出阶段。选层或排版发生变化时提示导出仍使用现有图，重新生成失败后须再次生成成功才能导出。
5. **画布输出 10 大工艺分组排序（仅按常规标准层名归入前 9 组；严禁按矩阵 `layer_type` 模糊回退，防止默认 `type=signal` 的 `fr4-b` 等自命名层混入线路组）**：
   1. **线路层**（`signal`）：顶层（`gtl`/`t`/`top`/`l1`/`g1`/`comp`/`component`）→ 内层（`l2..`、`g2..`、纯数字 `2..99`、`in*`/`inner*`/`mid*`/`sig*` 按数字递增，`vcc`/`gnd`/`pwr`/`plane` 排后）→ 底层（`gbl`/`b`/`bot`/`bottom`/`sold`/`solder`）。
   2. **阻焊（覆盖膜）**（`solder_mask_cover`）：`ct`（顶）→ `cb`（底）。
   3. **阻焊油墨**（`solder_mask_ink`）：`gts`/`tsm`/`sm-t`/`mask-t`/`solder_mask_top` → `gbs`/`bsm`/`sm-b`/`mask-b`/`solder_mask_bottom`。
   4. **绿油**（`green_oil`）：`ly1`/`ly-1`/`ly_1` → `ly2`/`ly-2`/`ly_2`。
   5. **丝印**（`silk_screen`）：`gto`/`to`/`sst`/`ss-t`/`silk-t`/`gw-gto` → `gbo`/`bo`/`ssb`/`ss-b`/`silk-b`/`gw-gbo`。
   6. **锡膏**（`solder_paste`）：`gtp`/`tp`/`spt`/`sp-t`/`paste-t`/`gw-gtp` → `gbp`/`bp`/`spb`/`sp-b`/`paste-b`/`gw-gbp`。
   7. **电磁膜**（`emi`）：`ym-1`/`ym1`/`ym_1` → `ym-2`/`ym2`/`ym_2`。
   8. **钻孔**（`drill`）：`drl`/`drill`/`pth`/`npth`/`slot`/`via`，以及带数字编号的 `f`、`drl`、`drill`（按编号递增）。
   9. **外形 / 成型**（`rout`）：`gko` → `mk` → `ko`/`outline`/`rout`/`profile`/`mill`/`vcut`/`gm1..`。
   10. **其他 / 辅料**（`other`）：`fr4-b`、钢片、双面胶、补强、PI、纯胶、碳油、`cad-t`/`cad-b`、`gko1`、`notes` 及一切未命中上述常规标准命名的自命名层，归入最后一组并保持原 Matrix 相对顺序，可跨行。

### 排版与预览

- 选层后打开「排版与预览」。`preview_layout` 仅读取矩阵和几何信息，不打开 Step、切换单位或写层。勾选裁剪时按外形估算单元，关闭时按外形与原图层边界的并集估算。轮廓虚线和底层底色用于核对位置与方向，未模拟实际线路、阻焊轮廓化和跨界图元的裁剪结果。
- 有 PROFILE 时以实时 `PROF_LIMITS` 为准。已保存的 ODB++ 轮廓通过边界和周长检查才用于示意，仍可能与未保存修改有差别。无 PROFILE 时读取 GKO 图元。缺少可用轮廓时标明外接矩形。生成按实际变换后边界排版，导出按微调后的画布计算图框。
- 行列间距单位为 mm，0 表示自动。指定任一间距后不再额外拉伸，组间横向间距采用列间距，列宽和行高按同列、同行最大单元计算。列数是每行上限，0 表示自动。旋转可选自动、0°、90°、180°、270°。「恢复自动排版」重置间距、列数和旋转。
- 勾选图框后可设置填充率，默认 0.86，范围 0.30 至 1.00。按 A0 净空区 1117 × 582 mm 和填充率取宽高所需缩放的较大值，下限 0.01。「重新预览」只刷新示意，「应用并关闭」会先核对变动参数，成功后回填本任务并保存改动的填充率。取消不写偏好。应用后仍需点击生成才能更改画布。

## 2. 点击「生成单体图」后的执行步骤
1. 复核矩阵、选层、`gko` 和活动料号。输出层为 `<STEP>-dwg`，参考框层为 `<STEP>-dwg-frame`。选中输出层、临时层或遇到大小写不明的旧图时停止。常规临时层前缀为进程号，已有同名层时换用独立前缀，不预删原层。
2. 打开目标 Step，核实毫米单位，清空影响层及显示层。首次生成及重新生成均在独立临时层制作画布和可选参考框。复制前核实编辑页面及唯一影响层，工作台清理临时层时逐层复核页面。
3. 核实 `PROF_LENGTH`，正值时用 `profile_to_rout,width=1` 提取实时外形到独立临时层。仅长度明确为零时改用 `gko` 副本并改线宽为 `r10`。查询失败、数值异常、外形边界无效时中止。使用临时外形中心作变换锚点，自动模式下高大于宽时旋转 90°。
4. 默认开启「裁剪外形以外图元」。需要保留板外补强、标记时可关闭。开启时在原始坐标系用 `lyr_profile_create` 建立一次共用层轮廓。按工艺分组排序，将各层复制到独立临时单元，阻焊副本执行 `sel_surf2outline,width=0`。开启裁剪时用 `lyr_profile_copy` 复制轮廓，执行 `clip_area_end,area=lyr_profile,inout=outside,contour_cut=no,margin=0`。随后叠加完整外形线。底层按所选方向镜像（默认原方向 `mirror`，可选左右翻转 `y_mirror`），再统一旋转。按实际边界和图框净空宽高比试排。短组能完整放入当前行时可同行，否则另起一行，超长组折行。以首个单元左上角为基准逐层用 `sel_move_other` 移入画布。
5. 若启用图框，根据画布范围生成临时 DXF，导入后仅合并本次导入层名及其后缀层。其余来源新增的层不参与合并或清理。清理本次创建的外形、单元、图框导入层，恢复并核实原单位。该阶段出错不替换已有画布或参考框。
6. 生成前记录本 Step 已有的旧图和旧框，排版后复核并为非空旧层建立独立备份。新目标通过临时图元复核后才创建。用毫米 `FEATURES` 及 `FEAT_HIST` 核对层名、数量和有序图元，检查坐标有限、面记录起止及轮廓闭合标记，保留属性和正负片次序，忽略图元编号。备份不符、新图为空或目标在排版及备份期间出现微调时停止。清空前复核目标图元及 `get_affect_layer`，只清除当前 Step 的目标图元，再复制新内容并回读。关闭图框时清空本 Step 的旧框，保留其他 Step 可能共用的矩阵层。
7. 显示输出层及可选参考框，工作层切到画布，执行 `zoom_home`。替换或显示失败时逆序检查已触及的层，仅对空层或内容仍与本次新图一致的目标执行恢复，回读核实原图。本次新建的正式层从创建成功时起纳入回滚，同样先核实内容再移除。遇到额外微调、断管、工作台活动页切换或恢复无法确认时保留现场及可用备份，列出层名，须先核对现场。新图已核实但清理失败时报告残留。更新过程中避免其他人并发编辑同一目标。
8. 2026-12-21，[服务模拟测试](../tests/test_makedwg.py)覆盖 GKO 无效、备份换序、排版与回滚期间微调、影响层不符、切页、图框导入与写回失败、恢复失败和断管。[窗口测试](../tests/test_ui_smoke.py)确认失败后不能沿用旧图的导出资格。尚待真实 E105 验证图元回显、同名层隔离和异常恢复。

## 3. 生成后导出单体图 DXF（V1.5 新增）
- **交互约定**：生成后窗口保留，主按钮切换为「导出为 DWG」。实际交付文件为 AutoCAD 2002 **DXF**。可先在 Genesis 微调画布。导出失败可重试，成功后清除该料号与 Step 的未完成进度。
- **当前导出流程**（输出命令参考历史实机记录 `2s43517a0-s / edit`，`commands_clean.txt` 第 146–148 行）：
  1. 核对活动料号、目标 Step 和矩阵中的 `<STEP>-dwg`，通过 `FEAT_HIST` 确认该 Step 的目标层仍有图元后打开 `<STEP>`。允许手动微调，不要求图形与生成时完全一致。
  2. 每次使用独立英文临时目录。即使关闭自动分拣且所选路径为纯英文，Genesis 也只向临时目录写入。
     - 临时目录中的 DXF 须为非空、可读的普通文件。图框合成前检查原图，交付前检查成品的 AC1015 版本、HEADER、含图元的 ENTITIES、分段闭合和末尾 EOF。核实常用实体的必要字段、坐标、顶点数和图元序列。缺少端点的 LINE、未闭合的多段线记录序列或无法识别的实体均停止交付。未启用图框时保持原始字节。
     - 候选不明确、结构校验或图框合成失败时不替换旧件。按[分拣与安全搬运](export_sorter.md)交付。若提示恢复未确认，先核对旧件及备份。
     - 2026-12-21 [模拟回归](../tests/test_makedwg.py)覆盖两种分拣设置下的空件、损坏、图框失败及关闭分拣后的写回失败恢复。启用导出后清理时，截断的 DXF 不替换旧件，画布及参考框均保留。[实体校验测试](../tests/test_makedwg_frame.py)覆盖常用图元和异常记录。[排版](../tests/test_makedwg_layout.py)及[预览测试](../tests/test_makedwg_preview.py)覆盖排序、变尺寸、旋转镜像和缓存刷新。真实 Genesis 输出、实体兼容范围与 CAD 图形内容仍待实机复核。
  3. 执行导出：
     ```text
     COM output_layer_reset
     COM output_layer_set,layer=<OUTPUT_LAYER>,angle=0,mirror=no,x_scale=1,y_scale=1,comp=0,polarity=positive,setupfile=,setupfiletmp=,line_units=inch,gscl_file=,step_scale=no
     COM output,job=<JOB>,step=<STEP>,format=DXF,dir_path=<STAGING_DIR>,prefix=,suffix=.dxf,break_sr=yes,break_symbols=yes,break_arc=no,scale_mode=all,surface_mode=fill,min_brush=1,units=mm,x_anchor=0,y_anchor=0,x_offset=0,y_offset=0,line_units=inch,override_online=yes,pads_2circles=no,draft=no,contour_to_hatch=no,pad_outline=no,output_files=multiple,file_ver=autocad2002
     ```
  4. 在本次新增或变化的 DXF 中优先按目标层名匹配，未命中时仅接受唯一候选。文件为空时中止。统一命名为 `<STEP>-dwg.dxf`。启用图框时，按导出时画布的实际边界及当前配置[合成原生图框与文字](../src/xytd_cam/core/makedwg_frame.py)。参考框层只供对照，对该层的手工修改不会随画布导出。
  5. 开启自动分拣时归档至版本目录下的 `DWG`，关闭时交付至所选目录。
  6. 「导出后清理」默认关闭，重新生成、切换任务或恢复进度时复位。打开时仅在交付文件非空、活动料号和 Step 正确，且当前图元与本次生成的有序记录摘要均一致时清空画布及本次生成的参考框图元。沿用备份、影响层检查、回读及失败恢复流程，保留矩阵层。已微调、记录缺失或核验失败时保留现场并提示。清理异常不否定已交付的 DXF，若恢复不明须先核对提示的备份层。

## 4. Genesis 通信计时

- [通信客户端](../src/xytd_cam/core/genesis_client.py)在 INFO 日志开启时，为发生通信的加载、预览、生成和导出各写一条 `makedwg.timing` 汇总。按 `action` 区分操作。汇总不含料号、层名、文件路径或回复内容，不向 Genesis 协议通道输出。
- `wall_ms` 为服务调用总耗时。`io_ms` 从准备发送到读完回复，单向命令计至发送返回，包含 Genesis 处理及等待。客户端读取和解析临时文件、图框合成、已有逐条命令日志等时间仅计入 `wall_ms`。`requests` 和 `one_way` 分别统计需回复和单向命令次数，`errors` 计非零状态及收发异常，不能据此判断成图是否成功。
- `stage_io_ms` 按排版、图框、排版临时层清理、发布或导出收尾分段，其他收发归 `main`。`commands` 按累计时间降序列出命令的次数、累计毫秒、最长单次毫秒。比较相同板件、选层、裁剪和图框配置，分开统计首次生成和重新生成。
- 2026-12-21 核对 12 月 15–19 日的 19 次旧流程带框生成记录。按完整命令和相邻回复时间窗口匹配 Genesis 时间戳，7 次的建层、删层均可唯一匹配。从主机记录命令到应用记录回复的中位数分别约 40 ms（72 条）、67 ms（80 条），两类合计占每次生成日志区间的比例中位数为 77.7%。该样本未覆盖当前裁剪和发布保护，当前版本实机耗时待核实。
- 保留各单元独立临时层和逐层删除。只在同次未裁剪且无 Profile 的预览中复用已读 GKO 边界，合并无中间读写的重复页面查询。一次清理共用一对 VOF/VON，仍逐层核对活动页面、单独检查删除结果。见[通信回归测试](../tests/test_makedwg_communication.py)。
