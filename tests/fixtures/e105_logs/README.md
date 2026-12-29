# E105 编辑页回放

01–05 根据现场故障描述及仓库已有的 `test_active_editor.py`、`test_runner_job.py` 重建。
未取得配套原生日志和通信日志，不能视为原始抓包。时间、PID 和料号均为示例值。
01 在 `disp_on` 后为 `log_open`，收到 `set_panel_start (2)` 后升为 `log_group`。
06 来自 2026-12-29 断网虚拟机 `XYTD-AUTO-W10` 真实 Genesis E105 实测抓包（`2s43791a0.tgz` 脱敏截取，仅对齐料号/路径/PID），验证只读加载与 `get_units (-1)` 复位 `set_group,group=0` 后仍准确识别 `pnl (group=2)`。

新增现场故障时核对 Genesis原生日志.log 和 Genesis通信.log，记录脱敏来源与场景。
每个编号文件截取 10–35 行 ASCII，保留 COMMAND 头、命令顺序和来源组号。
统一替换料号、路径及会话标识，时间和 PID 与回放实例匹配，禁止包含客户信息。
在 [回放测试](../../test_e105_log_replay.py) 的 CASES 注册预期并断言故障转折点。
