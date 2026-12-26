from __future__ import annotations

import re

ALLOWED_TABLES = frozenset({
    "v_sales", "v_sale_lines", "v_inventory", "v_products", "v_purchases",
})

ALLOWED_FUNCTIONS = frozenset({
    "sum", "avg", "min", "max", "count", "round", "abs", "ceil", "floor",
    "greatest", "least", "stddev", "variance", "percentile_cont", "mode",
    "coalesce", "nullif", "case", "cast", "nvl",
    "date_trunc", "date_part", "extract", "age", "now", "to_char", "to_date",
    "make_date", "generate_series",
    "lower", "upper", "trim", "btrim", "ltrim", "rtrim", "concat", "concat_ws",
    "substring", "substr", "length", "replace", "split_part", "position",
    "left", "right", "lpad", "rpad", "initcap",
    "row_number", "rank", "dense_rank", "lag", "lead", "ntile",
    "first_value", "last_value", "nth_value", "over", "partition",
    "numeric", "integer", "bigint", "text", "date", "timestamp", "interval",
    "boolean", "float", "decimal", "real", "char", "varchar",
})

_STRING_LITERAL = re.compile(r"'(?:[^']|'')*'")
_LINE_COMMENT = re.compile(r"--[^\n]*")
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)

_FROM_CLAUSE = re.compile(r"\b(?:from|join)\s+(.+?)(?=\b(?:where|group|order|having|limit|offset|window|union|intersect|except|join|on|using|left|right|inner|outer|full|cross|lateral)\b|\)|$)", re.I | re.S)
_IDENTIFIER_HEAD = re.compile(r"^([a-zA-Z_][a-zA-Z0-9_$]*(?:\.[a-zA-Z_][a-zA-Z0-9_$]*)*)")
_CTE_NAME = re.compile(r"\b([a-zA-Z_][a-zA-Z0-9_]*)\s+as\s*\(", re.I)
_FUNCTION_CALL = re.compile(r"\b([a-zA-Z_][a-zA-Z0-9_$]*)\s*\(")
_STATEMENT_START = re.compile(r"^\s*(select|with)\b", re.I)

_NON_FUNCTION_KEYWORDS = frozenset({
    "select", "from", "where", "and", "or", "not", "in", "exists", "all", "any",
    "values", "on", "using", "when", "then", "else", "end", "as", "by",
    "group", "order", "having", "limit", "offset", "union", "intersect",
    "except", "join", "inner", "left", "right", "full", "outer", "cross",
    "lateral", "with", "distinct", "filter", "within", "between", "like",
    "ilike", "is", "null", "true", "false", "asc", "desc", "nulls", "first",
    "last", "returning", "window", "partition", "over", "rows", "range",
    "preceding", "following", "unbounded", "current", "row",
})


class SqlRejected(Exception):
    pass

def _strip_noise(sql: str) -> str:
    out = _BLOCK_COMMENT.sub(" ", sql)
    out = _LINE_COMMENT.sub(" ", out)
    return _STRING_LITERAL.sub("''", out)


def _table_refs(stripped: str) -> set[str]:
    refs: set[str] = set()
    for clause in _FROM_CLAUSE.findall(stripped):
        for item in clause.split(","):
            item = item.strip().lstrip("(").strip()
            if not item:
                continue
            m = _IDENTIFIER_HEAD.match(item)
            if m:
                refs.add(m.group(1).lower())
    return refs


def _function_refs(stripped: str) -> set[str]:
    return {
        name.lower() for name in _FUNCTION_CALL.findall(stripped)
        if name.lower() not in _NON_FUNCTION_KEYWORDS
    }


def validate(sql: str) -> str:
    if not sql or not sql.strip():
        raise SqlRejected("Empty query.")

    statement = sql.strip().rstrip(";").strip()
    stripped = _strip_noise(statement)

    if not _STATEMENT_START.match(stripped):
        raise SqlRejected("Only a single read-only SELECT is allowed.")

    if ";" in stripped:
        raise SqlRejected("Only one statement is allowed.")

    cte_names = {c.lower() for c in _CTE_NAME.findall(stripped)}
    table_refs = _table_refs(stripped)

    unknown_tables = sorted(
        t for t in table_refs
        if t not in ALLOWED_TABLES and t not in cte_names
    )
    if unknown_tables:
        raise SqlRejected(f"Table(s) not available: {', '.join(unknown_tables)}")

    if not (table_refs & ALLOWED_TABLES):
        raise SqlRejected("Query must read from an available view.")

    unknown_functions = sorted(
        f for f in _function_refs(stripped)
        if f not in ALLOWED_FUNCTIONS and f not in cte_names
    )
    if unknown_functions:
        raise SqlRejected(f"Function(s) not available: {', '.join(unknown_functions)}")

    return statement
