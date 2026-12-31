"""Everything about a table that can be measured. No LLM here: numbers come from the database, never from a model."""
from psycopg import sql

MAX_VALUES = 12  # a text column with more distinct values than this is a label, not a category

COLUMNS = """
    SELECT a.attname::text, format_type(a.atttypid, a.atttypmod) FROM pg_attribute a
    WHERE a.attrelid = %s::regclass AND a.attnum > 0 AND NOT a.attisdropped AND has_column_privilege(a.attrelid, a.attnum, 'SELECT') ORDER BY a.attnum"""
KEYS = """
    SELECT c.contype::text,
           (SELECT array_agg(a.attname::text ORDER BY k.ord) FROM unnest(c.conkey) WITH ORDINALITY k(num, ord) JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.num),
           CASE WHEN c.confrelid <> 0 THEN n.nspname || '.' || r.relname END,
           (SELECT array_agg(a.attname::text ORDER BY k.ord) FROM unnest(c.confkey) WITH ORDINALITY k(num, ord) JOIN pg_attribute a ON a.attrelid = c.confrelid AND a.attnum = k.num)
    FROM pg_constraint c LEFT JOIN pg_class r ON r.oid = c.confrelid LEFT JOIN pg_namespace n ON n.oid = r.relnamespace
    WHERE c.conrelid = %s::regclass AND c.contype IN ('p', 'u', 'f') AND (c.contype <> 'f' OR NOT r.relispartition) ORDER BY 1, 2"""


def kind_of(db_type: str) -> str:
    for kind, starts in {"number": ("numeric", "bigint", "integer", "smallint", "real", "double"), "time": ("date", "timestamp"), "yes/no": ("boolean",)}.items():
        if db_type.startswith(starts):
            return kind
    return "text"


def measure(conn, table: str) -> dict:
    """Rows, keys, and per column: how much is empty, how many different values, the smallest and largest, and the values of categories."""
    name = sql.Identifier(*table.split("."))
    columns = [{"name": c, "type": t, "kind": kind_of(t)} for c, t in conn.execute(COLUMNS, (table,)).fetchall()]
    parts = [sql.SQL("count(*)")]
    for c in columns:
        col = sql.Identifier(c["name"])
        bounds = sql.SQL("min({c})::text, max({c})::text") if c["kind"] in ("number", "time") else sql.SQL("NULL, NULL")
        parts.append(sql.SQL("count({c}), count(DISTINCT {c}), " ).format(c=col) + (bounds.format(c=col) if c["kind"] in ("number", "time") else bounds))
    row = conn.execute(sql.SQL("SELECT {} FROM {}").format(sql.SQL(", ").join(parts), name)).fetchone()
    rows = row[0]
    for i, c in enumerate(columns):
        filled, c["distinct"], c["min"], c["max"] = row[1 + 4 * i:5 + 4 * i]
        c["empty"] = rows - filled
        if c["kind"] == "text" and 0 < c["distinct"] <= MAX_VALUES:
            c["values"] = [v for v, in conn.execute(sql.SQL("SELECT {c}::text FROM {t} WHERE {c} IS NOT NULL GROUP BY 1 ORDER BY count(*) DESC, 1")
                                                    .format(c=sql.Identifier(c["name"]), t=name)).fetchall()]

    readable = {c["name"] for c in columns}
    keys = [k for k in conn.execute(KEYS, (table,)).fetchall() if set(k[1]) <= readable]
    return {"table": table, "rows": rows, "columns": columns, "primary_key": next((k[1] for k in keys if k[0] == "p"), []),
            "unique": [k[1] for k in keys if k[0] == "u"],
            "links": [{"columns": k[1], "to": k[2], "to_columns": k[3]} for k in keys if k[0] == "f"]}
