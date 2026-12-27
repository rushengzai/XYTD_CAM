"""E105 compare_layers 合成对照，200 mil 差异图按 mm 读取。"""

from dataclasses import replace
import unittest

from tests.fakes import isolate_step_naming
from tests.origin_operation_fake import OperationsFake
from xytd_cam.modules.origin_operations import OriginOperationsService
from xytd_cam.ui.contracts import LayerMeta, OriginRequest


# cmp_equal 和 cmp_rect 的 FEATURES 去掉层名行后完全相同。
_GRID1 = "#L 2.539 2.539 2.539 2.539 s5080 P 0"
_GRID2 = "#L 7.619 2.539 7.619 2.539 s5080 P 0"
_LEFT = """#P 2.539 2.539 r0 P 0 0 N
#L -0.001 -0.001 -0.001 5.079 r0 P 0
#L -0.001 5.079 5.079 5.079 r0 P 0
#L 5.079 5.079 5.079 -0.001 r0 P 0
#L 5.079 -0.001 -0.001 -0.001 r0 P 0"""
_RIGHT = """#P 7.619 2.539 r0 P 0 0 N
#L 5.079 -0.001 5.079 5.079 r0 P 0
#L 5.079 5.079 10.159 5.079 r0 P 0
#L 10.159 5.079 10.159 -0.001 r0 P 0
#L 10.159 -0.001 5.079 -0.001 r0 P 0"""
_EQUAL = _GRID1 + "\n" + _GRID2
_MIXED = _GRID1 + "\n" + _RIGHT
_OTHER = _LEFT + "\n" + _RIGHT


class _MapFake(OperationsFake):
    data = _EQUAL
    header_name = ""
    backup_diff = False

    def com(self, command, **params):
        if command == "compare_layers" and self.backup_diff and params["layer2"].startswith("xytd_bk_"):
            self.data, self.diff = _MIXED, "1"
        reply = super().com(command, **params)
        if command == "compare_layers":
            name = params["map_layer"]
            header = f"### Layer - {self.header_name or name} features data ###\n"
            self.add(name, header + self.data if self.data is not None else "")
        return reply


class OriginCompareMapTests(unittest.TestCase):
    def setUp(self):
        isolate_step_naming(self)
        self.client = _MapFake()
        self.before = self.client.features.copy()
        self.request = OriginRequest("JobX", "orig", "construct_pads", layers=("front.art",))
        self.service = OriginOperationsService(self.client, action="construct_pads")

    def assert_no_write(self):
        self.assertEqual(self.client.features, self.before)
        self.assertNotIn("sel_delete", [cmd for cmd, _ in self.client.commands])
        self.assertFalse(any(cmd == "sel_copy_other" and params["target_layer"] == "front.art"
                             for cmd, params in self.client.commands))

    def test_equal_and_rect_grid_only_allow_verified_write(self):
        preview = self.service.preview(self.request)
        self.assertTrue(preview.ok, preview.message)
        self.assertEqual((preview.count, preview.points, preview.added_pads), (0, (), 1))
        self.assert_no_write()
        result = self.service.run(replace(self.request, token=preview.token))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.client.features["front.art"], "#P 1 2 rect150x100 P 0")
        self.assertEqual(set(self.client.features), set(self.before))

    def test_centers_locate_in_mm_and_positive_count_never_commits(self):
        for data, points, radius in (
            (_MIXED, ((7.619, 2.539),), 2.8),
            (_OTHER, ((2.539, 2.539), (7.619, 2.539)), 2.8),
            ("#P 3 4 r100 P 0", ((3, 4),), 0.5),
        ):
            with self.subTest(points=points):
                self.client.data = data
                self.client.diff = str(len(points))
                preview = self.service.preview(self.request)
                self.assertTrue(preview.ok, preview.message)
                self.assertEqual((preview.count, preview.points), (len(points), points))
                self.assert_no_write()
                request = replace(self.request, token=preview.token, confirmed=True)
                for index, (x, y) in enumerate(points):
                    self.client.commands.clear()
                    result = self.service.locate(replace(request, index=index))
                    self.assertTrue(result.ok, result.message)
                    zoom, = [params for cmd, params in self.client.commands if cmd == "zoom_area"]
                    bounds = (x - radius, y - radius, x + radius, y + radius)
                    for field, expected in zip(("x1", "y1", "x2", "y2"), bounds):
                        self.assertAlmostEqual(float(zoom[field]), expected)
                    self.assert_no_write()
                self.assertFalse(self.service.run(request).ok)
                self.assert_no_write()

    def test_invalid_maps_fail_closed_even_if_declared_count_is_zero(self):
        for case, count, data in (
            ("truncated", 1, _MIXED.rsplit("\n", 1)[0]),
            ("center only", 1, _LEFT.splitlines()[0]),
            ("wrong count", 0, _MIXED),
            ("count includes lines", 6, _MIXED),
            ("unknown", 0, _EQUAL + "\n#X 0 0"),
            ("unsupported", 1, _MIXED + "\n#T 1 2"),
            ("mixed marker types", 2, _MIXED + "\n#P 3 4 r100 P 0"),
            ("missing edge with duplicate", 1, _RIGHT.rsplit("\n", 1)[0] + "\n" + _RIGHT.splitlines()[1]),
            ("NaN", 0, _EQUAL.replace("2.539", "NaN")),
            ("bad corner", 1, _MIXED.replace("10.159", "10.158")),
            ("wrong center", 1, _MIXED.replace("7.619", "7.620")),
            ("off grid", 1, _MIXED.replace("2.539", "2.550", 4)),
            ("duplicate", 0, _GRID1 + "\n" + _GRID1),
            ("occupied center", 1, _GRID2 + "\n" + _RIGHT),
            ("not zero length", 0, _EQUAL.replace("2.539", "2.540", 1)),
            ("wrong pitch", 0, _EQUAL.replace("s5080", "s5000")),
            ("negative", 0, _EQUAL.replace(" P ", " N ")),
            ("header only", 0, ""),
        ):
            with self.subTest(case=case):
                self.client.data, self.client.diff = data, str(count)
                result = self.service.preview(self.request)
                self.assertFalse(result.ok, result.message)
                self.assert_no_write()

    def test_positive_recheck_invalidates_clean_token_before_write(self):
        preview = self.service.preview(self.request)
        self.assertTrue(preview.ok, preview.message)
        self.client.data, self.client.diff = _MIXED, "1"
        request = replace(self.request, confirmed=True, token=preview.token)
        self.assertFalse(self.service.run(request).ok)
        self.assert_no_write()

    def test_moved_cell_invalidates_locate_without_zoom(self):
        self.client.data, self.client.diff = _MIXED, "1"
        preview = self.service.preview(self.request)
        self.assertTrue(preview.ok, preview.message)
        self.client.data = _LEFT + "\n" + _GRID2
        result = self.service.locate(replace(self.request, token=preview.token, index=0))
        self.assertFalse(result.ok)
        self.assertNotIn("zoom_area", [cmd for cmd, _ in self.client.commands])
        self.assert_no_write()

    def assert_preserved(self, client, result, name, data, meta):
        self.assertFalse(result.ok)
        self.assertIn(name, result.message)
        self.assertIn("保留", result.message)
        self.assertEqual(client.features, {**self.before, name: data})
        self.assertEqual(client.layers, OperationsFake().layers + [meta])
        self.assertFalse(any(c == "sel_delete" or (c == "delete_layer" and p["layer"] == name)
                             or (c == "sel_copy_other" and p["target_layer"] == "front.art")
                             for c, p in client.commands))

    def test_unverifiable_map_header_never_authorizes_cleanup(self):
        for data in (_EQUAL, None):
            with self.subTest(empty=data is None):
                client = _MapFake()
                client.header_name, client.data = "other_map", data
                result = OriginOperationsService(client).preview(self.request)
                name, = [p["map_layer"] for cmd, p in client.commands if cmd == "compare_layers"]
                text = "### Layer - other_map features data ###\n" + data if data else ""
                self.assert_preserved(client, result, name, text, LayerMeta(name))

    def test_failure_or_replacement_never_authorizes_map_delete(self):
        class External(_MapFake):
            def com(self, command, **params):
                if command == "compare_layers":
                    self.name = params["map_layer"]
                    if case == "failed":
                        self.add(self.name, external)
                        return "9", "collision"
                if command == "delete_layer" and params["layer"].endswith("+++"):
                    if case == "content":
                        self.features[self.name] = external
                    if case == "metadata":
                        self.layers = [self.replacement if row.name == self.name else row for row in self.layers]
                result = super().com(command, **params)
                if command == "compare_layers" and case == "metadata":
                    self.replacement = LayerMeta(self.name, "board", "signal", "top")
                return result

        external = "#P 1 2 r100 P 0"
        for case in ("failed", "content", "metadata"):
            with self.subTest(case=case):
                client = External()
                result = OriginOperationsService(client).preview(self.request)
                name = client.name
                meta = client.replacement if case == "metadata" else LayerMeta(name)
                text = f"### Layer - {name} features data ###\n" + _EQUAL if case == "metadata" else external
                self.assert_preserved(client, result, name, text, meta)

    def test_other_step_must_be_confirmed_empty_twice(self):
        class Multi(_MapFake):
            checked = False

            def do_info(self, args, units="mm"):
                if "/edit/xytd_df_" in args and args.endswith("FEAT_HIST"):
                    if self.checked and case == "unknown":
                        return {}
                    if self.checked and case == "filled":
                        return {"gFEAT_HISTtotal": "1"}
                    return {"gFEAT_HISTtotal": "0"}
                return super().do_info(args, units)

            def do_info_text(self, args, units="mm"):
                if "/edit/" in args:
                    name = args.split()[3].split("/")[-1]
                    if name.startswith("xytd_df_"):
                        if self.checked and case == "conflict":
                            return f"### Layer - {name} features data ###\n#P 1 2 r100 P 0"
                        self.checked = True
                    return f"### Layer - {name} features data ###"
                return super().do_info_text(args, units)

        for case in ("empty", "unknown", "filled", "conflict"):
            with self.subTest(case=case):
                client = Multi()
                client.steps = ("orig", "edit")
                result = OriginOperationsService(client).preview(self.request)
                self.assertTrue(client.checked)
                if case == "empty":
                    self.assertTrue(result.ok, result.message)
                    self.assertEqual(client.features, self.before)
                else:
                    name, = [p["map_layer"] for cmd, p in client.commands if cmd == "compare_layers"]
                    text = f"### Layer - {name} features data ###\n" + _EQUAL
                    self.assert_preserved(client, result, name, text, LayerMeta(name))

    def test_late_derived_name_prevents_checklist_run(self):
        class Occupied(_MapFake):
            def com(self, command, **params):
                if command == "chklist_cupd":
                    self.name = self.work + "+++"
                    self.add(self.name, external)
                return super().com(command, **params)

        external = "#P 1 2 r100 P 0"
        client = Occupied()
        result = OriginOperationsService(client).preview(self.request)
        self.assertNotIn("chklist_run", [cmd for cmd, _ in client.commands])
        self.assert_preserved(client, result, client.name, external, LayerMeta(client.name))

    def test_late_unclaimed_map_after_units_restore_blocks_write(self):
        class Late(OperationsFake):
            armed = False
            name = ""

            def com(self, command, **params):
                reply = super().com(command, **params)
                if self.armed and command == "compare_layers":
                    self.name = params["map_layer"]
                if self.armed and self.name and command == "units" and params["type"] == "mm":
                    self.add(self.name, external)
                    self.armed = False
                return reply

        external = "#P 1 2 r100 P 0"
        client = Late()
        service = OriginOperationsService(client)
        preview = service.preview(self.request)
        self.assertTrue(preview.ok, preview.message)
        client.armed = True
        result = service.run(replace(self.request, token=preview.token))
        self.assert_preserved(client, result, client.name, external, LayerMeta(client.name))

    def test_zero_map_appearance_or_disappearance_after_write_restores_original(self):
        class Changed(_MapFake):
            def com(self, command, **params):
                if command == "compare_layers" and params["layer2"].startswith("xytd_bk_") != appear:
                    return OperationsFake.com(self, command, **params)
                return super().com(command, **params)

        for appear in (False, True):
            with self.subTest(appear=appear):
                client = Changed()
                service = OriginOperationsService(client)
                preview = service.preview(self.request)
                self.assertTrue(preview.ok, preview.message)
                result = service.run(replace(self.request, token=preview.token))
                self.assertFalse(result.ok)
                self.assertIn("已恢复", result.message)
                self.assertEqual(client.features, self.before)

    def test_changed_grid_extent_invalidates_zero_count_token(self):
        preview = self.service.preview(self.request)
        self.assertTrue(preview.ok, preview.message)
        self.client.data = _GRID1
        self.assertFalse(self.service.run(replace(self.request, token=preview.token)).ok)
        self.assert_no_write()

    def test_difference_first_seen_in_backup_comparison_restores_original(self):
        preview = self.service.preview(self.request)
        self.assertTrue(preview.ok, preview.message)
        self.client.backup_diff = True
        result = self.service.run(replace(self.request, token=preview.token))
        self.assertFalse(result.ok)
        self.assertIn("铜面与备份不一致", result.message)
        self.assertEqual(self.client.features, self.before)
