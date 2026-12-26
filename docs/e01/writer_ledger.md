# 누가 무엇을 쓰는가 (실측)

`python tools/writer_ledger.py --all`의 출력이다. 단계마다 상태 전체를 앞뒤로 비교해 바뀐 필드를 적었다. "바뀌지 않음"은 이 실행에서 그랬다는 뜻이고, 쓰는 코드가 없다는 증거는 아니다.

26가지 실행 × 40주에서 실제로 값을 바꾼 단계

| 장부 | 필드 | 쓴 단계 |
|---|---|---|
| 돈 | `country_treasury` | frame.orders, stage1.arrivals, stage4.market, stage6.construction, stage7.accounting, stage7.public_payroll, stage7.recirculation, stage7.public_spending, leases.week |
| 돈 | `country_investment_pool` | frame.orders, stage6.construction, stage7.accounting, stage7.recirculation |
| 돈 | `corp_capital` | 이 실행에서는 바뀌지 않음 |
| 돈 | `bldg_cash_reserve` | stage3.orders, stage6.life_support, stage6.construction, stage7.accounting |
| 돈 | `bldg_reserved_cash` | stage3.orders, stage4.market, stage6.life_support |
| 돈 | `pop_cash` | frame.orders, stage4.market, stage7.accounting, stage7.public_payroll, stage7.recirculation, stage7.public_spending, stage8.pops |
| 돈 | `escrow_amount_money` | stage4.market |
| 돈의 발행·소각 기록 | `tick_money_minted` | 이 실행에서는 바뀌지 않음 |
| 돈의 발행·소각 기록 | `tick_money_burned` | frame.open, frame.orders |
| 재화 | `region_stockpile` | frame.orders, relief.open, stage1.arrivals, stage4.market, stage5.production, stage6.life_support, stage6.construction |
| 재화 | `region_local_goods` | frame.orders, stage2.infrastructure, stage4.market, stage6.life_support |
| 재화 | `escrow_qty` | stage4.market |
| 재화 | `tick_goods_produced` | frame.open, stage5.production |
| 재화 | `tick_goods_consumed` | frame.open, frame.orders, stage1.arrivals, stage4.market, stage5.production, stage6.life_support, stage6.construction |
| 재화 | `tick_goods_lost` | frame.open, relief.open |
| 공사(예치금·자재) | `construction_queue` | frame.orders, stage6.construction |
| 사람 | `pop_size` | frame.orders, stage8.pops |
| 사람 | `pop_region_id` | frame.orders, stage8.pops |
| 사람 | `pop_profession` | frame.orders, stage8.pops |
| 사람 | `bldg_employed_by_prof` | stage6.construction, stage7.accounting, stage8.pops |
| 영토·주권 | `region_owner_country_id` | frame.orders |
| 영토·주권 | `country_subject_of` | frame.orders |
| 영토·주권 | `market_owner_country_id` | 이 실행에서는 바뀌지 않음 |
| 법 | `country_laws` | frame.orders, politics.week |
| 법 | `country_enacting_law_id` | frame.orders, politics.week |
| 법 | `country_law_progress` | frame.orders, politics.week |
| 연구 | `country_tech_owned` | frame.orders, research.week |
| 연구 | `country_tech_progress` | frame.orders, research.week |
| 연구 | `country_active_tech_id` | frame.orders, research.week |
| 시간·난수 | `current_week` | frame.next_week |
| 시간·난수 | `rng_state` | missions.week, frame.next_week |
| 시간·난수 | `era` | 이 실행에서는 바뀌지 않음 |
| 그 밖 | `active_missions` | frame.orders, missions.week |
| 그 밖 | `bldg_active_pms` | frame.orders |
| 그 밖 | `bldg_alloc_in_qty` | stage4.market |
| 그 밖 | `bldg_deficit_streak` | stage7.accounting |
| 그 밖 | `bldg_efficiency` | stage2.infrastructure |
| 그 밖 | `bldg_employment_ratio` | stage6.construction, stage7.accounting, stage8.pops |
| 그 밖 | `bldg_expected_wages` | stage3.orders |
| 그 밖 | `bldg_in_qty_per_lvl` | frame.orders |
| 그 밖 | `bldg_input_cost` | stage4.market |
| 그 밖 | `bldg_insolvent_streak` | stage7.accounting |
| 그 밖 | `bldg_job_slots` | stage6.construction |
| 그 밖 | `bldg_level` | stage6.construction |
| 그 밖 | `bldg_min_input_ratio` | stage3.orders, stage5.production |
| 그 밖 | `bldg_out_qty_per_lvl` | frame.orders |
| 그 밖 | `bldg_owner_entity_id` | frame.orders |
| 그 밖 | `bldg_pm_last_changed_week` | frame.orders |
| 그 밖 | `bldg_prev_tick_actual_output` | stage5.production |
| 그 밖 | `bldg_revenue` | stage4.market, stage6.construction |
| 그 밖 | `bldg_submitted_in_qty` | stage3.orders |
| 그 밖 | `bldg_taxes_paid` | stage7.accounting |
| 그 밖 | `bldg_throttle` | frame.orders |
| 그 밖 | `bldg_wage_rate` | stage7.accounting |
| 그 밖 | `bldg_wages_paid` | stage7.accounting |
| 그 밖 | `construction_next_queue_id` | frame.orders |
| 그 밖 | `country_authority` | frame.orders |
| 그 밖 | `country_budget_cut_weeks` | frame.orders |
| 그 밖 | `country_bureaucracy` | frame.orders |
| 그 밖 | `country_code_to_idx` | frame.orders |
| 그 밖 | `country_colors_hex` | frame.orders |
| 그 밖 | `country_completed_missions` | missions.week |
| 그 밖 | `country_construction_capacity` | frame.orders, frame.capacity, stage5.capacity |
| 그 밖 | `country_construction_paused` | frame.orders |
| 그 밖 | `country_display_names` | frame.orders |
| 그 밖 | `country_emergency_supply_flag` | frame.orders |
| 그 밖 | `country_enacting_law_option` | frame.orders, politics.week |
| 그 밖 | `country_fiscal_balance_avg` | frame.orders, stage7.recirculation |
| 그 밖 | `country_id` | frame.orders |
| 그 밖 | `country_idx_to_code` | frame.orders |
| 그 밖 | `country_ig_approval` | frame.orders, politics.week |
| 그 밖 | `country_ig_clout` | frame.orders, politics.week |
| 그 밖 | `country_influence` | frame.orders |
| 그 밖 | `country_innovation_per_week` | frame.orders |
| 그 밖 | `country_institution_levels` | frame.orders |
| 그 밖 | `country_launch_experience` | frame.orders, missions.week |
| 그 밖 | `country_launchpad_free_slots` | frame.orders, missions.week |
| 그 밖 | `country_launchpad_lat_deg` | frame.orders |
| 그 밖 | `country_launchpad_mult` | frame.orders |
| 그 밖 | `country_launchpad_names` | frame.orders |
| 그 밖 | `country_loss_account` | frame.orders |
| 그 밖 | `country_milestone_influence_bonus_weeks` | frame.orders |
| 그 밖 | `country_milestone_research_bonus_weeks` | frame.orders, research.week, missions.week |
| 그 밖 | `country_milestones` | missions.week |
| 그 밖 | `country_mission_exp` | frame.orders, missions.week |
| 그 밖 | `country_missions_launched` | frame.orders |
| 그 밖 | `country_net_balance` | frame.orders, country.balance |
| 그 밖 | `country_prestige` | frame.orders, research.week, missions.week |
| 그 밖 | `country_revolution_risk` | frame.orders, politics.week |
| 그 밖 | `country_rocket_reliability` | frame.orders |
| 그 밖 | `country_ruling_ig_clout` | frame.orders, politics.week |
| 그 밖 | `country_short_names` | frame.orders |
| 그 밖 | `country_subject_type` | frame.orders |
| 그 밖 | `country_tag` | frame.orders |
| 그 밖 | `country_tax_level` | frame.orders |
| 그 밖 | `country_uid` | frame.orders |
| 그 밖 | `country_weekly_expense` | frame.orders, country.balance |
| 그 밖 | `edge_capacity_max` | frame.orders |
| 그 밖 | `edge_capacity_used` | frame.orders, stage1.arrivals, stage4.market |
| 그 밖 | `edge_delta_v` | frame.orders |
| 그 밖 | `edge_from_region` | frame.orders |
| 그 밖 | `edge_id` | frame.orders |
| 그 밖 | `edge_propellant_per_unit` | frame.orders |
| 그 밖 | `edge_route_type` | frame.orders |
| 그 밖 | `edge_synodic_weeks` | frame.orders |
| 그 밖 | `edge_to_region` | frame.orders |
| 그 밖 | `edge_transit_weeks` | frame.orders |
| 그 밖 | `edge_window_offset` | frame.orders |
| 그 밖 | `escrow_buyer_entity_id` | stage4.market |
| 그 밖 | `escrow_cargo_id` | stage4.market |
| 그 밖 | `escrow_current_hop` | stage1.arrivals, stage4.market |
| 그 밖 | `escrow_dest_region` | stage4.market |
| 그 밖 | `escrow_edge_id` | stage1.arrivals, stage4.market |
| 그 밖 | `escrow_eta_week` | stage1.arrivals, stage4.market |
| 그 밖 | `escrow_good_id` | stage4.market |
| 그 밖 | `escrow_next_cargo_id` | stage4.market |
| 그 밖 | `escrow_origin_region` | stage4.market |
| 그 밖 | `escrow_path_edges` | stage4.market |
| 그 밖 | `escrow_path_len` | stage4.market |
| 그 밖 | `escrow_seller_entity_id` | stage4.market |
| 그 밖 | `escrow_settled_count_by_region` | frame.orders, stage1.arrivals |
| 그 밖 | `escrow_status` | stage1.arrivals, stage4.market |
| 그 밖 | `escrow_waiting_window` | stage1.arrivals |
| 그 밖 | `geo_split_log` | frame.orders |
| 그 밖 | `global_milestones` | missions.week |
| 그 밖 | `lease_treaties` | frame.orders, leases.week |
| 그 밖 | `m44_treaty` | frame.orders, treaty.open, treaty.record, customs.record |
| 그 밖 | `m45_relief` | relief.open |
| 그 밖 | `m5c_delivery` | delivery.after_production, delivery.settle |
| 그 밖 | `market_buy_orders` | stage3.orders, stage4.market |
| 그 밖 | `market_current_price` | stage4.market |
| 그 밖 | `market_inbound_general_supply` | stage1.arrivals, stage4.market |
| 그 밖 | `market_prev_price` | stage4.market |
| 그 밖 | `market_sell_orders` | stage4.market |
| 그 밖 | `next_country_uid` | frame.orders |
| 그 밖 | `next_pop_uid` | frame.orders, stage8.pops |
| 그 밖 | `next_region_uid` | frame.orders |
| 그 밖 | `pop_alloc_good_qty` | frame.orders, stage4.market, stage8.pops |
| 그 밖 | `pop_anchor_kind` | frame.orders, stage8.pops |
| 그 밖 | `pop_anchor_uid` | frame.orders, stage8.pops |
| 그 밖 | `pop_basket_fulfillment` | frame.orders, stage8.pops |
| 그 밖 | `pop_basket_spent` | frame.orders, stage4.market, stage8.pops |
| 그 밖 | `pop_basket_target_cost` | frame.orders, stage3.orders, stage8.pops |
| 그 밖 | `pop_culture` | frame.orders, stage8.pops |
| 그 밖 | `pop_generation` | frame.orders, stage8.pops |
| 그 밖 | `pop_id` | frame.orders, stage8.pops |
| 그 밖 | `pop_literacy` | frame.orders, stage8.pops |
| 그 밖 | `pop_loyalist_ratio` | frame.orders, stage8.pops |
| 그 밖 | `pop_order_good_qty` | frame.orders, stage3.orders, stage8.pops |
| 그 밖 | `pop_radical_ratio` | frame.orders, stage8.pops |
| 그 밖 | `pop_religion` | frame.orders, stage8.pops |
| 그 밖 | `pop_residency_years` | frame.orders, stage8.pops, independence.week |
| 그 밖 | `pop_sol` | frame.orders, stage8.pops |
| 그 밖 | `pop_uid` | frame.orders, stage8.pops |
| 그 밖 | `pop_wealth` | frame.orders, stage8.pops |
| 그 밖 | `pop_weekly_births` | frame.orders, stage8.pops |
| 그 밖 | `pop_weekly_deaths` | frame.orders, stage8.pops |
| 그 밖 | `province_region_id` | frame.orders |
| 그 밖 | `region_angular_speed_deg` | frame.orders |
| 그 밖 | `region_base_heat_load` | frame.orders |
| 그 밖 | `region_base_power_load` | frame.orders |
| 그 밖 | `region_code_to_idx` | frame.orders |
| 그 밖 | `region_cons_buf` | frame.orders, stage6.life_support |
| 그 밖 | `region_crisis_stage` | frame.orders |
| 그 밖 | `region_crisis_weeks` | frame.orders |
| 그 밖 | `region_display_names` | frame.orders |
| 그 밖 | `region_edu_inst_lvl` | frame.orders |
| 그 밖 | `region_emergency_power_reserve` | frame.orders, stage2.infrastructure |
| 그 밖 | `region_explored` | frame.orders, missions.week |
| 그 밖 | `region_gravity_g` | frame.orders |
| 그 밖 | `region_has_atmosphere` | frame.orders |
| 그 밖 | `region_id` | frame.orders |
| 그 밖 | `region_identity_c` | frame.orders, independence.week |
| 그 밖 | `region_idx_to_code` | frame.orders |
| 그 밖 | `region_independence_cap` | frame.orders, independence.week |
| 그 밖 | `region_independence_quadrant` | frame.orders, independence.week |
| 그 밖 | `region_independence_will` | frame.orders, independence.week |
| 그 밖 | `region_latitude` | frame.orders |
| 그 밖 | `region_layer` | frame.orders |
| 그 밖 | `region_local_defense` | frame.orders |
| 그 밖 | `region_lost_buf` | frame.orders |
| 그 밖 | `region_market_access` | frame.orders, stage4.market |
| 그 밖 | `region_market_id` | frame.orders |
| 그 밖 | `region_max_battery_cap` | frame.orders |
| 그 밖 | `region_node_type` | frame.orders |
| 그 밖 | `region_orbit_angle_deg` | frame.orders |
| 그 밖 | `region_orbit_radius` | frame.orders |
| 그 밖 | `region_parent_code` | frame.orders |
| 그 밖 | `region_power_override` | frame.orders |
| 그 밖 | `region_prev_residual_power` | frame.orders, stage2.infrastructure |
| 그 밖 | `region_prod_buf` | frame.orders |
| 그 밖 | `region_radiation` | frame.orders |
| 그 밖 | `region_reorder_req` | frame.orders, stage3.orders, stage4.market |
| 그 밖 | `region_self_sufficiency_ema` | frame.orders, independence.week |
| 그 밖 | `region_solar_flux` | frame.orders |
| 그 밖 | `region_stockpile_max` | frame.orders |
| 그 밖 | `region_turmoil` | frame.orders, stage8.pops |
| 그 밖 | `region_uid` | frame.orders |
| 그 밖 | `region_uni_levels` | frame.orders |
| 그 밖 | `region_visual_xy` | frame.orders |
| 그 밖 | `region_weekly_deaths` | frame.orders, stage8.pops |
| 그 밖 | `route_active` | frame.orders, stage4.market |
| 그 밖 | `route_deficit_streak` | frame.orders, stage4.market |
| 그 밖 | `route_dest_region` | frame.orders, stage4.market |
| 그 밖 | `route_edge_id` | frame.orders, stage4.market |
| 그 밖 | `route_export_tariff` | stage4.market |
| 그 밖 | `route_exporter_market` | frame.orders, stage4.market |
| 그 밖 | `route_good_id` | frame.orders, stage4.market |
| 그 밖 | `route_hop_count` | frame.orders, stage4.market |
| 그 밖 | `route_hop_edges` | frame.orders, stage4.market |
| 그 밖 | `route_import_tariff` | stage4.market |
| 그 밖 | `route_importer_market` | frame.orders, stage4.market |
| 그 밖 | `route_origin_region` | frame.orders, stage4.market |
| 그 밖 | `route_transport_cost` | stage4.market |
| 그 밖 | `route_volume` | frame.orders, stage4.market |

안 돌림: x_pol21: ValueError: The truth value of an array with more than one element is ambiguous. Use a.any() or a.all()

안 돌림: x_civil: ValueError: The truth value of an array with more than one element is ambiguous. Use a.any() or a.all()

안 돌림: x_ideology: ValueError: The truth value of an array with more than one element is ambiguous. Use a.any() or a.all()

안 돌림: x_civil_treaty: ValueError: The truth value of an array with more than one element is ambiguous. Use a.any() or a.all()
