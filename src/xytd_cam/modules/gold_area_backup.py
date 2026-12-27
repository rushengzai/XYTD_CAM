"""仅处理 E105 填铜时同步新增的空信号备份，绝不登记到通用清理清单。"""

import re

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.core.genesis_transport import GenesisCommunicationError
from xytd_cam.ui.contracts import LayerMeta


class CutBackupGuard:
    def __init__(self, client: GenesisClient, job: str, step: str, sources):
        self.client = client
        self.job = job
        self.step = step
        self.sources = sources
        self.tracked = ""
        self.stopped = False

    def guard(self):
        if self.stopped or self.client.communication_failed:
            raise RuntimeError("通信或页面核验中断，停止清理。")
        try:
            if self.client.get_active_context(live=True) != (self.job, self.step):
                raise RuntimeError("活动工单或 Step 已变化。")
        except (RuntimeError, ValueError, OSError, EOFError) as exc:
            self.stopped = True
            reason = str(exc).strip() or type(exc).__name__
            raise RuntimeError(f"{self.tracked} 无法确认填铜编辑页：{reason}") from exc

    def require_target(self, target):
        self.guard()
        try:
            if self.client.get_editor_layer_state(strict=True) != (target, (target,)):
                raise RuntimeError(f"工作层或影响层未锁定到 {target}，禁止填铜。")
        except (RuntimeError, ValueError, OSError, EOFError):
            self.stopped = True
            raise

    def read_matrix(self):
        try:
            rows = self.client.list_layers(self.job, strict_metadata=True, fresh=True)
        except (OSError, EOFError, GenesisCommunicationError):
            self.stopped = True
            raise
        for source in self.sources:
            if source not in rows:
                raise RuntimeError(f"线路层或阻焊层 {source.name} 已缺失或属性变化，停止计算。")
        return rows

    def _matrix(self, expected):
        if self.read_matrix() != expected:
            raise ValueError("矩阵行、顺序或属性已变化")

    def _verify_empty(self, name, snapshot):
        steps = self.client.list_steps(self.job, fresh=True)
        if self.step not in steps or len({s.casefold() for s in steps}) != len(steps):
            raise ValueError("无法确认完整、唯一的 Step 列表")
        if not all(re.fullmatch(r"[A-Za-z0-9_.+-]+", s) and s not in (".", "..") for s in (self.job, *steps)):
            raise ValueError("工单或 Step 名称无法安全查询")
        for _ in range(2):
            for step in steps:
                path = f"-t layer -e {self.job}/{step}/{name} -d "
                hist = self.client.do_info(path + "FEAT_HIST", units="mm")
                if any(hist.get("gFEAT_HIST" + k) != "0" for k in ("line", "pad", "surf", "arc", "text", "total")):
                    raise ValueError(f"{step} 有图元或统计不完整")
                data = self.client.do_info_text(path + "FEATURES", units="mm")
                if data.strip() != f"### Layer - {name} features data ###":
                    raise ValueError(f"{step} 的图元报告无法确认为空")
            if self.client.list_steps(self.job, fresh=True) != steps:
                raise ValueError("Step 列表已变化")
            self.guard()
            self._matrix(snapshot)
        return steps

    def _check_polarity(self, name, snapshot):
        rows = self.client.do_info(f"-t matrix -e {self.job}/matrix -d ROW -p name+polarity", units="mm")
        names, signs = rows.get("gROWname"), rows.get("gROWpolarity")
        if (not isinstance(names, list) or not isinstance(signs, list) or len(names) != len(signs)
                or [s for s in names if s] != [row.name for row in snapshot]
                or signs[names.index(name)] != "positive"):
            raise ValueError("未确认正片备份属性")

    def cleanup(self, candidate: LayerMeta, before, after, notes):
        name = candidate.name
        attempted = False
        try:
            self.guard()
            if (self.tracked != name or candidate != LayerMeta(name, "misc", "signal", "none")
                    or candidate not in after or tuple(row for row in after if row != candidate) != before
                    or any(row.name.casefold() == name.casefold() for row in before)):
                raise ValueError("填铜前后无法确认仅新增本层")
            self._matrix(after)
            self._check_polarity(name, after)
            steps = self._verify_empty(name, after)
            with self.client.command_scope(notes):
                self._check_polarity(name, after)
                if self.client.list_steps(self.job, fresh=True) != steps:
                    raise ValueError("删除前 Step 列表已变化")
                self.guard()
                self._matrix(after)
                attempted = True
                self.client.checked_com("delete_layer", layer=name)
                self._matrix(before)
            notes.append(f"已清理本次全工单确认为空的填铜备份：{name}")
        except (OSError, RuntimeError, ValueError, EOFError) as exc:
            reason = str(exc).strip() or type(exc).__name__
            state = "删除未确认，不重试" if attempted else "已保留"
            notes.append(f"填铜备份 {name} {state}，请核对：{reason}")
            if self.stopped or self.client.communication_failed or isinstance(exc, (GenesisCommunicationError, EOFError, OSError)):
                self.stopped = True
                raise RuntimeError(notes[-1]) from exc
