# 行为规格卡：跑贴片图（MakeDwgSmt）

2026-12-21 核对[单体图与贴片图服务](../src/xytd_cam/modules/makedwg.py)和[贴片图主窗口](../src/xytd_cam/ui/makedwg_smt_window.py)。当前版本见[工具清单](../README.md#工具清单)。

本工具与[跑单体图](makedwg.md)共用 `MakeDwgService`、[排版模块](../src/xytd_cam/core/makedwg_layout.py)、[预览窗口](../src/xytd_cam/ui/makedwg_preview.py)、[图层发布与回滚](../src/xytd_cam/modules/makedwg_publish.py)及[图框与 DXF 校验](../src/xytd_cam/core/makedwg_frame.py)，通过 `frame_variant="smt"` 隔离画布、排版合并规则、原生图框与分拣交付。

## 1. 固定源层与两组合并排版

1. **固定四层**：仅展示与处理 `GW-GTP`、`GW-GTO`、`GW-GBP`、`GW-GBO`（大小写不敏感）。缺失部分层时自动跳过，四层全部缺失时在界面内联横幅提示并在服务端明确拦截报错；传入非固定源层时直接拒绝。
2. **两组合并单元**：
   - 顶层单元：`GW-GTP + GW-GTO` 叠加合并到同一临时层，共享一份外形框（优先实时 `PROFILE`，长度明确为零时回退 `gko` 并改线宽为 `r10`）。
   - 底层单元：`GW-GBP + GW-GBO` 叠加合并到同一临时层，共享一份外形框；组内任一层满足底层判定（`side="bottom"` 或层名为 `GW-GBP`/`GW-GBO`）则整组镜像，镜像方向（`mirror` / `y_mirror`）与旋转顺序与跑单体图完全一致。
3. **只读预览**：打开「排版与预览」时按两组合并单元与左半图框净空区计算等比预览，未勾选裁剪时取组内所有成员层与外形的总并集估算边界，不打开编辑器也不写入任何临时层。回车刷新与[参数记忆](makedwg.md#排版与预览)沿用共同规则，贴片图单独保存行列间距和列数。

## 2. 独立画布与发布保护

1. **独立输出画布**：固定生成 `<STEP>-smt` 与可选参考框 `<STEP>-smt-frame`，与同 Step 的单体图 `<STEP>-dwg` / `<STEP>-dwg-frame` 完全隔离，互不覆盖。
2. **复用发布安全加固**：完整沿用 `DrawingPublisher` 的临时层制作、活动编辑器核对、既有图层独立备份、`FEATURES` 与 `FEAT_HIST` 逐元回读校验、异常逆序回滚及[交付后自动删层规则](makedwg.md#3-生成后导出单体图-dxfv15-新增)。只处理本任务新建的 `<STEP>-smt` 与 `<STEP>-smt-frame`，保留手动修改的参考框。

## 3. 原生 AC1015 贴片图框与导出分拣

1. **左半排版、右半说明**：`variant="smt"` 以 A0 模板左半净空区为基准，按排版独立调整宽高，右半与左下角在导出 DXF 时写入原生 AC1015 可编辑 `TEXT`（`XYTD_CN` / `simsun.ttc` 与 `encode_dxf_unicode`，落于 `XYTD_FRAME_NOTE` 层），标题栏产品号为 `<JOB>-贴片图`、零件名称为「贴片图」，完整维护表项计数与 `$HANDSEED` 并通过 `inspect_makedwg_dxf` 结构校验。
2. **导出命名与分拣**：导出 DXF 统一命名为 `<JOB>-贴片图.dxf`（料号大写）。开启自动分拣时经 `sort_exported_files(..., kind="smt")` 交付至 `<版本目录>/SMT/<JOB>-贴片图.dxf`；关闭自动分拣时交付至所选目录。两种模式均沿用独立英文中转目录与原子替换/失败恢复保护。
3. **前端交互约束**：继承 `MakeDwgWindow` 双主题与异步忙碌态保护，全程零 `QMessageBox` 业务弹窗（未选输出目录与缺层告警统一以 `StatusBanner` 与状态栏反馈）。
