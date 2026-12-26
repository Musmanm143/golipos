"""Batch3 qeematein apply (2026-12-15): public pharmacy listings reference.

Har listing exact brand + strength numbers + form match par hi lagti hai,
aur sirf jab catalogue row ki qeemat khali (0) ho. Direct official/DRAP
saboot nahi mila, is liye price_verified=0 barqarar, billing rok barqarar.
Dono versions ek hi file (sync copy). Idempotent.

Listings (brand, strength, form, pack_label, pack_units, mrp, kind, url, note):
DVAGO par pehli qeemat discounted, doosri MRP — mrp_pack mein MRP rakha hai.
"""
import csv, json, os, re, shutil

BASE = os.path.expanduser('~/workspace/projects/pharmacy-pos')
OFF = os.path.join(BASE, 'software/data/pakistan_medicines.csv')
FB = os.path.join(BASE, 'software-firebase/public/data/pakistan_medicines.csv')
OUT = os.path.join(BASE, 'files/latest-price-list-batch3-2026-12-15.csv')
MANIFEST = os.path.join(BASE, 'software/data/catalogue_manifest.json')
DATE = '2026-12-15'
DV = 'online reference (DVAGO MRP)'

L = [
 ('Gravinate', '50 mg', 'tablet', '1 strip = 10 tablets', 10, 68.75, DV,
  'https://www.dvago.pk/p/gravinate-tablets-100s', ''),
 ('Klaricid', '500 mg', 'tablet', '1 strip = 10 tablets', 10, 990.14, DV,
  'https://www.dvago.pk/p/klaricid-tablets-500-mg-10s', ''),
 ('Calpol', '500 mg', 'tablet', '1 strip = 10 tablets', 10, 35.20, DV,
  'https://www.dvago.pk/p/calpol-tablets-500-mg-200s', ''),
 ('Seretide', '250 mcg, 50 mcg', 'inhaler', '1 inhaler', 1, 1719.24, DV,
  'https://www.dvago.pk/p/seretide-diskus-50250-mcg-evohaler',
  'Listing strength order 50/250 mcg hai, components wohi hain.'),
 ('Capoten', '25 mg', 'tablet', '1 strip = 10 tablets', 10, 234.30, DV,
  'https://www.dvago.pk/p/capoten-tablets-25-mg-20s', ''),
 ('Losec', '20 mg', 'capsule', '1 bottle = 14 capsules', 14, 1034.04, DV,
  'https://www.dvago.pk/p/losec-capsules-20-mg-14s', ''),
 ('Lipitor', '10 mg', 'tablet', '1 strip = 10 tablets', 10, 399.0,
  'online reference (Ailaaj MRP)',
  'https://ailaaj.com/product/lipitor-10mg-tab-10-s-b5c1c347', ''),
 ('Lyrica', '75 mg', 'capsule', '1 strip = 14 capsules', 14, 2011.0,
  'online reference (listing MRP)',
  'https://qeemat.com.pk/dp/147079/lyrica-capsules-75-mg-14-capsules-price-in-pakistan',
  'Qeemat par DVAGO sale 1911 / D.Watson 2011; MRP 2011 rakha, pharmacist tasdeeq baqi.'),
 ('Piriton', '4 mg', 'tablet', '1 strip = 20 tablets', 20, 28.36, DV,
  'https://www.dvago.pk/p/piriton-tablets-1000s', ''),
 ('Septran', '400 mg, 80 mg', 'tablet', '1 strip = 10 tablets', 10, 53.81, DV,
  'https://www.dvago.pk/p/septran-tablets-80400-mg-400s',
  'Listing strength order 80/400 mg hai, components wohi hain.'),
 ('Rivotril', '0.5 mg', 'tablet', '1 strip = 10 tablets', 10, 73.0,
  'online reference (listing)',
  'https://alrehmanpharmacy.com/products/rivotril-0-5mg-tablets-10s',
  'MRP label confirm nahi; listing qeemat reference hai.'),
 ('Arcoxia', '90 mg', 'tablet', '1 strip = 7 tablets', 7, 590.0,
  'online reference (Pharmix MRP)', 'https://pharmix.pk/arcoxia-90mg', ''),
]


def nums(s):
    return {float(x) for x in re.findall(r'\d+(?:\.\d+)?', s or '')}


def main():
    with open(OFF, newline='', encoding='utf-8') as fh:
        reader = csv.DictReader(fh)
        fields, rows = reader.fieldnames, list(reader)
    applied, skipped = [], []
    for brand, strength, form, pack, units, mrp, kind, url, note in L:
        cands = [r for r in rows
                 if r['brand'].strip().lower() == brand.lower()
                 and nums(r['strength']) == nums(strength)
                 and form in r['dosage_form'].lower()]
        if len(cands) != 1:
            skipped.append((brand, f'match rows={len(cands)}'))
            continue
        row = cands[0]
        old = float(row['mrp_pack'] or 0)
        if old > 0 and row['price_source'] != url:
            skipped.append((brand, f'pehle se qeemat {old}'))
            continue
        row['pack_label'] = pack
        row['pack_units'] = units
        row['strip_units'] = units
        row['mrp_pack'] = mrp
        row['price_verified'] = 0
        row['price_source'] = url
        row['price_date'] = DATE
        row['price_kind'] = kind
        if note and note not in row['note']:
            row['note'] = (row['note'] + ' | ' + note).strip(' |')
        applied.append([brand, strength, form, pack, units, mrp,
                        round(mrp / units, 2), old, kind, DATE, url])
    with open(OFF, 'w', newline='', encoding='utf-8') as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    shutil.copyfile(OFF, FB)
    with open(OUT, 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(['brand', 'strength_researched', 'form', 'pack_label',
                    'pack_units', 'mrp_pack_rs', 'price_per_unit_rs',
                    'old_mrp_rs', 'price_kind', 'price_date', 'source_url'])
        w.writerows(applied)
    priced = sum(1 for r in rows if float(r['mrp_pack'] or 0) > 0)
    with open(MANIFEST, encoding='utf-8') as fh:
        manifest = json.load(fh)
    manifest['latest_prices_batch3'] = {
        'file': 'files/latest-price-list-batch3-2026-12-15.csv',
        'applied': len(applied),
        'skipped': [list(s) for s in skipped],
        'priced_rows_after': priced,
        'price_verified': 0,
        'note': 'Public listings reference; direct official/DRAP saboot '
                'nahi mila, price_verified=0, billing rok barqarar.'}
    with open(MANIFEST, 'w', encoding='utf-8') as fh:
        json.dump(manifest, fh, indent=2, ensure_ascii=False)
    print('applied:', len(applied), 'skipped:', skipped)
    print('priced rows:', priced, 'total:', len(rows))


if __name__ == '__main__':
    main()
