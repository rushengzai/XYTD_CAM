# 行为规格卡：2 层封边 / 4 层封边（Fengbian V1.0）

- **对标旧脚本**：
  - 2 层封边：`C:\genesis\sys\C+F3-FB`（明文 24 行）
  - 4 层封边：`C:\genesis\sys\C+F4-FB`（明文 34 行）
- **日志取证**：
  - `C:\tmp\log-genflex186a1.26020.20261204.1415`、`15944.20261203.1955`、`15296.20261202.1958`（`units,type=mm` 下全部成功跑完 `sr_fill` → `merge_layers`）
  - `C:\tmp\log-genflex186a1.22672.20261205.1528`（`units,type=inch` 下因 `step_max_dist_x=2540` 超出 100 inch 上限且原脚本续行符多空格导致 `Bad syntax in Field=step_max_dist_x` 失败）
- **一期策略**：100% 严格复刻原版几何参数与图层操作顺序，同时补齐三项防纰漏保护：前置强制 `mm` 单位（结束还原原单位）、前置源/目标层存在校验（缺层不执行 `sel_delete` 防误删）、`finally` 兜底清理 `++` 临时层。

---

## 1. 层映射定义
- **2 层封边（`mode="2l"`）**：
  - 映射对（按平铺顺序）：`("t", "t++", "gtl")`、`("b", "b++", "gbl")`
  - 合并顺序（严格对齐原脚本）：`b++ -> gbl`，再 `t++ -> gtl`
  - 清理临时层：`t++`、`b++`
- **4 层封边（`mode="4l"`）**：
  - 映射对（按平铺顺序）：`("t", "t++", "gtl")`、`("2", "2++", "l2")`、`("3", "3++", "l3")`、`("b", "b++", "gbl")`
  - 合并顺序（严格对齐原脚本）：`b++ -> gbl`、`3++ -> l3`、`2++ -> l2`、`t++ -> gtl`
  - 清理临时层：`t++`、`2++`、`3++`、`b++`

---

## 2. 上下文加载与前置检查（`load_context`）
1. 通过 `client.get_active_context()` 获取当前活动 `(job, step)`（支持环境变量与 `COM display_get_conf` 兜底）。
2. 查询当前 Step 中所有必需源层与目标层的存在状态（`DO_INFO -t layer -e <JOB>/<STEP>/<layer> -d EXISTS`）：
   - 返回每一对的 `source_exists` 与 `target_exists`，供前端弹窗清晰展示每层状态；
   - 若任意必需层缺失，前端禁止点击「开始封边」，后端 `run()` 亦直接返回 `ok=False` 并列出缺失层名，**绝不执行 `sel_delete`**。

---

## 3. 点击「开始封边」后的完整执行步骤（`run`）
1. 再次校验全部必需源层与目标层存在；任一缺失立即返回失败。
2. 定位并锁定当前 Step 窗口：
   - `status, group = COM open_entity,name=<STEP>,type=step,iconic=no,job=<JOB>`
   - 若 `group.strip()` 非空，执行 `AUX set_group,group=<group>`
3. 记录并切换单位：
   - `COM get_units`（记下原始单位 `orig_units`，若为 `inch` 或 `mm` 则在 `finally` 还原）
   - `COM units,type=mm`
4. 清理可能残留的同名 `++` 临时层（`VOF` 下若存在则 `delete_layer`，随后 `VON`）。
5. 严格按原脚本顺序执行核心指令流：
   1. `COM affected_layer,affected=no,mode=all`
   2. `COM clear_layers`
   3. `COM display_layer,name=t,display=yes,number=1`
   4. `COM work_layer,name=t`
   5. `COM display_sr,display=yes`
   6. 逐层平铺（`flatten_layer`）：
      - 2 层：`t -> t++`、`b -> b++`
      - 4 层：`t -> t++`、`2 -> 2++`、`3 -> 3++`、`b -> b++`
      - 参数固定：`COM flatten_layer,source_layer=<src>,target_layer=<tmp>,selective=no`
   7. `COM display_layer,name=t,display=no,number=1`
   8. 逐层设目标层为影响层（`affected_layer,mode=single,affected=yes`）：
      - 2 层：`gtl`、`gbl`
      - 4 层：`gtl`、`l2`、`l3`、`gbl`
   9. `COM sel_delete`（清空目标层旧内容）
   10. `COM sr_fill,polarity=positive,step_margin_x=1,step_margin_y=1.5,step_max_dist_x=2540,step_max_dist_y=2540,sr_margin_x=0.3,sr_margin_y=0.3,sr_max_dist_x=0,sr_max_dist_y=0,nest_sr=yes,stop_at_steps=,consider_feat=no,consider_drill=no,consider_rout=no,dest=affected_layers,attributes=no,use_profile=use_profile`
   11. 按逆序反向合并平铺层到目标层：
       - `COM merge_layers,source_layer=<tmp>,dest_layer=<dst>,invert=yes`
       - 2 层顺序：`b++ -> gbl`、`t++ -> gtl`
       - 4 层顺序：`b++ -> gbl`、`3++ -> l3`、`2++ -> l2`、`t++ -> gtl`
   12. 逐层取消目标层影响状态（`affected_layer,name=<dst>,mode=single,affected=no`）。
   13. `COM display_layer,name=gtl,display=yes,number=1`
   14. `COM work_layer,name=gtl`
6. `finally` 安全收尾：
   - `VOF` 下逐个删除本次临时层（`t++`、`2++`、`3++`、`b++`），随后 `VON`；
   - 若失败时曾选中影响层，补 `affected_layer,affected=no,mode=all`；
   - 若 `orig_units` 为 `inch`（与 `mm` 不同），恢复 `COM units,type=inch`。
