"""Catalogue expansion 5 merge (2026-12-15): NovaMed/Mass/Scilife official lists.

Bunyaad: files/catalogue-expansion5-2026-12-15.csv (72 candidates, sab
"Verify karna hai", qeemat khali, source_url official PDF saboot).
NovaMed list EXPORT list hai — Pakistan availability khaas verify baqi.
- Offline master: data/pakistan_medicines.csv (+ manifest fresh counts)
- Firebase: wohi file copy (dono versions sync, identical)
Rx usool expansion 4 wala (rx-generic-classes.csv): Verified-class sakht,
Verify-class badge, injection route Verify.
Dedupe: exact key + conservative (same brand aur strength numbers overlap,
ya kisi taraf strength khali) to skip. Dobara chalane par added 0
(idempotent). Maujooda rows/qeemat/stock ko haath nahi lagta.

Chalayein: python3 tools/expand_catalogue5.py
"""
import csv, json, os, re, shutil, sys
from collections import Counter
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import normalize_generic
from clean_catalogue import normalize_form, unit_for
from build_catalogue import clean
from expand_catalogue4 import rx_classes, rx_for

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT = os.path.dirname(BASE)
EXPANSION = os.path.join(PROJECT, 'files', 'catalogue-expansion5-2026-12-15.csv')
OFFLINE_CSV = os.path.join(BASE, 'data', 'pakistan_medicines.csv')
MANIFEST = os.path.join(BASE, 'data', 'catalogue_manifest.json')
FIREBASE_CSV = os.path.join(PROJECT, 'software-firebase', 'public', 'data',
                            'pakistan_medicines.csv')
VERSION = '2026-12-15.9-expansion5'


def candidates(classes):
    rows = []
    with open(EXPANSION, newline='', encoding='utf-8') as fh:
        for r in csv.DictReader(fh):
            generic, generic_key, strength = normalize_generic(
                r['generic'], r['strength'])
            form = normalize_form(r['dosage_form'])
            pack_label = clean(r['pack_label'])
            pu, su, unit = unit_for(form, pack_label)
            note = clean(r['note'])
            url = (r.get('source_url') or '').strip()
            if url:
                note = clean(note + f" | Saboot: {url}")
            darja, rx_class = rx_for(generic, form, classes)
            rows.append({
                'source': clean(r['source']), 'brand': clean(r['brand']),
                'generic': generic, 'generic_key': generic_key,
                'strength': strength, 'dosage_form': form,
                'company': clean(r['company']), 'pack_label': pack_label,
                'pack_units': pu, 'strip_units': su, 'unit_name': unit,
                'mrp_pack': 0.0, 'price_verified': 0,
                'requires_prescription': 1 if darja == 'verified' else 0,
                'status': 'Verify karna hai',
                'verification_label': clean(r['verification_label']) or 'Inferred',
                'drap_reg_no': '', 'category': '', 'note': note,
                'brand_original': '',
                'rx_warning': 1 if darja == 'verify' else 0,
                'rx_class': rx_class, 'prev_source_key': '',
                'price_source': '', 'price_date': '', 'price_kind': '',
                'item_category': 'Medicine', 'warranty_note': '',
                'rx_status': darja, 'controlled': '', 'source_url': url,
                '_darja': darja,
            })
    return rows


def numbers(strength):
    return {float(x) for x in re.findall(r'\d+(?:\.\d+)?', strength or '')}


def is_duplicate(cand, existing_by_brand):
    """Conservative: same brand + strength overlap (ya khali strength)."""
    for row in existing_by_brand.get(cand['brand'].lower(), []):
        a, b = numbers(cand['strength']), numbers(row['strength'])
        if not a or not b or (a & b):
            return row
    return None


def main():
    cands = candidates(rx_classes())
    with open(OFFLINE_CSV, newline='', encoding='utf-8') as fh:
        reader = csv.DictReader(fh)
        fields, existing = reader.fieldnames, list(reader)
    before = len(existing)
    by_brand = {}
    for r in existing:
        by_brand.setdefault(r['brand'].strip().lower(), []).append(r)
    added, skipped = [], []
    for c in cands:
        dup = is_duplicate(c, by_brand)
        if dup is not None:
            skipped.append((c['brand'], c['strength'], c['company'],
                            dup['brand'], dup['strength'], dup['company']))
            continue
        row = {k: c.get(k, '') for k in fields}
        added.append(row)
        by_brand.setdefault(c['brand'].lower(), []).append(row)
    merged = existing + added
    merged.sort(key=lambda r: (r['brand'].lower(), r['strength'],
                               r['company'].lower()))
    with open(OFFLINE_CSV, 'w', newline='', encoding='utf-8') as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(merged)
    shutil.copyfile(OFFLINE_CSV, FIREBASE_CSV)  # dono versions sync
    # Manifest fresh counts (CSV se), purani history mehfooz
    with open(MANIFEST, encoding='utf-8') as fh:
        manifest = json.load(fh)
    by_status = Counter(r['status'] for r in merged)
    priced = sum(1 for r in merged if float(r['mrp_pack'] or 0) > 0)
    manifest['version'] = VERSION
    manifest['pakistan'] = dict(Counter(r['source'] for r in merged))
    manifest['pakistan_total_after_cleanup'] = len(merged)
    manifest['total'] = len(merged)
    manifest['by_status'] = dict(by_status)
    manifest['verified_total'] = (by_status.get('Pakistan-available', 0)
                                  + by_status.get('Nayi (recent launch)', 0))
    manifest['verify_total'] = by_status.get('Verify karna hai', 0)
    manifest['generic_present'] = sum(1 for r in merged if r['generic_key'])
    purana = manifest.get('expansion5') or {}
    if added or not purana.get('added'):
        manifest['expansion5'] = {
            'candidates_file': len(cands),
            'companies': dict(Counter(c['company'] for c in cands)),
            'dedupe_skipped': len(skipped),
            'catalogue_before': before,
            'catalogue_after': len(merged),
            'added': len(added),
            'added_by_company': dict(Counter(r['company'] for r in added)),
            'priced_rows_after': priced,
            'note': 'NovaMed official EXPORT list hai; Pakistan market '
                    'availability + DRAP registration sab rows par verify '
                    'baqi. Qeemat khali, price_verified=0.'}
    with open(MANIFEST, 'w', encoding='utf-8') as fh:
        json.dump(manifest, fh, indent=2, ensure_ascii=False)
    print('candidates:', len(cands), dict(Counter(c['_darja'] for c in cands)))
    print('pehle/baad/add/skip =', before, len(merged), len(added), len(skipped))
    print('added by company:', dict(Counter(r['company'] for r in added)))
    for s in skipped:
        print('SKIP dedupe:', s)


if __name__ == '__main__':
    main()
