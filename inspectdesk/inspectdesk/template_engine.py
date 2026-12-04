"""A small template language for inspection reports.

Report templates are plain text (Markdown or HTML) with tags:

    {{ property.address | upper }}           output a value, optionally through filters
    {% if report.urgent %} ... {% elif x %} ... {% else %} ... {% endif %}
    {% for f in findings %} ... {% empty %} ... {% endfor %}
    {% set total = findings | length %}
    {% include "partials/footer" %}
    {% section "Findings" %} ... {% endsection %}
    {# comment #}

A dash next to a tag delimiter ({%- or -%}) strips whitespace on that side.

The engine is split into four stages:

1. Lexer       -> turns source text into TEXT / VAR / BLOCK / COMMENT tokens
2. Parser      -> builds a node tree, checking that blocks are balanced
3. Expressions -> a tiny expression language used inside tags
4. Renderer    -> walks the tree with a Context and produces text

Missing values: a placeholder whose value cannot be found renders as the
configured missing marker ("N/A" by default). See VarNode.render.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Callable, Iterable

from .errors import TemplateError, TemplateSyntaxError
from .utils import text as textutil

MISSING_MARKER = "N/A"

# --------------------------------------------------------------------------
# Lexer
# --------------------------------------------------------------------------

TEXT = "text"
VAR = "var"
BLOCK = "block"
COMMENT = "comment"

_TAG_RE = re.compile(r"({{-?.*?-?}}|{%-?.*?-?%}|{#.*?#})", re.DOTALL)


@dataclass
class Token:
    kind: str
    value: str
    line: int
    raw: str = ""
    strip_before: bool = False
    strip_after: bool = False

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Token({self.kind}, {self.value!r}, line={self.line})"


class Lexer:
    def __init__(self, source: str, name: str = "<string>"):
        self.source = source
        self.name = name

    def tokenize(self) -> list[Token]:
        tokens: list[Token] = []
        line = 1
        for piece in _TAG_RE.split(self.source):
            if not piece:
                continue
            token = self._classify(piece, line)
            tokens.append(token)
            line += piece.count("\n")
        self._apply_whitespace_control(tokens)
        return tokens

    def _classify(self, piece: str, line: int) -> Token:
        if piece.startswith("{{") and piece.endswith("}}"):
            inner, before, after = self._strip_markers(piece[2:-2])
            if not inner.strip():
                raise TemplateSyntaxError("Empty placeholder", self.name, line)
            return Token(VAR, inner.strip(), line, piece, before, after)
        if piece.startswith("{%") and piece.endswith("%}"):
            inner, before, after = self._strip_markers(piece[2:-2])
            if not inner.strip():
                raise TemplateSyntaxError("Empty block tag", self.name, line)
            return Token(BLOCK, inner.strip(), line, piece, before, after)
        if piece.startswith("{#") and piece.endswith("#}"):
            return Token(COMMENT, piece[2:-2].strip(), line, piece)
        if "{{" in piece or "{%" in piece:
            raise TemplateSyntaxError("Unclosed tag", self.name, line + piece[: piece.find("{")].count("\n"))
        return Token(TEXT, piece, line, piece)

    @staticmethod
    def _strip_markers(inner: str) -> tuple[str, bool, bool]:
        before = inner.startswith("-")
        after = inner.endswith("-")
        if before:
            inner = inner[1:]
        if after:
            inner = inner[:-1]
        return inner, before, after

    @staticmethod
    def _apply_whitespace_control(tokens: list[Token]) -> None:
        for i, token in enumerate(tokens):
            if token.kind not in (VAR, BLOCK):
                continue
            if token.strip_before and i > 0 and tokens[i - 1].kind == TEXT:
                tokens[i - 1].value = tokens[i - 1].value.rstrip()
            if token.strip_after and i + 1 < len(tokens) and tokens[i + 1].kind == TEXT:
                tokens[i + 1].value = tokens[i + 1].value.lstrip()


# --------------------------------------------------------------------------
# Expressions
# --------------------------------------------------------------------------

_EXPR_TOKEN_RE = re.compile(
    r"""
    \s*(?:
        (?P<number>\d+(?:\.\d+)?)
      | (?P<string>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')
      | (?P<op>==|!=|<=|>=|<|>|\(|\)|\[|\]|,|\||:|\+|-|\*|/|%)
      | (?P<name>[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_0-9][A-Za-z0-9_]*)*)
    )
    """,
    re.VERBOSE,
)

KEYWORDS = {"and", "or", "not", "in", "is", "true", "false", "none", "True", "False", "None"}


class _Missing:
    """Sentinel for a value that could not be resolved."""

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __bool__(self) -> bool:
        return False

    def __repr__(self) -> str:
        return "MISSING"

    def __iter__(self):
        return iter(())

    def __len__(self) -> int:
        return 0


MISSING = _Missing()


@dataclass
class ExprToken:
    kind: str
    value: str


def tokenize_expression(source: str, template: str = "<string>", line: int | None = None) -> list[ExprToken]:
    tokens: list[ExprToken] = []
    pos = 0
    source = source.strip()
    while pos < len(source):
        match = _EXPR_TOKEN_RE.match(source, pos)
        if not match or match.end() == pos:
            raise TemplateSyntaxError(f"Unexpected character {source[pos]!r} in expression {source!r}", template, line)
        pos = match.end()
        kind = match.lastgroup
        value = match.group(kind)
        if kind == "name" and value in KEYWORDS:
            kind = "keyword"
        tokens.append(ExprToken(kind, value))
    return tokens


class Expr:
    def evaluate(self, ctx: "Context") -> Any:  # pragma: no cover - abstract
        raise NotImplementedError

    def names(self) -> set[str]:
        return set()


@dataclass
class Literal(Expr):
    value: Any

    def evaluate(self, ctx: "Context") -> Any:
        return self.value


@dataclass
class Name(Expr):
    path: str

    def evaluate(self, ctx: "Context") -> Any:
        return ctx.resolve(self.path)

    def names(self) -> set[str]:
        return {self.path}


@dataclass
class ListExpr(Expr):
    items: list[Expr]

    def evaluate(self, ctx: "Context") -> Any:
        return [item.evaluate(ctx) for item in self.items]


@dataclass
class Index(Expr):
    target: Expr
    key: Expr

    def evaluate(self, ctx: "Context") -> Any:
        container = self.target.evaluate(ctx)
        key = self.key.evaluate(ctx)
        if container is MISSING:
            return MISSING
        try:
            return container[key]
        except (KeyError, IndexError, TypeError):
            return MISSING


@dataclass
class Unary(Expr):
    op: str
    operand: Expr

    def evaluate(self, ctx: "Context") -> Any:
        value = self.operand.evaluate(ctx)
        if self.op == "not":
            return not value
        if self.op == "-":
            return -_number(value)
        raise TemplateError(f"Unknown unary operator {self.op}")

    def names(self) -> set[str]:
        return self.operand.names()


@dataclass
class Binary(Expr):
    op: str
    left: Expr
    right: Expr

    def evaluate(self, ctx: "Context") -> Any:
        if self.op == "and":
            left = self.left.evaluate(ctx)
            return self.right.evaluate(ctx) if left else left
        if self.op == "or":
            left = self.left.evaluate(ctx)
            return left if left else self.right.evaluate(ctx)
        left = self.left.evaluate(ctx)
        right = self.right.evaluate(ctx)
        if self.op in ("==", "!=") :
            equal = _loose_equal(left, right)
            return equal if self.op == "==" else not equal
        if self.op == "in":
            if right is MISSING:
                return False
            try:
                return left in right
            except TypeError:
                return False
        if self.op == "not in":
            if right is MISSING:
                return True
            try:
                return left not in right
            except TypeError:
                return True
        if left is MISSING or right is MISSING:
            return False if self.op in ("<", ">", "<=", ">=") else MISSING
        if self.op == "<":
            return _compare(left, right) < 0
        if self.op == ">":
            return _compare(left, right) > 0
        if self.op == "<=":
            return _compare(left, right) <= 0
        if self.op == ">=":
            return _compare(left, right) >= 0
        if self.op == "+":
            if isinstance(left, str) or isinstance(right, str):
                return f"{left}{right}"
            return _number(left) + _number(right)
        if self.op == "-":
            return _number(left) - _number(right)
        if self.op == "*":
            return _number(left) * _number(right)
        if self.op == "/":
            divisor = _number(right)
            if divisor == 0:
                return MISSING
            return _number(left) / divisor
        if self.op == "%":
            divisor = _number(right)
            if divisor == 0:
                return MISSING
            return _number(left) % divisor
        raise TemplateError(f"Unknown operator {self.op}")

    def names(self) -> set[str]:
        return self.left.names() | self.right.names()


@dataclass
class FilterCall(Expr):
    target: Expr
    name: str
    args: list[Expr]

    def evaluate(self, ctx: "Context") -> Any:
        value = self.target.evaluate(ctx)
        func = ctx.filters.get(self.name)
        if func is None:
            raise TemplateError(f"Unknown filter '{self.name}'", ctx.template_name)
        args = [arg.evaluate(ctx) for arg in self.args]
        return func(value, *args)

    def names(self) -> set[str]:
        found = self.target.names()
        for arg in self.args:
            found |= arg.names()
        return found


def _number(value: Any) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        return Decimal(int(value))
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise TemplateError(f"Expected a number, got {value!r}")


def _loose_equal(left: Any, right: Any) -> bool:
    if left is MISSING or right is MISSING:
        return left is right
    if hasattr(left, "value") and isinstance(right, str):
        left = left.value
    if hasattr(right, "value") and isinstance(left, str):
        right = right.value
    try:
        if isinstance(left, (int, float, Decimal)) and isinstance(right, (int, float, Decimal)):
            return _number(left) == _number(right)
    except TemplateError:
        return False
    return left == right


def _compare(left: Any, right: Any) -> int:
    if isinstance(left, (int, float, Decimal)) or isinstance(right, (int, float, Decimal)):
        a, b = _number(left), _number(right)
    else:
        a, b = left, right
    try:
        return (a > b) - (a < b)
    except TypeError:
        raise TemplateError(f"Cannot compare {left!r} and {right!r}")


class ExpressionParser:
    """Recursive-descent parser.

    Precedence, lowest first: or, and, not, comparison, additive,
    multiplicative, unary minus, filter, postfix index, primary.
    """

    def __init__(self, source: str, template: str = "<string>", line: int | None = None):
        self.source = source
        self.template = template
        self.line = line
        self.tokens = tokenize_expression(source, template, line)
        self.pos = 0

    # -- helpers ------------------------------------------------------------
    def _peek(self, offset: int = 0) -> ExprToken | None:
        index = self.pos + offset
        return self.tokens[index] if index < len(self.tokens) else None

    def _next(self) -> ExprToken:
        token = self._peek()
        if token is None:
            self._fail("Unexpected end of expression")
        self.pos += 1
        return token

    def _accept(self, kind: str, value: str | None = None) -> ExprToken | None:
        token = self._peek()
        if token and token.kind == kind and (value is None or token.value == value):
            self.pos += 1
            return token
        return None

    def _expect(self, kind: str, value: str | None = None) -> ExprToken:
        token = self._accept(kind, value)
        if token is None:
            found = self._peek()
            self._fail(f"Expected {value or kind}, found {found.value if found else 'end of expression'}")
        return token

    def _fail(self, message: str):
        raise TemplateSyntaxError(f"{message} in {self.source!r}", self.template, self.line)

    # -- grammar ------------------------------------------------------------
    def parse(self) -> Expr:
        expr = self.parse_or()
        if self._peek() is not None:
            self._fail(f"Unexpected token {self._peek().value!r}")
        return expr

    def parse_or(self) -> Expr:
        expr = self.parse_and()
        while self._accept("keyword", "or"):
            expr = Binary("or", expr, self.parse_and())
        return expr

    def parse_and(self) -> Expr:
        expr = self.parse_not()
        while self._accept("keyword", "and"):
            expr = Binary("and", expr, self.parse_not())
        return expr

    def parse_not(self) -> Expr:
        if self._accept("keyword", "not"):
            return Unary("not", self.parse_not())
        return self.parse_comparison()

    def parse_comparison(self) -> Expr:
        expr = self.parse_additive()
        while True:
            token = self._peek()
            if token is None:
                return expr
            if token.kind == "op" and token.value in ("==", "!=", "<", ">", "<=", ">="):
                self.pos += 1
                expr = Binary(token.value, expr, self.parse_additive())
            elif token.kind == "keyword" and token.value == "in":
                self.pos += 1
                expr = Binary("in", expr, self.parse_additive())
            elif token.kind == "keyword" and token.value == "not" and self._peek(1) and self._peek(1).value == "in":
                self.pos += 2
                expr = Binary("not in", expr, self.parse_additive())
            elif token.kind == "keyword" and token.value == "is":
                self.pos += 1
                negate = bool(self._accept("keyword", "not"))
                test_token = self._accept("name") or self._accept("keyword")
                if test_token is None:
                    self._fail("Expected a test name after 'is'")
                expr = self._make_test(expr, test_token.value.lower(), negate)
            else:
                return expr

    def _make_test(self, expr: Expr, test: str, negate: bool) -> Expr:
        tests = {
            "defined": lambda v: v is not MISSING,
            "empty": lambda v: v is MISSING or v in ("", None) or (hasattr(v, "__len__") and len(v) == 0),
            "none": lambda v: v is None,
        }
        if test not in tests:
            self._fail(f"Unknown test '{test}'")
        check = tests[test]

        class _Test(Expr):
            def evaluate(self_inner, ctx):  # noqa: N805 - closure helper
                result = check(expr.evaluate(ctx))
                return not result if negate else result

            def names(self_inner):  # noqa: N805
                return expr.names()

        return _Test()

    def parse_additive(self) -> Expr:
        expr = self.parse_multiplicative()
        while True:
            token = self._peek()
            if token and token.kind == "op" and token.value in ("+", "-"):
                self.pos += 1
                expr = Binary(token.value, expr, self.parse_multiplicative())
            else:
                return expr

    def parse_multiplicative(self) -> Expr:
        expr = self.parse_unary()
        while True:
            token = self._peek()
            if token and token.kind == "op" and token.value in ("*", "/", "%"):
                self.pos += 1
                expr = Binary(token.value, expr, self.parse_unary())
            else:
                return expr

    def parse_unary(self) -> Expr:
        if self._accept("op", "-"):
            return Unary("-", self.parse_unary())
        return self.parse_filtered()

    def parse_filtered(self) -> Expr:
        expr = self.parse_postfix()
        while self._accept("op", "|"):
            name = self._expect("name").value
            args: list[Expr] = []
            if self._accept("op", ":"):
                args.append(self.parse_postfix())
                while self._accept("op", ","):
                    args.append(self.parse_postfix())
            expr = FilterCall(expr, name, args)
        return expr

    def parse_postfix(self) -> Expr:
        expr = self.parse_primary()
        while self._accept("op", "["):
            key = self.parse_or()
            self._expect("op", "]")
            expr = Index(expr, key)
        return expr

    def parse_primary(self) -> Expr:
        token = self._next()
        if token.kind == "number":
            return Literal(Decimal(token.value) if "." in token.value else int(token.value))
        if token.kind == "string":
            return Literal(_unquote(token.value))
        if token.kind == "keyword":
            if token.value in ("true", "True"):
                return Literal(True)
            if token.value in ("false", "False"):
                return Literal(False)
            if token.value in ("none", "None"):
                return Literal(None)
            self._fail(f"Unexpected keyword {token.value!r}")
        if token.kind == "name":
            return Name(token.value)
        if token.kind == "op" and token.value == "(":
            expr = self.parse_or()
            self._expect("op", ")")
            return expr
        if token.kind == "op" and token.value == "[":
            items: list[Expr] = []
            if not self._accept("op", "]"):
                items.append(self.parse_or())
                while self._accept("op", ","):
                    items.append(self.parse_or())
                self._expect("op", "]")
            return ListExpr(items)
        self._fail(f"Unexpected token {token.value!r}")


def _unquote(literal: str) -> str:
    body = literal[1:-1]
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), body)


def parse_expression(source: str, template: str = "<string>", line: int | None = None) -> Expr:
    return ExpressionParser(source, template, line).parse()


# --------------------------------------------------------------------------
# Context
# --------------------------------------------------------------------------


class Context:
    """Variable scopes plus render settings.

    Lookups walk the scope stack from the innermost scope outwards. Dotted
    names are resolved one part at a time against dicts, objects and
    sequences (numeric parts index into lists).
    """

    def __init__(
        self,
        data: dict | None = None,
        filters: dict[str, Callable] | None = None,
        loader: "TemplateLoaderProtocol | None" = None,
        template_name: str = "<string>",
        missing_marker: str = MISSING_MARKER,
        autoescape: bool = False,
    ):
        self.scopes: list[dict] = [dict(data or {})]
        self.filters = dict(DEFAULT_FILTERS)
        if filters:
            self.filters.update(filters)
        self.loader = loader
        self.template_name = template_name
        self.missing_marker = missing_marker
        self.autoescape = autoescape
        self.sections: list[SectionInfo] = []
        self.missing: list[str] = []
        self.include_depth = 0

    def push(self, scope: dict | None = None) -> None:
        self.scopes.append(dict(scope or {}))

    def pop(self) -> None:
        if len(self.scopes) == 1:
            raise TemplateError("Cannot pop the root scope", self.template_name)
        self.scopes.pop()

    def set(self, name: str, value: Any) -> None:
        self.scopes[-1][name] = value

    def lookup_root(self, name: str) -> Any:
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        return MISSING

    def resolve(self, path: str) -> Any:
        parts = path.split(".")
        value = self.lookup_root(parts[0])
        for part in parts[1:]:
            if value is MISSING or value is None:
                return MISSING
            value = _get_attribute(value, part)
        return value

    def note_missing(self, path: str) -> None:
        if path not in self.missing:
            self.missing.append(path)


def _get_attribute(value: Any, part: str) -> Any:
    if isinstance(value, dict):
        return value.get(part, MISSING)
    if isinstance(value, (list, tuple)) and part.isdigit():
        index = int(part)
        return value[index] if index < len(value) else MISSING
    if part.startswith("_"):
        return MISSING
    attr = getattr(value, part, MISSING)
    if callable(attr) and not isinstance(attr, type):
        try:
            return attr()
        except TypeError:
            return MISSING
    return attr


class TemplateLoaderProtocol:  # pragma: no cover - documentation only
    def load(self, name: str) -> "Template":
        raise NotImplementedError


# --------------------------------------------------------------------------
# Nodes
# --------------------------------------------------------------------------


class Node:
    line: int = 0

    def render(self, ctx: Context) -> str:  # pragma: no cover - abstract
        raise NotImplementedError

    def children(self) -> list["Node"]:
        return []

    def walk(self) -> Iterable["Node"]:
        yield self
        for child in self.children():
            yield from child.walk()


@dataclass
class TextNode(Node):
    text: str
    line: int = 0

    def render(self, ctx: Context) -> str:
        return self.text


@dataclass
class VarNode(Node):
    """Output a value.

    Values are converted with `stringify`. When autoescape is on, the output
    is HTML-escaped unless the value went through the `safe` filter.
    """

    expr: Expr
    source: str
    raw: str
    line: int = 0

    def render(self, ctx: Context) -> str:
        value = self.expr.evaluate(ctx)
        if value is MISSING or value is None:
            for name in self.expr.names():
                if ctx.resolve(name) is MISSING:
                    ctx.note_missing(name)
            if "." in self.source.split("|")[0]:
                # Keep nested placeholders visible so template authors can
                # see exactly which field of the record was not supplied.
                return self.raw
            return ctx.missing_marker
        if isinstance(value, SafeText):
            return str(value)
        text = stringify(value)
        if ctx.autoescape:
            return textutil.html_escape(text)
        return text


@dataclass
class IfNode(Node):
    branches: list[tuple[Expr, list[Node]]]
    else_body: list[Node] = field(default_factory=list)
    line: int = 0

    def render(self, ctx: Context) -> str:
        for condition, body in self.branches:
            if _truthy(condition.evaluate(ctx)):
                return render_nodes(body, ctx)
        return render_nodes(self.else_body, ctx)

    def children(self) -> list[Node]:
        nodes: list[Node] = []
        for _, body in self.branches:
            nodes.extend(body)
        nodes.extend(self.else_body)
        return nodes


@dataclass
class LoopInfo:
    index: int
    index0: int
    first: bool
    last: bool
    length: int
    revindex: int

    def cycle(self, *values):
        return values[self.index0 % len(values)] if values else ""


@dataclass
class ForNode(Node):
    targets: list[str]
    iterable: Expr
    body: list[Node]
    empty_body: list[Node] = field(default_factory=list)
    line: int = 0

    def render(self, ctx: Context) -> str:
        items = self.iterable.evaluate(ctx)
        if items is MISSING or items is None:
            items = []
        if isinstance(items, dict):
            items = list(items.items())
        items = list(items)
        if not items:
            return render_nodes(self.empty_body, ctx)
        parts = []
        length = len(items)
        for i, item in enumerate(items):
            scope: dict[str, Any] = {
                "loop": LoopInfo(i + 1, i, i == 0, i == length - 1, length, length - i),
            }
            if len(self.targets) == 1:
                scope[self.targets[0]] = item
            else:
                try:
                    values = list(item)
                except TypeError:
                    raise TemplateError(f"Cannot unpack {item!r} into {', '.join(self.targets)}", ctx.template_name, self.line)
                if len(values) != len(self.targets):
                    raise TemplateError(
                        f"Expected {len(self.targets)} values to unpack, got {len(values)}", ctx.template_name, self.line
                    )
                scope.update(dict(zip(self.targets, values)))
            ctx.push(scope)
            try:
                parts.append(render_nodes(self.body, ctx))
            finally:
                ctx.pop()
        return "".join(parts)

    def children(self) -> list[Node]:
        return list(self.body) + list(self.empty_body)


@dataclass
class SetNode(Node):
    name: str
    expr: Expr
    line: int = 0

    def render(self, ctx: Context) -> str:
        ctx.set(self.name, self.expr.evaluate(ctx))
        return ""


@dataclass
class IncludeNode(Node):
    template_name: str
    line: int = 0

    MAX_DEPTH = 8

    def render(self, ctx: Context) -> str:
        if ctx.loader is None:
            raise TemplateError(f"Cannot include '{self.template_name}' without a loader", ctx.template_name, self.line)
        if ctx.include_depth >= self.MAX_DEPTH:
            raise TemplateError(f"Include depth exceeded at '{self.template_name}'", ctx.template_name, self.line)
        template = ctx.loader.load(self.template_name)
        ctx.include_depth += 1
        previous_name = ctx.template_name
        ctx.template_name = template.name
        try:
            return render_nodes(template.nodes, ctx)
        finally:
            ctx.include_depth -= 1
            ctx.template_name = previous_name


@dataclass
class SectionInfo:
    title: str
    anchor: str
    level: int


@dataclass
class SectionNode(Node):
    title_expr: Expr
    body: list[Node]
    level: int = 2
    line: int = 0

    def render(self, ctx: Context) -> str:
        title = stringify(self.title_expr.evaluate(ctx))
        anchor = textutil.slugify(title) or f"section-{len(ctx.sections) + 1}"
        existing = {s.anchor for s in ctx.sections}
        base, n = anchor, 2
        while anchor in existing:
            anchor = f"{base}-{n}"
            n += 1
        ctx.sections.append(SectionInfo(title, anchor, self.level))
        ctx.push({"section": {"title": title, "anchor": anchor, "number": len(ctx.sections)}})
        try:
            body = render_nodes(self.body, ctx)
        finally:
            ctx.pop()
        return body

    def children(self) -> list[Node]:
        return list(self.body)


def render_nodes(nodes: list[Node], ctx: Context) -> str:
    return "".join(node.render(ctx) for node in nodes)


def _truthy(value: Any) -> bool:
    if value is MISSING:
        return False
    if isinstance(value, Decimal):
        return value != 0
    return bool(value)


# --------------------------------------------------------------------------
# Parser
# --------------------------------------------------------------------------

_FOR_RE = re.compile(r"^for\s+([A-Za-z_][A-Za-z0-9_]*(?:\s*,\s*[A-Za-z_][A-Za-z0-9_]*)*)\s+in\s+(.+)$", re.DOTALL)
_SET_RE = re.compile(r"^set\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+)$", re.DOTALL)
_INCLUDE_RE = re.compile(r"""^include\s+(["'])(.+?)\1$""")
_SECTION_RE = re.compile(r"^section\s+(.+?)(?:\s+level\s+(\d))?$", re.DOTALL)


class Parser:
    def __init__(self, tokens: list[Token], name: str = "<string>"):
        self.tokens = tokens
        self.name = name
        self.pos = 0

    def parse(self) -> list[Node]:
        nodes, end = self._parse_until(set())
        if end is not None:
            raise TemplateSyntaxError(f"Unexpected '{end.value}'", self.name, end.line)
        return nodes

    def _parse_until(self, stop: set[str]) -> tuple[list[Node], Token | None]:
        nodes: list[Node] = []
        while self.pos < len(self.tokens):
            token = self.tokens[self.pos]
            self.pos += 1
            if token.kind == TEXT:
                if token.value:
                    nodes.append(TextNode(token.value, token.line))
            elif token.kind == COMMENT:
                continue
            elif token.kind == VAR:
                nodes.append(self._var(token))
            else:
                keyword = token.value.split(None, 1)[0]
                if keyword in stop:
                    return nodes, token
                nodes.append(self._block(token, keyword))
        return nodes, None

    def _expr(self, source: str, line: int) -> Expr:
        return parse_expression(source, self.name, line)

    def _var(self, token: Token) -> VarNode:
        return VarNode(self._expr(token.value, token.line), token.value, token.raw, token.line)

    def _block(self, token: Token, keyword: str) -> Node:
        handler = {
            "if": self._if,
            "for": self._for,
            "set": self._set,
            "include": self._include,
            "section": self._section,
        }.get(keyword)
        if handler is None:
            if keyword in {"elif", "else", "endif", "endfor", "empty", "endsection"}:
                raise TemplateSyntaxError(f"'{keyword}' without a matching opening tag", self.name, token.line)
            raise TemplateSyntaxError(f"Unknown tag '{keyword}'", self.name, token.line)
        return handler(token)

    def _require_end(self, end: Token | None, opener: Token, expected: str) -> Token:
        if end is None:
            raise TemplateSyntaxError(f"Missing '{expected}' for tag opened", self.name, opener.line)
        return end

    def _if(self, token: Token) -> IfNode:
        condition = token.value[2:].strip()
        if not condition:
            raise TemplateSyntaxError("'if' needs a condition", self.name, token.line)
        branches: list[tuple[Expr, list[Node]]] = []
        else_body: list[Node] = []
        current_expr = self._expr(condition, token.line)
        while True:
            body, end = self._parse_until({"elif", "else", "endif"})
            end = self._require_end(end, token, "endif")
            keyword = end.value.split(None, 1)[0]
            if keyword == "elif":
                branches.append((current_expr, body))
                rest = end.value[4:].strip()
                if not rest:
                    raise TemplateSyntaxError("'elif' needs a condition", self.name, end.line)
                current_expr = self._expr(rest, end.line)
                continue
            branches.append((current_expr, body))
            if keyword == "else":
                else_body, end = self._parse_until({"endif"})
                end = self._require_end(end, token, "endif")
                if end.value.split(None, 1)[0] != "endif":
                    raise TemplateSyntaxError("Expected 'endif'", self.name, end.line)
            break
        return IfNode(branches, else_body, token.line)

    def _for(self, token: Token) -> ForNode:
        match = _FOR_RE.match(token.value)
        if not match:
            raise TemplateSyntaxError(f"Invalid for tag '{token.value}'", self.name, token.line)
        targets = [t.strip() for t in match.group(1).split(",")]
        iterable = self._expr(match.group(2), token.line)
        body, end = self._parse_until({"empty", "endfor"})
        end = self._require_end(end, token, "endfor")
        empty_body: list[Node] = []
        if end.value.split(None, 1)[0] == "empty":
            empty_body, end = self._parse_until({"endfor"})
            self._require_end(end, token, "endfor")
        return ForNode(targets, iterable, body, empty_body, token.line)

    def _set(self, token: Token) -> SetNode:
        match = _SET_RE.match(token.value)
        if not match:
            raise TemplateSyntaxError(f"Invalid set tag '{token.value}'", self.name, token.line)
        return SetNode(match.group(1), self._expr(match.group(2), token.line), token.line)

    def _include(self, token: Token) -> IncludeNode:
        match = _INCLUDE_RE.match(token.value)
        if not match:
            raise TemplateSyntaxError("include needs a quoted template name", self.name, token.line)
        return IncludeNode(match.group(2), token.line)

    def _section(self, token: Token) -> SectionNode:
        match = _SECTION_RE.match(token.value)
        if not match:
            raise TemplateSyntaxError("section needs a title", self.name, token.line)
        title = self._expr(match.group(1), token.line)
        level = int(match.group(2) or 2)
        body, end = self._parse_until({"endsection"})
        self._require_end(end, token, "endsection")
        return SectionNode(title, body, level, token.line)


# --------------------------------------------------------------------------
# Filters
# --------------------------------------------------------------------------


class SafeText(str):
    """Marks text that must not be escaped again."""


def stringify(value: Any) -> str:
    if value is MISSING or value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, datetime):
        return value.strftime("%d/%m/%Y %H:%M")
    if isinstance(value, date):
        return value.strftime("%d/%m/%Y")
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, float):
        return f"{value:g}"
    if hasattr(value, "value") and isinstance(getattr(value, "value"), str):
        return value.value
    if isinstance(value, (list, tuple, set)):
        return ", ".join(stringify(v) for v in value)
    return str(value)


def f_upper(value: Any) -> str:
    return stringify(value).upper()


def f_lower(value: Any) -> str:
    return stringify(value).lower()


def f_title(value: Any) -> str:
    return textutil.title_case(stringify(value))


def f_capitalize(value: Any) -> str:
    text = stringify(value)
    return text[:1].upper() + text[1:]


def f_default(value: Any, fallback: Any = "") -> Any:
    if value is MISSING or value is None or value == "":
        return fallback
    return value


def f_length(value: Any) -> int:
    if value is MISSING or value is None:
        return 0
    try:
        return len(value)
    except TypeError:
        return 0


def f_join(value: Any, separator: str = ", ") -> str:
    if value is MISSING or value is None:
        return ""
    return separator.join(stringify(v) for v in value)


def f_truncate(value: Any, limit: int = 80) -> str:
    return textutil.truncate_chars(stringify(value), int(limit))


def f_words(value: Any, limit: int = 50) -> str:
    return textutil.truncate_words(stringify(value), int(limit))


def f_escape(value: Any) -> SafeText:
    return SafeText(textutil.html_escape(stringify(value)))


def f_safe(value: Any) -> SafeText:
    return SafeText(stringify(value))


def f_date(value: Any, fmt: str = "%d/%m/%Y") -> str:
    if value is MISSING or value is None:
        return ""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return value
    if fmt == "long" and isinstance(value, (date, datetime)):
        from .utils.dates import format_date_long

        return format_date_long(value if not isinstance(value, datetime) else value.date())
    return value.strftime(fmt)


def f_time(value: Any) -> str:
    if isinstance(value, datetime):
        return value.strftime("%H:%M")
    return stringify(value)


def f_currency(value: Any, symbol: str = "£") -> str:
    if value is MISSING or value is None or value == "":
        return ""
    amount = _number(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    sign = "-" if amount < 0 else ""
    whole, _, frac = f"{abs(amount):.2f}".partition(".")
    groups = []
    while len(whole) > 3:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    groups.insert(0, whole)
    return f"{sign}{symbol}{','.join(groups)}.{frac}"


def f_round(value: Any, places: int = 0) -> Any:
    number = _number(value)
    quantum = Decimal(1).scaleb(-int(places))
    rounded = number.quantize(quantum, rounding=ROUND_HALF_UP)
    return int(rounded) if int(places) == 0 else rounded


def f_percent(value: Any, places: int = 0) -> str:
    number = _number(value) * 100
    return f"{f_round(number, places)}%"


def f_replace(value: Any, old: str, new: str) -> str:
    return stringify(value).replace(str(old), str(new))


def f_first(value: Any) -> Any:
    try:
        return next(iter(value))
    except (StopIteration, TypeError):
        return MISSING


def f_last(value: Any) -> Any:
    try:
        items = list(value)
    except TypeError:
        return MISSING
    return items[-1] if items else MISSING


def f_sort(value: Any, attribute: str | None = None, reverse: bool = False) -> list:
    if value is MISSING or value is None:
        return []
    items = list(value)
    if attribute:
        def key(item):
            found = _get_attribute(item, attribute)
            if hasattr(found, "rank"):
                return found.rank
            return found if found is not MISSING else ""

        return sorted(items, key=key, reverse=bool(reverse))
    return sorted(items, reverse=bool(reverse))


def f_selectattr(value: Any, attribute: str, expected: Any = True) -> list:
    if value is MISSING or value is None:
        return []
    out = []
    for item in value:
        found = _get_attribute(item, attribute)
        if _loose_equal(found, expected):
            out.append(item)
    return out


def f_map(value: Any, attribute: str) -> list:
    if value is MISSING or value is None:
        return []
    return [_get_attribute(item, attribute) for item in value]


def f_sum(value: Any, attribute: str | None = None) -> Decimal:
    total = Decimal(0)
    if value is MISSING or value is None:
        return total
    for item in value:
        part = _get_attribute(item, attribute) if attribute else item
        if part is MISSING or part is None:
            continue
        total += _number(part)
    return total


def f_plural(value: Any, singular: str, plural: str | None = None) -> str:
    count = f_length(value) if not isinstance(value, (int, Decimal)) else int(value)
    return textutil.pluralise(count, singular, plural)


def f_yesno(value: Any, yes: str = "Yes", no: str = "No") -> str:
    return yes if _truthy(value) else no


def f_nl2br(value: Any) -> SafeText:
    escaped = textutil.html_escape(stringify(value))
    return SafeText(escaped.replace("\n", "<br>\n"))


def f_indent(value: Any, spaces: int = 2) -> str:
    return textutil.indent(stringify(value), int(spaces))


def f_wordcount(value: Any) -> int:
    return textutil.word_count(stringify(value))


def f_ceil(value: Any) -> int:
    return math.ceil(_number(value))


def f_markdown_escape(value: Any) -> str:
    return textutil.markdown_escape(stringify(value))


DEFAULT_FILTERS: dict[str, Callable] = {
    "upper": f_upper,
    "lower": f_lower,
    "title": f_title,
    "capitalize": f_capitalize,
    "default": f_default,
    "length": f_length,
    "join": f_join,
    "truncate": f_truncate,
    "words": f_words,
    "escape": f_escape,
    "e": f_escape,
    "safe": f_safe,
    "date": f_date,
    "time": f_time,
    "currency": f_currency,
    "round": f_round,
    "percent": f_percent,
    "replace": f_replace,
    "first": f_first,
    "last": f_last,
    "sort": f_sort,
    "selectattr": f_selectattr,
    "map": f_map,
    "sum": f_sum,
    "plural": f_plural,
    "yesno": f_yesno,
    "nl2br": f_nl2br,
    "indent": f_indent,
    "wordcount": f_wordcount,
    "ceil": f_ceil,
    "md": f_markdown_escape,
}


# --------------------------------------------------------------------------
# Template
# --------------------------------------------------------------------------


@dataclass
class RenderResult:
    text: str
    sections: list[SectionInfo]
    missing: list[str]

    def table_of_contents(self, markdown: bool = True) -> str:
        lines = []
        for number, section in enumerate(self.sections, start=1):
            pad = "  " * max(0, section.level - 2)
            if markdown:
                lines.append(f"{pad}{number}. [{section.title}](#{section.anchor})")
            else:
                lines.append(f"{pad}{number}. {section.title}")
        return "\n".join(lines)


class Template:
    def __init__(self, source: str, name: str = "<string>", loader: TemplateLoaderProtocol | None = None):
        self.source = source
        self.name = name
        self.loader = loader
        self.nodes = Parser(Lexer(source, name).tokenize(), name).parse()

    def render(
        self,
        data: dict | None = None,
        *,
        filters: dict[str, Callable] | None = None,
        missing_marker: str = MISSING_MARKER,
        autoescape: bool = False,
    ) -> str:
        return self.render_full(data, filters=filters, missing_marker=missing_marker, autoescape=autoescape).text

    def render_full(
        self,
        data: dict | None = None,
        *,
        filters: dict[str, Callable] | None = None,
        missing_marker: str = MISSING_MARKER,
        autoescape: bool = False,
    ) -> RenderResult:
        ctx = Context(data, filters, self.loader, self.name, missing_marker, autoescape)
        try:
            text = render_nodes(self.nodes, ctx)
        except TemplateError:
            raise
        except RecursionError:
            raise TemplateError("Template recursion too deep", self.name)
        return RenderResult(text, list(ctx.sections), list(ctx.missing))

    def placeholders(self) -> list[str]:
        """Every variable name referenced by an output tag, in order of appearance."""
        names: list[str] = []
        for node in self._all_nodes():
            if isinstance(node, VarNode):
                for name in sorted(node.expr.names()):
                    if name not in names:
                        names.append(name)
        return names

    def includes(self) -> list[str]:
        return [node.template_name for node in self._all_nodes() if isinstance(node, IncludeNode)]

    def _all_nodes(self) -> Iterable[Node]:
        for node in self.nodes:
            yield from node.walk()


def render_string(source: str, data: dict | None = None, **options) -> str:
    return Template(source).render(data, **options)


# --------------------------------------------------------------------------
# Template linting
# --------------------------------------------------------------------------


@dataclass
class LintIssue:
    template: str
    line: int
    message: str
    level: str = "warning"

    def __str__(self) -> str:
        return f"{self.template}:{self.line}: {self.level}: {self.message}"


def lint_template(template: Template, known_roots: set[str] | None = None) -> list[LintIssue]:
    """Static checks that catch common authoring mistakes.

    * unknown filters
    * placeholders whose root name is not one of `known_roots`
    * sections with an empty body
    * `for` loops whose target shadows a known root
    """
    issues: list[LintIssue] = []
    known_roots = set(known_roots or ())
    loop_names: set[str] = {"loop", "section"}
    for node in template._all_nodes():
        if isinstance(node, ForNode):
            for target in node.targets:
                if target in known_roots:
                    issues.append(LintIssue(template.name, node.line, f"Loop variable '{target}' hides a template field"))
                loop_names.add(target)
        if isinstance(node, SetNode):
            loop_names.add(node.name)
        if isinstance(node, SectionNode) and not any(
            not isinstance(child, TextNode) or child.text.strip() for child in node.body
        ):
            issues.append(LintIssue(template.name, node.line, "Section has no content"))
        exprs: list[Expr] = []
        if isinstance(node, VarNode):
            exprs.append(node.expr)
        elif isinstance(node, IfNode):
            exprs.extend(cond for cond, _ in node.branches)
        elif isinstance(node, ForNode):
            exprs.append(node.iterable)
        for expr in exprs:
            for filter_name in _filter_names(expr):
                if filter_name not in DEFAULT_FILTERS:
                    issues.append(LintIssue(template.name, node.line, f"Unknown filter '{filter_name}'", "error"))
            if known_roots:
                for name in expr.names():
                    root = name.split(".")[0]
                    if root not in known_roots and root not in loop_names:
                        issues.append(LintIssue(template.name, node.line, f"Unknown field '{name}'"))
    return issues


def _filter_names(expr: Expr) -> list[str]:
    found: list[str] = []
    stack = [expr]
    while stack:
        current = stack.pop()
        if isinstance(current, FilterCall):
            found.append(current.name)
            stack.append(current.target)
            stack.extend(current.args)
        elif isinstance(current, Binary):
            stack.extend([current.left, current.right])
        elif isinstance(current, Unary):
            stack.append(current.operand)
        elif isinstance(current, Index):
            stack.extend([current.target, current.key])
        elif isinstance(current, ListExpr):
            stack.extend(current.items)
    return found
