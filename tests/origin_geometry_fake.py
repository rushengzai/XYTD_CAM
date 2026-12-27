"""Origin geometry fake."""

from contextlib import contextmanager, nullcontext
from dataclasses import replace
from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.origin_contours import bounds, read_edges
from xytd_cam.ui.contracts import LayerMeta


def rectangle(x=1, y=2, size=4):
    return "\n".join(f"#L {a} {b} {c} {d} r100 P 0" for a, b, c, d in (
        (x, y, x+size, y), (x+size, y, x+size, y+size),
        (x+size, y+size, x, y+size), (x, y+size, x, y)))


# 左侧凸台只延伸至 Y=5。实际底边始于 (6, 2)，包围框左下角 (1, 2) 落在板外。
_STEPPED_OUTLINE = """#L 6 2 10 2 r100 P 0
#L 10 2 10 8 r100 P 0
#L 10 8 1 8 r100 P 0
#L 1 8 1 5 r100 P 0
#L 1 5 6 5 r100 P 0
#L 6 5 6 2 r100 P 0"""


# 两条近乎相切的反向 R0.3 圆弧，其余板边简化为直线。底边留 1 mm 供一键归零。
_TANGENT_OUTLINE = """#L 0 1 16.7860975 1 r100 P 0
#L 16.7860975 1 16.7860975 4.1132775 r100 P 0
#A 16.7860975 4.1132775 17.085565 4.41325 17.0860725 4.1132775 r100 P 0 Y
#A 17.085565 4.41325 17.378425 4.713225 17.0782775 4.7133075 r100 P 0 N
#L 17.378425 4.713225 17.378425 6 r100 P 0
#L 17.378425 6 0 6 r100 P 0
#L 0 6 0 1 r100 P 0"""
_TANGENT_PROFILE = (_TANGENT_OUTLINE.replace("17.085565", "17.0854225")
                    .replace("17.0860725 4.1132775", "17.08607 4.1132775")
                    .replace("17.0782775 4.7133075", "17.07828 4.71331"))


class Fake(GenesisClient):
    def __init__(self):
        super().__init__(transport=self)
        self.data = {"gko": rectangle(), "top": rectangle(5)}
        self.selected = self.profile = ""
        self.fail_move = self.fail_copy = ""
        self.log = []
        self.moves = []
        self.arcs = []
        self.routes = set()
        self.units = "mm"
        self.zoom = []
        self.targets = ()

    def send_line(self, line):
        self.log.append({"@%#%@VOF ": "VOF", "@%#%@VON ": "VON"}[line])

    def get_active_context(self, live=False):
        return "job", "orig"

    def list_steps(self, job, *, fresh=False):
        return ("orig",)

    def list_layers(self, job, *, strict_metadata=False, fresh=False):
        return [LayerMeta(k, "board", "rout" if k in self.routes else "document", "none") for k in self.data]

    def open_step(self, job, step):
        pass

    def get_units(self):
        return self.units

    def preserve_editor_state(self, notes, *, guard=None):
        return nullcontext()

    @contextmanager
    def isolated_layer_scope(self, layer, **kwargs):
        self.targets = (layer,) if isinstance(layer, str) else tuple(layer)
        self.layer = kwargs.get("work_layer") or self.targets[0]
        self.selected = ""
        try:
            yield
        finally:
            self.targets = ()

    def do_info_text(self, args, units):
        return self.selected if args.endswith("select") else self.data[args.split()[3].split("/")[-1]]

    def do_info(self, args, units):
        if args.endswith("-d ROW -p name+polarity"):
            return {"gROWname": list(self.data), "gROWpolarity": ["positive"] * len(self.data)}
        if args.endswith("PROF_LENGTH"):
            return {"gPROF_LENGTH": int(bool(self.profile))}
        if args.endswith("FEAT_HIST"):
            return {"gFEAT_HISTtotal": len(read_edges(self.do_info_text(args, units)))}
        return dict(zip(("gLIMITSxmin", "gLIMITSymin", "gLIMITSxmax", "gLIMITSymax"),
                        bounds(read_edges(self.do_info_text(args, units)))))

    def delete_layers_quietly(self, names):
        for layer in names:
            self.routes.discard(layer)
            del self.data[layer]
        return []

    def checked_com(self, cmd, **p):
        self.log.append(cmd)
        if cmd == "units":
            self.units = p["type"]
        elif cmd == "zoom_area":
            self.zoom.append((self.units, p))
        elif cmd == "create_layer":
            self.data[p["layer"]] = ""
        elif cmd == "profile_to_rout":
            self.routes.add(p["layer"])
            self.data[p["layer"]] = self.profile
        elif cmd == "sel_create_profile":
            self.profile = self.data[self.layer]
        elif cmd == "get_select_count":
            return str(sum(len(read_edges(self.data[name])) for name in self.targets))
        elif cmd == "sel_move":
            self.moves.append((self.targets, self.layer, p))
            for name in self.targets:
                if name == self.fail_move:
                    raise RuntimeError("移动出错")
                out = []
                for row in self.data[name].splitlines():
                    if not row.strip():
                        continue
                    original, = read_edges(row)
                    edge = original.shift(float(p["dx"]), float(p["dy"]))
                    points = (*edge.a, *edge.b, *(edge.center or ()))
                    fields = row.split()
                    fields[1:1 + len(points)] = map(str, points)
                    out.append(" ".join(fields))
                self.data[name] = "\n".join(out)
        elif cmd == "sel_copy_other":
            if self.fail_copy == p["target_layer"]:
                self.fail_copy = ""
                raise RuntimeError("复制出错")
            self.data[p["target_layer"]] = self.data[self.layer]
        elif cmd == "sel_delete":
            self.data[self.layer] = ""
        elif cmd == "sel_change_sym":
            assert self.layer.startswith("xytd_ol_") and self.targets == (self.layer,)
            assert p == {"symbol": "r1", "reset_angle": "no"}
            self.data[self.layer] = self.data[self.layer].replace(" r100 ", " r1 ")
        elif cmd == "sel_surf2outline":
            out = []
            for e in read_edges(self.data[self.layer]):
                out.append("#L " + " ".join(map(str, (*e.a, *e.b))) + " r100 P 0")
            self.data[self.layer] = "\n".join(out)
        elif cmd == "add_line":
            self.data[self.layer] += "\n#L {xs} {ys} {xe} {ye} r1 P 0".format(**p)
        elif cmd == "add_arc":
            assert set(p) == set("xs ys xe ye xc yc direction polarity symbol attributes".split())
            self.arcs.append(p)
            direction = {"cw": "Y", "ccw": "N"}[p["direction"]]
            self.data[self.layer] += "\n#A {xs} {ys} {xe} {ye} {xc} {yc} r1 P 0 ".format(**p) + direction


class SurfaceClient(Fake):
    """同一块面，底层保存矩形，FEATURES 可返回摘要或完整边界。"""
    def __init__(self, mode):
        super().__init__()
        self.mode = mode
        self.data["1.gbs"] = rectangle(10, 8)
        self.surfaces = {"1.gbs"}
        self.conversions = []

    def do_info_text(self, args, units):
        raw = super().do_info_text(args, units)
        name = args.split()[3].split("/")[-1]
        if name not in self.surfaces or not raw:
            return raw
        if self.mode == "summary":
            return "#S P 0"
        x, y, u, v = bounds(read_edges(raw))
        rows = f"#S P 0\n#OB {x} {y} I\n#OS {u} {y}\n#OS {u} {v}\n#OS {x} {v}"
        return rows if self.mode == "truncated" else rows + "\n#OE"

    def do_info(self, args, units):
        if args.endswith("1.gbs -d FEAT_HIST"):
            return {"gFEAT_HISTtotal": 1}
        return super().do_info(args, units)

    def checked_com(self, cmd, **params):
        if cmd == "sel_surf2outline":
            self.conversions.append((self.layer, self.targets))
            self.surfaces.remove(self.layer)
        if cmd == "sel_copy_other" and self.layer in self.surfaces:
            self.surfaces.add(params["target_layer"])
        if cmd == "get_select_count" and "1.gbs" in self.targets:
            return str(int(super().checked_com(cmd, **params)) - 3)
        return super().checked_com(cmd, **params)
