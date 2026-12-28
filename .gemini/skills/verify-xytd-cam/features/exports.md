# 资料输出三件套（GBR / DXF / TGZ）

## Sub-features
- `output_gerber`：默认开启导出前网络检测门禁、常用涨缩与重置 1.0 布局稳定、直出与中文分拣命名（`X-2.0Y-5.0` 前单空格）
- `output_dxf`：底层默认镜像、从属 Step 1:1 导出与源层预处理、直接涨缩同步前拦截、合并与分层导出
- `output_tgz`：保存选项、归档内 Step/Profile/图元完整、禁覆盖旧件保护
- 换料号后不沿用旧输出目录与逐层参数，失败时正式目录旧件逐字节不变

## How to get to it (user POV)
1. 在 `XYTD_Dock` 打开对应输出工具，选层并配置涨缩/分拣目录。
2. 执行导出后核对输出目录非空实文件、文件名空格与格式、以及执行后底栏与窗体布局不缩水不遮挡。

## Driving it with harness
- **离线验证**：
  ```powershell
  $env:PYTHONPATH="src"
  .\.venv312\Scripts\python.exe -m unittest tests/test_ui_smoke.py tests/smoke_cam_tools.py -v
  .\.venv312\Scripts\python.exe scripts/check_ui_layout.py --json
  ```
- **实机（Hyper-V）**：用四层试件做网络相同/短路/开路对照验证 GBR 门禁；用旋转/翻转从属 Step 验证 DXF 1:1 与源 Step 涨缩尺寸；验证 TGZ 禁覆盖不改写旧包。

## Gotchas
- GBR 网络比对发现差异时目标目录必须零新增文件；
- 导出后临时层必须清理干净，切页或通信中断须立刻停写。
