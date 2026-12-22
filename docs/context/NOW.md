# 当前交接

[项目索引](../../PROJECT_INDEX.md) · [历史索引](history/README.md)

## 当前基线

2026-12-22 套件源码 V3.04，采集器 V1.7，35 个工具见[工具清单](../../README.md#工具清单)。在保留 V3.03 [故障诊断中心](../../README.md#故障诊断中心)的基础上合入优化后的三项功能更新：`makedwg` V1.28、`line_check` V1.18、`copper_to_mesh` / `mesh_to_copper` V1.1（`makedwg_smt` 保持 V1.2）。尚未打包发版，安装和 Genesis 实机验收待完成。历次改动见[版本档案](history/releases.md#版本变更记录)。此前各阶段的测试与[钻带副本试验](history/verification_20261219_21.md#钻带独立化)仅适用于记录所列范围。

## 文档同步与验证

- 2026-12-22，V3.03 源码在 Python 3.8.10 x64 上最终全量测试 2,096 项通过，9 项发布检查通过。独立 Runner 在分离的日志目录模拟失败，新进程重读故障库后导出的 ZIP 含两端异常位置。实机验收见[故障诊断清单](../../specs/release_checklist.md)。
- [单体图](../../specs/makedwg.md)支持排版预览、PROFILE 外形、板外图元保留、底层镜像方向和图框填充率。保留工作台进度恢复、旧图备份和失败回滚。先在独立目录核实 DXF，交付成功后按[新建层删除规则](../../specs/makedwg.md#3-生成后导出单体图-dxfv15-新增)核实并自动删除图层。
- [钻带](../../specs/output_drl.md)在清孔前拒绝不完整的 Step 回显。[槽刀 +2μm](../../specs/slot_add_one.md)执行失败后需核对实表并刷新。
- [毫米操作](../../src/xytd_cam/core/genesis_client.py)复核切换与恢复结果。[金面积](../../specs/gold_area.md)按登记及实读属性清理辅助层，整条解析面积回显。

前版 V3.02 的修复提交 `35d9a47` 在 Python 3.8.10 x64 上通过 2,089 项测试和 9 项发布检查。22 个选层入口在浅、深两种主题下通过离屏点击和绘制检查。打包、快进主分支和推送版本标签的授权仅适用于 V3.02。产物按[构建记录](RUNBOOK.md#构建与发布检查)核对，安装和 Genesis 固定样本验收待完成。

## 下一步

- 对照[风险记录](RISKS.md)和[实机清单](../../specs/release_checklist.md)验证安装版及隔离工单。保留 Windows 7 x64 兼容抽检。金面积仅 PNL 结果可作生产依据，其他 Step 结果待确认。
- 钻带普通入口仍依赖 AutoCAM.LT。[隔离站 30/30](../../specs/output_drl.md#第四阶段逐件对照)仅限 2S 软件对照。单面、真实多层、安装版、设备、用户验收及发布授权仍须分别核实。
