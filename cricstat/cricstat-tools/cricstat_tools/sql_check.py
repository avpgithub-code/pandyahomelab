"""Layer 1 of run_sql: is this query one we allow? Runs only inside sql_worker's limited process,
because some short inputs make sqlglot take exponential time (DECIMAL(DECIMAL(...). Imports nothing
from this package, so the worker can load it alone."""
import re
from typing import Dict, Iterable, List, Set, Tuple

import sqlglot
from sqlglot import exp

MAX_BYTES = 1500
MAX_DEPTH = 10
MAX_SOURCES = 4                  # views and subqueries read, so joins can't multiply without end

VIEWS = {
    "v_player_batting": "player_key, player_id, name, scope, gender, matches, innings, not_outs, "
                        "runs, balls_faced, high_score, high_score_not_out, average, strike_rate, "
                        "hundreds, fifties, ducks, fours, sixes, first_date, last_date",
    "v_player_bowling": "player_key, player_id, name, scope, gender, matches, innings, "
                        "legal_balls, overs_display, maidens, runs_conceded, wickets, average, "
                        "economy, strike_rate, best_bowling_wkts, best_bowling_runs, "
                        "four_wkt_hauls, five_wkt_hauls",
    "v_player_fielding": "player_key, player_id, name, scope, gender, matches, catches, "
                         "stumpings, run_outs, dismissals",
    "v_player_phase": "player_key, format_key, phase, phase_label, bat_runs, bat_balls, bat_outs, "
                      "bat_strike_rate, bowl_balls, bowl_runs, bowl_wkts, bowl_economy",
    "v_team_record": "team_key, team, gender, format_key, matches, won, lost, tied, drawn, "
                     "no_result, win_pct",
    "v_head_to_head": "team_key, opponent_key, opponent, format_key, matches, won, lost, win_pct, "
                      "last_played",
}
# A player has one row per scope (ODI, ALL, ipl...), so a query that ignores scope counts the same
# runs several times over.
PER_SCOPE = {"v_player_batting", "v_player_bowling", "v_player_fielding"}

FUNCTIONS = frozenset("""abs avg coalesce count dense_rank ifnull iif length like lower max min
    nullif rank round row_number sum total upper""".split())

# Things sqlglot and SQLite can read differently (nested comments, the many ways to quote a name),
# and double quotes, which SQLite quietly turns into text when the name is misspelled.
_AMBIGUOUS = re.compile(r'--|/\*|["`\[\]\\]|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')

_ALLOWED = frozenset((
    exp.Select, exp.From, exp.Join, exp.Where, exp.Group, exp.Having, exp.Order, exp.Ordered,
    exp.Limit, exp.Offset, exp.Distinct, exp.With, exp.CTE, exp.Subquery, exp.Table,
    exp.TableAlias, exp.Alias, exp.Column, exp.Identifier, exp.Star, exp.Literal, exp.Null,
    exp.Boolean, exp.Paren, exp.Tuple, exp.Union, exp.Intersect, exp.Except, exp.Exists,
    exp.And, exp.Or, exp.Not, exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.Is, exp.In,
    exp.Between, exp.Like, exp.Add, exp.Sub, exp.Mul, exp.Div, exp.Mod, exp.Neg, exp.Case, exp.If,
    exp.Cast, exp.DataType, exp.Window,
    exp.Abs, exp.Avg, exp.Coalesce, exp.Count, exp.Length, exp.Lower, exp.Max, exp.Min, exp.Nullif,
    exp.Round, exp.RowNumber, exp.Sum, exp.Upper))
_CASTS = {exp.DataType.Type.INT, exp.DataType.Type.FLOAT, exp.DataType.Type.DOUBLE,
          exp.DataType.Type.TEXT}


class Refused(Exception):
    """The reason is written for the agent to act on."""


def _depth(query: str) -> int:
    deepest = level = 0
    for ch in query:
        level += (ch == "(") - (ch == ")")
        deepest = max(deepest, level)
    return deepest


def _conjuncts(node) -> list:
    """The conditions that must all hold: split at AND, never inside OR or NOT."""
    while isinstance(node, exp.Paren):
        node = node.this
    if isinstance(node, exp.And):
        return _conjuncts(node.this) + _conjuncts(node.expression)
    return [node] if node is not None else []


def _is_scope(node) -> bool:
    return isinstance(node, exp.Column) and node.name.lower() == "scope"


def _one_scope_each(select: exp.Select, views: Set[str]) -> bool:
    """Is every one of `views` (names used in this SELECT) held to a scope? By a filter, by GROUP BY
    scope, by showing scope next to unsummed rows, or by having the same scope as one that is."""
    held: Set[str] = set()
    same = []                                             # (a, b): if a is held, so is b

    def hold(column) -> None:
        # Without a prefix SQLite accepts `scope` only when it can mean just one thing.
        held.update({column.table.lower()} if column.table else views)

    def read(conditions, only=None) -> None:
        """`only`: a LEFT JOIN's ON limits the joined side, not the other."""
        for c in conditions:
            if isinstance(c, exp.EQ):
                for x, y in ((c.this, c.expression), (c.expression, c.this)):
                    if not _is_scope(x) or (only and x.table.lower() != only):
                        continue
                    if isinstance(y, exp.Literal) and y.is_string:
                        hold(x)
                    elif _is_scope(y) and y.table:
                        same.append((y.table.lower(), x.table.lower()))
            elif isinstance(c, exp.In) and _is_scope(c.this) and not (
                    only and c.this.table.lower() != only):
                values = c.expressions
                if values and all(isinstance(v, exp.Literal) and v.is_string for v in values) and (
                        len(values) == 1 or not {"ALL", "LEAGUES"} & {v.name for v in values}):
                    hold(c.this)

    where = select.args.get("where")
    read(_conjuncts(where.this) if where else [])
    previous = [select.args["from"].this.alias_or_name.lower()]
    for join in select.args.get("joins") or []:
        name, side = join.this.alias_or_name.lower(), (join.side or "").upper()
        if side in ("", "LEFT"):
            read(_conjuncts(join.args.get("on")), only=name if side else None)
            if any(i.name.lower() == "scope" for i in join.args.get("using") or []):
                same += [(p, name) for p in previous]
                same += [] if side else [(name, p) for p in previous]
        previous.append(name)

    shown = select.expressions
    group = select.args.get("group")
    for g in group.expressions if group else []:
        if isinstance(g, exp.Literal) and g.name.isdigit() and 0 < int(g.name) <= len(shown):
            g = shown[int(g.name) - 1].unalias()
        elif isinstance(g, exp.Column) and not g.table:
            g = next((e.this for e in shown if isinstance(e, exp.Alias)
                      and e.alias.lower() == g.name.lower()), g)
        if _is_scope(g):
            hold(g)
    summed = group or any(
        isinstance(n, exp.AggFunc) or (isinstance(n, exp.Anonymous) and n.name.lower() == "total")
        for e in shown for n in e.find_all(exp.AggFunc, exp.Anonymous))
    if not summed and not select.find_ancestor(exp.Subquery, exp.CTE, exp.Exists, exp.In):
        for e in shown:
            if _is_scope(e.unalias()):
                hold(e.unalias())
            elif e.is_star:
                held.update({e.table.lower()} if isinstance(e, exp.Column) else views)

    for _ in views:                                       # a = b, b = c: follow the chain
        held |= {b for a, b in same if a in held or a not in views}
    return views <= held


def _picks_scopes(tree: exp.Expression) -> bool:
    """A guard against wrong totals, not against attackers."""
    by_select: Dict[int, Tuple[exp.Select, Set[str]]] = {}
    for table in tree.find_all(exp.Table):
        if table.name.lower() in PER_SCOPE:
            select = table.parent.parent
            if not isinstance(table.parent, (exp.From, exp.Join)) or not isinstance(
                    select, exp.Select):
                return False
            by_select.setdefault(id(select), (select, set()))[1].add(table.alias_or_name.lower())
    return all(_one_scope_each(select, views) for select, views in by_select.values())


def check(query: str, real_names: Iterable[str]) -> None:
    """Raise Refused unless every part of the query is on a list of what is allowed. `real_names`
    are the database's own tables and views, which a WITH clause may not impersonate."""
    if len(query.encode("utf-8", "replace")) > MAX_BYTES:
        raise Refused("The query is too long; at most %d bytes." % MAX_BYTES)
    if _AMBIGUOUS.search(query):
        raise Refused("Write the query without comments, backslashes or quoted names. Text goes "
                      "in single quotes.")
    if _depth(query) > MAX_DEPTH:
        raise Refused("The query is nested too deeply.")
    try:
        statements = [s for s in sqlglot.parse(query, read="sqlite") if s is not None]
    except RecursionError:
        raise Refused("The query is nested too deeply.") from None
    except sqlglot.errors.SqlglotError:
        raise Refused("The query could not be read as SQL.") from None
    if len(statements) != 1:
        raise Refused("Send exactly one SELECT statement.")
    tree = statements[0]
    if not isinstance(tree, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        raise Refused("Only SELECT is allowed.")

    # WITH only at the very start: a name defined deeper down would look valid outside its scope.
    ctes = set()
    taken = {n.lower() for n in real_names} | set(VIEWS)
    for clause in tree.find_all(exp.With):
        if clause.parent is not tree:
            raise Refused("Put a WITH clause only at the start of the query.")
        if clause.args.get("recursive"):
            raise Refused("Recursive queries are not allowed.")
        for cte in clause.expressions:
            name = cte.alias.lower()
            if name in taken or name in ctes:
                raise Refused("Give each WITH clause a name of its own, not a table's or view's.")
            ctes.add(name)
        # SQLite recurses without the word RECURSIVE, so a name may only be used after its clause.
        later: Set[str] = set()
        for cte in reversed(clause.expressions):
            later.add(cte.alias.lower())
            if any(t.name.lower() in later for t in cte.this.find_all(exp.Table)):
                raise Refused("A WITH clause can only read the ones before it.")

    views: List[str] = []
    sources = 0
    for node in tree.walk():
        if isinstance(node, exp.Anonymous):
            if node.name.lower() not in FUNCTIONS:
                raise Refused("The function %s is not allowed." % node.name[:40])
        elif type(node) not in _ALLOWED:
            raise Refused("%s is not allowed here." % type(node).__name__)
        elif isinstance(node, exp.In) and node.args.get("field"):
            raise Refused("Put the values after IN in brackets.")     # SQLite: IN tablename
        elif isinstance(node, exp.Join):
            if (node.method or "").upper() not in ("", "NATURAL") or (
                    node.kind or "").upper() not in ("", "INNER", "OUTER", "CROSS"):
                raise Refused("Use JOIN, LEFT JOIN or CROSS JOIN.")   # SQLite: an alias
        elif isinstance(node, exp.DataType):
            if node.this not in _CASTS:
                raise Refused("CAST only to INTEGER, REAL or TEXT.")
        elif isinstance(node, exp.Table):
            sources += 1
            name = node.name.lower()
            if node.args.get("db") or node.args.get("catalog") or (
                    name not in VIEWS and name not in ctes):
                raise Refused("Only these views can be read: %s. To look up a match by date, use "
                              "team_record with view=results and date_from/date_to."
                              % ", ".join(VIEWS))
            if name in VIEWS:
                views.append(name)
    if not views:
        raise Refused("The query reads none of the views: %s." % ", ".join(VIEWS))
    if sources > MAX_SOURCES:
        raise Refused("The query reads too many views at once; at most %d." % MAX_SOURCES)
    if PER_SCOPE.intersection(views) and not _picks_scopes(tree):
        raise Refused("Pick a scope for every player view, e.g. scope = 'ODI' (joined with AND, "
                      "not OR), or group by scope: players have one row per scope, and the scopes "
                      "overlap.")
