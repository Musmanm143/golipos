"""Batch2 qeematein apply (2026-12-15): DVAGO public MRP + 1 DRAP-quoted.
Sirf catalogue match (brand+strength+form) par lagti hai; price_verified=0
barqarar (direct DRAP official saboot nahi), billing rok barqarar.
Idempotent: dobara chalane par wohi values."""
import csv, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from batch2_listings_2026_12_15 import L

BASE = os.path.expanduser('~/workspace/projects/pharmacy-pos')
OFF = os.path.join(BASE, 'software/data/pakistan_medicines.csv')
FB = os.path.join(BASE, 'software-firebase/public/data/pakistan_medicines.csv')
OUT = os.path.join(BASE, 'files/latest-price-list-batch2-2026-12-15.csv')
MANIFEST = os.path.join(BASE, 'software/data/catalogue_manifest.json')
DATE = '2026-12-15'

def nums(s):
    return tuple(re.findall(r'\d+(?:\.\d+)?', s or ''))

def kind(url):
    return ('DRAP-quoted secondary' if ('pakera' in url or 'medira' in url)
            else 'online reference (DVAGO MRP)')

def match(rows, brand, strength, form, brand_key='brand',
          strength_key='strength', form_key='dosage_form'):
    bl = brand.lower()
    cands = [r for r in rows if r[brand_key].strip().lower() == bl
             or r[brand_key].strip().lower().startswith(bl + ' ')]
    if strength:
        sn = nums(strength)
        c2 = [r for r in cands if set(sn) <= set(nums(r[strength_key]))
              or set(sn) <= set(nums(r[brand_key]))]
        if c2:
            cands = c2
        else:
            # strength match nahi: sirf tab jab brand ki ek hi row ho aur
            # us ki strength khali ho (expansion rows)
            cands = [r for r in cands if not nums(r[strength_key])]
    if form and cands:
        fw = form.split()[0]
        c2 = [r for r in cands if fw in r[form_key].lower()
              or not r[form_key].strip()]
        if c2:
            cands = c2
    return cands

def load(p):
    with open(p, newline='', encoding='utf-8') as fh:
        r = csv.DictReader(fh)
        return r.fieldnames, list(r)

def save(p, fields, rows):
    with open(p, 'w', newline='', encoding='utf-8') as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader(); w.writerows(rows)

def main():
    ofields, off = load(OFF)
    ffields, fb = load(FB)
    applied, unmatched, already = [], [], []
    fb_applied = 0
    for brand, strength, form, pack, units, mrp, url in L:
        cands = match(off, brand, strength, form)
        fresh = [r for r in cands if not r['price_source']
                 or r['price_source'] == url]
        if not cands:
            unmatched.append((brand, strength, form)); continue
        if not fresh:
            already.append((brand, strength)); continue
        row = fresh[0]
        old = row['mrp_pack']
        row['mrp_pack'] = str(mrp)
        row['pack_label'] = pack
        row['pack_units'] = units
        row['strip_units'] = units if units <= 20 else 10
        row['price_source'] = url
        row['price_date'] = ('2026-07-23' if 'pakera' in url else '2026-07-22' if 'medira' in url else DATE)
        row['price_kind'] = kind(url)
        row['price_verified'] = '0'
        applied.append([brand, strength, form, pack, units, mrp,
                        round(mrp / units, 2), old, kind(url),
                        row['price_date'], url])
        fc = match(fb, brand, strength, form)
        ff = [r for r in fc if not r['price_source']
              or r['price_source'] == url]
        if ff:
            r = ff[0]
            r['mrp_pkr'] = str(mrp); r['pack_size'] = pack
            r['price_source'] = url; r['price_date'] = row['price_date']
            r['price_kind'] = kind(url); r['price_verified'] = '0'
            fb_applied += 1
    save(OFF, ofields, off); save(FB, ffields, fb)
    prev = []
    if os.path.exists(OUT):
        with open(OUT, newline='', encoding='utf-8') as fh:
            prev = list(csv.reader(fh))[1:]
    seen = {(r[0], r[1], r[10]) for r in prev}
    merged_csv = prev + [a for a in applied
                         if (a[0], a[1], a[10]) not in seen]
    with open(OUT, 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(['brand','strength_researched','form','pack_label',
                    'pack_units','mrp_pack_rs','price_per_unit_rs',
                    'old_mrp_rs','price_kind','price_date','source_url'])
        w.writerows(merged_csv)
    applied = merged_csv
    with open(MANIFEST, encoding='utf-8') as fh:
        man = json.load(fh)
    man['latest_prices_batch2'] = {
        'file': 'files/latest-price-list-batch2-2026-12-15.csv',
        'listings_researched': len(L), 'applied_offline': len(applied),
        'applied_firebase': fb_applied,
        'drap_quoted': sum(1 for a in applied if 'DRAP' in a[8]),
        'online_reference': sum(1 for a in applied if 'online' in a[8]),
        'price_verified': 0,
        'note': 'Direct DRAP official saboot nahi mila; sab reference, '
                'billing rok barqarar.'}
    with open(MANIFEST, 'w', encoding='utf-8') as fh:
        json.dump(man, fh, indent=2, ensure_ascii=False)
    print('listings', len(L), 'applied_offline', len(applied),
          'applied_firebase', fb_applied, 'already', len(already),
          'unmatched', len(unmatched))
    print('ALREADY', already)
    print('UNMATCHED', unmatched)

if __name__ == '__main__':
    main()
