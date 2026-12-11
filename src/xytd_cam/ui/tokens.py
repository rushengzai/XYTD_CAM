"""全局 UI Design Token 与 PyQt5 护眼松绿精密工作台 QSS 规范（单一真源）。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Colors:
    bg_canvas: str = "#F4F6F1"
    bg_surface: str = "#FFFFFF"
    bg_header_tint: str = "#F7FAF5"
    bg_subtle: str = "#EAEFE6"
    bg_hover: str = "#EDF4EA"
    bg_selected: str = "#E2F0E6"
    border: str = "#DCE3D8"
    border_strong: str = "#C1CDBE"
    border_brand: str = "#9AC8AD"
    brand_primary: str = "#1F6E43"
    brand_hover: str = "#175835"
    brand_pressed: str = "#114227"
    brand_disabled: str = "#9BBFA9"
    brand_accent: str = "#2E8B57"
    accent_copper: str = "#B4692E"
    text_primary: str = "#1C2A22"
    text_secondary: str = "#4E5E54"
    text_muted: str = "#7F8F85"
    status_success_bg: str = "#E3F4E8"
    status_success_fg: str = "#166534"
    status_success_border: str = "#A7D7B7"
    status_info_bg: str = "#E4F2F6"
    status_info_fg: str = "#1E607A"
    status_info_border: str = "#AAD3E1"
    status_warn_bg: str = "#FBF0DE"
    status_warn_fg: str = "#9A5518"
    status_warn_border: str = "#E7C493"
    status_purple_bg: str = "#F1EAF8"
    status_purple_fg: str = "#6B3FA0"
    status_purple_border: str = "#D2BBE8"
    status_danger_bg: str = "#FDECEC"
    status_danger_fg: str = "#B42318"
    status_danger_border: str = "#F2B8B5"


@dataclass(frozen=True)
class Radii:
    card: int = 14
    control: int = 10
    badge: int = 6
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
APP_VERSION = "V1.13"
RECORDER_VERSION = "V1.2"
MODULE_VERSIONS = {
    "makedwg": "V1.5",
    "output_tgz": "V1.1",
    "output_dxf": "V1.3",
    "output_gerber": "V1.2",
    "output_drl": "V1.2",
    "fengbian_2l": "V1.1",
    "fengbian_4l": "V1.1",
    "align_frame": "V1.4",
    "add_mark_smt": "V1.3",
    "stretch_edge": "V1.2",
    "endhole": "V1.1",
}


def module_version(tool_id: str) -> str:
    """返回指定业务模块的独立版本号，未登记时回退到套件总版本。"""
    return MODULE_VERSIONS.get(tool_id, APP_VERSION)


def build_app_stylesheet(scale: float = 1.0) -> str:
    """生成全局护眼松绿精密工作台 QSS，所有色彩、圆角、字号均源自 Token 并支持按屏微调缩放。"""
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
        border-bottom: 2px solid #CFD9CC;
        border-radius: {r.card}px;
    }}
    QFrame[headerCard="true"] {{
        background-color: qlineargradient(
            x1: 0, y1: 0, x2: 0, y2: 1,
            stop: 0 {c.bg_header_tint}, stop: 1 {c.bg_surface}
        );
        border: 1px solid {c.border};
        border-top: 3px solid {c.brand_primary};
        border-bottom: 2px solid #CFD9CC;
        border-radius: {r.card}px;
    }}
    QFrame[dockShell="true"] {{
        background-color: {c.bg_canvas};
        border: 1px solid {c.border_strong};
        border-radius: 0px;
    }}
    QFrame[ruleBox="true"] {{
        background-color: {c.bg_canvas};
        border: 1px solid {c.border};
        border-radius: {r.control}px;
    }}
    QFrame[segmentedShell="true"] {{
        background-color: {c.bg_subtle};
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
        border: 1px solid {c.border_brand};
        border-radius: {r.badge}px;
        padding: 2px 8px;
        font-family: "{f.mono}", monospace;
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QLabel[badge="board"] {{
        background-color: {c.status_success_bg};
        color: {c.status_success_fg};
        border: 1px solid {c.status_success_border};
        border-radius: {r.badge}px;
        padding: 2px 8px;
        font-size: {small_px}px;
    }}
    QLabel[badge="signal"] {{
        background-color: {c.status_info_bg};
        color: {c.status_info_fg};
        border: 1px solid {c.status_info_border};
        border-radius: {r.badge}px;
        padding: 2px 8px;
        font-size: {small_px}px;
    }}
    QLabel[badge="mask"] {{
        background-color: {c.status_warn_bg};
        color: {c.status_warn_fg};
        border: 1px solid {c.status_warn_border};
        border-radius: {r.badge}px;
        padding: 2px 8px;
        font-size: {small_px}px;
    }}
    QLabel[badge="mirror"] {{
        background-color: {c.status_purple_bg};
        color: {c.status_purple_fg};
        border: 1px solid {c.status_purple_border};
        border-radius: {r.badge}px;
        padding: 2px 8px;
        font-size: {small_px}px;
    }}
    QLabel[badge="neutral"] {{
        background-color: {c.bg_subtle};
        color: {c.text_secondary};
        border: 1px solid {c.border};
        border-radius: {r.badge}px;
        padding: 2px 8px;
        font-size: {small_px}px;
    }}
    QLabel[badge="planned"] {{
        background-color: {c.bg_subtle};
        color: {c.text_muted};
        border-radius: {r.badge}px;
        padding: 2px 8px;
        font-size: {small_px}px;
    }}
    QLineEdit, QComboBox, QDoubleSpinBox {{
        background-color: {c.bg_surface};
        border: 1px solid {c.border};
        border-radius: {r.control}px;
        padding: 6px 10px;
        color: {c.text_primary};
        selection-background-color: {c.brand_primary};
        selection-color: #FFFFFF;
    }}
    QLineEdit:hover, QComboBox:hover, QDoubleSpinBox:hover {{
        border-color: {c.border_strong};
    }}
    QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus {{
        border: 1.5px solid {c.brand_primary};
        background-color: {c.bg_surface};
    }}
    QComboBox::drop-down {{
        border: none;
        width: 24px;
    }}
    QComboBox QAbstractItemView {{
        background-color: {c.bg_surface};
        border: 1px solid {c.border_strong};
        border-radius: {r.badge}px;
        selection-background-color: {c.bg_selected};
        selection-color: {c.brand_primary};
        outline: none;
        padding: 3px;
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
        padding: 8px 20px;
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
        background-color: {c.brand_disabled};
        border-color: {c.brand_disabled};
        color: #FFFFFF;
    }}
    QPushButton[variant="pill"] {{
        background-color: {c.bg_subtle};
        border: 1px solid {c.border};
        border-radius: 13px;
        padding: 4px 12px;
        color: {c.text_secondary};
        font-size: {small_px}px;
        font-weight: 500;
    }}
    QPushButton[variant="pill"]:hover {{
        background-color: {c.bg_selected};
        border-color: {c.border_brand};
        color: {c.brand_primary};
    }}
    QPushButton[variant="pill"]:pressed {{
        background-color: {c.status_success_bg};
    }}
    QPushButton[variant="recentChip"] {{
        background-color: {c.bg_header_tint};
        border: 1px solid {c.border_brand};
        border-radius: 12px;
        padding: 4px 10px;
        color: {c.brand_primary};
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QPushButton[variant="recentChip"]:hover {{
        background-color: {c.bg_selected};
        border-color: {c.brand_primary};
    }}
    QPushButton[variant="segment"] {{
        background-color: transparent;
        border: 1px solid transparent;
        border-radius: 7px;
        padding: 5px 10px;
        color: {c.text_secondary};
        font-size: {small_px}px;
        font-weight: 500;
    }}
    QPushButton[variant="segment"]:hover {{
        color: {c.text_primary};
        background-color: {c.bg_hover};
    }}
    QPushButton[variant="segment"][active="true"] {{
        background-color: {c.bg_surface};
        border: 1px solid {c.border_brand};
        color: {c.brand_primary};
        font-weight: 700;
    }}
    QPushButton[variant="ghost"] {{
        background-color: transparent;
        border: 1px solid transparent;
        color: {c.text_secondary};
        padding: 5px 10px;
    }}
    QPushButton[variant="ghost"]:hover {{
        background-color: {c.bg_subtle};
        color: {c.brand_primary};
    }}
    QPushButton[variant="icon"] {{
        background-color: transparent;
        border: 1px solid transparent;
        border-radius: 8px;
        color: {c.text_secondary};
        padding: 0px;
        font-size: {icon_px}px;
    }}
    QPushButton[variant="icon"]:hover {{
        background-color: {c.bg_subtle};
        color: {c.brand_primary};
    }}
    QPushButton[variant="icon"][checked="true"],
    QPushButton[variant="pin"]:checked {{
        background-color: {c.bg_selected};
        border: 1px solid {c.border_brand};
        color: {c.brand_primary};
    }}
    QPushButton[variant="pin"] {{
        background-color: {c.bg_subtle};
        border: 1px solid {c.border};
        border-radius: 13px;
        color: {c.text_secondary};
        padding: 5px 12px;
        font-size: {small_px}px;
        font-weight: 500;
    }}
    QPushButton[variant="pin"]:hover {{
        border-color: {c.brand_primary};
        color: {c.brand_primary};
    }}
    QPushButton[variant="groupHeader"] {{
        background-color: transparent;
        border: none;
        border-radius: 8px;
        color: {c.text_secondary};
        font-size: {small_px}px;
        font-weight: 700;
        text-align: left;
        padding: 5px 6px;
    }}
    QPushButton[variant="groupHeader"]:hover {{
        background-color: {c.bg_subtle};
        color: {c.brand_primary};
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
        border-color: {c.border_brand};
        color: {c.brand_primary};
    }}
    QPushButton[variant="toolItem"]:pressed {{
        background-color: {c.bg_selected};
        border-color: {c.brand_primary};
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
        width: 7px;
        margin: 3px 0px;
    }}
    QScrollBar::handle:vertical {{
        background: #C4D0C0;
        border-radius: 3px;
        min-height: 28px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: #9DB298;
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
        padding: 6px 10px;
        font-size: {small_px}px;
    }}
    """
