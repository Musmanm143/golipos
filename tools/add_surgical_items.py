"""Surgical/items catalogue add (2026-12-15): dawaai ke ilawa medical store
items dono versions mein.

Bunyaad: files/surgical-items-2026-12-15/part*.csv (Pakistan public listings
saboot ke saath: Sehat/DVAGO/Dawaai/Daraz/company pages).
- Har item: item_category (Surgical/Devices/Baby Care/Personal Care/
  Nutrition/Ortho Support), status Pakistan-available (Pakistan listing
  saboot), qeemat sirf listing reference (price_verified=0, billing se
  pehle pack MRP verify lazmi), Rx nahi.
- Dedupe: brand+generic+strength+company+pack maujood ho to skip
  (idempotent, dobara chalane par duplicate nahi).
- Maujooda rows ko haath nahi lagta; sirf nayi rows judti hain aur
  dono catalogue CSVs mein item_category/warranty_note column judta hai
  (purani rows Medicine).

Chalayein: python3 tools/add_surgical_items.py
"""
import csv
import glob
import json
import os
import sys
from collections import Counter

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT = os.path.dirname(BASE)
PARTS = sorted(glob.glob(os.path.join(
    PROJECT, 'files', 'surgical-items-2026-12-15', 'part*.csv')))
OFFLINE_CSV = os.path.join(BASE, 'data', 'pakistan_medicines.csv')
MANIFEST = os.path.join(BASE, 'data', 'catalogue_manifest.json')
FIREBASE_CSV = os.path.join(PROJECT, 'software-firebase', 'public', 'data',
                            'pakistan_medicines.csv')
VERSION = '2026-12-15.7-surgical-items'
SOURCE = 'Pakistan public listing 2026-12-15 (surgical/items)'
CATEGORIES = ('Surgical', 'Devices', 'Baby Care', 'Personal Care',
              'Nutrition', 'Ortho Support')


def norm(v):
    return ' '.join((v or '').strip().lower().split())


def key_of(brand, generic, strength, company, pack):
    return (norm(brand), norm(generic), norm(strength),
            norm(company) or 'unknown', norm(pack))


def load_parts():
    items, seen, skipped = [], set(), 0
    for path in PARTS:
        with open(path, newline='', encoding='utf-8') as fh:
            for r in csv.DictReader(fh):
                brand = (r.get('brand') or '').strip()
                cat = (r.get('item_category') or '').strip()
                if not brand or cat not in CATEGORIES:
                    skipped += 1
                    continue
                if not (r.get('source_url') or '').strip():
                    skipped += 1  # saboot baghair row nahi
                    continue
                k = key_of(brand, r.get('generic'), r.get('strength'),
                           r.get('company'), r.get('pack_label'))
                if k in seen:
                    skipped += 1
                    continue
                seen.add(k)
                items.append(r)
    return items, skipped


def merge_into(path, items):
    with open(path, newline='', encoding='utf-8') as fh:
        reader = csv.DictReader(fh)
        fields = list(reader.fieldnames)
        rows = list(reader)
    for col in ('item_category', 'warranty_note'):
        if col not in fields:
            fields.append(col)
    for r in rows:
        r.setdefault('item_category', 'Medicine')
        if not (r.get('item_category') or '').strip():
            r['item_category'] = 'Medicine'
        r.setdefault('warranty_note', '')
    existing = {key_of(r['brand'], r.get('generic'), r.get('strength'),
                       r.get('company') or r.get('manufacturer'),
                       r.get('pack_label') or r.get('pack_size')) for r in rows}
    added = Counter()
    for it in items:
        k = key_of(it['brand'], it.get('generic'), it.get('strength'),
                   it.get('company'), it.get('pack_label'))
        if k in existing:
            continue
        existing.add(k)
        mrp = (it.get('mrp_pack') or '').strip()
        try:
            mrp_val = float(mrp.replace(',', '')) if mrp else 0.0
        except ValueError:
            mrp_val = 0.0
        pack_units = it.get('pack_units') or '1'
        try:
            pack_units = int(float(pack_units))
        except ValueError:
            pack_units = 1
        if pack_units < 1:
            pack_units = 1
        note = (it.get('note') or '').strip()
        note = (note + ' | ' if note else '') + \
            f"Saboot: {it['source_url'].strip()}"
        if mrp_val > 0:
            note += ' | Qeemat listing reference hai, pack MRP se verify lazmi.'
        row = {f: '' for f in fields}
        row.update({
            'source': SOURCE,
            'brand': it['brand'].strip(),
            'generic': (it.get('generic') or '').strip(),
            'generic_key': norm(it.get('generic')),
            'strength': (it.get('strength') or '').strip(),
            'dosage_form': (it.get('dosage_form') or '').strip(),
            'company': (it.get('company') or '').strip() or 'Unknown',
            'pack_label': (it.get('pack_label') or '').strip(),
            'pack_units': pack_units,
            'strip_units': 1,
            'unit_name': (it.get('unit_name') or '').strip() or 'piece',
            'mrp_pack': mrp_val,
            'price_verified': 0,
            'requires_prescription': 0,
            'status': 'Pakistan-available',
            'verification_label': 'Inferred',
            'category': '',
            'note': note,
            'brand_original': '',
            'rx_warning': 0,
            'rx_class': '',
            'price_source': (it.get('price_source') or '').strip()
                            if mrp_val > 0 else '',
            'price_date': (it.get('price_date') or '').strip()
                          if mrp_val > 0 else '',
            'price_kind': 'online reference' if mrp_val > 0 else '',
            'item_category': it['item_category'].strip(),
            'warranty_note': '',
        })
        # Firebase CSV ke column naam mukhtalif hain — alias bhar do
        row.update({
            'pack_size': row.get('pack_label', ''),
            'manufacturer': row.get('company', ''),
            'mrp_pkr': row.get('mrp_pack', 0),
            'controlled': 0,
            'rx_status': 'none',
            'source_url': it['source_url'].strip(),
        })
        rows.append({f: row.get(f, '') for f in fields})
        added[row['item_category']] += 1
    with open(path, 'w', newline='', encoding='utf-8') as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows({f: r.get(f, '') for f in fields} for r in rows)
    return len(rows), added


def main():
    items, skipped = load_parts()
    print(f'parts se items: {len(items)} (skip {skipped})')
    print('categories:', dict(Counter(i['item_category'].strip()
                                       for i in items)))
    priced = sum(1 for i in items if (i.get('mrp_pack') or '').strip()
                 not in ('', '0', '0.0'))
    print(f'qeemat reference ke saath: {priced}')
    for path in (OFFLINE_CSV, FIREBASE_CSV):
        total, added = merge_into(path, items)
        print(path, 'total', total, 'added', dict(added),
              'kul added', sum(added.values()))
    with open(MANIFEST, encoding='utf-8') as fh:
        manifest = json.load(fh)
    manifest['version'] = VERSION
    manifest['note'] = (manifest.get('note', '') +
        ' | Surgical/items 2026-12-15: syringe/tape/gloves/devices/baby/'
        'personal/nutrition/ortho items Pakistan public listings saboot '
        'ke saath, item_category filter, qeemat reference price_verified=0.')
    pak = manifest.setdefault('pakistan', {})
    # ginti CSV se taaza
    with open(OFFLINE_CSV, newline='', encoding='utf-8') as fh:
        rows = list(csv.DictReader(fh))
    pak[SOURCE] = sum(1 for r in rows if r.get('source') == SOURCE)
    manifest['total'] = len(rows)
    with open(MANIFEST, 'w', encoding='utf-8') as fh:
        json.dump(manifest, fh, indent=2, ensure_ascii=False)
    print('manifest', VERSION, 'total', len(rows))


if __name__ == '__main__':
    sys.exit(main())
