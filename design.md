# 鑫盈通达工程自动化（XYTD_CAM）UI 设计规范

> 本文件是 `XYTD_CAM` 桌面端视觉与交互的唯一规范源——**精密工作台双主题体系（浅色「护眼松绿」+ 深色「暗夜松林」）**，提炼亲自然风格的温润护眼色温与有机圆润层次，融合 PCB/FPC 工程软件所需的高信息密度与精密操控感。
> 运行环境红线：**Python 3.8 (64-bit) + PyQt5 5.15**，同时原生兼容 Windows 7 64-bit（禁用 `WA_TranslucentBackground`）与 Windows 10/11。

---

## 1. 设计原则
- **温润护眼 × 精密清晰**：以极浅植物暖雾白画布衬托纯白浮层卡片，主色取契合 PCB 阻焊工艺的**沉稳松林绿**，辅以**温润铜棕**与**静谧天青**，紧贴纯黑 Genesis 2000 画布长时间作业不刺眼。
- **有机圆润、零空间浪费**：采用等距内缩圆角（卡片 `14px` → 控件 `10px` → 徽章 `6px` → 胶囊 `999px`），外框贴边侧栏在 Win7 无边框模式下严守直角外廓、内部卡片享柔和圆角。
- **自然反馈与高效交互**：自绘抗锯齿滑块开关（`AnimatedSwitch`）、分段胶囊切换器（`SegmentedControl`）、侧栏「最近常用」快捷区与分组折叠记忆、层列表左侧激活指示条，所有高频操作少点击、即刻有反馈。
- **高有效信息密度**：去除营销标语与冗余说明；核心页面仅保留标题、关键上下文键值对（`JOB`/`STEP`）、交互主控件与明确主次操作按钮。

---

## 2. Design Token（全局单一真源：`src/xytd_cam/ui/tokens.py`）

### 2.1 色彩体系
| Token | 色值 | 语义与用途 |
| :--- | :--- | :--- |
| `bg_canvas` | `#F4F6F1` | 窗体底层植物暖雾白画布 |
| `bg_surface` | `#FFFFFF` | 卡片、输入框、列表容器纯白表面 |
| `bg_header_tint` | `#F7FAF5` | 顶栏卡片微绿渐变起点 |
| `bg_subtle` | `#EAEFE6` | 苔雾浅底：次级区、胶囊槽、非激活按钮底 |
| `bg_hover` | `#EDF4EA` | 松雾悬停背景 |
| `bg_selected` | `#E2F0E6` | 松林浅绿选中态背景 |
| `border` | `#DCE3D8` | 卡片、输入框默认 1px 暖石细边框 |
| `border_strong` | `#C1CDBE` | 悬停边框、卡片底部轻浮层边、分割线 |
| `border_brand` | `#9AC8AD` | 松绿激活态、选中卡片边框 |
| `brand_primary` | `#1F6E43` | 鑫盈通达松林绿主按钮、焦点框、高亮文字 |
| `brand_hover` | `#175835` | 主按钮悬停 |
| `brand_pressed` | `#114227` | 主按钮按下 |
| `brand_disabled` | `#9BBFA9` | 主按钮禁用态 |
| `brand_accent` | `#2E8B57` | Genesis 在线连接翠绿指示点 |
| `accent_copper` | `#B4692E` | 温润铜棕（呼应 PCB 铜箔与自然暖色） |
| `text_primary` | `#1C2A22` | 深松墨主标题、列表主文案、核心键值 |
| `text_secondary` | `#4E5E54` | 苔灰次级标签、键名、分组标题 |
| `text_muted` | `#7F8F85` | 占位符、版本号、未上线灰态 |
| `status_success_bg` / `fg` / `border` | `#E3F4E8` / `#166534` / `#A7D7B7` | `board` 板层徽章、在线状态、成功横幅 |
| `status_info_bg` / `fg` / `border` | `#E4F2F6` / `#1E607A` / `#AAD3E1` | `signal` 线路层 / 电磁膜清透天青徽章 |
| `status_warn_bg` / `fg` / `border` | `#FBF0DE` / `#9A5518` / `#E7C493` | `solder_mask` 阻焊 / 阻焊油墨温润铜琥珀徽章 |
| `status_purple_bg` / `fg` / `border` | `#F1EAF8` / `#6B3FA0` / `#D2BBE8` | `bottom` 背面镜像柔和紫徽章 |
| `status_danger_bg` / `fg` / `border` | `#FDECEC` / `#B42318` / `#F2B8B5` | 异常报错、离线警告 |

#### 暗夜松林深色主题（`DARK_COLORS`，通过 `COLORS` 动态代理无缝切换）
| Token | 色值 | 语义与用途 |
| :--- | :--- | :--- |
| `bg_canvas` / `bg_surface` / `bg_header_tint` | `#111814` / `#19231D` / `#1E2C24` | 深松墨低眩光画布、浮起卡片与顶栏渐变 |
| `bg_subtle` / `bg_hover` / `bg_selected` | `#222F28` / `#27392F` / `#1D3C2C` | 次级容器、悬停态与选中松绿底色 |
| `border` / `border_strong` / `border_brand` | `#2B3B32` / `#3D5346` / `#397E57` | 深色层次细边与激活边框 |
| `brand_primary` / `brand_fg` / `brand_accent` | `#258550` / `#58DA93` / `#45C982` | 实心主按钮、高对比翠绿文字徽章与在线指示点 |
| `text_primary` / `text_secondary` / `text_muted` | `#E6EFE9` / `#A6BBB0` / `#738A7E` | 柔和暖白主文与高可读次级层级 |
| `tooltip_bg` / `tooltip_fg` / `tooltip_border` | `#25342C` / `#EEF5F0` / `#3E5548` | 深色浮层提示框 |

### 2.2 圆角（等距内缩体系）
| 层级 | Token | 值 | 说明 |
| :--- | :--- | :--- | :--- |
| 外层卡片容器 | `RADII.card` | `14px` | 顶栏、分组面板、左右主卡片 |
| 内嵌控件 | `RADII.control` | `10px` | 按钮、输入框、列表容器（`14 - 4 = 10`） |
| 徽章、列表行与状态标签 | `RADII.badge` | `6px` | 层属性标签、列表内部勾选行（`10 - 4 = 6` 同心圆角）、版本角标、`JOB` 标签 |
| 胶囊与圆点 | `RADII.pill` | `999px` | 滑块开关、分段胶囊、筛选胶囊、状态点 |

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
- **工程标识（层名、料号、数值、后缀）**：`Consolas` `13px`（等宽对齐，列表不抖动）
- **多屏/高分屏自适应**：全局启用 `Qt.HighDpiScaleFactorRoundingPolicy.PassThrough` 精确承接 Windows 100% / 125% / 150% / 175% / 200% 缩放，并按屏幕可用宽高自动钳位窗体尺寸。

---

## 3. 核心交互组件与窗口规范
1. **强制前台唤醒（解决缩进任务栏）**：
   - 所有子功能弹窗与侧栏统一调用 `bring_to_front(widget)`；子弹窗右上角提供「置顶」胶囊按钮。
2. **自绘轻量交互组件与矢量图标（`src/xytd_cam/ui/base_dialog.py`、`window_utils.py`）**：
   - **单色矢量图标工厂**：零 `QtSvg` 依赖 `QPainter` 抗锯齿绘制（`1.5px` 统一描边、置顶激活态实心填充），覆盖侧栏操作键、分组箭头、复选框对勾、下拉框及数值微调框箭头，Win7/Win10/Win11 渲染一致；
   - `AnimatedSwitch`：抗锯齿 `QPainter` 滑块开关（140ms `OutCubic` 平滑滑动 + 悬停微提亮），嵌入 `ToggleOptionRow`（支持悬停反馈、Tab/Space 键盘切换与禁用灰态）；
   - `SegmentedControl`：带 `140ms OutCubic` 可打断滑动白底滑块的分段胶囊选择器（首次渲染无入场动画），用于 2–4 项互斥切换（DXF 文件模式、钻带旋转角、批量拉边模式/方向、MARK 工艺边、尾孔方向）；
   - 只读属性徽章与行内可点芯片分层：只读层标签无硬边框弱化，行内切换按钮（`inlineChip`）带细边、悬停松绿反馈与 `1px` 按压微下沉；
   - 统一错误弹窗 `BaseToolDialog.show_error()`：自定义护眼卡片弹窗，内置「复制报错」（点击反馈「已复制 ✓」且**不关窗**）与「打开日志目录」（亦不关窗）一键排障按钮。
3. **贴边侧栏交互（`XYTD_Dock`）与液体主题切换（`src/xytd_cam/ui/liquid_theme.py`）**：
   - 顶栏带 `3px` 松林绿品牌识别顶边、统一单色矢量图标（含月亮/太阳主题切换键）与「退出」前防误触竖分割线（淡红悬停态）；支持拖拽靠左/靠右吸附、严格收拢为 `44px` 温润拉手窄条；
   - **Liquid Theme Reveal（液体主题揭示）**：仅在侧栏顶栏提供切换按钮，点击后从按钮正下方流出带自然摆动、粗细脉动与分离液滴的细长液柱 → 触底飞溅与局部涟漪 → 底部双波起伏积聚 → 平稳上涨覆盖全窗；使用 `QPainterPath.united()` 真几何并集裁剪双层高分屏快照，不重建业务控件、不抢焦点、保留搜索/滚动与业务状态，兼容 Win7（零 `WA_TranslucentBackground`），自动响应重复点击打断、缩放/折叠/滚动收口与系统减弱动画降级；主题状态持久化至 `dock_prefs.json`，所有子功能窗体与独立工具启动首屏即恢复记忆主题（预览模式下已打开子窗体同步刷新）；
   - 搜索框下方提供 2 列自适应「最近常用」快捷胶囊区（最多 3 项，防溢出与零重影），分组卡片常驻显隐切换以保留滚动位置，并持久化停靠边、分组折叠态与常用记录；
   - 功能卡片左侧带悬停点亮松绿竖条，底部状态条支持长文案自动省略与在线柔绿连接胶囊。
4. **快捷键约定**：
   - 子功能弹窗支持主键盘 `Ctrl+Return` 与小键盘 `Ctrl+Enter` 触发主操作、`Esc` 关闭窗口。
