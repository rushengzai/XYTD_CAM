# 鑫盈通达工程自动化（XYTD_CAM）

面向 **Genesis 2000** 的自主可控 CAM 自动化工具套件，提供常驻贴边工作台、12 个核心工艺模块、单文件图形化一键安装包与独立免安装需求采集器，原生兼容 **Windows 7 64 位 / Windows 10 / Windows 11**。

---

## 1. 当前状态与交付总览（V1.26）

| 维度 | 当前状态 |
| :--- | :--- |
| **当前版本** | 套件总版本 **`V1.26`**（`APP_VERSION`）· 各业务模块独立计版（`MODULE_VERSIONS`）· 需求采集器独立版本 **`V1.4`**（`RECORDER_VERSION`），单一真源均位于 `src/xytd_cam/ui/tokens.py` |
| **运行架构** | `XYTD_Dock.exe`（常驻贴边侧栏 + 非模态多窗体宿主，GUI `Subsystem=2`） + `XYTD_Runner.exe`（零 PyQt5 无头瞬态 RPC 执行器，Console `Subsystem=3`），两者共用同一 `_internal/` 运行库 |
| **核心功能模块** | **12 个核心模块**（5 大分组：**原稿处理** 0 项「预留空分组占位」、单只处理 2 项、SET处理 1 项、PNL处理 5 项、资料输出 4 项） |
| **分发安装包** | 单文件图形安装包 `dist/XYTD_CAM_Setup_V1.26.exe`（带 UAC 提权、自动探测 Genesis 目录、绑定 `F10`、支持覆盖升级与一键卸载还原） |
| **需求采集工具** | 独立免安装单文件 `dist/XYTD_Recorder_V1.4.exe`（免 UAC 提权，独立计版；启动首屏自动继承深浅记忆主题，导出三件套 `.zip`） |
| **技术栈** | **Python 3.8.10 64-bit**（`py -3.8`） + **PyQt5 5.15.11** + **PyInstaller 6.22.3**（依赖锁定见 [requirements.txt](requirements.txt)） |
| **自动化测试** | `tests/` 共 **355 项单元测试全部通过**（含旋转/翻转从属 Step 自动同步、无头 RPC 编解码与桥接、通信协议、活跃日志上下文状态机、自动分拣引擎、12 大模块、算金面积回显解析与缺层拦截、GBR 导出前网络检测门禁、液体主题揭示引擎、一键安装器、需求采集器、发布门禁 `runner_no_qt` 及 PyQt5 前端非模态异步回归测试） |

### 版本变更记录

| 版本 | 日期 | 主要变更 |
| :--- | :--- | :--- |
| **V1.26** | 2026-12-14 | **合并算金面积（`gold_area` → `V1.3`）与侧栏重构后的 Review 细节加固（其余 11 模块与采集器保持原版不变）**：<br>1. **后端大小写与 RPC 契约加固**：`gold_area` 大小写不敏感匹配 `STEPS_LIST` 时全程保留原始大小写 Step 名（如 `PNL`），避免大写 Step 在 `compute()` 阶段误报不存在；`_GoldAreaProxy` 改为直接继承 `RpcServiceProxy`，收敛为仅暴露 `load_context` / `compute`；<br>2. **前端刷新同步与缺层体验优化**：点击顶栏「刷新」时加忙态锁并同步更新 `JOB` 徽章与 `STEP` 下拉列表（切新工单不再传旧 Step 报错，同工单保留当前选中 Step）；缺必需层或上下文未就绪时开窗/刷新不再额外发起必败 RPC 弹模态报错框；复制按钮计时器改为绑定父对象的单次 `QTimer` 且大号数值支持鼠标划选；<br>3. **门禁与回归补齐**：`check_release.py` 循环导入检测扩至 6 对前后端模块；`test_gold_area.py`、`test_rpc_codec.py`、`test_rpc_bridge.py`、`test_ui_smoke.py`、`test_liquid_theme.py` 补全对应回归，测试总数 351 → **355 项**。 |
| **V1.25** | 2026-12-13 | **侧栏分组顺序定稿 + 预留空分组「原稿处理」（12 个模块功能与版本均不变）**：<br>1. **分组顺序改为现场制程流**：**原稿处理 → 单只处理 → SET处理 → PNL处理 → 资料输出**，由 `dock.py::GROUP_ORDER` 单一真源控制，未列出的分组按工具出现顺序兜底追加；<br>2. **原稿处理为预留空分组**：无工具时仍保留组头、计数 `0` 与「该分组功能待接入」占位，输入搜索词时自动让位给命中分组，不再出现分组凭空消失；<br>3. **合并归档与回归**：`feat/gold-area`（算金面积 `V1.2` + 分组重构）已合入 `main`；新增分组顺序与空分组占位 UI 回归测试，测试总数 350 → **351 项**。 |
| **V1.24** | 2026-12-13 | **侧栏工具目录按现场制程口径重分组（12 个模块功能与版本均不变）**：<br>1. **5 组 → 4 组**：**单只处理**（跑单体图、批量拉边）、**SET处理**（加 MARK/SMT）、**PNL处理**（2 层封边、4 层封边、模板框对齐、加尾孔、算金面积）、**资料输出**（输出 TGZ、DXF 输出、输出 GBR、钻带输出）；<br>2. **仅改目录树显示口径**：`tool_id`、`F10` 绑定、模块版本与全部功能逻辑零改动，组内顺序即 `TOOLS` 书写顺序；<br>3. **回归加固**：`test_dock.py` 新增分组顺序与归并断言，测试总数 349 → **350 项**。 |
| **V1.23** | 2026-12-13 | **算金面积（`gold_area` → `V1.2`）实机通过 + 主显单位改为 `dm²`**（其余 11 模块与采集器保持原版不变）：<br>1. **实机验证通过**：本机 Genesis（`JOB=2s41170a0-s`）`exposed_area` 返回 `status=0`、回显 `2004.56155 1.084`，整板 `pnl` = **2,004.56 mm²（0.2005 dm²）**、单片 `edit` = 13.48 mm²（约 148 拼），调用前后矩阵均 42 层、**零新增层**，单位自动还原；<br>2. **主显单位改为 `dm²`**：界面大号数字与「复制结果」均以 `dm²`（4 位小数）为主、`mm²`（2 位小数）为副，与工程/报价口径一致；<br>3. **端到端 RPC 打通**：主机编码 → `gateway script_run` → 统一执行器 → 服务 → Genesis → 解码，`load_context`/`compute` 双通道实测均成功。 |
| **V1.22** | 2026-12-13 | **算金面积（`gold_area` → `V1.1`）实机报错修复：`area=yes` 语义误用导致 `214001`（其余 11 模块与采集器保持原版不变）**：<br>1. **根因**：`exposed_area` 的 `area` 参数控制「算整层还是算指定矩形（`x1/y1/x2/y2`）」，V1.21 误当作「是否输出面积值」改成 `area=yes` 却未给矩形坐标，Genesis 判参数非法并回报 `214001`（官方参数表见 `C:\genesis\e105\all\helps\line\editor` 第 275 条）；<br>2. **修复**：`area` 恢复录制值 `no`（整层统计），面积直接取命令 Response（官方语法 `ccccc ppppp` = 面积 + 铜占比）；解析器新增「二元响应取第一个数」规则，并在扫描前剔除 `key=value` 回显片段，避免把 `resolution_value=25.4` 误当面积；<br>3. **报错可读性**：非零状态码且回显为空时，提示直接点明「整板须 `area=no`，`area=yes` 需同时给 `x1/y1/x2/y2`」，不再只抛裸状态码。 |
| **V1.21** | 2026-12-13 | **新增第 12 个核心模块「算金面积」（`gold_area` `V1.0`，新分组「检测与分析」；其余 11 模块与采集器保持原版不变）**：<br>1. **按阻焊开窗露铜口径统计沉金受镀面积**：`COM exposed_area,layer1=gtl,mask1=ct,layer2=gbl,mask2=cb,mask_mode=or,drills=yes,consider_rout=no,ignore_pth_no_pad=no,drills_source=matrix,thickness=0,resolution_value=25.4,x_boxes=3,y_boxes=3,area=no,dist_map=no`，与实机录制参数逐字一致，仅把 `dist_map` 改为 `no`（只取数值、不生成距离图）；<br>2. **单事务零残留**：调用前后各快照一次矩阵图层，Genesis 若自行建层（如 `dist_map`）在 `finally` 内删除并在状态行列出清理清单，不改动任何既有图层、不写属性、不保存料号；<br>3. **缺层即拦截（fail-closed）**：`gtl/ct/gbl/cb` 缺任一层直接列名拦截，不自动回退 `gts/gbs`（阻焊油墨层语义不同，回退会静默算错）；回显取不到唯一数值时报「未从回显解析到面积」并保留原文，绝不猜数；<br>4. **默认整板 pnl**：顶栏 `STEP` 下拉可切换，料号无 `pnl` 时明确提示按当前 Step 计算；界面只给一个大号 `mm²` 数字 + `dm²` 副值 + 一键复制。 |
| **V1.20** | 2026-12-12 | **旋转/翻转从属 Step（Dependent Step）全导出链路兼容热修（`output_dxf` → `V1.9`、`output_gerber` → `V1.9`、`output_drl` → `V1.7`，其余 8 模块与采集器保持原版不变）**：<br>1. **公共从属 Step 识别与拓扑同步（`core/genesis_client.py`）**：新增 `list_related_steps`、`step_dependent_source`（读取 `.rotated_of`/`.flipped_of` 系统属性）、`resolve_dependent_steps` 与 `sync_dependent_steps`（按源在前的拓扑序调用 `COM update_dependent_step`）；<br>2. **彻底根治 GBR/DRL `48025`（`Dependent step error`）**：导出前自动检测并同步 S&R 树中的旋转/翻转从属 Step（如 `edit_rot10`），无从属步的普通工单零额外写操作；<br>3. **彻底根治 DXF `40025`（`Changing a dependent entity is not allowed`）**：开启轮廓预处理时不再直接修改只读从属 Step，而是自动对其源 Step（如 `edit`）执行完整轮廓预处理后再调用 `update_dependent_step` 将临时轮廓层按原角度旋转投影到从属 Step，删完临时层后再次同步不留过期态；直接对只读从属 Step 涨缩导出时给出明确中文提示。 |
| **V1.19** | 2026-12-12 | **底层通信与窗体架构彻底重构：非阻塞 RPC 解耦 + Dock 同进程非模态多窗体（全 11 个业务模块同步递增小版本，采集器保持 `V1.4` 不变）**：<br>1. **UI 与 Genesis 脚本锁彻底剥离（`core/rpc_codec.py` + `core/rpc_bridge.py` + 无头 `app_runner.py`）**：彻底移除 `XYTD_Runner.exe` 中的全部 PyQt5 与 UI 依赖，纯化为按需拉起、执行单个原子事务后立即退出的无头 Console 执行器（`--rpc` / `--self-check`），冷启动降至百毫秒级；发版体检新增 `runner_no_qt` AST 静态门禁；<br>2. **全套件窗口常驻期间 Genesis 100% 自由操作**：全部 10 个子功能窗体改为在 `XYTD_Dock.exe` 内以**非模态独立顶层窗体**运行，彻底根治此前「跑单体图生成后无法回 Genesis 微调」「GBR 短路拦截后必须关窗才能修板」「批量拉边少选线框必须重开」等全链路锁死问题；<br>3. **防并发冲突、异步不卡顿与实时同步**：`GenesisRpcBridge` 内置全局串行互斥锁与纯 ASCII 交换目录兜底（含中文用户名自动回退 `C:/tmp/xytd_rpc`）；`BaseToolDialog` 统一封装后台异步执行、关窗安全清理信号与顶栏「刷新」按钮；多窗体共存时点击侧栏切换液体主题可实时同步换肤，同工具防重复多开。 |
| **V1.18** | 2026-12-12 | **出图与输出组统一内置自动分拣 + 跑单体图两段式导出（`makedwg` → `V1.8`、`output_tgz` → `V1.3`、`output_dxf` → `V1.7`、`output_gerber` → `V1.7`、`output_drl` → `V1.5`，未改动模块与采集器保持原版）**：<br>1. **内置自动分拣与防中文路径中转（`core/export_sorter.py`）**：全量融合 `job-sorter` 规则并优化——Genesis 自动经纯英文临时目录导出后由 Python 原子校验搬运，彻底支持中文目标路径与中文子文件夹；选到料号目录自动定位/新建 `<版本>`（防 `A0/A0` 套娃），覆盖 `DWG` / `SMT\钢网` / `CAM` / `DRL`（放大 `+` 与缩小 `-` 涨缩均直入 `DRL`，1:1 入 `DRL\一比一`） / `JG`（`gko` 单多块自动去留与回补序号） / `EQ`（自动识别唯一子目录） / `飞针资料\生产稿` + 互斥复制 `GERBER\激光晒网`（`gko-` 去料号前缀）或 `GERBER`；<br>2. **同料号目录记忆与自动分拣开关**：通用 `OutputDirCard` 内置默认开启的「自动分拣」开关（关闭时直出所选目录），跨 5 个输出窗体持久化记住当前料号选过的目录、换新料号自动清空待手选；<br>3. **跑单体图（`makedwg`）两段式导出**：生成 `<STEP>-dwg` 后保持窗体不关闭并按需展开「导出单体图 DXF」区（按钮主次焦点平滑切换），方便在 Genesis 中检查微调后一键导出 AutoCAD 2002 DXF 并自动归档入 **`<版本>\DWG`**。 |
| **V1.17** | 2026-12-12 | **输出 GBR（`output_gerber` → `V1.6`）内置导出前网络检测门禁（未改动模块与采集器保持原版不变）**：<br>1. **静默比对与 Fail-Closed 拦截**：开启开关后无论勾选何种图层，导出前固定比对参考与目标 Step（默认 `orig` ↔ `edit`，支持界面下拉手动指定）的 `cur` 网络表并解析 Genesis `netlist_save_compare_results` 摘要报告（支持 `"` 续行分组与保序去重；报告缺失或计数非法直接阻断）；<br>2. **检出开/短路零输出 + Genesis 高亮定位**：检出 Shorted > 0 或 Broken > 0 时立即阻止生成任何 `.gbr` 文件，自动打开并保留 Genesis Netlist Compare 高亮视图，同时弹出带短路/开路数量、逐组网络明细与「复制报错」的统一诊断弹窗；0 短路 0 开路时静默通过并在结果横幅提示；<br>3. **可开关控制**：右侧新增默认开启的「导出前网络检测」卡片（`ToggleOptionRow` + 参考/目标 Step 选择，兼容浅/深双主题），特批改版场景可手动关闭跳过检测。 |
| **V1.16** | 2026-12-12 | **Liquid Theme Reveal（液体主题切换）与暗夜松林双主题体系（`makedwg` → `V1.7`、`output_dxf` → `V1.6`、`output_gerber` → `V1.5`、`output_drl` → `V1.4`、`align_frame` → `V1.6`、采集器 → `V1.4`）**：<br>1. **深浅双主题与首屏零闪烁恢复**：保留浅色「护眼松绿」不变，新增深色「暗夜松林」全套高对比语义令牌，`COLORS` 升级动态代理并按主题分离 2x 矢量箭头缓存；主题持久化至 `dock_prefs.json`，所有子窗体与独立工具启动首屏即恢复记忆主题（预览模式下已打开子窗体实时同步刷新）；<br>2. **四阶段物理感液体揭示动画**：仅在贴边侧栏顶栏新增月亮/太阳单色矢量切换键，点击后从按钮正下方流出细长摆动液柱与分离液滴 → 触底飞溅与局部涟漪 → 底部三频波浪积聚 → 平稳上涨覆盖全窗，浅↔深双方向对称支持；基于 `QPainterPath.united()` 几何并集裁剪双层高分屏快照，零控件重建、零焦点污染、完整保留搜索与滚动状态，严格兼容 Win7；<br>3. **可复用模块与全边界防护**：独立封装 [liquid_theme.py](src/xytd_cam/ui/liquid_theme.py)（含纯数学 `LiquidGeometryEngine`、受控 `LiquidThemeController` 与可选 `ThemeSoundAdapter` 静音水声接口），支持动画中途重复点击无缝反向打断、缩放/折叠/滚动/隐藏安全提交清理与 Windows 系统减弱动态效果自动降级。 |
| **V1.15** | 2026-12-12 | **全套件 UI/UX 交互直觉与视觉细节深度打磨（全 11 模块与采集器同步递增小版本至 `V1.3`）**：<br>1. **单色矢量图标与全局表单升级**：内置零 `QtSvg` 依赖 `QPainter` 矢量图标工厂，全面替换侧栏 Emoji/杂乱符号，补齐全部 `QComboBox` 下拉箭头与 `QSpinBox`/`QDoubleSpinBox` 上下微调矢量箭头；输入框 `:focus` 零抖动、按钮补全 `:focus` 与 `1px` 按压微下沉、所有动态计数/计时/微调数值统一 `Consolas` 等宽防抖；<br>2. **高频交互痛点根治**：统一报错弹窗改用自定义卡片弹窗，点「复制报错」（反馈「已复制 ✓」）/「打开日志目录」**不再自动关闭弹窗**；贴边侧栏修复折叠宽度未收拢至 `44px`、最近常用重影溢出及点击重建菜单丢滚动位置问题，并在关闭键前增加防误触分割线与淡红悬停；`SegmentedControl` 升级 140ms 可打断滑动白底滑块，`ToggleOptionRow` 补齐悬停与键盘焦点，全弹窗补绑小键盘 `Ctrl+Enter`；<br>3. **逐窗实机裁切与一致性收口**：修复「加 MARK/SMT」非 `set` 态坐标卡片压扁裁切、「模板框对齐」顶栏副标题截断、「一键安装器」进度条黑字压绿底与宽缩水、「DXF 输出」涨缩后缀折行；「批量拉边」互斥切换统一复用 `SegmentedControl`；只读层标签与行内可点芯片视觉分层；补齐无匹配空态提示、过期导出横幅自动隐藏与忙时全按钮置灰。 |
| **V1.14** | 2026-12-11 | 1. **输出 GBR（`output_gerber` → `V1.3`）涨缩万分比后缀与实时预览**：复用 DXF 万分比命名规则（如 `_X+0.0Y+2.0.gbr`、自定义后缀 `.art` → `_X+0.0Y+2.0.art`，1:1 保持基础后缀）；后端按最终后缀保序分组导出（同涨缩单次导出零额外开销，单层固定差异涨缩各自带自身后缀）；前端新增与 DXF 一致的实时后缀预览胶囊；<br>2. **DXF 输出（`output_dxf` → `V1.4`）一键重置涨缩**：右侧涨缩区新增与 GBR 一致的「重置 1.0」按钮，一键将 X/Y 恢复 `1.0000` 并隐藏后缀胶囊。 |
| **V1.13** | 2026-12-11 | **全套件 UI/UX 重构为「护眼松绿 · 精密工作台」（全 11 模块与采集器同步升版至 `V1.2`）**：<br>1. **视觉体系升级**：重构 [design.md](design.md) 与 [tokens.py](src/xytd_cam/ui/tokens.py) 单一真源——植物暖雾白画布 `#F4F6F1` + 纯白轻浮层卡片 + 沉稳阻焊松林绿主色 `#1F6E43` + 等距圆角（`14 / 10 / 6 / 999px`）+ 顶栏松绿识别顶边，全仓 13 个窗体彻底清零内联硬编码色值（严守 Win7 无边框零透明红线）；<br>2. **交互组件与侧栏重构**：基座新增抗锯齿自绘滑块开关 `AnimatedSwitch`（140ms 平滑过渡）与分段胶囊切换器 `SegmentedControl`（替换 DXF 文件模式、钻带旋转角、MARK 工艺边与尾孔方向下拉框）；贴边侧栏新增「最近常用」快捷区、悬停松绿激活竖条与停靠边/分组折叠态本地记忆；<br>3. **极致文案减法与统一排障**：全套件移除重复品牌副标题、括号操作教学、常驻开关说明、重复底栏计数与侧栏 11 处版本角标（均折入 `tooltip`），1:1 时自动隐藏 DXF 涨缩后缀胶囊；全部 13 个窗体彻底收口至带「复制报错」「打开日志目录」的统一错误弹窗。 |
| **V1.12** | 2026-12-11 | **DXF 输出（`output_dxf` → `V1.2`）实体涨缩生效与万分比后缀命名**：<br>1. 针对 Genesis 2000 `format=DXF` 忽略 `output_layer_set` 缩放参数的限制，实现 1:1 零开销直通、非 1:1 时先按子 Step 轮廓预处理至 `<L>--`（不重复算子板轮廓）再在目标 Step `flatten_layer` 压平为 `<L>-`，绕共享锚点（优先 `PROF_LIMITS` 中心 → 图层 `LIMITS` 中心 → 原点）通过 `affected_layer` 一次性批量 `sel_transform` 缩放全部选中层，零错位且原层零污染；<br>2. 非 1:1 涨缩时自动在 DXF 文件名末尾附加万分比标识（如 `_X+0.0Y+2.0.dxf`），与钻带命名习惯一致；<br>3. 前端 X/Y 涨缩微调步进调细至 `0.0001`（4 位小数），新增实时涨缩后缀预览并接入统一错误详情弹窗。 |
| **V1.11** | 2026-12-10 | **批量拉边（`stretch_edge` → `V1.1`）实机热修**：<br>1. 移除 `COM add_line` 非法参数 `dcode=0`，根治实机执行报状态码 `8007`；<br>2. 异形 `Profile` 升级为优先通过 `COM profile_to_rout` 实时读取内存中未保存的最新轮廓（`finally` 秒删临时层且不影响工作层与选区），彻底解决新建 Profile 未 Save 时磁盘为空无法执行的问题；<br>3. 精简弹窗顶栏副标题防裁切，新增 `Profile 实时轮廓` 绿牌状态。 |
| **V1.10** | 2026-12-10 | 1. 新增侧栏分组 **「图形与编辑」** 与第 11 个核心模块 **批量拉边（`stretch_edge` `V1.0`）**：面向 `edit` 阶段当前工作层预选闭合线段框，支持 **自动贴边（防相邻框遮挡）** 与 **手动指定上/下/左/右边** 两种模式，可对齐真实异形 `Profile`（含 `OC` 圆角与斜边最边缘）、指定参考层图元边缘（`gko`/`gtl`/`ct` 等 `#L`/`#A`/`#P`/`#S`）或无基准固定增量推拉，零 `feat_index` 重绘且重复执行幂等防叠加；<br>2. 前端基座新增带「复制报错」「打开日志目录」的统一报错弹窗能力，并纳入一键发版门禁脚本 `scripts/check_release.py`。 |
| **V1.9** | 2026-12-10 | **跑单体图（`makedwg` → `V1.4`）**：<br>1. 选层弹窗恢复按 Genesis Matrix 原始行序平铺展示（不分组、不重排），与 Genesis 左侧层列表保持一致；<br>2. 画布分组取消矩阵 `layer_type` 模糊回退，像 `fr4-b`、`cad-t`、`gko1` 等不在常规工艺命名内的自命名层一律排在最后一排，不再被误归入线路组。 |
| **V1.8** | 2026-12-10 | 1. **跑单体图（`makedwg` → `V1.3`）**：新增 10 大工艺分组自动排序（线路层置顶、同组顶→内→底顺序、钢片/双面胶等自命名辅料统一归至末尾）、按组分行排版（每组单独起行，单组超 4 个自动折行）与从左到右、从上到下排布；前端选层列表复用同一单源按组渲染标题与图层，所见即所得；<br>2. **底座与工程收口**：合并前期前端单源复用重构（消除 4 处前后端双写）、清理旧独立跑单体图遗留入口，并补充 `TMP`/`TEMP` 环境变量作为 Genesis 日志目录兜底。 |
| **V1.7** | 2026-12-09 | 1. **底座上下文识别根治（`core/genesis_client.py`）**：修复在 Genesis 关闭旧 Step 窗口（如 `pnl`）再打开新 Step（如 `edit`）后，因外部脚本默认窗口组残留旧组导致 `COM display_get_conf` 反复误认旧 Step 的问题；新增 Genesis 活跃日志状态机交叉校验，精准锁定最新未关闭的活动 `(job, step)`；<br>2. **顶栏 STEP 下拉兜底（`makedwg` → `V1.2`、`align_frame` → `V1.3`、`add_mark_smt` → `V1.2`）**：为此前仅展示只读 STEP 徽章的 3 个窗体补齐可实时切换的顶栏 `STEP` 下拉框，切换时自动刷新目标 Step 数据。 |
| **V1.6** | 2026-12-08 | **模板框对齐（`align_frame` → `V1.2`）**：在高度对齐后联动支持自动填入当前板宽/板高与递归 SR 自动统计的 PCS 数量（支持手动微调，覆盖全部含 `PCS/PNL` 规格文字的板层并保留正/反镜像属性），并自动对 `ct`/`cb`/`ym-1`/`ym-2`/`f01` 顶边 `-FK` 文字执行 `sel_break` + `sel_line2pad`；高度已对齐时亦支持单独执行填数字与打散。 |
| **V1.5** | 2026-12-08 | **加 MARK/SMT（`add_mark_smt` → `V1.1`）**：修复在公制模式（`units=mm`）下误传英制 mil 符号名导致 SMT 孔与 MARK 点缩小 25.4 倍的问题，全部统一改为公制微米符号（`r2000`/`r2500`/`r1500`/`r1000`/`donut_r3200x2900`/`donut_r2000x1000`）。 |
| **V1.4** | 2026-12-08 | 1. 新增第 10 个核心模块 **加 MARK/SMT（`add_mark_smt` `V1.0`）**：直接读取当前 `set` 的 `PROF_LIMITS` 四角精确生成标准 MARK 点与 SMT 定位孔（含右下角固定 `+5 mm` 防呆偏移与 `t`/`b` 层 `SMT`/`M` 字符标注）；<br>2. 支持**左右工艺边 / 上下工艺边**切换、统一距边 `X/Y`（默认 `2.5 / 2.5 mm`）可调并联动四角、四角坐标实时预览与非 `set` 确认防护；全部采用 Genesis 标准内置 `r`/`donut_r` 符号，严格匹配 `t`/`b`（不回退 `gtl`/`gbl`），缺失层自动跳过。 |
| **V1.3** | 2026-12-08 | 1. **钻带输出（`output_drl` → `V1.1`）**：列表改为仅显示 `drill` 钻孔属性图层，隐藏其他无关属性层；<br>2. **DXF 输出（`output_dxf` → `V1.1`）**：`cb`、`ym-2` 等底层默认开启镜像，支持逐层手动切换；<br>3. **全仓层名纠错（`makedwg`/`output_dxf`/`output_gerber` → `V1.1`）**：统一在 `base_dialog.py` 纠正厂内层名徽章（`ct`/`cb`→**阻焊**、`gts`/`gbs`→**阻焊油墨**、`ly1`/`ly2`→**绿油**、`ym-1`/`ym-2`→**电磁膜**），彻底清除“防焊”误称并修正“阻焊”快捷筛选。 |
| **V1.2** | 2026-12-08 | 1. **模板框对齐（`align_frame` → `V1.1`）**：修复 `feat_index`（1-based）与 `stretch_feat`（0-based）错位导致顶/底横线消失与缩矮竖线未截断问题，改用零索引窄框删旧竖线 + `add_line` 原线宽极性重绘；<br>2. 引入**双层版本体系**：套件总版本（`APP_VERSION`）+ 各模块独立版本（`MODULE_VERSIONS`）+ 采集器独立版本（`RECORDER_VERSION`，未改动保持 `V1.1`）。 |
| **V1.1** | 2026-12-08 | 1. 新增第 9 个核心模块 **模板框对齐（`align_frame`）**：自动识别 `mk` 层左右贯穿竖线与 `PROF_LIMITS`，支持拉高/缩矮/二次微调；<br>2. 优化 **Genesis 需求采集器**：默认折叠日志目录行、识别误选 `C:/genesis` 安装目录并琥珀色拦截预警、修复同毫秒指令排序与跨归档精准去重；<br>3. 统一前后端与构建脚本版本号至单一真源 `tokens.py::APP_VERSION`。 |
| **V1.0** | 2026-12-07 | 完成贴边侧栏、首批 8 大 CAM 核心模块、共享运行库单文件一键安装包（`F10` 绑定）与独立免安装需求采集器初版。 |

---

## 2. 已落地功能清单（12 大模块）

| 分组 | 模块 | `tool_id` | 模块版本 | 核心能力与交互约定 | 行为规格 |
| :--- | :--- | :--- | :---: | :--- | :--- |
| 单只处理 | **跑单体图** | `makedwg` | **`V1.9`** | 默认 0 选中、顶栏支持切换 STEP 与一键刷新；生成 `<STEP>-dwg` 后立即释放 Genesis 控制权并展开「导出单体图 DXF」区，可在 Genesis 自由调整后多次导出并自动归档至 `<版本>\DWG` | [makedwg.md](specs/makedwg.md) |
| 资料输出 | **输出 TGZ** | `output_tgz` | **`V1.4`** | 全量 `tar_gzip` ODB++ 归档，支持自动分拣至 `<版本>\CAM`（中文路径中转）、同料号目录记忆、覆盖与导出前保存 | [output_tgz.md](specs/output_tgz.md) |
| 资料输出 | **DXF 输出** | `output_dxf` | **`V1.9`** | 默认 0 选中、`cb`/`ym-2` 等底层默认开启镜像；导出 AutoCAD 2002 (mm) DXF，支持旋转/翻转从属 Step 自动源步预处理与同步、非 1:1 批量实体涨缩、自动分拣至 `<版本>\JG` | [output_dxf.md](specs/output_dxf.md) |
| 资料输出 | **输出 GBR** | `output_gerber` | **`V1.9`** | 默认 0 选中；内置默认开启的**导出前网络检测门禁**、旋转/翻转从属 Step 自动同步与**自动分拣**；检出开/短路后保留 Genesis 高亮页且不锁死 Genesis，支持现场修板后直接复检导出 | [output_gerber.md](specs/output_gerber.md) |
| 资料输出 | **钻带输出** | `output_drl` | **`V1.7`** | 默认 0 选中、**仅显示钻孔属性图层**；导出前自动同步旋转/翻转从属 Step，调用 `lt_excellon` 输出 Excellon `.DRL`，支持自动分拣与分段角度切换 | [output_drl.md](specs/output_drl.md) |
| 单只处理 | **批量拉边** | `stretch_edge` | **`V1.4`** | 非模态读取当前工作层预选闭合线段框（支持顶栏一键刷新重拉新选区）；自动贴边/手动指定边，免保存实时读取异形 `Profile` 或参考层最边缘，零 `feat_index` 重绘且幂等 | [stretch_edge.md](specs/stretch_edge.md) |
| PNL处理 | **2 层封边** | `fengbian_2l` | **`V1.3`** | **就绪一键直跑**（后台极速 RPC 零弹窗）；平铺 `t/b` 反向合并至 `gtl/gbl`；缺层时弹出非模态状态诊断窗 | [fengbian.md](specs/fengbian.md) |
| PNL处理 | **4 层封边** | `fengbian_4l` | **`V1.3`** | **就绪一键直跑**；平铺 `t/2/3/b` 反向合并至 `gtl/l2/l3/gbl`；缺层时弹出非模态诊断窗 | [fengbian.md](specs/fengbian.md) |
| PNL处理 | **模板框对齐** | `align_frame` | **`V1.7`** | 非模态确认窗、顶栏支持切换 STEP 与一键刷新；自动对齐 `mk` 模板框高度，联动填入规格文字并打散顶边 `-FK` 文字转焊盘 | [align_frame.md](specs/align_frame.md) |
| SET处理 | **加 MARK/SMT** | `add_mark_smt` | **`V1.5`** | 顶栏支持切换 STEP 与一键刷新；读取 `set` 四角 `PROF_LIMITS` 精确生成 9 层标准 MARK 点与 SMT 定位孔 | [add_mark_smt.md](specs/add_mark_smt.md) |
| PNL处理 | **加尾孔** | `endhole` | **`V1.3`** | 默认不预选层、支持顶栏刷新；选钻孔层后按微米刀径实时计算中心坐标，一步直接写入 `.drill_first_last=last` 尾孔 | [endhole.md](specs/endhole.md) |
| PNL处理 | **算金面积** | `gold_area` | **`V1.3`** | 顶栏支持切换 STEP、默认整板 `pnl`；一次单事务调用 `exposed_area`（`gtl←ct` + `gbl←cb` 并集、孔计入）报出一个总面积，`dm²` 主值 + `mm²` 副值可一键复制；缺 `gtl/ct/gbl/cb` 即拦截、不生成 `dist_map`、零残留 | [gold_area.md](specs/gold_area.md) |

---

## 3. 核心架构与通信机制

```text
用户按 F10 (C:\genesis\sys\bindings -> sys/scripts/xytd_dock.csh)
  └─▶ 后台拉起常驻 XYTD_Dock.exe（GUI 进程，永不挂在 Genesis 管道上）
        ├─▶ 非模态独立顶层窗体托管全部 12 个子功能页面（可多窗共存、实时同步主题）
        └─▶ 仅在查询上下文 / 点击执行 / 点击导出瞬间，通过 GenesisRpcBridge（全局串行锁）
              └─▶ gateway.exe ──▶ COM script_run,name=<dir>/XYTD_Runner.exe,params=--rpc <req> <res>
                    └─▶ 无头 XYTD_Runner.exe（Console Subsystem=3，零 PyQt5）
                          └─▶ PipeTransport 原子执行单个后端动作 → 写回 JSON → 立即退出释放 Genesis
```

关键设计点：
- **上下文兜底**：通过 `gateway.exe` 触发脚本时 Genesis 不注入 `JOB`/`STEP` 环境变量，[genesis_client.py](src/xytd_cam/core/genesis_client.py) 的 `get_active_context()` 自动调用 `COM display_get_conf` 获取当前活动工单与 Step。
- **单次矩阵查层与原始特征读取**：`GenesisClient.list_layers(job)` 严格 1 次 `DO_INFO -t matrix -e <job>/matrix -d ROW` 获取全层元数据；`GenesisClient.do_info_text()` 直接返回 `-d FEATURES -o feat_index` 等原始纯文本输出。
- **跨机器路径自适应**：安装器会在程序目录写入 `install_config.json`（记录目标机器的 `genesis_dir`），[gateway_client.py](src/xytd_cam/core/gateway_client.py) 与 [genesis_client.py](src/xytd_cam/core/genesis_client.py) 自动兼容非 `C:\genesis` 路径及不同 `e*` 版本号。
- **统一双主题工作台 UI**：所有窗体遵循 [design.md](design.md) 与 [tokens.py](src/xytd_cam/ui/tokens.py)（浅色护眼松绿 + 深色暗夜松林），侧栏集成 [liquid_theme.py](src/xytd_cam/ui/liquid_theme.py) 液体揭示切换；子窗体继承 [base_dialog.py](src/xytd_cam/ui/base_dialog.py)（自适应撑开、高分屏 `PassThrough`、平滑滚轮、Win32 64 位前台唤醒）。

---

## 4. 项目目录结构

```text
D:\XYTD_CAM/
├── README.md                          # 本项目说明与交接维护文档
├── design.md                          # 浅色工业工作台视觉与交互规范
├── requirements.txt                   # Python 3.8 x64 依赖版本锁定清单（Win7 兼容红线）
├── .gitignore                         # 忽略 build/、dist/、日志与 Python 缓存
├── assets/
│   ├── xytd_logo.png                  # 品牌 Logo
│   └── xytd_logo.ico                  # 窗体与 EXE 图标
├── specs/                             # 各工艺模块行为规格卡（10 份）+ genesis_pitfalls.md 实机红线库
├── genesis_kb/                        # 本地 Genesis 官方参数与 COM 指令速查库
├── scripts/
│   ├── build_installer.py             # 一键构建共享套件 + 载荷 + 单文件安装包（主入口，读取 APP_VERSION）
│   ├── build_recorder_exe.py          # 构建独立免安装需求采集器（读取 APP_VERSION）
│   ├── build_dock_exe.py              # 单独构建 XYTD_Dock.exe
│   ├── build_runner_exe.py            # 单独构建 XYTD_Runner.exe（含 Subsystem=3 校验）
│   └── build_genesis_kb.mjs           # 刷新本地 Genesis 参数速查库
├── src/xytd_cam/
│   ├── app_dock.py                    # 贴边侧栏与非模态多窗体宿主入口（单实例互斥锁 + 顶层异常兜底）
│   ├── app_runner.py                  # 零 PyQt5 无头瞬态 RPC 执行器入口（--rpc / --self-check）
│   ├── app_installer.py               # 安装向导入口（GUI / --preview / --silent）
│   ├── app_recorder.py                # 独立需求采集器入口（单实例 / --preview）
│   ├── core/
│   │   ├── genesis_client.py          # Genesis 协议、DO_INFO / do_info_text 与公共会话原语
│   │   ├── gateway_client.py          # Gateway 会话探测与脚本调度
│   │   ├── rpc_codec.py               # 白名单类型化 JSON RPC 编解码器（零 GUI）
│   │   ├── rpc_bridge.py              # 全局串行瞬态 RPC 桥接器与 12 模块透明代理
│   │   ├── export_sorter.py           # 资料输出公共自动分拣引擎、防中文中转与同料号目录记忆
│   │   └── logging_utils.py           # 按日落盘日志（logs/xytd_cam_YYYYMMDD.log）
│   ├── modules/
│   │   ├── dock.py                    # 侧栏工具目录与启动调度（12 项核心工具）
│   │   ├── installer.py               # 安装/升级/卸载、纯 LF 脚本与 bindings 事务补丁
│   │   ├── recorder.py                # Genesis 实时日志只读采集、防呆预警、同毫秒保序与 ZIP 导出
│   │   ├── makedwg.py                 # 跑单体图业务逻辑
│   │   ├── fengbian.py                # 2/4 层封边业务逻辑
│   │   ├── align_frame.py             # 模板框对齐业务逻辑（竖线识别、上半区平移、精确拉伸）
│   │   ├── add_mark_smt.py            # 加 MARK/SMT 业务逻辑（四角计算、9 层内置符号直写与防呆）
│   │   ├── output_tgz.py              # TGZ 导出业务逻辑
│   │   ├── output_dxf.py              # DXF 导出与 SR 子 Step 预处理逻辑
│   │   ├── output_gerber.py           # Gerber 274X 导出业务逻辑
│   │   ├── output_drl.py              # Excellon 钻带导出业务逻辑
│   │   ├── endhole.py                 # 加尾孔排布与直写业务逻辑
│   │   └── gold_area.py               # 算金面积 exposed_area 单事务与回显解析逻辑
│   └── ui/
│       ├── contracts.py               # 前后端共享数据契约与服务协议（零 GUI 依赖）
│       ├── tokens.py                  # 全局版本真源（APP_VERSION）、深浅双主题色彩代理、圆角与 QSS
│       ├── liquid_theme.py            # 可复用液体主题揭示引擎、控制器、可选音效接口与持久化管理器
│       ├── window_utils.py            # 高分屏适配、单色矢量图标、Win32 前台置顶唤醒、平滑滚轮
│       ├── base_dialog.py             # 统一弹窗基座、开关行与层类型徽章工厂
│       ├── export_widgets.py          # 通用目录选择卡片与资源管理器定位
│       ├── dock_window.py             # 贴边侧栏主窗体（含液体主题切换入口）
│       ├── installer_window.py        # 一键安装向导窗体
│       ├── recorder_window.py         # 需求采集器窗体（目录防呆折叠 + 时间轴备注 + 实时监控）
│       ├── align_frame_window.py      # 模板框对齐轻量确认窗体
│       ├── add_mark_smt_window.py     # 加 MARK/SMT 参数配置与四角实时预览窗体
│       └── *_window.py                # 其余 8 个业务模块窗体（均支持 --preview 离线预览）
├── tests/                             # 22 组单元测试（共 355 个用例，含 test_rpc_codec.py、test_rpc_bridge.py、test_export_sorter.py、test_output_gerber.py、test_gold_area.py、test_liquid_theme.py 与 test_ui_smoke.py）
└── dist/
    ├── XYTD_CAM_Setup_V1.26.exe       # 最终单文件分发安装包（直接发给他人使用）
    ├── XYTD_Recorder_V1.4.exe         # 独立免安装需求采集器（独立计版，发给同事录演示操作用）
    └── XYTD_CAM_Suite/                # 共享运行库套件（XYTD_Dock + XYTD_Runner + _internal）
```

---

## 5. 开发、测试与打包命令（均在 `D:\XYTD_CAM` 运行）

**务必统一使用 `py -3.8`（64 位 Python 3.8）**，不要使用系统默认的 32 位 Python 3.11（不兼容 Win7）：

```powershell
# 0. 新机器按锁文件还原开发环境（必须使用 64 位 py -3.8）
py -3.8 -m pip install -r requirements.txt

# 1. 运行全量单元测试（355 项，含从属 Step 同步、无头 RPC 桥接、自动分拣、算金面积回显解析、网络检测门禁、液体主题引擎与前端非模态回归）
$env:PYTHONPATH = "src"
py -3.8 -m unittest discover -s tests -v

# 2. 一键构建单文件分发安装包（产出 dist\XYTD_CAM_Setup_<APP_VERSION>.exe）
py -3.8 scripts/build_installer.py

# 3. 构建独立免安装需求采集器（产出 dist\XYTD_Recorder_<APP_VERSION>.exe）
py -3.8 scripts/build_recorder_exe.py

# 4. 离线预览界面（无需启动 Genesis）
$env:PYTHONPATH = "src"
py -3.8 -m xytd_cam.ui.dock_window --preview
py -3.8 -m xytd_cam.ui.installer_window --preview
py -3.8 -m xytd_cam.ui.recorder_window --preview
py -3.8 -m xytd_cam.ui.align_frame_window --preview
py -3.8 -m xytd_cam.ui.add_mark_smt_window --preview
py -3.8 -m xytd_cam.ui.fengbian_window --preview --4l --missing

# 5. 单独打包侧栏或执行器（本地快速调试用）
py -3.8 scripts/build_runner_exe.py
py -3.8 scripts/build_dock_exe.py
```

### 可复用液体主题揭示模块独立接入示例（`src/xytd_cam/ui/liquid_theme.py`）

调用方无需依赖 XYTD 业务即可在任意 PyQt5 窗口独立复用液体揭示动画与可选水声接口：

```python
from xytd_cam.ui.liquid_theme import LiquidRevealConfig, LiquidThemeController

controller = LiquidThemeController(
    host=my_window,
    initial_theme="light",
    config=LiquidRevealConfig(duration_ms=1150, sound_enabled=False, sound_volume=0.35),
    apply_theme_fn=lambda mode: apply_my_stylesheet(mode),
    on_theme_change=lambda mode: save_my_theme(mode),
)
theme_btn.clicked.connect(lambda: controller.toggle(origin_widget=theme_btn))
```

---

## 6. 分发安装与排障说明

### 给其他工程师安装
1. 发送单文件 `dist\XYTD_CAM_Setup_V1.26.exe` 给对方，**双击运行**（UAC 提权提示点“是”）。
2. 向导自动检测 Genesis 根目录（支持 `C:\genesis`、`D:\genesis` 等）并默认安装至纯英文路径 `D:/XYTD_CAM`，点击**「一键安装」**。
3. **重启 Genesis**，按 **`F10`** 即可唤起鑫盈通达 CAM 工作台。
4. 后续版本更新直接双击新安装包点「覆盖升级」；如需移除，点「卸载并还原」即可自动清理脚本并从 `bindings.xytd.bak` 还原原 `F10` 绑定。
5. 静默部署命令（可选）：
   ```powershell
   XYTD_CAM_Setup_V1.26.exe --silent --install-dir D:/XYTD_CAM --genesis-dir C:/genesis
   ```

### 日志与故障排查路径
- **程序运行日志**：`<安装目录>\logs\xytd_cam_YYYYMMDD.log`（或开发环境 `D:\XYTD_CAM\dist\XYTD_Runner\logs\`）
- **Genesis 实时指令日志**：`C:\tmp\log-genflex*`、`C:\genesis\logs\GFX.*`
- **安装记录**：`<安装目录>\install_config.json`

---

## 7. 维护红线与踩坑备忘（接手必读）

1. **禁止中文/空格路径**：项目开发目录与用户安装目录必须为纯英文无空格路径（否则 Genesis `csh` 脚本与 PyInstaller 运行时会异常）。
2. **严禁修改 `C:\genesis\e105\`**：Genesis 程序目录仅作只读参考；所有全局绑定仅操作 `<GENESIS_DIR>\sys\scripts\xytd_dock.csh` 与 `<GENESIS_DIR>\sys\bindings`。
3. **PE 子系统绝对不能搞反**：
   - Genesis 通过 `COM script_run` 管道拉起的执行器（`XYTD_Runner.exe`）**必须使用 `--console`（PE `Subsystem == 3`）**；若误用 `--windowed`（`Subsystem == 2`），Genesis 的 Windows `tcsh` 不等待子进程退出会直接导致管道死锁。
   - 常驻贴边侧栏（`XYTD_Dock.exe`）使用 `--windowed`（`Subsystem == 2`），且 `xytd_dock.csh` 必须带 `&` 后台启动后 `exit` 以免阻塞 Genesis。
4. **`.csh` 必须纯 LF 换行**：`xytd_dock.csh` 禁止含 `\r\n`，否则 Genesis `tcsh` 解析失败。
5. **Win7 64 位兼容红线**：保持 Python 3.8 64-bit + PyQt5 5.15，不使用 `WA_TranslucentBackground` 无边框透明窗体（Win7 关闭 Aero 时会不可见），Win32 `ctypes` 调用必须显式声明 `wintypes.HWND` 防止 64 位句柄截断。
6. **`app_runner.py` 延迟导入同步**：新增子窗体模块时，需同步将其加入 `scripts/build_installer.py` 的 `ui` / `modules` `hiddenimports` 列表，防止打包后运行时缺失模块。
7. **版本变更与文档同步红线**：采用双层版本管理——凡有功能新增、行为变更、缺陷修复或重新打包，在 `src/xytd_cam/ui/tokens.py` 中仅递增**改动模块的 `MODULE_VERSIONS`** 与**套件总版本 `APP_VERSION`**（未改动模块与未改动独立工具 `RECORDER_VERSION` 保持原版不变），同步重打受影响安装包并更新本 `README.md`。

---

## 8. 后续扩展新模块与 Git 协作标准流程

1. **实机红线前置核查**：动工与写施工单前，先对照 [specs/genesis_pitfalls.md](specs/genesis_pitfalls.md) 逐条核查（公制微米符号、禁止索引拉伸、活动 Step 识别、层名语义、`Subsystem=3`、纯 LF 等）。
2. **需求采集与行为定义**：使用 `XYTD_Recorder_V1.1.exe` 录制演示操作，在 `specs/<module>.md` 记录工艺参数、指令顺序与边界条件。
3. **Git 协作与发版节奏**：
   - 开工前确认 `git status` 工作区干净；
   - 锁定 `contracts.py` 并完成前端窗体与 `tests/test_ui_smoke.py` 用例后，先做前端提交（便于 Codex 改动后用 `git diff` 逐行审阅）；
   - Codex 按施工单完成后端、路由、单测与打包后，执行全量 `unittest discover`（含前端无头回归）与 PE 体检；
   - 验收通过后递增受影响模块 `MODULE_VERSIONS` 与 `APP_VERSION`、校准本 `README.md`，统一 `git commit` 并打附注版本标签（`git tag -a V1.x -m "..."`），定期推送至私有远程仓库备份（`git push origin main --tags`）。

### 已知待实机留意项
- 在真实 Genesis `pnl` 料号上完成 **模板框对齐（`align_frame`）** 的拉高、缩矮与二次微调实机复核。
- 在未安装 Python 的真实 64 位 Windows 7 机器上做一次双击安装与运行复测。
- 钻带输出默认机台为 `lt_excellon`，若目标机器未配置该机台，工程师可在界面「钻孔机台」输入框直接改填本机已有机台名。
- 加尾孔当前校验目标层矩阵类型为 `drill`，如遇副钻孔层被设为 `document` 的特殊料号，可在 [endhole.py](src/xytd_cam/modules/endhole.py) 中放宽为校验层存在。
