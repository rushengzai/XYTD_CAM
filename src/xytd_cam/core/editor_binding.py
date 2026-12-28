"""同一 get 进程内核对编辑窗的存续。关页后两路 display_get_conf 都可能返回旧 Step。"""

from __future__ import annotations

from contextlib import contextmanager

from .genesis_instance import GenesisInstance
from .genesis_windows import EditorWindows, editor_windows

Page = tuple[str, str]


class EditorChanged(RuntimeError):
    """派发脚本前无法核实当前实例或编辑页。"""


class EditorBinding:
    """工作台各窗口共享代次。只用窗口消失作反证，不按标题顺序猜测哪一页是活动页。"""

    def __init__(self):
        self.epoch = 0
        self._instance: GenesisInstance | None = None
        self._host: tuple[int, int, int] | None = None
        self._handles: frozenset[int] = frozenset()
        self._pages: dict[Page, frozenset[int]] = {}
        self._confirmed: set[Page] = set()
        self._pending: list[Page] | None = None
        self._lost: set[Page] = set()
        self._unsupported = self._idle = False
        self._other_jobs = frozenset()

    @contextmanager
    def explicit_job(self, job, jobs):
        previous = self._other_jobs
        self._other_jobs = frozenset(name.casefold() for name in jobs if name.casefold() != job.casefold())
        try:
            yield
        finally:
            self._other_jobs = previous

    def _invalidate(self, gone: frozenset[int]) -> None:
        self.epoch += 1
        # 原来只有一窗时，其后额外打开又关闭的其他页不能使原页永久失效。
        for key, candidates in list(self._pages.items()):
            if candidates & gone:
                self._lost.add(key)
                self._confirmed.discard(key)
                del self._pages[key]

    @contextmanager
    def defer_binding(self):
        """只读加载期间继续跟踪失窗，仅在两路核对成功后记住最终回显。"""
        if self._pending is not None:
            raise RuntimeError("已有编辑页正在核对。")
        self._pending = []
        try:
            yield
            if self._pending:
                self._confirmed.add(self._pending[-1])
        finally:
            self._pending = None

    def _observe(self, instance: GenesisInstance) -> EditorWindows | None:
        try:
            view = editor_windows(instance)
        except RuntimeError as exc:
            self.epoch += 1
            raise EditorChanged(str(exc)) from exc
        if view is None and self._host is not None:
            self.epoch += 1
            raise EditorChanged("无法再次核实 Genesis 图形窗口，请还原编辑页后刷新。")
        return view

    def check(self, instance: GenesisInstance, *, fresh: bool = False, begin: bool = False) -> None:
        self._idle = False
        if self._instance != instance:
            if self._instance is not None and not fresh:
                raise EditorChanged("Genesis 实例已变化，请刷新后重新确认。")
            self._instance, self._host = instance, None
            self._invalidate(self._handles)
            self._handles = frozenset()
            self._unsupported = False
            self._pages.clear()
            self._confirmed.clear()
            self._lost.clear()
        view = self._observe(instance)
        if view is None:  # 未使用本地 Xmanager 的宿主仍核对进程、会话和两路当前页。
            self._unsupported = True
            return
        replaced = self._unsupported or (self._host is not None and self._host != view.host)
        if self._unsupported:
            self._lost.update(self._pages)
            self._pages.clear()
            self._confirmed.clear()
            self._unsupported = False
        previous = self._handles
        # 最小化后标题可能消失，不能把一个不认识的图标当成新编辑页。
        live = view.editors | (previous & view.iconic if not replaced else frozenset())
        gone = previous if replaced else previous - live
        self._host, self._handles = view.host, live
        # 正常的钻带清孔可打开子页。两次调用之间只增加窗口时仍须重新核对当前页，
        # 核页途中和最终派发前出现的增窗一律拒绝。
        if gone or replaced or ((not begin or self._pending) and previous and live - previous):
            self._invalidate(gone)
            if not fresh:
                raise EditorChanged("Genesis 编辑窗口已变化，请核对当前页，刷新后重新确认。")
        if not live:
            self._idle = fresh and begin and not view.iconic and not replaced
            raise EditorChanged("没有可核实的 Genesis 编辑窗口，请打开目标页后刷新。")
        blocked = (live & view.iconic) | view.editor_icons
        if self._other_jobs and view.editors - view.iconic:
            # 须另有展开的编辑窗。只排除明确属于其他已开工单的图标，不能据此确定目标。
            blocked = blocked.difference(h for h, name in view.icon_jobs if name.casefold() in self._other_jobs)
        if blocked:
            # 现场关页成功后还可能残留最小化外壳。保留旧窗口记录，恢复前禁止派发。
            self.epoch += 1
            raise EditorChanged("Genesis 编辑窗口已最小化，请还原窗口并核对当前页后刷新。")

    def require_not_lost(self, job: str, step: str) -> None:
        key = job.casefold(), step.casefold()
        if key in self._lost:
            raise EditorChanged(
                f"Genesis 仍回报可能已关闭的 Step「{step}」。请核对图形页，切到其他有效 Step 刷新，"
                "如需重开同名页，请妥善处理未保存工作，关闭工单后先刷新一次，再打开目标页。"
            )

    def discard_pending(self) -> None:
        """回显有分歧时仍保留失窗证据，不把来页记作已确认页。"""
        if self._pending is None:
            raise EditorChanged("未在本次操作中核对编辑页，请刷新。")
        self._pending.clear()

    def bind(self, job: str, step: str) -> None:
        self.require_not_lost(job, step)
        key = job.casefold(), step.casefold()
        if len(self._handles) == 1 and any(k != key and self._pages[k] == self._handles for k in self._confirmed):
            self.epoch += 1
            raise EditorChanged(f"Step「{step}」与唯一编辑窗口的上次回显不一致，请核对实际编辑页后刷新。")
        # 失败后仍保留失窗反证。只有通过核对的回显才能约束同一窗口下一次加载。
        self._pages.setdefault(key, self._handles)
        if self._pending is None:
            self._confirmed.add(key)
        else:
            self._pending.append(key)

    @property
    def tracked(self) -> bool:
        return self._host is not None

    def revoke(self, job: str, step: str) -> None:
        self.epoch += 1
        key = job.casefold(), step.casefold()
        if key not in self._confirmed:
            self._lost.add(key)

    @property
    def needs_idle_check(self) -> bool:
        return self._idle and bool(self._lost)

    def confirm_idle(self, instance: GenesisInstance) -> None:
        """仅在同一宿主的无工单回执前后都没有编辑页时，解除同名重开的限制。"""
        if self._instance == instance and self.needs_idle_check:
            self._idle = False
            view = self._observe(instance)
            if view and self._host == view.host and not (view.editors or view.iconic):
                self.epoch += 1
                self._lost.clear()
