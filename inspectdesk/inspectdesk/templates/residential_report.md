{% include "partials/header" %}

{% if report.urgent -%}
> **Urgent:** this report contains critical findings. Please read the Summary and act on the critical items immediately.
{%- endif %}

## Contents

[[TOC]]

{% section "Summary" %}
## Summary

{{ report.summary }}

**Overall risk score:** {{ report.risk_score }} / 100 ({{ report.risk_band }})
{% endsection %}

{% section "About the property" %}
## About the property

- Type: {{ property.type | capitalize }}
- Floor area: {{ property.floor_area_sqm }} m²
- Year built: {{ property.year_built }}
{% if inspection.notes %}- Access notes: {{ inspection.notes }}{% endif %}
{% endsection %}

{% section "Findings by room" %}
## Findings by room

{% for room, items in rooms -%}
### {{ room }}

{% for f in items -%}
- **{{ f.severity | capitalize }}** ({{ categories[f.category] }}): {{ f.description }}
{% endfor %}
{% empty -%}
No defects were found during the inspection.
{% endfor %}
{% endsection %}

{% section "Severity counts" %}
## Severity counts

| Critical | Major | Moderate | Minor |
| --- | --- | --- | --- |
| {{ counts.critical }} | {{ counts.major }} | {{ counts.moderate }} | {{ counts.minor }} |
{% endsection %}

{% include "partials/glossary" %}

{% include "partials/footer" %}
