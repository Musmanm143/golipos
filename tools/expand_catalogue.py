"""Catalogue expansion merge (CEO plan 90 din, 2026-12-15).

Bunyaad: maujooda saaf catalogue (data/pakistan_medicines.csv) +
files/catalogue-expansion-2026-12-15.csv (company official lists se
144 candidates, sab "Verify karna hai", qeemat khali).

Pipeline: generic normalize (core.normalize_generic) -> dedupe
(clean_catalogue.dedupe, wohi key) -> catalogue update + manifest.
Candidates seedha nahi ghustay; duplicate nikal jata hai aur gintee
pehle/baad print hoti hai. Dobara chalane par duplicate nahi bante
(idempotent: wohi dedupe key).

Chalayein: python3 tools/expand_catalogue.py

NOTE (data safai 2026-12-15 ke baad): ye purana pipeline tool hai; dobara
chalane se brand_original/rx_warning/rx_class/prev_source_key column gir
jayenge. Chalana lazmi ho to baad mein tools/apply_data_cleanup.py ki
mapping dobara tayyar karke lagayein.
"""
import csv, json, os, sys
from collections import Counter
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import normalize_generic
from clean_catalogue import FIELDS, dedupe, normalize_form, unit_for, OUT, MANIFEST
from build_catalogue import clean

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT = os.path.dirname(BASE)
EXPANSION = os.path.join(PROJECT, 'files', 'catalogue-expansion-2026-12-15.csv')
VERSION = '2026-12-15.1-expansion'


def expansion_rows():
    rows = []
    with open(EXPANSION, newline='', encoding='utf-8') as fh:
        for r in csv.DictReader(fh):
            generic, generic_key, strength = normalize_generic(
                r['generic'], r['strength'])
            form = normalize_form(r['dosage_form'])
            pack_label = clean(r['pack_label'])
            pu, su, unit = unit_for(form, pack_label)
            note = clean(r['note'])
            if r.get('source_url'):
                note = clean(note + f" | Saboot: {r['source_url'].strip()}")
            rows.append({
                'source': clean(r['source']), 'brand': clean(r['brand']),
                'generic': generic, 'generic_key': generic_key,
                'strength': strength, 'dosage_form': form,
                'company': clean(r['company']), 'pack_label': pack_label,
                'pack_units': pu, 'strip_units': su, 'unit_name': unit,
                'mrp_pack': 0.0, 'price_verified': 0,
                'requires_prescription': 0,
                'status': 'Verify karna hai',
                'verification_label': clean(r['verification_label']) or 'Inferred',
                'drap_reg_no': '', 'category': '', 'note': note,
            })
    return rows


def main():
    with open(OUT, newline='', encoding='utf-8') as fh:
        existing = list(csv.DictReader(fh))
    before = len(existing)
    candidates = expansion_rows()
    merged, removed = dedupe(existing + candidates)
    merged.sort(key=lambda r: (r['brand'].lower(), r['strength'],
                               r['company'].lower()))
    with open(OUT, 'w', newline='', encoding='utf-8') as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(merged)
    by_status = Counter(r['status'] for r in merged)
    by_source = Counter(r['source'] for r in merged)
    manifest = {
        'version': VERSION,
        'built': '2026-12-15',
        'note': ('CEO plan 90 din expansion: company official lists se '
                 f"{len(candidates)} candidates (Verify status, qeemat khali) "
                 'generic-normalize + dedupe pipeline se guzaar kar add. '
                 'Research: files/catalogue-expansion-research-2026-12-15.md. '
                 'Commercial istemal se pehle company terms/ijazat aur DRAP '
                 'availability confirm lazmi.'),
        'pakistan': dict(by_source),
        'pakistan_total_after_cleanup': len(merged),
        'by_status': dict(by_status),
        'verified_total': by_status.get('Pakistan-available', 0)
        + by_status.get('Nayi (recent launch)', 0),
        'verify_total': by_status.get('Verify karna hai', 0),
        'duplicates_removed': removed,
        'generic_present': sum(1 for r in merged if r['generic_key']),
        'company_cleared_test3': 0,
        'expansion': {
            'candidates': len(candidates),
            'catalogue_before': before,
            'catalogue_after': len(merged),
            'added': len(merged) - before,
        },
    }
    with open(MANIFEST, 'w', encoding='utf-8') as fh:
        json.dump(manifest, fh, indent=2, ensure_ascii=False)
    print(json.dumps(manifest['expansion'], indent=2, ensure_ascii=False))
    print('by_status:', dict(by_status))


if __name__ == '__main__':
    main()
