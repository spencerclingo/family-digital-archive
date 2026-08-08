import os
import sqlite3
from pathlib import Path

archive_root = Path('/archive')
print('Archive root exists:', archive_root.exists())

emails_dir = archive_root / 'emails'
print('\nListing recent .eml.gz files (up to 20):')
if emails_dir.exists():
    files = sorted(emails_dir.rglob('*.eml.gz'))
    for f in files[-20:]:
        print(f)
else:
    print('No emails directory found under /archive')

# Query SQLite DB
db_path = archive_root / 'database' / 'archive.db'
print('\nDatabase path:', db_path)
if db_path.exists():
    try:
        conn = sqlite3.connect(str(db_path))
        cur = conn.cursor()
        cur.execute('SELECT id, subject, gmail_uid, eml_path, hash FROM emails ORDER BY id DESC LIMIT 20')
        rows = cur.fetchall()
        print('\nRecent email rows:')
        for r in rows:
            print(r)
    except Exception as e:
        print('DB query failed:', e)
    finally:
        try:
            conn.close()
        except Exception:
            pass
else:
    print('Database file not found')
