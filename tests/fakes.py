"""共享 Genesis 读接口与有序调用记录。"""

from xytd_cam.core.genesis_client import GenesisClient


class EditorFake(GenesisClient):
    def get_active_context(self):
        return "JobX", "edit"

    def list_steps(self, job):
        return self.steps

    def list_layers(self, job):
        return tuple(self.layers)

    def open_step(self, job, step):
        self.commands.append(("open_step", {"job": job, "step": step}))


class PanelFake(GenesisClient):
    def get_active_context(self):
        self.calls.get_active_context()
        return "JobX", "pnl"

    def aux(self, command, **params):
        self.calls.aux(command, **params)
        return "0", ""

    def vof(self):
        self.calls.vof()

    def von(self):
        self.calls.von()
