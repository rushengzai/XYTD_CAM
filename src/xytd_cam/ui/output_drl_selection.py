"""钻带图层分组展示与按 Step 只读选层。"""

from __future__ import annotations

from dataclasses import replace

from xytd_cam.modules.drl.selection import board_drill_names

from xytd_cam.contracts import LayerMeta


def _display_group(layer: LayerMeta) -> int:
    """只改变列表展示次序，请求和文件预览始终按原矩阵顺序。"""
    return {"board": 0, "misc": 1}.get(layer.context.strip().casefold(), 2)


def _main(name: str) -> bool:
    return name.casefold() == "f01"


class _DrlSelection:
    def _drill_badge(self, layer: LayerMeta) -> tuple[str, str]:
        group = _display_group(layer)
        if group == 1:
            return "资料层", "signal"
        if group == 2:
            return "归属未知", "warn"
        if layer.name in self._empty_drill_layers:
            return "本步无加工", "warn"
        return ("板层·主钻" if _main(layer.name) else "板层"), "board"

    def _drill_tooltip(self, layer: LayerMeta) -> str:
        if layer.name in self._empty_drill_layers:
            return f"板层（board）· {self.current_step()} 无加工。手动勾选仍需通过导出预检。"
        if _display_group(layer) == 1:
            return "资料层（misc）仅供手选，请核对是否需要加工。"
        if _display_group(layer) == 2:
            return f"归属未知（{layer.context or '未设置'}），请核对后手选。"
        return "板层（board）"

    def _selection_locked(self) -> bool:
        return self._busy or self._refreshing or self._confirming or self._closed

    def _invalidate_selection(self) -> None:
        self._selection_step = self.current_step()
        self._selected.difference_update(self._automatic)
        self._automatic.clear()
        self._board_layers = ()
        self._auto_excluded.clear()
        self._empty_drill_layers.clear()
        self._rebuild_layer_list()
        self._update_filename_preview()

    def _selection_hint(self, text: str) -> None:
        if not self._hold and not self._review_message:
            self.status_label.setText(text)
            self.status_label.setToolTip(text)

    def _show_manual_hint(self) -> None:
        if self._selected & self._empty_drill_layers:
            self._selection_hint("已选本步无加工层，可取消勾选。")
            return
        groups = {_display_group(layer) for layer in self._layers if layer.name in self._selected}
        labels = [text for group, text in ((1, "资料层"), (2, "归属未知层")) if group in groups]
        if labels:
            self._selection_hint(f"已选{'、'.join(labels)}，请核对用途。")

    def _select_main_drill(self) -> None:
        if self._selection_locked() or self._hold:
            return
        names = [name for name in board_drill_names(self._layers) if _main(name)]
        if len(names) != 1:
            self._clear_selection()
            self._selection_hint("未找到唯一的 f01 板层，请手动核对。")
            return
        self.search_input.clear()
        self._apply_selection(lambda layer: layer.name == names[0])
        self._automatic = self._selected.copy()
        self._board_layers = board_drill_names(self._layers)

    def _select_drill_layers(self) -> None:
        if self._selection_locked() or self._hold:
            return
        self._clear_selection()
        self._invalidate_selection()
        self.search_input.clear()
        board = board_drill_names(self._layers)
        if not board or not self.current_step():
            self._selection_hint("请核对当前 Step 及板层钻孔。")
            return
        secondary = {name for name in board if not _main(name)}
        if not secondary:
            self._apply_selection(lambda layer: layer.name in board)
            self._automatic = self._selected.copy()
            self._board_layers = board
            return

        request = replace(self._export_request(), layers=board)
        conflict = self._step_conflict()
        context = self._context
        self._probing = True
        self._set_busy(True, f"正在核对 {request.step} 板层钻孔…")

        def failed(exc: Exception) -> None:
            if self._closed:
                return
            self._probing = False
            self._hold = "本步板层查询失败，请核对现场后刷新。"
            self._set_busy(False, f"选层失败\n{exc}")

        def selected(empty: tuple[str, ...]) -> None:
            if self._closed:
                return
            if (context is not self._context or self.current_step() != request.step
                    or conflict is not self._step_conflict()):
                failed(ValueError("工单或 Step 已变化。"))
                return
            if (not isinstance(empty, tuple) or not all(isinstance(n, str) and n in secondary for n in empty)
                    or len(set(empty)) != len(empty)):
                failed(ValueError("无加工层清单与本步副钻层不符。"))
                return
            self._empty_drill_layers = set(empty)
            self._auto_excluded = set(empty)
            self._board_layers = board
            self._selected = set(board).difference(empty)
            self._automatic = self._selected.copy()
            self._rebuild_layer_list()
            self._update_filename_preview()
            self._probing = False
            summary = f"已排除 {len(empty)} 个在 {request.step} 无加工的副钻层" if empty else ""
            if not self._selected:
                summary = f"{request.step} 的板层钻孔均无加工"
            self._set_busy(False, summary)
            if empty:
                self.status_label.setToolTip(f"{request.step} 无加工的副钻层：{'、'.join(empty)}")

        self.run_async(lambda: self._service.empty_drill_layers(request), on_success=selected, on_error=failed)
