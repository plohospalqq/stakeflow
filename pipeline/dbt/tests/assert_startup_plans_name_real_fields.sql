-- A plan for a field Sodir does not know (a typo, a renamed field) would silently never be used
select p.field_name
from {{ ref('field_startup_plans') }} as p
left join {{ ref('dim_field') }} as f on f.name = p.field_name
where f.field_id is null
