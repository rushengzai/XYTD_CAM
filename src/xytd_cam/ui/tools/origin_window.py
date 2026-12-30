"""原稿处理工具。预览令牌与当前选择绑定，修改选择后必须重新检查。"""
from __future__ import annotations

from dataclasses import replace

from PyQt5.QtCore import Qt, QSignalBlocker, QSize
from PyQt5.QtWidgets import (
    QApplication, QComboBox, QFrame, QHBoxLayout, QLayout, QSizePolicy, QVBoxLayout,
)

from xytd_cam.modules.origin.common import copper_layers, plus_layers
from ..widgets.base_dialog import (
    BaseToolDialog, LayerSelectRow, StatusBanner,
    progress_key, repolish, show_confirm_dialog, tool_progress,
)
from xytd_cam.contracts import OriginRequest
from ..theme.tokens import SPACING, module_version

from .origin_layout import (
    _OriginLayout, _OUTLINES, _STAGES, _TITLES, _button, _label,
)


class OriginWindow(_OriginLayout, BaseToolDialog):
    def __init__(self, service, context=None, parent=None, *, action, progress=None):
        title, self._verb = _TITLES[action]
        super().__init__(title, parent, version=module_version(action))
        self.action = action
        self._service = service
        self._progress = tool_progress(service, progress) if action == "prepare_origin" else {}
        if context is None and self._progress:
            context = service.load_context(resume_keys=tuple(self._progress))
        self._context = ctx = context or service.load_context()
        self._geometry = action in (*_STAGES, "prepare_origin")
        self._preview = None
        self._completed = ()
        self._index = 0
        self._rows = {}
        self._stages = {}
        self._blocked = False
        self._refresh_notice = ""
        self._pending_banner = None
        self._last_anchor_layer = None
        self.layer_card = self.outline_combo = self.diagram = None
        self.stage_progress = None
        self._outline_legend = self._flow_arrow = None

        root = QVBoxLayout(self)
        root.setSizeConstraint(QLayout.SetMinimumSize)
        root.setContentsMargins(*([SPACING.md] * 4))
        root.setSpacing(SPACING.md)
        header, self.step_combo = self._build_header_card(
            title, "原稿处理", ctx.job, step=ctx.step, steps=ctx.steps,
            on_step_changed=self._load, on_refresh=lambda: self._load(""),
        )
        self._upgrade_header_job_badge(header)
        self.step_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        root.addWidget(header)
        self.banner = StatusBanner(self)
        self.banner.label.setTextFormat(Qt.PlainText)
        self.banner.label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        root.addWidget(self.banner)
        self.body = QFrame(self)
        row = QHBoxLayout(self.body)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACING.md)
        root.addWidget(self.body, 1)
        if self._geometry:
            self._build_geometry(row)
        elif action == "copy_edit":
            self._build_copy(row)
        else:
            self._build_layers(row)
        footer = self._build_footer(self._verb, on_ok=self._execute)
        self.btn_restart = None
        if self._stages:
            self.btn_restart = _button("重新开始", self._restart)
            self.btn_restart.setToolTip("清除当前料号和 Step 的进度，重新检查全部步骤。已写入的图形不会撤销。")
            footer.insertWidget(1, self.btn_restart)
        root.addLayout(footer)
        self.status_label.setTextFormat(Qt.PlainText)
        self.bind_standard_shortcuts(on_confirm=self.btn_ok.click)
        self._populate(ctx)
        wide = self._geometry or action == "construct_pads"
        self.finalize_window(800 if wide else 664, 500 if wide else 400,
                             min_w=680 if wide else 624, auto_height=action == "copy_edit")

    def _load(self, step=""):
        if not self._busy:
            self._blocked = True
            self._preview = None
            self._pending_banner = None
            self.reload_step_context(step, "读取料号…", self._populate, resume_keys=tuple(self._progress))

    @property
    def _progress_key(self):
        return progress_key(self._context.job, self._context.step)

    def _remember(self):
        if not self._stages or self._blocked or not self._context.ready:
            return
        req = self._request()
        if req.step == self._context.step and req.outline:
            # 只保留选择和已完成的步骤。下次继续必须取得新的预览令牌和覆盖确认。
            self._progress[self._progress_key] = replace(req, token="", confirmed=False)

    def _restart(self):
        if not self._busy and not self._blocked:
            self._progress.pop(self._progress_key, None)
            self._populate(self._context)

    def _populate(self, ctx):
        self._blocked = False
        self._completed = ()
        self._preview = None
        self._context = ctx
        self._resuming = False
        self._last_anchor_layer = None
        job = f"JOB: {ctx.job.upper() or '—'}"
        self._header_job_badge.setText(job)
        self.sync_step_combo(self.step_combo, ctx.steps, ctx.step)
        if not ctx.step:
            with QSignalBlocker(self.step_combo):
                self.step_combo.setCurrentIndex(-1)
        self.step_combo.setToolTip(ctx.step)
        self.step_combo.setEnabled(self.action != "delete_plus_layers")
        if self._geometry:
            names = [layer.name for layer in ctx.layers if not layer.name.lower().startswith("xytd_")]
            key = ctx.job, ctx.step
            if _OUTLINES.get(key) not in names:
                _OUTLINES.pop(key, None)
            outline = _OUTLINES.get(key, ctx.outline)
            if self._stages:
                saved = self._progress.get(self._progress_key) if ctx.ready else None
                if saved and saved.outline not in names:
                    self._progress.pop(self._progress_key)
                    self._refresh_notice = "上次使用的外形图层已不存在，请重新选择。"
                    saved, outline = None, ""
                if saved:
                    self._resuming = True
                    outline = saved.outline
                    self._completed = saved.completed
                for stage, toggle in self._stages.items():
                    toggle.set_checked(saved is None or stage in saved.stages)
            with QSignalBlocker(self.outline_combo):
                self.outline_combo.clear()
                self.outline_combo.addItems(names)
                self.outline_combo.setCurrentIndex(self.outline_combo.findText(outline))
            self.outline_combo.setToolTip(outline)
        elif self.layer_card:
            delete = self.action == "delete_plus_layers"
            layers = plus_layers(ctx.layers) if delete else copper_layers(ctx.layers)

            def make_row(layer):
                name, side = (layer, "") if delete else (layer.name, layer.side.lower())
                row = LayerSelectRow(self.layer_card, name, delete or side in ("top", "bottom"),
                                     self._toggle, "originLayer")
                row.setToolTip(name)
                if not delete:
                    title = {"top": "顶层", "bottom": "底层", "inner": "内层"}.get(side, "线路")
                    row.layout().addWidget(_label(title, badge="signal"))
                return row

            self.layer_card.search.clear()
            self._rows = self.layer_card.populate(layers, make_row)
            for _, item in self.layer_card.items:
                item.setSizeHint(item.sizeHint().expandedTo(QSize(0, 32)))
        else:
            for field, name in ((self.source, ctx.step), (self.destination, ctx.target)):
                field.setText(name or "—")
        self._changed(loaded=True)

    def _visible_layer_names(self):
        names = tuple(self._rows)
        if not self.layer_card or not self.layer_card.items:
            return names
        hidden = {key for key, item in self.layer_card.items if item.isHidden()}
        if not hidden:
            return names
        return tuple(name for name in names if name.lower() not in hidden)

    def _toggle(self, name):
        if name not in self._rows:
            return
        select_target = not self._rows[name].is_checked()
        modifiers = QApplication.keyboardModifiers()
        anchor = self._last_anchor_layer
        visible_names = self._visible_layer_names()
        targets = (name,)
        if (
            (modifiers & Qt.ShiftModifier)
            and anchor is not None
            and anchor in visible_names
            and name in visible_names
        ):
            s_idx, e_idx = visible_names.index(anchor), visible_names.index(name)
            low, high = (s_idx, e_idx) if s_idx <= e_idx else (e_idx, s_idx)
            targets = visible_names[low:high + 1]
        for layer_name in targets:
            self._rows[layer_name].set_checked(select_target)
        self._last_anchor_layer = name
        self._changed()

    def _select(self, checked):
        self._last_anchor_layer = None
        for row in self._rows.values():
            row.set_checked(checked)
        self._changed()

    def _outline_changed(self, name):
        self.outline_combo.setToolTip(name)
        self._completed = ()
        self._resuming = False
        if name and self._context.ready:
            _OUTLINES[self._context.job, self._context.step] = name
        self._changed()

    def _request(self):
        ctx = self._context
        return OriginRequest(
            ctx.job, self.current_step(), self.action,
            outline=self.outline_combo.currentText() if self._geometry else "",
            layers=tuple(k for k, row in self._rows.items() if row.is_checked()),
            target=ctx.target if self.action == "copy_edit" else "",
            stages=tuple(k for k, row in self._stages.items() if row.is_checked()),
            token=self._preview.token if self._preview else "",
            completed=self._completed if self._stages else (),
        )

    def _reason(self, request):
        ctx = self._context
        if self._blocked:
            return "请刷新料号"
        if not ctx.ready or not request.step or request.step != ctx.step:
            return ctx.error_message or "请选择 Step"
        if self._geometry and not request.outline:
            return "请选择外形图层"
        if self._stages and not request.stages:
            return "请选择处理步骤"
        if self.layer_card and not request.layers:
            return "请勾选图层" if self._rows else "没有可处理的图层"
        if self.action == "copy_edit":
            if not ctx.target or ctx.target_exists or ctx.target.casefold() == ctx.step.casefold():
                return "目标单片已存在或无效，禁止覆盖"
        return ""

    def _changed(self, *_, loaded=False):
        self._preview = None
        if not loaded:
            if self._completed and self._request().stages[:len(self._completed)] != self._completed:
                self._completed = ()
            self._remember()
        self._index = 0
        self._display(None)
        req = self._request()
        reason = self._reason(req)
        if self.layer_card:
            selected_count = len(req.layers)
            self.layer_card.count.setText(f"已选 {selected_count} / {len(self._rows)}")
            active_badge = "danger" if self.action == "delete_plus_layers" else "countActive"
            repolish(self.layer_card.count, badge=active_badge if selected_count else "count")
        refreshed = bool(self._refresh_notice)
        pending_banner = self._pending_banner if loaded else None
        self._pending_banner = None
        if self.action == "copy_edit":
            self.banner.setMinimumHeight(0)
        if pending_banner and not self._refresh_notice:
            self.banner.set_banner(*pending_banner)
        else:
            self.banner.set_banner("warn", self._refresh_notice or reason)
        self._refresh_notice = ""
        if pending_banner and not reason:
            idle_status = "等待执行"
        elif pending_banner and self.action == "delete_plus_layers" and not self._rows:
            idle_status = "已清空残留+++层"
        else:
            idle_status = "" if reason else ("目标单片可创建" if req.target else "等待执行")
        self._set_busy(False, idle_status)
        if self._geometry and not reason and not refreshed:
            self._check(req)

    def _set_busy(self, busy, text):
        self.set_busy_controls(busy, self.body, self.btn_refresh, self.btn_cancel, self.btn_restart)
        self.step_combo.setEnabled(not busy and self.action != "delete_plus_layers")
        first_line = text.split("\n")[0]
        self.status_label.setToolTip(text if "\n" in text else "")
        self.status_label.setText(first_line)
        req = self._request()
        ready = not busy and not self._reason(req)
        if self.btn_restart is not None:
            self.btn_restart.setVisible(bool(self._completed) or self._progress_key in self._progress)
            self.btn_restart.setEnabled(not busy and not self._blocked)
        caption = self._verb
        if self.action == "delete_plus_layers":
            caption = f"删除 {len(req.layers)} 层"
        elif self.action == "construct_pads":
            if not self._preview or not self._preview.ok:
                caption = "检查转换结果"
            elif self._preview.count or not self._preview.added_pads:
                caption = "重新检查"
            else:
                caption = f"写回 {self._preview.added_pads} 个"
        elif self._stages and req.completed and req.completed == req.stages and self._progress_key not in self._progress:
            caption = "已完成"
            ready = False
        elif self._geometry and (not self._preview or not self._preview.ok):
            caption = "重新检查并继续" if self._completed else "重新检查"
        elif self._stages and (self._resuming or self._completed):
            caption = "继续执行"
        self.btn_ok.setEnabled(bool(ready))
        self.btn_ok.setText("处理中…" if busy else caption)

    def _display(self, result):
        if self.diagram:
            zero = self.action == "zero_point" or "zero_point" in self._request().stages
            anchor = None
            if zero and result and result.segments and not result.issues:
                anchor = ((0., 0.) if "zero_point" in result.completed else
                          (-result.dx or 0., -result.dy or 0.))
            self.diagram.display(result.segments if result else (), result.old_segments if result else (),
                                 anchor=anchor)
            self.old_legend.setVisible(bool(result and result.old_segments))
            # 窄窗只在两个坐标之间换行，轴名、读数与单位保持相邻。
            self.offset.setText(f"ΔX\u00a0{result.dx:+.6f}   ΔY\u00a0{result.dy:+.6f}\u00a0mm"
                                if anchor is not None else "")
            self._sync_stage_cards()
        if self.action == "construct_pads":
            self._sync_diff_badge(result)
        if self._geometry or self.action == "construct_pads":
            self._show_issue(result)

    def _show_issue(self, result):
        n = len(result.points) if result and (not self._geometry or result.token) else 0
        self._index %= max(1, n)
        if self.diagram:
            self.diagram.marker = result.points[self._index] if n else None
            self.diagram.update()
        text = ""
        if result and self._index < len(result.issues):
            text = result.issues[self._index]
        elif n:
            x, y = result.points[self._index]
            text = f"X {x:.4f}   Y {y:.4f}"
        self.issue.setText(text)
        self.issue.setVisible(bool(text))
        self.position.setText(f"定位 {self._index + 1}/{n}" if n else "定位")
        self.position.setVisible(bool(n))
        self.previous.setVisible(n > 1)
        self.next.setVisible(n > 1)

    def _locate(self, delta):
        if self._busy or not self._preview or not self._preview.points:
            return
        if self._geometry and not self._preview.token:
            return
        self._index += delta
        self._show_issue(self._preview)
        request = replace(self._request(), index=self._index)

        def located(result):
            if self._geometry and not result.ok:
                self._preview = None
                self._display(None)
            self._set_busy(False, result.message)
            if result.stale:
                self._stale(result)
            elif not result.ok:
                self.banner.set_banner("danger", result.message)

        self.exec_service("定位中…", lambda: self._service.locate(request), located)

    def _execute(self):
        req = self._request()
        if self._busy or self._reason(req):
            return
        if (not self._preview or not self._preview.ok
                or (self.action == "construct_pads" and (self._preview.count or not self._preview.added_pads))):
            self._check(req, immediate=self.action in ("copy_edit", "delete_plus_layers"))
        else:
            self._write(req)

    def _check(self, req, immediate=False):
        if self._geometry:
            req = replace(req, token="")

        def checked(result):
            if result.stale:
                self._stale(result)
                return
            self._completed = result.completed
            self._preview = result
            self._index = 0
            status = "已核对当前数据" if result.ok else "等待重新检查"
            if self._stages:
                pending = req.stages[len(self._completed):]
                if result.ok and not pending:
                    self._progress.pop(self._progress_key, None)
                    status = "已完成"
                elif self._progress_key in self._progress or not result.ok or result.issues:
                    self._remember()
                if self._resuming and pending:
                    status = f"已恢复上次进度 · 待执行{_TITLES[pending[0]][0]}"
            self._display(result)
            self._set_busy(False, status)
            if immediate and result.ok:
                self._write(self._request())
                return
            level = "warn" if result.requires_confirmation or result.issues else "info"
            self.banner.set_banner(level if result.ok else "danger", result.message)

        self.exec_service("正在检查…", lambda: self._service.preview(req), checked)

    def _write(self, req):
        needs_confirmation = self._preview.requires_confirmation or self.action == "delete_plus_layers"
        if needs_confirmation:
            is_delete = self.action == "delete_plus_layers"
            if is_delete:
                detail = (f"将从整个料号删除 {len(req.layers)} 层，不可撤销。\n"
                          + "、".join(req.layers))
            else:
                detail = self._preview.message + "\n确认执行此操作？"
            if not show_confirm_dialog(
                self,
                "确认删除+++层" if is_delete else _TITLES[self.action][0],
                f"{req.job} / {req.step}\n{detail}",
                confirm_text="确认删除" if is_delete else "确认继续",
                cancel_text="取消",
                tone="danger" if is_delete else "warn",
            ):
                return
        request = replace(req, confirmed=needs_confirmation)
        if self._stages:
            self._remember()
            self._preview = None
        self.exec_service("执行中…", lambda: self._service.run(request), self._finished)

    def _stale(self, result):
        self._set_busy(False, result.message)
        self._refresh_notice = result.message or "数据已变化，请重新确认"
        self._load()

    def _finished(self, result):
        if result.stale:
            self._stale(result)
            return
        self._index = 0
        self._preview = result if not result.ok else None
        self._completed = result.completed if self._stages else ()
        if self._stages:
            if result.ok:
                self._progress.pop(self._progress_key, None)
                self._resuming = False
            else:
                self._remember()
        self._display(result)
        if result.ok and self.action == "construct_pads":
            self.diff.setText(f"已写回 {result.added_pads} 个 PAD")
            repolish(self.diff, badge="board")
        if result.ok and self.action == "delete_plus_layers":
            self._blocked = False
            msg = result.message or "已删除所选图层"
            self._pending_banner = ("success", msg)
            self.banner.set_banner("success", msg)
            self.reload_step_context("", "正在刷新图层列表…", self._populate)
            return
        self._blocked = self.action == "copy_edit"
        copy_mismatch = self.action == "copy_edit" and not result.ok and bool(result.issues)
        status = "已完成" if result.ok else "请检查提示后再试"
        if self._blocked:
            status = "请核对差异，勿重复创建" if copy_mismatch else "请刷新料号后再操作"
        self._set_busy(False, status)
        if self._blocked:
            self.body.setEnabled(False)
        level = "success" if result.ok else "danger"
        self.banner.set_banner("warn" if copy_mismatch else level, result.message)
        if copy_mismatch:
            margins = self.layout().contentsMargins()
            width = self.minimumWidth() - margins.left() - margins.right()
            self.banner.setMinimumHeight(self.banner.heightForWidth(width))
