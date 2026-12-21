"""原稿处理工具。预览令牌与当前选择绑定，修改选择后必须重新检查。"""
from __future__ import annotations

from dataclasses import replace

from PyQt5.QtCore import Qt, QSignalBlocker, QSize
from PyQt5.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QLayout,
    QPushButton, QSizePolicy, QVBoxLayout,
)

from xytd_cam.modules.origin_common import copper_layers, plus_layers
from .base_dialog import (
    BaseToolDialog, LayerSelectCard, LayerSelectRow, StatusBanner, ToggleOptionRow,
    make_help_badge, progress_key, show_confirm_dialog, tool_progress,
)
from .contracts import OriginRequest
from .origin_diagram import OriginDiagram
from .tokens import SPACING, module_version

_TITLES = {
    "prepare_origin": ("一键整理原稿", "执行整理"),
    "zero_point": ("图形归零点", "执行归零"),
    "tidy_outline": ("整理外形", "执行整理"),
    "build_profile": ("建立 Profile", "建立 Profile"),
    "construct_pads": ("线路焊盘转 PAD", "写回焊盘"),
    "delete_plus_layers": ("删除+++层", "删除"),
    "copy_edit": ("拷贝单片", "创建单片"),
}
_STAGES = ("tidy_outline", "zero_point", "build_profile")
_OUTLINES = {}


def _label(text, role="secondary", badge=""):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setProperty("badge" if badge else "role", badge or role)
    return label


def _button(text, handler):
    button = QPushButton(text)
    button.setProperty("variant", "pill")
    button.setAutoDefault(False)
    button.setCursor(Qt.PointingHandCursor)
    button.clicked.connect(handler)
    return button


def _card(parent):
    frame = QFrame(parent)
    frame.setProperty("card", True)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(*([SPACING.md] * 4))
    layout.setSpacing(SPACING.sm)
    return frame, layout


def _heading(text, help_text, warn=False):
    top = QHBoxLayout()
    top.setSpacing(SPACING.sm)
    top.addWidget(_label(text, "sectionTitle"))
    top.addWidget(make_help_badge(help_text))
    top.addStretch()
    if warn:
        top.addWidget(_label("不可撤销", badge="warn"))
    return top


class OriginWindow(BaseToolDialog):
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
        self.layer_card = self.outline_combo = self.diagram = None

        root = QVBoxLayout(self)
        root.setSizeConstraint(QLayout.SetMinimumSize)
        root.setContentsMargins(*([SPACING.md] * 4))
        root.setSpacing(SPACING.md)
        header, self.step_combo = self._build_header_card(
            title, "原稿处理", ctx.job, step=ctx.step, steps=ctx.steps,
            on_step_changed=self._load, on_refresh=lambda: self._load(""),
        )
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

    def _build_geometry(self, row):
        card, layout = _card(self.body)
        row.addWidget(card, 6)
        hint = "按真实坐标等比显示，尺寸为叠加范围。实线为外形，虚线为已有 Profile。"
        if self.action in ("prepare_origin", "zero_point"):
            hint += "\n归零时，十字标记外框最低处的最左点。该点左侧的图形归零后 X 为负值。"
        heading = _heading("轮廓预览", hint)
        layout.addLayout(heading)
        legend = QHBoxLayout()
        legend.addWidget(_label("━ 外形", badge="brand"))
        self.old_legend = _label("┄ 原 Profile", badge="warn")
        legend.addWidget(self.old_legend)
        legend.addStretch()
        layout.addLayout(legend)
        self.diagram = OriginDiagram(card)
        layout.addWidget(self.diagram, 1)
        self.offset = _label("", "mono")
        self.offset.setWordWrap(True)
        layout.addWidget(self.offset)

        controls, layout = _card(self.body)
        row.addWidget(controls, 5)
        help_text = "默认使用 GKO，可指定其他图层。同一料号、Step 共享选择。"
        if self.action in ("prepare_origin", "zero_point", "build_profile"):
            help_text += "\n有多个外框时，请在该层选中一个完整的独立闭合外框。"
        layout.addLayout(_heading("外形图层", help_text, True))
        self.outline_combo = QComboBox()
        self.outline_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.outline_combo.currentTextChanged.connect(self._outline_changed)
        layout.addWidget(self.outline_combo)
        if self.action == "prepare_origin":
            for stage in _STAGES:
                toggle = ToggleOptionRow(_TITLES[stage][0], checked=True, on_change=self._changed)
                self._stages[stage] = toggle
                layout.addWidget(toggle)
        else:
            text = {
                "zero_point": "以闭合外框最底边的左端点归零，同步移动全部图层和已有 Profile，允许负 X。",
                "tidy_outline": "外形线宽统一为 r1，检查缺口、孤立线及交叉。",
                "build_profile": "只取外围闭合轮廓，保留内部镂空图形。",
            }[self.action]
            description = _label(text)
            description.setWordWrap(True)
            layout.addWidget(description)
        layout.addStretch()
        self._build_issues(layout)

    def _build_layers(self, row):
        delete = self.action == "delete_plus_layers"
        self.layer_card = LayerSelectCard(
            self.body, "待删除图层" if delete else "线路图层",
            (("全选", lambda: self._select(True)), ("清空", lambda: self._select(False))),
            enable_search=True, empty="没有匹配图层",
            help_text=("仅列出以恰好三个加号结尾的图层。删除将影响整个料号。"
                       if delete else "默认选择顶层和底层，可勾选内层。筛选不改变已选范围。"),
            warning="删除影响整个料号。" if delete else "写回会修改所选图层。",
        )
        row.addWidget(self.layer_card, 6)
        if delete:
            self.layer_card.insert_hint(_label("删除范围 · 整个料号"))
        else:
            info, layout = _card(self.body)
            row.addWidget(info, 5)
            layout.addLayout(_heading("铜面对比", "铜面比较容差 0.03 mil，差异为零时可写回。"))
            self.diff = _label("等待检查", badge="count")
            layout.addWidget(self.diff, 0, Qt.AlignLeft)
            instruction = _label("先检查转换结果，再决定是否写回。")
            instruction.setWordWrap(True)
            layout.addWidget(instruction)
            layout.addStretch()
            self._build_issues(layout)

    def _build_copy(self, row):
        card, layout = _card(self.body)
        row.addWidget(card)
        layout.addLayout(_heading("复制方向", "按当前单片命名习惯创建并打开，已有单片禁止覆盖。"))
        flow = QHBoxLayout()
        self.source, self.destination = _label("", badge="count"), _label("", badge="brand")
        for title, label in (("源 Step", self.source), ("目标单片", self.destination)):
            if label is self.destination:
                flow.addWidget(_label("→", "pageTitle"))
            column = QVBoxLayout()
            column.setSpacing(SPACING.sm)
            column.addWidget(_label(title), 0, Qt.AlignHCenter)
            label.setAlignment(Qt.AlignCenter)
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            label.setMinimumHeight(36)
            column.addWidget(label)
            flow.addLayout(column, 1)
        layout.addLayout(flow)

    def _build_issues(self, layout):
        self.issue = _label("")
        self.issue.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout.addWidget(self.issue)
        bar = QHBoxLayout()
        bar.setSpacing(SPACING.sm)
        self.previous = _button("上一处", lambda: self._locate(-1))
        self.position = _button("定位", lambda: self._locate(0))
        self.next = _button("下一处", lambda: self._locate(1))
        for item in (self.previous, self.position, self.next):
            bar.addWidget(item)
        layout.addLayout(bar)

    def _load(self, step=""):
        if not self._busy:
            self._blocked = True
            self._preview = None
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
        job = f"JOB: {ctx.job.upper() or '—'}"
        self._header_job_badge.setTextFormat(Qt.PlainText)
        self._header_job_badge.setToolTip(job)
        self._header_job_badge.setText(
            self._header_job_badge.fontMetrics().elidedText(job, Qt.ElideMiddle, 140))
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
                field.setToolTip(name)
                field.setText(field.fontMetrics().elidedText(name or "—", Qt.ElideMiddle, 180))
        self._changed(loaded=True)

    def _toggle(self, name):
        row = self._rows[name]
        row.set_checked(not row.is_checked())
        self._changed()

    def _select(self, checked):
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
            self.layer_card.count.setText(f"已选 {len(req.layers)} / {len(self._rows)}")
        refreshed = bool(self._refresh_notice)
        self.banner.set_banner("warn", self._refresh_notice or reason)
        self._refresh_notice = ""
        self._set_busy(False, "" if reason else ("目标单片可创建" if req.target else "等待执行"))
        if self._geometry and not reason and not refreshed:
            self._check(req)

    def _set_busy(self, busy, text):
        self.set_busy_controls(busy, self.body, self.btn_refresh, self.btn_cancel, self.btn_restart)
        self.step_combo.setEnabled(not busy and self.action != "delete_plus_layers")
        self.status_label.setToolTip(text)
        self.status_label.setText(self.status_label.fontMetrics().elidedText(
            text.split("\n")[0], Qt.ElideRight, max(180, self.width() - 300)))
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
            for stage, toggle in self._stages.items():
                done = stage in self._completed
                toggle.set_enabled(not done)
                toggle.set_checked(done or toggle.is_checked())
                toggle.setToolTip("已完成" if done else "")
                toggle._title.setText(_TITLES[stage][0] + ("  ✓ 已完成" if done else ""))
        if self.action == "construct_pads":
            if result and result.ok and result.added_pads:
                self.diff.setText(f"新增 {result.added_pads} 个 PAD · 差异 {result.count} 处")
            elif result and result.ok and not result.count:
                self.diff.setText("无新增 PAD")
            else:
                self.diff.setText("等待检查")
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
        self.issue.setToolTip(text)
        self.issue.setText(self.issue.fontMetrics().elidedText(text, Qt.ElideRight, 232))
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
            if self.action == "delete_plus_layers":
                detail = (f"将从整个料号删除 {len(req.layers)} 层，不可撤销。\n"
                          + "、".join(req.layers))
            else:
                detail = self._preview.message + "\n确认执行此操作？"
            if not show_confirm_dialog(
                self,
                _TITLES[self.action][0],
                f"{req.job} / {req.step}\n{detail}",
                confirm_text="确认继续",
                cancel_text="取消",
                tone="warn",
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
        self._blocked = self.action in ("copy_edit", "delete_plus_layers")
        self._set_busy(False, "请刷新料号后再操作" if self._blocked else
                       ("已完成" if result.ok else "请检查提示后再试"))
        if self._blocked:
            self.body.setEnabled(False)
        self.banner.set_banner("success" if result.ok else "danger", result.message)

    def on_theme_changed(self, _theme):
        if self.diagram:
            self.diagram.update()
