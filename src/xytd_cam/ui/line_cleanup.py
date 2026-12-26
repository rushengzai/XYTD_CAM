"""线检在关窗后仍需读完 RPC 回执，才能释放结果和本次通信文件。"""

import logging
import threading


class LineCleanupThread(threading.Thread):
    """在工作台退出和下一次打开线检时，只等待已启动的线检收尾。"""

    def run(self) -> None:
        try:
            super().run()
        except Exception:
            logging.getLogger(__name__).warning("线检收尾未确认完成：%s", self.name, exc_info=True)


def wait_for_line_cleanup() -> None:
    # 只在后台加载或 Qt 事件循环结束后调用，不能阻塞 closeEvent。
    for worker in threading.enumerate():
        if isinstance(worker, LineCleanupThread) and worker is not threading.current_thread():
            worker.join()
