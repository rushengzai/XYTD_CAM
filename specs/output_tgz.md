# 行为规格卡：导出 TGZ（OutputTgz）

2026-12-29 核对[TGZ 服务](../src/xytd_cam/modules/output_tgz.py)和[窗口](../src/xytd_cam/ui/tools/output_tgz_window.py)的保存与同名交付行为。当前版本见[工具清单](../README.md#工具清单)。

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
2. 始终使用[本批独立英文目录](export_sorter.md)。开启自动分拣时交付到版本目录下的 `CAM`，关闭时交付到所选目录。两种方式均在校验通过后自动替换同名归档。
3. 「导出前保存当前工单」默认开启（`request.save_before_export=True`），在 `client.command_scope`（`VOF`/`VON`）作用域内先执行 `COM save_job,job=<JOB>,override=no`，返回非 `"0"` 时中止导出并透出原始状态码（如未检出工单 `112070`），避免在 `VON` 下脚本中断被误判为弹窗/繁忙；若退出作用域恢复 `VON` 失败，阻断正式交付且不覆盖旧件。关闭保存时跳过 `save_job`。
4. 工单归档不依赖编辑页，不读取或切换编辑器单位。未选择保存时，归档可能只反映磁盘版本。2026-12-27 在断网 Win10 的 GenFlex 上，V3.46 对新建未保存的合成工单导出成功，归档可读但只有空的 `steps/` 目录，没有当前 `edit`、板框和两条线。本机原装 Genesis 上另测一组未保存的七层试件。归档的 13 个文件与磁盘版本逐件一致，矩阵为空，也没有 `edit`。核对当前编辑是否已保存，并在归档内复查预期 Step 与图元后，才能将其用作该版数据的备份。
5. 执行核心导出指令（参数严格对齐实测日志）：
   ```text
   COM export_job,submode=full,mode=tar_gzip,overwrite=yes,path=<本批英文目录末尾带斜杠>,job=<JOB>
   ```
   - `overwrite=yes` 仅作用于本批临时目录。正式交付沿用[分拣服务](export_sorter.md)的副本校验、旧件备份、改名写回和失败回滚流程。
   - 若返回状态码非 `"0"`，返回 `OutputTgzResult(ok=False, ...)` 并附带状态码与返回信息。
6. 交付前检查本批唯一的 `<job>.tgz`（忽略大小写），核对 gzip 完整性、TAR 成员及结束块，要求至少一个非空普通文件。校验期间文件变化、截断、损坏、错名或多件均停止交付，保留正式旧件。成功时返回实际路径和字节数。未勾选保存时开关说明及成功横幅提示可能遗漏未保存的编辑。结构合规不能证明归档包含当前内存中的 Step。导出前若已执行保存，归档失败不撤销工单保存。见[损坏归档与旧件保护](../tests/test_output_tgz.py)。已保存工单的归档、异名导入及逐项还原仍待验证。
