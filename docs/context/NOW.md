# 当前交接

[项目索引](../../PROJECT_INDEX.md) · [历史索引](history/README.md)

## 当前基线

2026-12-21 在 `d00fabc` 基础上复核六项修复。套件 V2.83、采集器 V1.7，25 个工具见[工具清单](../../README.md#工具清单)。[三批整改](history/verification_20261219_21.md#钻孔整改进度)及本轮修复未单独升版。此前各阶段的测试与[钻带副本试验](history/verification_20261219_21.md#钻带独立化)仅适用于记录所列范围。

## 文档同步与验证

- [钻带](../../specs/output_drl.md)在清孔前拒绝不完整的 Step 回显。[单体图](../../specs/makedwg.md)先在独立目录核实 DXF，再交付。[槽孔+2](../../specs/slot_add_one.md)执行失败后需核对实表并刷新。
- [毫米操作](../../src/xytd_cam/core/genesis_client.py)复核切换与恢复结果。[金面积](../../specs/gold_area.md)按登记及实读属性清理辅助层，整条解析面积回显。

独立工作树使用 Python 3.8.10 x64，全量 1,692 项测试通过。[文档核验](RUNBOOK.md#文档核验)未发现 README 确定性差异。未计入并行开发的单体图排版改动。未打包、安装、操作真实 Genesis 或发布。

## 下一步

- 对照[风险记录](RISKS.md)和[实机清单](../../specs/release_checklist.md)验证安装版及隔离工单。保留 Windows 7 x64 兼容抽检。金面积仅 PNL 结果可作生产依据，其他 Step 结果待确认。
- 钻带普通入口仍依赖 AutoCAM.LT。[隔离站 30/30](../../specs/output_drl.md#第四阶段逐件对照)仅限 2S 软件对照。单面、真实多层、安装版、设备、用户验收及发布授权仍须分别核实。
