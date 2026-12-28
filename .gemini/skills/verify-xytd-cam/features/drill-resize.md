# 钻孔取整与最小孔距（Drill Resize）

## Sub-features
- 工作台单入口、打开自动检查、刷新与切 Step 重算
- 就近取整（124/125/135/165/175/185 µm 边界）、任意圆孔自定义目标径、槽刀不改、100 µm 下限与大幅扩径拦截
- 顶部最小孔距虚拟双端标尺定位（含跨双层）及一键/关窗清除
- 跨层先缩后扩、循环依赖停止、写前快照与异常锁定

## How to get to it (user POV)
1. 在 `XYTD_Dock` 打开「钻孔取整」，确认自动加载钻孔层并显示极值孔径与最小孔距。
2. 勾选需补偿层，核对预览目标孔径、点击孔距项触发虚拟双端标尺定位，执行取整后刷新核验实际钻径。

## Driving it with harness
- **离线验证**：
  ```powershell
  $env:PYTHONPATH="src"
  .\.venv312\Scripts\python.exe -m unittest tests/drill_resize_cases.py tests/drill_analysis_cases.py tests/drill_window_cases.py -v
  .\.venv312\Scripts\python.exe scripts/check_ui_layout.py --json
  ```
- **实机（Hyper-V）**：用含同径不同号、跳号、成品径大于钻径、同时含 PTH to PTH 与零间距 PTH to Rout 的隔离副本，核对仅计孔到孔、未选刀小数不变、成品径不变。

## Gotchas
- 执行异常或回执不明时必须锁定界面，严禁去掉快照盲目重发；
- 缺层或截断读取时不得把局部值当作全局最小孔距。
