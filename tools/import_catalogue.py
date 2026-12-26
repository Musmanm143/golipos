"""Bundled medicine catalogue maujooda DB mein import karo (idempotent).

App pehli dafa chalne par khud import kar leti hai; ye script manual/force
import ke liye hai. Dobara chalane se duplicate nahi bante.

Chalayein:  python3 tools/import_catalogue.py [--db PATH] [--force]
"""
import argparse, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import PharmacyDB, import_bundled_catalogue

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--db', default=os.environ.get(
        'PHARMACY_DB', os.path.join(BASE, 'data', 'pharmacy.db')))
    ap.add_argument('--force', action='store_true')
    args = ap.parse_args()
    db = PharmacyDB(args.db)
    print(json.dumps(import_bundled_catalogue(db, force=args.force),
                     indent=2, ensure_ascii=False))
