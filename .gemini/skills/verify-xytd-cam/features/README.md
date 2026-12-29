# XYTD_CAM 功能验收地图（Feature Map）

> 本目录是 XYTD_CAM 的维护型用户视角验收真相源，对应 [specs/release_checklist.md](../../../../specs/release_checklist.md) 的 8 大高频核心路径。每次新增高频回归或修复线上缺陷时同步更新。

## 通用驱动约定

1. **离线冒烟与布局检查**：优先走 `scripts/check_ui_layout.py` 与 `tests/test_ui_smoke.py` 的 Preview Mock Service。
2. **语义断言优先**：核对可见窗口状态横幅、按钮可用态、明细列表项数、回执 JSON 字段及落盘输出文件（DXF/GBR/DRL/TGZ），不依赖易漂移的屏幕绝对坐标。
3. **双视口双主题**：所有界面改动必验 `1600x900` 与 `960x520`、浅色与深色主题，核对执行前后窗体不缩水、控件无重叠裁切。
4. **缺前置即报失败**：样本缺失必需层别或环境不可达时，显式写入 `Skipped` 或 `Gotchas`，严禁削弱断言凑通过。

## 核心功能索引（8 大高频模块）

| 模块 | 文件 | 覆盖重点 |
|---|---|---|
| 线宽线距检测 | [line-check.md](line-check.md) | 原稿/单片双入口、门禁自定义、孔环 `pth_ar`、异网表第 6 行、虚拟标尺清除 |
| 单体图与贴片图 | [makedwg.md](makedwg.md) | 矩阵序选层、外形来源切换、A4 比例排版、微调保留、导出后删临时层 |
| 钻带导出与清孔 | [output-drl.md](output-drl.md) | 非标 Step 从属关系、清孔前检查、多机台切换、输出内容逐孔核验 |
| 钻孔取整与孔距 | [drill-resize.md](drill-resize.md) | 取整边界、自定义径、双端虚拟标尺、跨层先缩后扩与异常锁定 |
| 槽刀 +2µm | [slot-add-one.md](slot-add-one.md) | 预览勾选解耦、按刀号精确写表、撞刀零写表拦截、回执丢失锁定 |
| 铜皮互转与 DFM | [copper-convert.md](copper-convert.md) | 线性/面分离、网格铜皮互转、写前备份、异常中断原图保全 |
| 原稿整理与单片 | [origin-cleanup.md](origin-cleanup.md) | 外形闭合、最低最左归零、误关继续、创建单片逐层复核 |
| GBR/DXF/TGZ 输出 | [exports.md](exports.md) | GBR 网络门禁、DXF 从属 1:1、TGZ 禁覆盖、分拣命名与旧件保护 |
