# 行为规格卡：分离线性铜皮（`linear_separate`）

- **工具版本**见 [tokens.py](../src/xytd_cam/ui/theme/tokens.py) 的 `linear_separate` 登记。
- **2026-12-28 核验结论**　Win10 x64 单屏合成工单的原生 DFM 产物仍不符合分离要求。开发树已补充回删保护，密集线分离工艺未通过验收。**生产工单继续停用该入口。**
- **对应实现**：[copper_separate.py](../src/xytd_cam/modules/copper/separate.py)、[层池与后缀规则](../src/xytd_cam/modules/copper/common.py)、[共用 DFM 检查表](../src/xytd_cam/modules/copper/dfm.py)、前端[copper_script_window.py](../src/xytd_cam/ui/tools/copper_script_window.py) / [copper_script_layout.py](../src/xytd_cam/ui/tools/copper_script_layout.py) 和[通用写入保护](mesh_to_copper.md#通用写入保护)
- **对应单测**见[分离流程](../tests/test_copper_separate.py)、[矩阵与跨页保护](../tests/copper_linear_cases.py)和[产物、选区及回删复核](../tests/test_copper_linear_output.py)。

## 1. 目标与工艺口径

面向由密集走线/弧线填充构成的线性铺铜（Drawn Copper），在不破坏普通走线和焊盘的前提下：

1. 使用 Genesis E105 内置 DFM 检查表 `valor_dfm_fill_to_outline`（Drawn to Outline）识别并提取线性铺铜，生成并**保留**独立铜皮层 `<layer><suffix>`（默认后缀 `_cu`）。
2. 以 `<layer><suffix>` 为参考层，从原层仅移除被产出铜皮完全包络的 `line;arc` 图元，原层保留普通走线与焊盘。

[原厂动作定义](../genesis_kb/actions.json)中的 `dfm/f_toutln` 以减小输出数据量为目标，可在新层保留未转换的网络。检查表成功、产物非空或选择命中均不能证明只提取了目标铺铜。`pp_size` 控制针孔处理，不能用作密集铺线识别阈值。

## 2. 参数与前置约束

| 参数/约束 | 口径 |
|---|---|
| 目标层池 | 板内 `signal` / `mixed` 层（排除 `+++` 与 `xytd_` 临时层），支持多选但严格逐层隔离执行 |
| `suffix` | 前端禁止空后缀直接提交（提示后缀不能为空）；后端直调时去除首尾空白后为空则回退 `_cu`，最多 10 个字符。禁止空白字符、NUL、`/`、`\`、`,`、`=`、`;`、英文括号和单双引号。后缀及拼接后的输出层名均不得以 `+++` 结尾 |
| 冲突预检 | 整批预留 `<layer><suffix>`、`<layer>_<suffix>` 和 `<layer>+++`。忽略大小写检查矩阵占用与批内重名，任一冲突均在运行前停止。第二种名称只用于防止覆盖，实际输出必须与第一种名称精确匹配。 |
| 检查表参数串 | `((pp_layers=.affected)(pp_suffix=<suffix>)(pp_clean_pinholes=No)(pp_size=76.2)(pp_brk_surface=No))`（`76.2 µm` 对应 `3 mil`） |

## 3. 执行流程与安全边界

对每个目标层 `layer` 依次独立执行，严禁将多个目标层同时挂入同一个 `isolated_layer_scope`。批次以预检矩阵为基准。矩阵复读使用 `list_layers(strict_metadata=True, fresh=True)`，按顺序逐行比对名称、上下文、层型和面别。图元另按[完整快照与摘要](../src/xytd_cam/modules/origin/common.py)核对，保留重复次数与极性顺序，连续同极性段内允许换序。查询与写入之间仍有时间间隔，执行期间不要切页或并行改图。

1. **阶段 A（生成线性铜皮层）**：
   - 确认编辑页，读取本层完整 `FEATURES`，与 `FEAT_HIST` 总数核对，保存原图快照与摘要。进入单层 `isolated_layer_scope(layer, work_layer=layer, clear_selection=True, restore_state=True, strict_snapshot=True)`。
   - 依次执行 `clear_layers` → `chklist_single(show="no", action="valor_dfm_fill_to_outline")` → `chklist_cupd(chklist="valor_dfm_fill_to_outline", nact="1", params=..., mode="regular")` → `chklist_run(chklist="valor_dfm_fill_to_outline", nact="1", area="profile")`。
   - 在 `chklist_cupd` 后复查本层资格、三个预留名称及批次基准。核对工单、Step 和实际影响层后，紧邻 `chklist_run` 再复读矩阵。发现变化即停，不执行该层检查表。
   - 尝试运行后，通信正常时立即复读并保存矩阵。若检查表返回成功却出现额外下划线的预留名（忽略大小写），报告预期层名及实际新增层的名称、上下文和层型，提示核对归属、DFM 报告、线宽和孔洞。保留产物与备份，停止本批。程序未查询原生转换分类，不能据层名断言转换结果。
   - 对运行成功且名称、板内铜层资格相符的输出，关表前读取完整图元并记录摘要，只接受面、线、弧。逐项核对 `FEAT_HIST` 的总数、线、弧、面、焊盘和文字数量。夹带 PAD、文字、计数不明或下列非空产物风险均停止，保留现场及本次备份。
     - 原层与产物均为等数线弧时，按中心线、极性及重复次数精确匹配。反向录入的弧须同时交换端点和方向，圆心不变。相同位置的重叠线结合属性核对。整层中心线与极性对应但发现符号变化时，报告改宽风险。此检查不覆盖部分复制或线面混合产物。
     - 原层含明确负片图元（含负 PAD）或面内 `H` 孔，且产物完整摘要与原层不一致时，无法证明掏空区域保留，停止分离。几何相同但表达方式不同的产物也可能被拒绝。
   - 仍在单层隔离内尝试关表。只对本次快照中精确匹配的 `<layer>+++` 执行备份清理。清理前确认该备份在其他 Step 均为空，复核原图及已取得的输出摘要、当前编辑页和运行后矩阵。删除后确认仅少了该备份。无法核实时保留并报告。后续回删阶段可能已无此备份。
   - 恢复隔离后，从运行后快照中仅扣除已确认清理的备份。与运行前相比，只允许新增精确匹配且通过板内铜层筛选的输出层。首次回读即为钻层、非板内层或其他非 `signal` / `mixed` 层时停止，不作空层清理或几何参考。复读矩阵必须与扣除备份后的快照完全一致，阶段 B 入口再次核对同一快照。关表或恢复时迟到的同名层也不能作为产出。
   - 非预期层（如默认后缀下的 `gtl__cu`）、原有层重排或属性变化、检查表异常或返回非零、关表、恢复或清理失败均停止本批。保留异常产物，不再回删本层线弧或处理下一层。已完成的写入不会自动撤销。
2. **阶段 B（核验产出层与原层回删）**：
   - 复核原层摘要及矩阵。运行后快照中未生成输出且上述核对全部通过，才可记录无产出并跳过。
   - 在 `<layer><suffix>` 单层隔离作用域内执行 `sel_multi_feat(operation="select", feat_types="surface;line;arc", include_syms="")`，读取 `get_select_count`，须与关表前产物总数一致。
     - 数量为 `0` 时，先退出隔离。`delete_layer` 影响整个工单，须以 `list_steps(fresh=True)` 取得包含当前 Step 且无重名的列表。逐 Step 读取输出层的 `FEAT_HIST`，共两轮，每轮末尾刷新并比对 Step 列表。每次 `gFEAT_HISTtotal` 均须明确为 `"0"`。删除前核对编辑页和矩阵快照，删除后复读确认仅少了本层输出。非空、未知或发生变化时停止，不重复删除。
     - 数量大于 `0` 时保留输出层。切回原层的单层隔离作用域，执行 `sel_ref_feat(layers=<out_layer>, use="filter", mode="cover", pads_as="shape", f_types="line;arc", polarity="positive;negative", include_syms="", exclude_syms="")` 并读取选中数。正数时立即用 `FEATURES -o select` 记录选区。引用前、读取选区后及回删后均复核参考层在其他 Step 为空、产物摘要及六项统计一致，并核对图层资格、编辑页、工作层、影响层和矩阵。
   - 选区读取后复查原图摘要。零命中须再确认选区仍为空，禁止删除。正数时只接受线弧，按[原图扣除选区](../src/xytd_cam/modules/copper/common.py)推算余层。原图缺少选中图元、重叠图元无法区分、选区等数换图或数量变化，均在删除前停止。
   - 仅对上述正数选区再读摘要，核对编辑页、工作层、影响层、矩阵及选中数，在同一作用域执行一次 `sel_delete`。回执成功后还须核对参考层及实际余层摘要。未删、错删或产物变化均停批，不重发、不自动回滚。
   - 本层成功保留输出时将该层纳入下一层的批次基准。无产出或已确认删除空产出时保持原基准。

## 4. 验证范围与待实机验证项

**真实 Genesis E105 合成工单**　2026-12-28 在本机分别运行五组原生检查表，默认后缀 `_cu`，均新增 `gtl__cu`（`misc/signal`），预期为 `gtl_cu`（`board/signal` 或 `board/mixed`）。原层与框层前后回读一致。独立采集的 DFM 报告中，五组 `transformed` 和 `partialy_included` 均为零。下表的 `not_transformed` 是分类计数，不能按图元数解释。本次未执行产品回删。

| 合成图形 | `not_transformed` | 新增层回读 |
|---|---:|---|
| 31 条密集水平线 | 1 | 31 条线，`r200` 变为 `r200.66` |
| 再加 2 条竖边 | 1 | 33 条线，全部出现相同符号变化 |
| 再加独立走线 | 2 | 34 条线，含 `r125` 变为 `r124.46` 的独立线 |
| 再加独立正 PAD | 3 | 34 条线及 1 个正 PAD，`r600` 变为 `r599.44` |
| 再加负 PAD | 3 | 25 条线、12 个正面、1 个正 PAD。原负 PAD 应扣掉的点 `(4, 2.7002) mm` 落入新增层正面 |

**成品 Runner 实测**　2026-12-28，以 V3.57 在独立合成试件上选择 `gtl`、`gbl` 两层，整层分离。上表五组及额外一组仅向带竖边的密线加入正 PAD 的试件都生成了 `gtl__cu`。额外组收到 33 条线和 1 个正 PAD，负片组原应掏空的点仍被覆盖。六组均在检查首层后报告实际与预期层名、层型，保留异常层供查看。没有执行参考选择、回删或继续处理下一层。保存证据后关闭未保存试件，原层、下一层、框层图元和 Profile 边界前后相同。此次验证了异常拦截，生产继续停用。详见[实测范围](../docs/context/history/s01_20261228.md#其他实机边界)。

**开发树离线回放与仿真**　用实测的层名和层型构造模拟矩阵，额外下划线名称触发停批。另模拟返回符合预期的名称与板内层型，分别验证纯线改宽、夹带正 PAD、负 PAD 掏空无法核实。最后一例在源图和产物中同时去掉独立走线及正 PAD，仍保留源图负 PAD。修复前模拟覆盖 24 条线，原层由 34 个图元减至 10 个。修复后在参考选择前停止，34 个图元和模拟产物、备份均保留。[专项测试](../tests/test_copper_linear_output.py)另覆盖选区等数换成普通线或 PAD、源图与产物替换、写后余层不符及空产物。上述拦截不能证明铺铜归属或全域孔洞等价。

**历史边界**　V3.46 在来宾与本机误报跳过，隔离开发补丁已实测异常层保留并停止下一层。仅改后缀不能解决普通走线和焊盘混入。不得直接认领异常层继续回删。

- **待实机验证项**　仅使用获准的隔离试件。
  1. 在 `units=mm` 下执行 `valor_dfm_fill_to_outline`，核对实际 ERF 模型、`represent_as_outline_or_as_surface`、`pp_size=76.2` 的单位及产物与原层铺铜的几何对齐度。
  2. `clear_layers` 后 `.affected` 在真实 E105 中是否严格仅作用于当前单影响层而不受已关闭显示层干扰。
  3. 复核负片掏空和面内孔无法确认时是否在参考选择前停止。对符合引用条件的圆弧填充与相邻普通走线，检查 `sel_ref_feat(mode="cover", f_types="line;arc")` 是否残留边缘线或误选紧贴细线。
  4. 真实 E105 在空产出或失败退出后 `chklist_close(mode="hide")` 与 `+++` 备份层清理无残留弹窗或锁定。
  5. 在独立多 Step 工单上核对每个 Step 的 `gFEAT_HISTtotal` 及删除后的矩阵。当前 Step 为空但其他 Step 非空时，保留输出并停止本批。
  6. 在隔离样本上核对原生命名、已有层占用和符号变化的成因。复测密集线对照，分别确认输出仅含目标铺铜、原层独立走线和 PAD 保留、应移除的线弧无残留。
  7. 在包含保护的正式构建中复测默认后缀，核对界面提示的预期层、实际新增层、归属与层型。检查异常产物及备份的保留时点、原图与选区摘要、实际余层和逐条命令，确认异常后未重发或运行下一层检查表。
