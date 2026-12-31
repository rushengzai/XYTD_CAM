# 鑫盈通达工程自动化（XYTD_CAM）UI 设计规范

> 本文件是 `XYTD_CAM` 桌面端视觉与交互的唯一规范源——**精密仪控自定义换肤体系（方案 B：默认浅色「护眼松绿」+ 深色「暗夜松林」，支持 5 套工程预设 + 任意主色 + 4 种画布氛围与液体揭示切换动效）**，采用**锐利同心圆角（`10/6/4px`）+ `1px` 极微结构边 + 紧凑仪控抬头与键盘流交互**，契合 PCB/FPC 工程软件的高信息密度与护眼作业需求。
> 按[兼容性约定](docs/context/DECISIONS.md#兼容性与界面)，运行环境为 **Python 3.12 x64 + PyQt5 5.15**，面向 **Windows 10/11 x64**。[窗口实现](src/xytd_cam/ui/theme/window_presentation.py)在系统支持时通过 `dwmapi.DwmSetWindowAttribute` 设置暗色标题栏与 Win11 原生圆角。

---

## 1. 设计原则
- **温润护眼 × 精密清晰**：以极浅植物暖雾白画布衬托纯白浮层卡片，主色取契合 PCB 阻焊工艺的**沉稳松林绿**，辅以**温润铜棕**与**静谧天青**，紧贴纯黑 Genesis 2000 画布长时间作业不刺眼。
- **精密分层、去厚重噪点**：外层卡片（`card`）采用 `1px` 极微结构边（`card_border`）定界，内嵌区块（`ruleBox`）采用无硬边框的 `bg_subtle` 柔底色阶差划分层级；按钮与键帽去除厚重底厚，改用利落 `1px` 边框与干脆按压反馈，把更多空间留给工程数据与画布。
- **可控自定义换肤（档位 2）**：通过 [theme_palette.py](src/xytd_cam/ui/theme/theme_palette.py) 与 [theme_dialog.py](src/xytd_cam/ui/widgets/theme_dialog.py) 支持 **5 套内置工程预设**（松林绿 / 精密钛蓝 / 铜箔琥珀 / 石墨紫晶 / 工业极灰）+ **任意主色 Hex/取色器** + **4 种画布氛围**（主色微染 / 中性纯灰 / 暖纸护眼 / 极暗深黑）。派生引擎强制校验 `brand_fg`、按钮文字及三级中性文字（`text_primary` / `text_secondary` / `text_muted` 在 `bg_surface`、`bg_canvas` 与 `bg_subtle` 上）全部满足 WCAG AA 对比度（≥ 4.5:1），并锁定短路危险红、告警琥珀、成功绿与层属性徽章语义色不偏移。
- **悬停稳、点击有反馈**　侧栏工具项、列表行与常规按钮悬停时保持原位，仅改变色阶和左侧指示条长度。分段选择的滑块平滑减速，侧栏分组平滑折叠。工作台磁贴与阶段按钮支持可打断的中心按压微缩与干脆回弹（`MOTION.press_scale` = `0.96`、`MOTION.micro` = `100ms`）、`AnimatedSwitch` 球体微拉伸、`LayerSelectRow` 复选框轻弹与对勾渐绘、`StatusBanner` 由顶至底平滑展开（`OutCubic`）。
- **高有效信息密度**：去除营销标语与冗余说明；核心页面仅保留标题、关键上下文键值对（`JOB`/`STEP`）、交互主控件与明确主次操作按钮。

---

## 2. Design Token（全局单一真源：`src/xytd_cam/ui/theme/tokens.py`）

### 2.1 色彩体系
| Token | 色值 | 语义与用途 |
| :--- | :--- | :--- |
| `bg_canvas` | `#F2F5F0` | 窗体底层植物暖雾白画布 |
| `bg_surface` | `#FFFFFF` | 卡片、输入框、列表容器纯白表面 |
| `bg_header_tint` | `#F6FAF4` | 顶栏卡片微绿渐变起点 |
| `bg_subtle` | `#E9EFE6` | 苔雾浅底：次级区、胶囊槽、非激活按钮与无框规则区底 |
| `bg_hover` | `#ECF4EA` | 松雾悬停背景 |
| `bg_selected` | `#E1EFE5` | 松林浅绿选中态背景 |
| `border` / `card_border` | `#D6DFD3` | 卡片（`card`）、输入框默认 1px 暖石细边框 |
| `border_strong` | `#BAC8B6` | 悬停边框、卡片底部轻浮层边、分割线 |
| `border_brand` | `#8EC0A3` | 松绿激活态、选中卡片边框 |
| `brand_primary` / `brand_on_primary` | `#1F6E43` / `#FFFFFF` | 鑫盈通达松林绿实心主按钮及按钮文字（自定义极亮主色自动切 `#0F1713`） |
| `brand_fg` | `#1A633B` | 高对比主色高亮文字、分段激活文案与关键指标数字 |
| `brand_hover` | `#175835` | 主按钮悬停 |
| `brand_pressed` | `#114227` | 主按钮按下 |
| `brand_disabled` | `#9BBFA9` | 主按钮禁用态 |
| `brand_accent` | `#2E8B57` | Genesis 在线连接翠绿指示点 |
| `accent_copper` | `#B4692E` | 温润铜棕（呼应 PCB 铜箔与自然暖色） |
| `text_primary` | `#18241D` | 深松墨主标题、列表主文案、核心键值（白底 `16.04:1`） |
| `text_secondary` | `#3E4E45` | 苔灰次级标签、键名、分组标题、必读工程坐标 `monoSmall`（白底 `8.82:1`、`bg_subtle` `7.54:1`） |
| `text_muted` | `#586B60` | 占位符、版本号、低优辅助说明（白底 `5.70:1`、画布 `5.18:1`、`bg_subtle` `4.87:1`，全底色 ≥ `4.5:1`） |
| `status_success_bg` / `fg` / `border` | `#E3F4E8` / `#166534` / `#A7D7B7` | `board` 板层徽章、在线状态、成功横幅 |
| `status_info_bg` / `fg` / `border` | `#E4F2F6` / `#1E607A` / `#AAD3E1` | `signal` 线路层 / 电磁膜清透天青徽章 |
| `status_warn_bg` / `fg` / `border` | `#FBF0DE` / `#9A5518` / `#E7C493` | `solder_mask` 阻焊 / 阻焊油墨温润铜琥珀徽章 |
| `status_purple_bg` / `fg` / `border` | `#F1EAF8` / `#6B3FA0` / `#D2BBE8` | `bottom` 背面镜像柔和紫徽章 |
| `status_danger_bg` / `fg` / `border` | `#FDECEC` / `#B42318` / `#F2B8B5` | 异常报错、离线警告 |
| `tooltip_bg` / `tooltip_fg` / `tooltip_border` | `#1C2922` / `#FFFFFF` / `#1C2922` | 浅色模式浮层提示框（按 `theme_palette.py` 实际派生值） |

#### 暗夜松林深色主题（`DARK_COLORS`，通过 `COLORS` 动态代理无缝切换）
| Token | 色值 | 语义与用途 |
| :--- | :--- | :--- |
| `bg_canvas` / `bg_surface` / `bg_header_tint` | `#0E1411` / `#161F1A` / `#1B2821` | 深松墨低眩光画布、浮起卡片与顶栏渐变 |
| `bg_subtle` / `bg_hover` / `bg_selected` | `#1E2B24` / `#24352C` / `#1A3829` | 次级容器、悬停态与选中松绿底色 |
| `border` / `border_strong` / `border_brand` | `#27372E` / `#3B5245` / `#3A8259` | 深色层次细边与激活边框 |
| `brand_primary` / `brand_fg` / `brand_accent` | `#258550` / `#58DA93` / `#45C982` | 实心主按钮、高对比翠绿文字徽章与在线指示点 |
| `text_primary` / `text_secondary` / `text_muted` | `#E8F0EB` / `#B0C6BA` / `#849C8F` | 柔和暖白主文（`14.53:1`）、次级与必读工程坐标（`9.34:1`）、低优弱字（卡片 `5.73:1`、`bg_subtle` `5.00:1`） |
| `tooltip_bg` / `tooltip_fg` / `tooltip_border` | `#212E27` / `#E9EEEC` / `#3E5448` | 深色浮层提示框（按 `theme_palette.py` 实际派生值） |

### 2.2 圆角（方案 B 精密等距内缩体系）
| 层级 | Token | 值 | 说明 |
| :--- | :--- | :--- | :--- |
| 外层卡片容器 | `RADII.card` | `10px` | 顶栏、分组面板、左右主卡片 |
| 内嵌控件 | `RADII.control` | `6px` | 按钮、输入框、规则框、列表容器（`10 - 4 = 6`） |
| 徽章、列表行与状态标签 | `RADII.badge` | `4px` | 层属性标签、列表内部勾选行、版本角标、`JOB` 标签、快捷键标牌（`kbd`） |
| 胶囊与圆点 | `RADII.pill` | `999px` | 滑块开关、筛选胶囊、状态点；Qt 5 对超出半高的 `border-radius` 会退化为直角，实际样式与自绘统一按 `min(RADII.pill, height // 2)` 钳制 |

### 2.3 间距（4px 基准，嵌套相邻间距一致）
| Token | 值 | 用途 |
| :--- | :--- | :--- |
| `SPACING.xs` | `4px` | 徽章内边距、紧凑项间距 |
| `SPACING.sm` | `8px` | 卡片内相邻元素间距、按钮组间距 |
| `SPACING.md` | `12px` | 卡片内边距、窗体外边距、栏间空隙 |
| `SPACING.lg` | `16px` | 区块主分隔、顶/底栏呼吸空间 |

### 2.4 字体
- **UI 正文/标题**：`Microsoft YaHei UI`
  - 品牌标题：`14px` Bold
  - 窗口/模块标题：`16px` Bold
  - 卡片标题 / 分组名：`13px` Bold
  - 正文 / 按钮 / 输入框：`13px` Regular（主按钮 Bold）
  - 徽章 / 状态栏 / 辅助计数：`12px` Regular
- **工程标识（层名、料号、数值、后缀）**：`Consolas` `13px`（等宽对齐，列表不抖动）；大号 KPI 指标（`role="metricHero"`）使用 `Consolas` `26px` Bold
- **多屏/高分屏自适应**：全局启用 `Qt.HighDpiScaleFactorRoundingPolicy.PassThrough` 精确承接 Windows 100% / 125% / 150% / 175% / 200% 缩放，并按屏幕可用宽高自动钳位窗体尺寸。

### 2.5 动效体系（`MOTION`，全局单一真源：`src/xytd_cam/ui/theme/tokens.py`）
| Token | 值 | 语义与用途 |
| :--- | :--- | :--- |
| `MOTION.micro` | `100ms` | 自绘悬停色阶、按压拉伸与轻触反馈 |
| `MOTION.fast` | `135ms` | 退出/收起、侧栏竖条伸展、滚轮阻尼基准 |
| `MOTION.normal` | `180ms` | 滑块开关、分段键帽、复选框渐绘、横幅展开与画布方向切换 |
| `MOTION.panel` | `220ms` | 侧栏分组抽屉展开（底栏状态点单次上线脉冲固定 `520ms`，见 [dock_controls.py](src/xytd_cam/ui/dock/dock_controls.py)） |
| `MOTION.expressive` | `820ms` | 招牌液体主题揭示动效 |
| `MOTION.press_scale` / `pop_scale` | `0.96` / `1.06` | 主界面自绘按钮（磁贴 / 阶段轨）与复选框按下中心微缩及复选框克制阻尼微弹峰值 |

- **全局减动效与低配精简动效守则**：所有交互动画统一通过 [window_effects.py](src/xytd_cam/ui/theme/window_effects.py) 中的 `motion_duration()` / `is_reduced_motion_enabled()` 响应 Windows「关闭不必要的客户端动画」设置，以及主题对话框（[theme_dialog.py](src/xytd_cam/ui/widgets/theme_dialog.py)）中持久化保存的「低配精简动效模式」（`performance_mode`）。开启任一项后跳过液体换肤、分组抽屉动画、平滑滚轮与 `shake_widget` 水平晃动，直达目标态并保留完整静态视觉反馈。

---

## 3. 核心交互组件与窗口规范

**外观与换肤（2026-12-31 核对）**　[换肤窗口](src/xytd_cam/ui/widgets/theme_dialog.py)左侧为主色、明暗、画布和精简动效设置，右侧为[只读工作台预览](src/xytd_cam/ui/widgets/theme_dock_preview.py)。预览使用原稿阶段的工具目录和示例工单，不连接 Genesis。宽度不足时预览排到设置下方，正文可滚动，标题和操作栏固定。

- [七叶纸扇](src/xytd_cam/ui/widgets/theme_fan.py)合并五套工程预设与原有玫瑰红、深海青两种自定义快捷色。首次打开自动展开，点击转轴或聚焦后按空格收展，收起后点击纸卡也可展开。点击扇叶、左右方向键和上一色／下一色按钮切换主色，选中卡置顶抬升并显示对勾。任意自定义色未匹配扇叶时不显示勾选。
- 收展使用 `MOTION.panel`，选色使用 `MOTION.normal`，连续操作从当前帧续播。系统减动效或精简模式下直接显示终态。白色纸边与金属转轴在深色画布下保留材质色。
- 工作台样例与打开的窗口实时试色。保存外观后写入偏好，取消、Esc 或关闭窗口均还原打开时的主题和精简动效设置。

1. **强制前台唤醒与置顶约定**：
   - 所有子功能弹窗与独立工具统一调用 [window_presentation.py](src/xytd_cam/ui/theme/window_presentation.py) 的 `bring_to_front(widget)` 执行前台唤醒；Windows 10/11 沉浸深/浅标题栏与原生圆角（`apply_win10_window_chrome`）在 `BaseToolDialog.showEvent` / `_on_theme_changed`、通用错误/确认弹窗及 `apply_app_theme_stylesheet` 中自动同步；
   - **工作台主窗口（`XYTD_Dock`）与悬浮球均默认始终置顶**；工作台顶栏与所有业务模块弹窗（`BaseToolDialog`）、需求采集器（`RecorderWindow`）均不放置冗余的「置顶」图钉按钮。
2. **自绘轻量交互组件与矢量图标**　参见[通用对话框](src/xytd_cam/ui/widgets/base_dialog.py)、[图标绘制](src/xytd_cam/ui/theme/vector_icons.py)、[虚拟化选层](src/xytd_cam/ui/widgets/layer_virtual_list.py)和[窗口动效](src/xytd_cam/ui/theme/window_effects.py)。
   - **单色矢量图标工厂**：零 `QtSvg` 依赖 `QPainter` 抗锯齿绘制（`1.5px` 统一描边），覆盖工作台操作键（换肤调色盘、深浅切换、收起为悬浮球、关闭）、分组箭头、下拉框及数值微调框箭头；图标磁盘缓存优先落在 `XYTD_ICON_CACHE_DIR` / `%LOCALAPPDATA%/XYTD_CAM/icon_cache`（见 [vector_icons.py](src/xytd_cam/ui/theme/vector_icons.py)），不污染源码根；刷新按钮挂载 `install_refresh_spin` 点击顺滑 360° 旋转反馈；
   - `LayerSelectCard` / `LayerSelectRow` 与 `DrillLayerCheckBox`：`LayerSelectCard` 默认通过 [layer_virtual_list.py](src/xytd_cam/ui/widgets/layer_virtual_list.py)（`QListView` + `QAbstractListModel` + `QStyledItemDelegate`）承接大层表零卡顿虚拟化渲染与搜索过滤；传统行组件共享 `paint_animated_checkbox` 统一勾选手感，悬停稳不抖动，行底色、左侧竖条与复选框底色/底厚随进度同步 `lerp_color` 过渡，点击带按下 `0.96` 微缩、峰值 `1.06` 阻尼轻弹与 `QPainterPath` 一笔画渐绘对勾；
   - `AnimatedSwitch`：抗锯齿 `QPainter` 滑块开关（`OutBack` 轻过冲 + 按住平滑横向拉伸 + 打断按剩余路程缩时），嵌入无框 `ToggleOptionRow`（悬停/选中底色平滑过渡，支持 Tab/Space 键盘切换、焦点框与禁用灰态）；
   - `SegmentedControl` 用于 2–4 项互斥切换。文字位置和字号固定，字重统一为 `600`，选中项使用 `brand_fg`。浮起的键帽滑块按跨越距离自适应时长（单格约 `150ms`、跨多格封顶 `195ms`、折返按剩余距离缩时）减速滑行，文字高亮随滑块同步过渡，到位不回弹，首次渲染无入场动画。
   - **平滑收展与状态横幅**：`CollapsibleReveal`（双层原生裁剪展开 `180ms OutCubic` + 瞬隐内层快照收起 `135ms OutCubic`）统一承接结果条（`result_card`）、侧栏反馈条与线宽线距原始报告折叠区；`InlineConfirmBar`（带 `1px solid status_warn_border` 警示边框）平滑撑开；无框 `StatusBanner` 以 `OutCubic` 由顶至底自绘展开并兼容定高布局；滚动容器统一使用单定时器指数阻尼平滑滚轮（`_SmoothScrollFilter`）；
- **只读属性徽章与行内可点键帽分层**：只读层标签、计数徽章无硬边框弱化；行内切换键帽（`inlineChip`）默认未变更态采用柔底无硬边框弱化，仅在悬停、按压或激活态（`brand` / `purple` / `warn`）显露实体边框与色阶，避免密集列表框线噪点；
   - 统一错误弹窗 `BaseToolDialog.show_error()` 保留「复制报错」和「打开日志目录」。有诊断报告时显示故障编号或未保存提示，并提供「导出诊断包」。以上操作均不关窗。工作台底栏齿轮左侧的脉搏图标打开[故障诊断中心](README.md#故障诊断中心)。
3. **悬浮工作台交互（`XYTD_Dock`）与液体主题切换（`src/xytd_cam/ui/theme/liquid_theme.py`、`dock_ball.py`）**：
   - **整体结构与尺寸契约（左轨阶段导航 + 右区单屏双列磁贴）**：工作台总宽 `356px`（左工艺阶段轨 `62px` + 右双列磁贴区 `294px`），默认展开高度收敛至 `560~590px`（按屏幕可用高度自动钳位，在 1080p 150% 等效 `680px` 高度下全阶段零纵向滚动）；支持任意位置自由拖动停放与多屏防出屏钳位；
   - 顶栏带 `2px` 品牌识别顶边、统一单色矢量图标（仅保留换肤调色盘、月亮/太阳深浅切换、收起为悬浮球与「退出」前防误触竖分割线，确保 Logo 与 `鑫盈通达 CAM` 完整不截断）；
   - **顶栏目标上下文条（`context_strip`）显式切换与锁定契约**：常态常驻于顶栏标题行下方（单行高 `26px`，与标题行间距 `4px`，圆角 `RADII.control` = `6px`），支持「自动跟随」与「手动锁定」双态切换：
     - **自动跟随态（默认）**：背景 `bg_subtle`，默认无硬边框（悬停显露 `bg_hover` + `1px solid border_strong`），左侧弱化模式标识 `自动`（`text_secondary`）+ 中间等宽目标摘要（未识别时显示 `自动跟随活动页`，已识别则显示 `JOB · STEP`，超出自动省略并附完整 Tooltip）+ 右侧单色矢量下箭头；
     - **手动锁定态**：背景 `bg_selected` + `1px solid border_brand`，左侧 `1.5px` 单色矢量锁图标（`brand_fg`）+ 中间等宽目标 `JOB · STEP`（`Consolas 12px` Bold、`brand_fg`）+ 右侧独立 `20×20px` 解锁按钮 `×`（一键恢复自动跟随）；
     - **交互与传递**：点击目标条异步读取当前已打开的 `JOB / STEP` 清单并弹出基于 `BaseToolDialog` 的紧凑目标选择窗（支持一键「恢复自动跟随」或选择指定 `JOB / STEP` 并「锁定目标」）；锁定态仅限当前工作台会话生效（不持久化跨天误锁），期间启动支持锁定的工具严格使用锁定目标且不弹歧义选单，强依赖当前实时编辑页的选区工具（`select_pad` / `delete_plus_layers` / `impedance_adjust`）保持原有活动页防误操作核验；
   - **顶部固定常用条（用户自定、默认留空）**：紧贴上下文条下方；未固定任何工具时收拢为单行 `32px` 柔底轻提示条（`图钉图标 + 右键任意工具可固定到此处`），不预置写死工具、不画空框占位；用户右键任意磁贴固定工具后，以单行最多 4 格紧凑槽展示（高约 `36px`，坐标固定不动态重排），超过 4 格或点击右侧微箭头可展开为双行最多 8 格，持久化至 `pinned_tools` / `pinned_expanded`；
   - **左侧工艺阶段轨（去静态数字 + 导出沉底）**：上方按制程顺序固定 5 轨（`原稿` / `单片` / `钻孔` / `SET` / `PNL`），中间弹性留白加细横线将 `导出` 沉底定死在左下角；左侧 `3px` 品牌松绿竖条 + 柔绿选中底表示当前浏览阶段，阶段短名旁松绿微点表示当前 Genesis 活跃 Step，图标右上角 `6px` 翠绿点表示该阶段下存在已打开窗口；**开工具不抢轨**：打开工具后自动回写当前活动 Step 时，仅更新顶栏目标摘要与左轨活跃微点，绝不抢切用户当前正在浏览的阶段（避免在「资料导出 / 钻孔处理」连续操作时被拉回 `PNL` 等阶段）；仅当用户在顶栏目标选择器中主动锁定或解锁目标 Step 时，才顺势联动切换至对应阶段；
   - **右侧单屏双列磁贴区（去版本号降噪 + 40 项全直达）**：全部 40 个工具保持独立直达入口；磁贴高 `38~40px`，表面仅留清晰功能名与运行态微标（完整版本号与描述移入悬停 Tooltip），悬停稳不抖动（柔底色阶过渡 + 左侧松绿竖条伸展）；磁贴（双列/主操作/单步胶囊/固定常用槽）与左侧阶段按钮统一复用 `PressAnimationMixin` 提供可打断的精密微动开关按压反馈（按下在 `QPainter` 内围绕中心平滑微缩至 `MOTION.press_scale` = `0.96` + 底色/边框线性压深 + 左侧品牌竖条轻收约 `15%`，松手 `OutCubic` 平滑回弹且不触发布局重排，完整响应键盘空格与低配减动效模式）；**严禁奇数最后一项自动拉宽为通栏**（最后一项占左列、右列自然留白）；仅「原稿处理」首位 `一键整理` 跨两列柔绿主按钮，其正下方紧贴一行 3 颗极紧凑单步小胶囊（`整理外形` / `图形归零` / `建立 Profile`）；一步直执工具（`select_pad` 与 5 个封边）右上角带极轻单色矢量闪电微标；已打开工具右上角显示翠绿点与品牌细边；工具启动加载态展示 `12px` 抗锯齿松绿旋转 Spinner；
   - **磁贴加载态**　双列磁贴、主操作与单步胶囊在常态、已打开和加载时保持相同的居中基准与字号。右侧 `16px` 指示槽距按钮右缘 `SPACING.xs`（`4px`），圆环再内缩 `2px`。按实际绘制字体测量，若文字右缘与圆环间距不足 `SPACING.xs`，加载期间暂隐文字并居中显示圆环，结束后原位恢复。固定常用槽始终在左侧图标原位显示加载圆环，文字位置不变。
   - **底栏与兜底浮层**：底栏集成在线翠绿点（仅离线→在线瞬间单次 `520ms` 微脉冲）、`已开 N`（点击弹轻量已开清单快速前置唤醒或关闭）、`Ctrl+K` 迷你搜索触发（弹出轻量即时搜索浮层，支持新旧名/分组/关键字过滤与上下回车直启）、故障诊断中心（脉搏）、Step 命名设置（齿轮）、360° 旋转刷新与 `APP_VERSION` 徽章；
   - 点击未打开工具时仅在耗时超过 `180ms` 的慢加载或启动报错时，按目标功能窗自身默认尺寸与单/双栏结构按需弹出轻量化骨架屏（[tool_skeleton_dialog.py](src/xytd_cam/ui/dock/tool_skeleton_dialog.py)），快加载直接直开真实窗体；
   - **52px 半透明圆形悬浮球（`_FloatingBallWidget`）**：点击顶栏「收起为悬浮球」后缩为 `52×52` 抗锯齿圆形浮窗（居中品牌 Logo + 主题色外环 + 右下角 Genesis 在线状态圆点），常态 `75%` 透明不遮图、悬停/拖拽平滑变为 `100%` 实心；支持任意拖动停放、左键单击就近展开（自动防出屏）与右键「展开/退出」菜单；
   - **Liquid Theme Reveal（液体主题揭示）**：默认节奏收紧至 `820ms`，采用全顺时针 `Qt.WindingFill` 合并路径稳跑高帧率，并同步联动所有已打开窗口的 Windows 10/11 深/浅沉浸标题栏。
4. **快捷键约定**：
   - 按钮仅在按 `Tab` 或 `Shift+Tab` 切入时显示焦点描边。鼠标点击后移开、弹窗关闭或控件禁用导致焦点自动转移时，不保留焦点描边。保留原有悬停、按下、选中和无边框样式，按钮仍可用空格键触发。见[焦点事件处理](src/xytd_cam/ui/widgets/window_utils.py)和[按钮样式](src/xytd_cam/ui/theme/stylesheet_actions.py)。
   - 子功能弹窗支持主键盘 `Ctrl+Return` 与小键盘 `Ctrl+Enter` 触发主操作；`Esc` 采用分层退避（优先取消展开的内联确认条 → 其次清空当前聚焦的搜索框 → 最后关闭窗口），并屏蔽输入框内普通回车误触发提交（见 [base_dialog.py](src/xytd_cam/ui/widgets/base_dialog.py)）。

---

## 4. 界面布局与交互直觉准则（全模块统一红线）

> 以下准则适用于所有既有窗体迭代与新增功能模块，确保布局合理、风格统一、符合 PCB/FPC 工程师操作直觉。

### 4.1 空间几何直觉优先（Geometry-First）
- **图形映射优于纯文本脑补**　凡涉及板框四角坐标、方位边推拉、板高/框高位移、尾孔排布方向等空间几何操作，严禁仅靠纯文本键值对长条或水平一字横排的「上/下/左/右」按钮表达。须使用 `QPainter` 自绘等比蓝图、视差标尺或按真实四边排布的可点击方位画布，无需额外依赖。
- **精确数值辅助呈现**：图形画布负责一眼建立空间感与防呆方向感，精确等宽坐标（`Consolas`）收敛为画布下方紧凑矩阵或行内徽标，避免整栏滚动。

### 4.2 接近性原则、零嵌套卡片与温和降噪（Proximity, Concentric Surfaces & Restraint）
- **数据与行动就近聚合**：核心 KPI 指标与它的直接动作（如最小线距/线宽数值与其「在 Genesis 定位」按钮）必须融合在同一张仪表卡内，禁止将指标展示与定位按钮拆散在上下两块独立区域。
- **严禁卡片套卡片、去冗余内框与切线**：外层容器使用 `card="true"`（`10px` 圆角）时，内部子区块一律使用无硬边框的柔底 `ruleBox="true"`（`6px` 同心内圆角、`bg_subtle` 浅底）或留白分栏，禁止在 `10px` 卡片内再套 `10px` 卡片，也避免在 `ruleBox` 内再加多余的 `1px` 水平分割线（优先用 `12–14px` 组间留白分区）。
- **亲密性间距（组间 ≥ 2× 组内）**：在不刻意拉高窗体的前提下，同一参数组内的标签、输入框与附属实时预览收紧为 `4–6px`（`SPACING.xs` / `6px`），不同参数组或轴向区块之间拉开至 `12–14px`（`SPACING.md` / `14px`），消除等距平铺造成的归属歧义。
- **徽章与行内芯片温和降噪**：卡片标题栏禁止并排 3 个及以上只读胶囊争抢焦点——收敛为「1 个核心状态徽章 + 轻文字元信息（`role="metaInline"`，用 `·` 分隔）」；列表行内未修改的默认态芯片（`variant="inlineChip"` 无 `chipTone`）采用浅底无硬边框弱化样式，仅在已变更/锁定/告警态（`brand` / `purple` / `warn`）及悬停时显露清晰边框，突出异常与主焦点。
- **父子层级清晰归组**：受总开关控制的从属参数（如规格文字开关下的 `PCS` 微调框与实时预览）须内嵌于同一子容器内，关闭父开关时自动折叠收起或清晰弱化，不与父开关平齐堆叠。
- **必读工程数据对比度**：工程坐标、刀号/孔号、文件名/规格预览及列表表头等必读信息（`role="monoSmall"` / `role="secondary"`）统一使用 `text_secondary`（≥ 7.5:1），严禁落入低对比弱字；`text_muted` 仅用于占位符、版本号与低优辅助说明，且全底色对比度保持 ≥ 4.5:1。

### 4.3 控件语义与交互解耦（Control Semantics）
- **互斥切换统一组件**　2–4 项互斥选项一律使用 `SegmentedControl`（或 `variant="choice"` + `active="true"`）。为保持浅色和暗夜主题一致，禁止引入原生 `QRadioButton`，也禁止将无选中态样式的 `variant="pill"` 用作互斥开关。
- **单选与多选视觉区分**：多选图层行使用 `LayerSelectRow` 方形复选框；单选列表（如仅能选一个目标钻孔层）须采用单选圆点语义，禁止借用方形复选框误导为多选。
- **浏览预览与勾选执行解耦**：左右分栏的「选层 + 预览」窗体中，点击行查看右侧详情/刀具预览不得顺带误改该层的勾选状态，勾选与预览须各自拥有清晰点击反馈。
- **低频说明不常驻占位**：规则口径与「不可撤销」警示一律通过 `LayerSelectCard` 标题栏的 `?` 悬浮徽标（`make_help_badge`）与琥珀色 `warn` 徽章承接，禁止在选层列表上方常驻多行说明文字挤压列表空间。

### 4.4 呼吸排版、唯一主操作重心与流程闭环
- **防窄栏按钮挤压**：参数区或窄右栏（`≤ 300px`）严禁单行硬塞 3 个及以上长文案按钮；高频数值预设拆分为轻量胶囊行（`pill`），与次级配置动作分行呼吸排布，并明确区分「全局参数跟随」与「单层覆盖锁定（提供一键 `×` 解除）」。
- **唯一主操作重心**：弹窗右下角为全局唯一主行动按钮（`variant="primary"`）；两阶段流程（如生成后再导出）须在底栏平滑切换主/次按钮角色，禁止在窗体中部额外插入第二个主按钮或突兀跳变窗口高度。
- **非模态窗体热刷新闭环**：所有依赖 Genesis 当前工单/Step/图层上下文的非模态子窗体，顶栏一律提供「刷新」按钮（复用 `BaseToolDialog.reload_step_context`），确保工程师在 Genesis 切换料号或改层后无需关窗重开。
- **零重建筛选与防撑宽**：选层搜索统一复用 `LayerSelectCard` 隐藏行筛选（禁止每次按键 `clear()` 重建控件）；底栏 `status_label` 及所有动态摘要行须设 `QSizePolicy.Ignored` 省略 + Tooltip，防止长文本横向撑爆窗体；常规完成反馈优先使用无打断的 `show_result_banner()`，仅在不可逆高危操作前弹确认框。
- **完成提示与目录操作**　`show_result_banner()` 用 `status_success_bg` 底色和 `status_success_fg` 文字展示结果，右侧「打开目录」沿用标准次级按钮样式。提示条和按钮均不加左侧强调条。
- **输出目录**　带「自动分拣」开关的 `OutputDirCard` 在开关两种状态下均不显示「恢复默认」。关闭分拣时，空路径自动填入默认目录，已有路径保持不变。

---

## 5. 双主题与视觉细节红线（Do / Don't）

| 维度 | 必须遵循（Do） | 严禁出现（Don't） |
| :--- | :--- | :--- |
| **深色模式高亮文字** | 大号 KPI 数值、重点箭头、强调文案一律使用 `COLORS.brand_fg`（深色 `#58DA93`，高对比度） | 将实心按钮底色 `COLORS.brand_primary`（深色 `#258550`）用作深底文字色 |
| **告警与状态横幅** | 统一复用自绘双主题组件 `StatusBanner`，并置于顶栏正下方或关联区块顶部 | 手写内联 `setStyleSheet` 静态色块；把横幅放在窗体最底部却写“下方控件” |
| **实时换肤联动** | 优先使用全局 QSS 动态属性；确需内联样式的窗体必须覆写 `on_theme_changed()` 同步刷新 | 打开态切换浅/深主题后残留旧主题白底块或低对比度文字 |
| **热区与列表密度** | 顶栏图标按钮 ≥ `28×28px`，列表行高 ≥ `32px`，空分组收拢为紧凑弱提示 | 密排 `≤ 24px` 微小图标导致高分屏误点；空分组占据整张空白大卡 |
| **新页面交付自检** | 新建或改版任意窗体前须通读本文件 §2–§5，交付前运行 [check_ui_layout.py](scripts/check_ui_layout.py)（已接入 `check_release.py` 门禁）验证双主题、多视口、对比度矩阵与硬编码色值（合法特例须加 `# token-exempt:` 注释），并核查窄窗无截断 | 跳过规范自检、硬编码未经令牌化的字面色值或仅在浅色单一分辨率下目测收尾 |
