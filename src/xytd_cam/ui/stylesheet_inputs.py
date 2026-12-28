"""工作台基础控件、徽章和输入框样式。"""


def input_styles(c, r, f, brand_px, title_px, section_px, body_px, small_px, combo_arrow_css, spin_arrow_css, hero_px=26):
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
        border: 1px solid {c.card_border};
        border-radius: {r.card}px;
    }}
    QFrame[headerCard="true"] {{
        background-color: qlineargradient(
            x1: 0, y1: 0, x2: 0, y2: 1,
            stop: 0 {c.bg_header_tint}, stop: 1 {c.bg_surface}
        );
        border: 1px solid {c.card_border};
        border-top: 2px solid {c.brand_primary};
        border-radius: {r.card}px;
    }}
    QFrame[headerCard="true"][headerPainted="true"] {{
        background-color: transparent;
        border: none;
    }}
    QFrame[dockShell="true"] {{
        background-color: {c.bg_canvas};
        border: 1px solid {c.border};
        border-radius: 0px;
    }}
    QFrame[dockGroup="true"] {{
        background-color: {c.bg_surface};
        border: 1px solid {c.card_border};
        border-radius: {r.card}px;
    }}
    QFrame[ruleBox="true"] {{
        background-color: {c.bg_subtle};
        border: none;
        border-radius: {r.control}px;
    }}
    QFrame[resultBanner="true"] {{
        background-color: {c.status_success_bg};
        border: none;
        border-radius: {r.control}px;
    }}
    QFrame[resultBanner="true"] > QLabel {{
        color: {c.status_success_fg};
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QFrame[segmentedShell="true"] {{
        background-color: {c.bg_subtle};
        border: none;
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
    QLabel[role="metaInline"] {{
        font-size: {small_px}px;
        color: {c.text_secondary};
        background: transparent;
        border: none;
    }}
    QLabel[role="mono"] {{
        font-family: "{f.mono}", monospace;
        font-size: {body_px}px;
        color: {c.text_primary};
    }}
    QLabel[role="monoSmall"] {{
        font-family: "{f.mono}", monospace;
        font-size: {small_px}px;
        color: {c.text_secondary};
    }}
    QLabel[role="metricHero"] {{
        font-family: "{f.mono}", monospace;
        font-size: {hero_px}px;
        font-weight: 700;
        color: {c.brand_fg};
        background: transparent;
        border: none;
    }}
    QLabel[role="metricHero"][warn="true"] {{
        color: {c.status_warn_fg};
    }}
    QLabel[badge="brand"] {{
        background-color: {c.bg_selected};
        color: {c.brand_fg};
        border: none;
        border-radius: {r.badge}px;
        padding: 3px 9px;
        font-family: "{f.mono}", monospace;
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QLabel[badge="count"] {{
        background-color: {c.bg_subtle};
        color: {c.text_secondary};
        border: none;
        border-radius: {r.badge}px;
        padding: 3px 9px;
        font-family: "{f.mono}", "{f.ui}", monospace;
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QLabel[badge="countActive"] {{
        background-color: {c.bg_selected};
        color: {c.brand_fg};
        border: none;
        border-radius: {r.badge}px;
        padding: 3px 9px;
        font-family: "{f.mono}", "{f.ui}", monospace;
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QLabel[badge="board"] {{
        background-color: {c.status_success_bg};
        color: {c.status_success_fg};
        border: none;
        border-radius: {r.badge}px;
        padding: 2px 7px;
        font-size: {small_px}px;
    }}
    QLabel[badge="signal"] {{
        background-color: {c.status_info_bg};
        color: {c.status_info_fg};
        border: none;
        border-radius: {r.badge}px;
        padding: 2px 7px;
        font-size: {small_px}px;
    }}
    QLabel[badge="mask"] {{
        background-color: {c.status_warn_bg};
        color: {c.status_warn_fg};
        border: none;
        border-radius: {r.badge}px;
        padding: 2px 7px;
        font-size: {small_px}px;
    }}
    QLabel[badge="mirror"] {{
        background-color: {c.status_purple_bg};
        color: {c.status_purple_fg};
        border: none;
        border-radius: {r.badge}px;
        padding: 2px 7px;
        font-size: {small_px}px;
    }}
    QLabel[badge="warn"] {{
        background-color: {c.status_warn_bg};
        color: {c.status_warn_fg};
        border: none;
        border-radius: {r.badge}px;
        padding: 3px 9px;
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QLabel[badge="danger"] {{
        background-color: {c.status_danger_bg};
        color: {c.status_danger_fg};
        border: none;
        border-radius: {r.badge}px;
        padding: 3px 9px;
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QLabel[badge="help"] {{
        background-color: {c.bg_subtle};
        color: {c.text_muted};
        border: none;
        border-radius: 9px;
        font-size: {max(10, small_px - 1)}px;
        font-weight: 700;
    }}
    QLabel[badge="help"]:hover {{
        background-color: {c.bg_selected};
        color: {c.brand_fg};
    }}
    QLabel[badge="neutral"] {{
        background-color: {c.bg_subtle};
        color: {c.text_secondary};
        border: none;
        border-radius: {r.badge}px;
        padding: 3px 9px;
        font-size: {small_px}px;
    }}
    QLabel[badge="monoNeutral"] {{
        background-color: {c.bg_subtle};
        color: {c.text_secondary};
        border: none;
        border-radius: {r.badge}px;
        padding: 3px 9px;
        font-family: "{f.mono}", "{f.ui}", monospace;
        font-size: {small_px}px;
    }}
    QLabel[badge="kbd"] {{
        background-color: {c.bg_subtle};
        color: {c.text_secondary};
        border: 1px solid {c.border_strong};
        border-radius: {r.badge}px;
        padding: 1px 5px;
        font-family: "{f.mono}", monospace;
        font-size: {max(10, small_px - 1)}px;
        font-weight: 600;
    }}
    QLabel[badge="planned"] {{
        background-color: {c.bg_subtle};
        color: {c.text_muted};
        border: none;
        border-radius: {r.badge}px;
        padding: 2px 7px;
        font-size: {small_px}px;
    }}
    QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox {{
        background-color: {c.bg_surface};
        border: 1px solid {c.border};
        border-radius: {r.control}px;
        padding: 5px 9px;
        color: {c.text_primary};
        selection-background-color: {c.brand_primary};
        selection-color: {c.brand_on_primary};
    }}
    QLineEdit[invalid="true"] {{
        border: 1px solid {c.status_danger_fg};
        background-color: {c.status_danger_bg};
        color: {c.status_danger_fg};
    }}
    QLineEdit#resizeTargetEdit {{
        font-family: "{f.mono}", monospace;
        font-size: {body_px}px;
        padding: 3px 6px;
        border-radius: {r.badge}px;
    }}
    QLineEdit#resizeTargetEdit:focus {{
        padding: 2px 5px;
    }}
    QDoubleSpinBox, QSpinBox {{
        font-family: "{f.mono}", monospace;
        padding-right: 24px;
    }}
    QPlainTextEdit {{
        background-color: {c.bg_surface};
        border: 1px solid {c.border};
        border-radius: {r.control}px;
        padding: 6px 8px;
        color: {c.text_primary};
        selection-background-color: {c.brand_primary};
        selection-color: {c.brand_on_primary};
    }}
    QLineEdit:hover, QComboBox:hover, QDoubleSpinBox:hover, QSpinBox:hover, QPlainTextEdit:hover {{
        border-color: {c.border_strong};
    }}
    QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus, QSpinBox:focus {{
        border: 2px solid {c.brand_primary};
        padding: 4px 8px;
        background-color: {c.bg_surface};
    }}
    QDoubleSpinBox:focus, QSpinBox:focus {{
        padding-right: 23px;
    }}
    QPlainTextEdit:focus {{
        border: 2px solid {c.brand_primary};
        padding: 5px 7px;
        background-color: {c.bg_surface};
    }}
    QLineEdit:disabled, QComboBox:disabled, QDoubleSpinBox:disabled, QSpinBox:disabled, QPlainTextEdit:disabled {{
        background-color: {c.bg_canvas};
        color: {c.text_muted};
        border-color: {c.border};
    }}
    QComboBox {{
        padding-right: 26px;
    }}
    QComboBox:focus {{
        padding-right: 25px;
    }}
    QComboBox::drop-down {{
        subcontrol-origin: border;
        subcontrol-position: top right;
        border: none;
        width: 26px;
        background: transparent;
    }}
    {combo_arrow_css}
    {spin_arrow_css}
    QComboBox QAbstractItemView {{
        background-color: {c.bg_surface};
        border: 1px solid {c.border_strong};
        border-radius: {r.badge}px;
        selection-background-color: {c.bg_selected};
        selection-color: {c.brand_fg};
        outline: none;
        padding: 3px;
    }}
"""
