-- A live prediction is published (and at quarter end frozen in Git for good), so a model fault
-- must stop it here rather than in public. The newest live prediction per company may not be
-- more than 35% away from the company's latest complete quarter of Sodir-attributed production.
-- Organic moves since 2020 stay inside that (the largest: Vår Energi +29% in 2025Q3, when Johan
-- Castberg and Balder X came on). What it caught: a field two months old (Ørn, Sep 2026) read
-- its start-up as noise and lifted Aker BP's Q4 2026 by 47%.
-- An acquisition can move a company by more (Aker BP + Lundin, 2022Q3: +124%; Vår Energi +
-- ExxonMobil's assets, 2020Q1: +52%). Then this fails on purpose: someone checks the number and,
-- if it is right, freezes with `--exclude assert_live_nowcast_plausible`.
{{ config(tags=['ml']) }}

with latest_live as (
    select distinct on (group_id) group_id, quarter_start, value_kboe_d
    from {{ ref('fct_prediction_scores') }}
    where kind = 'live'
    order by group_id, quarter_start desc, predicted_at desc
),

latest_actual as (
    select distinct on (r.group_id) r.group_id, r.quarter_start, r.attributed_kboe_d
    from {{ ref('fct_quarterly_reconciliation') }} as r
    join latest_live as l on l.group_id = r.group_id and r.quarter_start < l.quarter_start
    where r.is_complete
    order by r.group_id, r.quarter_start desc
)

select l.group_id, l.quarter_start, l.value_kboe_d, a.quarter_start as compared_with,
       a.attributed_kboe_d
from latest_live as l
join latest_actual as a using (group_id)
where abs(l.value_kboe_d / nullif(a.attributed_kboe_d, 0) - 1) > 0.35
