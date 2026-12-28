# Genesis 本地参数与指令速查库

- **来源目录**：本地外部 Genesis 脚本与帮助样本源目录（运行生成脚本时通过 `<源目录>` 参数传入；当前快照生成于 `2026-12-07`）
- **动作模块总数**：82（解析 `.erf` 145 份、`.hlp` 133 份、HTML 参数说明 2259/2324 条）
- **明文脚本抽取**：扫描 247 个文本脚本，提取 `COM` 指令 78 种、`DO_INFO` 查询模式 7 种
- **完整数据**：[actions.json](./actions.json)（全部参数/变量/范围/默认值与说明）、[com_commands.json](./com_commands.json)（`COM` 与 `DO_INFO` 实测用法）
- **刷新命令**：`node scripts/build_genesis_kb.mjs <源目录>`（有新录制 `.csh` 或新模板时传入源目录重跑）

## 一、DFM / Analysis / Cleanup / Flex 模块索引

### analysis（22 个模块）

| 模块 | Action UID | 显示名称 | 参数数 | 变量数 | 范围项 | 典型参数名 |
| :--- | :--- | :--- | ---: | ---: | ---: | :--- |
| `analysis/backdrillchecks` | `frontline_backdrillchecks` | Backdrill Checks | 15 | 1 | 19 | `pp_layer`, `pp_min_span`, `pp_max_span`, `pp_min_via_size`, `pp_max_via_size` ... |
| `analysis/brd_drill` | `valor_analysis_brd_drill` | Board-Drill Checks | 12 | 1 | 22 | `pp_operation_modes`, `pp_layers_all`, `pp_input_layer`, `pp_1_element`, `pp_2_element` ... |
| `analysis/cdr` | `frontline_analysis_cdr` | Orbotech AOI Checks | 6 | 7 | 4 | `pp_layer`, `pp_maxar`, `pp_maxsp`, `pp_tests`, `max_sp` ... |
| `analysis/critical_via` | `frontline_critical_via` | Critical Via Analysis | 6 | 1 | 3 | `pp_layer`, `pp_tests`, `pp_max_ar`, `pp_creat_mark_layer`, `pp_mark_layer_suffix` ... |
| `analysis/drill` | `valor_analysis_drill` | Drill Checks | 5 | 18 | 40 | `pp_drill_layer`, `pp_rout_distance`, `pp_tests`, `pp_extra_hole_type`, `pp_use_compensated_rout` |
| `analysis/drillsum` | `valor_analysis_drillsum` | Drill summary | 4 | 1 | 50 | `pp_drill_layers`, `pp_test_layers`, `pp_max_anular_ring`, `pp_max_clearance` |
| `analysis/etch` | `frontline_analysis_etching` | Etch Analysis | 8 | 4 | 24 | `pp_layer`, `pp_shrink`, `pp_enlarge`, `pp_selected`, `pp_create_layers` ... |
| `analysis/legend_sliver_fill` | `-` | - | 0 | 0 | 1 | - |
| `analysis/microvia` | `frontline_analysis_microvia` | Microvia Checks | 7 | 23 | 125 | `pp_layer`, `pp_drl_tests`, `pp_spc_drl_lyr`, `pp_check_spc_drl_lyrs`, `pp_sig_tests` ... |
| `analysis/pd` | `user_dfm_pd` | Pads for Drills | 4 | 0 | 1 | `pp_test_layer`, `pp_drill_layer`, `pp_sort`, `pp_layer` |
| `analysis/pg` | `valor_analysis_pg` | Power/Ground Checks | 11 | 37 | 45 | `pp_layers`, `pp_d2c`, `pp_sliver`, `pp_r2c`, `pp_nfp_spacing` ... |
| `analysis/pg_lt` | `valor_analysis_pg_lt` | Power/Ground LT Checks | 2 | 4 | 4 | `pp_layers`, `pp_selected` |
| `analysis/pmc` | `frontline_plating_mask_check` | Plating Mask Check | 5 | 2 | 9 | `pp_layer`, `pp_max_ar_gasket`, `pp_max_clearance_spacing`, `pp_sliver`, `pp_coverage` |
| `analysis/profile` | `valor_analysis_profile` | Profile Checks | 3 | 2 | 7 | `pp_layers`, `pp_p2f`, `pp_tests` |
| `analysis/qsla` | `quotation_analysis` | Quote Analysis | 4 | 21 | 30 | `pp_layer`, `pp_spacing`, `pp_r2c`, `pp_tests` |
| `analysis/rout` | `frontline_analysis_rout` | Rout Layer Checks | 4 | 4 | 17 | `pp_layer`, `pp_default_tool_size`, `pp_check_pilot_hole`, `pp_selected` |
| `analysis/signal` | `valor_analysis_signal` | Signal Layer Checks | 11 | 66 | 83 | `pp_layer`, `pp_spacing`, `pp_r2c`, `pp_d2c`, `pp_sliver` ... |
| `analysis/sm` | `valor_analysis_sm` | Solder Mask Checks | 12 | 34 | 74 | `pp_layers`, `pp_ar`, `pp_coverage`, `pp_sm2r`, `pp_sliver` ... |
| `analysis/smdsum` | `valor_analysis_smdsum` | SMD Summary | 4 | 6 | 17 | `pp_layer`, `pp_test_pin_min`, `pp_test_pin_stg`, `Parameters` |
| `analysis/ss` | `valor_analysis_ss` | Silk Screen Checks | 5 | 21 | 28 | `pp_layers`, `pp_spacing`, `pp_tests`, `pp_selected`, `pp_use_compensated_rout` |
| `analysis/surf` | `valor_analysis_surf` | Surface Analyzer | 5 | 0 | 11 | `pp_layer`, `pp_small`, `pp_small_mode`, `pp_max_fold_length`, `pp_small_edge_length` |
| `analysis/trace` | `frontline_trace_analysis` | Trace Analysis | 2 | 5 | 6 | `pp_layer`, `pp_selected` |

### cleanup（7 个模块）

| 模块 | Action UID | 显示名称 | 参数数 | 变量数 | 范围项 | 典型参数名 |
| :--- | :--- | :--- | ---: | ---: | ---: | :--- |
| `cleanup/auto_subst` | `valor_cleanup_auto_subst` | Construct Pads (Auto.) | 12 | 0 | 2 | `pp_layer`, `pp_in_selected`, `pp_min_smd`, `pp_max_smd`, `pp_tol` ... |
| `cleanup/autono90_subst` | `frontline_cleanup_autono90_subst` | Construct Pads (Auto., All Angles) | 7 | 0 | 1 | `pp_layer`, `pp_in_selected`, `pp_min_smd`, `pp_max_smd`, `pp_tol` ... |
| `cleanup/conv_standard` | `fls_dfm_conv_standard` | Convert Special Symbols to Standard | 2 | 0 | 3 | `pp_layer`, `pp_tolerance` |
| `cleanup/line_uni` | `valor_cleanup_line_uni` | Line Unification | 4 | 7 | 2 | `pp_layer`, `pp_given_width`, `pp_unify_actions`, `pp_selected` |
| `cleanup/nomenclr` | `valor_cleanup_nomenclature` | Legend Detection | 4 | 4 | 4 | `pp_layer`, `pp_min_line_width`, `pp_max_line_width`, `pp_dcode` |
| `cleanup/ref_subst` | `valor_cleanup_ref_subst` | Construct Pads (Ref.) | 6 | 0 | 1 | `pp_layer`, `pp_in_selected`, `pp_tol`, `pp_rot_mode`, `pp_connected` ... |
| `cleanup/set_smd` | `valor_cleanup_set_smd` | Set SMD Attribute | 8 | 0 | 1 | `pp_layer`, `pp_drill`, `pp_rotate`, `pp_ignore_covered`, `pp_sm` ... |

### dfm（41 个模块）

| 模块 | Action UID | 显示名称 | 参数数 | 变量数 | 范围项 | 典型参数名 |
| :--- | :--- | :--- | ---: | ---: | ---: | :--- |
| `dfm/backdrillcreation` | `frontline_backdrillcreation` | Backdrill Creation | 18 | 1 | 21 | `pp_board_side`, `pp_blind_via_opt`, `pp_exclude_layer`, `pp_min_span`, `pp_max_span` ... |
| `dfm/balance` | `valor_dfm_balance` | Copper Balancing | 19 | 14 | 1 | `pp_layer`, `pp_size`, `pp_pitch`, `pp_shape_type`, `pp_drill_spacing` ... |
| `dfm/bga_etch` | `frontline_dfm_bga_etch` | Hammer Head Etch Compensation | 11 | 3 | 4 | `pp_layers`, `pp_select`, `pp_compensation_method`, `pp_corner_shape`, `pp_size_method` ... |
| `dfm/bga_tie` | `frontline_dfm_bga_tie` | BGA Tie Line Generation | 10 | 6 | 6 | `pp_side`, `pp_select`, `pp_both`, `pp_profile_extension`, `pp_center` ... |
| `dfm/bp_comp` | `frontline_bonding_pad_comp` | Bonding Pad Compensation | 5 | 0 | 3 | `pp_layer`, `pp_selected`, `pp_comp_value`, `pp_min_spacing`, `pp_min_arc_length` |
| `dfm/clean_holes` | `valor_dfm_clean_holes` | Pinhole Elimination | 6 | 1 | 4 | `pp_layer`, `pp_size`, `pp_overlap`, `pp_mode`, `pp_hi` ... |
| `dfm/cmpetch` | `valor_dfm_etch_compensation` | Etch Compensation | 10 | 1 | 23 | `pp_layers`, `pp_mil_line`, `pp_mil_surf`, `pp_mil_pad`, `pp_mil_smd_w` ... |
| `dfm/copper_elimination` | `frontline_copper_elimination` | Large Copper Elimination | 13 | 1 | 12 | `pp_layer`, `pp_area_diameter`, `pp_non_copper`, `pp_repair_shape`, `pp_width` ... |
| `dfm/critical_line` | `frontline_dfm_critical_line` | Critical Traces Detection | 6 | 0 | 6 | `pp_layer`, `pp_min_line_width`, `pp_max_line_width`, `pp_check_surface`, `pp_clear_attr` ... |
| `dfm/ddetch` | `frontline_dfm_ddetch` | Dynamic Etch Compensation (Simplified) | 29 | 22 | 5 | `pp_layer`, `dummy1`, `dummy2`, `dummy3`, `pp_spc1` ... |
| `dfm/detch` | `frontline_dfm_detch` | Dynamic Etch Compensation | 56 | 23 | 4 | `pp_layer`, `dummy1`, `dummy2`, `dummy3`, `pp_p2p_comp` ... |
| `dfm/drill_touch` | `frontline_dfm_drill_touch` | Drills Touching Copper Count | 10 | 24 | 16 | `pp_drill_layers`, `pp_drill_types`, `pp_report_by`, `pp_set_flag`, `pp_flag_exists` ... |
| `dfm/f_toutln` | `valor_dfm_fill_to_outline` | Drawn to Outline; | 7 | 4 | 3 | `pp_layers`, `pp_suffix`, `pp_clean_pinholes`, `pp_size`, `pp_brk_surface` ... |
| `dfm/galvetch` | `frontline_galv_etch` | Galvanic Etch Compensation | 21 | 12 | 31 | `pp_selected`, `pp_ratio_mode`, `pp_ca_ga_ratio`, `label_percent`, `pp_ignore_ratio` ... |
| `dfm/gold_tiebar` | `frontline_gold_tiebar` | Gold Tie Bars Creation | 34 | 6 | 11 | `pp_side`, `pp_both`, `pp_work_mode`, `pp_side_mode`, `pp_connection_side` ... |
| `dfm/imp_cover` | `frontline_dfm_imp_cover_repair` | Impedance Coverage Repair | 10 | 1 | 10 | `pp_imp_layer`, `pp_ref_layer`, `pp_run_on`, `pp_cover_percent`, `pp_min_cu_spacing` ... |
| `dfm/local_min` | `frontline_dfm_local_spacing` | Sliver & Peelable Repair | 8 | 10 | 12 | `pp_layer`, `pp_sliver`, `pp_spacing`, `pp_min_ar`, `pp_overlap` ... |
| `dfm/neck` | `valor_dfm_neck` | Neck Down Repair | 3 | 2 | 13 | `pp_layer`, `pp_min_space`, `pp_ignore` |
| `dfm/neckdown` | `valor_dfm_neckdown` | Line Width Opt | 6 | 6 | 10 | `pp_layer`, `pp_spacing`, `pp_minimal_w`, `pp_optimal_w`, `pp_select` ... |
| `dfm/nflr` | `valor_dfm_nflr` | Redundant Line Removal | 8 | 1 | 4 | `pp_layer`, `pp_min_line`, `pp_max_line`, `pp_margin`, `pp_remove_item` ... |
| `dfm/nfpr` | `valor_dfm_nfpr` | NFP Removal | 8 | 7 | 4 | `pp_layer`, `pp_delete`, `pp_work`, `pp_drill`, `pp_non_drilled` ... |
| `dfm/pad_snap` | `valor_dfm_pad_snap` | Pad Snapping | 13 | 0 | 5 | `pp_layer`, `pp_snap_to`, `pp_ref_layer`, `pp_grid_value_x`, `pp_grid_value_y` ... |
| `dfm/pco` | `frontline_dfm_pco` | Positive Plane Opt | 5 | 9 | 5 | `pp_layer`, `pp_optar`, `pp_mincu`, `pp_workon`, `Parameters` |
| `dfm/pgo` | `valor_dfm_pgo` | Power/Ground Opt | 19 | 3 | 27 | `pp_layer`, `pp_via_clr_min`, `pp_via_clr_opt`, `pp_via_ar_min`, `pp_via_ar_opt` ... |
| `dfm/punch_to_drill` | `valor_punch2drill` | Punch to Drill | 8 | 0 | 4 | `pp_drill_layer`, `pp_punch_layer`, `pp_rout_layer`, `pp_prev_punch`, `pp_edge_space` ... |
| `dfm/sigopt` | `valor_dfm_sigopt` | Signal Layer Opt | 22 | 40 | 20 | `pp_layer`, `pp_min_pth_ar`, `pp_opt_pth_ar`, `pp_min_via_ar`, `pp_opt_via_ar` ... |
| `dfm/sliver_fill` | `valor_dfm_sliver_fill` | Classic Sliver Fill | 5 | 1 | 1 | `pp_layer`, `pp_sliver`, `pp_length`, `pp_spacing`, `Parameters` |
| `dfm/sliver_repair` | `frontline_sliver_repair` | Sliver Repair | 18 | 19 | 26 | `pp_layer`, `pp_repair_content`, `pp_max_sliver`, `pp_max_peelable`, `pp_max_txt_sliver` ... |
| `dfm/smcc` | `valor_dfm_smcc` | Solder Mask Opt | 9 | 121 | 20 | `pp_layer`, `pp_min_clear`, `pp_opt_clear`, `pp_min_cover`, `pp_opt_cover` ... |
| `dfm/smo` | `frontline_dfm_smo` | Solder Mask Repair | 21 | 49 | 36 | `pp_layer`, `pp_min_clear`, `pp_opt_clear`, `pp_min_cover`, `pp_opt_cover` ... |
| `dfm/smooth` | `valor_dfm_smooth_data` | Sliver & Acute Angles | 9 | 7 | 17 | `pp_layer`, `pp_max_sliver`, `pp_max_angle`, `pp_space`, `pp_overlap` ... |
| `dfm/smooth_surfaces` | `smooth_surfaces` | Smooth Surfaces | 10 | 0 | 5 | `pp_layer`, `pp_selected`, `pp_polygon`, `pp_fix`, `pp_max_angle` ... |
| `dfm/spacing_opt` | `frontline_dfm_spacing_opt` | Parallel Spacing Optimization | 9 | 9 | 3 | `pp_layer`, `pp_min_line_width`, `pp_max_line_width`, `pp_l2l`, `pp_l2p` ... |
| `dfm/spo` | `valor_dfm_spo` | Solder Paste Opt | 28 | 7 | 22 | `pp_layer`, `pp_w_mode`, `pp_w_fact`, `pp_w_val`, `pp_h_mode` ... |
| `dfm/ssclip` | `valor_dfm_ssclip` | Silk Screen Opt | 12 | 6 | 17 | `pp_silk_layers`, `pp_clip_or_merge`, `pp_option_set`, `pp_min_line_width`, `pp_min_sm_distance` ... |
| `dfm/tan_elm` | `valor_dfm_tangency_elimination` | Tangency Elimination; | 4 | 1 | 3 | `pp_layers`, `pp_min_overlap`, `pp_max_dist`, `pp_work_on` |
| `dfm/td` | `valor_dfm_td` | Teardrops Creation | 9 | 11 | 4 | `pp_layer`, `pp_type`, `pp_ar`, `pp_spacing`, `pp_min_hole` ... |
| `dfm/tear_drop` | `frontline_dfm_tear_drop` | Advanced Teardrops Creation | 15 | 27 | 13 | `pp_layer`, `pp_type`, `pp_target`, `pp_radius_of_arc`, `pp_radius_of_arc_min` ... |
| `dfm/tp` | `frontline_dfm_tp` | Net Points Generation | 5 | 4 | 9 | `pp_work_on`, `pp_min_size`, `pp_max_size`, `Parameters`, `pp_work_ok` |
| `dfm/txt_sliver` | `valor_dfm_txt_sliver` | Legend Sliver Fill | 2 | 1 | 2 | `pp_layer`, `pp_sliver` |
| `dfm/via_plug` | `frontline_dfm_viapdfm` | Plug Hole Mask Creation | 28 | 8 | 25 | `pp_layer`, `pp_apply_to`, `pp_top_mask_layer`, `pp_bottom_mask_layer`, `pp_auto_ref_sm` ... |

### flex（11 个模块）

| 模块 | Action UID | 显示名称 | 参数数 | 变量数 | 范围项 | 典型参数名 |
| :--- | :--- | :--- | ---: | ---: | ---: | :--- |
| `flex/clo` | `frontline_flex_clo` | Coverlay Opt | 32 | 14 | 58 | `pp_layer`, `pp_min_clear`, `pp_opt_clear`, `pp_min_cover`, `pp_opt_cover` ... |
| `flex/ctc` | `ctc` | Coverlay Tool Creation | 37 | 7 | 9 | `pp_layer`, `pp_apply_to_label`, `pp_selected`, `pp_if_exists`, `pp_label0` ... |
| `flex/flex_check` | `frontline_flex_board` | Flex Board Checks | 21 | 3 | 26 | `pp_stiffener_layer`, `pp_run_content`, `pp_cvl2bend`, `pp_stif2bend`, `pp_pth2bend` ... |
| `flex/flexhol` | `frontline_tooling_holes_analysis` | Tooling Holes Checks | 6 | 0 | 15 | `pp_layer`, `pp_apply_to`, `pp_location_tol`, `pp_size_tol`, `pp_min_drill_size` ... |
| `flex/inclusion` | `frontline_inclusion_analysis` | Inclusion Checks | 16 | 0 | 11 | `pp_check_layer`, `check_f_filters`, `pp_check_f_filter`, `pp_check_inc_attrs`, `pp_check_exc_attrs` ... |
| `flex/panel_gp` | `frontline_panel_gp_analysis` | Panel Gold Plating Checks | 8 | 3 | 12 | `pp_top_gold_mask`, `pp_bot_gold_mask`, `pp_gold_attr`, `pp_ignore_drls`, `pp_ignore_routs` ... |
| `flex/rf_check` | `frontline_rf_check` | Rigid Flex Checks | 37 | 12 | 61 | `pp_run_content`, `dummy1`, `pp_cvl2bend`, `pp_pth2bend`, `dummy2` ... |
| `flex/set_td` | `frontline_set_tear_drop` | Set TD Attribute | 6 | 3 | 4 | `pp_layer`, `pp_shape_type`, `pp_td_max_dist_2_pad`, `pp_pad_center_tolerance`, `pp_dele_pre` ... |
| `flex/smooth_joints` | `smooth_joints` | Smooth Joints | 10 | 4 | 17 | `pp_layer`, `pp_selected`, `pp_fix`, `pp_opt_orig_arc`, `pp_max_angle` ... |
| `flex/smooth_surfaces` | `smooth_surfaces` | Smooth Surfaces | 11 | 0 | 5 | `pp_layer`, `pp_selected`, `pp_polygon`, `pp_fix`, `pp_max_angle` ... |
| `flex/tiedown` | `tiedown` | Tiedown Creation | 15 | 7 | 17 | `pp_layer`, `lb_selected`, `pp_selected`, `lb_min_opt`, `pp_min_cover` ... |

### utils（1 个模块）

| 模块 | Action UID | 显示名称 | 参数数 | 变量数 | 范围项 | 典型参数名 |
| :--- | :--- | :--- | ---: | ---: | ---: | :--- |
| `utils/script` | `valor_utils_script` | Script Action | 3 | 0 | 0 | `pp_name`, `pp_parameters`, `pp_debug` |

## 二、已提取的 `COM` 指令清单

| COM 指令 | 出现次数 | 观测到的参数键 |
| :--- | ---: | :--- |
| `COM filter_set` | 29 | `filter_name`, `update_popup`, `feat_types`, `polarity`, `include_syms` |
| `COM info` | 24 | `out_file`, `write_mode`, `args` |
| `COM edit_form` | 23 | `job`, `form`, `elem`, `value`, `color` |
| `COM filter_atr_set` | 17 | `filter_name`, `condition`, `attribute`, `option` |
| `COM affected_filter` | 9 | `filter` |
| `COM filter_reset` | 9 | `filter_name` |
| `COM create_entity` | 8 | `job`, `is_fw`, `type`, `name`, `db`, `fw_type` |
| `COM save_job` | 7 | `job`, `override` |
| `COM close_job` | 6 | `job` |
| `COM copy_form` | 6 | `src_job`, `src_form`, `dst_job`, `dst_form` |
| `COM open_job` | 6 | `job` |
| `COM chklist_close` | 5 | `chklist`, `mode` |
| `COM chklist_cupd` | 5 | `chklist`, `nact`, `params`, `mode` |
| `COM chklist_run` | 5 | `chklist`, `nact`, `area` |
| `COM chklist_single` | 5 | `action`, `show` |
| `COM delete_entity` | 5 | `job`, `type`, `name` |
| `COM filter_area_end` | 5 | `layer`, `filter_name`, `operation`, `area_type`, `inside_area`, `intersect_area` |
| `COM filter_area_strt` | 5 | - |
| `COM show_form` | 5 | `job`, `form`, `updonly`, `updelem` |
| `COM check_inout` | 4 | `mode`, `type`, `job` |
| `COM chklist_open` | 4 | `chklist` |
| `COM get_select_count` | 4 | - |
| `COM ncset_units` | 4 | `units` |
| `COM open_entity` | 4 | `job`, `type`, `name`, `iconic` |
| `COM affected_layer` | 3 | `name`, `mode`, `affected` |
| `COM chklist_res_show` | 3 | `chklist`, `nact`, `x`, `y`, `w`, `h` |
| `COM chklist_show` | 3 | `chklist` |
| `COM clear_layers` | 3 | - |
| `COM import_job` | 3 | `db`, `path`, `name` |
| `COM output` | 3 | `job`, `step`, `format`, `dir_path`, `break_symbols`, `nf1` |
| `COM output_layer_reset` | 3 | - |
| `COM sel_ref_feat` | 3 | `layers`, `use`, `mode`, `f_types` |
| `COM cdr_display_layer` | 2 | `name`, `type`, `display` |
| `COM cdr_table` | 2 | `table`, `display` |
| `COM chklist_from_lib` | 2 | `chklist` |
| `COM chklist_to_lib` | 2 | `chklist` |
| `COM close_flow` | 2 | `job` |
| `COM close_form` | 2 | `job` |
| `COM delete_layer` | 2 | `layer` |
| `COM edit_form_list` | 2 | `job`, `form`, `in_file` |
| `COM editor_page_close` | 2 | - |
| `COM ncrset_units` | 2 | `units` |
| `COM output_layer_set` | 2 | `layer` |
| `COM rename_entity` | 2 | `job`, `is_fw`, `type`, `fw_type`, `name`, `new_name` |
| `COM set_attribute` | 2 | `type`, `job`, `name1`, `name2`, `name3`, `attribute`, `value` |
| `COM skip_current_command` | 2 | - |
| `COM units` | 2 | `type` |
| `COM cdr_autosetup_control` | 1 | `autosetup`, `cfg_outer`, `cfg_inner` |
| `COM cdr_close` | 1 | - |
| `COM cdr_open` | 1 | `job`, `interface` |
| `COM cdr_opfx_output` | 1 | `units` |
| `COM cdr_set_step` | 1 | `job`, `step`, `set_name` |
| `COM cdr_target_db` | 1 | `target_db` |
| `COM cdr_work_layer` | 1 | `set_name`, `layer` |
| `COM chklist_create` | 1 | `chklist` |
| `COM chklist_create_lyrs` | 1 | `chklist`, `severity`, `suffix` |
| `COM chklist_pclear` | 1 | - |
| `COM chklist_pcopy` | 1 | `chklist`, `nact` |
| `COM chklist_ppaste` | 1 | `chklist`, `row` |
| `COM clear_highlight` | 1 | - |
| `COM etm_set_netlist_as_reference` | 1 | - |
| `COM export_job` | 1 | `job`, `path`, `mode` |
| `COM filter_highlight` | 1 | - |
| `COM get_user_name` | 1 | - |
| `COM get_work_layer` | 1 | - |
| `COM input_cur_report` | 1 | `path` |
| `COM matrix_auto_rows` | 1 | `job`, `matrix`, `rename` |
| `COM matrix_delete_row` | 1 | `job`, `matrix`, `row` |
| `COM matrix_page_close` | 1 | `job`, `matrix` |
| `COM matrix_refresh` | 1 | `job`, `matrix` |
| `COM ncd_set_machine` | 1 | `machine` |
| `COM ncr_set_machine` | 1 | `machine` |
| `COM ncrset_delete` | 1 | `name` |
| `COM ncset_delete` | 1 | `name` |
| `COM read_form` | 1 | `job`, `form`, `elem` |
| `COM sel_clear_feat` | 1 | - |
| `COM SKIP_CURRENT_COMMAND` | 1 | - |
| `COM zoom_home` | 1 | - |

## 三、已提取的 `DO_INFO` 查询清单

| 实体类型 (`-t`) | 数据字段 (`-d`) | 次数 | 示例 |
| :--- | :--- | ---: | :--- |
| `unknown` | `all` | 15 | `alias DO_INFO 'COM info,out_file=$INFO,write_mode=replace,args=\!:*;source $INFO; rm $INFO'` |
| `job` | `exists` | 2 | `DO_INFO -t job -e $JOBNAME -d exists` |
| `matrix` | `all` | 2 | `DO_INFO -t matrix -e $JOB/matrix` |
| `step` | `all` | 2 | `DO_INFO -t step -e $job/$s` |
| `matrix` | `ROW` | 1 | `DO_INFO -t matrix -e $JOB/matrix -d ROW -p name+row` |
| `root` | `all` | 1 | `DO_INFO -t root` |
| `job` | `STEPS_LIST` | 1 | `DO_INFO -t job -e $job -d STEPS_LIST` |

## 四、开发新功能补充参数的常规闭环

1. **DFM / 检查 / 清理动作**：先在 [actions.json](./actions.json) 按 `uid` 或模块名查精确 `params` / `vars` / `ranges` 与默认值。
2. **界面编辑类 `COM` 操作**：在 Genesis 内点 `Script -> Record` 手动操作一遍拿到 100% 匹配本机版本的 `COM` 参数，将录制脚本存入 `<源目录>` 下的 `sys/scripts`、`sys/hooks`、`e105` 或 `尾孔脚本` 目录（脚本仅扫描上述 4 个目录，不扫描本工作区），再重跑 `node scripts/build_genesis_kb.mjs <源目录>` 沉淀进库。
