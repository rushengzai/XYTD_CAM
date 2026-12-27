"""Origin operation fake."""

from dataclasses import replace
import re
if __package__:
    from .fakes import EditorFake, FakeTransport, isolate_step_naming
else:
    from fakes import EditorFake, FakeTransport, isolate_step_naming
from xytd_cam.ui.contracts import LayerMeta


class OperationsFake(EditorFake):
    def __init__(self):
        super().__init__(FakeTransport())
        self.steps = ("orig",)
        self.layers = [LayerMeta("front.art", "board", "signal", "top"),
                       LayerMeta("inner", "board", "mixed", "inner"),
                       LayerMeta("gko+++"), LayerMeta("t+++"), LayerMeta("gko++++"), LayerMeta("t+++backup")]
        self.features = {layer.name: "#L 0 0 1 1 r100 P 0" for layer in self.layers}
        for layer in ("front.art", "inner"):
            self.features[layer] = "#L 0.95 1.975 1.05 1.975 s50 P 0\n#L 0.95 2.025 1.05 2.025 s50 P 0"
        self.work = "front.art"
        self.units = "mm"
        self.affected = ["inner"]
        self.diff = "0"
        self.fail_write = set()
        self.commands = []
        self.active = ("JobX", "orig")
        self.profiles = {"orig": "#L 1 1 2 2 r1 P 0", "edit": "#L 1 1 2 2 r1 P 0"}
        self.routes = {}

    def get_active_context(self, *, live=False):
        return self.active

    def list_steps(self, job, *, fresh=False):
        return self.steps

    def list_layers(self, job, *, strict_metadata=False, fresh=False, check_optional_metadata=False):
        return tuple(self.layers)

    def open_step(self, job, step):
        super().open_step(job, step)
        self.active = (job, step)

    def do_info(self, args, units="mm"):
        if args.endswith("-d FEAT_HIST"):
            content = self.do_info_text(args.replace("FEAT_HIST", "FEATURES"), units)
            return {"gFEAT_HISTtotal": str(len(re.findall(r"(?m)^(?:#\d+\s+)?#(?:P|L|A|T|B|S)\b", content)))}
        if args == "-t matrix -e JobX/matrix -d COL -p step_name":
            return {"gCOLstep_name": list(self.steps)}
        if args.endswith("-d ROW -p name+polarity"):
            return {"gROWname": [item.name for item in self.layers], "gROWpolarity": ["positive"] * len(self.layers)}
        if "PROF_LENGTH" in args:
            return {"gPROF_LENGTH": "55"}
        if "PROF_LIMITS" in args:
            return {"gPROF_LIMITS" + k: v for k, v in zip(("xmin", "ymin", "xmax", "ymax"), "1122")}
        raise AssertionError(args)

    def do_info_text(self, args, units="mm"):
        layer = args.split()[3].split("/")[-1]
        if layer in self.routes and args.split()[3].split("/")[-2] != self.routes[layer]:
            return f"### Layer - {layer} features data ###"
        if layer.startswith("xytd_pd_") and self.features[layer] == "":
            return f"### Layer - {layer} features data ###"
        return self.features[layer]

    def exists(self, entity_type, entity):
        return entity.split("/")[-1] in self.steps

    def add(self, name, data):
        if name not in self.features:
            self.layers.append(LayerMeta(name))
        self.features[name] = data

    def com(self, command, **params):
        self.commands.append((command, params))
        if command == "create_layer" and params["layer"].startswith("xytd_pd_"):
            self.layers.append(LayerMeta(params["layer"], params["context"], params["type"], "none"))
            self.features[params["layer"]] = ""
        if command == "profile_to_rout":
            name = params["layer"]
            if name in self.features:
                return "133001", "exists"
            self.routes[name] = self.active[1]
            self.layers.append(LayerMeta(name, "board", "rout", "none"))
            self.features[name] = self.profiles[self.active[1]]
        if command == "get_work_layer":
            return "0", self.work
        if command == "get_units":
            return "0", self.units
        if command == "units":
            self.units = params["type"]
        if command in ("chklist_run", "chklist_cupd", "zoom_area"):
            assert self.units == "mm"
        if command == "get_select_count":
            return "0", "12"
        if command == "get_affect_layer":
            return "0", " ".join(self.affected)
        if command == "work_layer":
            self.work = params["name"]
        if command == "affected_layer":
            if params["mode"] == "all":
                self.affected.clear()
            else:
                self.affected.append(params["name"])
        if command == "delete_layer":
            self.routes.pop(params["layer"], None)
            self.layers = [l for l in self.layers if l.name != params["layer"]]
            del self.features[params["layer"]]
        if command == "copy_entity":
            self.steps += (params["dest_name"],)
        if command == "matrix_move_col":
            columns = list(self.steps)
            columns.insert(params["ins_col"] - 1, columns.pop(params["col"] - 1))
            self.steps = tuple(columns)
        if command == "sel_copy_other":
            target = params["target_layer"]
            if target in self.fail_write:
                self.fail_write.remove(target)
                return "1", "failed"
            self.add(target, self.features.get(target, "") + self.features[self.work])
        if command == "chklist_run":
            assert self.work.startswith("xytd_pd_")
            assert params["chklist"] == "valor_cleanup_auto_subst"
            self.add(self.work + "+++", self.features[self.work])
            self.features[self.work] = "#P 1 2 rect150x100 P 0"
        if command == "compare_layers":
            assert self.units == "inch"
            assert params["tol"] == 0.03 and params["map_layer_res"] == 200
            if self.diff == "1":
                self.add(params["map_layer"], "#P 3 4 r100 P 0")
            return "0", self.diff
        if command == "sel_delete":
            assert self.affected == [self.work]
            self.features[self.work] = ""
        return "0", ""
