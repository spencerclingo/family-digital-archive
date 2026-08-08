import sys
from pathlib import Path
import importlib

# Ensure local backend package can be imported
sys.path.insert(0, 'backend')

import app.config as config
# Reload database module after any env/config changes
db_module = importlib.import_module('app.database')
importlib.reload(db_module)

from app.database import SessionLocal
from app.models import Email


def main() -> None:
    removed = 0
    missing = []
    with SessionLocal() as session:
        emails = session.query(Email).all()
        for e in emails:
            try:
                eml_path = Path(e.eml_path)
            except Exception:
                eml_path = None
            exists = eml_path is not None and eml_path.exists()
            if not exists:
                missing.append((e.id, e.eml_path))
                session.delete(e)
                removed += 1
        if removed:
            session.commit()

    print(f"Removed {removed} email rows referencing missing files.")
    if missing:
        print("Deleted rows:")
        for mid, path in missing:
            print(f"- id={mid}, eml_path={path}")


if __name__ == '__main__':
    main()
