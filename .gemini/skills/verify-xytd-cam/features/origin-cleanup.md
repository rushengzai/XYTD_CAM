# 原稿整理与创建单片（Origin Cleanup & Create Edit）

## Sub-features
- 外形整理（闭合检查、弧边顺接、不放过断口）与按真实最低最左点归零（允许负 X）
- 已有等价 Profile 不重复建框，全部图层与已有 Profile 同步位移
- 一键整理外形异常暂停后的「误关继续」会话记忆（按工具/料号/Step 隔离）
- 创建单片（含钻孔与反向线段逐层复核通过后打开，已有目标不覆盖）

## How to get to it (user POV)
1. 打开原稿 Step，在 `XYTD_Dock` 进入「原稿整理」执行外形检查、归零与创建单片。
2. 遇到外形异常暂停后修复原稿并重开窗口，核对可选择继续或重新开始。

## Driving it with harness
- **离线验证**：
  ```powershell
  $env:PYTHONPATH="src"
  .\.venv312\Scripts\python.exe -m unittest tests/origin_copy_cases.py -v
  ```
- **实机（Hyper-V）**：用外框含低点圆弧、左侧伸出及反向线段的副本，核对全部图层归零偏移一致、Profile 轮廓闭合且图元差异时不自动覆盖打开目标。

## Gotchas
- 严禁通过直接删短边或放宽工艺公差让不闭合外框强行通过；
- 换料号、换 Step 或全部成功后重开不得误用旧会话恢复进度。
