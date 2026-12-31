"""工作台与换肤预览共用的阶段导航和原稿单步布局。"""

from xytd_cam.modules.dock import GROUP_ORDER


STAGE_ICONS = ("stage_origin", "stage_edit", "stage_drill", "stage_set", "stage_pnl", "stage_export")
GROUP_ICONS = dict(zip(GROUP_ORDER, STAGE_ICONS, strict=True))
GROUP_LABELS = dict(zip(GROUP_ORDER, ("原稿", "单片", "钻孔", "SET", "PNL", "导出"), strict=True))
ORIGIN_SINGLES = ("tidy_outline", "zero_point", "build_profile")
