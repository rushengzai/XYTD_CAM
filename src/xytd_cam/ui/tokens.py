"""全局 UI Design Token 与 PyQt5 浅色清爽工作台 QSS 规范（单一真源）。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Colors:
    bg_canvas: str = "#F4F6F9"
    bg_surface: str = "#FFFFFF"
    bg_subtle: str = "#EEF2F6"
    bg_hover: str = "#F0F6FF"
    bg_selected: str = "#E6F4FF"
    border: str = "#E2E8F0"
    border_strong: str = "#CBD5E1"
    brand_primary: str = "#1677FF"
    brand_hover: str = "#0958D9"
    brand_pressed: str = "#003EB3"
    brand_accent: str = "#16A34A"
    text_primary: str = "#1E293B"
    text_secondary: str = "#475569"
    text_muted: str = "#94A3B8"
    status_success_bg: str = "#DCFCE7"
    status_success_fg: str = "#15803D"
    status_info_bg: str = "#E0F2FE"
    status_info_fg: str = "#0369A1"
    status_warn_bg: str = "#FEF3C7"
    status_warn_fg: str = "#B45309"
    status_purple_bg: str = "#F3E8FF"
    status_purple_fg: str = "#7E22CE"
    status_danger_bg: str = "#FEE2E2"
    status_danger_fg: str = "#B91C1C"


@dataclass(frozen=True)
class Radii:
    card: int = 10
    control: int = 6
    badge: int = 4
    pill: int = 999


@dataclass(frozen=True)
class Spacing:
    xs: int = 4
    sm: int = 8
    md: int = 12
    lg: int = 16


@dataclass(frozen=True)
class Fonts:
    ui: str = "Microsoft YaHei UI"
    mono: str = "Consolas"
    brand_size: int = 14
    title_size: int = 16
    section_size: int = 13
    body_size: int = 13
    small_size: int = 12


COLORS = Colors()
RADII = Radii()
SPACING = Spacing()
FONTS = Fonts()

BRAND_NAME = "鑫盈通达工程自动化"
BRAND_SHORT = "鑫盈通达 CAM"
APP_TITLE_DOCK = "鑫盈通达 CAM 工作台"
APP_TITLE_MAKEDWG = "跑单体图"
APP_VERSION = "V1.10"
RECORDER_VERSION = "V1.1"
MODULE_VERSIONS = {
    "makedwg": "V1.4",
    "output_tgz": "V1.0",
    "output_dxf": "V1.1",
    "output_gerber": "V1.1",
    "output_drl": "V1.1",
    "fengbian_2l": "V1.0",
    "fengbian_4l": "V1.0",
    "align_frame": "V1.3",
    "add_mark_smt": "V1.2",
    "stretch_edge": "V1.0",
    "endhole": "V1.0",
}


def module_version(tool_id: str) -> str:
    """返回指定业务模块的独立版本号，未登记时回退到套件总版本。"""
    return MODULE_VERSIONS.get(tool_id, APP_VERSION)


def build_app_stylesheet(scale: float = 1.0) -> str:
    """生成全局浅色工业工作台 QSS，所有色彩、圆角、字号均源自 Token 并支持按屏微调缩放。"""
    c = COLORS
    r = RADII
    f = FONTS

    def px(value: int) -> int:
        return max(1, int(round(value * scale)))

    brand_px = px(f.brand_size)
    title_px = px(f.title_size)
    section_px = px(f.section_size)
    body_px = px(f.body_size)
    small_px = px(f.small_size)
    icon_px = px(13)
    return f"""
    QWidget {{
        font-family: "{f.ui}", "Segoe UI", sans-serif;
        font-size: {body_px}px;
        color: {c.text_primary};
    }}
    QDialog, QMainWindow, QWidget[canvas="true"] {{
        background-color: {c.bg_canvas};
    }}
    QFrame[card="true"] {{
        background-color: {c.bg_surface};
        border: 1px solid {c.border};
        border-radius: {r.card}px;
    }}
    QFrame[dockShell="true"] {{
        background-color: {c.bg_canvas};
        border: 1px solid {c.border_strong};
        border-radius: {r.card}px;
    }}
    QFrame[ruleBox="true"] {{
        background-color: {c.bg_canvas};
        border: 1px solid {c.border};
        border-radius: {r.control}px;
    }}
    QLabel[role="brandTitle"] {{
        font-size: {brand_px}px;
        font-weight: 700;
        color: {c.text_primary};
    }}
    QLabel[role="pageTitle"] {{
        font-size: {title_px}px;
        font-weight: 700;
        color: {c.text_primary};
    }}
    QLabel[role="sectionTitle"] {{
        font-size: {section_px}px;
        font-weight: 700;
        color: {c.text_primary};
    }}
    QLabel[role="muted"] {{
        font-size: {small_px}px;
        color: {c.text_muted};
    }}
    QLabel[role="secondary"] {{
        font-size: {small_px}px;
        color: {c.text_secondary};
    }}
    QLabel[role="mono"] {{
        font-family: "{f.mono}", monospace;
        font-size: {body_px}px;
        color: {c.text_primary};
    }}
    QLabel[badge="brand"] {{
        background-color: {c.bg_selected};
        color: {c.brand_primary};
        border: 1px solid #BAE0FF;
        border-radius: {r.badge}px;
        padding: 2px 7px;
        font-family: "{f.mono}", monospace;
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QLabel[badge="board"] {{
        background-color: {c.status_success_bg};
        color: {c.status_success_fg};
        border-radius: {r.badge}px;
        padding: 2px 7px;
        font-size: {small_px}px;
    }}
    QLabel[badge="signal"] {{
        background-color: {c.status_info_bg};
        color: {c.status_info_fg};
        border-radius: {r.badge}px;
        padding: 2px 7px;
        font-size: {small_px}px;
    }}
    QLabel[badge="mask"] {{
        background-color: {c.status_warn_bg};
        color: {c.status_warn_fg};
        border-radius: {r.badge}px;
        padding: 2px 7px;
        font-size: {small_px}px;
    }}
    QLabel[badge="mirror"] {{
        background-color: {c.status_purple_bg};
        color: {c.status_purple_fg};
        border-radius: {r.badge}px;
        padding: 2px 7px;
        font-size: {small_px}px;
    }}
    QLabel[badge="neutral"] {{
        background-color: {c.bg_subtle};
        color: {c.text_secondary};
        border-radius: {r.badge}px;
        padding: 2px 7px;
        font-size: {small_px}px;
    }}
    QLabel[badge="planned"] {{
        background-color: {c.bg_subtle};
        color: {c.text_muted};
        border-radius: {r.badge}px;
        padding: 2px 7px;
        font-size: {small_px}px;
    }}
    QLineEdit, QComboBox, QDoubleSpinBox {{
        background-color: {c.bg_surface};
        border: 1px solid {c.border};
        border-radius: {r.control}px;
        padding: 6px 9px;
        color: {c.text_primary};
        selection-background-color: {c.brand_primary};
    }}
    QLineEdit:hover, QComboBox:hover, QDoubleSpinBox:hover {{
        border-color: {c.border_strong};
    }}
    QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus {{
        border-color: {c.brand_primary};
    }}
    QComboBox::drop-down {{
        border: none;
        width: 22px;
    }}
    QComboBox QAbstractItemView {{
        background-color: {c.bg_surface};
        border: 1px solid {c.border_strong};
        selection-background-color: {c.bg_selected};
        selection-color: {c.brand_primary};
        outline: none;
    }}
    QPushButton {{
        background-color: {c.bg_surface};
        border: 1px solid {c.border_strong};
        border-radius: {r.control}px;
        padding: 7px 14px;
        color: {c.text_primary};
        font-weight: 500;
    }}
    QPushButton:hover {{
        background-color: {c.bg_hover};
        border-color: {c.brand_primary};
        color: {c.brand_primary};
    }}
    QPushButton:pressed {{
        background-color: {c.bg_selected};
    }}
    QPushButton:disabled {{
        background-color: {c.bg_subtle};
        border-color: {c.border};
        color: {c.text_muted};
    }}
    QPushButton[variant="primary"] {{
        background-color: {c.brand_primary};
        border: 1px solid {c.brand_primary};
        color: #FFFFFF;
        font-weight: 600;
        padding: 8px 18px;
    }}
    QPushButton[variant="primary"]:hover {{
        background-color: {c.brand_hover};
        border-color: {c.brand_hover};
        color: #FFFFFF;
    }}
    QPushButton[variant="primary"]:pressed {{
        background-color: {c.brand_pressed};
        border-color: {c.brand_pressed};
    }}
    QPushButton[variant="primary"]:disabled {{
        background-color: #93C5FD;
        border-color: #93C5FD;
        color: #FFFFFF;
    }}
    QPushButton[variant="ghost"] {{
        background-color: transparent;
        border: 1px solid transparent;
        color: {c.text_secondary};
        padding: 5px 10px;
    }}
    QPushButton[variant="ghost"]:hover {{
        background-color: {c.bg_subtle};
        color: {c.text_primary};
    }}
    QPushButton[variant="icon"] {{
        background-color: transparent;
        border: 1px solid transparent;
        border-radius: {r.control}px;
        color: {c.text_secondary};
        padding: 0px;
        font-size: {icon_px}px;
    }}
    QPushButton[variant="icon"]:hover {{
        background-color: {c.bg_subtle};
        color: {c.text_primary};
    }}
    QPushButton[variant="icon"][checked="true"],
    QPushButton[variant="pin"]:checked {{
        background-color: {c.bg_selected};
        border: 1px solid #91CAFF;
        color: {c.brand_primary};
    }}
    QPushButton[variant="pin"] {{
        background-color: {c.bg_subtle};
        border: 1px solid {c.border};
        border-radius: {r.control}px;
        color: {c.text_secondary};
        padding: 5px 10px;
        font-size: {small_px}px;
    }}
    QPushButton[variant="pin"]:hover {{
        border-color: {c.brand_primary};
        color: {c.brand_primary};
    }}
    QPushButton[variant="groupHeader"] {{
        background-color: transparent;
        border: none;
        border-radius: {r.control}px;
        color: {c.text_secondary};
        font-size: {small_px}px;
        font-weight: 700;
        text-align: left;
        padding: 5px 6px;
    }}
    QPushButton[variant="groupHeader"]:hover {{
        background-color: {c.bg_subtle};
        color: {c.text_primary};
    }}
    QPushButton[variant="toolItem"] {{
        background-color: {c.bg_surface};
        border: 1px solid {c.border};
        border-radius: {r.control}px;
        color: {c.text_primary};
        text-align: left;
        padding: 8px 12px;
        font-weight: 500;
    }}
    QPushButton[variant="toolItem"]:hover {{
        background-color: {c.bg_hover};
        border-color: {c.brand_primary};
        color: {c.brand_primary};
    }}
    QPushButton[variant="toolItem"]:pressed {{
        background-color: {c.bg_selected};
    }}
    QPushButton[variant="toolItem"]:disabled {{
        background-color: {c.bg_canvas};
        border: 1px dashed {c.border};
        color: {c.text_muted};
    }}
    QListWidget {{
        background-color: {c.bg_surface};
        border: 1px solid {c.border};
        border-radius: {r.control}px;
        outline: none;
        padding: 4px;
    }}
    QListWidget::item {{
        border-radius: {r.control}px;
        margin: 1px 0px;
        padding: 0px;
    }}
    QListWidget::item:hover {{
        background-color: {c.bg_hover};
    }}
    QListWidget::item:selected {{
        background-color: {c.bg_selected};
    }}
    QScrollArea {{
        border: none;
        background: transparent;
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 8px;
        margin: 2px 0px;
    }}
    QScrollBar::handle:vertical {{
        background: #CBD5E1;
        border-radius: 4px;
        min-height: 28px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: #94A3B8;
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: transparent;
        height: 0px;
    }}
    QToolTip {{
        background-color: {c.text_primary};
        color: #FFFFFF;
        border: none;
        border-radius: {r.badge}px;
        padding: 5px 9px;
        font-size: {small_px}px;
    }}
    """
