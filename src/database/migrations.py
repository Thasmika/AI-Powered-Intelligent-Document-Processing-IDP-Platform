"""
Zero-downtime schema migration for v1.1.0 (Multi-Warehouse Scaling).

`Base.metadata.create_all()` only creates missing *tables*; it never adds
columns to an existing table.  This module adds the new `warehouse` column
(and supporting indexes) to an existing `document_processes` table in place,
without dropping or rewriting any data.

  * ALTER TABLE ... ADD COLUMN is non-blocking on SQLite and PostgreSQL.
  * Existing rows are back-filled with "General" so no record is NULL.
  * Safe to run on every startup (idempotent).
"""

from sqlalchemy import inspect, text

from src.warehouses import DEFAULT_WAREHOUSE

TABLE = "document_processes"

# v1.3.0 OCR columns (VARCHAR works on SQLite, PostgreSQL and Oracle 12.2+)
NEW_COLUMNS_V130 = (
    ("doc_direction", "VARCHAR(10)"),
    ("doc_type", "VARCHAR(10)"),
    ("doc_number", "VARCHAR(50)"),
    ("doc_date", "VARCHAR(20)"),
    ("customer", "VARCHAR(200)"),
    ("vehicle_no", "VARCHAR(30)"),
)


def run_migrations(engine):
    try:
        inspector = inspect(engine)
        if TABLE not in inspector.get_table_names():
            return  # create_all() will create the fresh table with all columns

        columns = {c["name"] for c in inspector.get_columns(TABLE)}

        with engine.begin() as conn:
            if "warehouse" not in columns:
                conn.execute(text(
                    f"ALTER TABLE {TABLE} ADD COLUMN warehouse VARCHAR(100) DEFAULT '{DEFAULT_WAREHOUSE}'"
                ))
                print(f"[Migration] Added column '{TABLE}.warehouse'")

            # Back-fill legacy rows (idempotent)
            result = conn.execute(text(
                f"UPDATE {TABLE} SET warehouse = :wh WHERE warehouse IS NULL OR warehouse = ''"
            ), {"wh": DEFAULT_WAREHOUSE})
            if result.rowcount:
                print(f"[Migration] Labelled {result.rowcount} legacy record(s) as '{DEFAULT_WAREHOUSE}'")

        # v1.3.0 — OCR fields (additive, nullable; existing rows stay blank).
        # One transaction per column; Oracle uses "ADD (col type)" syntax.
        for col, ddl in NEW_COLUMNS_V130:
            if col in columns:
                continue
            for stmt in (f"ALTER TABLE {TABLE} ADD COLUMN {col} {ddl}", f"ALTER TABLE {TABLE} ADD ({col} {ddl})"):
                try:
                    with engine.begin() as conn:
                        conn.execute(text(stmt))
                    print(f"[Migration] Added column '{TABLE}.{col}'")
                    break
                except Exception as e:
                    last_err = e
            else:
                print(f"[Migration] WARNING: could not add column {col}: {last_err}")

        # Indexes (separate transactions — a failure here must never block startup)
        existing_indexes = {ix["name"] for ix in inspect(engine).get_indexes(TABLE)}
        for ix_name, col in (
            ("ix_document_processes_warehouse", "warehouse"),
            ("ix_document_processes_created_at", "created_at"),
            ("ix_document_processes_doc_number", "doc_number"),
            ("ix_document_processes_customer", "customer"),
            ("ix_document_processes_vehicle_no", "vehicle_no"),
        ):
            if ix_name in existing_indexes:
                continue
            try:
                with engine.begin() as conn:
                    conn.execute(text(f"CREATE INDEX {ix_name} ON {TABLE} ({col})"))
                print(f"[Migration] Created index {ix_name}")
            except Exception as e:
                print(f"[Migration] Note: could not create index {ix_name}: {e}")

    except Exception as e:
        # Never prevent the server from starting
        print(f"[Migration] WARNING: migration step failed: {e}")
