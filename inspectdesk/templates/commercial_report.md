{% include "partials/header" %}

{% if report.urgent -%}
> **Urgent:** critical findings were recorded. Occupiers and the responsible person for fire safety must be informed.
{%- endif %}

## Contents

[[TOC]]

{% section "Executive summary" %}
## Executive summary

{{ report.summary }}

**Overall risk score:** {{ report.risk_score }} / 100 ({{ report.risk_band | upper }})
{% endsection %}

{% section "Premises" %}
## Premises

| Item | Detail |
| --- | --- |
| Use | Commercial |
| Floor area | {{ property.floor_area_sqm }} m² |
| Year built | {{ property.year_built }} |
| Access notes | {{ inspection.notes | default: "None recorded" }} |
{% endsection %}

{% section "Compliance items" %}
## Compliance items

{% set fire = findings | selectattr: "category", "fire_safety" -%}
{% set electrical = findings | selectattr: "category", "electrical" -%}
- Fire safety findings: {{ fire | length }}
- Electrical findings: {{ electrical | length }}
{% if fire -%}
Fire safety items must be reviewed against the premises fire risk assessment.
{%- endif %}
{% endsection %}

{% section "Findings by area" %}
## Findings by area

{% for room, items in rooms -%}
### {{ room }}

| Severity | Category | Observation |
| --- | --- | --- |
{% for f in items -%}
| {{ f.severity | upper }} | {{ categories[f.category] }} | {{ f.description }} |
{% endfor %}
{% empty -%}
No defects were found during the inspection.
{% endfor %}
{% endsection %}

{% include "partials/glossary" %}

{% include "partials/footer" %}
