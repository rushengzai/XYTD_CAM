"""原稿操作在创建回执异常、切页、跨 Step 内容变化后的停止范围。"""

import unittest
from dataclasses import replace

from tests.fakes import isolate_step_naming
from tests.origin_geometry_fake import Fake, rectangle
from tests.origin_operation_fake import OperationsFake
from xytd_cam.modules.origin_geometry import OriginGeometryService
from xytd_cam.modules.origin_operations import OriginOperationsService
from xytd_cam.modules.origin_profile_temp import profile_route
from xytd_cam.ui.contracts import OriginRequest


class OriginRecoveryTests(unittest.TestCase):
    def setUp(self):
        isolate_step_naming(self)

    def execute(self, service, request, **changes):
        preview = service.preview(request)
        self.assertTrue(preview.ok, preview.message)
        return service.run(replace(request, token=preview.token, **changes))

    def test_copy_failed_route_does_not_delete_same_name(self):
        class Collision(OperationsFake):
            def com(self, command, **p):
                if command == "profile_to_rout":
                    self.commands.append((command, p))
                    self.conflict = p["layer"]
                    self.add(self.conflict, "#P 8 9 r150 P 0")
                    return "10004", "occupied"
                return super().com(command, **p)

        c = Collision()
        result = OriginOperationsService(c, action="copy_edit").preview(
            OriginRequest("JobX", "orig", "copy_edit", target="edit"))
        self.assertFalse(result.ok)
        self.assertIn(c.conflict, result.message)
        self.assertIn("10004", result.message)
        self.assertEqual(c.features[c.conflict], "#P 8 9 r150 P 0")
        self.assertEqual([cmd for cmd, p in c.commands], ["open_step", "profile_to_rout"])

    def test_failed_route_preview_and_backup_do_not_claim_external_layer(self):
        for kind in ("pr", "bk"):
            with self.subTest(kind=kind):
                class Collision(Fake):
                    def checked_com(self, cmd, **p):
                        if cmd == "profile_to_rout" and p["layer"].startswith(f"xytd_{kind}_"):
                            self.conflict = p["layer"]
                            self.data[self.conflict] = rectangle(20, 30)
                            raise EOFError()
                        return super().checked_com(cmd, **p)

                c = Collision()
                c.profile = rectangle(12)
                s = OriginGeometryService(c, action="build_profile")
                q = OriginRequest("job", "orig", "build_profile", outline="gko")
                r = s.preview(q) if kind == "pr" else self.execute(s, q, confirmed=True)
                self.assertFalse(r.ok)
                self.assertIn(c.conflict, r.message)
                self.assertEqual(c.data[c.conflict], rectangle(20, 30))
                self.assertNotIn("sel_create_profile", c.log)

    def test_profile_route_rechecks_before_cleanup(self):
        for change in ("content", "other_step", "metadata", "page"):
            with self.subTest(change=change):
                c = OperationsFake()
                c.steps += ("pnl",)
                with self.assertRaisesRegex(RuntimeError, "清理未确认"):
                    with profile_route(c, "JobX", "orig") as (name, edges):
                        if change == "content":
                            c.features[name] = rectangle()
                        elif change == "metadata":
                            c.layers[-1] = replace(c.layers[-1], layer_type="signal")
                        elif change == "other_step":
                            native = c.do_info_text

                            def read(args, units):
                                return rectangle() if "/pnl/" in args else native(args, units)

                            c.do_info_text = read
                        else:
                            c.active = ("JobX", "pnl")
                self.assertIn(name, c.features)
                self.assertNotIn("delete_layer", [cmd for cmd, _ in c.commands])

    def test_no_matrix_move_when_copy_or_column_read_changes_page(self):
        for phase in ("copy", "columns"):
            with self.subTest(phase=phase):
                class Switched(OperationsFake):
                    def com(self, command, **p):
                        reply = super().com(command, **p)
                        if command == "copy_entity" and phase == "copy":
                            self.active = ("JobX", "pnl")
                        return reply

                    def do_info(self, args, units="mm"):
                        reply = super().do_info(args, units)
                        if " COL " in args and phase == "columns":
                            self.active = ("JobX", "pnl")
                        return reply

                c = Switched()
                c.steps += ("pnl",)
                r = self.execute(OriginOperationsService(c, action="copy_edit"),
                                 OriginRequest("JobX", "orig", "copy_edit", target="edit"))
                self.assertFalse(r.ok)
                self.assertEqual(c.active, ("JobX", "pnl"))
                self.assertEqual(c.steps, ("orig", "pnl", "edit"))
                self.assertNotIn("matrix_move_col", [cmd for cmd, _ in c.commands])

    def test_delete_stops_after_one_when_last_histogram_hides_same_count_change(self):
        class Late(OperationsFake):
            pending = False
            changed = False

            def com(self, command, **p):
                reply = super().com(command, **p)
                if command == "delete_layer":
                    self.pending = True
                return reply

            def do_info(self, args, units="mm"):
                hist = super().do_info(args, units)
                if self.pending and args.endswith("/pnl/t+++ -d FEAT_HIST"):
                    self.changed = True
                return hist

            def do_info_text(self, args, units="mm"):
                if self.changed and "/pnl/t+++ " in args:
                    return "#L 0 0 4 3 r100 P 0"
                return super().do_info_text(args, units)

        c = Late()
        c.steps += ("pnl",)
        c.features["t+++"] = "#L 0 0 3 4 r100 P 0"
        c.add("late+++", "#P 1 2 r100 P 0")
        q = OriginRequest("JobX", "orig", "delete_plus_layers", layers=("gko+++", "t+++", "late+++"))
        r = self.execute(OriginOperationsService(c, action=q.action), q, confirmed=True)
        self.assertTrue(c.changed)
        self.assertFalse(r.ok)
        self.assertEqual(r.count, 1)
        self.assertIn("pnl/t+++", r.message)
        self.assertEqual([p["layer"] for cmd, p in c.commands if cmd == "delete_layer"], ["gko+++"])
        self.assertTrue({"t+++", "late+++"}.issubset(c.features))

    def test_move_keeps_originals_when_profile_write_took_effect_without_receipt(self):
        class Lost(Fake):
            def checked_com(self, cmd, **p):
                result = super().checked_com(cmd, **p)
                if cmd == "sel_create_profile":
                    raise RuntimeError("10004")
                return result

        for initial in ("", rectangle(20)):
            with self.subTest(existing=bool(initial)):
                c = Lost()
                c.data["gko"] = rectangle().replace("r100", "r1")
                c.profile = initial
                before = c.data.copy()
                q = OriginRequest("job", "orig", "prepare_origin", outline="gko", completed=("tidy_outline",))
                r = self.execute(OriginGeometryService(c, action=q.action), q, confirmed=True)
                self.assertFalse(r.ok)
                self.assertIn("10004", r.message)
                self.assertIn("Profile 未确认恢复", r.message)
                self.assertNotIn("已复核恢复", r.message)
                self.assertEqual(c.log.count("sel_create_profile"), 1)
                self.assertEqual({k: c.data[k] for k in before}, before)
                backups = [k for k in c.data if k.startswith("xytd_bk_")]
                self.assertCountEqual([c.data[k] for k in backups], list(before.values()) + ([initial] if initial else []))
                for name in backups:
                    self.assertIn(name, r.message)

    def test_zero_without_build_does_not_report_success_after_unexpected_profile(self):
        class External(Fake):
            def checked_com(self, cmd, **p):
                answer = super().checked_com(cmd, **p)
                if cmd == "sel_move":
                    self.profile = rectangle(20)
                return answer

        c = External()
        q = OriginRequest("job", "orig", "zero_point", outline="gko")
        r = self.execute(OriginGeometryService(c, action=q.action), q)
        self.assertFalse(r.ok)
        self.assertNotIn("已复核恢复", r.message)
        self.assertIn("Profile 未确认恢复", r.message)
        self.assertNotIn("sel_create_profile", c.log)
        self.assertEqual(c.profile, rectangle(20))
        self.assertEqual(c.data["gko"], rectangle())
