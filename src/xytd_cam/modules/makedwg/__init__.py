"""单体图与贴片图算法。兼容旧服务导入，离线预览不加载 Genesis。"""


def __getattr__(name):
    if name.startswith("__"):
        raise AttributeError(name)
    from .. import makedwg_service

    return getattr(makedwg_service, name)
