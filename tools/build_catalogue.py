"""GitHub medicine lists se RAW Pakistan catalogue banao (reproducible).

Sirf DATA files download hoti hain — kisi repo ka code RUN nahi hota.
Output: software/data/pakistan_medicines_raw.csv (asal bundled saaf CSV
        tools/clean_catalogue.py master list se banata hai — CEO plan
        cleanup 2026-12-14; ye script usay overwrite nahi karti).
India/Bangladesh reference catalogue owner faislay par hataya gaya hai
(backup hidden_files/backup-reference-catalogue-2026-12-14/ mein hai),
is liye ye script ab reference data download/build nahi karti.
Sources/licenses: software/data/SOURCES.md dekhein.

Chalayein:  python3 tools/build_catalogue.py [--cache DIR]
Cache dir diya jaye to wahan ki raw files istemal hongi (dobara download nahi).
"""
import argparse, csv, json, os, re, sys, urllib.request
from datetime import date

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE, 'data')

RAW = {  # filename -> raw URL (data files only)
    'opendoc_marketed.csv': 'https://raw.githubusercontent.com/munsts/OpenDoc-Pakistan/main/datasets/pakistan_drug_registry/data/processed/drug_registry.csv',
    'opendoc_essential.csv': 'https://raw.githubusercontent.com/munsts/OpenDoc-Pakistan/main/datasets/pakistan_drug_registry/data/processed/essential_medicines.csv',
    'rxguard_merged.jsonl': 'https://raw.githubusercontent.com/MuhammadAliEjaz1/rxguard/main/data/processed/merged_drugs.jsonl',
    'medigyo_brands.ts': 'https://raw.githubusercontent.com/Faizan-khan144/medigyo/main/src/data/brands.ts',
}

def fetch(name, cache):
    path = os.path.join(cache, name)
    if not (cache and os.path.isfile(path) and os.path.getsize(path) > 0):
        os.makedirs(cache or '.', exist_ok=True)
        print(f'download {name} ...')
        urllib.request.urlretrieve(RAW[name], path)
    return path

def clean(s):
    return re.sub(r'\s+', ' ', str(s or '')).strip(' ,;')

def parse_pack(pack):
    """Pack label -> (pack_units, strip_units, unit_name). Na samajh aye to 1.
    Misal: 2x6's=12, 1x14's=14, 10=10, 60ml=1 bottle, 1 Vial=1."""
    p = clean(pack).lower().replace('’', "'")
    if not p:
        return 1, 1, 'unit'
    m = re.match(r"^(\d+)\s*x\s*(\d+)\s*(?:'s|s)?$", p)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        return a * b, b, 'tablet'
    m = re.match(r"^(\d+)\s*(?:'s|s)?$", p)
    if m:
        n = int(m.group(1))
        return n, min(n, 10) if n > 1 else 1, 'tablet'
    if re.search(r'\d+\s*ml\b', p):
        return 1, 1, 'bottle'
    if 'vial' in p or 'ampoule' in p or 'injection' in p:
        return 1, 1, 'vial'
    if re.search(r'\d+\s*(?:gm|g|mg)\b', p):
        return 1, 1, 'tube'
    m = re.search(r'(\d+)\s*(?:tablets|capsules)\b', p)  # "strip of 10 tablets"
    if m:
        n = int(m.group(1))
        return n, n, 'tablet'
    return 1, 1, 'unit'

PK_FIELDS = ['source', 'brand', 'generic', 'company', 'pack_label', 'pack_units',
             'strip_units', 'unit_name', 'mrp_pack', 'price_verified',
             'requires_prescription', 'note']
REF_FIELDS = ['source', 'country', 'brand', 'generic', 'company', 'pack_label',
              'price_ref', 'currency', 'note']

def pk_row(source, brand, generic='', company='', pack_label='', mrp=0, rx=0, note=''):
    pu, su, unit = parse_pack(pack_label)
    return {'source': source, 'brand': clean(brand), 'generic': clean(generic),
            'company': clean(company), 'pack_label': clean(pack_label),
            'pack_units': pu, 'strip_units': su, 'unit_name': unit,
            'mrp_pack': mrp or 0, 'price_verified': 0,  # imported qeemat verify lazmi
            'requires_prescription': rx, 'note': clean(note)}

def build_pakistan(cache):
    rows, stats = [], {}
    # 1) OpenDoc marketed (MIT, attribution) — qeemat purani ho sakti hai
    n = 0
    with open(fetch('opendoc_marketed.csv', cache), newline='', encoding='utf-8') as fh:
        for r in csv.DictReader(fh):
            if not clean(r.get('product_name')):
                continue
            rows.append(pk_row('OpenDoc-Pakistan (marketed)', r['product_name'],
                               company=r.get('company'), pack_label=r.get('pack_size'),
                               mrp=float(r.get('price_before_pkr') or 0),
                               note=f"Availability: {r.get('availability','')}; "
                                    f"discounted Rs {r.get('price_after_pkr','')} (purani qeemat, verify karein)"))
            n += 1
    stats['OpenDoc-Pakistan (marketed)'] = n
    # 2) OpenDoc essential medicines (Pakistan NEML / WHO, attribution)
    n = 0
    with open(fetch('opendoc_essential.csv', cache), newline='', encoding='utf-8') as fh:
        for r in csv.DictReader(fh):
            if not clean(r.get('medicine')):
                continue
            rows.append(pk_row('OpenDoc-Pakistan (essential)', r['medicine'].title(),
                               generic=r.get('dosage_forms'),
                               note=f"Pakistan Essential Medicines List; {r.get('therapeutic_category','')}; "
                                    f"{r.get('list_type','')}"))
            n += 1
    stats['OpenDoc-Pakistan (essential)'] = n
    # 3) RxGuard DRAP records (repo MIT, data DRAP se scraped — SOURCES.md note)
    n = skipped_cancelled = 0
    with open(fetch('rxguard_merged.jsonl', cache), encoding='utf-8') as fh:
        for line in fh:
            if not line.strip():
                continue
            r = json.loads(line)
            if clean(r.get('Registration Status')).lower() == 'cancelled':
                skipped_cancelled += 1
                continue
            if not clean(r.get('Product Name')):
                continue
            pack = clean(r.get('Pack Size(s)')) or clean(r.get('Dosage Form'))
            rows.append(pk_row('RxGuard (DRAP records)', r['Product Name'].title(),
                               generic=r.get('Composition'), company=r.get('Company Name'),
                               pack_label=pack,
                               note=f"DRAP Reg {r.get('Registration No','')}; "
                                    f"{r.get('Registration Status','')}; {r.get('Dosage Form','')}"))
            n += 1
    stats['RxGuard (DRAP records)'] = n
    stats['_rxguard_cancelled_skipped'] = skipped_cancelled
    # 4) Medigyo curated Pakistani brands (MIT) — TS data file sirf parse, run nahi
    ts = open(fetch('medigyo_brands.ts', cache), encoding='utf-8').read()
    n = 0
    pat = re.compile(r'\n  b\("([^"]+)",\s*"([^"]+)",\s*\[([^\]]*)\],\s*\[([^\]]*)\],\s*"([^"]+)",\s*(true|false),')
    for m in pat.finditer(ts):
        _id, name, alt, ing, form, otc = m.groups()
        ingredients = ', '.join(re.findall(r'"([^"]+)"', ing))
        alts = ', '.join(a for a in re.findall(r'"([^"]+)"', alt) if a.lower() != name.lower())
        rows.append(pk_row('Medigyo (curated PK brands)', name, generic=ingredients,
                           pack_label=form, rx=0 if otc == 'true' else 1,
                           note=f"Form: {form}; {'OTC' if otc == 'true' else 'Rx'}"
                                + (f"; also: {alts}" if alts else '')))
        n += 1
    stats['Medigyo (curated PK brands)'] = n
    # dedupe exact (source+brand+company+pack)
    seen, out = set(), []
    for r in rows:
        key = tuple(str(r[f]).lower() for f in PK_FIELDS)  # sirf bilkul identical row dedupe
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    stats['_pakistan_total_after_dedupe'] = len(out)
    return out, stats

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--cache', default=os.path.join(DATA_DIR, '.raw-cache'))
    args = ap.parse_args()
    os.makedirs(DATA_DIR, exist_ok=True)
    pk, pk_stats = build_pakistan(args.cache)
    out = os.path.join(DATA_DIR, 'pakistan_medicines_raw.csv')
    with open(out, 'w', newline='', encoding='utf-8') as fh:
        w = csv.DictWriter(fh, fieldnames=PK_FIELDS)
        w.writeheader()
        w.writerows(pk)
    print(json.dumps(pk_stats, indent=2, ensure_ascii=False))
    print(out, os.path.getsize(out), 'bytes')
    print('Note: asal bundled saaf CSV ke liye tools/clean_catalogue.py chalao '
          '(master list files/pakistan-medicines-master.csv se).')

if __name__ == '__main__':
    main()
