"""工作台按键、滚动区域和提示样式。"""


def action_styles(c, r, f, icon_px, small_px):
    return f"""    QPushButton {{
        background-color: {c.bg_surface};
        border: 1px solid {c.border_strong};
        border-bottom: 3px solid {c.key_ledge};
        border-radius: {r.control}px;
        padding: 7px 14px 6px 14px;
        color: {c.text_primary};
        font-weight: 600;
        outline: none;
    }}
    QPushButton:hover {{
        background-color: {c.bg_hover};
        border-color: {c.brand_primary};
        border-bottom: 3px solid {c.brand_primary};
        color: {c.brand_fg};
    }}
    QPushButton[tabFocus="true"]:focus:!pressed {{
        border-color: {c.brand_primary};
    }}
    QPushButton:pressed {{
        background-color: {c.bg_selected};
        border-bottom: 1px solid {c.brand_primary};
        padding-top: 9px;
        padding-bottom: 6px;
    }}
    QPushButton:disabled {{
        background-color: {c.bg_subtle};
        border: 1px solid {c.border};
        border-bottom: 1px solid {c.border};
        padding: 8px 14px 7px 14px;
        color: {c.text_muted};
    }}
    QPushButton[copied="true"] {{
        background-color: {c.status_success_bg};
        border: 1px solid {c.status_success_border};
        border-bottom: 3px solid {c.status_success_border};
        color: {c.status_success_fg};
    }}
    QPushButton[copied="true"]:hover {{
        background-color: {c.status_success_bg};
        border-color: {c.status_success_border};
        border-bottom: 3px solid {c.status_success_border};
        color: {c.status_success_fg};
    }}
    QPushButton[variant="pill"][copied="true"],
    QPushButton[variant="pill"][copied="true"]:hover {{
        background-color: {c.status_success_bg};
        border: none;
        color: {c.status_success_fg};
    }}
    QPushButton[variant="primary"] {{
        background-color: {c.brand_primary};
        border: 1px solid {c.brand_primary};
        border-bottom: 3px solid {c.brand_ledge};
        color: #FFFFFF;
        font-weight: 700;
        padding: 8px 20px 7px 20px;
    }}
    QPushButton[variant="primary"]:hover {{
        background-color: {c.brand_hover};
        border-color: {c.brand_hover};
        border-bottom: 3px solid {c.brand_ledge};
        color: #FFFFFF;
    }}
    QPushButton[variant="primary"][tabFocus="true"]:focus:!pressed {{
        border-color: {c.text_primary};
    }}
    QPushButton[variant="primary"]:pressed {{
        background-color: {c.brand_pressed};
        border-color: {c.brand_pressed};
        border-bottom: 1px solid {c.brand_ledge};
        padding-top: 10px;
        padding-bottom: 7px;
    }}
    QPushButton[variant="primary"]:disabled {{
        background-color: {c.brand_disabled};
        border: 1px solid {c.brand_disabled};
        border-bottom: 1px solid {c.brand_disabled};
        padding: 9px 20px 8px 20px;
        color: #FFFFFF;
    }}
    QPushButton[variant="pill"] {{
        background-color: {c.bg_subtle};
        border: none;
        border-radius: 13px;
        padding: 5px 12px;
        color: {c.text_secondary};
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QPushButton[variant="pill"]:hover {{
        background-color: {c.bg_selected};
        color: {c.brand_fg};
    }}
    QPushButton[variant="pill"]:pressed {{
        background-color: {c.status_success_bg};
        padding-top: 6px;
        padding-bottom: 4px;
    }}
    QPushButton[variant="inlineChip"] {{
        background-color: {c.bg_surface};
        border: 1px solid {c.border_strong};
        border-bottom: 2px solid {c.key_ledge};
        border-radius: 10px;
        padding: 3px 10px 2px 10px;
        min-height: 18px;
        color: {c.text_secondary};
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QPushButton[variant="inlineChip"]:hover {{
        background-color: {c.bg_hover};
        border-color: {c.brand_primary};
        border-bottom: 2px solid {c.brand_primary};
        color: {c.brand_fg};
    }}
    QPushButton[variant="inlineChip"]:pressed {{
        background-color: {c.bg_selected};
        border-bottom: 1px solid {c.brand_primary};
        padding-top: 4px;
        padding-bottom: 2px;
    }}
    QPushButton[variant="inlineChip"][chipTone="purple"] {{
        background-color: {c.status_purple_bg};
        border: 1px solid {c.status_purple_border};
        border-bottom: 2px solid {c.status_purple_border};
        color: {c.status_purple_fg};
        font-weight: 600;
    }}
    QPushButton[variant="inlineChip"][chipTone="purple"]:hover {{
        border-color: {c.status_purple_fg};
        border-bottom: 2px solid {c.status_purple_fg};
    }}
    QPushButton[variant="inlineChip"][chipTone="warn"] {{
        background-color: {c.status_warn_bg};
        border: 1px solid {c.status_warn_border};
        border-bottom: 2px solid {c.status_warn_border};
        color: {c.status_warn_fg};
        font-weight: 600;
    }}
    QPushButton[variant="inlineChip"][chipTone="warn"]:hover {{
        border-color: {c.status_warn_fg};
        border-bottom: 2px solid {c.status_warn_fg};
    }}
    QPushButton[variant="inlineChip"][chipTone="brand"] {{
        background-color: {c.bg_selected};
        border: 1px solid {c.border_brand};
        border-bottom: 2px solid {c.border_brand};
        color: {c.brand_fg};
        font-family: "{f.mono}", "{f.ui}", sans-serif;
        font-weight: 600;
    }}
    QPushButton[variant="inlineChip"][chipTone="brand"]:hover {{
        background-color: {c.bg_hover};
        border-color: {c.brand_primary};
        border-bottom: 2px solid {c.brand_primary};
    }}
    QPushButton[variant="inlineChip"]:disabled {{
        background-color: {c.bg_subtle};
        border: 1px solid {c.border};
        border-bottom: 1px solid {c.border};
        padding: 3px 10px 3px 10px;
        color: {c.text_muted};
    }}
    QPushButton[variant="choice"] {{
        background-color: {c.bg_surface};
        border: 1px solid {c.border_strong};
        border-bottom: 2px solid {c.key_ledge};
        border-radius: {r.control}px;
        padding: 6px 12px 5px 12px;
        color: {c.text_primary};
        font-weight: 500;
    }}
    QPushButton[variant="choice"]:hover {{
        background-color: {c.bg_hover};
        border-color: {c.brand_primary};
        border-bottom: 2px solid {c.brand_primary};
        color: {c.brand_fg};
    }}
    QPushButton[variant="choice"][active="true"] {{
        background-color: {c.bg_selected};
        border: 1px solid {c.border_brand};
        border-bottom: 2px solid {c.brand_primary};
        color: {c.brand_fg};
        font-weight: 600;
    }}
    QPushButton[variant="choice"][active="true"]:hover {{
        border-color: {c.brand_primary};
    }}
    QPushButton[variant="choice"]:pressed {{
        border-bottom: 1px solid {c.brand_primary};
        padding-top: 7px;
        padding-bottom: 5px;
    }}
    QPushButton[variant="choice"]:disabled {{
        background-color: {c.bg_subtle};
        border: 1px solid {c.border};
        border-bottom: 1px solid {c.border};
        padding: 6px 12px 6px 12px;
        color: {c.text_muted};
    }}
    QPushButton[variant="segment"] {{
        background-color: transparent;
        border: 1px solid transparent;
        border-radius: 7px;
        padding: 5px 10px;
        color: {c.text_secondary};
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QPushButton[variant="segment"]:hover {{
        color: {c.text_primary};
        background-color: {c.segment_hover_bg};
    }}
    QPushButton[variant="segment"][active="true"] {{
        background-color: transparent;
        border: 1px solid transparent;
        color: {c.brand_fg};
    }}
    QPushButton[variant="segment"][active="true"]:hover {{
        background-color: transparent;
    }}
    QPushButton[variant="ghost"] {{
        background-color: transparent;
        border: 1px solid transparent;
        color: {c.text_secondary};
        padding: 5px 10px;
    }}
    QPushButton[variant="ghost"]:hover {{
        background-color: {c.bg_subtle};
        color: {c.brand_fg};
    }}
    QPushButton[variant="ghost"]:pressed {{
        padding-top: 6px;
        padding-bottom: 4px;
    }}
    QPushButton[variant="icon"], QPushButton[variant="iconDanger"] {{
        background-color: transparent;
        border: 1px solid transparent;
        border-radius: 8px;
        color: {c.text_secondary};
        padding: 0px;
        font-size: {icon_px}px;
    }}
    QPushButton[variant="icon"]:hover {{
        background-color: {c.bg_subtle};
        border-color: {c.border};
        color: {c.brand_fg};
    }}
    QPushButton[variant="icon"]:pressed {{
        background-color: {c.bg_selected};
        padding: 0px;
    }}
    QPushButton[variant="iconDanger"]:hover {{
        background-color: {c.status_danger_bg};
        border-color: {c.status_danger_border};
        color: {c.status_danger_fg};
    }}
    QPushButton[variant="iconDanger"]:pressed {{
        background-color: {c.status_danger_border};
        padding: 0px;
    }}
    QPushButton[variant="icon"][checked="true"],
    QPushButton[variant="pin"]:checked {{
        background-color: {c.bg_selected};
        border: 1px solid {c.border_brand};
        color: {c.brand_fg};
    }}
    QPushButton[variant="pin"] {{
        background-color: {c.bg_subtle};
        border: none;
        border-radius: 13px;
        color: {c.text_secondary};
        padding: 5px 12px;
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QPushButton[variant="pin"]:hover {{
        background-color: {c.bg_selected};
        color: {c.brand_fg};
    }}
    QPushButton[variant="pin"]:pressed {{
        padding-top: 6px;
        padding-bottom: 4px;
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
        color: {c.brand_fg};
    }}
    QPushButton[variant="groupHeader"]:pressed {{
        padding: 5px 6px;
    }}
    QPushButton[variant="toolItem"] {{
        background-color: transparent;
        border: none;
        border-radius: {r.control}px;
        color: {c.text_primary};
        text-align: left;
        padding: 8px 12px;
        font-weight: 600;
    }}
    QPushButton[variant="toolItem"]:hover {{
        background-color: {c.bg_hover};
        color: {c.brand_fg};
    }}
    QPushButton[variant="toolItem"]:pressed {{
        background-color: {c.bg_selected};
        padding-top: 9px;
        padding-bottom: 7px;
    }}
    QPushButton[variant="toolItem"]:disabled {{
        background-color: transparent;
        border: none;
        color: {c.text_muted};
    }}
    QListWidget {{
        background-color: transparent;
        border: none;
        border-top: 1px solid {c.hairline};
        border-radius: 0px;
        outline: none;
        padding: 6px 0px 2px 0px;
    }}
    QListWidget::item {{
        border-radius: {r.badge}px;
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
        background: {c.scrollbar_handle};
        border-radius: 3px;
        min-height: 28px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: {c.scrollbar_handle_hover};
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: transparent;
        height: 0px;
    }}
    QScrollBar:horizontal {{
        background: transparent;
        height: 7px;
        margin: 0px 3px;
    }}
    QScrollBar::handle:horizontal {{
        background: {c.scrollbar_handle};
        border-radius: 3px;
        min-width: 28px;
    }}
    QScrollBar::handle:horizontal:hover {{
        background: {c.scrollbar_handle_hover};
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
        background: transparent;
        width: 0px;
    }}
    QToolTip {{
        background-color: {c.tooltip_bg};
        color: {c.tooltip_fg};
        border: 1px solid {c.tooltip_border};
        border-radius: {r.badge}px;
        padding: 6px 10px;
        font-size: {small_px}px;
    }}
    """
