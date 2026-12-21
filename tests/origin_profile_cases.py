"""Origin profile cases."""

from dataclasses import replace
from xytd_cam.modules.origin_contours import bounds, outer_profile, read_edges
from xytd_cam.modules.origin_geometry import OriginGeometryService
from xytd_cam.ui.contracts import OriginRequest

if __package__:
    from .origin_geometry_fake import Fake, rectangle, _TANGENT_OUTLINE, _TANGENT_PROFILE
else:
    from origin_geometry_fake import Fake, rectangle, _TANGENT_OUTLINE, _TANGENT_PROFILE


class _OriginProfileCases:
    def test_zero_rejects_stray_line_ambiguous_outer_and_invalid_selection(self):
        hole = rectangle(2, 3, 1)
        for extra, selection in (("#L -3 -4 -2 -3 r100 P 0", ""),
                                 (rectangle(12), ""),
                                 ("", rectangle().splitlines()[1]),
                                 (hole, hole)):
            with self.subTest(extra=extra, selection=selection):
                self.client = Fake()
                self.client.data["gko"] += "\n" + extra
                self.client.selected = selection
                original = self.client.data.copy()
                service = OriginGeometryService(self.client, action="zero_point")
                req = OriginRequest("job", "orig", "zero_point", outline="gko")
                preview = service.preview(req)
                self.assertFalse(preview.ok, preview)
                self.assertFalse(service.run(replace(req, token=preview.token)).ok)
                self.assertNotIn("sel_move", self.client.log)
                self.assertEqual(self.client.data, original)

    def test_partial_selection_stops_before_move(self):
        original = self.client.data.copy()
        service, req = self.prepare("zero_point")
        native = self.client.checked_com
        self.client.checked_com = lambda cmd, **p: "4" if cmd == "get_select_count" else native(cmd, **p)
        result = service.run(req)
        self.assertFalse(result.ok)
        self.assertIn("实际选中 4", result.message)
        self.assertNotIn("sel_move", self.client.log)
        self.assertEqual(self.client.data, original)

    def test_rollback_move(self):
        self.client.fail_move = "top"
        service, req = self.prepare("zero_point")
        self.assertFalse(service.run(req).ok)
        self.assertEqual(bounds(read_edges(self.client.data["gko"])), (1, 2, 5, 6))

    def test_summary_with_duplicate_lines_blocks_outline_writes(self):
        self.client.data["gko"] += "\n#L 1 2 5 2 r100 P 0\n#S P 0"
        original = self.client.data.copy()
        for action in ("tidy_outline", "build_profile", "prepare_origin"):
            service = OriginGeometryService(self.client, action=action)
            result = service.preview(OriginRequest("job", "orig", action, outline="gko"))
            self.assertFalse(result.ok)
            self.assertIn("完整边界", result.message)
        self.assertEqual(self.client.data, original)
        self.assertNotIn("sel_delete", self.client.log)

    def test_tidy_accepts_reordered_copy_and_rounded_candidate(self):
        native = self.client.checked_com

        def reordered(cmd, **params):
            result = native(cmd, **params)
            if cmd == "sel_copy_other":
                name = params["target_layer"]
                self.client.data[name] = "\n".join(reversed(self.client.data[name].splitlines()))
            if cmd == "sel_change_sym":
                self.client.data[self.client.layer] = rectangle(1.00005).replace("r100", "r1")
            return result

        self.client.checked_com = reordered
        service, req = self.prepare("tidy_outline")
        result = service.run(req)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.client.log.count("sel_delete"), 1)
        self.assertEqual(set(self.client.data), {"gko", "top"})

    def test_rollback_tidy(self):
        for action in ("tidy_outline", "prepare_origin"):
            with self.subTest(action=action):
                self.client = Fake()
                self.client.fail_copy = "gko"
                service, req = self.prepare(action)
                result = service.run(req)
                self.assertFalse(result.ok)
                self.assertEqual(result.completed, ())
                self.assertEqual(self.client.data, {"gko": rectangle(), "top": rectangle(5)})
                self.assertNotIn("sel_move", self.client.log)
                self.assertNotIn("sel_create_profile", self.client.log)

    def test_tidy_restore_accepts_reordered_original(self):
        self.client.fail_copy = "gko"
        native = self.client.checked_com

        def reordered(cmd, **params):
            result = native(cmd, **params)
            if cmd == "sel_copy_other" and params["target_layer"] == "gko":
                self.client.data["gko"] = "\n".join(reversed(self.client.data["gko"].splitlines()))
            return result

        self.client.checked_com = reordered
        service, req = self.prepare("tidy_outline")
        result = service.run(req)
        self.assertFalse(result.ok)
        self.assertIn("已复核原始数据", result.message)
        self.assertCountEqual(self.client.data["gko"].splitlines(), rectangle().splitlines())
        self.assertEqual(set(self.client.data), {"gko", "top"})

    def test_selected_only_and_stale(self):
        self.client.data["gko"] += "\n" + rectangle(12)
        self.client.selected = rectangle(12)
        service, req = self.prepare("zero_point")
        self.assertEqual(service.preview(req).dx, -12)
        self.client.selected = rectangle()
        self.assertTrue(service.run(req).stale)
        self.assertNotIn("sel_move", self.client.log)

    def test_update_requires_confirmation(self):
        self.client.profile = rectangle(20)
        service, req = self.prepare("build_profile")
        self.assertTrue(service.run(req).requires_confirmation)
        self.assertEqual(self.client.profile, rectangle(20))
        self.assertTrue(service.run(replace(req, confirmed=True)).ok)
        self.assertEqual(self.client.profile, self.client.data["gko"])

    def test_pipeline_replaces_different_profile_once_after_confirmation(self):
        self.client.profile = rectangle(20)
        original = self.client.data.copy()
        service, req = self.prepare("prepare_origin")
        self.assertTrue(service.run(req).requires_confirmation)
        self.assertEqual(self.client.data, original)
        self.assertEqual(self.client.profile, rectangle(20))
        result = service.run(replace(req, confirmed=True))
        self.assertTrue(result.ok, result)
        self.assertEqual(self.client.log.count("sel_create_profile"), 1)
        self.assertLess(self.client.log.index("sel_move"), self.client.log.index("sel_create_profile"))
        self.assertEqual(bounds(read_edges(self.client.profile)), (0, 0, 4, 4))

    def test_pipeline_skips_profile_already_at_final_position(self):
        self.client.profile = rectangle(0, 0)
        service, req = self.prepare("prepare_origin")
        self.assertFalse(service.preview(req).requires_confirmation)
        result = service.run(req)
        self.assertTrue(result.ok, result)
        self.assertEqual(bounds(read_edges(self.client.data["gko"])), (0, 0, 4, 4))
        self.assertEqual(self.client.profile, rectangle(0, 0))
        self.assertNotIn("sel_create_profile", self.client.log)

    def _simulate_profile_readback(self, first, fail_restore=False):
        native = self.client.checked_com
        writes = []

        def simulate(cmd, **params):
            if cmd == "sel_create_profile":
                writes.append(self.client.layer)
                if len(writes) == 2 and fail_restore:
                    raise RuntimeError("恢复写入失败")
            result = native(cmd, **params)
            if cmd == "sel_create_profile" and len(writes) == 1:
                self.client.profile = first(self.client.profile) if callable(first) else first
            return result

        self.client.checked_com = simulate
        return writes

    def test_confirmed_profile_accepts_rounded_new_outline(self):
        self.client.profile = rectangle(20)
        service, req = self.prepare("build_profile")
        rounded = rectangle(1.00005)
        writes = self._simulate_profile_readback(rounded)
        result = service.run(replace(req, confirmed=True))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.client.profile, rounded)
        self.assertEqual(len(writes), 1)
        self.assertEqual(set(self.client.data), {"gko", "top"})

    def test_profile_accepts_reversed_rounded_arcs(self):
        self.client.data["gko"] = "#A 3 2 1 2 2 2 r1 P 0 Y\n#A 1 2 3 2 2 2 r1 P 0 Y"
        service, req = self.prepare("build_profile")
        writes = self._simulate_profile_readback(
            "#A 1 2.00005 3 2 2 2 r1 P 0 N\n#A 3 2 1 2.00005 2 2 r1 P 0 N")
        result = service.run(req)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(writes), 1)

    def test_tangent_arc_joint_rounding_passes_readback_and_skips_second_write(self):
        for action in ("prepare_origin", "build_profile"):
            with self.subTest(action=action):
                self.client = Fake()
                self.client.data["gko"] = _TANGENT_OUTLINE
                # 单独建框使用原始精度的实测圆心。一键平移后 Fake 将图元舍入至六位。
                readback = (_TANGENT_PROFILE if action == "build_profile" else
                            lambda written: written.replace("17.085565", "17.0854225"))
                writes = self._simulate_profile_readback(readback)
                for _ in range(2):
                    service, req = self.prepare(action)
                    self.assertFalse(service.preview(req).requires_confirmation)
                    result = service.run(req)
                    self.assertTrue(result.ok, result.message)
                    self.assertEqual(len(writes), 1)
                    self.assertEqual(len(self.client.moves), int(action == "prepare_origin"))
                    gko = self.client.data["gko"]
                    self.assertEqual(gko.count("17.085565"), 2)
                    expected = (_TANGENT_PROFILE if action == "build_profile" else
                                gko.replace("17.085565", "17.0854225"))
                    self.assertEqual(self.client.profile, expected)

    def test_zero_accepts_rounded_arc_joint_in_auto_moved_or_rewritten_profile(self):
        for automatic in (True, False):
            with self.subTest(automatic=automatic):
                self.client = Fake()
                self.client.profile = self.client.data["gko"] = _TANGENT_OUTLINE
                service, req = self.prepare("zero_point")
                native = self.client.checked_com

                def round_joint(cmd, **params):
                    answer = native(cmd, **params)
                    if automatic and cmd == "sel_move":
                        self.client.profile = self.client.data["gko"].replace("17.085565", "17.0854225")
                    elif not automatic and cmd == "sel_create_profile":
                        self.client.profile = self.client.profile.replace("17.085565", "17.0854225")
                    return answer

                self.client.checked_com = round_joint
                result = service.run(req)
                self.assertTrue(result.ok, result.message)
                self.assertEqual(self.client.data["gko"].count("17.085565"), 2)
                self.assertEqual(self.client.profile.count("17.0854225"), 2)
                self.assertEqual(bounds(read_edges(self.client.profile)), bounds(read_edges(self.client.data["gko"])))
                self.assertEqual(self.client.log.count("sel_create_profile"), int(not automatic))
                self.assertEqual(len(self.client.moves), 1)

    def test_profile_temporary_layer_cannot_adjust_arc_joint(self):
        self.client.data["gko"] = _TANGENT_OUTLINE
        service, req = self.prepare("build_profile")
        native = self.client.checked_com

        def alter_copy(cmd, **params):
            result = native(cmd, **params)
            if cmd == "sel_copy_other" and params["target_layer"].startswith("xytd_pf_"):
                self.client.data[params["target_layer"]] = _TANGENT_PROFILE
            return result

        self.client.checked_com = alter_copy
        result = service.run(req)
        self.assertFalse(result.ok)
        self.assertIn("临时轮廓校验失败", result.message)
        self.assertNotIn("sel_create_profile", self.client.log)

    def test_tangent_arc_profile_rejects_gap_or_changed_geometry(self):
        gap = _TANGENT_OUTLINE.replace("17.085565", "17.0854225", 1)
        shifted = (_TANGENT_OUTLINE.replace("17.085565", "17.0854225")
                   .replace("17.378425", "17.379425").replace("17.0782775", "17.0792775"))
        # 保留端点和整板尺寸，沿弦的中垂线移动弧心。
        distorted = _TANGENT_PROFILE.replace("17.08607 4.1132775", "17.08627 4.1130775")
        self.assertTrue(outer_profile(read_edges(gap))[1])
        self.assertFalse(outer_profile(read_edges(shifted))[1])
        self.assertFalse(outer_profile(read_edges(distorted))[1])
        self.assertEqual(bounds(read_edges(distorted)), bounds(read_edges(_TANGENT_OUTLINE)))
        for name, invalid in (("缺口", gap), ("弧心和右边偏移", shifted), ("板内圆弧变形", distorted)):
            with self.subTest(name=name):
                self.client = Fake()
                self.client.data["gko"] = _TANGENT_OUTLINE
                self.client.profile = rectangle()
                service, req = self.prepare("build_profile")
                writes = self._simulate_profile_readback(invalid)
                result = service.run(replace(req, confirmed=True))
                self.assertFalse(result.ok)
                self.assertIn("Profile 写后复核不一致", result.message)
                self.assertEqual(len(writes), 2)
                self.assertEqual(self.client.profile, rectangle())

    def test_tangent_arc_joint_shift_still_fails_gko_translation_check(self):
        self.client.data["gko"] = _TANGENT_OUTLINE
        service, req = self.prepare("zero_point")
        native = self.client.checked_com

        def shift_joint(cmd, **params):
            result = native(cmd, **params)
            if cmd == "sel_move":
                self.client.data["gko"] = self.client.data["gko"].replace("17.085565", "17.0854225")
            return result

        self.client.checked_com = shift_joint
        with self.assertLogs("xytd_cam.modules.origin_translation", "ERROR") as logs:
            result = service.run(req)
        self.assertFalse(result.ok)
        self.assertIn("0.000142500", " ".join(logs.output))
        self.assertEqual(self.client.data, {"gko": _TANGENT_OUTLINE, "top": rectangle(5)})
        self.assertNotIn("sel_create_profile", self.client.log)

    def test_equivalent_profile_does_not_prompt_or_rewrite(self):
        self.client.profile = rectangle(1.00005)
        service, req = self.prepare("build_profile")
        self.assertFalse(service.preview(req).requires_confirmation)
        self.assertTrue(service.run(req).ok)
        self.assertNotIn("sel_create_profile", self.client.log)

    def test_split_collinear_readback_is_accepted_but_bend_is_not(self):
        split = rectangle().replace("#L 1 2 5 2 r100 P 0",
                                    "#L 3 2 5 2 r100 P 0\n#L 3 2 1 2 r100 P 0")
        service, req = self.prepare("build_profile")
        self._simulate_profile_readback(split)
        result = service.run(req)
        self.assertTrue(result.ok, result.message)
        self.assertFalse(service.preview(req).requires_confirmation)
        self.client.profile = split.replace("#L 3 2 ", "#L 3 2.01 ")
        self.assertTrue(service.preview(req).requires_confirmation)

    def test_wrong_profile_is_restored_directly_from_backup(self):
        self.client.profile = rectangle(20)
        service, req = self.prepare("build_profile")
        writes = self._simulate_profile_readback(rectangle(1.001))
        with self.assertLogs("xytd_cam.modules.origin_geometry", level="ERROR") as logs:
            result = service.run(replace(req, confirmed=True))
        self.assertFalse(result.ok)
        self.assertIn("最大偏差", " ".join(logs.output))
        self.assertEqual(len(writes), 2)
        self.assertTrue(writes[1].startswith("xytd_bk_"))
        self.assertNotIn("add_line", self.client.log)
        self.assertEqual(self.client.profile, rectangle(20))
        self.assertEqual(set(self.client.data), {"gko", "top"})

    def test_pipeline_failed_profile_restores_pre_move_layers_and_original_profile(self):
        self.client.profile = rectangle(20)
        service, req = self.prepare("prepare_origin")
        writes = self._simulate_profile_readback(rectangle(.001, 0))
        result = service.run(replace(req, confirmed=True))
        self.assertFalse(result.ok)
        self.assertEqual(result.completed, ("tidy_outline",))
        self.assertEqual(len(self.client.moves), 1)
        self.assertEqual(len(writes), 2)
        self.assertTrue(writes[1].startswith("xytd_bk_"))
        self.assertEqual(self.client.profile, rectangle(20))
        self.assertEqual(self.client.data, {"gko": rectangle().replace("r100", "r1"), "top": rectangle(5)})

    def test_pipeline_failed_first_profile_requires_manual_check_after_layer_restore(self):
        service, req = self.prepare("prepare_origin")
        writes = self._simulate_profile_readback(rectangle(.001, 0))
        result = service.run(req)
        self.assertFalse(result.ok)
        self.assertEqual(result.completed, ("tidy_outline",))
        self.assertIn("人工", result.message)
        self.assertIn("Profile", result.message)
        self.assertNotIn("已复核恢复", result.message)
        self.assertEqual(len(writes), 1)
        self.assertEqual(self.client.data, {"gko": rectangle().replace("r100", "r1"), "top": rectangle(5)})
