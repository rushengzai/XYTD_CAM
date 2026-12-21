"""Dup hole fake."""

from __future__ import annotations

if __package__:
    from .fakes import ChecklistFake
else:
    from fakes import ChecklistFake
from xytd_cam.ui.contracts import LayerMeta


_SIGNAL = "signal"
_DRILL = "drill"


class FakeGenesis(ChecklistFake):
    """只实现删除重孔用到的协议面：矩阵、Step 列表、DFM 检查表与图层删除。"""

    def __init__(self) -> None:
        self.units = "inch"
        self.steps = ("orig", "edit", "set", "pnl")
        self.layers = [
            LayerMeta("1.txt", "board", _DRILL, "none"),
            LayerMeta("f01", "board", _DRILL, "none"),
            LayerMeta("gtl", "board", _SIGNAL, "top"),
        ]
        self.temp_layers = ()
        self.run_status = "0"
        self.run_answer = ""
        self.open_error = ""
        self.commands = []
        self.deleted = []
        self.vof_calls = 0
        self.active = ("JobX", "edit")

    # --- 读取面 ---
    def get_active_context(self, *, live=False):
        return self.active

    def list_layers(self, job, *, strict_types=False):
        return super().list_layers(job)

    def open_step(self, job, step):
        if self.open_error:
            raise RuntimeError(self.open_error)
        self.commands.append(("open_step", {"job": job, "step": step}))
        self.active = (job, step)

    # --- 写入面 ---
    def vof(self):
        self.vof_calls += 1

    def von(self):
        self.vof_calls += 1

    def reply(self, command, params):
        if command == "get_work_layer":
            return "0", "gtl"
        if command == "get_affect_layer":
            return "0", "gtl f01"
        if command == "get_disp_layers":
            return "0", "gtl"
        if command == "clear_layers":
            self._displayed = set()
            return "0", ""
        if command == "display_layer":
            displayed = getattr(self, "_displayed", {"gtl"})
            if params.get("display") == "yes":
                displayed.add(str(params["name"]))
            else:
                displayed.discard(str(params["name"]))
            self._displayed = displayed
            return "0", ""
        if command == "work_layer":
            displayed = getattr(self, "_displayed", {"gtl"})
            if str(params["name"]) not in displayed:
                return "131004", ""
            return "0", ""
        return "0", ""

    def command_names(self):
        return [name for name, _ in self.commands]
