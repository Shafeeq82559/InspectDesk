{# DRAFT: new commercial layout, not approved by the compliance team yet. Do not use for client reports. #}
# Commercial Premises Survey (DRAFT LAYOUT)

**Reference:** {{ report.reference }}
**Premises:** {{ property.address }}

{{ report.summary }}

{% for f in findings -%}
- {{ f.room }} / {{ f.category }} / {{ f.severity }}: {{ f.description }}
{% endfor %}
