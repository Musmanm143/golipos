"""Pakistan catalogue cleanup (CEO plan pehle 7 din, owner manzoori 2026-12-14).

Bunyaad: files/pakistan-medicines-master.csv (2,094 rows, audit Phase B).
Output: software/data/pakistan_medicines.csv (saaf) + catalogue_manifest.json.

Cleanup:
- Dedupe: brand + normalized generic + strength + form + pack + company
  ek jaisi rows merge (behtar row rakhi jati hai: verified status pehle,
  DRAP reg/generic wali pehle). Sirf qeemat/note ka farq ho to bhi merge —
  qeemat wese bhi unverified hai. Alag strength/form wali rows alag rehti hain.
- Generic normalize: ek salt ek spelling (case, dots, □, BP/anhydrous jaisi
  fazool cheezein saaf), strength generic se nikal kar alag field mein,
  combination components alphabetical tartib mein, generic_key same-generic
  alternatives search ke liye.
- Company "test3" jaisi ghalat data khali (Unknown) — invent nahi.
- Status (Pakistan-available / Nayi / Verify karna hai) data mein rehta hai.

Chalayein: python3 tools/clean_catalogue.py

NOTE (data safai 2026-12-15 ke baad): ye purana pipeline tool hai; dobara
chalane se brand_original/rx_warning/rx_class/prev_source_key column gir
jayenge. Chalana lazmi ho to baad mein tools/apply_data_cleanup.py ki
mapping dobara tayyar karke lagayein.
"""
import csv, json, os, re, sys
from collections import Counter
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE if False else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import normalize_generic  # ek hi normalization, software aur cleanup dono mein
from build_catalogue import parse_pack, clean

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT = os.path.dirname(BASE)
MASTER = os.path.join(PROJECT, 'files', 'pakistan-medicines-master.csv')
OUT = os.path.join(BASE, 'data', 'pakistan_medicines.csv')
MANIFEST = os.path.join(BASE, 'data', 'catalogue_manifest.json')

FIELDS = ['source', 'brand', 'generic', 'generic_key', 'strength', 'dosage_form',
          'company', 'pack_label', 'pack_units', 'strip_units', 'unit_name',
          'mrp_pack', 'price_verified', 'requires_prescription', 'status',
          'verification_label', 'drap_reg_no', 'category', 'note']

# Salt ke mukhtalif naam ek canonical naam par (same-generic alternatives ke liye)
FORM_MAP = {
    'tablet': 'tablet', 'tablets': 'tablet', 'capsule': 'capsule',
    'capsules': 'capsule', 'syrup': 'syrup', 'suspension': 'suspension',
    'elixir': 'elixir', 'oral liquid': 'oral liquid', 'solution': 'solution',
    'injection': 'injection', 'powder for injection': 'injection',
    'vial': 'injection', 'bottle': 'bottle', 'cream': 'cream',
    'ointment': 'ointment', 'drops': 'drops', 'inhaler': 'inhaler',
    'topical': 'topical', 'solid oral dosage form': 'tablet',
}


def normalize_form(raw):
    f = clean(raw).lower()
    return FORM_MAP.get(f, f)


def unit_for(form, pack_label):
    pu, su, unit = parse_pack(pack_label)
    if unit != 'unit':
        return pu, su, unit
    return pu, su, {'tablet': 'tablet', 'capsule': 'capsule', 'syrup': 'bottle',
                    'suspension': 'bottle', 'elixir': 'bottle',
                    'oral liquid': 'bottle', 'injection': 'vial',
                    'cream': 'tube', 'ointment': 'tube', 'drops': 'bottle',
                    'inhaler': 'inhaler'}.get(form, 'unit')


def old_mrp_map():
    """Cleanup se pehle wali CSV se purani MRP (reference) uthao, agar maujood ho.
    Pehli dafa ke baad nayi CSV mein mrp_pack khud maujood hota hai."""
    out = {}
    if os.path.isfile(OUT):
        with open(OUT, newline='', encoding='utf-8') as fh:
            for r in csv.DictReader(fh):
                try:
                    mrp = float(r.get('mrp_pack') or 0)
                except ValueError:
                    mrp = 0
                if mrp > 0:
                    key = (clean(r.get('brand')).lower(), clean(r.get('company')).lower(),
                           clean(r.get('pack_label')).lower())
                    out.setdefault(key, mrp)
    return out


def clean_rows(master_rows, mrp_map):
    rows, stats = [], Counter()
    for r in master_rows:
        brand = clean(r['brand'])
        if not brand:
            continue
        generic, generic_key, strength = normalize_generic(r['generic'], r['strength'])
        form = normalize_form(r['dosage_form'])
        company = clean(r['manufacturer'])
        if company.lower() in ('test3', 'test', 'unknown', 'n/a', '-'):
            company = ''
            stats['company_test3_cleared'] += 1
        pack_label = clean(r['pack_size'])
        if pack_label.lower() in FORM_MAP:  # pack ki jagah form likha tha
            pack_label = ''
        pu, su, unit = unit_for(form, pack_label)
        mrp = 0.0
        try:
            mrp = float(r.get('mrp_pkr') or 0)
        except ValueError:
            mrp = 0.0
        if not mrp:
            m = re.search(r'Rs\s*([\d,]+(?:\.\d+)?)', r.get('mrp_source_date') or '')
            if m:
                mrp = float(m.group(1).replace(',', ''))
        if not mrp:
            mrp = mrp_map.get((brand.lower(), company.lower(), pack_label.lower()), 0.0)
        rows.append({
            'source': clean(r['source']), 'brand': brand, 'generic': generic,
            'generic_key': generic_key, 'strength': strength, 'dosage_form': form,
            'company': company, 'pack_label': pack_label, 'pack_units': pu,
            'strip_units': su, 'unit_name': unit, 'mrp_pack': mrp,
            'price_verified': 0,
            'requires_prescription': 1 if str(r['requires_prescription']).strip() == '1' else 0,
            'status': clean(r['status']) or 'Verify karna hai',
            'verification_label': clean(r['verification_label']),
            'drap_reg_no': clean(r['drap_reg_no']), 'category': clean(r['category']),
            'note': clean(r['note']),
        })
    return rows, stats


def row_score(r):
    """Dedupe mein behtar row rakho: verified status, Verified label,
    DRAP reg, generic, company, MRP wali pehle."""
    return (
        2 if r['status'] in ('Pakistan-available', 'Nayi (recent launch)') else 0,
        1 if r['verification_label'] == 'Verified' else 0,
        1 if r['drap_reg_no'] else 0,
        1 if r['generic_key'] else 0,
        1 if r['company'] else 0,
        1 if float(r['mrp_pack'] or 0) > 0 else 0,
        len(r['note']),
    )


def dedupe(rows):
    best, order, removed = {}, [], 0
    for r in rows:
        key = (r['brand'].lower(), r['generic_key'], r['strength'].lower(),
               r['dosage_form'], r['pack_label'].lower(), r['company'].lower())
        if key not in best:
            best[key] = r
            order.append(key)
        else:
            removed += 1
            keep, drop = (r, best[key]) if row_score(r) > row_score(best[key]) else (best[key], r)
            if drop['source'] and drop['source'] not in keep['note']:
                keep['note'] = clean(keep['note'] + f" | Duplicate source: {drop['source']}")
            if not float(keep['mrp_pack'] or 0) and float(drop['mrp_pack'] or 0):
                keep['mrp_pack'] = drop['mrp_pack']
            best[key] = keep
    return [best[k] for k in order], removed


def main():
    with open(MASTER, newline='', encoding='utf-8') as fh:
        master = list(csv.DictReader(fh))
    rows, stats = clean_rows(master, old_mrp_map())
    rows, removed = dedupe(rows)
    rows.sort(key=lambda r: (r['brand'].lower(), r['strength'], r['company'].lower()))
    with open(OUT, 'w', newline='', encoding='utf-8') as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    by_status = Counter(r['status'] for r in rows)
    by_source = Counter(r['source'] for r in rows)
    manifest = {
        'version': '2026-12-14.2-cleanup',
        'built': '2026-12-14',
        'note': ('CEO plan cleanup: dedupe + generic normalize + status field. '
                 'Reference catalogue (India/Bangladesh) owner faislay par hataya gaya, '
                 'backup hidden_files/backup-reference-catalogue-2026-12-14/ mein hai.'),
        'pakistan': dict(by_source),
        'pakistan_total_after_cleanup': len(rows),
        'by_status': dict(by_status),
        'verified_total': by_status.get('Pakistan-available', 0) + by_status.get('Nayi (recent launch)', 0),
        'verify_total': by_status.get('Verify karna hai', 0),
        'duplicates_removed': removed,
        'generic_present': sum(1 for r in rows if r['generic_key']),
        'company_cleared_test3': stats['company_test3_cleared'],
    }
    with open(MANIFEST, 'w', encoding='utf-8') as fh:
        json.dump(manifest, fh, indent=2, ensure_ascii=False)
    print(json.dumps(manifest, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
