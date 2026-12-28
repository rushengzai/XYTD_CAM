# 当前交接

[项目索引](../../PROJECT_INDEX.md) · [历史索引](history/README.md)

## 当前基线

2026-12-28，工作分支 `feat/colleague-v332-port`，基线 `526054c`（V3.62）。本地开发版套件 **`V3.63`**、钻带 **`V1.32`**、金面积 **`V1.16`**、单体图 **`V1.37`**、贴片图 **`V1.63`**，采集器沿用 **`V1.10`**。各工具版本见[工具清单](../../README.md#工具清单)。本轮仅改开发版，未重新打包、安装、改动 F10 或发布。Python 3.12 迁移第 05 阶段 S01 尚未放行，历史 S01 逐轮明细已归档至[版本档案](history/releases.md#版本变更记录)与[S01 合成联测](history/s01_20261228.md)。

- **开发进展**
  - `ce4f9e0`（V3.57）：完成拼板钻带核验（V1.29）与[离线复核](../../specs/output_drl.md#分级与离线复核)，加强[当前页保护](MAP.md#调用链)及半圆/线性分离现场保护。[104 批拼板复验](history/s01_20261228.md#v357-拼板复验)中 73 批交付、18 批清孔前停止、13 批清孔后隔离；新直槽换算继续人工复核，[分离线性铜皮](../../specs/linear_separate.md)维持生产停用。
  - `a7eefeb`：新增工程离线工具链（[诊断分诊](../../scripts/triage_diag.py)、[分支开发包审计](../../scripts/audit_branch_pack.py)、[只读 ISO 构建](../../scripts/iso_builder.py)与[Hyper-V 验收规划](../../scripts/vm_verify_runner.py)），并将 [UI 布局巡检](../../scripts/check_ui_layout.py) 纳入 [发布检查](../../scripts/check_release.py)（默认门禁增至 10 项，严格发版门禁 12 项）。
  - `cab666f` & `75f6160`（V3.58 / 采集器 V1.10）：落地档位 2 自定义换肤全矩阵 WCAG AA 对比度护栏、Qt 5 胶囊圆角钳制与默认行内芯片降噪，并将去 AI 味对比度、亲密性间距与温和降噪全量推广至 47 个 UI 文件。
  - V3.59 优化了工具窗与骨架屏的外框中心对齐定位、避让后二次外框钳位及窗体变大时的双轴越界校正（[tool_skeleton_dialog.py](../../src/xytd_cam/ui/tool_skeleton_dialog.py)、[line_check_placement.py](../../src/xytd_cam/ui/line_check_placement.py)、[compact_tool_body.py](../../src/xytd_cam/ui/compact_tool_body.py)）。
  - V3.62 本地开发版更新[钻带选择与复核](../../specs/output_drl.md)，保留同名直接覆盖和逐孔核验。见[8 张问题工单副本复测](history/drl_retest_20261228.md)。
  - V3.63 区分[钻带生成或导出失败与内容核验失败](../../specs/output_drl.md#21-校验后交付)。[金面积](../../specs/gold_area.md#4-辅助层清理与归属风险)兼容 COVERLAY 拍平层及继承属性的备份层，保留 E105 空信号备份核空保护。
  - V3.63 同步[单体图与贴片图 DXF 导出参数](../../specs/makedwg.md)（`makedwg V1.37`、`makedwg_smt V1.63`），按现场 Genesis 设置打断圆弧、以轮廓输出面并转换为填充。
- **当前验证状态**：
  - 2026-12-28，本地 V3.63 的 `scripts/check_release.py` 默认 10 项检查全部通过，覆盖 3,246 项单元测试和 28 个窗口组合；`scripts/lint.py --all`（559 文件）通过，`scripts/sync_docs.py` 确定性差异为 0 项，`scripts/doc_links.py` 未发现断链。
  - 分层解耦与钻带/当前页离线复核见[分层解耦核验](history/dependencies_20261228.md)与[S01 合成联测](history/s01_20261228.md)。实体屏幕高分屏、多主题及 Genesis 实机样本（含 COVERLAY 拍平、10004 报错与 `makedwg` DXF 参数对比）另行核对。

## 下一步

- 若准备分发，须经授权后按[构建记录](RUNBOOK.md#构建与发布检查)打包，单独核验安装和回退。
- 按[风险记录](RISKS.md)和[实机清单](../../specs/release_checklist.md)在 Win10/11 x64 环境核验待发安装版。重点覆盖 47 文件 UI 改版及 5 预设×4 画布氛围高分屏渲染、骨架屏中心对齐与双轴越界校正、虚拟化图层列表焦点交互、旧入口 10004、无 Python 新装与回退、实体 F10、原生 200%、真实工单关页与跨会话复核。
- 注册原点与换向口径待工艺确认；保留半圆短线拦截，[分离线性铜皮](../../specs/linear_separate.md)暂停生产使用；金面积仅 PNL 结果可作生产依据；钻带普通入口仍依赖 AutoCAM.LT，[隔离站 30/30](../../specs/output_drl.md#第四阶段逐件对照)仅限 2S 软件对照，单面、真实多层、安装版、设备与发布授权分别核实。
