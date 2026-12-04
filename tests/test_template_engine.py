from datetime import date, datetime
from decimal import Decimal

import pytest

from inspectdesk.errors import TemplateError, TemplateSyntaxError
from inspectdesk.template_engine import Template, lint_template, render_string


class DictLoader:
    def __init__(self, sources):
        self.sources = sources

    def load(self, name):
        return Template(self.sources[name], name=name, loader=self)


def test_plain_text_is_unchanged():
    assert render_string("Hello world") == "Hello world"


def test_variable_and_attribute_lookup():
    assert render_string("{{ name }} lives at {{ home.city }}", {"name": "Sam", "home": {"city": "Leeds"}}) == "Sam lives at Leeds"


def test_missing_top_level_value_renders_marker():
    assert render_string("Owner: {{ owner }}") == "Owner: N/A"


def test_custom_missing_marker():
    assert render_string("{{ owner }}", missing_marker="-") == "-"


def test_list_index_by_number():
    assert render_string("{{ items.1 }}", {"items": ["a", "b"]}) == "b"


def test_index_expression():
    assert render_string("{{ labels[key] }}", {"labels": {"x": "Ex"}, "key": "x"}) == "Ex"


@pytest.mark.parametrize(
    "source, data, expected",
    [
        ("{{ v | upper }}", {"v": "abc"}, "ABC"),
        ("{{ v | lower }}", {"v": "ABC"}, "abc"),
        ("{{ v | title }}", {"v": "the house of the year"}, "The House of the Year"),
        ("{{ v | capitalize }}", {"v": "major"}, "Major"),
        ("{{ v | default: 'none' }}", {"v": ""}, "none"),
        ("{{ v | length }}", {"v": [1, 2, 3]}, "3"),
        ("{{ v | join: ' / ' }}", {"v": ["a", "b"]}, "a / b"),
        ("{{ v | truncate: 12 }}", {"v": "a long sentence here"}, "a long..."),
        ("{{ v | words: 2 }}", {"v": "one two three"}, "one two..."),
        ("{{ v | currency }}", {"v": Decimal("1234.5")}, "£1,234.50"),
        ("{{ v | currency }}", {"v": Decimal("-5")}, "-£5.00"),
        ("{{ v | round: 1 }}", {"v": Decimal("2.25")}, "2.3"),
        ("{{ v | percent }}", {"v": Decimal("0.2")}, "20%"),
        ("{{ v | replace: 'a', 'o' }}", {"v": "banana"}, "bonono"),
        ("{{ v | first }}", {"v": [3, 4]}, "3"),
        ("{{ v | last }}", {"v": [3, 4]}, "4"),
        ("{{ v | sort | join }}", {"v": [3, 1, 2]}, "1, 2, 3"),
        ("{{ v | yesno }}", {"v": True}, "Yes"),
        ("{{ v | yesno: 'on', 'off' }}", {"v": False}, "off"),
        ("{{ v | wordcount }}", {"v": "a b c d"}, "4"),
        ("{{ v | plural: 'room' }}", {"v": [1, 2]}, "2 rooms"),
        ("{{ v | sum }}", {"v": [1, 2, Decimal("0.5")]}, "3.5"),
        ("{{ v | ceil }}", {"v": Decimal("2.1")}, "3"),
    ],
)
def test_filters(source, data, expected):
    assert render_string(source, data) == expected


def test_date_filters():
    data = {"d": datetime(2026, 3, 4, 10, 30)}
    assert render_string("{{ d | date }}", data) == "04/03/2026"
    assert render_string("{{ d | date: 'long' }}", data) == "Wednesday 4 March 2026"
    assert render_string("{{ d | time }}", data) == "10:30"
    assert render_string("{{ d | date: '%Y' }}", data) == "2026"


def test_date_filter_accepts_iso_string():
    assert render_string("{{ d | date: 'long' }}", {"d": "2026-04-01T08:00"}) == "Wednesday 1 April 2026"


def test_default_stringify_of_values():
    assert render_string("{{ a }} {{ b }} {{ c }}", {"a": True, "b": date(2026, 1, 2), "c": Decimal("1.50")}) == "Yes 02/01/2026 1.50"


def test_selectattr_and_map():
    rows = [{"k": "x", "n": 1}, {"k": "y", "n": 2}, {"k": "x", "n": 3}]
    assert render_string("{{ rows | selectattr: 'k', 'x' | map: 'n' | join }}", {"rows": rows}) == "1, 3"


def test_unknown_filter_raises():
    with pytest.raises(TemplateError):
        render_string("{{ v | sparkle }}", {"v": 1})


def test_if_elif_else():
    source = "{% if n > 10 %}big{% elif n > 5 %}medium{% else %}small{% endif %}"
    assert render_string(source, {"n": 11}) == "big"
    assert render_string(source, {"n": 7}) == "medium"
    assert render_string(source, {"n": 1}) == "small"


def test_boolean_operators_and_not():
    source = "{% if a and not b or c %}yes{% else %}no{% endif %}"
    assert render_string(source, {"a": True, "b": False, "c": False}) == "yes"
    assert render_string(source, {"a": True, "b": True, "c": False}) == "no"
    assert render_string(source, {"a": False, "b": True, "c": True}) == "yes"


def test_in_and_not_in():
    assert render_string("{% if 'x' in items %}y{% endif %}", {"items": ["x"]}) == "y"
    assert render_string("{% if 'z' not in items %}y{% endif %}", {"items": ["x"]}) == "y"


def test_is_tests():
    assert render_string("{% if v is defined %}d{% else %}u{% endif %}") == "u"
    assert render_string("{% if v is not empty %}full{% endif %}", {"v": [1]}) == "full"
    assert render_string("{% if v is none %}none{% endif %}", {"v": None}) == "none"


def test_arithmetic():
    assert render_string("{{ a + b * 2 }}", {"a": 1, "b": 3}) == "7"
    assert render_string("{{ (a + b) * 2 }}", {"a": 1, "b": 3}) == "8"
    assert render_string("{{ a / b }}", {"a": 6, "b": 4}) == "1.5"
    assert render_string("{{ 'n=' + n }}", {"n": 3}) == "n=3"


def test_division_by_zero_is_missing():
    assert render_string("{{ a / b }}", {"a": 1, "b": 0}) == "N/A"


def test_comparison_with_enum_value():
    from inspectdesk.models import Severity

    assert render_string("{% if s == 'major' %}m{% endif %}", {"s": Severity.MAJOR}) == "m"


def test_for_loop_with_loop_variables():
    source = "{% for x in items %}{{ loop.index }}:{{ x }}{% if not loop.last %},{% endif %}{% endfor %}"
    assert render_string(source, {"items": ["a", "b", "c"]}) == "1:a,2:b,3:c"


def test_for_loop_empty_branch():
    assert render_string("{% for x in items %}{{ x }}{% empty %}none{% endfor %}", {"items": []}) == "none"


def test_for_loop_over_dict_with_unpacking():
    assert render_string("{% for k, v in d %}{{ k }}={{ v }};{% endfor %}", {"d": {"a": 1, "b": 2}}) == "a=1;b=2;"


def test_loop_scope_does_not_leak():
    assert render_string("{% for x in items %}{% endfor %}{{ x }}", {"items": [1]}) == "N/A"


def test_set_tag():
    assert render_string("{% set total = items | length %}{{ total }} items", {"items": [1, 2]}) == "2 items"


def test_whitespace_control():
    source = "a  {%- if true -%}   b   {%- endif -%}  c"
    assert render_string(source) == "abc"


def test_comments_are_dropped():
    assert render_string("a{# hidden #}b") == "ab"


def test_include():
    loader = DictLoader({"main": "Head {% include 'part' %} Tail", "part": "[{{ x }}]"})
    assert loader.load("main").render({"x": 5}) == "Head [5] Tail"


def test_include_recursion_is_limited():
    loader = DictLoader({"loop": "{% include 'loop' %}"})
    with pytest.raises(TemplateError):
        loader.load("loop").render({})


def test_sections_and_table_of_contents():
    source = "{% section 'Summary' %}S{% endsection %}{% section 'Findings' %}F{% endsection %}{% section 'Summary' %}T{% endsection %}"
    result = Template(source).render_full({})
    assert result.text == "SFT"
    assert [s.anchor for s in result.sections] == ["summary", "findings", "summary-2"]
    assert result.table_of_contents() == "1. [Summary](#summary)\n2. [Findings](#findings)\n3. [Summary](#summary-2)"


def test_section_number_available_inside():
    assert render_string("{% section 'A' %}{{ section.number }}. {{ section.title }}{% endsection %}") == "1. A"


def test_autoescape_and_safe():
    data = {"v": "<b>x</b>"}
    assert Template("{{ v }}").render(data, autoescape=True) == "&lt;b&gt;x&lt;/b&gt;"
    assert Template("{{ v | safe }}").render(data, autoescape=True) == "<b>x</b>"
    assert render_string("{{ v | escape }}", data) == "&lt;b&gt;x&lt;/b&gt;"


def test_nl2br():
    assert render_string("{{ v | nl2br }}", {"v": "a\nb"}) == "a<br>\nb"


@pytest.mark.parametrize(
    "source",
    [
        "{% if x %}open",
        "{% for x in y %}open",
        "{% endif %}",
        "{% else %}",
        "{% unknown %}",
        "{{ }}",
        "{{ a + }}",
        "{{ a $ b }}",
        "{% for in y %}{% endfor %}",
        "{% include partial %}",
        "{% set = 3 %}",
    ],
)
def test_syntax_errors(source):
    with pytest.raises(TemplateSyntaxError):
        Template(source)


def test_syntax_error_reports_line_number():
    with pytest.raises(TemplateSyntaxError) as info:
        Template("line one\nline two\n{% if %}", name="report")
    assert info.value.line == 3
    assert "report" in str(info.value)


def test_placeholders_listed_in_order():
    template = Template("{{ b }} {% if a %}{{ c.d }}{% endif %} {{ b }}")
    assert template.placeholders() == ["b", "c.d"]


def test_missing_names_are_reported():
    result = Template("{{ a }} {{ b }}").render_full({"a": 1})
    assert result.missing == ["b"]


def test_lint_flags_unknown_filter_and_field():
    template = Template("{{ report.title | shiny }} {% for property in items %}{% endfor %}", name="t")
    messages = [issue.message for issue in lint_template(template, {"report", "property", "items"})]
    assert "Unknown filter 'shiny'" in messages
    assert "Loop variable 'property' hides a template field" in messages


def test_lint_clean_template():
    template = Template("{% for f in findings %}{{ f.room }}{% endfor %}", name="t")
    assert lint_template(template, {"findings"}) == []
