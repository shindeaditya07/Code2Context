"""DDL extractor (build-plan 2.5, business rules 7.7, V11): declared versus implied, fail closed."""

from services.api.indexing.ddl import SchemaModel, extract_schema, relationships

SCHEMA = """-- licence header; with a semicolon; inside
create table category (
    catid varchar(10) not null,
    name varchar(80) null,
    constraint pk_category primary key (catid)
);

create table product (
    productid varchar(10) not null,
    category varchar(10) not null,
    constraint pk_product primary key (productid),
    constraint fk_product_1 foreign key (category)
        references category (catid)
);

create table item (
    itemid varchar(10) not null,
    productid varchar(10) not null,
    listprice decimal(10,2) null,
    constraint pk_item primary key (itemid),
    constraint fk_item_1 foreign key (productid) references product (productid)
);

create table lineitem (
    orderid int not null,
    itemid varchar(10) not null,
    quantity int not null,
    constraint pk_lineitem primary key (orderid, itemid)
);

create view item_view as select * from item;
create unique index item_ix on item (productid);
CREATE SEQUENCE order_seq START WITH 1;
create trigger trg_item after insert on item for each row begin atomic end;
"""


def model() -> SchemaModel:
    return extract_schema([("db/schema.sql", SCHEMA)])


def test_tables_columns_and_keys_with_line_ranges() -> None:
    m = model()
    assert [t.name for t in m.tables] == ["category", "product", "item", "lineitem"]
    item = m.table("ITEM")  # case-insensitive
    assert item is not None
    assert (item.source_file, item.start_line, item.end_line) == ("db/schema.sql", 16, 22)
    cols = {c.name: c for c in item.columns}
    assert cols["itemid"].primary_key and not cols["itemid"].nullable
    assert cols["listprice"].nullable and cols["listprice"].type == "DECIMAL(10, 2)"
    lineitem = m.table("lineitem")
    assert lineitem is not None and lineitem.primary_key == ("orderid", "itemid")


def test_declared_foreign_keys_carry_their_location() -> None:
    item = model().table("item")
    assert item is not None
    (fk,) = item.foreign_keys
    assert (fk.columns, fk.ref_table, fk.ref_columns, fk.name) == (
        ("productid",),
        "product",
        ("productid",),
        "fk_item_1",
    )
    assert fk.start_line == item.start_line  # the statement that declares it


def test_other_objects_are_listed_by_kind() -> None:
    kinds = {(o.kind, o.name) for o in model().objects}
    assert kinds == {
        ("view", "item_view"),
        ("index", "item_ix"),
        ("sequence", "order_seq"),
        ("trigger", "trg_item"),
    }


def test_declared_and_implied_are_kept_apart() -> None:
    rels = relationships(model())
    declared = {(r.from_table, r.to_table) for r in rels if r.declared}
    assert declared == {("product", "category"), ("item", "product")}
    implied = [r for r in rels if not r.declared]
    # lineitem.itemid and lineitem.orderid are not declared; only itemid has a target here.
    assert [(r.from_table, r.from_columns, r.to_table) for r in implied] == [
        ("lineitem", ("itemid",), "item")
    ]
    assert implied[0].basis == "column name matches primary key of target table"
    assert all(
        r.declared is False
        for r in relationships(model(), include_implied=True)
        if r.basis != "declared foreign key"
    )
    assert {r.declared for r in relationships(model(), include_implied=False)} == {True}


def test_a_bare_id_primary_key_does_not_imply_every_id_column() -> None:
    sql = """create table a (id int primary key, name varchar(5));
create table b (id int primary key, a_id int, note varchar(5));
create table c (id int primary key);"""
    rels = relationships(extract_schema([("s.sql", sql)]))
    assert [(r.from_table, r.from_columns, r.to_table) for r in rels] == [("b", ("a_id",), "a")]
    assert "a_id" in rels[0].basis


def test_inline_references_alter_table_and_omitted_target_columns() -> None:
    sql = """create table p (k int primary key, v int);
create table q (id int, pk int references p, other int);
create table r (id int);
alter table r add constraint fk_r foreign key (id) references p (k);
alter table q add primary key (id);"""
    m = extract_schema([("s.sql", sql)])
    q, r = m.table("q"), m.table("r")
    assert q is not None and r is not None
    assert q.foreign_keys[0].ref_columns == ("k",)  # resolved from p's primary key
    assert q.primary_key == ("id",) and not {c.name: c for c in q.columns}["id"].nullable
    assert r.foreign_keys[0].name == "fk_r"
    assert {(x.from_table, x.to_table) for x in relationships(m) if x.declared} == {
        ("q", "p"),
        ("r", "p"),
    }


def test_unreadable_table_statement_is_reported_never_skipped() -> None:
    m = extract_schema([("bad.sql", "create table t (a int;\ncreate table ok (x int);")])
    assert [(u.source_file, u.start_line) for u in m.unreadable] == [("bad.sql", 1)]
    assert m.table("ok") is not None


def test_a_table_defined_twice_keeps_both_definitions() -> None:
    m = extract_schema(
        [("a.sql", "create table t (a int);"), ("b.sql", "create table t (a int, b int);")]
    )
    assert [d.source_file for d in m.definitions("t")] == ["a.sql", "b.sql"]
    first = m.table("t")
    assert first is not None and first.source_file == "a.sql"


def test_no_ddl_means_no_relationships() -> None:
    m = extract_schema([("data.sql", "insert into t values (1);")])
    assert m.tables == () and relationships(m) == []


def test_shared_generic_names_are_not_implied_relationships() -> None:
    sql = """create table a (name varchar(5) primary key, x int);
create table b (name varchar(5), a_ref int);"""
    assert relationships(extract_schema([("s.sql", sql)])) == []
