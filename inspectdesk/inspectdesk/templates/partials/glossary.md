{% if glossary %}
{% section "Glossary" %}
## Glossary

{% for entry in glossary -%}
- **{{ entry.term }}**: {{ entry.definition }}
{% endfor %}
{% endsection %}
{% endif %}
