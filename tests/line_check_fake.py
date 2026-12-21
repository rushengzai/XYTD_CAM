"""Line check fake."""

from __future__ import annotations

from pathlib import Path
if __package__:
    from .fakes import ChecklistFake
else:
    from fakes import ChecklistFake
from xytd_cam.ui.contracts import LayerMeta


_SIGNAL = "signal"


class FakeGenesis(ChecklistFake):
    """只实现在线宽线距检查用到的协议面：矩阵、Step 列表、检查表与报告导出。"""

    def __init__(self, report_dir: Path) -> None:
        self.units = "inch"
        self.steps = ("orig", "edit", "set", "pnl")
        self.layers = [
            LayerMeta("GTL", "board", _SIGNAL, "top"),
            LayerMeta("GBL", "board", _SIGNAL, "bottom"),
            LayerMeta("L2", "board", _SIGNAL, "inner"),
            LayerMeta("f01", "board", "drill", "none"),
            LayerMeta("GKO", "board", "document", "none"),
            LayerMeta("drl", "board", "drill", "none"),
        ]
        self.report_dir = report_dir
        self.report_text = ""
        self.layer_features = {}
        # 结果窗口分类：内部名 → (屏幕名, 测量总数, 第一处 size 的 micron 值)
        # 取真实跑出来的口径：pnl 的 c2c 有 1998 处、l2l 与 p2p 是 0 处
        self.categories = {
            "p2p": ("Pad to pad", 0, ""),
            "p2c": ("Pad to circuit", 5, "120.00"),
            "c2c": ("Circuit to circuit", 1998, "149.89"),
            "l2l": ("Line to Line", 0, ""),
            "c2l": ("Circuit to Line", 3, "95.00"),
            "self_spacing": ("Same Net Spacing", 80, "136.43"),
            "conductor_width": ("Conductor width", 11684, "69.95"),
            "sliver": ("Slivers", 5978, "10.00"),
        }
        self.drop_width_category = False
        self.expanded_categories = None
        self.expanded_cupd_status = "0"
        self.selected_key = ""
        self.goto_index = 0
        self.selection_count = "4"
        # 模拟「空分类残留」：设为非空时，快照会返回这个分类（而不是目标分类）
        self.snapshot_override = ""
        self.run_status = "0"
        self.run_answer = ""
        self.result_show_status = "0"
        self.temp_layers = ()
        self.commands = []
        self.deleted = []

    # --- 读取面 ---
    def do_info(self, args, units="mm"):
        return {}

    def do_info_text(self, args, units="mm"):
        self.commands.append(("do_info_text", {"args": args, "units": units}))
        layer = args.split()[3].rsplit("/", 1)[-1]
        if layer not in self.layer_features:
            raise RuntimeError("实时图元查询不可用")
        return self.layer_features[layer]

    def vof(self):
        self.commands.append(("VOF", {}))

    def von(self):
        self.commands.append(("VON", {}))

    # --- 写入面 ---
    def reply(self, command, params):
        if command == "get_select_count":
            return "0", self.selection_count
        if command == "chklist_cupd" and "(pp_spacing=508)" in params["params"]:
            if self.expanded_cupd_status != "0":
                return self.expanded_cupd_status, "Floating parameter out of range"
            if self.expanded_categories is not None:
                self.categories = self.expanded_categories
        if command == "chklist_res_show":
            return self.result_show_status, ""
        if command == "chklist_res_exp":
            (self.report_dir / str(params["fname"])).write_text(self.report_text, encoding="utf-8")
            return "0", ""
        if command == "chklist_report_cat":
            lines = [".checklist valor_analysis_signal", ".action Signal Layer Checks"]
            for key, (screen, total, _) in self.categories.items():
                if self.drop_width_category and key == "conductor_width":
                    continue
                lines.append(f".category '{key}' '{screen}' {total} 0 0 0 0 0")
            Path(str(params["out_file"])).write_text("\n".join(lines), encoding="utf-8")
            return "0", ""
        if command == "chklist_res_sel_category":
            screen = str(params["category"])
            self.selected_key = next(
                (key for key, (name, _, _) in self.categories.items() if name == screen), "")
            return "0", ""
        if command == "chklist_res_goto_measure":
            self.goto_index = int(params["ind"])
            return "0", ""
        if command == "chklist_res_snapshot":
            # Genesis 会把 dir_path 当目录建出来，文件在目录里同名
            stem = Path(str(params["dir_path"]))
            key = self.snapshot_override or self.selected_key
            size = self.categories.get(key, ("", 0, ""))[2]
            stem.mkdir(parents=True, exist_ok=True)
            (stem / f"{stem.name}.txt").write_text(
                f"valor_analysis_signal 1 valor_analysis_signal {key} gtl 3.1466 199.1445 "
                f"{size} R 200",
                encoding="utf-8",
            )
            return "0", ""
        return "0", ""


_FEATURES_SAMPLE = """#
#Feature symbol names
#
$0 r2.36
$1 r3.94
$2 rect11.81x27.56
$3 i274x.rotatedrectd15.d15

#
#Layer features
#
L 0.35496004 0.64307008 0.35996004 0.64307008 0 P 0
L 0.3317 0.63886004 0.33725 0.63331004 1 P 1
A 0.35907008 0.64292008 0.31954006 0.6004 0.36660226 0.59628248 2 P 2 N
P 0.1 0.2 3 P 3
"""


SEAM_PADS = "#P 0.75 0.2 rect100x20 P 0\n#P 0.8 0.20004 r20 P 0"
