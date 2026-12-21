"""Drawing fake."""

from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock
from xytd_cam.core.genesis_client import GenesisClient


def bounds(width, height):
    return {"gLIMITSxmin": "-10", "gLIMITSxmax": str(width - 10),
            "gLIMITSymin": "5", "gLIMITSymax": str(height + 5)}


class FakeGenesis(GenesisClient):
    def __init__(self):
        self.calls = []
        self.special_layers = {"gko"}
        self.contents = {"gko": ["#L 0 0 100 0 r10 P 0"], "a": ["#P 3 4 r100 P 0 0 N"]}
        self.work_layer = "a"
        self.affected = {"a", "b"}
        self.selection_writes = []
        self.symbol_writes = []
        self.profile_length = 0.0
        self.outline = bounds(100, 40)
        self.output = bounds(600, 400)
        self.cells = []
        self.cell_limits = {}
        self.moved_cells = []
        self.matrix = {
            "gROWname": ["a", "", "b", "mask", "pi-b", "c", "d", "e"],
            "gROWcontext": ["board", "", "misc"] + ["misc"] * 5,
            "gROWlayer_type": ["signal", "", "signal", "solder_mask", "signal", "signal", "signal", "signal"],
            "gROWside": ["top", "", "bottom"] + ["none"] * 5,
        }
        self.errors = {}
        self.export_names = ()
        self.export_data = {}
        self.drawing_features = "5"
        self.other_step_counts = {}
        self.list_steps_error = None
        self.input_params = {}
        self.input_dxf = None
        self.import_suffixes = ("",)
        self.get_active_context = Mock(side_effect=RuntimeError("未检测到当前打开的编辑器窗口"))

    def com(self, command, **params):
        self.calls.append((command, params))
        if command == "input_manual":
            self.input_dxf = Path(self.input_params["path"]).read_text(encoding="ascii")
            self.special_layers.update(self.input_params["layer"] + suffix for suffix in self.import_suffixes)
            for suffix in self.import_suffixes:
                self.contents[self.input_params["layer"] + suffix] = ["#L 0 0 300 0 r10 P 0"]
        reply = self.errors.get((command, params.get("layer")))
        if reply:
            return reply
        if command == "get_units":
            return "0", "mm"
        if command == "get_affect_layer":
            return "0", " ".join(self.affected)
        if command == "affected_layer":
            if params["mode"] == "all":
                self.affected.clear()
            elif params["affected"] == "yes":
                self.affected.add(params["name"])
            else:
                self.affected.discard(params["name"])
        elif command == "clear_layers":
            self.work_layer = ""
        elif command == "work_layer":
            self.work_layer = params["name"]
        elif command in ("sel_transform", "sel_surf2outline", "sel_move_other"):
            self.selection_writes.append((command, set(self.affected)))
            if (command == "sel_move_other" and params["target_layer"].endswith("new") and self.output is None
                    and len(self.affected) == 1 and self.affected <= self.cell_limits.keys()):
                cell = self.cell_limits[next(iter(self.affected))]
                dx, dy = params["dx"], params["dy"]
                self.moved_cells.append((float(cell["gLIMITSxmin"]) + dx, float(cell["gLIMITSymin"]) + dy,
                                         float(cell["gLIMITSxmax"]) + dx, float(cell["gLIMITSymax"]) + dy))
        elif command == "profile_to_rout":
            self.special_layers.add(params["layer"])
            self.contents[params["layer"]] = ["#L 0 0 100 0 r1 P 0"]
        elif command == "sel_change_sym":
            self.symbol_writes.append((params["symbol"], set(self.affected)))
        elif command == "delete_layer":
            self.special_layers.remove(params["layer"])
            self.contents.pop(params["layer"], None)
        elif command == "sel_delete":
            for name in self.affected:
                self.contents[name] = []
        elif command in ("create_layer", "sel_copy_other"):
            self.special_layers.add(params.get("layer") or params["target_layer"])
            if command == "create_layer":
                self.contents[params["layer"]] = []
        elif command == "input_manual_set":
            self.input_params = params
        elif command == "output":
            for filename in self.export_names:
                (Path(params["dir_path"]) / filename).write_bytes(self.export_data.get(filename, filename.encode("ascii")))
        if command in ("sel_copy_other", "sel_move_other"):
            for source in self.affected:
                self.contents.setdefault(params["target_layer"], []).extend(self.contents.get(source, []))
                if command == "sel_move_other":
                    self.contents[source] = []
        return "0", ""

    def do_info_text(self, args, units="mm"):
        self.calls.append(("features", (args, units)))
        _, _, _, entity, _, field = args.split()
        layer = entity.split("/")[-1]
        assert field == "FEATURES" and units == "mm" and layer in self.special_layers
        return "\n".join([f"### Layer - {layer} features data ###", *self.contents.get(layer, [])])

    def aux(self, command, **params):
        self.calls.append((f"AUX {command}", params))
        return self.errors.get((f"AUX {command}", None), ("0", ""))

    def vof(self):
        self.calls.append(("VOF", {}))

    def von(self):
        self.calls.append(("VON", {}))

    def do_info(self, args, units="mm"):
        self.calls.append(("info", (args, units)))
        _, _, _, entity, _, field = args.split()[:6]
        layer = entity.split("/")[-1]
        if field == "PROF_LENGTH":
            return {"gPROF_LENGTH": self.profile_length}
        if field == "PROF_LIMITS":
            return {k.replace("gLIMITS", "gPROF_LIMITS"): v for k, v in self.outline.items()}
        if field == "ROW":
            extra = sorted(self.special_layers)
            suffix = {"gROWname": extra, "gROWcontext": ["misc"] * len(extra),
                      "gROWlayer_type": ["signal"] * len(extra), "gROWside": ["none"] * len(extra)}
            return {key: values + suffix[key] for key, values in self.matrix.items()}
        if field == "FEAT_HIST":
            if entity.split("/")[1] == "set":
                return {"gFEAT_HISTtotal": self.other_step_counts.get(layer, "0")}
            if layer in self.contents:
                return {"gFEAT_HISTtotal": str(len(self.contents[layer]))}
            return {"gFEAT_HISTtotal": self.drawing_features}
        if field == "LIMITS":
            if layer.endswith("gko"):
                return self.outline
            if layer in ("edit-dwg", "edit-smt") or layer.endswith("new"):
                if self.output is not None:
                    return self.output
                xs, ys, rights, tops = zip(*self.moved_cells)
                return dict(gLIMITSxmin=min(xs), gLIMITSymin=min(ys), gLIMITSxmax=max(rights), gLIMITSymax=max(tops))
            cell = self.cells.pop(0) if self.cells else bounds(101, 45)
            self.cell_limits[layer] = cell
            return cell
        raise AssertionError(args)

    def list_steps(self, job):
        if self.list_steps_error is not None:
            raise self.list_steps_error
        return ("edit", "set")

    def set_layers(self, names):
        self.matrix = {"gROWname": list(names), "gROWlayer_type": ["signal"] * len(names),
                       "gROWside": ["none"] * len(names), "gROWcontext": ["board"] * len(names)}

    def params(self, command):
        return [p for c, p in self.calls if c == command]
