"""Catalogue expansion 3 merge (2026-12-15): 87 candidates mein se 86 nayi medicines dono versions mein.

Bunyaad: files/catalogue-expansion3-2026-12-15.csv (company official lists,
sab "Verify karna hai", qeemat khali/unverified).
- Offline: data/pakistan_medicines.csv (+ manifest update)
- Firebase: ../software-firebase/public/data/pakistan_medicines.csv
Rx usool wohi jo data safai ka hai (files/data-cleanup-2026-12-15/
rx-generic-classes.csv): Verified-class sakht, Verify-class sirf badge/
chetawani, injection route Verify. Dedupe key maujood ho to row skip —
dobara chalane par duplicate nahi (idempotent). Maujooda rows/stock/
qeemat ko haath nahi lagta, sirf nayi rows judti hain.
Don Valley "Lovenox" row INTEGRATE NAHI hoti: official page par generic
Levofloxacin likha hai lekin brand naam ek doosri mashhoor dawa se milta
julta hai (naam confusion) — khaas verify baqi hai, is liye candidate
file mein mehfooz rehti hai, catalogue mein nahi jati.

Chalayein: python3 tools/expand_catalogue3.py
"""
import csv, json, os, sys
from collections import Counter
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import normalize_generic
from clean_catalogue import normalize_form, unit_for
from build_catalogue import clean

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT = os.path.dirname(BASE)
EXPANSION = os.path.join(PROJECT, 'files', 'catalogue-expansion3-2026-12-15.csv')
CLASSES = os.path.join(PROJECT, 'files', 'data-cleanup-2026-12-15',
                       'rx-generic-classes.csv')
OFFLINE_CSV = os.path.join(BASE, 'data', 'pakistan_medicines.csv')
MANIFEST = os.path.join(BASE, 'data', 'catalogue_manifest.json')
FIREBASE_CSV = os.path.join(PROJECT, 'software-firebase', 'public', 'data',
                            'pakistan_medicines.csv')
VERSION = '2026-12-15.5-expansion3'
TOPICAL = ('cream', 'ointment', 'gel', 'drops', 'eye', 'ear', 'lotion', 'shampoo')
INJECTION = ('injection', 'vial', 'infusion')


def rx_classes():
    with open(CLASSES, newline='', encoding='utf-8') as fh:
        return [(r['rx_class'], r['confidence'],
                 [k.strip().lower() for k in r['keywords'].split(';') if k.strip()])
                for r in csv.DictReader(fh)]


ALIASES = {'levalbuterol': 'salbutamol'}  # wohi damma class ka salt naam
# Naam confusion ki wajah se roki gayi rows: (brand, company) chhoti haroof mein
EXCLUDED = {('lovenox', 'don valley pharmaceuticals (pvt.) ltd.')}


def rx_for(generic, form, classes):
    """(darja, class) — darja: 'verified' sakht / 'verify' badge / 'none'."""
    hay = (generic or '').lower()
    for alias, canonical in ALIASES.items():
        hay = hay.replace(alias, canonical)
    verify = None
    for name, confidence, keywords in classes:
        if not any(k in hay for k in keywords):
            continue
        if name == 'Steroid':
            if any(f in form for f in TOPICAL):
                verify = verify or name
                continue
            return 'verified', name
        if confidence == 'Verified-class':
            return 'verified', name
        verify = verify or name
    if verify:
        return 'verify', verify
    if any(f in form for f in INJECTION):
        return 'verify', 'Injection route'
    return 'none', ''


def candidates(classes):
    rows = []
    with open(EXPANSION, newline='', encoding='utf-8') as fh:
        for r in csv.DictReader(fh):
            if (clean(r['brand']).lower(), clean(r['company']).lower()) in EXCLUDED:
                continue  # Lovenox: naam confusion, khaas verify baqi
            generic, generic_key, strength = normalize_generic(
                r['generic'], r['strength'])
            form = normalize_form(r['dosage_form'])
            pack_label = clean(r['pack_label'])
            pu, su, unit = unit_for(form, pack_label)
            note = clean(r['note'])
            if r.get('source_url'):
                note = clean(note + f" | Saboot: {r['source_url'].strip()}")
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
                '_source_url': (r.get('source_url') or '').strip(),
                '_darja': darja,
            })
    return rows


def dedupe_key(brand, generic_key, strength, form, pack_label, company):
    return (brand.lower(), generic_key, (strength or '').lower(), form,
            (pack_label or '').lower(), company.lower())


def merge_offline(cands):
    with open(OFFLINE_CSV, newline='', encoding='utf-8') as fh:
        reader = csv.DictReader(fh)
        fields, existing = reader.fieldnames, list(reader)
    before = len(existing)
    seen = {dedupe_key(r['brand'], r['generic_key'], r['strength'],
                        r['dosage_form'], r['pack_label'], r['company']): r
            for r in existing}
    added = []
    for c in cands:
        key = dedupe_key(c['brand'], c['generic_key'], c['strength'],
                         c['dosage_form'], c['pack_label'], c['company'])
        if key in seen:
            # Sirf apni expansion3 rows ka Rx darja taaza karo (qeemat/stock nahi)
            row = seen[key]
            if 'expansion 3' in row['source']:
                row['requires_prescription'] = str(c['requires_prescription'])
                row['rx_warning'] = str(c['rx_warning'])
                row['rx_class'] = c['rx_class']
            continue
        seen[key] = c
        added.append({k: c.get(k, '') for k in fields})
    merged = existing + added
    merged.sort(key=lambda r: (r['brand'].lower(), r['strength'],
                               r['company'].lower()))
    with open(OFFLINE_CSV, 'w', newline='', encoding='utf-8') as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(merged)
    # Manifest: counts taaza, purani history mehfooz
    with open(MANIFEST, encoding='utf-8') as fh:
        manifest = json.load(fh)
    by_status = Counter(r['status'] for r in merged)
    manifest['version'] = VERSION
    manifest['pakistan'] = dict(Counter(r['source'] for r in merged))
    manifest['pakistan_total_after_cleanup'] = len(merged)
    manifest['by_status'] = dict(by_status)
    manifest['verified_total'] = (by_status.get('Pakistan-available', 0)
                                  + by_status.get('Nayi (recent launch)', 0))
    manifest['verify_total'] = by_status.get('Verify karna hai', 0)
    manifest['generic_present'] = sum(1 for r in merged if r['generic_key'])
    purana = manifest.get('expansion3') or {}
    if added or not purana.get('added'):
        manifest['expansion3'] = {
            'candidates_file': 87, 'excluded_lovenox': 1,
            'candidates': len(cands),
            'catalogue_before': before,
            'catalogue_after': len(merged),
            'added': len(added),
            'excluded_note': 'Don Valley Lovenox integrate nahi hua: '
                             'brand naam doosri mashhoor dawa se milta '
                             'julta hai, official page par Levofloxacin '
                             'likha hai — khaas verify baqi hai.'}
    with open(MANIFEST, 'w', encoding='utf-8') as fh:
        json.dump(manifest, fh, indent=2, ensure_ascii=False)
    return before, len(merged), len(added)


def merge_firebase(cands):
    with open(FIREBASE_CSV, newline='', encoding='utf-8') as fh:
        reader = csv.DictReader(fh)
        fields, existing = reader.fieldnames, list(reader)
    before = len(existing)
    if 'source_url' not in fields:
        fields = fields + ['source_url']  # saboot ka link mehfooz rahe
    seen = set()
    for r in existing:
        _, gk, _ = normalize_generic(r['generic'], r['strength'])
        seen.add(dedupe_key(r['brand'], gk, r['strength'],
                            normalize_form(r['dosage_form']),
                            r['pack_size'], r['manufacturer']))
    added = []
    for c in cands:
        key = dedupe_key(c['brand'], c['generic_key'], c['strength'],
                         c['dosage_form'], c['pack_label'], c['company'])
        if key in seen:
            # Sirf apni expansion3 rows ka Rx darja taaza karo
            for row in existing:
                if 'expansion 3' in row['source'] and row['brand'] == c['brand'] \
                        and row['strength'] == c['strength'] \
                        and row['manufacturer'] == c['company']:
                    row['requires_prescription'] = str(c['requires_prescription'])
                    row['rx_status'] = c['_darja']
                    row['source_url'] = c['_source_url']
            continue
        seen.add(key)
        added.append({
            'brand': c['brand'], 'generic': c['generic'],
            'strength': c['strength'], 'dosage_form': c['dosage_form'],
            'pack_size': c['pack_label'], 'manufacturer': c['company'],
            'category': '', 'requires_prescription': c['requires_prescription'],
            'controlled': '', 'mrp_pkr': '', 'source': c['source'],
            'status': 'Verify karna hai',
            'rx_status': c['_darja'],
            'price_source': '', 'price_date': '', 'price_kind': '',
            'price_verified': 0, 'source_url': c['_source_url'],
        })
    merged = existing + added
    with open(FIREBASE_CSV, 'w', newline='', encoding='utf-8') as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows([{k: r.get(k, '') for k in fields} for r in merged])
    return before, len(merged), len(added)


def main():
    cands = candidates(rx_classes())
    print('candidates:', len(cands),
          dict(Counter(c['_darja'] for c in cands)))
    print('offline : pehle/baad/add =', merge_offline(cands))
    print('firebase: pehle/baad/add =', merge_firebase(cands))


if __name__ == '__main__':
    main()
