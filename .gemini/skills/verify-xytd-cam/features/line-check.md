# 线宽线距检测（Line Check）

## Sub-features
- 原稿 / 单片双入口线宽线距扫描
- 自定义门禁阈值（mm）与多状态等级（通过 / 待复核 / 报警 / 检查不完整）
- 最小孔环尺寸（`pth_ar`）录入与异网络间距表第 6 行 `PTH to Copper`
- 几何项定位虚拟标尺（端帽、箭头、清晰数字笔宽）及清除/切页/关窗自动删临时层

## How to get to it (user POV)
1. 唤起 `XYTD_Dock` 工作台，点击「线宽线距」（原稿或单片入口）。
2. 无活动编辑页时确认出现阻断提示；打开目标 Step 后点刷新重读上下文。
3. 选层并设置门禁，点击「开始扫描 / 重新扫描」，在明细下拉框点击任意几何项触发定位。

## Driving it with harness
- **离线验证**：
  ```powershell
  $env:PYTHONPATH="src"
  .\.venv312\Scripts\python.exe -m unittest tests/test_line_check.py tests/test_line_perf_phase2.py -v
  .\.venv312\Scripts\python.exe scripts/check_ui_layout.py --json
  ```
- **实机（Hyper-V）**：使用含通孔/盲埋孔/临界线距的 2 层与 4 层只读样本，核对回执 JSON 中 `pth_ar` 计数、标尺临时层创建与关闭后自动删除、以及定位截图数字可读性。

## Gotchas
- 跨层同名铜岛未确认导通时不得漏报，须标记待复核；
- 标尺数字线宽过粗会导致高缩放下糊成一坨，截图验收须专门核对定位数字边缘清晰度；
- 线检忙碌时工作台必须拒绝直接退出。
