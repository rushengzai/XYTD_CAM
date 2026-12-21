"""Dxf export fake."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock
if __package__:
    from .fakes import PanelFake, isolate_step_naming
else:
    from fakes import PanelFake, isolate_step_naming


EMPTY_PROF_LIMITS = {"gPROF_LIMITSxmin": "0", "gPROF_LIMITSymin": "0",
                     "gPROF_LIMITSxmax": "0", "gPROF_LIMITSymax": "0"}
EMPTY_LAYER_LIMITS = {"gLIMITSxmin": "0", "gLIMITSymin": "0", "gLIMITSxmax": "0", "gLIMITSymax": "0"}


class FakeGenesis(PanelFake):
    def __init__(self):
        self.steps = ("orig", "edit", "set", "pnl")
        self.layers = {step: {"ct", "cb"} for step in self.steps}
        self.sr = {"pnl": ["set", "set"], "set": "edit", "edit": ["pnl"]}
        self.rotated_steps = {}
        self.current_step = "pnl"
        self.units = "inch"
        self.work_layers = {step: "cb" for step in self.steps}
        self.affected_layers = {step: ("ct", "cb") for step in self.steps}
        self.preselected_steps = set(self.steps)
        self.selection_writes = []
        self.checklist_runs = []
        self.checklist_replies = {}
        self.checklist_layers = ()
        self.skipped_copies = set()
        self.fail_command = ""
        self.fail_info = set()
        self.prof_limits = dict(EMPTY_PROF_LIMITS)
        self.layer_limits = {}
        self.calls = Mock()
        self.matrix = {"gROWname": ["ct", "", "cb"], "gROWcontext": ["board", "", "board"],
                       "gROWlayer_type": ["solder_mask", "", "solder_mask"], "gROWside": ["top"]}

    def do_info(self, args, units="mm"):
        self.calls.do_info(args, units=units)
        _, _, _, entity, _, field = args.split()[:6]
        if field in self.fail_info:
            raise RuntimeError(f"{field} 查询失败")
        if field == "PROF_LIMITS":
            return dict(self.prof_limits)
        if field == "LIMITS":
            return dict(self.layer_limits.get(entity.rsplit("/", 1)[-1], EMPTY_LAYER_LIMITS))
        if field == "STEPS_LIST":
            return {"gSTEPS_LIST": list(self.steps) if not isinstance(self.steps, str) else self.steps}
        if field == "ROW":
            existing = set.union(*self.layers.values())
            names = [name if name in existing else "" for name in self.matrix["gROWname"]]
            return dict(self.matrix, gROWname=names + sorted(existing.difference(names)))
        if field == "SR":
            return {"gSRstep": self.sr.get(entity.rsplit("/", 1)[-1], [])}
        if field == "ATTR":
            return {"gATTRname": ".rotated_of", "gATTRval": self.rotated_steps.get(entity.rsplit("/", 1)[-1], "")}
        if field == "EXISTS":
            _, step, layer = entity.split("/")
            return {"gEXISTS": "yes" if layer in self.layers[step] else "no"}
        raise AssertionError(args)

    def com(self, command, **params):
        self.calls.com(command, **params)
        step = self.current_step
        if command in ("sel_design2rout", "sel_cut_data", "sel_transform"):
            self.selection_writes.append((step, command, self.work_layers.get(step, ""),
                                          self.affected_layers.get(step, ()), step in self.preselected_steps))
        if command == self.fail_command:
            return "29", "test error"
        if self.current_step in self.rotated_steps and command in (
            "flatten_layer", "sel_copy_other", "chklist_run", "sel_design2rout", "sel_cut_data", "sel_transform",
        ):
            return "40025", "Changing a dependent entity is not allowed"
        answer = ""
        if command == "get_units":
            answer = self.units
        elif command == "units":
            self.units = params["type"]
        elif command == "open_entity":
            self.current_step = params["name"]
            answer = " 0 "
        elif command == "editor_page_close":
            self.current_step = None
        elif command == "get_work_layer":
            answer = self.work_layers.get(step, "")
        elif command == "get_affect_layer":
            answer = " ".join(self.affected_layers.get(step, ()))
        elif command == "work_layer":
            self.work_layers[step] = params["name"]
        elif command == "clear_layers":
            self.work_layers[step] = ""
        elif command == "affected_layer":
            if params["mode"] == "all":
                self.affected_layers[step] = ()
            else:
                self.affected_layers[step] += (params["name"],)
        elif command == "sel_clear_feat":
            self.preselected_steps.discard(step)
        elif command == "chklist_run":
            checklist = params["chklist"]
            self.checklist_runs.append((step, checklist, self.work_layers.get(step, ""),
                                        self.affected_layers.get(step, ()), self.units))
            self.layers[step].update(self.checklist_layers)
            return self.checklist_replies.get(checklist, ("0", ""))
        elif command in ("flatten_layer", "sel_copy_other"):
            target = params["target_layer"]
            if command != "sel_copy_other" or (step, target) not in self.skipped_copies:
                self.layers[step].add(target)
        elif command == "sel_cut_data":
            self.layers[step].add(f"{self.work_layers[step]}+++")
        elif command == "update_dependent_step":
            dependent = params["step"]
            self.layers[dependent] = set(self.layers[self.rotated_steps[dependent]])
        elif command == "delete_layer":
            for layers in self.layers.values():
                layers.discard(params["layer"])
        elif command == "output_layer_reset":
            self.output_layers = []
        elif command == "output_layer_set":
            self.output_layers.append(params["layer"])
        elif command == "output":
            path = Path(params["dir_path"])
            names = ["merged"] if params["output_files"] == "single" else self.output_layers
            for name in names:
                (path / (params["prefix"] + name + params["suffix"])).write_bytes(b"DXF file")
            (path / "program.log").touch()
        return "0", answer
