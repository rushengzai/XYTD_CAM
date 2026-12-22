"""Origin copy cases."""

from dataclasses import replace

if __package__:
    from .origin_operation_fake import OperationsFake
else:
    from origin_operation_fake import OperationsFake


class _OriginCopyCases:
    def test_changed_original_rejects_approval(self):
        service, request = self.tool("construct_pads", ("front.art",))
        preview = service.preview(request)
        self.client.features["front.art"] = "#L 1 2 3 4 r200"
        result = service.run(replace(request, token=preview.token, confirmed=True))
        self.assertTrue(result.stale)
        self.assertEqual(self.client.features["front.art"], "#L 1 2 3 4 r200")

    def test_failed_recovery_retains_only_required_backup(self):
        service, request = self.tool("construct_pads", ("front.art",))
        preview = service.preview(request)
        native = self.client.com

        def fail_target(command, **params):
            if command == "sel_copy_other" and params["target_layer"] == "front.art":
                return "1", "simulate broken copy"
            return native(command, **params)

        self.client.com = fail_target
        result = service.run(replace(request, token=preview.token))
        retained = [name for name in self.client.features if name.startswith("xytd_")]
        self.assertFalse(result.ok)
        self.assertEqual(len(retained), 1)
        self.assertTrue(retained[0].startswith("xytd_bk_"))
        self.assertIn(retained[0], result.message)
        self.assertTrue(self.client.features[retained[0]].startswith("#L"))

    def test_action_mismatch_does_not_execute(self):
        service, request = self.tool("copy_edit")
        self.assertFalse(service.run(replace(request, action="select_pad")).ok)
        self.assertFalse(self.client.commands)

    def test_copy_accepts_new_ids_order_and_coordinate_rounding(self):
        self.client.features["front.art"] = "#L 0 0 1 1 r100 P 0\n#P 5 2 r10 P 0"
        self.client.profiles["edit"] = "#L 1.00005 1 2 2 r1 P 0"
        native = self.client.do_info_text

        def reordered(args, units="mm"):
            if "/edit/front.art " in args:
                return "#10 #P 5 2 r10 P 0\n#9 #L 0.00005 0 1 1 r100 P 0"
            return native(args, units)

        self.client.do_info_text = reordered
        service, req = self.tool("copy_edit", target="edit")
        result = service.run(replace(req, token=service.preview(req).token))
        self.assertTrue(result.ok, result.message)

    def test_copy_rejects_copper_ring_reversal_and_full_circle_replaced_by_short_arc(self):
        for source, changed in (
            ("#P 0 0 r200 P 0\n#P 0 0 r100 N 0", "#P 0 0 r100 N 0\n#P 0 0 r200 P 0"),
            ("#A 1 0 1 0 0 0 r1 P 0 N", "#A 1 0 1 .00005 0 0 r1 P 0 N"),
        ):
            with self.subTest(changed=changed):
                self.client = OperationsFake()
                self.client.features["inner"] = source
                native = self.client.do_info_text
                self.client.do_info_text = lambda args, units: changed if "/edit/inner " in args else native(args, units)
                service, req = self.tool("copy_edit", target="edit")
                result = service.run(replace(req, token=service.preview(req).token))
                self.assertFalse(result.ok)
                self.assertIn("edit/inner", result.message)
                self.assertEqual(self.client.active, ("JobX", "orig"))
                self.assertIn("edit", self.client.steps)

    def test_copy_net_to_pcs_rejects_double_click(self):
        from xytd_cam.core.step_naming import save_step_naming_config, StepNamingConfig, PRESET_NET_PCS
        save_step_naming_config(StepNamingConfig.from_preset(PRESET_NET_PCS))
        self.client.steps = ("net",)
        self.client.active = ("JobX", "net")
        self.client.profiles = {"net": "#L 1 1 2 2 r1 P 0", "pcs": "#L 1 1 2 2 r1 P 0"}
        service, req = self.tool("copy_edit", target="pcs")
        req = replace(req, step="net")
        req = replace(req, token=service.preview(req).token)
        self.assertTrue(service.run(req).ok)
        self.assertFalse(service.run(req).ok)
        self.assertEqual(sum(c == "copy_entity" for c, _ in self.client.commands), 1)

    def test_pad_ring_order_checked_in_backup_writeback_and_recovery(self):
        for fault in ("backup", "write", "restore", "manual"):
            with self.subTest(fault=fault):
                self.client = OperationsFake()
                ring = "#P 0 0 r200 P 0\n#P 0 0 r100 N 0"
                self.client.features["front.art"] += "\n" + ring
                original = self.client.features["front.art"]
                native = self.client.com
                def inject(command, **params):
                    if command == "compare_layers" and params["layer2"].startswith("xytd_bk_"):
                        self.client.diff = "1"
                    result = native(command, **params)
                    if command == "chklist_run":
                        self.client.features[self.client.work] += "\n" + ring
                    if command == "sel_copy_other":
                        target = params["target_layer"]
                        if target.startswith("xytd_bk_"):
                            phase = "backup"
                        elif target == "front.art":
                            phase = "restore" if self.client.work.startswith("xytd_bk_") else "write"
                        else:
                            return result
                        if phase == fault:
                            self.client.features[target] = self.client.features[target].replace(
                                ring, "\n".join(reversed(ring.splitlines())))
                        if fault == "manual" and phase == "write":
                            self.client.features[target] += "\n#P 10 20 r300 P 0"
                    return result
                self.client.com = inject
                service, req = self.tool("construct_pads", ("front.art",))
                preview = service.preview(req)
                self.assertTrue(preview.ok, preview.message)
                result = service.run(replace(req, token=preview.token))
                self.assertFalse(result.ok)
                self.assertNotIn("已恢复", result.message)
                if fault == "backup":
                    self.assertNotIn("sel_delete", [cmd for cmd, _ in self.client.commands])
                    self.assertEqual(self.client.features["front.art"], original)
                else:
                    backups = [name for name in self.client.features if name.startswith("xytd_bk_")]
                    self.assertEqual(len(backups), 1)
                    self.assertEqual(self.client.features[backups[0]], original)
                    self.assertIn(backups[0], result.message)
                    if fault == "manual":
                        self.assertIn("#P 10 20", self.client.features["front.art"])

    def test_pad_write_refuses_wrong_affected_layer_before_delete(self):
        service, req = self.tool("construct_pads", ("front.art",))
        preview = service.preview(req)
        before = self.client.features.copy()
        native = self.client.com
        def wrong_layer(command, **params):
            if command == "get_affect_layer" and self.client.work == "front.art" and any(
                    name.startswith("xytd_bk_") for name in self.client.features):
                return "0", "inner"
            return native(command, **params)
        self.client.com = wrong_layer
        result = service.run(replace(req, token=preview.token))
        self.assertFalse(result.ok)
        self.assertIn("影响层", result.message)
        self.assertNotIn("sel_delete", [cmd for cmd, _ in self.client.commands])
        self.assertEqual(self.client.features, before)

    def test_copy_and_conversion_reject_incomplete_surface(self):
        self.client.features["front.art"] += "\n#S P 0"
        for service, req in (self.tool("copy_edit", target="edit"),
                             self.tool("construct_pads", ("front.art",))):
            result = service.preview(req)
            self.assertFalse(result.ok)
            self.assertIn("完整边界", result.message)
        self.assertFalse(any(cmd in ("copy_entity", "sel_delete") for cmd, _ in self.client.commands))

    def test_pad_copy_ignores_renumbering_through_writeback(self):
        native = self.client.com

        def renumber(command, **params):
            result = native(command, **params)
            if command == "sel_copy_other":
                name = params["target_layer"]
                self.client.features[name] = "\n".join(f"#{i} {row}" for i, row in enumerate(
                    self.client.features[name].splitlines(), 10))
            return result

        self.client.com = renumber
        service, req = self.tool("construct_pads", ("front.art",))
        result = service.run(replace(req, token=service.preview(req).token))
        self.assertTrue(result.ok, result.message)
        self.assertIn("#P 1 2", self.client.features["front.art"])

    def test_copy_accepts_equivalent_profile_records(self):
        service, request = self.tool("copy_edit", target="edit")
        self.client.profiles["orig"] = (
            "#L -1 0 1 0 r1 P 0\n#A 1 0 -1 0 0 0 r1 P 0 Y\n#A 3 0 3 0 2 0 r1 P 0 N")
        self.client.profiles["edit"] = (
            "#17 #A 2 1 2 1 2 0 r25.4 P 0 Y\n#4 #A -1 0 1 0 0 0 r25.4 P 0 N\n"
            "#9 #L 1.000 0 -1 -0.0 r25.4 P 0 ;attr=1")
        result = service.run(replace(request, token=service.preview(request).token))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.client.active, ("JobX", "edit"))

    def test_copy_rejects_changed_arc_polarity_or_count(self):
        source = "#A 1 0 -1 0 0 0 r1 P 0 Y"
        for changed in (source[:-1] + "N", source.replace(" P ", " N "), source + "\n" + source):
            with self.subTest(changed=changed):
                self.client = OperationsFake()
                self.client.profiles.update(orig=source, edit=changed)
                service, request = self.tool("copy_edit", target="edit")
                with self.assertLogs("xytd_cam.modules.origin_operations", level="ERROR") as logs:
                    result = service.run(replace(request, token=service.preview(request).token))
                self.assertFalse(result.ok)
                self.assertIn("首个新增", logs.output[0])
                self.assertEqual(self.client.active, ("JobX", "orig"))

    def test_copy_same_length_different_profile_returns_to_source(self):
        self.client.steps = ("orig", "pnl")
        service, request = self.tool("copy_edit", target="edit")
        self.client.profiles["edit"] = "#L 1 2 2 1 r1 P 0"
        result = service.run(replace(request, token=service.preview(request).token))
        self.assertFalse(result.ok)
        self.assertIn("轮廓", result.message)
        self.assertIn("已返回源 Step", result.message)
        self.assertNotIn("未自动打开", result.message)
        self.assertTrue(result.issues)
        self.assertEqual(self.client.active, ("JobX", "orig"))
        self.assertEqual(self.client.steps, ("orig", "edit", "pnl"))

    def test_copy_rejects_target_feature_mismatch_before_open(self):
        service, request = self.tool("copy_edit", target="edit")
        native = self.client.do_info_text

        def changed(args, units="mm"):
            if "JobX/edit/" in args:
                return "#P 1 1 r300 P 0"
            return native(args, units)
        self.client.do_info_text = changed
        result = service.run(replace(request, token=service.preview(request).token))
        self.assertFalse(result.ok)
        self.assertIn("单片 edit 已创建", result.message)
        self.assertIn("数据校验存在差异", result.message)
        self.assertIn("未自动打开", result.message)
        self.assertIn("edit/front.art", result.message)
        self.assertIn("图元数量变化，预期 2，实际 1", result.message)
        self.assertTrue(result.issues)
        self.assertFalse(result.stale)
        self.assertFalse(any(k == "open_step" and p["step"] == "edit" for k, p in self.client.commands))
        self.assertIn("edit", self.client.steps)

    def _copy_layer(self, source, copied):
        self.client = OperationsFake()
        self.client.add("1-1-.txt", source)
        native = self.client.do_info_text

        def read(args, units="mm"):
            return copied if "/edit/1-1-.txt " in args else native(args, units)

        self.client.do_info_text = read
        service, req = self.tool("copy_edit", target="edit")
        return service.run(replace(req, token=service.preview(req).token))

    def test_copy_ignores_field_padding_and_matches_each_reversed_line_once(self):
        source = "#P 2 3 r200 P 0 ;id=1\n#L 1 0 1 5 r100 P 0\n#L 2 0 2 5 r100 P 0"
        copied = "#L 2 5 2 0 r100 P 0\n#P 2 3 r200   P  0;id=1\n#L .99995 5 1.00005 0 r100 P 0"
        result = self._copy_layer(source, copied)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.client.active, ("JobX", "edit"))

    def test_copy_explains_differences_without_relaxing_verification(self):
        line = "#L 1 0 1 5 r100 P 0"
        for source, copied, reason in (
            (line, line.replace("r100", "r101"), "符号"),
            (line, "#L 1 0 1 5.001 r100 P 0", "最大偏差 0.001"),
            (line + "\n" + line, line + "\n#L 2 0 2 5 r100 P 0", "图元 2"),
            (line, line.replace(" P ", " N "), "极性"),
            ("#P 2 3 r200 P 0 ;id=a b", "#P 2 3 r200 P 0 ;id=a  b", "属性"),
            ("#T 0 0 standard P 0 'A B'", "#T 0 0 standard P 0 'A  B'", "属性"),
            ("#A 1 0 1 0 0 0 r1 P 0 N", "#A 1 0 1 .00005 0 0 r1 P 0 N", "弧"),
        ):
            with self.subTest(copied=copied):
                result = self._copy_layer(source, copied)
                self.assertFalse(result.ok)
                self.assertIn("edit/1-1-.txt", result.message)
                self.assertIn(reason, result.message)
                self.assertIn("edit", self.client.steps)
                self.assertEqual(self.client.active, ("JobX", "orig"))

    def test_copy_unconfirmed_command_does_not_claim_creation(self):
        native = self.client.com

        def fail(command, **params):
            if command == "copy_entity":
                raise RuntimeError("未收到回执")
            return native(command, **params)

        self.client.com = fail
        service, req = self.tool("copy_edit", target="edit")
        result = service.run(replace(req, token=service.preview(req).token))
        self.assertFalse(result.ok)
        self.assertFalse(result.issues)
        self.assertNotIn("已创建", result.message)
        self.assertIn("未检出", result.message)
        self.assertIn("未收到回执", result.message)

    def test_copy_identifies_changed_source_and_distinguishes_unreadable_target(self):
        for entry, reason, mismatch in (("orig", "orig/front.art", True), ("edit", "数据校验未完成", False)):
            with self.subTest(entry=entry):
                self.client = OperationsFake()
                native = self.client.do_info_text

                def read(args, units="mm"):
                    if "edit" in self.client.steps and f"/{entry}/front.art " in args:
                        if entry == "orig":
                            return ""
                        raise RuntimeError("图元回读失败")
                    return native(args, units)

                self.client.do_info_text = read
                service, req = self.tool("copy_edit", target="edit")
                result = service.run(replace(req, token=service.preview(req).token))
                self.assertFalse(result.ok)
                self.assertIn("单片 edit 已创建", result.message)
                self.assertIn(reason, result.message)
                self.assertEqual(bool(result.issues), mismatch)
                self.assertEqual(self.client.active, ("JobX", "orig"))

    def test_copy_open_failure_is_distinct_from_data_mismatch(self):
        native = self.client.open_step

        def fail(job, step):
            if step == "edit":
                raise RuntimeError("打开异常")
            native(job, step)

        self.client.open_step = fail
        service, req = self.tool("copy_edit", target="edit")
        result = service.run(replace(req, token=service.preview(req).token))
        self.assertFalse(result.ok)
        self.assertFalse(result.issues)
        self.assertIn("单片 edit 已创建", result.message)
        self.assertIn("打开异常", result.message)
        self.assertNotIn("数据校验存在差异", result.message)

    def test_delete_detects_second_layer_edit_between_commands(self):
        service, request = self.tool("delete_plus_layers", ("t+++", "gko+++"))
        native = self.client.com

        def change(command, **params):
            answer = native(command, **params)
            if command == "delete_layer":
                self.client.features["gko+++"] = "#P 3 4 r700 P 0"
            return answer
        self.client.com = change
        result = service.run(replace(request, token=service.preview(request).token, confirmed=True))
        self.assertFalse(result.ok)
        self.assertEqual(result.count, 1)
        self.assertIn("gko+++", self.client.features)

    def test_step_switch_during_pad_write_stops_and_keeps_backup(self):
        service, request = self.tool("construct_pads", ("front.art",))
        preview = service.preview(request)
        native = self.client.com
        writes = []

        def switch(command, **params):
            if self.client.active[0] != "JobX" and command in ("sel_delete", "sel_copy_other", "delete_layer"):
                writes.append(command)
            answer = native(command, **params)
            if command == "sel_delete":
                self.client.active = ("OTHER", "orig")
            return answer
        self.client.com = switch
        result = service.run(replace(request, token=preview.token))
        self.assertFalse(result.ok)
        self.assertEqual(writes, [])
        self.assertIn("保留", result.message)
        self.assertTrue(any(k.startswith("xytd_bk_") for k in self.client.features))
