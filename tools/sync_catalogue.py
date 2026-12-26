"""GoliPOS catalogue sync — offline aur Firebase ek hi master file (2026-12-15).

Wajah (audit 2026-12-15): offline 2,186 medicine / Firebase 2,289 — farq
is liye tha ke offline par data safai (brand saaf, 23 duplicate merge,
expansion-1 ke 144 company-list items, zyada qeemat batches) lagi jabke
Firebase purani shakal par raha (RxGuard/OpenDoc duplicate variants zyada,
expansion-1 ghayab, qeemat sirf 81 medicine rows par). Brand satah par
Firebase ke tamam brand offline mein mojood thay; Firebase ki tamam
qeematein (brand+rakam+price_source) offline mein pehle se theen.

Usool: offline file master hai (saaf + zyada qeemat + zyada fields).
Firebase ki jo maloomat master mein khali thi (pack_size, manufacturer,
generic, source_url) woh pehle master mein merge hoti hai — sirf tab jab
brand+strength match dono taraf unique ho (ghalat variant par data nahi
lagta). Phir wohi file dono jagah likhi jati hai, taake dono catalogue
harf-ba-harf ek jaisay hon. Surgical/items 579 barqarar, qeemat/source
mehfooz, price_verified sab par 0 hi rehta hai (tasdeeq nahi hui).

Chalana: python3 software/tools/sync_catalogue.py
Dobara chalana mehfooz hai (idempotent) — sync ke baad dono file ek hain,
merge dobara kuch nahi badalta.
"""
import csv
import hashlib
import json
import os
import re
import sys
from collections import Counter, defaultdict

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OFF_PATH = os.path.join(BASE, 'software', 'data', 'pakistan_medicines.csv')
FB_PATH = os.path.join(BASE, 'software-firebase', 'public', 'data',
                       'pakistan_medicines.csv')
MANIFEST_PATH = os.path.join(BASE, 'software', 'data', 'catalogue_manifest.json')

# Master columns: offline schema + Firebase ke teen fields jo importer ko
# chahiyein (rx_status badge darja, controlled nishan, source_url saboot).
EXTRA_COLS = ['rx_status', 'controlled', 'source_url']


def norm(s):
    s = re.sub(r'(\d)\s+(mg|mcg|g|ml|iu|%)', r'\1\2', (s or '').lower())
    return ' '.join(re.sub(r'[^a-z0-9%]+', ' ', s).split())


def source_key(r):
    """core._source_key ki wohi shakal — pack/company/generic bharne se
    pehchan badle to purani pehchan prev_source_key mein mehfooz, taake
    stock/sale wali row update ho, duplicate na bane."""
    parts = [r['source'], r['brand'], r.get('generic_key', ''),
             r.get('strength', ''), r.get('dosage_form', ''), r['company'],
             r['pack_label'], r.get('drap_reg_no', '')]
    raw = '|'.join([parts[0] or ''] +
                   [str(p or '').strip().lower() for p in parts[1:]])
    return hashlib.sha1(raw.encode('utf-8')).hexdigest()


def read_csv(path):
    with open(path, newline='', encoding='utf-8-sig') as fh:
        reader = csv.DictReader(fh)
        return reader.fieldnames, list(reader)


def main():
    off_cols, off = read_csv(OFF_PATH)
    _, fb = read_csv(FB_PATH)
    report = {'offline_before': len(off), 'firebase_before': len(fb)}

    # Firebase rows brand+strength par index — sirf unique match istemal hoga.
    fb_by_key = defaultdict(list)
    for r in fb:
        fb_by_key[(norm(r['brand']), norm(r['strength']))].append(r)
    off_key_counts = Counter((norm(r['brand']), norm(r['strength'])) for r in off)

    fills = Counter()
    url_re = re.compile(r'https?://[^\s|]+')
    for r in off:
        for col in EXTRA_COLS:
            r.setdefault(col, '')
        # rx_status: Verified-class sakht, Verify-class sirf chetawani.
        if r['requires_prescription'] == '1':
            r['rx_status'] = 'verified'
        elif r.get('rx_warning') == '1':
            r['rx_status'] = 'verify'
        else:
            r['rx_status'] = 'none'
        # controlled: dawaai rows par nishan data mein nahi (khali = maloom
        # nahi), ghair-dawaai par 0 — purani Firebase shakal barqarar.
        if not r['controlled']:
            r['controlled'] = '' if r['item_category'] == 'Medicine' else '0'
        # source_url: note ke saboot URL se (Firebase ki source_url bhi
        # neeche unique match par aa sakti hai).
        if not r['source_url']:
            m = url_re.search(r.get('note') or '')
            if m:
                r['source_url'] = m.group(0).rstrip('.,)')
                fills['source_url_from_note'] += 1

        key = (norm(r['brand']), norm(r['strength']))
        cands = fb_by_key.get(key, [])
        if len(cands) != 1 or off_key_counts[key] != 1:
            continue
        f = cands[0]
        old_key = source_key(r)
        changed_identity = False
        # Firebase pack_size mein aksar sirf dosage form likha hai
        # ("Tablet"/"Syrup") — woh pack nahi, sirf adad wala pack bharo.
        fb_pack = (f.get('pack_size') or '').strip()
        if not r['pack_label'].strip() and fb_pack and any(
                ch.isdigit() for ch in fb_pack):
            r['pack_label'] = fb_pack
            fills['pack_label_from_firebase'] += 1
            changed_identity = True
        if not r['company'].strip() and (f.get('manufacturer') or '').strip():
            r['company'] = f['manufacturer'].strip()
            fills['company_from_firebase'] += 1
            changed_identity = True
        if not r['generic'].strip() and (f.get('generic') or '').strip():
            # Firebase generic mein strength bhi likhi hoti hai — importer
            # normalize kar leta hai; generic_key khali rakho taake DB
            # import par normalize ho jaye.
            r['generic'] = f['generic'].strip()
            fills['generic_from_firebase'] += 1
            changed_identity = True
        if not r['source_url'] and (f.get('source_url') or '').strip():
            r['source_url'] = f['source_url'].strip()
            fills['source_url_from_firebase'] += 1
        if changed_identity and not (r.get('prev_source_key') or '').strip():
            r['prev_source_key'] = old_key
            fills['prev_source_key_saved'] += 1

    cols = list(off_cols) + [c for c in EXTRA_COLS if c not in off_cols]
    for path in (OFF_PATH, FB_PATH):
        with open(path, 'w', newline='', encoding='utf-8') as fh:
            writer = csv.DictWriter(fh, fieldnames=cols, extrasaction='ignore')
            writer.writeheader()
            writer.writerows(off)

    cats = Counter(r['item_category'] for r in off)
    report.update({
        'final_total': len(off),
        'by_category': dict(cats),
        'medicine': cats.get('Medicine', 0),
        'non_medicine_surgical_etc': len(off) - cats.get('Medicine', 0),
        'priced_rows': sum(1 for r in off if float(r['mrp_pack'] or 0) > 0),
        'priced_medicine': sum(1 for r in off if r['item_category'] == 'Medicine'
                               and float(r['mrp_pack'] or 0) > 0),
        'price_verified_rows': sum(1 for r in off if r['price_verified'] == '1'),
        'rx_verified': sum(1 for r in off if r['rx_status'] == 'verified'),
        'rx_verify': sum(1 for r in off if r['rx_status'] == 'verify'),
        'fills': dict(fills),
        'identical_files': open(OFF_PATH, 'rb').read() == open(FB_PATH, 'rb').read(),
    })

    # Manifest version bump taake offline DB naya catalogue dobara import kare.
    with open(MANIFEST_PATH, encoding='utf-8') as fh:
        manifest = json.load(fh)
    manifest['version'] = '2026-12-15.8-catalogue-sync'
    manifest['catalogue_sync_2026_12_15'] = {
        'note': ('Offline master dono versions mein ek hi file. Firebase purani '
                 'shakal par tha (2,289 medicine: duplicate variants zyada, '
                 'expansion-1 ghayab, qeemat kam); us ki unique maloomat '
                 '(pack/company/generic/source_url, unique brand+strength '
                 'match par) master mein merge karke dono file ek jaisi kar '
                 'di gayeen. Sync se pehle ki Firebase file '
                 'files/audit-fix-2026-12-15/ mein mehfooz hai.'),
        'final_total': report['final_total'],
        'medicine': report['medicine'],
        'non_medicine': report['non_medicine_surgical_etc'],
        'priced_rows': report['priced_rows'],
        'price_verified': 0,
        'fills': report['fills'],
    }
    manifest['total'] = report['final_total']
    manifest['pakistan_total_after_cleanup'] = report['final_total']
    with open(MANIFEST_PATH, 'w', encoding='utf-8') as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=2)
        fh.write('\n')

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
