"""First of three SQL defences: validates the parsed query, never its text.

The executed SQL is generated from the validated tree, so nothing that the parser did not
understand can reach the database. The other two defences are the read-only database role with a
statement timeout and the enforced row limit.
"""

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

ERP_SCHEMA = "erp"
MAX_ROWS = 200

_ALLOWED_FUNCTIONS: tuple[type[exp.Expr], ...] = (
    # aggregates
    exp.Count,
    exp.Sum,
    exp.Avg,
    exp.Min,
    exp.Max,
    exp.Stddev,
    exp.PercentileCont,
    # numbers and nulls
    exp.Coalesce,
    exp.Nullif,
    exp.Greatest,
    exp.Least,
    exp.Round,
    exp.Abs,
    exp.Ceil,
    exp.Floor,
    # strings
    exp.Lower,
    exp.Upper,
    exp.Trim,
    exp.Length,
    exp.Substring,
    exp.Concat,
    # dates: date_trunc, extract, now, current_date, to_char
    exp.TimestampTrunc,
    exp.Extract,
    exp.CurrentTimestamp,
    exp.CurrentDate,
    exp.TimeToStr,
    exp.Cast,
    exp.Case,
    # operators and predicates that sqlglot models as functions
    exp.And,
    exp.Or,
    exp.Exists,
)
_ALLOWED_UNMODELLED = {"age"}
_FORBIDDEN_NODES: tuple[type[exp.Expr], ...] = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.TruncateTable,
    exp.Command,
    exp.Into,
    exp.Lock,
)


class GuardRejection(Exception):
    """The query is not allowed; the message tells the model what to change."""


def guard(sql: str, max_rows: int = MAX_ROWS) -> tuple[str, int]:
    """Validate a query; return the SQL to execute and the row cap it enforces (plus one)."""
    try:
        statements = [statement for statement in sqlglot.parse(sql, read="postgres") if statement]
    except SqlglotError as error:
        raise GuardRejection(f"the query cannot be parsed: {str(error)[:200]}") from error
    if len(statements) != 1:
        raise GuardRejection(f"exactly one statement is allowed, found {len(statements)}")
    query = statements[0]
    if not isinstance(query, exp.Select | exp.Union):
        raise GuardRejection(f"only SELECT is allowed, found {query.key.upper()}")
    for node in query.walk():
        _check_node(node)
    cap = max(1, min(max_rows, MAX_ROWS))
    wrapped = exp.select("*").from_(exp.Subquery(this=query, alias="q")).limit(cap + 1)
    return wrapped.sql(dialect="postgres", comments=False), cap


def _check_node(node: exp.Expr) -> None:
    if isinstance(node, _FORBIDDEN_NODES):
        raise GuardRejection(f"{node.key.upper()} is not allowed")
    if isinstance(node, exp.Func):
        _check_function(node)
    if isinstance(node, exp.Table):
        _check_table(node)


def _check_function(node: exp.Func) -> None:
    if isinstance(node, exp.Anonymous):
        if node.name.lower() not in _ALLOWED_UNMODELLED:
            raise GuardRejection(f"function {node.name} not allowed")
    elif isinstance(node, exp.If):
        if not isinstance(node.parent, exp.Case):
            raise GuardRejection("function if not allowed")
    elif type(node) not in _ALLOWED_FUNCTIONS:
        raise GuardRejection(f"function {node.sql_name().lower()} not allowed")


def _check_table(table: exp.Table) -> None:
    if isinstance(table.this, exp.Func):
        # A set-returning function in FROM: the function check decides.
        return
    if table.catalog:
        raise GuardRejection("cross-database references are not allowed")
    if table.db == ERP_SCHEMA:
        return
    if table.db:
        raise GuardRejection(f"schema {table.db} is not allowed, only {ERP_SCHEMA}")
    if _resolved(table.this) not in _visible_ctes(table):
        raise GuardRejection(f"table {table.name} must be written as {ERP_SCHEMA}.{table.name}")


def _resolved(identifier: exp.Expr) -> str:
    """The name Postgres looks up: unquoted identifiers are folded to lower case (ASCII only)."""
    if identifier.args.get("quoted"):
        return identifier.name
    return "".join(char.lower() if char.isascii() else char for char in identifier.name)


def _cte_names(ctes: list[exp.Expr]) -> set[str]:
    return {_resolved(cte.args["alias"].this) for cte in ctes}


def _visible_ctes(table: exp.Table) -> set[str]:
    """Names of the CTEs in scope at this reference.

    A name that is out of scope would silently resolve to a system catalog instead.
    """
    names: set[str] = set()
    node: exp.Expr = table
    while node.parent is not None:
        parent = node.parent
        if isinstance(parent, exp.With):
            earlier = parent.expressions
            if not parent.args.get("recursive"):
                earlier = earlier[: earlier.index(node)]
            names |= _cte_names(earlier)
            if parent.parent is None:
                break
            node = parent.parent
            continue
        with_clause = parent.args.get("with_")
        if with_clause is not None:
            names |= _cte_names(with_clause.expressions)
        node = parent
    return names
