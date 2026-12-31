"""阻抗线只读预选与局部写回保护，使用铜皮工具的编辑器/多影响层仿真。"""

import re
import unittest
from pathlib import Path

from tests.copper_fakes import CopperGenesisFake
from xytd_cam.modules.impedance.model import Line
from xytd_cam.modules.impedance.writeback import read_snapshot, round_line, writeback
from xytd_cam.modules.origin.common import LayerSnapshot, layer_snapshot


def _line(y, selected=True):
    return dict(type="line", symbol="r127", selected=selected, xy=(1., y, 21., y))


def _inch_row(row):
    """E105 普通线按英寸七位坐标、mil 三位光圈输出，保留图元顺序和尾字段。"""
    fields = row.split()
    if fields[0] != "#L" or not fields[5].startswith("r"):
        return row
    fields[1:5] = [f"{float(x)/25.4:.7f}" for x in fields[1:5]]
    fields[5] = f"r{float(fields[5][1:])/25.4:.3f}"
    return " ".join(fields)


def _gerber_lines(path):
    """按导入文件解析光圈、落笔和 E105 网格坐标，不从调整计划回填 D 码。"""
    records = Path(path).read_text(encoding="ascii").splitlines()
    if "%FSLAX46Y46*%" not in records or "%MOMM*%" not in records or records[-1] != "M02*":
        raise AssertionError("缺少公制 4.6 坐标或文件结束标记")
    symbols = {}
    code = point = None
    for row in records:
        if aperture := re.fullmatch(r"%ADD(\d+)C,(\d+(?:\.\d+)?)\*%", row):
            number = int(aperture[1])
            if number in symbols or not 10 <= number <= 9999:
                raise AssertionError(f"重复或越界的 D 码 {number}")
            symbols[number] = f"r{float(aperture[2]) * 1000:g}"
        elif tool := re.fullmatch(r"D(\d+)\*", row):
            code = int(tool[1])
        elif move := re.fullmatch(r"X(-?\d+)Y(-?\d+)D0([12])\*", row):
            end = tuple(round(int(value) * 2 / 5) / 400_000 for value in move.groups()[:2])
            if move[3] == "1":
                if point is None or code not in symbols:
                    raise AssertionError("未指定起点或光圈")
                yield dict(type="line", xy=point + end, symbol=symbols[code], dcode=code, selected=False)
            point = end
        elif row not in ("%FSLAX46Y46*%", "%MOMM*%", "%LPD*%", "G01*", "M02*"):
            raise AssertionError(f"未识别的临时 Gerber 记录 {row}")


class ImpedanceFake(CopperGenesisFake):
    def __init__(self):
        super().__init__(work_layer="steel", affected=("steel", "gtl"), features={
            "steel": [_line(1.), _line(1.33)], "gtl": [_line(5.)],
        })
        self.negative = False
        self.manual = None

    def do_info(self, args, units="mm"):
        info = super().do_info(args, units)
        if args.endswith("-p name+polarity"):
            info["gROWpolarity"] = ["negative" if self.negative and n == "steel" else "positive"
                                    for n in info["gROWname"]]
        return info

    def do_info_text(self, args, units="mm"):
        if units not in ("mm", "inch"):
            raise AssertionError(f"未知图元单位 {units}")
        layer = args.split(" -e ")[1].split(" -d ")[0].split("/")[-1]
        rows = [f"### Layer - {layer} features data ###"]
        for f in self.features[layer]:
            if args.endswith("-o select") and not f.get("selected"):
                continue
            if "raw" in f:
                row = f["raw"]
            else:
                row = "#L " + " ".join(map(str, f["xy"])) + f" {f['symbol']} P {f.get('dcode', 0)}"
            if units == "inch":
                row = f["inch"] if "inch" in f else _inch_row(row)
            rows.append(row)
        return "\n".join(rows)

    def com(self, command, **params):
        if command not in ("create_layer", "cur_atr_reset", "add_line", "zoom_area",
                           "input_manual_reset", "input_manual_set", "input_manual"):
            return super().com(command, **params)
        self.commands.append((command, params))
        if command in self.fail_on:
            result = self.fail_on[command](params)
            if result:
                return result
        if command == "input_manual_reset":
            self.manual = None
        elif command == "input_manual_set":
            if (params["job"], params["step"], params["format"]) != ("JobX", "edit", "Gerber274x"):
                raise AssertionError("临时导入目标或格式不符")
            self.manual = params
        elif command == "input_manual":
            if not self.manual or params["script_path"] != "":
                raise AssertionError("未配置临时导入或使用了外部脚本")
            layer = self.manual["layer"]
            if layer in self.features:
                raise AssertionError("禁止覆盖现有层")
            self._ensure_layer(layer, context="misc", layer_type="signal")
            self.features[layer].extend(_gerber_lines(self.manual["path"]))
        elif command == "create_layer":
            self._ensure_layer(params["layer"], context=params["context"], layer_type=params["type"])
        elif command == "add_line":
            if self._active_targets() != [self.work_layer] or self.units != "mm":
                raise AssertionError("未隔离图层或单位有误")
            xy = tuple(float(params[k]) for k in ("xs", "ys", "xe", "ye"))
            self.features[self.work_layer].append(dict(type="line", symbol=params["symbol"], xy=xy, selected=False))
        return "0", ""


class TestWriteback(unittest.TestCase):
    def setUp(self):
        self.client = ImpedanceFake()
        self.args = (self.client, "JobX", "edit", "steel")
        self.added = tuple(Line((1., y), (21., y), .06) for y in (1.085, 1.245))
        self.errors = []

    def publish(self, *, removed=None, added=None):
        client = self.client
        original = read_snapshot(*self.args)
        selected = read_snapshot(*self.args, selected=True)
        if removed is None:
            removed = LayerSnapshot(2, selected.geometry[:2])
        with client.command_scope(self.errors), client.metric_units(self.errors):
            with client.preserve_editor_state(self.errors, strict_snapshot=True):
                writeback(*self.args, original, selected, removed, self.added if added is None else added, self.errors)

    def tearDown(self):
        self.assertFalse(self.client.multi_layer_sel_ops)
        self.assertFalse(self.client.zero_selection_destructive_ops)
        self.assertEqual(self.client.features["gtl"], [_line(5.)])

    def test_read_selection_does_not_touch_editor(self):
        self.assertEqual(read_snapshot(*self.args, selected=True).count, 2)
        for feat in self.client.features["steel"]:
            feat["selected"] = False
        self.assertEqual(read_snapshot(*self.args, selected=True).count, 0)
        self.assertFalse(self.client.commands)

    def test_dual_unit_read_keeps_normal_selection_and_ignores_other_lines(self):
        self.client.features["steel"].insert(1, _line(1.15, False))
        selected = read_snapshot(*self.args, selected=True)
        self.assertEqual(tuple(map(round_line, selected.geometry)),
                         (Line((1., 1.), (21., 1.), .127), Line((1., 1.33), (21., 1.33), .127)))
        self.assertFalse(self.client.commands)

    def test_metric_rounding_near_integer_is_recovered_from_inch_report(self):
        self.client.features["steel"] = [dict(
            type="line", selected=True, raw="#L 1.82778 15 3.68351 15 r127 P 0",
            inch="#L 0.0719598 0.59055 0.1450201 0.59055 r5 P 0",
        )]
        for selected in (False, True):
            with self.subTest(selected=selected):
                item, = read_snapshot(*self.args, selected=selected).geometry
                self.assertEqual(round_line(item), Line((1.82778, 14.99997), (3.68351, 14.99997), .127))

    def test_recovered_precision_used_for_backup_selection_and_delivery(self):
        self.client.features["steel"] = [_line(14.99997), _line(15.33)]
        original_text = self.client.do_info_text

        def truncated(args, units="mm"):
            text = original_text(args, units)
            return text.replace(" 14.99997 ", " 15 ") if units == "mm" else text

        self.client.do_info_text = truncated
        added = tuple(Line((1., y), (21., y), .06) for y in (14.99997, 15.33))
        self.publish(added=added)
        self.assertEqual(tuple(map(round_line, read_snapshot(*self.args).geometry)), added)
        self.assertCountEqual(self.client.features, ["steel", "gtl"])
        self.assertFalse(self.errors)

    def test_out_of_range_dual_unit_disagreement_stops_before_staging(self):
        feature = self.client.features["steel"][0]
        for inch in ("#L 0.0393701 0.0400000 0.8267717 0.0393701 r5 P 0",
                     "#L 0.0393701 0.0393701 0.8267717 0.0393701 r6 P 0"):
            with self.subTest(inch=inch):
                feature["inch"] = inch
                with self.assertRaises(RuntimeError):
                    self.publish()
                self.assertNotIn("create_layer", [cmd for cmd, _ in self.client.commands])

    def test_inch_only_staging_endpoint_drift_stops_before_delete(self):
        original_text = self.client.do_info_text

        def shifted(args, units="mm"):
            text = original_text(args, units)
            if units == "inch" and "/xytd_ipnew_" in args:
                text = text.replace("#L 0.0393701 ", "#L 0.0393711 ", 1)
            return text

        self.client.do_info_text = shifted
        original = read_snapshot(*self.args)
        with self.assertRaises(RuntimeError):
            self.publish()
        self.assertNotIn("sel_delete", [cmd for cmd, _ in self.client.commands])
        self.assertEqual(read_snapshot(*self.args), original)

    def test_imported_dcode_survives_dual_unit_read(self):
        self.client.features["steel"][0]["dcode"] = 12
        self.client.features["steel"][1]["dcode"] = 13
        selected = read_snapshot(*self.args, selected=True)
        self.assertEqual([round_line(item).dcode for item in selected.geometry], [12, 13])
        self.assertFalse(self.client.commands)

    def test_inch_dcode_disagreement_stops_before_staging(self):
        self.client.features["steel"][0].update(
            dcode=12, inch="#L 0.0393701 0.0393701 0.8267717 0.0393701 r5 P 13",
        )
        with self.assertRaisesRegex(RuntimeError, "公英制.*D 码"):
            read_snapshot(*self.args)
        self.assertFalse(self.client.commands)

    def test_plan_dropping_original_dcode_stops_before_staging(self):
        self.client.features["steel"][0]["dcode"] = 12
        with self.assertRaisesRegex(RuntimeError, "计划的 D 码不一致"):
            self.publish()
        self.assertFalse({"input_manual", "create_layer", "sel_delete"} & {cmd for cmd, _ in self.client.commands})

    def test_lost_dcode_in_staging_stops_before_backup_and_delete(self):
        for feature in self.client.features["steel"]:
            feature["dcode"] = 12
        original = read_snapshot(*self.args)
        original_text = self.client.do_info_text

        def lost_code(args, units="mm"):
            text = original_text(args, units)
            return text.replace(" P 12", " P 0", 1) if "/xytd_ipnew_" in args else text

        self.client.do_info_text = lost_code
        coded = tuple(Line(line.start, line.end, line.width, dcode=12) for line in self.added)
        with self.assertRaisesRegex(RuntimeError, "临时层.*D 码.*与计划不一致"):
            self.publish(added=coded)
        self.assertFalse({"copy_layer", "sel_delete"} & {cmd for cmd, _ in self.client.commands})
        self.assertEqual(read_snapshot(*self.args), original)

    def test_invalid_dcode_attributes_negative_and_square_are_not_redrawable(self):
        for tail in ("r60 P -1", "r60 P 5", "r60 P 10000", "r60 P 12.5", "r60 P 0;.foo=1", "r60 P 12;.foo=1",
                     "r60 N 0", "r60 N 12", "s60 P 0", "s60 P 12"):
            feature, = layer_snapshot("#L 1 0 1 1 " + tail, "steel").geometry
            self.assertIsNone(round_line(feature))

    def test_replace_current_misc_only_and_restore_units(self):
        self.publish()
        self.assertFalse(self.errors)
        self.assertEqual(tuple(map(round_line, read_snapshot(*self.args).geometry)), self.added)
        self.assertCountEqual(self.client.features, ["steel", "gtl"])
        self.assertEqual(self.client.affected_layers, ["steel", "gtl"])
        self.assertEqual(self.client.work_layer, "steel")
        self.assertEqual(self.client.units, "inch")
        self.assertNotIn("sel_ref_feat", [cmd for cmd, _ in self.client.commands])

    def test_e105_clears_preselection_on_scratch_layer_switch(self):
        def clear_original(_):
            for feature in self.client.features["steel"]:
                feature["selected"] = False

        self.client.fail_on["add_line"] = clear_original
        self.client.features["steel"].append(_line(8., False))
        self.publish()
        self.assertEqual(tuple(map(round_line, read_snapshot(*self.args).geometry)),
                         (Line((1., 8.), (21., 8.), .127), *self.added))
        commands = [cmd for cmd, _ in self.client.commands]
        self.assertLess(commands.index("sel_ref_feat"), commands.index("sel_delete"))

    def test_empty_reselection_stops_before_deletion(self):
        def clear_original(_):
            for feature in self.client.features["steel"]:
                feature["selected"] = False

        self.client.fail_on["add_line"] = clear_original
        self.client.fail_on["sel_ref_feat"] = lambda _: ("0", "")
        with self.assertRaisesRegex(RuntimeError, "选区已变化"):
            self.publish()
        self.assertNotIn("sel_delete", [cmd for cmd, _ in self.client.commands])

    def test_partial_keeps_selected_pad_unpaired_line_and_other_objects(self):
        extra = [_line(12.), _line(14., False), dict(type="pad", raw="#P 5 5 r500 P 0 0 N;.label=x", selected=True)]
        self.client.features["steel"].extend(extra)
        original = read_snapshot(*self.args).geometry
        self.publish()
        self.assertFalse(self.errors)
        final = read_snapshot(*self.args).geometry
        self.assertEqual(final[:3], original[2:])
        self.assertEqual(tuple(map(round_line, final[3:])), self.added)
        self.assertIn("sel_ref_feat", [cmd for cmd, _ in self.client.commands])
        self.assertFalse(self.client.popup_filter)

    def test_reference_overselection_stops_before_delete(self):
        self.client.features["steel"].append(_line(11., False))
        self.client.features["steel"].append(_line(12.))
        def overselect(_):
            self.client.features["steel"][2]["selected"] = True

        self.client.fail_on["sel_ref_feat"] = overselect
        with self.assertRaisesRegex(RuntimeError, "选区已变化"):
            self.publish()
        self.assertNotIn("sel_delete", [cmd for cmd, _ in self.client.commands])
        self.assertCountEqual(self.client.features, ["steel", "gtl"])

    def test_equal_count_selection_change_during_backup_stops(self):
        features = self.client.features["steel"]
        features.append(_line(11., False))
        def replace(_):
            features[0]["selected"], features[2]["selected"] = False, True

        self.client.fail_on["copy_layer"] = replace
        with self.assertRaisesRegex(RuntimeError, "选区已变化"):
            self.publish()
        self.assertNotIn("sel_delete", [cmd for cmd, _ in self.client.commands])

    def test_wrong_geometry_in_staging_stops_before_backup(self):
        def wrong(params):
            params["xe"] += .001

        self.client.fail_on["add_line"] = wrong
        with self.assertRaisesRegex(RuntimeError, "实际坐标"):
            self.publish()
        self.assertNotIn("copy_layer", [cmd for cmd, _ in self.client.commands])
        self.assertCountEqual(self.client.features, ["steel", "gtl"])

    def test_negative_layer_and_empty_plan_blocked(self):
        self.client.negative = True
        with self.assertRaisesRegex(RuntimeError, "正片"):
            self.publish()
        self.client.negative = False
        with self.assertRaisesRegex(RuntimeError, "没有可写入"):
            self.publish(removed=LayerSnapshot(0, ()))
        self.assertNotIn("create_layer", [cmd for cmd, _ in self.client.commands])

    def test_delivery_failure_retains_valid_backup_and_reports_name(self):
        original = read_snapshot(*self.args)
        self.client.fail_on["sel_copy_other"] = lambda _: ("1", "复制失败")
        with self.assertRaisesRegex(RuntimeError, "xytd_ipbak_") as failed:
            self.publish()
        backup, = [name for name in self.client.features if name.startswith("xytd_ipbak_")]
        self.assertIn(backup, str(failed.exception))
        self.assertEqual(read_snapshot(*self.args[:3], backup), original)
        self.assertEqual([cmd for cmd, _ in self.client.commands].count("sel_copy_other"), 1)

    def test_noop_delivery_is_not_success(self):
        self.client.fail_on["sel_copy_other"] = lambda _: ("0", "")
        with self.assertRaisesRegex(RuntimeError, "工作层写回复核失败.*xytd_ipbak_"):
            self.publish()
        self.assertTrue(any(name.startswith("xytd_ipbak_") for name in self.client.features))

    def test_corrupted_backup_before_reselection_blocks_deletion(self):
        self.client.features["steel"].append(_line(7.))
        original = read_snapshot(*self.args)

        def change_backup(_):
            backup, = [name for name in self.client.features if name.startswith("xytd_ipbak_")]
            self.client.features[backup].append(_line(19.))

        self.client.fail_on["sel_ref_feat"] = change_backup
        with self.assertRaisesRegex(RuntimeError, "备份层 xytd_ipbak_"):
            self.publish()
        self.assertEqual(read_snapshot(*self.args), original)
        self.assertNotIn("sel_delete", [cmd for cmd, _ in self.client.commands])
        self.assertTrue(any(name.startswith("xytd_ipbak_") for name in self.client.features))

    def test_temporary_layer_used_by_another_step_must_be_kept(self):
        def occupy(_):
            output, = [name for name in self.client.features if name.startswith("xytd_ipnew_")]
            self.client.other_step_counts["pnl", output] = "1"

        self.client.fail_on["sel_copy_other"] = occupy
        with self.assertRaisesRegex(RuntimeError, "Step pnl"):
            self.publish()
        self.assertFalse(any(cmd == "delete_layer" for cmd, _ in self.client.commands))
        self.assertEqual(tuple(map(round_line, read_snapshot(*self.args).geometry)), self.added)
