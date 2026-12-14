from __future__ import annotations

import os
import tempfile
import unittest
from collections import deque
from pathlib import Path
from unittest.mock import patch

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.fengbian import FengbianService
from xytd_cam.ui.contracts import FengbianRequest, FengbianResult

_SR_FILL_COMMAND = (
    "COM sr_fill,polarity=positive,step_margin_x=1,step_margin_y=1.5,"
    "step_max_dist_x=2540,step_max_dist_y=2540,sr_margin_x=0.3,sr_margin_y=0.3,"
    "sr_max_dist_x=0,sr_max_dist_y=0,nest_sr=yes,stop_at_steps=,consider_feat=no,"
    "consider_drill=no,consider_rout=no,dest=affected_layers,attributes=no,use_profile=use_profile"
)


class FakeTransport:
    def __init__(self):
        self.layers = {"t", "b", "2", "3", "gtl", "gbl", "l2", "l3"}
        self.commands = []
        self.units = "mm"
        self.work_layer = ""
        self.affected = []
        self.write_layers = []
        self.failures = {}
        self.replies = deque()

    def send_line(self, line):
        assert line.startswith("@%#%@"), line
        command = line[len("@%#%@"):]
        self.commands.append(command)
        name, _, payload = command.partition(",")
        if name in {"VOF ", "VON "}:
            return
        params = dict(part.split("=", 1) for part in payload.split(",")) if payload else {}
        failure = self.failures.get((name, params.get("layer")), self.failures.get(name))
        answer = ""
        if failure:
            self.replies.extend(failure)
            return
        if name == "COM info":
            assert params["args"].split() == ["-t", "matrix", "-e", "JobX/matrix", "-d", "ROW", "-p", "name+context+layer_type+side"], params
            names = " ".join(sorted(self.layers))
            Path(params["out_file"]).write_text(f"set gROWname = ({names})", encoding="ascii")
        elif name == "COM open_entity":
            answer = " 7 "
        elif name == "COM get_units":
            answer = self.units
        elif name == "COM units":
            self.units = params["type"]
        elif name == "COM get_work_layer":
            answer = self.work_layer
        elif name == "COM get_affect_layer":
            answer = " ".join(self.affected)
        elif name == "COM clear_layers":
            self.work_layer = ""
        elif name == "COM work_layer":
            self.work_layer = params["name"]
        elif name == "COM affected_layer":
            if params["mode"] == "all":
                self.affected.clear()
            else:
                self.affected.append(params["name"])
        elif name in ("COM sel_delete", "COM sr_fill", "COM merge_layers"):
            self.write_layers.append((name, tuple(self.affected)))
        elif name == "COM flatten_layer":
            self.layers.add(params["target_layer"])
        elif name == "COM delete_layer":
            self.layers.remove(params["layer"])
        self.replies.extend(("0", answer))

    def recv_line(self):
        return self.replies.popleft()

    def operations(self):
        return [cmd.rstrip() for cmd in self.commands if not cmd.startswith("COM info,")]


class FengbianTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(scratch.cleanup)
        environment = patch.dict(os.environ, {"GENESIS_DIR": scratch.name}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        self.transport = FakeTransport()
        self.client = GenesisClient(self.transport)

    def run_mode(self, mode="2l"):
        service = FengbianService(self.client, mode)
        return service.run(FengbianRequest("JobX", "pnl", mode))

    def assert_success_flow(self, mode, sources, targets, initial_temps, original_units):
        self.transport.layers.update(initial_temps)
        self.transport.units = original_units
        work_layer = self.transport.work_layer
        affected = tuple(self.transport.affected)
        result = self.run_mode(mode)
        temps = [source + "++" for source in sources]
        self.assertEqual(result, FengbianResult(True, mode, tuple(targets), f"{mode[0]} 层封边完成"))
        self.assertEqual(self.transport.operations(), [
            "COM open_entity,name=pnl,type=step,iconic=no,job=JobX", "AUX set_group,group=7",
            "COM get_units", *(["COM units,type=mm"] if original_units == "inch" else []),
            "COM get_work_layer", "COM get_affect_layer", "COM get_disp_layers",
            *(["VOF", *(f"COM delete_layer,layer={name}" for name in initial_temps), "VON"] if initial_temps else []),
            "COM affected_layer,affected=no,mode=all", "COM clear_layers",
            "COM display_layer,name=t,display=yes,number=1", "COM work_layer,name=t", "COM display_sr,display=yes",
            *(f"COM flatten_layer,source_layer={src},target_layer={tmp},selective=no"
              for src, tmp in zip(sources, temps)),
            "COM display_layer,name=t,display=no,number=1",
            "COM affected_layer,affected=no,mode=all",
            *(f"COM affected_layer,affected=yes,mode=single,name={target}" for target in targets),
            "COM sel_delete", _SR_FILL_COMMAND,
            *(f"COM merge_layers,source_layer={tmp},dest_layer={target},invert=yes"
              for tmp, target in reversed(list(zip(temps, targets)))),
            "VOF", "COM affected_layer,affected=no,mode=all", "VON", "VOF",
            *(f"COM delete_layer,layer={name}" for name in temps),
            "VON", "COM clear_layers", "COM display_layer,name=gtl,display=yes,number=1",
            "VOF", "COM affected_layer,affected=no,mode=all",
            *([f"COM display_layer,name={work_layer},display=yes,number=1", f"COM work_layer,name={work_layer}"]
              if work_layer else []),
            *(f"COM affected_layer,affected=yes,mode=single,name={name}" for name in affected),
            "VON",
            *(["COM units,type=inch"] if original_units == "inch" else []),
        ])
        self.assertEqual(self.transport.write_layers,
                         [(name, tuple(targets)) for name in ("COM sel_delete", "COM sr_fill", *(["COM merge_layers"] * len(targets)))])
        self.assertEqual((self.transport.work_layer, tuple(self.transport.affected)), (work_layer, affected))
        self.assertEqual(sum(cmd.startswith("COM info,") for cmd in self.transport.commands), 1)
        self.assertFalse(set(temps) & self.transport.layers)
        self.assertEqual(self.transport.units, original_units)

    def test_two_layers_inch_with_stale_temp(self):
        self.transport.work_layer = "l3"
        self.transport.affected = ["b", "l2"]
        self.assert_success_flow("2l", ("t", "b"), ("gtl", "gbl"), ("t++",), "inch")

    def test_four_layers_millimeters(self):
        self.assert_success_flow("4l", ("t", "2", "3", "b"), ("gtl", "l2", "l3", "gbl"), (), "mm")

    def test_missing_source_and_target_perform_no_writes(self):
        self.transport.layers.difference_update(("2", "gbl"))
        result = self.run_mode("4l")
        self.assertEqual(result, FengbianResult(False, "4l", message="当前 STEP 缺少必需图层：2, gbl"))
        self.assertEqual(len(self.transport.commands), 1)
        self.assertFalse(self.transport.operations())

    def test_fill_or_merge_failure_restores_editor_state_and_inches(self):
        for failure in ("COM sr_fill", "COM merge_layers"):
            with self.subTest(failure=failure):
                self.transport.commands.clear()
                self.transport.units = "inch"
                self.transport.work_layer = "b"
                self.transport.affected = ["t"]
                self.transport.failures = {failure: ("17", "bad command")}
                with self.assertLogs("xytd_cam.modules.fengbian", "ERROR"):
                    result = self.run_mode()
                self.assertFalse(result.ok)
                self.assertIn("17", result.message)
                self.assertEqual(self.transport.operations()[-15:], [
                    "VOF", "COM affected_layer,affected=no,mode=all", "VON",
                    "VOF", "COM delete_layer,layer=t++", "COM delete_layer,layer=b++", "VON",
                    "COM clear_layers", "VOF", "COM affected_layer,affected=no,mode=all",
                    "COM display_layer,name=b,display=yes,number=1",
                    "COM work_layer,name=b", "COM affected_layer,affected=yes,mode=single,name=t",
                    "VON", "COM units,type=inch",
                ])
                self.assertEqual(self.transport.units, "inch")

    def test_temp_delete_failure_does_not_skip_remaining_cleanup(self):
        self.transport.units = "inch"
        self.transport.failures = {("COM delete_layer", "t++"): ("9", "locked")}
        with self.assertLogs("xytd_cam.core.genesis_client", "ERROR"):
            result = self.run_mode()
        self.assertFalse(result.ok)
        self.assertIn("删除图层 t++", result.message)
        commands = self.transport.operations()
        self.assertIn("COM delete_layer,layer=b++", commands)
        self.assertEqual(commands[-4:], ["VOF", "COM affected_layer,affected=no,mode=all", "VON", "COM units,type=inch"])

    def test_open_group_failure_does_not_write_to_other_editor(self):
        self.transport.failures = {"AUX set_group": ("12", "invalid group")}
        with self.assertLogs("xytd_cam.modules.fengbian", "ERROR"):
            result = self.run_mode()
        self.assertFalse(result.ok)
        self.assertRegex(result.message, "AUX set_group.*12")
        self.assertEqual(self.transport.operations(), [
            "COM open_entity,name=pnl,type=step,iconic=no,job=JobX", "AUX set_group,group=7",
        ])

    def test_load_context_uses_active_context_and_reports_pairs(self):
        self.transport.layers.remove("l3")
        with patch.object(self.client, "get_active_context", return_value=("JobX", "pnl")) as get_active:
            context = FengbianService(self.client, "4l").load_context()
        get_active.assert_called_once_with()
        self.assertEqual((context.job, context.step, context.mode, context.title), ("JobX", "pnl", "4l", "4 层封边"))
        self.assertEqual(context.missing_layers, ("l3",))
        self.assertEqual([pair.temp_layer for pair in context.pairs], ["t++", "2++", "3++", "b++"])

    def test_run_if_ready_only_writes_when_complete(self):
        with patch.object(self.client, "get_active_context", return_value=("JobX", "pnl")):
            service = FengbianService(self.client, "4l")
            self.transport.layers.remove("l3")
            context, result = service.run_if_ready()
            self.assertEqual(context.missing_layers, ("l3",))
            self.assertIsNone(result)
            self.assertFalse(self.transport.operations())
            self.transport.layers.add("l3")
            context, result = service.run_if_ready()
            self.assertTrue(result.ok, result.message)
            self.assertEqual(self.transport.operations().count("COM sel_delete"), 1)

    def test_invalid_mode_is_rejected_before_genesis_calls(self):
        with self.assertRaises(ValueError):
            FengbianService(self.client, "3l")
        with self.assertRaises(ValueError):
            FengbianService(self.client).run(FengbianRequest("JobX", "pnl", "3l"))
        self.assertFalse(self.transport.commands)
