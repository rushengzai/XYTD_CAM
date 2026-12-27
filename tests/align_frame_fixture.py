"""Align frame fixture."""

import unittest
from unittest.mock import call, Mock, patch
if __package__:
    from .fakes import isolate_step_naming
else:
    from fakes import isolate_step_naming
from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.align_frame import AlignFrameService
from xytd_cam.ui.contracts import AlignFrameRequest


def limits(prefix, xmin, ymin, xmax, ymax):
    return {prefix + key: str(value) for key, value in zip(("xmin", "ymin", "xmax", "ymax"), (xmin, ymin, xmax, ymax))}


def frame_lines(bottom, top, left=5, right=7):
    return (
        f"#{right}\t#L 250 {top} 250 {bottom} r2 n 0\n"
        f"  #{left}   #L 0 {bottom} 0 {top} r50.8 P 0\n"
    )


def sr_info(*rows):
    steps, nxs, nys = zip(*rows) if rows else ((), (), ())
    return {"gSRstep": list(steps), "gSRnx": list(map(str, nxs)), "gSRny": list(map(str, nys))}


class AlignFrameFixture(unittest.TestCase):
    def setUp(self):
        isolate_step_naming(self)
        self.client = GenesisClient(Mock())
        self.units = "inch"
        self.service = AlignFrameService(self.client)
        self.request = AlignFrameRequest("board", "pnl")
        self.calls = Mock()
        self.layer_names = ["gtl", "gbl", "mk", "document"]
        self.layer_contexts = ["board", "board", "misc", "misc"]
        self.layer_types = ["document"] * len(self.layer_names)
        self.original_editor_state = ("document", ("gtl", "document"))
        self.work_layer, self.affected_layers = self.original_editor_state
        self.write_layers = []
        self.profile = limits("gPROF_LIMITS", 0, 0, 250, 710)
        self.layer_limits = limits("gLIMITS", -130, 0, 515, 414)
        self.features = frame_lines(0, 350)
        self.post_features = frame_lines(0, 350, 15, 17)
        self.moved = False
        self.selected_count = " 1 "
        self.fail_redraw_x = None
        self.redraw_failed = False
        self.fail_cleanup = False
        self.sr = {}
        self.calls.com.side_effect = self._com
        self.calls.aux.return_value = ("0", "")
        self.calls.info.side_effect = self._info
        self.calls.features.side_effect = self._features
        self.calls.list_steps.return_value = ("edit", "set", "pnl")
        patches = patch.multiple(self.client, resolve_context=Mock(return_value=("board", "pnl")),
                                 get_active_context=Mock(return_value=("board", "pnl")),
                                 com=self.calls.com, aux=self.calls.aux, do_info=self.calls.info,
                                 do_info_text=self.calls.features, list_steps=self.calls.list_steps)
        patches.start()
        self.addCleanup(patches.stop)

    def _info(self, args, *, units):
        self.assertEqual(units, "mm")
        if args.endswith(" -d ROW -p name+context+layer_type+side"):
            return {"gROWname": self.layer_names, "gROWcontext": self.layer_contexts,
                    "gROWlayer_type": self.layer_types}
        if args.endswith(" -d FEAT_HIST"):
            return {"gFEAT_HISTtext": "1" if hasattr(self, "spec_layers") else "0"}
        if args.endswith(" -d PROF_LIMITS"):
            return self.profile
        if args.endswith(" -d LIMITS"):
            return self.layer_limits
        if args.endswith(" -d SR"):
            return self.sr.get(args.split(" -d SR")[0].rsplit("/", 1)[-1], {})
        self.fail(f"意外的 INFO 查询：{args}")

    def _features(self, args, *, units):
        self.assertEqual(units, "mm")
        data = self.post_features if self.moved else self.features
        if args.endswith(" -o feat_index"):
            return data if "/mk -d FEATURES" in args else ""
        if args.endswith(" -o select"):
            self.assertEqual(self.affected_layers, ("mk",))
            rows = []
            for row in data.splitlines():
                if "#L " not in row:
                    continue
                try:
                    x1, y1, x2, y2 = map(float, row.split("#L ")[1].split()[:4])
                except ValueError:
                    continue
                if all(self.box_left <= x <= self.box_right and self.box_bottom <= y <= self.box_top
                       for x, y in ((x1, y1), (x2, y2))):
                    rows.append(row)
            return "\n".join(rows)
        return ""

    def _com(self, command, /, **params):
        if command == "filter_area_strt":
            self.box_left = None
        if command == "filter_area_xy":
            if self.box_left is None:
                self.box_left, self.box_bottom = float(params["x"]), float(params["y"])
            else:
                self.box_right, self.box_top = float(params["x"]), float(params["y"])
        if command == "get_units":
            return "0", self.units
        if command == "units":
            self.units = params["type"]
        if command == "open_entity":
            return "0", "19"
        if command == "get_work_layer":
            return "0", self.work_layer
        if command == "get_affect_layer":
            return "0", " ".join(self.affected_layers)
        if command == "work_layer":
            self.work_layer = params["name"]
        if command == "clear_layers":
            self.work_layer = ""
        if command == "affected_layer":
            if params["mode"] == "all":
                self.affected_layers = ()
            elif params["mode"] == "board":
                self.affected_layers = tuple(layer for layer, context in zip(self.layer_names, self.layer_contexts)
                                             if context == "board")
            elif params["name"] not in self.affected_layers:
                self.affected_layers += (params["name"],)
        if command in ("sel_move", "sel_delete", "add_line", "sel_change_txt", "sel_break", "sel_line2pad"):
            self.write_layers.append((command, self.work_layer, self.affected_layers))
        if command == "sel_move":
            self.moved = True
        if command == "get_select_count":
            return "0", self.selected_count
        if command == "add_line" and params["xs"] == self.fail_redraw_x:
            self.redraw_failed = True
            return "9", "redraw failed"
        if command == "filter_reset" and self.redraw_failed and self.fail_cleanup:
            return "15", "cleanup failed"
        return "0", ""

    def assert_no_editor_changes(self):
        self.calls.com.assert_not_called()
        self.calls.aux.assert_not_called()

    def assert_cleanup(self):
        work_layer, affected_layers = self.original_editor_state
        end = [
            call("sel_clear_feat"), call("filter_reset", filter_name="popup"),
            call("affected_layer", affected="no", mode="all"),
            call("clear_layers"),
            call("display_layer", name=work_layer, display="yes", number=1),
            call("work_layer", name=work_layer),
            *(call("affected_layer", affected="yes", mode="single", name=layer) for layer in affected_layers),
            call("units", type="inch"), call("get_units"),
        ]
        self.assertEqual(self.calls.com.call_args_list[-len(end):], end)
        self.assertEqual((self.work_layer, self.affected_layers), self.original_editor_state)
