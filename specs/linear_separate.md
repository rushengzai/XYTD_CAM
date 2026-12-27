# 行为规格卡：分离线性铜皮（`linear_separate`）

- **工具版本**见 [tokens.py](../src/xytd_cam/ui/tokens.py) 的 `linear_separate` 登记。
- **核验日期**为 2026-12-27。冻结 V3.46 在来宾与本机均误报跳过。本机隔离开发补丁能识别异常层并报错，两版均未通过密集线分离验收。生产工单应继续避用该入口。
- **对应实现**：[copper_separate.py](../src/xytd_cam/modules/copper_separate.py)、[共用 DFM 检查表](../src/xytd_cam/modules/copper_dfm.py)和[通用写入保护](mesh_to_copper.md#通用写入保护)
- **对应单测**见 [test_copper_separate.py](../tests/test_copper_separate.py) 和 [copper_linear_cases.py](../tests/copper_linear_cases.py)。

## 1. 目标与工艺口径

面向由密集走线/弧线填充构成的线性铺铜（Drawn Copper），在不破坏普通走线和焊盘的前提下：

1. 使用 Genesis E105 内置 DFM 检查表 `valor_dfm_fill_to_outline`（Drawn to Outline）识别并提取线性铺铜，生成并**保留**独立铜皮层 `<layer><suffix>`（默认后缀 `_cu`）。
2. 以 `<layer><suffix>` 为参考层，从原层仅移除被产出铜皮完全包络的 `line;arc` 图元，原层保留普通走线与焊盘。

## 2. 参数与前置约束

| 参数/约束 | 口径 |
|---|---|
| 目标层池 | 板内 `signal` / `mixed` 层（排除 `+++` 与 `xytd_` 临时层），支持多选但严格逐层隔离执行 |
| `suffix` | 去除首尾空白后为空时使用 `_cu`，最多 10 个字符。禁止空白字符、NUL、`/`、`\`、`,`、`=`、`;`、英文括号和单双引号。后缀及拼接后的输出层名均不得以 `+++` 结尾 |
| 冲突预检 | 整批预留 `<layer><suffix>`、`<layer>_<suffix>` 和 `<layer>+++`。忽略大小写检查矩阵占用与批内重名，任一冲突均在运行前停止。第二种名称只用于防止覆盖，实际输出必须与第一种名称精确匹配。 |
| 检查表参数串 | `((pp_layers=.affected)(pp_suffix=<suffix>)(pp_clean_pinholes=No)(pp_size=76.2)(pp_brk_surface=No))`（`76.2 µm` 对应 `3 mil`） |

## 3. 执行流程与安全边界

对每个目标层 `layer` 依次独立执行，严禁将多个目标层同时挂入同一个 `isolated_layer_scope`。批次以预检矩阵为基准。下文的矩阵复读使用 `list_layers(strict_metadata=True, fresh=True)`，按顺序逐行比对名称、上下文、层型和面别。该快照不含图元内容，执行期间须避免并行改图。

1. **阶段 A（生成线性铜皮层）**：
   - 进入单层 `isolated_layer_scope(layer, work_layer=layer, clear_selection=True, restore_state=True, strict_snapshot=True)`。
   - 依次执行 `clear_layers` → `chklist_single(show="no", action="valor_dfm_fill_to_outline")` → `chklist_cupd(chklist="valor_dfm_fill_to_outline", nact="1", params=..., mode="regular")` → `chklist_run(chklist="valor_dfm_fill_to_outline", nact="1", area="profile")`。
   - 在 `chklist_cupd` 后复查本层资格、三个预留名称及批次基准。核对工单、Step 和实际影响层后，紧邻 `chklist_run` 再复读矩阵。发现变化即停，不执行该层检查表。
   - 尝试运行后，通信正常时立即复读并保存运行后快照，再在单层隔离内尝试关表。只对本次快照中精确匹配的 `<layer>+++` 执行备份清理。删除前核对当前编辑页及运行后快照，删除后复读并确认仅少了该备份。无法核实归属时保留现场并报告。
   - 恢复隔离后，从运行后快照中仅扣除已确认清理的备份。与运行前相比，只允许新增精确匹配且通过板内铜层筛选的输出层。首次回读即为钻层、非板内层或其他非 `signal` / `mixed` 层时停止，不作空层清理或几何参考。复读矩阵必须与扣除备份后的快照完全一致，阶段 B 入口再次核对同一快照。关表或恢复时迟到的同名层也不能作为产出。
   - 非预期层（如默认后缀下的 `gtl__cu`）、原有层重排或属性变化、检查表异常或返回非零、关表、恢复或清理失败均停止本批。保留异常产物，不再回删本层线弧或处理下一层。已完成的写入不会自动撤销。
2. **阶段 B（核验产出层与原层回删）**：
   - 运行后快照中未生成输出且上述核对全部通过，才可记录无产出并跳过。对已生成的输出层按下列规则处理。
   - 在 `<layer><suffix>` 单层隔离作用域内执行 `sel_multi_feat(operation="select", feat_types="surface;line;arc", include_syms="")` 并读取 `get_select_count`：
     - 数量为 `0` 时，先退出隔离。`delete_layer` 影响整个工单，须以 `list_steps(fresh=True)` 取得包含当前 Step 且无重名的列表。逐 Step 读取输出层的 `FEAT_HIST`，共两轮，每轮末尾刷新并比对 Step 列表。每次 `gFEAT_HISTtotal` 均须明确为 `"0"`。删除前核对编辑页和矩阵快照，删除后复读确认仅少了本层输出。非空、未知或发生变化时停止，不重复删除。
     - 数量大于 `0` 时保留输出层。关表前完整回读并记录图元摘要，只接受面、线、弧，逐项核对 `FEAT_HIST` 的总数、线、弧、面、焊盘和文字数量。引用前和选区读取后复核其他 Step 为空、当前摘要及六项统计一致。夹带焊盘、文字或计数不明时停止并保留现场，见[回归用例](../tests/test_copper_linear_output.py)。上述检查不能判定独立走线与铺铜的工艺归属。切回原层 `layer` 的单层隔离作用域，执行 `sel_ref_feat(layers=<out_layer>, use="filter", mode="cover", pads_as="shape", f_types="line;arc", polarity="positive;negative", include_syms="", exclude_syms="")` 并读取 `get_select_count`。即使零命中也复核原层资格、参考层存在性、编辑页、工作层、影响层及完整矩阵快照。仅在选中数为正且再次确认数量未变后，在同一作用域执行 `sel_delete`。
   - 本层成功保留输出时将该层纳入下一层的批次基准。无产出或已确认删除空产出时保持原基准。

## 4. 验证范围与待实机验证项

- **V3.46 来宾验收失败。** 2026-12-27 在断网 Win10 虚拟机内用真实 GenFlex 处理合成工单。默认后缀 `_cu` 预览为 `gtl_cu`，界面提示跳过，矩阵实际新增非空的 `gtl__cu`。原层与新增层各有两条同位置正线，符号分别为 `r200`、`r200.66`。双下划线成因尚未确认。不要在生产工单使用 V3.46 的此入口。
- **开发树离线回归通过。** 覆盖参数与预留名冲突、逐层隔离、异常返回和备份归属、迟到或消失的输出、层型及顺序变化、跨 Step 非空及读数不明、零命中复核、选区变化与停批。新增保护针对异常识别和停止写入。尚未证实真实检查表能按预期名称提取正确铜皮。
- **本机隔离开发补丁实测。** 在原装 Genesis 的单 Step 合成工单上通过 Runner 请求整层处理 `gtl`、`gbl`，后缀为 `_cu`。再次出现非空 `gtl__cu`，工具返回失败并提示停止、核对归属和不要重复执行。现场保留异常层，三个原有层的图形和计数导出均与执行前一致，未见底层输出。该结果只验证本例的异常处理，未验证正式界面提示或正常提取，也未改变冻结版结论。
- **本机密集线对照未通过。** 对同一组合成图形仅处理 `gtl`，后缀均为 `_cu`。冻结版返回成功并提示跳过，隔离开发补丁报错停止。两次均未生成 `gtl_cu`，新增的 `gtl__cu` 图形导出逐字节一致，包含全部 31 条密集线、1 条独立走线和 1 个独立 PAD。相对原层，坐标与顺序不变，符号分别从 `r200`、`r125`、`r600` 变为 `r200.66`、`r124.46`、`r599.44`。两次原层图形均未减少。保护在 DFM 写层后生效，未证明自动回滚或后续回删安全。不得仅改后缀或认领异常层继续回删。
- **待实机（真实 Genesis E105）验证项**：
  1. 真实料号在 `units=mm` 下执行 `valor_dfm_fill_to_outline` 时，`pp_size=76.2` 与默认 ERF 变量（如 `represent_as_outline_or_as_surface`）产出铜皮的几何精度及与原层线性铺铜的对齐度。
  2. `clear_layers` 后 `.affected` 在真实 E105 中是否严格仅作用于当前单影响层而不受已关闭显示层干扰。
  3. 复杂线性铺铜（含负片掏空、圆弧填充与相邻普通走线）在 `sel_ref_feat(mode="cover", f_types="line;arc")` 下是否存在残留边缘线或误包络紧贴细线。
  4. 真实 E105 在空产出或失败退出后 `chklist_close(mode="hide")` 与 `+++` 备份层清理无残留弹窗或锁定。
  5. 在独立多 Step 工单上核对每个 Step 的 `gFEAT_HISTtotal` 及删除后的矩阵。当前 Step 为空但其他 Step 非空时，保留输出并停止本批。
  6. 在隔离样本上核对原生命名、已有层占用和符号变化的成因。复测密集线对照，分别确认输出仅含目标铺铜、原层独立走线和 PAD 保留、应移除的线弧无残留。
  7. 在包含保护的正式构建中复测默认后缀，核对界面报错、异常产物保留和原层线弧完整性。通过逐条命令记录核对异常后未运行下一层检查表。
