"""
Create an API key for an external system.

    python scripts/create_api_key.py "Supervisor System"
    python scripts/create_api_key.py "Kandana Portal" --warehouse Kandana

The key is printed ONCE — copy it and send it to the external system securely.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.database.session import engine, SessionLocal  # noqa: E402
from src.database import models  # noqa: E402
from src.auth.api_keys import generate_api_key  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Create an external API key")
    parser.add_argument("name", help="Who the key is for, e.g. 'Head Office ERP'")
    parser.add_argument("--warehouse", default="ALL", help="Restrict to one warehouse (default: ALL)")
    args = parser.parse_args()

    models.Base.metadata.create_all(bind=engine)  # make sure api_keys table exists
    db = SessionLocal()
    try:
        record, raw_key = generate_api_key(db, args.name, args.warehouse, created_by="cli")
    finally:
        db.close()

    print(f"\nAPI key created for: {record.name}  (warehouse: {record.warehouse})")
    print(f"Key ID : {record.id}")
    print(f"API KEY: {raw_key}\n")
    print("Copy it now - it cannot be shown again.")


if __name__ == "__main__":
    main()
