"""Deterministic DDL extractor (build-plan 2.5, spec section 11 check V11, docs/indexing.md).

Pure and synchronous: it takes `(path, text)` pairs and returns tables, columns, keys, foreign keys
and other schema objects with their line ranges. It reads no data and calls no model. Both the
`schema` MCP server and, from Phase 3, validator check V11 use it, so "declared" means the same
thing in both (OQ-11).

Fail closed: a `CREATE` or `ALTER` statement the parser cannot read is listed in `unreadable`, never
skipped silently. V11 must treat a non-empty `unreadable` list for a file it needs as
`E_CHECK_UNAVAILABLE`, not as "no foreign key".

Limits (docs/indexing.md): the default sqlglot dialect is used, so vendor-only syntax can land in
`unreadable`; a procedure or trigger body with semicolons is split by `split_statements` and only
its first statement is recognised, which is enough for the name and start line.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

import sqlglot
from sqlglot import errors as sqlglot_errors
from sqlglot import exp

from services.api.indexing.sqlsplit import split_statements

ObjectKind = Literal["view", "procedure", "trigger", "index", "sequence"]

_COMMENTS = re.compile(r"\A(?:\s+|--[^\n]*(?:\n|\Z)|/\*.*?\*/)*", re.DOTALL)
_OBJECT = re.compile(
    r"create\s+(?:or\s+replace\s+)?(?:unique\s+|materialized\s+)?"
    r"(view|procedure|function|trigger|index|sequence)\s+(?:if\s+not\s+exists\s+)?"
    r'((?:[\w$#]+|"[^"]+"|`[^`]+`|\[[^\]]+\])(?:\.(?:[\w$#]+|"[^"]+"|`[^`]+`|\[[^\]]+\]))*)',
    re.IGNORECASE,
)
_KEY_SUFFIXES = ("id", "key", "code")
_DDL_HEAD = re.compile(
    r"(create|alter)\s+(?:or\s+replace\s+)?(?:global\s+temporary\s+)?table\b", re.I
)


@dataclass(frozen=True)
class Column:
    name: str
    type: str
    nullable: bool
    primary_key: bool


@dataclass(frozen=True)
class ForeignKey:
    """A foreign key as written in DDL. `ref_columns` is empty only when the target has no
    primary key the extractor could resolve."""

    columns: tuple[str, ...]
    ref_table: str
    ref_columns: tuple[str, ...]
    name: str | None
    source_file: str
    start_line: int
    end_line: int


@dataclass(frozen=True)
class Table:
    name: str
    columns: tuple[Column, ...]
    foreign_keys: tuple[ForeignKey, ...]
    source_file: str
    start_line: int
    end_line: int

    @property
    def primary_key(self) -> tuple[str, ...]:
        return tuple(c.name for c in self.columns if c.primary_key)


@dataclass(frozen=True)
class SchemaObject:
    kind: ObjectKind
    name: str
    source_file: str
    start_line: int
    end_line: int


@dataclass(frozen=True)
class Relationship:
    from_table: str
    from_columns: tuple[str, ...]
    to_table: str
    to_columns: tuple[str, ...]
    declared: bool
    basis: str
    source_file: str | None = None  # declared ones: where the foreign key is written
    start_line: int | None = None
    end_line: int | None = None


@dataclass(frozen=True)
class Unreadable:
    """A table statement that could not be parsed (fail closed, see module docstring)."""

    source_file: str
    start_line: int


@dataclass(frozen=True)
class SchemaModel:
    """`tables` holds every definition in file order; a table defined in two files appears twice."""

    tables: tuple[Table, ...]
    objects: tuple[SchemaObject, ...]
    unreadable: tuple[Unreadable, ...] = field(default=())

    def table(self, name: str) -> Table | None:
        """First definition of `name` (case-insensitive)."""
        return next((tb for tb in self.tables if tb.name.lower() == name.lower()), None)

    def definitions(self, name: str) -> list[Table]:
        return [tb for tb in self.tables if tb.name.lower() == name.lower()]


@dataclass
class _Draft:
    name: str
    columns: list[Column]
    foreign_keys: list[ForeignKey]
    primary_key: list[str]
    source_file: str
    start_line: int
    end_line: int


def extract_schema(files: Iterable[tuple[str, str]]) -> SchemaModel:
    """Extract the schema from SQL files given as (path, text), in a stable order."""
    drafts: list[_Draft] = []
    objects: list[SchemaObject] = []
    unreadable: list[Unreadable] = []
    alters: list[tuple[str, int, int, exp.Alter]] = []
    for path, text in sorted(files):
        statements = split_statements(text)
        if statements is None:
            unreadable.append(Unreadable(path, 1))
            continue
        for st in statements:
            head = _COMMENTS.sub("", st.text, count=1)
            if _DDL_HEAD.match(head):
                parsed = _parse(st.text)
                if isinstance(parsed, exp.Create):
                    drafts.append(_create(parsed, path, st.start_line, st.end_line))
                elif isinstance(parsed, exp.Alter):
                    alters.append((path, st.start_line, st.end_line, parsed))
                else:
                    unreadable.append(Unreadable(path, st.start_line))
                continue
            found = _OBJECT.match(head)
            if found is not None:
                objects.append(
                    SchemaObject(
                        _object_kind(found.group(1)),
                        _plain(found.group(2)),
                        path,
                        st.start_line,
                        st.end_line,
                    )
                )
    for path, start, end, alter in alters:
        _apply_alter(alter, drafts, path, start, end)
    return SchemaModel(
        tables=tuple(_freeze(d, drafts) for d in drafts),
        objects=tuple(objects),
        unreadable=tuple(unreadable),
    )


def relationships(model: SchemaModel, include_implied: bool = True) -> list[Relationship]:
    """Declared foreign keys, then (optionally) relationships implied by naming.

    `declared` is true only for a foreign key present in DDL. An implied one states its signal in
    `basis` and is a hypothesis for an agent to confirm in code, never a fact (spec section 7.7).
    """
    out: dict[tuple[str, tuple[str, ...], str, tuple[str, ...]], Relationship] = {}
    first: dict[str, Table] = {}
    for table in model.tables:
        first.setdefault(table.name.lower(), table)
    for table in first.values():
        for fk in table.foreign_keys:
            ident = (
                table.name.lower(),
                tuple(c.lower() for c in fk.columns),
                fk.ref_table.lower(),
                tuple(c.lower() for c in fk.ref_columns),
            )
            out[ident] = Relationship(
                table.name,
                fk.columns,
                fk.ref_table,
                fk.ref_columns,
                True,
                "declared foreign key",
                fk.source_file,
                fk.start_line,
                fk.end_line,
            )
    if include_implied:
        declared_from = {
            (r.from_table.lower(), tuple(c.lower() for c in r.from_columns)) for r in out.values()
        }
        for table in first.values():
            for column in table.columns:
                if (table.name.lower(), (column.name.lower(),)) in declared_from:
                    continue
                for target in first.values():
                    hit = _implied(table, column, target)
                    if hit is not None:
                        ident = (
                            table.name.lower(),
                            (column.name.lower(),),
                            target.name.lower(),
                            (hit[0].lower(),),
                        )
                        out.setdefault(
                            ident,
                            Relationship(
                                table.name, (column.name,), target.name, (hit[0],), False, hit[1]
                            ),
                        )
    return list(out.values())


def _implied(table: Table, column: Column, target: Table) -> tuple[str, str] | None:
    """(target column, basis) when naming suggests `column` points at `target`, else None."""
    if target.name.lower() == table.name.lower() or len(target.primary_key) != 1:
        return None
    pk = target.primary_key[0]
    name = column.name.lower()
    if pk.lower() == "id":  # a bare `id` primary key says nothing about a column with the same name
        if name in (f"{target.name.lower()}_id", f"{target.name.lower()}id"):
            return pk, f"column name is {target.name}_id and {target.name} has primary key id"
        return None
    # Only identifier-like names: a shared `name` or `status` column is a coincidence, not a link.
    if name == pk.lower() and name.endswith(_KEY_SUFFIXES):
        return pk, "column name matches primary key of target table"
    return None


def _parse(text: str) -> exp.Expr | None:
    try:
        return sqlglot.parse_one(text)
    except sqlglot_errors.SqlglotError:
        return None


def _plain(name: str) -> str:
    """Last part of a possibly qualified, possibly quoted name."""
    last = re.split(r"\.(?=(?:[^\"`\]]*[\"`\[][^\"`\]]*[\"`\]])*[^\"`\]]*$)", name)[-1]
    return last.strip('"`[]')


def _object_kind(word: str) -> ObjectKind:
    lowered = word.lower()
    if lowered == "function":  # the contract has no function kind; routines are listed together
        return "procedure"
    kinds: dict[str, ObjectKind] = {
        "view": "view",
        "procedure": "procedure",
        "trigger": "trigger",
        "index": "index",
        "sequence": "sequence",
    }
    return kinds[lowered]


def _names(nodes: Iterable[exp.Expression]) -> tuple[str, ...]:
    out: list[str] = []
    for node in nodes:
        ident = node if isinstance(node, exp.Identifier) else node.find(exp.Identifier)
        if ident is not None:
            out.append(ident.name)
    return tuple(out)


def _reference(ref: exp.Reference) -> tuple[str, tuple[str, ...]]:
    target = ref.this
    if isinstance(target, exp.Schema):
        return target.this.name, _names(target.expressions)
    return target.name, ()


def _create(node: exp.Create, path: str, start: int, end: int) -> _Draft:
    schema = node.this
    table = schema.this if isinstance(schema, exp.Schema) else schema
    draft = _Draft(table.name, [], [], [], path, start, end)
    if not isinstance(schema, exp.Schema):
        return draft
    pk_columns: list[str] = []
    for item in schema.expressions:
        if isinstance(item, exp.ColumnDef):
            _column(item, draft, pk_columns, path, start, end)
            continue
        name = None
        if isinstance(item, exp.Constraint):
            name = item.name or None
            inner = item.expressions
        else:
            inner = [item]
        for part in inner:
            if isinstance(part, exp.PrimaryKey):
                pk_columns.extend(_names(part.expressions))
            elif isinstance(part, exp.ForeignKey) and isinstance(
                part.args.get("reference"), exp.Reference
            ):
                ref_table, ref_columns = _reference(part.args["reference"])
                draft.foreign_keys.append(
                    ForeignKey(
                        _names(part.expressions), ref_table, ref_columns, name, path, start, end
                    )
                )
    draft.primary_key = pk_columns
    draft.columns = [
        Column(
            c.name,
            c.type,
            c.nullable and c.name.lower() not in {p.lower() for p in pk_columns},
            c.primary_key or c.name.lower() in {p.lower() for p in pk_columns},
        )
        for c in draft.columns
    ]
    return draft


def _column(
    item: exp.ColumnDef, draft: _Draft, pk_columns: list[str], path: str, start: int, end: int
) -> None:
    nullable = True
    primary = False
    for constraint in item.args.get("constraints") or []:
        kind = constraint.args.get("kind")
        if isinstance(kind, exp.NotNullColumnConstraint) and not kind.args.get("allow_null"):
            nullable = False
        elif isinstance(kind, exp.PrimaryKeyColumnConstraint):
            primary = True
            pk_columns.append(item.name)
        elif isinstance(kind, exp.Reference):
            ref_table, ref_columns = _reference(kind)
            draft.foreign_keys.append(
                ForeignKey((item.name,), ref_table, ref_columns, None, path, start, end)
            )
    kind_node = item.args.get("kind")
    draft.columns.append(
        Column(
            item.name,
            kind_node.sql() if kind_node is not None else "",
            nullable and not primary,
            primary,
        )
    )


def _apply_alter(alter: exp.Alter, drafts: list[_Draft], path: str, start: int, end: int) -> None:
    """ALTER TABLE ... ADD [CONSTRAINT] PRIMARY or FOREIGN KEY, applied to the first definition."""
    target = next((d for d in drafts if d.name.lower() == alter.this.name.lower()), None)
    if target is None:
        return
    for action in alter.args.get("actions") or []:
        if not isinstance(action, exp.AddConstraint):
            continue
        for item in action.expressions:
            name = item.name or None if isinstance(item, exp.Constraint) else None
            for part in item.expressions if isinstance(item, exp.Constraint) else [item]:
                if isinstance(part, exp.PrimaryKey):
                    names = {n.lower() for n in _names(part.expressions)}
                    target.primary_key.extend(_names(part.expressions))
                    target.columns = [
                        Column(
                            c.name,
                            c.type,
                            c.nullable and c.name.lower() not in names,
                            c.primary_key or c.name.lower() in names,
                        )
                        for c in target.columns
                    ]
                elif isinstance(part, exp.ForeignKey) and isinstance(
                    part.args.get("reference"), exp.Reference
                ):
                    ref_table, ref_columns = _reference(part.args["reference"])
                    target.foreign_keys.append(
                        ForeignKey(
                            _names(part.expressions), ref_table, ref_columns, name, path, start, end
                        )
                    )


def _freeze(draft: _Draft, drafts: list[_Draft]) -> Table:
    """Fill an omitted reference column list from the target's primary key."""
    resolved: list[ForeignKey] = []
    for fk in draft.foreign_keys:
        if fk.ref_columns:
            resolved.append(fk)
            continue
        target = next((d for d in drafts if d.name.lower() == fk.ref_table.lower()), None)
        columns = tuple(target.primary_key) if target is not None else ()
        resolved.append(
            ForeignKey(
                fk.columns,
                fk.ref_table,
                columns,
                fk.name,
                fk.source_file,
                fk.start_line,
                fk.end_line,
            )
        )
    return Table(
        draft.name,
        tuple(draft.columns),
        tuple(resolved),
        draft.source_file,
        draft.start_line,
        draft.end_line,
    )
