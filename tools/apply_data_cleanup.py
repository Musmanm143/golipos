"""Data safai (2026-12-15) bundled catalogue par lagao.

Bunyad: files/data-cleanup-2026-12-15/ (research + mapping CSVs).
- Saaf brand naam; asal naam brand_original mein mehfooz (search dono par).
- Verified-class Rx = requires_prescription=1 (sakht: mareez+doctor lazmi).
  Verify-class Rx = rx_warning=1 (sirf chetawani badge, sakht block nahi,
  pharmacist tasdeeq pending). Maujooda Rx flag kabhi hataya nahi jata.
- Generic/company sirf saboot wali tajweez se bhare jate hain.
- 23 merge rows catalogue se hat-ti hain; data/catalogue_merges.csv mein
  purani->keeper source_key map hai taake purani DB par stock/sale
  keeper par muntaqil ho jaye (core.import_bundled_catalogue).
- prev_source_key: jin rows ki pehchan (brand/generic/company) badli,
  purani DB ki wohi row update ho, duplicate na bane; owner qeemat/stock
  import mein mehfooz rehta hai.

Dobara chalane par: pehle se lagi ho to kuch nahi karta (idempotent guard).
"""
import csv, json, os, re, sys
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from core import _source_key, normalize_generic

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, '..', 'data')
CLEANUP = os.path.join(HERE, '..', '..', 'files', 'data-cleanup-2026-12-15')
VERSION = '2026-12-15.2-data-cleanup'


def read_csv(path):
    with open(path, newline='', encoding='utf-8') as fh:
        return list(csv.DictReader(fh))


def key_of(r):
    return _source_key(r['source'], r['brand'], r.get('generic_key', ''),
                       r.get('strength', ''), r.get('dosage_form', ''),
                       r['company'], r['pack_label'], r.get('drap_reg_no', ''))


def main():
    cat_path = os.path.join(DATA, 'pakistan_medicines.csv')
    with open(cat_path, newline='', encoding='utf-8') as fh:
        reader = csv.DictReader(fh)
        fields = reader.fieldnames
        cat = list(reader)
    if 'brand_original' in fields:
        print('Data safai pehle se lagi hai — kuch nahi kiya (idempotent).')
        return
    rx = {int(r['catalogue_row']): r for r in
          read_csv(os.path.join(CLEANUP, 'rx-flag-mapping.csv'))}
    brand_fix = {int(r['catalogue_row']): r for r in
                 read_csv(os.path.join(CLEANUP, 'brand-name-cleanup.csv'))}
    fills = {int(r['catalogue_row']): r for r in
             read_csv(os.path.join(CLEANUP, 'missing-generic-company-fills.csv'))}
    dup = read_csv(os.path.join(CLEANUP, 'duplicate-merge-proposals.csv'))
    merges = {int(r['catalogue_row']): int(r['keeper_row']) for r in dup
              if r['verdict'].startswith('merge tajweez')}
    assert len(merges) == 23, len(merges)

    before = {
        'rows': len(cat),
        'rx_strict': sum(int(r['requires_prescription'] or 0) for r in cat),
        'generic_empty': sum(1 for r in cat if not r['generic'].strip()),
        'company_empty': sum(1 for r in cat
                             if r['company'].strip().lower() in ('', 'unknown')),
    }
    out, merge_rows = [], []
    new_key_by_row = {}
    for i, r in enumerate(cat):
        row_no = i + 2  # header = row 1, mapping CSVs isi gin-ti par hain
        assert rx[row_no]['brand'] == r['brand'], (row_no, r['brand'])
        old_key = key_of(r)
        r = dict(r)
        # 1) Saaf brand naam, asal mehfooz
        r['brand_original'] = ''
        if row_no in brand_fix:
            assert brand_fix[row_no]['brand_original'] == r['brand']
            r['brand_original'] = r['brand']
            r['brand'] = brand_fix[row_no]['brand_clean']
        elif re.search(r'\s+Contains:-', r['brand']):
            # Mapping se reh gayi 4 rows: wohi "Contains:-" gandagi,
            # asal naam brand_original mein mehfooz karke saaf kiya.
            r['brand_original'] = r['brand']
            r['brand'] = re.sub(r'\s+Contains:-.*$', '', r['brand']).strip(' .')
        # 2) Generic/company saboot walay fill
        f = fills.get(row_no)
        if f and f['generic_status'].startswith('tajweez') and f['generic_proposed']:
            g, gk, st = normalize_generic(f['generic_proposed'], r.get('strength', ''))
            r['generic'], r['generic_key'] = g, gk
            if not r.get('strength'):
                r['strength'] = st
        if f and f['company_status'].startswith('tajweez') and f['company_proposed']:
            r['company'] = f['company_proposed']
        # 3) Rx: Verified-class sakht, Verify-class sirf chetawani
        m = rx[row_no]
        strict = int(r['requires_prescription'] or 0) or \
            (m['proposed_rx_flag'] == '1' and m['confidence'] == 'Verified-class')
        r['requires_prescription'] = '1' if strict else '0'
        r['rx_warning'] = '1' if (not strict and m['proposed_rx_flag'] == '1'
                                  and m['confidence'] == 'Verify') else '0'
        r['rx_class'] = m['rx_class'] if m['proposed_rx_flag'] == '1' else ''
        # 4) Purani pehchan, taake stocked row wohi update ho
        new_key = key_of(r)
        r['prev_source_key'] = old_key if new_key != old_key else ''
        new_key_by_row[row_no] = (new_key, old_key, r)
        if row_no in merges:
            merge_rows.append((row_no, merges[row_no]))
        else:
            out.append(r)

    dup_keys = [k for k, n in Counter(key_of(r) for r in out).items() if n > 1]
    assert not dup_keys, f'cleanup ke baad duplicate source_key: {dup_keys[:3]}'

    with open(os.path.join(DATA, 'catalogue_merges.csv'), 'w', newline='',
              encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(['merged_source_key', 'keeper_source_key',
                    'merged_brand', 'keeper_brand'])
        for merged_row, keeper_row in merge_rows:
            _, merged_old, merged = new_key_by_row[merged_row]
            keeper_new, _, keeper = new_key_by_row[keeper_row]
            w.writerow([merged_old, keeper_new,
                        merged['brand_original'] or merged['brand'],
                        keeper['brand']])

    new_fields = fields + ['brand_original', 'rx_warning', 'rx_class',
                           'prev_source_key']
    with open(cat_path, 'w', newline='', encoding='utf-8') as fh:
        w = csv.DictWriter(fh, fieldnames=new_fields)
        w.writeheader()
        w.writerows(out)

    after = {
        'rows': len(out),
        'rx_strict': sum(int(r['requires_prescription']) for r in out),
        'rx_warning': sum(int(r['rx_warning']) for r in out),
        'brand_cleaned': sum(1 for r in out if r['brand_original']),
        'generic_empty': sum(1 for r in out if not r['generic'].strip()),
        'company_empty': sum(1 for r in out
                             if r['company'].strip().lower() in ('', 'unknown')),
        'merged_removed': len(merge_rows),
    }
    manifest_path = os.path.join(DATA, 'catalogue_manifest.json')
    with open(manifest_path, encoding='utf-8') as fh:
        manifest = json.load(fh)
    by_status = Counter(r['status'] for r in out)
    manifest.update({
        'version': VERSION,
        'built': '2026-12-15',
        'note': manifest.get('note', '') + ' | Data safai 2026-12-15: saaf '
                'brand naam (asal brand_original mein), Verified-class Rx '
                'sakht, Verify-class Rx sirf chetawani badge (pharmacist '
                'tasdeeq pending), generic/company saboot walay fill, '
                '23 duplicate merge (stock/sale keeper par). Research: '
                'files/data-cleanup-2026-12-15/README-data-cleanup-report.md',
        'pakistan_total_after_cleanup': len(out),
        'by_status': dict(by_status),
        'verified_total': by_status.get('Pakistan-available', 0)
                          + by_status.get('Nayi (recent launch)', 0),
        'verify_total': by_status.get('Verify karna hai', 0),
        'generic_present': len(out) - after['generic_empty'],
        'data_cleanup_2026_12_15': {'before': before, 'after': after},
    })
    with open(manifest_path, 'w', encoding='utf-8') as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=2)
    print('Pehle:', before)
    print('Baad :', after)
    print('by_status:', dict(by_status))


if __name__ == '__main__':
    main()
