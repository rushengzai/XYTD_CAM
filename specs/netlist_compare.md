# 网络对比 V1.1

2026-12-31 按同事 V3.80 开发包与 Genesis 录制命令核对[对比服务](../src/xytd_cam/modules/netlist_compare.py)。入口位于「单片处理」，工具 ID 为 `netlist_compare`。已在断网测试机 `XYTD-AUTO-W10`（真实 Genesis E105，2 层脱敏样本）完成 0 缺陷通过与短路高亮实测（`run_20261231_093337_ec0105`）；独立窗体的安装版验收另行核对。

## 对比范围与写入边界

打开和刷新只读加载工单与 Step 清单。按当前命名配置预选原稿（参考）和单片（目标），未匹配时提示手动选择。工单和两个 Step 均须非空，两个 Step 忽略大小写后必须不同。执行前按工单清单还原实际大小写，缺少任一 Step 时停止。

**开始对比会更新两个 Step 的参考网络表。** 若要保留原参考网络表，请在工单副本上核验。中途失败时，应检查已执行更新的 Step。

[导出 GBR](output_gerber.md#3-导出前网络检测门禁v12-新增) V2.44 启用前检时，静默检测和缺陷高亮均与本工具共用下述 `netlist_ref_update`、`ref/ref` 比对及报告解析流程。现场回报的 2 层与 4 层 E105 专项对照（`run_20261231_094235_6c9f6d`）已通过未检出状态、0 缺陷放行、短路阻断和开路阻断。

## 共用命令顺序

1. 参考 Step 执行 `netlist_recalc(type=cur, display=top)`，随后执行 `netlist_ref_update(source=cur, radius=0, reduce=yes)`。
2. 目标 Step 执行 `netlist_recalc(type=cur, display=bottom)`，随后对目标执行同样的更新。
3. 依次执行双方的 `netlist_recalc(type=ref)`，参考在上，目标在下。
4. 执行 `netlist_compare(type1=ref, type2=ref, display=no)`，六项过滤均为 `no`。通过 `netlist_save_compare_results` 保存报告到不含逗号的 ASCII 临时路径。
5. 检出短路或开路时先执行 `netlist_page_open(set=check)`，重跑步骤 1–4 的比对命令，改用 `display=yes` 并保留高亮页，无需再次保存。高亮失败时记录日志、保留首次报告并提示未能打开视图。

## 报告与窗体

依次尝试 UTF-8（兼容 BOM）、GBK、Latin-1。以 `Shorted` 和 `Broken` 两区的 `Total` 为准，任一计数缺失、重复或非十进制非负整数都报错。命令失败或报告不可读也不能判为通过。映射列中的 `"` 沿用本区上一行同列网络名。短路按目标网络归组，开路按参考网络归组。

[窗体](../src/xytd_cam/ui/tools/netlist_compare_window.py) 初始 720×540，最小 620×440。顶部切换 Step 或刷新，范围卡并排选择参考与目标。执行期间禁用输入。零缺陷显示成功和「0 短路 · 0 开路」，有缺陷显示警示、两类计数、网络映射与高亮状态。结果明细只读，可复制。切换选择或刷新后清空旧结果。

离线预览可用 `XYTD_PREVIEW_NETLIST_DEFECT=1` 切换到缺陷样例。回归用例见[服务与窗体测试](../tests/test_netlist_compare.py)，现场核对见[实机清单](release_checklist.md)。
