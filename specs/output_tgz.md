# 行为规格卡：输出 TGZ（OutputTgz）

2026-12-21 核对[TGZ 服务](../src/xytd_cam/modules/output_tgz.py)和[窗口](../src/xytd_cam/ui/output_tgz_window.py)。当前版本见[工具清单](../README.md#工具清单)。

- **对标旧脚本**：`C:\genesis\AutoCAM.LT\OutPutTgz.LT.exe`
- **日志取证**（10 份跨料号历史日志 100% 一致）：
  - `C:\tmp\log-genflex186a1.29100`（`2s43456a0`）
  - `C:\tmp\log-genflex186a1.28984.20261205.1024`（`1s43463a0`）
  - `C:\tmp\log-genflex186a1.29328.20261204.2026`（`2s43456a0`）
  - `C:\tmp\log-genflex186a1.29328.20261204.1949`（`2s43456a0`）
  - 其余 6 份涵盖 `2s43446a0`、`1s43433a0`、`2s43424a0` 等料号
- **默认输出路径规范**：`D:/job/<JOB.upper()>/<JOB.upper()>_CAM/`（可通过环境变量 `XYTD_JOB_EXPORT_ROOT` 覆盖根目录，默认 `D:/job`）。

---

## 1. 上下文加载（`load_context`）
1. 通过 `client.resolve_context` 解析 `(job, step)`，支持显式传入工单和 Step。
2. 计算默认输出目录：`<EXPORT_ROOT>/<JOB.upper()>/<JOB.upper()>_CAM/`（正斜杠、末尾带 `/`）。
3. 返回 `OutputTgzContext(job=job, step=step, default_output_dir=default_dir, archive_filename=f"{job}.tgz")`。

---

## 2. 点击「导出 TGZ」后的执行步骤（`run`）
1. 校验工单、输出目录非空及归档文件名合法。
2. 始终使用[本批独立英文目录](export_sorter.md)。开启自动分拣时交付到版本目录下的 `CAM`，关闭时交付到所选目录。关闭「覆盖同名 TGZ 文件」且正式目录已有同名归档时，在保存工单和导出前停止，交付阶段仍遵守覆盖开关。
3. 若 `request.save_before_export` 为 `True`（默认 `False`，严格对齐原版），先执行 `COM save_job,job=<JOB>,override=no`（若返回非 `"0"` 视为保存失败并中止）。
4. 工单归档不依赖编辑页，不读取或切换编辑器单位。
5. 执行核心导出指令（参数严格对齐实测日志）：
   ```text
   COM export_job,submode=full,mode=tar_gzip,overwrite=<yes|no>,path=<本批英文目录末尾带斜杠>,job=<JOB>
   ```
   - `overwrite`：根据 `request.overwrite`（默认 `True`）传 `"yes"` 或 `"no"`。
   - 若返回状态码非 `"0"`，返回 `OutputTgzResult(ok=False, ...)` 并附带状态码与返回信息。
6. 2026-12-21 起，只有本批唯一的 `<job>.tgz`（忽略大小写）非空、可读并成功交付后才返回成功及实际路径和字节数。旧件、无文件、空件、错名和额外归档均不能通过。导出前若已执行保存，归档失败不撤销工单保存。[模拟测试](../tests/test_output_tgz.py)覆盖上述行为，实机归档和解包仍待验收。
