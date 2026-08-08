import sys
import json
import traceback

# Ensure backend module can be imported from the mounted workspace
sys.path.insert(0, "backend")

from app.imap_sync import sync_imap

try:
    result = sync_imap()
    print(json.dumps(result))
except Exception:
    traceback.print_exc()
