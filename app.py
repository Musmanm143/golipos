"""GoliPOS — offline local web UI. Chalayein: python3 app.py  (browser: http://127.0.0.1:8765)
Sirf Python stdlib + SQLite. Koi paid/external dependency nahi. Data isi computer par.
"""
import json, os, secrets, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from core import (PharmacyDB, PosError, seed_demo, receipt_text, whatsapp_text, num,
                  import_bundled_catalogue, print_receipt_escpos, qr_svg, whatsapp_link,
                  import_bundled_guidance, return_receipt_text)
from datetime import date, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
# EXE (PyInstaller frozen) mein DB/backups EXE ke saath wale folder mein,
# bundled catalogue data _MEIPASS se aata hai (core.bundled_data_dir).
APP_DIR = os.path.dirname(os.path.abspath(sys.executable)) if getattr(sys, 'frozen', False) else BASE
def _env(name, default=''):
    # Naya naam GOLIPOS_* pehle, purana PHARMACY_* bhi chalta rahe taake
    # purani setting/data kabhi na toote. DB file naam bhi purana
    # (data/pharmacy.db) hi rakha hai — data zaya honay ka risk nahi.
    return os.environ.get('GOLIPOS_' + name,
                          os.environ.get('PHARMACY_' + name, default))
DB_PATH = _env('DB', os.path.join(APP_DIR, 'data', 'pharmacy.db'))
BACKUP_DIR = _env('BACKUP_DIR', os.path.join(APP_DIR, 'backups'))
# Thermal printer (optional): network PHARMACY_PRINTER_HOST=192.168.1.50
# ya USB PHARMACY_PRINTER_DEVICE=/dev/usb/lp0 (Windows: COM/USB port naam).
# Set na ho to browser print fallback. Asal hardware NOT TESTED.
PRINTER_HOST = _env('PRINTER_HOST')
PRINTER_PORT = int(_env('PRINTER_PORT', '9100'))
PRINTER_DEVICE = _env('PRINTER_DEVICE')
PORT = int(_env('PORT', '8765'))
# Owner mobile view ke liye local network (Wi-Fi) par bhi sunta hai.
# Sirf isi computer tak rakhna ho to PHARMACY_HOST=127.0.0.1 set karein.
# Har screen login/PIN ke peeche hai; owner mobile session sirf-read hai.
HOST = _env('HOST', '0.0.0.0')
SHOT = _env('SCREENSHOT') == '1'  # sirf screenshot/dev, dukaan par OFF rakhein
db = PharmacyDB(DB_PATH)
seed_demo(db)
try:  # GitHub medicine lists (bundled data/) — pehli dafa import, phir version check se skip
    _cat = import_bundled_catalogue(db)
    print(f"Catalogue: Pakistan {_cat['pakistan_total']} "
          f"(verified {_cat['verified_total']}, verify {_cat['verify_total']})"
          f"{' (pehle se import shuda)' if _cat.get('skipped') else ''}")
except Exception as e:  # catalogue na mile to bhi POS chale
    print('Catalogue import nahi hua:', e)
try:  # symptom + lab guidance data (bundled CSV, idempotent)
    _g = import_bundled_guidance(db)
    print(f"Guidance: {_g['symptoms']} alamat, {_g['mappings']} mappings, "
          f"{_g['lab_panels']} lab panels, {_g['lab_values']} values, "
          f"{_g.get('fever_types',0)} bukhar kismain, {_g.get('diseases',0)} bimariyan")
except Exception as e:
    print('Guidance import nahi hua:', e)
def effective_backup_dir():
    # Settings mein folder set ho to wahi, warna default backups/
    return db.get_setting('backup_folder').strip() or BACKUP_DIR

try:  # Auto backup: waqt guzar gaya ho aur aaj ka na hua ho to abhi banao
    _ab = db.auto_backup_if_due(BACKUP_DIR)
    if _ab: print('Auto backup:', _ab)
except Exception as e:  # backup nakam ho to bhi POS chale
    print('Auto backup nahi hua:', e)

# Urdu font bundle (audit-fix 2026-12-15): Noto Nastaliq Urdu assets/fonts/
# mein hai (OFL licence saath) — internet baghair asal load hota hai, jis
# computer par Nastaliq installed na ho wahan bhi Urdu shakal durust.
FONT_FILES = {
    '/fonts/NotoNastaliqUrdu-Regular.ttf': 'NotoNastaliqUrdu-Regular.ttf',
    '/fonts/NotoNastaliqUrdu-Bold.ttf': 'NotoNastaliqUrdu-Bold.ttf',
}
FONT_FACE_CSS = """
@font-face{font-family:"Noto Nastaliq Urdu";font-weight:400;font-style:normal;font-display:swap;
src:local("Noto Nastaliq Urdu"),local("NotoNastaliqUrdu-Regular"),url("/fonts/NotoNastaliqUrdu-Regular.ttf") format("truetype")}
@font-face{font-family:"Noto Nastaliq Urdu";font-weight:700;font-style:normal;font-display:swap;
src:local("Noto Nastaliq Urdu Bold"),local("NotoNastaliqUrdu-Bold"),url("/fonts/NotoNastaliqUrdu-Bold.ttf") format("truetype")}
"""
URDU_FONT_STACK = '"Noto Nastaliq Urdu","Noto Naskh Arabic","Urdu Typesetting",system-ui,sans-serif'

def _font_path(name):
    meipass = getattr(sys, '_MEIPASS', None)
    for root in (meipass, BASE, APP_DIR):
        if root:
            cand = os.path.join(root, 'assets', 'fonts', name)
            if os.path.isfile(cand):
                return cand
    return None

sessions = {}  # tok -> (staff dict, expiry epoch)
session_kinds = {}  # tok -> 'pos' | 'owner_mobile' (sirf-read)
SESSION_HOURS = 12
MAX_BODY_BYTES = 15 * 1024 * 1024  # import file samet, is se bari request band
# RBAC: counter sirf counter kaam; qeemat/stock/khata/import/report pharmacist+;
# backup/staff/settings owner. Server par check hai, UI chhupana kaafi nahi.
PHARM = ('owner', 'pharmacist')
GET_ROLES = {
    '/api/prescriptions': PHARM, '/api/controlled': PHARM,
    '/api/report': PHARM, '/api/fbr': PHARM, '/api/guidance-log': PHARM,
    '/api/udhaar-reminders': PHARM, '/api/expiry-claims': PHARM,
    '/api/purchases': PHARM, '/api/day-cash': PHARM,
    '/api/order-proposal': PHARM, '/api/refill-reminders': PHARM,
    '/api/day-summary': PHARM, '/api/dead-stock': PHARM,
    '/api/barcode-labels': PHARM, '/api/owner-summary': ('owner',),
    '/api/loyalty': PHARM, '/api/supplier-schedule': PHARM,
    '/api/attendance': PHARM, '/api/cash-count': PHARM,
    '/api/expiry-discount': PHARM, '/api/charts': PHARM,
    '/api/backups': ('owner',), '/api/audit-log': ('owner',),
    '/api/pos-settings': ('owner',), '/api/export': ('owner',),
}
POST_ROLES = {
    '/api/medicine': PHARM, '/api/verify-price': PHARM, '/api/receive': PHARM,
    '/api/fbr-settings': ('owner',), '/api/fbr-process': PHARM,
    '/api/import-preview': PHARM, '/api/import-commit': PHARM,
    '/api/adjust': PHARM, '/api/party': PHARM, '/api/khata': PHARM,
    '/api/prescription': PHARM, '/api/staff': ('owner',),
    '/api/return': PHARM, '/api/shop-settings': ('owner',),
    '/api/backup': ('owner',), '/api/restore-backup': ('owner',),
    '/api/pos-settings': ('owner',), '/api/barcode-assign': PHARM,
    '/api/licence': ('owner',),
    '/api/loyalty-redeem': PHARM, '/api/supplier-schedule': PHARM,
    '/api/supplier-schedule-pay': PHARM,
    '/api/supplier-schedule-delete': PHARM, '/api/attendance': PHARM,
    '/api/cash-count': PHARM,
}

def make_session(st, kind='pos'):
    tok = secrets.token_hex(16)
    sessions[tok] = (st, time.time() + SESSION_HOURS * 3600)
    session_kinds[tok] = kind
    return tok

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body))); self.end_headers()
        self.wfile.write(body)
    def token(self):
        for part in self.headers.get('Cookie', '').split(';'):
            if part.strip().startswith('sess='): return part.strip()[5:]
        return ''
    def staff(self):
        entry = sessions.get(self.token())
        if not entry: return None
        st, expiry = entry[0], entry[1]
        if time.time() > expiry:
            sessions.pop(self.token(), None)
            session_kinds.pop(self.token(), None); return None
        return st
    def session_kind(self):
        return session_kinds.get(self.token(), 'pos')
    def body(self):
        try:
            n = int(self.headers.get('Content-Length', 0))
        except ValueError:
            raise PosError('invalid_request')
        if n < 0 or n > MAX_BODY_BYTES:
            raise PosError('body_too_large')
        if not n: return {}
        try:
            # NaN/Infinity JSON constants rad (red-team: NaN discount
            # par NaN total bill ban gaya tha)
            def _reject_const(x): raise ValueError(x)
            data = json.loads(self.rfile.read(n) or b'{}',
                              parse_constant=_reject_const)
        except Exception:
            raise PosError('invalid_json')
        if not isinstance(data, dict):
            raise PosError('invalid_json')
        return data

    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query)
        if u.path == '/owner':
            body = OWNER_HTML.encode()
            self.send_response(200); self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body); return
        if u.path == '/':
            body = HTML.encode()
            self.send_response(200); self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body); return
        if u.path in FONT_FILES:
            fpath = _font_path(FONT_FILES[u.path])
            if not fpath: return self.send_json({'error': 'font_not_found'}, 404)
            with open(fpath, 'rb') as fh: body = fh.read()
            self.send_response(200)
            self.send_header('Content-Type', 'font/ttf')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'public, max-age=31536000, immutable')
            self.end_headers(); self.wfile.write(body); return
        if u.path == '/api/staff-list':
            # Login dropdown ke liye naam/role khula hai, lekin discount
            # limit baghair login nahi (red-team RBAC).
            if self.staff():
                return self.send_json(db.q("SELECT id,name,role,discount_limit_pct,demo FROM staff WHERE active=1"))
            return self.send_json(db.q("SELECT id,name,role,demo FROM staff WHERE active=1"))
        st = self.staff()
        if not st: return self.send_json({'error': 'login_required'}, 401)
        if self.session_kind() == 'owner_mobile' and u.path != '/api/owner-summary':
            return self.send_json({'error': 'read_only'}, 403)
        if u.path in GET_ROLES and st['role'] not in GET_ROLES[u.path]:
            return self.send_json({'error': 'forbidden'}, 403)
        try:
            if u.path == '/api/me': return self.send_json({**st, 'settings': db.public_settings(), 'licence': db.licence_status()})
            if u.path == '/api/licence': return self.send_json(db.licence_status())
            if u.path == '/api/audit-log': return self.send_json(db.audit_log_list())
            if u.path == '/api/export':
                body = db.export_csv_zip(staff_id=st['id'])
                self.send_response(200)
                self.send_header('Content-Type', 'application/zip')
                self.send_header('Content-Disposition',
                                 'attachment; filename="golipos-export.zip"')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers(); self.wfile.write(body); return
            if u.path == '/api/dashboard':
                dash = db.dashboard()
                if st['role'] == 'counter':
                    # Munafa/laagat/kul udhaar counter ko nahi
                    # (UI pehle hi chhupati thi, API khula tha).
                    for k in ('today_profit', 'today_cost',
                              'customer_udhaar'):
                        dash.pop(k, None)
                return self.send_json(dash)
            if u.path == '/api/search':
                return self.send_json(db.search_medicines(
                    q.get('q', [''])[0], include_verify=q.get('include_verify', ['0'])[0] == '1',
                    item_category=q.get('category', [''])[0]))
            if u.path == '/api/alternatives':
                return self.send_json(db.alternatives(
                    int(q.get('id', ['0'])[0]),
                    include_verify=q.get('include_verify', ['0'])[0] == '1'))
            if u.path == '/api/catalogue': return self.send_json(db.catalogue_counts())
            if u.path == '/api/barcode':
                m = db.by_barcode(q.get('code', [''])[0])
                return self.send_json(m or {'error': 'not_found'}, 200 if m else 404)
            if u.path == '/api/stock':
                batches = db.batches()
                if st['role'] == 'counter':
                    for b in batches: b['cost_per_unit'] = None
                return self.send_json({'medicines': db.stock_list(), 'batches': batches,
                                       'low': db.low_stock(), 'expiry': db.expiry_alerts()})
            if u.path == '/api/parties':
                cust, supp = db.parties('customer'), db.parties('supplier')
                if st['role'] == 'counter':  # khata balance/phone counter ko nahi
                    for r in cust + supp:
                        r['balance'] = None; r['phone'] = ''
                return self.send_json({'customers': cust, 'suppliers': supp})
            if u.path == '/api/prescriptions': return self.send_json(db.prescriptions())
            if u.path == '/api/controlled': return self.send_json(db.controlled_register())
            if u.path == '/api/day-cash': return self.send_json(db.day_cash(q.get('date', [None])[0]))
            if u.path == '/api/report':
                today = date.today()
                frm = q.get('from', [(today - timedelta(days=29)).isoformat()])[0]
                to = q.get('to', [today.isoformat()])[0]
                return self.send_json(db.report(frm, to))
            if u.path == '/api/fbr':
                return self.send_json({'settings': db.fbr_settings(),
                                       'queue': db.fbr_queue_list(limit=50),
                                       'counts': db.fbr_queue_counts()})
            if u.path == '/api/guidance-symptoms':
                return self.send_json({'symptoms': db.guidance_symptoms_list(q.get('q', [''])[0]),
                                       'counts': db.guidance_counts()})
            if u.path == '/api/guidance-lab':
                return self.send_json({'tests': db.guidance_lab_list(q.get('q', [''])[0]),
                                       'counts': db.guidance_counts()})
            if u.path == '/api/guidance-diseases':
                return self.send_json({'diseases': db.guidance_diseases_list(q.get('q', [''])[0]),
                                       'counts': db.guidance_counts()})
            if u.path == '/api/guidance-fever-types':
                return self.send_json({'fever_types': db.guidance_fever_types_list(q.get('q', [''])[0]),
                                       'counts': db.guidance_counts()})
            if u.path == '/api/guidance-log': return self.send_json(db.guidance_log_list())
            if u.path == '/api/udhaar-reminders': return self.send_json(db.udhaar_reminders())
            if u.path == '/api/order-proposal':
                return self.send_json(db.order_proposal(
                    cover_days=q.get('cover', ['30'])[0],
                    history_days=q.get('history', ['30'])[0]))
            if u.path == '/api/refill-reminders':
                return self.send_json(db.refill_reminders(
                    horizon_days=q.get('horizon', ['7'])[0]))
            if u.path == '/api/day-summary':
                return self.send_json(db.day_summary(q.get('date', [None])[0]))
            if u.path == '/api/dead-stock':
                return self.send_json(db.dead_stock(q.get('days', ['90'])[0]))
            if u.path == '/api/barcode-labels':
                ids = [x for x in q.get('ids', [''])[0].split(',') if x.strip()]
                return self.send_json(db.barcode_labels(
                    medicine_ids=ids or None, copies=q.get('copies', ['1'])[0]))
            if u.path == '/api/customer-history':
                hist = db.customer_history(int(q.get('id', ['0'])[0]))
                if st['role'] == 'counter':  # khata balance/phone counter ko nahi
                    hist['customer']['balance'] = None
                    hist['customer']['phone'] = ''
                return self.send_json(hist)
            if u.path == '/api/owner-summary':
                return self.send_json(db.owner_summary(q.get('date', [None])[0]))
            if u.path == '/api/expiry-claims': return self.send_json(db.expiry_claims())
            if u.path == '/api/purchases': return self.send_json(db.purchase_receipts())
            if u.path == '/api/shop-settings': return self.send_json(db.shop_info())
            if u.path == '/api/loyalty': return self.send_json(db.loyalty_list())
            if u.path == '/api/supplier-schedule':
                return self.send_json(db.supplier_schedule_list())
            if u.path == '/api/attendance':
                return self.send_json(db.attendance_list(q.get('month', [None])[0]))
            if u.path == '/api/cash-count':
                return self.send_json({'preview': db.cash_count_preview(
                    q.get('date', [None])[0]), **db.cash_count_list()})
            if u.path == '/api/expiry-discount':
                return self.send_json(db.expiry_discount_suggestions(
                    q.get('within', ['90'])[0]))
            if u.path == '/api/charts':
                return self.send_json(db.charts_data(
                    months=q.get('months', ['12'])[0],
                    top_days=q.get('days', ['30'])[0]))
            if u.path == '/api/held': return self.send_json(db.list_held())
            if u.path == '/api/sales':
                return self.send_json(db.search_sales(q.get('q', [''])[0]))
            if u.path == '/api/sale-detail':
                sale = db.get_sale(int(q.get('id', ['0'])[0]))
                if not sale: return self.send_json({'error': 'sale_not_found'}, 404)
                sale['receipt'] = receipt_text(sale, width=48)
                sale['receipt58'] = receipt_text(sale, width=32)
                sale['receipt_a4'] = receipt_text(sale, width=80, urdu_name=True)
                sale['settings'] = db.public_settings()
                sale['whatsapp'] = whatsapp_text(sale)
                cust = db.one("SELECT phone FROM customers WHERE id=?",
                              (sale['customer_id'],)) if sale['customer_id'] else None
                sale['wa_link'] = whatsapp_link(cust['phone'] if cust else '', sale['whatsapp'])
                sale['shop_qr_svg'] = db.shop_qr_svg()
                if sale['customer_id']:
                    sale['loyalty'] = db.loyalty_balance(sale['customer_id'])
                return self.send_json(sale)
            if u.path == '/api/pos-settings':
                bdir = effective_backup_dir()
                files = sorted((f for f in os.listdir(bdir) if f.endswith('.db')),
                               reverse=True) if os.path.isdir(bdir) else []
                return self.send_json({'settings': db.pos_settings(), 'licence': db.licence_status(),
                    'staff': db.q("SELECT id,name,role,discount_limit_pct,demo FROM staff WHERE active=1"),
                    'backups': {'dir': bdir, 'files': files},
                    'fbr_counts': db.fbr_queue_counts()})
            if u.path == '/api/backups':
                bdir = effective_backup_dir()
                files = sorted((f for f in os.listdir(bdir) if f.endswith('.db')), reverse=True) if os.path.isdir(bdir) else []
                return self.send_json({'dir': bdir, 'files': files})
        except PosError as e: return self.send_json({'error': str(e)}, 400)
        except (ValueError, KeyError, TypeError):
            return self.send_json({'error': 'invalid_request'}, 400)
        except Exception as e:  # andar ki tafseel client ko nahi
            print('GET error:', repr(e))
            return self.send_json({'error': 'server_error'}, 500)
        return self.send_json({'error': 'not_found'}, 404)

    def do_POST(self):
        u = urlparse(self.path)
        try:
            data = self.body()
        except PosError as e:
            code = 413 if str(e) == 'body_too_large' else 400
            return self.send_json({'error': str(e)}, code)
        if u.path == '/api/logout':
            sessions.pop(self.token(), None)
            session_kinds.pop(self.token(), None)
            body = json.dumps({'ok': True}).encode()
            self.send_response(200); self.send_header('Content-Type', 'application/json')
            self.send_header('Set-Cookie', 'sess=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0')
            self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body); return
        if u.path == '/api/login':
            try:
                st = db.login(data.get('staff_id'), data.get('pin', ''))
            except PosError as e:
                return self.send_json({'error': str(e)}, 429)
            if not st: return self.send_json({'error': 'wrong_pin'}, 401)
            tok = make_session(st)
            body = json.dumps(st).encode()
            self.send_response(200); self.send_header('Content-Type', 'application/json')
            self.send_header('Set-Cookie', f'sess={tok}; Path=/; HttpOnly; SameSite=Strict')
            self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body); return
        if u.path == '/api/owner-login':
            # Owner mobile: sirf owner role, sirf-read session (POST band)
            try:
                st = db.login(data.get('staff_id'), data.get('pin', ''))
            except PosError as e:
                return self.send_json({'error': str(e)}, 429)
            if not st: return self.send_json({'error': 'wrong_pin'}, 401)
            if st['role'] != 'owner':
                return self.send_json({'error': 'owner_only'}, 403)
            db.audit(st['id'], 'owner_mobile_login', self.client_address[0])
            db.conn.commit()
            tok = make_session(st, kind='owner_mobile')
            body = json.dumps({'ok': True, 'name': st['name'],
                               'read_only': True}).encode()
            self.send_response(200); self.send_header('Content-Type', 'application/json')
            self.send_header('Set-Cookie', f'sess={tok}; Path=/; HttpOnly; SameSite=Strict')
            self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body); return
        if u.path == '/api/demo-login' and SHOT:  # screenshot mode only
            row = db.one("SELECT id FROM staff WHERE demo=1 ORDER BY id LIMIT 1")
            st = db.login(row['id'], '1234'); tok = make_session(st)
            body = json.dumps(st).encode()
            self.send_response(200); self.send_header('Content-Type', 'application/json')
            self.send_header('Set-Cookie', f'sess={tok}; Path=/; HttpOnly; SameSite=Strict')
            self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body); return
        st = self.staff()
        if not st: return self.send_json({'error': 'login_required'}, 401)
        if self.session_kind() == 'owner_mobile':
            return self.send_json({'error': 'read_only'}, 403)
        if u.path in POST_ROLES and st['role'] not in POST_ROLES[u.path]:
            return self.send_json({'error': 'forbidden'}, 403)
        try:
            if u.path == '/api/licence':
                return self.send_json(db.apply_licence_code(
                    data.get('code', ''), staff_id=st['id']))
            if u.path == '/api/change-pin':
                return self.send_json(db.change_pin(st['id'], data.get('old_pin', ''),
                                                    data.get('new_pin', '')))
            if u.path == '/api/sale':
                sale = db.create_sale(st, data.get('items', []), data.get('discount_pct', 0),
                    data.get('paid', 0), data.get('payment_method', 'cash'),
                    data.get('customer_id') or None, data.get('patient_name', ''), data.get('doctor_name', ''))
                width = 32 if int(data.get('receipt_width_mm', 80)) <= 58 else 48
                sale['receipt'] = receipt_text(sale, width=width)
                sale['receipt80'] = receipt_text(sale, width=48)
                sale['receipt58'] = receipt_text(sale, width=32)
                sale['receipt_a4'] = receipt_text(sale, width=80, urdu_name=True)
                sale['settings'] = db.public_settings()
                try:  # sale ke baad auto backup check (nakami sale nahi rokti)
                    _ab = db.auto_backup_if_due(BACKUP_DIR, staff_id=st['id'])
                    if _ab: sale['auto_backup'] = os.path.basename(_ab)
                except Exception as e:
                    print('Auto backup nahi hua:', e)
                sale['whatsapp'] = whatsapp_text(sale)
                cust = db.one("SELECT phone FROM customers WHERE id=?",
                              (data.get('customer_id'),)) if data.get('customer_id') else None
                sale['wa_link'] = whatsapp_link(cust['phone'] if cust else '', sale['whatsapp'])
                if sale.get('fbr', {}).get('qr_payload'):
                    sale['fbr_qr_svg'] = qr_svg(sale['fbr']['qr_payload'])
                sale['shop_qr_svg'] = db.shop_qr_svg()
                if sale.get('customer_id'):
                    _lb = db.loyalty_balance(sale['customer_id'])
                    _rate = _lb['config']['rs_per_point']
                    sale['loyalty'] = {**_lb,
                        'earned_this_bill': int(sale['total'] // _rate)}
                return self.send_json(sale)
            if u.path == '/api/hold':
                return self.send_json(db.hold_bill(st, data.get('payload', {}),
                                                   data.get('label', '')))
            if u.path == '/api/held-resume':
                return self.send_json(db.resume_held(int(data.get('held_id', 0)), st['id'], actor=st))
            if u.path == '/api/held-delete':
                return self.send_json(db.delete_held(int(data.get('held_id', 0)), st['id'], actor=st))
            if u.path == '/api/return':
                ret = db.create_return(st, int(data.get('sale_id', 0)),
                    data.get('items', []), data.get('reason', ''),
                    data.get('refund_method', 'cash'))
                ret['receipt'] = return_receipt_text(ret, width=48)
                ret['receipt58'] = return_receipt_text(ret, width=32)
                ret['receipt_a4'] = return_receipt_text(ret, width=80, urdu_name=True)
                ret['settings'] = db.public_settings()
                return self.send_json(ret)
            if u.path == '/api/pos-settings':
                return self.send_json({'settings': db.save_pos_settings(
                    data, staff_id=st['id'], actor_role=st['role'])})
            if u.path == '/api/shop-settings':
                return self.send_json(db.save_shop_settings(
                    name=data.get('name', ''), address=data.get('address', ''),
                    phone=data.get('phone', ''), licence=data.get('licence', ''),
                    return_policy=data.get('return_policy', ''), staff_id=st['id'],
                    name_ur=data.get('name_ur'), whatsapp=data.get('whatsapp'),
                    licence_category=data.get('licence_category'),
                    pharmacist_name=data.get('pharmacist_name'),
                    logo=data.get('logo')))
            if u.path == '/api/guidance-evaluate':
                return self.send_json(db.guidance_evaluate(
                    data.get('symptom_id'), age_months=data.get('age_months'),
                    weight_kg=data.get('weight_kg'), red_flag=bool(data.get('red_flag')),
                    pregnant=bool(data.get('pregnant')), allergy=data.get('allergy', ''),
                    chronic=data.get('chronic', ''), days=data.get('days'),
                    staff_id=st['id'],
                    dengue_suspected=bool(data.get('dengue_suspected'))))
            if u.path == '/api/guidance-confirm':
                return self.send_json(db.guidance_confirm(
                    data.get('staff_id'), data.get('pin', ''),
                    data.get('symptom_id', ''), data.get('generic', '')))
            if u.path == '/api/guidance-fever-evaluate':
                return self.send_json(db.guidance_fever_evaluate(
                    answers=data.get('answers', {}), days=data.get('days'),
                    season_region=data.get('season_region', ''),
                    age_months=data.get('age_months'), staff_id=st['id']))
            if u.path == '/api/guidance-cart-check':
                return self.send_json(db.guidance_cart_check(
                    data.get('medicine_ids', []),
                    fever_context=data.get('fever_context', '')))
            if u.path == '/api/guidance-lab-evaluate':
                return self.send_json(db.guidance_lab_evaluate(
                    data.get('test_id'), value=data.get('value'),
                    range_low=data.get('range_low'), range_high=data.get('range_high'),
                    unit=data.get('unit', ''), staff_id=st['id']))
            if u.path == '/api/print-receipt':
                # Direct ESC/POS koshish; na ho to UI browser print fallback karegi.
                # Drawer kick audit mein: baghair bill drawer khulna trace ho.
                db.audit(st['id'], 'print_receipt',
                         f"drawer={bool(data.get('drawer_kick'))} "
                         f"chars={len(str(data.get('receipt', '')))}")
                db.conn.commit()
                _ps = db.public_settings()
                return self.send_json(print_receipt_escpos(
                    data.get('receipt', ''), width_mm=int(data.get('width_mm', 80)),
                    host=PRINTER_HOST, port=PRINTER_PORT, device=PRINTER_DEVICE,
                    drawer_kick=bool(data.get('drawer_kick', _ps['cash_drawer'])),
                    copies=int(data.get('copies', _ps['print_copies']))))
            if u.path == '/api/medicine':
                mid = db.add_medicine(staff_id=st['id'], **{k: data.get(k) for k in
                    ['brand','generic','company','barcode','pack_units','strip_units','unit_name','mrp_pack',
                     'sale_price_pack','low_stock_units','requires_prescription','controlled','item_category','warranty_note']})
                return self.send_json({'id': mid})
            if u.path == '/api/barcode-assign':
                return self.send_json(db.assign_internal_barcode(
                    int(data.get('medicine_id', 0)), staff_id=st['id']))
            if u.path == '/api/verify-price':
                db.verify_price(data['medicine_id'], data['sale_price_pack'],
                                data.get('mrp_pack'), staff_id=st['id'])
                return self.send_json({'ok': True})
            if u.path == '/api/receive':
                bid = db.receive_goods(data['medicine_id'], data['batch_no'], data['expiry_date'],
                    int(num(data['qty_units'])), data.get('cost_per_unit', 0),
                    data.get('supplier_id') or None, st['id'],
                    tp_per_unit=data.get('tp_per_unit'), discount_pct=data.get('discount_pct', 0),
                    bonus_qty=data.get('bonus_qty', 0), other_cost=data.get('other_cost', 0),
                    scheme_note=data.get('scheme_note', ''))
                rec = db.one("SELECT * FROM goods_receipts WHERE batch_id=?", (bid,))
                return self.send_json({'batch_id': bid, 'receipt': rec})
            if u.path == '/api/fbr-settings':
                if st['role'] != 'owner': return self.send_json({'error': 'owner_only'}, 403)
                return self.send_json(db.save_fbr_settings(
                    enabled=bool(data.get('enabled')), mode=data.get('mode', 'mock'),
                    ntn=data.get('ntn', ''), strn=data.get('strn', ''),
                    pos_id=data.get('pos_id', ''), shop_name=data.get('shop_name', ''),
                    tax_enabled=bool(data.get('tax_enabled')), tax_pct=data.get('tax_pct', 0),
                    token=data.get('token') or None, staff_id=st['id']))
            if u.path == '/api/fbr-process':
                result = db.fbr_process_queue()
                return self.send_json({**result, 'counts': db.fbr_queue_counts(),
                                       'queue': db.fbr_queue_list(limit=50)})
            if u.path in ('/api/import-preview', '/api/import-commit'):
                kw = dict(filename=data.get('filename', ''),
                          content_text=data.get('content_text'),
                          content_b64=data.get('content_b64'),
                          mapping=data.get('mapping'),
                          qty_mode=data.get('qty_mode', 'pack'),
                          tp_mode=data.get('tp_mode', 'pack'))
                if u.path == '/api/import-preview':
                    return self.send_json(db.preview_stock_import(**kw))
                return self.send_json(db.commit_stock_import(
                    **kw, supplier_name=data.get('supplier_name', ''),
                    confirm_prices=bool(data.get('confirm_prices')),
                    staff_id=st['id']))
            if u.path == '/api/adjust':
                db.adjust_stock(data['batch_id'], int(num(data['delta_units'])), data.get('reason', ''), st['id'])
                return self.send_json({'ok': True})
            if u.path == '/api/party':
                return self.send_json({'id': db.add_party(data['party_type'], data['name'], data.get('phone', ''), staff_id=st['id'])})
            if u.path == '/api/khata':
                db.khata_entry(data['party_type'], data['party_id'], data['kind'], data['amount'], data.get('note', ''), staff_id=st['id'])
                return self.send_json({'balance': db.khata_balance(data['party_type'], data['party_id'])})
            if u.path == '/api/prescription':
                return self.send_json({'id': db.add_prescription(data['customer_name'], data['doctor_name'],
                    data.get('rx_date'), data.get('notes', ''), data.get('photo_path', ''))})
            if u.path == '/api/staff':
                if st['role'] != 'owner': return self.send_json({'error': 'owner_only'}, 403)
                return self.send_json({'id': db.add_staff(data['name'], data['pin'], data.get('role', 'counter'),
                                                          num(data.get('discount_limit_pct', 5)), actor_id=st['id'])})
            if u.path == '/api/loyalty-redeem':
                return self.send_json(db.loyalty_redeem(
                    data.get('customer_id'), data.get('points', 0),
                    staff_id=st['id']))
            if u.path == '/api/supplier-schedule':
                return self.send_json(db.supplier_schedule_add(
                    data.get('supplier_id'), data.get('due_date', ''),
                    data.get('amount', 0), data.get('note', ''),
                    staff_id=st['id']))
            if u.path == '/api/supplier-schedule-pay':
                return self.send_json(db.supplier_schedule_pay(
                    data.get('schedule_id'), data.get('paid_amount'),
                    record_khata=bool(data.get('record_khata', True)),
                    staff_id=st['id']))
            if u.path == '/api/supplier-schedule-delete':
                return self.send_json(db.supplier_schedule_delete(
                    data.get('schedule_id'), staff_id=st['id']))
            if u.path == '/api/attendance':
                return self.send_json(db.attendance_mark(
                    data.get('staff_id'), data.get('att_date', ''),
                    data.get('status', 'present'), data.get('in_time', ''),
                    data.get('out_time', ''), data.get('note', ''),
                    marked_by=st['id']))
            if u.path == '/api/cash-count':
                return self.send_json(db.cash_count_save(
                    day=data.get('date'), counted_cash=data.get('counted_cash'),
                    opening_cash=data.get('opening_cash', 0),
                    denominations=data.get('denominations'),
                    note=data.get('note', ''), staff_id=st['id']))
            if u.path == '/api/backup':
                bdir = effective_backup_dir()
                path = db.backup(bdir, staff_id=st['id'])
                return self.send_json({'ok': True, 'file': os.path.basename(path), 'dir': bdir,
                                       'verify': db.verify_backup(path)})
            if u.path == '/api/restore-backup':
                fname = os.path.basename(str(data.get('file', '')))  # sirf backup folder ki file
                if not fname:
                    return self.send_json({'error': 'backup_invalid'}, 400)
                return self.send_json(db.restore_backup(
                    os.path.join(effective_backup_dir(), fname), staff_id=st['id']))
        except PosError as e: return self.send_json({'error': str(e)}, 400)
        except (ValueError, KeyError, TypeError):
            return self.send_json({'error': 'invalid_request'}, 400)
        except Exception as e:  # andar ki tafseel client ko nahi
            print('POST error:', repr(e))
            return self.send_json({'error': 'server_error'}, 500)
        return self.send_json({'error': 'not_found'}, 404)

OWNER_HTML = r"""<!DOCTYPE html>
<html lang="ur" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>GoliPOS — Owner View · مالک کا موبائل صفحہ</title>
<style>__FONT_FACE_CSS__
*{box-sizing:border-box}body{margin:0;font-family:__URDU_FONT_STACK__;
background:#edf6f1;color:#12312a;line-height:1.7;font-size:17px}
header{background:#047857;color:#fff;padding:14px 18px}
header h1{margin:0;font-size:24px;display:flex;align-items:center;gap:9px}
.goli-logo{width:34px;height:34px;flex:0 0 auto}.wordmark{direction:ltr;unicode-bidi:isolate}header .sub{opacity:.92;font-size:14px}
main{max-width:620px;margin:auto;padding:14px}
.card{background:#fff;border:1px solid #d9eae2;border-radius:18px;padding:18px;margin:12px 0;
box-shadow:0 2px 10px rgba(4,80,60,.06)}
.kpis{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.kpi-card{background:#fff;border:1px solid #d9eae2;border-radius:16px;padding:14px}
.kpi-label{font-size:13px;font-weight:800;color:#5b756c;letter-spacing:.04em}
.kpi{font-size:29px;font-weight:800;line-height:1.5}
.mut{color:#5b756c}.amber{color:#d97706;font-weight:800}.red{color:#b91c1c;font-weight:800}
label{display:block;font-weight:700;margin-top:12px}
input,select{width:100%;min-height:52px;padding:8px 14px;border:2px solid #d9eae2;border-radius:14px;font:inherit}
button{min-height:52px;padding:8px 22px;border-radius:999px;border:none;background:#059669;
color:#fff;font:inherit;font-weight:800;cursor:pointer;width:100%}
button.ghost{background:#e2f2e9;color:#12312a}
.row{display:flex;gap:10px}.row>*{flex:1}
table{width:100%;border-collapse:collapse}td,th{padding:7px 4px;border-bottom:1px solid #d9eae2;text-align:start}
.hidden{display:none!important}
</style></head><body>
<header><h1><svg class="goli-logo" viewBox="0 0 48 48" aria-hidden="true" focusable="false"><g transform="rotate(-35 24 24)"><rect x="5" y="15" width="38" height="18" rx="9" fill="#ffffff" stroke="#ffffff" stroke-width="3"/><path d="M24 15 L14 15 A9 9 0 0 0 14 33 L24 33 Z" fill="#f59e0b"/><line x1="24" y1="15" x2="24" y2="33" stroke="#047857" stroke-width="2.5"/></g></svg><span class="wordmark" dir="ltr">Goli<span style="color:#fbbf24">POS</span></span> — مالک کا صفحہ</h1>
<div class="sub">Owner mobile view · صرف دیکھنا، تبدیلی نہیں · Read-only</div></header>
<main>
<section id="login" class="card">
<h2>مالک لاگ ان <span class="mut" style="font-size:14px">Owner PIN Login</span></h2>
<label>مالک <span class="mut">Owner</span><select id="staffSel"></select></label>
<label>PIN<input id="pin" type="password" inputmode="numeric" dir="ltr" autocomplete="off"></label>
<p class="amber">⚠ یہ صفحہ صرف مالک کے PIN سے کھلتا ہے اور اس سے کوئی تبدیلی نہیں ہو سکتی۔</p>
<button id="loginBtn">داخل ہوں / Login</button>
<p id="err" class="red" role="alert"></p></section>
<section id="view" class="hidden">
<div class="row"><button class="ghost" id="refresh">↻ تازہ کریں / Refresh</button>
<button class="ghost" id="logout">🚪 Logout</button></div>
<div id="body"></div>
<p class="mut">یہ معلومات اسی کمپیوٹر سے آتی ہیں (local network) — انٹرنیٹ پر کچھ نہیں جاتا۔
This stays on your local network.</p>
</section>
</main>
<script>
const $=s=>document.querySelector(s);
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const rs=n=>'<bdi dir="ltr">Rs '+Number(n||0).toLocaleString('en-PK',{minimumFractionDigits:2})+'</bdi>';
async function api(p,o){const r=await fetch(p,o);const j=await r.json().catch(()=>({}));
 if(!r.ok)throw new Error(j.error||r.status);return j}
async function loadStaff(){const list=await api('/api/staff-list');
 const owners=list.filter(s=>s.role==='owner');
 $('#staffSel').innerHTML=owners.map(s=>`<option value="${s.id}">${esc(s.name)}</option>`).join('')
  ||'<option value="">— مالک نہیں ملا / No owner —</option>'}
async function show(){const d=await api('/api/owner-summary');const t=d.today;
 $('#login').classList.add('hidden');$('#view').classList.remove('hidden');
 $('#body').innerHTML=`
 <div class="card"><b>${esc(d.shop.name)}</b> · <bdi dir="ltr">${d.date}</bdi>
 <div class="mut">آج کا خلاصہ / Today</div></div>
 <div class="kpis">
 <div class="kpi-card"><div class="kpi-label">آج فروخت / SALE (${t.sales_count} بل)</div>
  <div class="kpi">${rs(t.sales_total)}</div></div>
 <div class="kpi-card"><div class="kpi-label">آج منافع / PROFIT</div>
  <div class="kpi">${rs(t.profit)}</div></div>
 <div class="kpi-card"><div class="kpi-label">کیش دراز اندازہ / CASH</div>
  <div class="kpi">${rs(t.cash_expected)}</div>
  <div class="mut">بل کیش ${rs(t.cash_received)} · وصولی ${rs(t.udhaar_collected)}</div></div>
 <div class="kpi-card"><div class="kpi-label">ادھار باقی / UDHAAR</div>
  <div class="kpi">${rs(t.customer_udhaar_total)}</div>
  <div class="mut">آج دیا ${rs(t.udhaar_today)} · سپلائر دینا ${rs(t.supplier_payable_total)}</div></div>
 <div class="kpi-card"><div class="kpi-label">اسٹاک قیمت / STOCK VALUE</div>
  <div class="kpi">${rs(d.stock_value)}</div>
  <div class="mut"><bdi>${d.stock_units}</bdi> units · کم اسٹاک <bdi>${t.low_stock_count}</bdi></div></div>
 <div class="kpi-card"><div class="kpi-label">ایکسپائری / EXPIRY</div>
  <div class="kpi ${t.expiry.expired_batches?'red':''}"><bdi>${t.expiry.expired_batches}</bdi></div>
  <div class="mut">expire شدہ ${rs(t.expiry.expired_value)} · قریب (${t.expiry.alert_days} دن)
  <bdi>${t.expiry.near_batches}</bdi> batch ${rs(t.expiry.near_value)}</div></div>
 </div>
 <div class="card"><h3>کم اسٹاک / Low stock (${d.low_stock.length})</h3>
 ${d.low_stock.map(m=>`<div>${esc(m.brand)} — <bdi>${m.stock_units}</bdi>
  <span class="mut">(حد <bdi>${m.limit}</bdi>)</span></div>`).join('')||'<p class="mut">—</p>'}</div>
 <div class="card"><h3>سب سے زیادہ ادھار / Top udhaar</h3>
 <table>${d.top_debtors.map(p=>`<tr><td>${esc(p.name)}</td>
  <td><bdi dir="ltr">${esc(p.phone)}</bdi></td><td>${rs(p.balance)}</td></tr>`).join('')
  ||'<tr><td>—</td></tr>'}</table></div>
 <div class="card"><h3>آج زیادہ بکنے والی / Top sellers</h3>
 ${t.top_sellers.map(x=>`<div>${esc(x.brand)} — <bdi>${x.qty}</bdi> · ${rs(x.amount)}</div>`).join('')
  ||'<p class="mut">—</p>'}</div>`}
$('#loginBtn').onclick=async()=>{try{
 await api('/api/owner-login',{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({staff_id:+$('#staffSel').value,pin:$('#pin').value})});
 $('#pin').value='';await show()}
 catch(e){$('#err').textContent=e.message==='owner_only'
  ?'یہ صفحہ صرف مالک کے لیے ہے / Owner only'
  :e.message==='pin_locked'?'PIN بند ہے — 5 منٹ بعد کوشش کریں / PIN locked'
  :'PIN غلط / Wrong PIN'}};
$('#pin').addEventListener('keydown',e=>{if(e.key==='Enter')$('#loginBtn').click()});
$('#refresh').onclick=()=>show().catch(()=>location.reload());
$('#logout').onclick=async()=>{await fetch('/api/logout',{method:'POST'});location.reload()};
loadStaff();show().catch(()=>{});
</script></body></html>"""


HTML = r"""<!DOCTYPE html>
<html lang="ur" dir="rtl">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>GoliPOS — فارمیسی</title>
<script>/* rtl-ui: dir/lang pehle paint se pehle */
var L=localStorage.getItem('lang')||'ur';document.documentElement.lang=L;
document.documentElement.dir=(L==='ur'?'rtl':'ltr');</script>
<style>__FONT_FACE_CSS__
:root{--brand:#047857;--brand2:#059669;--bg:#edf6f1;--card:#fff;--ink:#12312a;--mut:#5b756c;
--amber:#d97706;--orange:#f59e0b;--red:#b91c1c;--line:#d9eae2;--mint:#e2f2e9}
*{box-sizing:border-box}body{margin:0;font-family:__URDU_FONT_STACK__;
background:var(--bg);color:var(--ink);line-height:1.65;font-size:17px}
button,input,select,textarea{font:inherit}
:focus-visible{outline:3px solid var(--orange);outline-offset:2px}
header{background:#fff;color:var(--ink);padding:10px 20px;display:flex;gap:12px;align-items:center;flex-wrap:wrap;
box-shadow:0 1px 8px rgba(4,80,60,.10);position:sticky;top:0;z-index:20}
header h1{font-size:26px;margin:0;color:var(--brand);cursor:pointer;letter-spacing:-.5px}
header h1 .pos{color:var(--orange)}
header h1{display:flex;align-items:center;gap:9px}
.goli-logo{width:36px;height:36px;flex:0 0 auto;vertical-align:-9px}
.wordmark{direction:ltr;unicode-bidi:isolate;font-weight:800;color:var(--brand);letter-spacing:-.5px}
.wordmark .pos{color:var(--orange)}
.login-brand{text-align:center;margin:6px 0 2px}
.login-brand .goli-logo{width:64px;height:64px}
.login-brand .wordmark{display:block;font-size:40px;line-height:1.25}
.login-brand .tag{color:var(--mut);font-weight:700}
.brand-strip{display:flex;align-items:center;gap:10px;margin:14px 0 4px;font-size:28px}
.brand-strip .mut{font-size:17px;font-weight:700}
.demo-badge{background:#fef3c7;color:#92400e;padding:2px 12px;border-radius:999px;font-weight:700;font-size:14px}
.offline-badge{background:var(--mint);color:var(--brand);padding:2px 14px;border-radius:999px;font-weight:700;font-size:15px}
header .spacer{flex:1}
nav{display:flex;gap:10px;flex-wrap:wrap;padding:14px 20px 4px;max-width:1400px;margin:auto}
nav button,.big{min-height:50px;padding:8px 22px;font-size:19px;border-radius:999px;border:2px solid transparent;
background:var(--mint);color:var(--ink);cursor:pointer;font-weight:700}
nav button[aria-current="page"]{background:var(--brand);color:#fff}
#subnav{display:flex;gap:8px;flex-wrap:wrap;padding:8px 20px 2px;max-width:1400px;margin:auto}
#subnav button{min-height:42px;padding:5px 18px;font-size:16px;border-radius:999px;border:2px solid var(--line);
background:#fff;color:var(--mut);cursor:pointer;font-weight:700}
#subnav button[aria-current="page"]{border-color:var(--brand);color:var(--brand);background:var(--mint)}
.big.primary{background:var(--brand2);color:#fff}.big.warn{background:var(--amber);color:#fff}
.big.charge{background:linear-gradient(180deg,#fbbf24,#f59e0b);color:#fff;font-size:24px;min-height:64px;
border-radius:16px;width:100%;box-shadow:0 4px 14px rgba(245,158,11,.4)}
main{padding:8px 20px 10px;max-width:1400px;margin:auto}
.card{background:var(--card);border:1px solid var(--line);border-radius:18px;padding:20px;margin:14px 0;
box-shadow:0 2px 10px rgba(4,80,60,.06)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}
.kpi-card{background:#fff;border-radius:18px;padding:16px 20px;box-shadow:0 2px 10px rgba(4,80,60,.06);border:1px solid var(--line)}
.kpi-label{font-size:14px;font-weight:800;letter-spacing:.06em;color:var(--mut);text-transform:uppercase}
.kpi{font-size:36px;font-weight:800;color:var(--ink);line-height:1.3}
.kpi.warn-num{color:var(--amber)}
.mut{color:var(--mut)} .en{font-size:13px;color:var(--mut);display:block;line-height:1.4}
label{display:block;font-weight:700;margin-top:12px}
input,select,textarea{width:100%;min-height:50px;padding:8px 14px;border:2px solid var(--line);border-radius:14px;background:#fff}
input:focus,select:focus{border-color:var(--brand2);outline:none;box-shadow:0 0 0 3px var(--mint)}
table{width:100%;border-collapse:collapse}th,td{padding:9px;border-bottom:1px solid var(--line);text-align:start}
.alert-red{color:var(--red);font-weight:800}.alert-amber{color:var(--amber);font-weight:800}
.row{display:flex;gap:12px;flex-wrap:wrap;align-items:end}.row>*{flex:1;min-width:180px}
#receipt,.receipt-box{white-space:pre-wrap;font-family:ui-monospace,monospace;direction:ltr;text-align:left;background:#fff;
border:2px dashed #bbb;padding:16px;max-width:80mm;line-height:1.45;font-size:14px;border-radius:8px}
.skip{position:absolute;inset-inline-start:12px;top:-60px;background:#fff;padding:10px;z-index:30}
.skip:focus{top:12px}.hidden{display:none!important}
/* Counter B style: left search+tiles, right bill card (LTR frame, andar Urdu RTL) */
.counter-wrap{display:grid;grid-template-columns:1fr 400px;gap:16px;direction:ltr;align-items:start}
[dir="rtl"] .counter-wrap>*{direction:rtl}
[dir="ltr"] .counter-wrap>*{direction:ltr}
@media(max-width:900px){.counter-wrap{grid-template-columns:1fr}}
.kpi-strip{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin:6px 0 14px}
.search-big{position:relative}
.search-big input{min-height:64px;font-size:22px;border-radius:18px;border:2.5px solid var(--brand2);
padding-inline-start:52px;box-shadow:0 3px 12px rgba(4,120,87,.12)}
.search-big .fkey{position:absolute;inset-inline-end:16px;top:50%;transform:translateY(-50%)}
.cat-chips{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}
.cat-chips button{border:2px solid var(--line,#d7e3dc);background:#fff;border-radius:999px;padding:6px 14px;min-height:40px;font:inherit;cursor:pointer}
.cat-chips button.sel{background:var(--green,#0a7d4f);color:#fff;border-color:var(--green,#0a7d4f);font-weight:700}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:12px;margin-top:14px}
.tile{background:#fff;border:2px solid var(--line);border-radius:18px;padding:14px 16px;cursor:pointer;
box-shadow:0 2px 8px rgba(4,80,60,.05);text-align:start;width:100%}
.tile:hover{border-color:var(--brand2)}
.tile.sel{border-color:var(--brand);background:#f2fbf6;box-shadow:0 0 0 3px var(--mint)}
.tile:disabled{opacity:.5;cursor:not-allowed}
.tile .brand{font-weight:800;font-size:19px}
.tile .price{font-size:22px;font-weight:800;color:var(--brand);float:inline-end}
.badge{display:inline-block;padding:0 10px;border-radius:999px;font-size:13px;font-weight:700;background:var(--mint);color:var(--brand)}
.badge.low{background:#fef3c7;color:#92400e}.badge.exp{background:#fee2e2;color:var(--red)}
.badge.rx{background:#fee2e2;color:var(--red)}
.bill-card{background:#fff;border-radius:20px;padding:20px;box-shadow:0 4px 18px rgba(4,80,60,.10);
border:1px solid var(--line);position:sticky;top:76px}
.bill-card h3{margin:0;font-size:24px}
.bill-lines{width:100%;border-collapse:collapse;font-size:16px}
.bill-lines th{color:var(--mut);font-size:13px;text-transform:uppercase;letter-spacing:.05em}
.bill-lines td{padding:8px 4px;vertical-align:top}
.qty-btn{min-width:38px;min-height:38px;border-radius:10px;border:2px solid var(--line);background:var(--mint);
font-weight:800;cursor:pointer}
.net-total{background:linear-gradient(135deg,var(--brand),var(--brand2));color:#fff;border-radius:16px;
padding:12px 20px;margin:14px 0}
.net-total .lbl{font-size:14px;font-weight:800;letter-spacing:.08em;opacity:.9}
.net-total .amt{font-size:46px;font-weight:800;line-height:1.2}
.pay-boxes{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin:10px 0}
.pay-box{background:#f4faf7;border-radius:14px;padding:8px 14px;text-align:center}
.pay-box .lbl{font-size:14px;font-weight:800;color:var(--mut)}
.pay-box .amt{font-size:26px;font-weight:800}
.pay-box.change-ok{background:var(--mint);color:var(--brand)}
.pay-box.balance-due{background:#fef3c7;color:#92400e}
kbd{background:#fff;border:1.5px solid #cbd5d1;border-bottom-width:3px;border-radius:6px;padding:0 7px;
font-family:inherit;font-size:13px;font-weight:800}
.fkeys{display:flex;gap:14px;flex-wrap:wrap;justify-content:center;color:var(--mut);font-size:14px;margin-top:10px}
.held-chip{display:inline-flex;gap:8px;align-items:center;background:#fff7e6;border:2px solid var(--orange);
border-radius:999px;padding:4px 8px 4px 16px;margin:0 6px 8px 0;font-weight:700}
.held-chip button{border:none;background:var(--orange);color:#fff;border-radius:999px;min-height:34px;
padding:2px 14px;cursor:pointer;font-weight:800}
.held-chip .del{background:#fee2e2;color:var(--red)}
.quick-cash{display:flex;gap:8px;margin-top:8px}
.quick-cash button{flex:1;min-height:42px;border-radius:12px;border:2px solid var(--line);background:#fff;
font-weight:800;cursor:pointer}

header .big{min-height:42px;padding:5px 16px;font-size:16px}
.kpi{line-height:1.55}.kpi-label{margin-bottom:4px}
.tile{line-height:1.9}
.bill-card label{margin-top:8px;font-size:15px}
.bill-card input,.bill-card select{min-height:42px}
.bill-lines{table-layout:fixed;font-size:15px}
.bill-lines th,.bill-lines td{padding:7px 3px;overflow:hidden}
.bill-lines .qty-btn{min-width:32px;min-height:34px}
details.rx-fields{margin-top:8px}details.rx-fields summary{cursor:pointer;font-weight:700;color:var(--mut)}

#receipt,.receipt-box{white-space:pre;overflow-x:auto;width:fit-content;max-width:100%;font-size:13px;margin:0}
.kpi{font-family:system-ui,"Noto Nastaliq Urdu",sans-serif;line-height:1.75}
.kpi-strip .kpi{font-size:30px}.kpi-strip .kpi-card{padding:10px 18px}
.bill-card{padding:16px}.net-total .amt{font-size:40px}
.pay-box .amt{font-size:23px}.quick-cash button{min-height:38px}
.tile .badges{margin-top:6px;line-height:2}
#pinWarn{padding:6px 20px!important}
nav{padding-top:10px}
.bill-card .row>*{min-width:0}.bill-card h3{line-height:2}
body.font-large{font-size:20px}body.font-large nav button,body.font-large .big{font-size:21px}
.set-tabs{display:flex;gap:8px;flex-wrap:wrap;margin:14px 0}
.set-tabs button{min-height:46px;padding:6px 20px;border-radius:999px;border:2px solid var(--line);
background:#fff;color:var(--mut);cursor:pointer;font-weight:800;font-size:17px}
.set-tabs button[aria-current="page"]{background:var(--brand);color:#fff;border-color:var(--brand)}
.check-row{display:flex;gap:10px;align-items:center;font-weight:700;margin-top:14px;cursor:pointer}
.check-row input{width:24px;min-height:24px;accent-color:var(--brand)}
.logo-preview{max-height:90px;max-width:220px;border:1px solid var(--line);border-radius:12px;padding:6px;background:#fff}
.warn-box{background:#fef3c7;border:2px solid var(--orange);border-radius:14px;padding:12px 16px;margin-top:10px;font-weight:700}
#results{flex:1;min-height:120px;overflow:auto;padding:2px}
.counter-wrap{height:calc(100vh - 318px);min-height:460px}
.counter-wrap>div:first-child{display:flex;flex-direction:column;height:100%;min-height:0}
.bill-card{height:100%;max-height:none;overflow:hidden;display:flex;flex-direction:column}
#cart{overflow:auto;flex:1 1 auto;min-height:70px}
.bill-card .net-total{position:static;flex:0 0 auto}
.bill-card>*{flex:0 0 auto}
.bill-card>#cart{flex:1 1 auto}
.bill-card .net-total .amt{font-size:34px}
.bill-card .pay-box .amt{font-size:20px}
.bill-card .big.charge{min-height:54px;font-size:20px}
.bill-card .fkeys{font-size:11px;gap:6px;margin-top:6px}
.bill-card{padding:12px 16px}
.bill-card h3{font-size:20px;line-height:1.6}
.bill-card label{margin-top:5px;font-size:14px}
.bill-card input,.bill-card select{min-height:38px}
.bill-card .quick-cash button{min-height:34px}
.bill-card .net-total{padding:7px 16px;margin:8px 0}
.bill-card .net-total .amt{font-size:30px}
.bill-card .pay-box{padding:4px 10px}
.bill-card .pay-box .lbl{font-size:12px}
.bill-card .pay-boxes{margin:6px 0}
.bill-card .big.charge{min-height:48px}
.bill-card .row .big{min-height:42px;font-size:16px;padding:5px 12px}
#saleWarn,#saleErr{margin:0}
#saleWarn:not(:empty),#saleErr:not(:empty){margin:6px 0}
.bill-lines{font-size:14px}
.bill-lines th,.bill-lines td{padding:4px 3px}
.tiles{align-content:start}
.help-box{font-size:15px;padding:18px 24px}
.help-box th,.help-box td{padding:3px 9px}
@media(max-width:900px){.counter-wrap{height:auto}.bill-card{height:auto;max-height:none}}
.net-total{position:sticky;bottom:0;z-index:2}
input.invalid{border-color:var(--red)!important;background:#fef2f2}
#helpOverlay{position:fixed;inset:0;background:rgba(10,40,30,.55);z-index:60;display:flex;align-items:center;justify-content:center;padding:16px}
.help-box{background:#fff;border-radius:20px;max-width:780px;width:100%;max-height:92vh;overflow:auto;padding:24px}
.help-box table td:first-child{white-space:nowrap;width:190px}
.help-box th,.help-box td{padding:5px 9px}
tr.khata-sel{background:var(--mint)}
#lastSale{background:var(--mint);border-radius:14px;padding:10px 14px;font-weight:800;margin-top:10px}
.counter-strip{display:flex;gap:16px;flex-wrap:wrap;font-weight:700;color:var(--mut);margin:2px 0 10px}
.label-sheet{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}
.sticker{border:1.5px dashed #9db8ad;border-radius:10px;padding:8px 10px;text-align:center;
background:#fff;page-break-inside:avoid;overflow:hidden}
.st-shop{font-size:12px;color:var(--mut);font-weight:700}
.st-brand{font-weight:800;font-size:17px;line-height:1.5}
.st-sub{font-size:12px;color:var(--mut);line-height:1.4}
.st-price{font-weight:800;color:var(--brand);font-size:18px}
.st-bar svg{max-width:100%;height:auto}
.st-code{font-family:ui-monospace,monospace;font-size:13px;letter-spacing:1px}
.hist-chip{display:inline-flex;gap:8px;align-items:center;background:#fff;border:2px solid var(--line);
border-radius:999px;padding:4px 8px 4px 14px;margin:0 6px 8px 0;font-weight:700}
.hist-chip button{border:none;background:var(--brand2);color:#fff;border-radius:999px;min-height:34px;
padding:2px 14px;cursor:pointer;font-weight:800}
.hist-chip button:disabled{background:#cbd5d1;cursor:not-allowed}
@media print{body>*{display:none}#print-area{display:block!important}
#print-area .label-sheet{gap:4mm}#print-area .sticker{border-color:#bbb}}
</style></head>
<body>
<a class="skip" href="#main">Skip / آگے جائیں</a>
<header><h1 id="brandHome" title="GoliPOS Dashboard"><svg class="goli-logo" viewBox="0 0 48 48" aria-hidden="true" focusable="false"><g transform="rotate(-35 24 24)"><rect x="5" y="15" width="38" height="18" rx="9" fill="#ffffff" stroke="#047857" stroke-width="3"/><path d="M24 15 L14 15 A9 9 0 0 0 14 33 L24 33 Z" fill="#047857"/><line x1="24" y1="15" x2="24" y2="33" stroke="#047857" stroke-width="2.5"/></g></svg><span class="wordmark" dir="ltr">Goli<span class="pos">POS</span></span></h1>
<span class="offline-badge">● Offline · ڈیٹا اسی کمپیوٹر پر</span>
<span class="demo-badge">DEMO data — asal dukaan data nahi</span>
<span class="spacer"></span><span id="who" class="mut"></span>
<button class="big" id="helpBtn" title="F1">❓ <kbd>F1</kbd> مدد</button>
<button class="big hidden" id="pinBtn">🔑 PIN</button>
<button class="big hidden" id="logoutBtn">🚪 Logout</button>
<button class="big" id="langBtn" aria-label="Language / زبان">English / اردو</button></header>
<div id="licenceWarn" class="hidden" role="alert" style="background:#fee2e2;color:#991b1b;padding:12px 20px;font-weight:700"></div>
<div id="pinWarn" class="hidden" role="alert" style="background:#fef3c7;color:#92400e;padding:12px 20px;font-weight:700"></div>

<section id="login" class="card" style="max-width:560px;margin:30px auto">
<div class="login-brand"><svg class="goli-logo" viewBox="0 0 48 48" aria-hidden="true" focusable="false"><g transform="rotate(-35 24 24)"><rect x="5" y="15" width="38" height="18" rx="9" fill="#ffffff" stroke="#047857" stroke-width="3"/><path d="M24 15 L14 15 A9 9 0 0 0 14 33 L24 33 Z" fill="#047857"/><line x1="24" y1="15" x2="24" y2="33" stroke="#047857" stroke-width="2.5"/></g></svg><span class="wordmark" dir="ltr">Goli<span class="pos">POS</span></span><div class="tag">فارمیسی / میڈیکل اسٹور سافٹ ویئر · Pharmacy Software</div></div>
<h2>لاگ ان <span class="en">Staff PIN Login</span></h2>
<label>عملہ <span class="en">Staff</span><select id="staffSel"></select></label>
<label>PIN<input id="pin" type="password" inputmode="numeric" dir="ltr" autocomplete="off"></label>
<p class="alert-amber">⚠ DEMO PIN: Malik 1234 · Counter 2222 — ye sab ko maloom hai, asal dukaan par pehli login ke baad PIN badalna lazmi hai. 5 ghalat koshish par PIN 5 minute band ho jayega.</p>
<button class="big primary" id="loginBtn" style="width:100%">داخل ہوں / Login</button>
<p id="loginErr" class="alert-red" role="alert"></p></section>

<div id="app" class="hidden">
<nav id="nav" aria-label="Main"></nav><div id="subnav" aria-label="Sub menu"></div>
<main id="main" tabindex="-1"></main>
</div>
<div id="print-area" class="hidden"></div>
<script>
const $=s=>document.querySelector(s);
let LANG=document.documentElement.lang, ME=null, cart=[], medsCache=[], SETTINGS={};
const SCREENS=[['dashboard','ڈیش بورڈ','Dashboard'],['sale','فروخت کاؤنٹر','Sale Counter'],
['bills','پرانا بل / ری پرنٹ','Purana Bill / Reprint'],['returns','فروخت واپسی','Sales Return'],
['stock','اسٹاک / دوائیاں','Stock & Medicines'],['catalogue','دوائی فہرست','Medicine Catalogue'],
['guidance','علامت سے دوائی','Medicine by Symptom'],['diseases','بیماری رہنمائی','Disease Guidance'],
['lab','لیب رپورٹ','Lab Report'],
['receive','مال وصولی','Goods Receive'],['import','اسٹاک لسٹ درآمد','Stock Import'],
['prescription','نسخہ ریکارڈ','Prescriptions'],['controlled','کنٹرولڈ رجسٹر','Controlled Register'],
['order','آرڈر تجویز','Order Proposal'],['expiryclaim','ایکسپائری کلیم','Expiry Claim'],
['labels','بارکوڈ اسٹیکر','Barcode Labels'],
['khata','کھاتہ / ادھار','Khata (Udhaar)'],['reminders','واٹس ایپ یاد دہانی','WhatsApp Reminders'],
['refill','Refill یاد دہانی','Refill Reminders'],['history','کسٹمر تاریخ','Customer History'],
['daysummary','دن کا خلاصہ','Day Summary'],['deadstock','مردہ اسٹاک','Dead Stock'],
['owner','مالک موبائل','Owner Mobile'],
['fbr','ایف بی آر','FBR Queue'],['cash','روز کا کیش','Day Cash'],
['reports','رپورٹس','Reports'],['settings','ترتیبات','Settings'],
['staff','عملہ','Staff'],['backup','بیک اپ','Backup'],
['loyalty','لائلٹی پوائنٹس','Loyalty Points'],
['suppliersched','سپلائر ادائیگی شیڈول','Supplier Payment Schedule'],
['attendance','عملہ حاضری','Staff Attendance'],
['cashcount','کیش ملان (فرق)','Cash Count (Variance)'],
['expirydiscount','ایکسپائری ڈسکاؤنٹ تجویز','Expiry Discount Suggestion'],
['charts','چارٹ — فروخت و منافع','Charts — Sales & Profit']];
const GROUPS=[['sale','فروخت','Sale',['sale','bills','returns','guidance','diseases','lab']],
['stock','اسٹاک','Stock',['stock','catalogue','order','expiryclaim','labels','expirydiscount']],
['purchase','خریداری','Purchase',['receive','import']],
['khata','کھاتہ','Khata',['khata','reminders','refill','history','loyalty','suppliersched','cash','cashcount']],
['reports','رپورٹس','Reports',['dashboard','daysummary','reports','charts','deadstock','owner','prescription','controlled']],
['settings','ترتیبات','Settings',['settings','fbr','staff','attendance','backup']]];
const screenLabel=id=>{const sc=SCREENS.find(x=>x[0]===id);return sc?T(sc[1],sc[2]):id};
const groupOf=id=>GROUPS.find(g=>g[3].includes(id))||GROUPS[0];
const T=(ur,en)=>LANG==='ur'?ur:en;
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const rs=n=>'<bdi dir="ltr">Rs '+Number(n||0).toLocaleString('en-PK',{minimumFractionDigits:2})+'</bdi>';
async function api(path,opts){const r=await fetch(path,opts);const j=await r.json().catch(()=>({}));
 if(!r.ok)throw new Error(j.error||r.status);return j}
const post=(p,b)=>api(p,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)});
const statusBadge=m=>m.catalogue_status==='Verify karna hai'
 ?' <span class="alert-amber">⚠ '+T('تصدیق باقی','Verify pending')+'</span>'
 :m.catalogue_status==='Nayi (recent launch)'?' <span class="alert-amber">✨ '+T('نئی دوائی','New')+'</span>':'';
const ITEM_CATS=[['','سب','All'],['Medicine','دوائیاں','Medicines'],['Surgical','سرجیکل','Surgical'],['Devices','آلات','Devices'],['Baby Care','بچے','Baby Care'],['Personal Care','ذاتی نگہداشت','Personal Care'],['Nutrition','غذائیت','Nutrition'],['Ortho Support','آرتھو سپورٹ','Ortho Support']];
const catLabel=c=>{const f=ITEM_CATS.find(x=>x[0]===c);return f?T(f[1],f[2]):c};
const catChips=(id,cur)=>`<div class="cat-chips" id="${id}">${ITEM_CATS.map(c=>`<button type="button" data-cat="${c[0]}" class="${c[0]===cur?'sel':''}">${T(c[1],c[2])}</button>`).join('')}</div>`;
const rxBadge=m=>m.controlled?' <bdi><span class="alert-red">Controlled</span></bdi>'
 :m.requires_prescription?' <bdi><span class="alert-red">Rx '+T('نسخہ لازم','Prescription required')+'</span></bdi>'
 :m.rx_warning?' <bdi><span class="alert-amber">⚠ Rx '+T('تصدیق باقی — فارماسسٹ سے پوچھیں','Verify pending — ask pharmacist')+'</span></bdi>':'';
const medLine=m=>`<b>${esc(m.brand)}</b>${rxBadge(m)}${statusBadge(m)} <span class="mut">${esc(m.generic)}${m.strength?' '+esc(m.strength):''} · ${esc(m.company||T('کمپنی نامعلوم','Company unknown'))}${m.pack_label?' · '+esc(m.pack_label):''}</span>`;
async function showAlternatives(id,boxId,includeVerify){
 const box=document.getElementById(boxId);box.innerHTML='<p class="mut">…</p>';
 try{const r=await api('/api/alternatives?id='+id+'&include_verify='+(includeVerify?1:0));
  box.innerHTML='<b>'+T('اسی جینرک کی دوسری برانڈز','Same-generic alternatives')+':</b> '+
   (r.alternatives.length?r.alternatives.map(a=>`<div class="row" style="align-items:center;border-bottom:1px solid var(--line);padding:6px 0">
    <div>${medLine(a)}<br>${T('اسٹاک','Stock')} <bdi>${a.stock_units}</bdi> · ${a.price_verified?rs(a.sale_price_pack)+'/'+T('پیکٹ','pack')
     :'<span class="alert-amber">MRP '+rs(a.mrp_pack)+' ⚠ '+T('قیمت تصدیق لازم','verify price')+'</span>'}</div>
    <button class="big primary" data-alt-add="${a.id}" ${((!a.price_verified&&SETTINGS.price_verify_required!==false)||a.stock_units<=0)?'disabled style="opacity:.45"':''}>+ ${T('شامل','Add')}</button></div>`).join('')
   :'<span class="mut">'+T('کوئی دوسری برانڈ نہیں ملی','No alternative brand found')+'</span>');
  box.querySelectorAll('[data-alt-add]').forEach(b=>b.onclick=()=>{
   const a=r.alternatives.find(x=>x.id==b.dataset.altAdd);
   if(typeof cart!=='undefined'){cart.push({...a,qty:1,mode:SETTINGS.default_qty_mode||'strip'});
    const q=document.querySelector('#q');if(q)q.dispatchEvent(new Event('refresh'))}});
 }catch(e){box.innerHTML='<span class="alert-red">'+esc(errMsg(e))+'</span>'}}
function errMsg(e){const m={discount_limit:'رعایت حد سے زیادہ ہے / Discount over your limit',
 expired_only:'یہ دوائی expire ہو چکی — فروخت بند / Expired — sale blocked',
 insufficient_stock:'اسٹاک کم ہے / Not enough stock',prescription_required:'نسخہ: مریض اور ڈاکٹر کا نام لازم / Patient + doctor required',
 price_not_verified:'قیمت تصدیق لازم — پہلے اصل قیمت درج کریں / Price not verified — set the real price first',
 reason_required:'وجہ لکھنا لازم / Reason required',wrong_pin:'PIN غلط / Wrong PIN',
 pharmacist_confirm_required:'فارماسسٹ تصدیق لازم — فارماسسٹ/مالک PIN دیں / Pharmacist confirmation required',
 symptom_not_found:'علامت نہیں ملی / Symptom not found',age_invalid:'عمر غلط / Invalid age',
 lab_test_not_found:'لیب ٹیسٹ نہیں ملا / Lab test not found',
 lab_value_required:'رپورٹ کی value درج کریں / Enter report value',
 lab_value_invalid:'value غلط / Invalid value',
 forbidden:'اجازت نہیں — یہ کام فارماسسٹ/مالک کا ہے / Not allowed — pharmacist/owner only',
 pin_locked:'PIN بند ہے — 5 منٹ بعد کوشش کریں / PIN locked — try after 5 minutes',
 pin_too_short:'PIN کم از کم 4 ہندسے / PIN must be at least 4 digits',
 backup_invalid:'بیک اپ فائل درست نہیں / Backup file is not valid',
 barcode_duplicate:'یہ بارکوڈ پہلے سے کسی اور دوائی پر ہے / Barcode already used by another medicine',
 price_invalid:'قیمت درست نہیں — پہلے قیمت ٹھیک کریں / Price is not valid — fix the price first',
 customer_not_found:'گاہک نہیں ملا / Customer not found',
 party_not_found:'کھاتہ دار نہیں ملا / Party not found',
 supplier_not_found:'سپلائر نہیں ملا / Supplier not found',
 expiry_invalid:'ایکسپائری تاریخ درست نہیں / Expiry date is not valid',
 amount_invalid:'رقم درست نہیں / Amount is not valid',
 amount_negative:'رقم منفی نہیں ہو سکتی / Amount cannot be negative',
 qty_invalid:'مقدار درست نہیں / Quantity is not valid',
 body_too_large:'فائل بہت بڑی ہے / File too large',
 invalid_json:'غلط ڈیٹا / Invalid data',invalid_request:'غلط درخواست / Invalid request',
 udhaar_customer_required:'ادھار کے لیے پہلے کسٹمر چنیں — یا پورا پیسہ لیں / Udhaar ke liye customer chunein, ya poora paisa lein',
 cart_empty:'ٹوکری خالی ہے / Cart is empty',
 held_not_found:'رکا ہوا بل نہیں ملا / Held bill not found',
 sale_not_found:'بل نہیں ملا / Bill not found',
 return_qty_exceeds_sale:'واپسی مقدار بکی مقدار سے زیادہ ہے / Return qty exceeds sold qty',
 return_item_not_in_sale:'یہ دوائی اس بل میں نہیں / Item not in this bill',
 server_error:'سرور خرابی — دوبارہ کوشش کریں / Server error — try again',
 udhaar_limit_exceeded:'ادھار حد ختم — پہلے پرانا ادھار لیں یا نقد لیں / Udhaar limit reached — collect old udhaar or take cash',
 price_verify_owner_only:'قیمت تصدیق بند کرنا صرف مالک کر سکتا ہے / Only owner can turn price-verify off',
 settings_phone_invalid:'فون نمبر درست نہیں (مثلاً 0300-1234567) / Invalid phone number',
 settings_whatsapp_invalid:'WhatsApp نمبر درست نہیں / Invalid WhatsApp number',
 settings_licence_category_invalid:'لائسنس قسم Form 8(A) یا 8(B) چنیں / Choose licence Form 8(A) or 8(B)',
 settings_logo_invalid:'لوگو تصویر درست نہیں (PNG/JPG/WebP) / Logo image is not valid',
 settings_logo_too_large:'لوگو بہت بڑا ہے — 200KB سے چھوٹی تصویر دیں / Logo too large — use image under 200KB',
 settings_printer_size_invalid:'پرنٹر سائز 58/80/A4 چنیں / Choose printer size 58/80/A4',
 settings_copies_invalid:'کاپیاں 1 سے 3 تک / Copies must be 1 to 3',
 settings_bill_language_invalid:'بل کی زبان اردو یا English چنیں / Choose bill language',
 settings_qty_mode_invalid:'مقدار قسم گولی/پتہ/پیکٹ چنیں / Choose qty mode unit/strip/pack',
 settings_udhaar_limit_invalid:'ادھار حد درست رقم لکھیں (0 = کوئی حد نہیں) / Invalid udhaar limit (0 = no limit)',
 settings_expiry_days_invalid:'ایکسپائری الرٹ دن 1 سے 365 تک / Expiry alert days 1 to 365',
 settings_low_stock_invalid:'کم اسٹاک حد درست عدد لکھیں / Invalid low-stock limit',
 settings_backup_time_invalid:'بیک اپ وقت HH:MM لکھیں (مثلاً 21:00) / Backup time must be HH:MM',
 settings_language_invalid:'زبان اردو یا English چنیں / Choose language',
 settings_font_size_invalid:'فونٹ سائز معمول/بڑا چنیں / Choose font size',
 settings_text_too_long:'متن بہت لمبا ہے / Text is too long',
 fbr_mode_invalid:'FBR mode درست چنیں / Invalid FBR mode',
 tax_pct_invalid:'ٹیکس شرح 0 سے 100 تک / Tax rate 0 to 100',
 licence_blocked:'لائسنس ختم ہوئے 60 دن سے زیادہ ہو گئے — نیا بل بند ہے۔ پرانا بل، کھاتا، رپورٹ اور اسٹاک کھلا ہے۔ ادائیگی کے بعد Settings > Licence میں کوڈ ڈالیں / Licence expired over 60 days ago — new bills are stopped. Old bills, khata, reports and stock stay open. Enter the code in Settings > Licence after payment',
 licence_code_invalid:'لائسنس کوڈ درست نہیں — پورا کوڈ دوبارہ کاپی کر کے ڈالیں / Licence code is not valid — copy the full code again',
 licence_code_other_shop:'یہ کوڈ کسی اور دکان کا ہے — اپنا Shop Code بھیج کر نیا کوڈ منگوائیں / This code belongs to another shop — send your Shop Code for a new code',
 settings_loyalty_invalid:'لائلٹی شرح درست لکھیں / Invalid loyalty rate',
 loyalty_disabled:'لائلٹی بند ہے (Settings) / Loyalty is off (Settings)',
 loyalty_min_redeem:'کم از کم پوائنٹس سے کم redeem نہیں ہو سکتا / Below minimum redeem points',
 loyalty_points_kam:'پوائنٹس کم ہیں / Not enough points',
 customer_not_found:'کسٹمر نہیں ملا / Customer not found',
 supplier_not_found:'سپلائر نہیں ملا / Supplier not found',
 schedule_date_invalid:'تاریخ درست لکھیں / Invalid date',
 schedule_not_found:'شیڈول نہیں ملا / Schedule not found',
 schedule_already_paid:'یہ ادائیگی پہلے ہو چکی ہے / Already paid',
 amount_zero:'رقم صفر سے زیادہ لکھیں / Amount must be above zero',
 attendance_status_invalid:'حاضری حالت درست چنیں / Invalid attendance status',
 attendance_date_invalid:'تاریخ درست لکھیں / Invalid date',
 attendance_future:'آنے والے دن کی حاضری پہلے نہیں لگ سکتی / Cannot mark future attendance',
 staff_not_found:'عملہ نہیں ملا / Staff not found',
 cash_counted_required:'گنی ہوئی کیش رقم لکھیں / Enter counted cash'};
 return m[e.message]||e.message}

let _audio=null;
function beep(kind){if(SETTINGS.sound_enabled===false)return;
 try{_audio=_audio||new (window.AudioContext||window.webkitAudioContext)();
  const t=_audio.currentTime,osc=_audio.createOscillator(),g=_audio.createGain();
  osc.connect(g);g.connect(_audio.destination);
  osc.frequency.value=kind==='error'?220:kind==='ok'?880:660;
  g.gain.setValueAtTime(.12,t);g.gain.exponentialRampToValueAtTime(.001,t+(kind==='error'?.28:.14));
  osc.start(t);osc.stop(t+(kind==='error'?.3:.16))}catch(e){}}
function speakUrdu(text){if(SETTINGS.voice_enabled===false)return;
 try{if(!('speechSynthesis' in window))return;
  const u=new SpeechSynthesisUtterance(text);u.lang='ur-PK';u.rate=.95;
  const v=speechSynthesis.getVoices().find(x=>/^ur/i.test(x.lang));
  if(v)u.voice=v;speechSynthesis.cancel();speechSynthesis.speak(u)}catch(e){}}
let _helpReturnFocus=null;
function toggleHelp(force){const old=document.querySelector('#helpOverlay');
 if(old&&!force){old.remove();if(_helpReturnFocus)_helpReturnFocus.focus();return}
 if(old)return;
 _helpReturnFocus=document.activeElement;
 const rows=[
  ['F1',T('یہ مدد اسکرین (کھولیں/بند کریں)','This help screen (open/close)')],
  ['F2',T('ادائیگی — Paid رقم پر جائیں','Payment — go to Paid amount')],
  ['F3',T('تلاش — دوائی سرچ پر جائیں','Search — go to medicine search')],
  ['F4',T('رعایت % / رعایت رقم (Rs) — دوبارہ دبائیں تو دوسرا خانہ','Discount % / Rs — press again for the other field')],
  ['F5',T('کسٹمر چنیں (ادھار کے لیے)','Choose customer (for udhaar)')],
  ['F6',T('آخری لائن کی مقدار بدلیں','Change last line quantity')],
  ['F7',T('رکا ہوا بل واپس لائیں (پہلا)','Resume first held bill')],
  ['F8',T('بل روکیں (Hold) — دوسرا کسٹمر پہلے','Hold bill — serve next customer')],
  ['F9',T('بل محفوظ + پرنٹ','Save bill + print')],
  ['F10',T('پورا بل منسوخ (تصدیق کے ساتھ)','Cancel whole bill (with confirm)')],
  ['↑ ↓ + Enter',T('تلاش میں دوائی چنیں اور شامل کریں','Pick medicine in search and add')],
  ['Enter (Qty میں)',T('مقدار پکی — اگلی دوائی کی تلاش','Qty done — next medicine search')],
  ['s / p / u (Qty میں)',T('پتہ (strip) / پیکٹ (pack) / گولی (unit)','Strip / Pack / Unit')],
  ['Delete (Qty میں)',T('یہ لائن حذف کریں','Delete this line')],
  ['Ctrl+Delete',T('آخری لائن حذف کریں','Delete last line')],
  ['Enter (Paid میں)',T('بل محفوظ + پرنٹ، نیا بل تیار','Save + print, new bill ready')],
  ['Esc',T('مدد اسکرین بند کریں','Close help screen')],
  ['Barcode scan',T('اسکین کرتے ہی دوائی شامل (Enter خود آتا ہے)','Scan adds medicine (scanner sends Enter)')]];
 const div=document.createElement('div');div.id='helpOverlay';div.setAttribute('role','dialog');
 div.innerHTML=`<div class="help-box"><h2>⌨ ${T('کی بورڈ شارٹ کٹ — مدد','Keyboard Shortcuts — Help')}</h2>
 <p class="mut">${T('پورا بل ماؤس چھوئے بغیر: دوائی لکھیں → ↑↓ → Enter → مقدار → Enter → اگلی دوائی → F2 ادائیگی → رقم → Enter پرنٹ۔',
 'Full bill without mouse: type medicine → arrows → Enter → qty → Enter → next medicine → F2 payment → amount → Enter print.')}</p>
 <table>${rows.map(r=>`<tr><td><kbd>${r[0]}</kbd></td><td>${r[1]}</td></tr>`).join('')}</table>
 <button class="big primary" id="helpClose" style="width:100%;margin-top:14px">${T('بند کریں','Close')} (Esc)</button></div>`;
 document.body.appendChild(div);
 div.querySelector('#helpClose').onclick=()=>toggleHelp();
 div.onclick=e=>{if(e.target===div)toggleHelp()};
 div.querySelector('.help-box').scrollTop=0;
 div.querySelector('#helpClose').focus({preventScroll:true})}
document.addEventListener('keydown',e=>{
 if(e.key==='F1'){e.preventDefault();toggleHelp()}
 else if(e.key==='Escape'&&document.querySelector('#helpOverlay')){e.preventDefault();toggleHelp()}
 else if(e.key==='F2'){e.preventDefault();const paid=document.querySelector('#paid');
  if(paid){paid.focus();paid.select()}else show('sale').then(()=>{const p2=document.querySelector('#paid');
   if(p2&&cart.length){p2.focus();p2.select()}})}
 else if(e.key==='F3'){e.preventDefault();const q=document.querySelector('#q');
  if(q){q.focus();q.select()}else show('sale')}});
async function loadStaff(){const list=await api('/api/staff-list');
 $('#staffSel').innerHTML=list.map(s=>`<option value="${s.id}">${esc(s.name)} (${esc(s.role)})</option>`).join('')}
$('#loginBtn').onclick=async()=>{try{ME=await post('/api/login',{staff_id:+$('#staffSel').value,pin:$('#pin').value});enter()}
 catch(e){$('#loginErr').textContent=errMsg(e)}};
$('#pin').addEventListener('keydown',e=>{if(e.key==='Enter')$('#loginBtn').click()});
$('#helpBtn').onclick=()=>toggleHelp();
$('#langBtn').onclick=()=>{localStorage.setItem('lang',LANG==='ur'?'en':'ur');
 localStorage.setItem('lang_manual','1');location.reload()};
function applySettings(){document.body.classList.toggle('font-large',SETTINGS.font_size==='large');
 if(SETTINGS.language&&SETTINGS.language!==LANG&&!localStorage.getItem('lang_manual')){
  localStorage.setItem('lang',SETTINGS.language);location.reload()}}
const PHARM_SCREENS=['receive','import','prescription','controlled','khata','reminders','fbr','cash','reports','returns','order','expiryclaim','labels','refill','history','daysummary','deadstock','owner','loyalty','suppliersched','attendance','cashcount','expirydiscount','charts'];
const OWNER_SCREENS=['staff','backup','settings'];
function screenAllowed(id){if(OWNER_SCREENS.includes(id))return ME.role==='owner';
 if(PHARM_SCREENS.includes(id))return ME.role==='owner'||ME.role==='pharmacist';return true}
function licenceBanner(lic){const w=$('#licenceWarn');if(!lic){w.classList.add('hidden');return}
 const planName={trial:T('ٹرائل','Trial'),monthly:T('ماہانہ','Monthly'),yearly:T('سالانہ','Yearly'),lifetime:'Lifetime'}[lic.plan]||lic.plan;
 let msg='';
 if(lic.clock_warning)msg='⚠ '+T('کمپیوٹر کی تاریخ پیچھے لگتی ہے — تاریخ درست کریں، لائسنس پرانی تاریخ سے گنا جا رہا ہے۔','Computer date looks set back — fix the date; licence counts from the last seen date.');
 else if(lic.phase==='blocked')msg='⛔ '+T('لائسنس ختم ہوئے 60 دن سے زیادہ ہو گئے — نیا بل بند ہے۔ پرانا بل، کھاتا، رپورٹ اور اسٹاک کھلا ہے۔ ادائیگی کے بعد Settings > Licence میں کوڈ ڈالیں۔','Licence expired over 60 days ago — new bills stopped. Old bills, khata, reports and stock stay open. Enter the code in Settings > Licence after payment.');
 else if(lic.phase==='soft-block')msg='⚠ '+T('لائسنس ختم ہو چکا ہے — update/support بند ہیں، نیا بل جلد بند ہو جائے گا۔ ادائیگی کر کے Settings > Licence میں کوڈ ڈالیں۔','Licence expired — updates/support are off and new bills will stop soon. Pay and enter the code in Settings > Licence.');
 else if(lic.phase==='grace')msg='⚠ '+T('لائسنس ختم ہو چکا ہے — 15 دن grace چل رہا ہے، سب کام جاری ہے۔ ادائیگی کر کے کوڈ ڈال دیں۔','Licence expired — 15-day grace is running, everything still works. Pay and enter the code.');
 else if(lic.reminder)msg='🔔 '+planName+' '+T('لائسنس ختم ہونے میں','licence ends in')+' <bdi>'+lic.days_remaining+'</bdi> '+T('دن باقی ہیں','days')+' ('+lic.expires_at+')';
 else if(lic.plan==='lifetime'&&!lic.support_active)msg='🔔 Lifetime '+T('لائسنس — بل ہمیشہ چلے گا، update/support ختم ہے۔','licence — bills always work, updates/support have ended.');
 if(msg){w.innerHTML=msg;w.classList.remove('hidden')}else w.classList.add('hidden')}
function enter(){SETTINGS=ME.settings||{};applySettings();
 if(ME.licence)licenceBanner(ME.licence);else api('/api/licence').then(licenceBanner).catch(()=>{});
 $('#login').classList.add('hidden');$('#app').classList.remove('hidden');
 $('#who').textContent=ME.name+' ('+ME.role+')';
 $('#logoutBtn').classList.remove('hidden');$('#pinBtn').classList.remove('hidden');
 if(ME.must_change_pin){const w=$('#pinWarn');w.classList.remove('hidden');
  w.textContent='⚠ '+T('آپ کا PIN ابھی DEMO والا ہے جو سب کو معلوم ہے — اوپر 🔑 بٹن سے ابھی بدلیں۔','Your PIN is still the public DEMO PIN — change it now with the 🔑 button above.')}
 const allowedGroups=GROUPS.map(g=>({...g,subs:g[3].filter(screenAllowed)}))
  .filter(g=>g.subs.length);
 $('#nav').innerHTML=allowedGroups.map(g=>
  `<button data-g="${g[0]}">${T(g[1],g[2])}</button>`).join('');
 document.querySelectorAll('#nav button[data-g]').forEach(b=>b.onclick=()=>{
  const g=allowedGroups.find(x=>x[0]===b.dataset.g);show(g.subs[0])});
 $('#brandHome').onclick=()=>show('dashboard');
 const start=new URLSearchParams(location.search).get('screen')
  ||(ME.role==='counter'?'sale':'dashboard');
 show(screenAllowed(start)?start:'sale')}
function renderNav(current){const g=groupOf(current);
 document.querySelectorAll('#nav button[data-g]').forEach(b=>
  b.setAttribute('aria-current',b.dataset.g===g[0]?'page':'false'));
 const subs=g[3].filter(screenAllowed);
 $('#subnav').innerHTML=subs.length>1?subs.map(id=>
  `<button data-s="${id}" aria-current="${id===current?'page':'false'}">${screenLabel(id)}</button>`).join(''):'';
 document.querySelectorAll('#subnav button[data-s]').forEach(b=>b.onclick=()=>show(b.dataset.s))}
async function show(name){renderNav(name);
 try{await VIEWS[name]()}catch(e){$('#main').innerHTML='<div class="card alert-red" role="alert">'+esc(errMsg(e))+'</div>'}}

function browserPrint(text,copies,logo){const n=Math.max(1,Math.min(3,copies||SETTINGS.print_copies||1));
 const lg=logo||SETTINGS.shop_logo||'';
 $('#print-area').innerHTML=Array.from({length:n},()=>
  '<div style="page-break-after:always;text-align:center">'
  +(lg?'<img src="'+lg+'" style="max-height:70px;max-width:200px">':'')
  +'<pre style="font-family:monospace;white-space:pre-wrap;text-align:left;display:inline-block">'
  +esc(text).replace('GoliPOS',
   '<span style="font-size:0.72em;white-space:nowrap">GoliPOS</span>')
  +'</pre></div>').join('');window.print()}
function browserPrintHtml(html){$('#print-area').innerHTML=html;window.print()}
function msgBlock(g,gi){return `<label>${T('تیار پیغام (خود بھیجیں)','Ready message (send yourself)')}
 <textarea rows="5" readonly>${esc(g.message)}</textarea></label>
 <div class="row">${g.wa_link?`<a class="big primary" target="_blank" rel="noopener"
  style="text-decoration:none;text-align:center" href="${g.wa_link}">📲 WhatsApp ${T('بھیجیں (خود)','Send (yourself)')}</a>`
  :'<span class="alert-amber">⚠ '+T('فون نمبر نہیں ہے — پیغام کاپی کریں','No phone number — copy the message')+'</span>'}
 <button class="big" data-msg-copy="${gi}">${T('پیغام کاپی','Copy message')}</button>
 <button class="big" data-msg-print="${gi}">🖨 ${T('فہرست پرنٹ','Print list')}</button></div>`}
function bindMsgButtons(groups){
 document.querySelectorAll('[data-msg-copy]').forEach(b=>b.onclick=()=>
  navigator.clipboard&&navigator.clipboard.writeText(groups[+b.dataset.msgCopy].message));
 document.querySelectorAll('[data-msg-print]').forEach(b=>b.onclick=()=>
  browserPrint(groups[+b.dataset.msgPrint].print_text))}
async function directPrint(text,mm){try{const r=await post('/api/print-receipt',
 {receipt:text,width_mm:mm,copies:SETTINGS.print_copies||1,drawer_kick:SETTINGS.cash_drawer!==false});
  const m=$('#printMsg');
  if(r.ok){if(m)m.textContent='✔ '+T('تھرمل پرنٹ ہو گیا','Thermal printed')+' ('+r.method+')'}
  else{if(m)m.textContent='⚠ '+T('تھرمل پرنٹر نہیں ملا، براؤزر پرنٹ کھل رہا ہے','Thermal printer not found, opening browser print');browserPrint(text)}}
 catch(e){const m=$('#printMsg');if(m)m.textContent='⚠ '+errMsg(e);browserPrint(text)}}
function showReceipt(sale,box){box.classList.remove('hidden');
 const change=sale.change??Math.max(sale.paid-sale.total,0);
 box.innerHTML=`<h3>${T('رسید','Receipt')} — Invoice No <bdi>${sale.sale_id}</bdi></h3>
 ${change>0?`<div class="pay-box change-ok" style="margin-bottom:12px"><div class="lbl">${T('بقایا واپس دیں','Change to return')}</div>
 <div class="amt">${rs(change)}</div></div>`:''}
 ${sale.balance>0?`<div class="pay-box balance-due" style="margin-bottom:12px"><div class="lbl">${T('ادھار باقی','Balance (Udhaar)')}</div>
 <div class="amt">${rs(sale.balance)}</div></div>`:''}
 <div class="receipt-box" id="receipt">${esc(SETTINGS.printer_size==='58'?(sale.receipt58||sale.receipt)
  :SETTINGS.printer_size==='A4'?(sale.receipt_a4||sale.receipt):(sale.receipt80||sale.receipt))}</div>
 <div class="row" style="margin-top:12px"><button class="big" id="printBtn">🖨 ${T('براؤزر پرنٹ','Browser Print')}</button>
 <button class="big" id="print80">🧾 ${T('تھرمل 80mm','Thermal 80mm')}</button>
 <button class="big" id="print58">🧾 ${T('تھرمل 58mm','Thermal 58mm')}</button>
 <button class="big" id="copyWa">WhatsApp ${T('پیغام کاپی','copy message')}</button>
 ${sale.wa_link?`<a class="big" href="${esc(sale.wa_link)}" target="_blank" rel="noopener" style="text-decoration:none;text-align:center">📲 WhatsApp ${T('بھیجیں (خود)','Send (yourself)')}</a>`:''}</div>
 ${sale.loyalty&&sale.loyalty.config&&sale.loyalty.config.enabled?'<p style="font-weight:800;color:var(--brand)">⭐ '+T('لائلٹی پوائنٹس','Loyalty points')+': <bdi>'+sale.loyalty.balance+'</bdi>'+(sale.loyalty.earned_this_bill?' ('+T('اس بل پر','this bill')+' +<bdi>'+sale.loyalty.earned_this_bill+'</bdi>)':'')+'</p>':''}
 ${sale.shop_qr_svg?'<div style="text-align:center;margin:10px 0"><div>'+sale.shop_qr_svg+'</div><div class="mut">'+T('دکان کی معلومات — QR اسکین کریں','Shop information — scan QR')+'</div></div>':''}
 <p id="fbrMsg" role="status"></p><div id="fbrQr"></div><p id="printMsg" role="status"></p>
 <label>WhatsApp ${T('تیار پیغام','ready message')}<textarea id="wa" rows="7" dir="auto">${esc(sale.whatsapp||'')}</textarea></label>`;
 $('#printBtn').onclick=()=>{const txt=sale.receipt_a4||sale.receipt80||sale.receipt;
  if(sale.shop_qr_svg){$('#print-area').innerHTML='<div style="text-align:center"><pre style="font-family:monospace;white-space:pre-wrap;text-align:left;display:inline-block">'
   +esc(txt).replace('GoliPOS','<span style="font-size:0.72em;white-space:nowrap">GoliPOS</span>')
   +'</pre><div>'+sale.shop_qr_svg+'</div></div>';window.print()}
  else browserPrint(txt)};
 $('#print80').onclick=()=>directPrint(sale.receipt80||sale.receipt,80);
 $('#print58').onclick=()=>directPrint(sale.receipt58||sale.receipt,58);
 $('#copyWa').onclick=()=>navigator.clipboard&&navigator.clipboard.writeText(sale.whatsapp||'');
 if(sale.fbr){$('#fbrMsg').innerHTML=sale.fbr.fbr_invoice_no
   ?'✔ FBR: <bdi dir="ltr">'+esc(sale.fbr.fbr_invoice_no)+'</bdi>'
   :'⚠ <b>FBR pending</b> — '+T('انوائس قطار میں ہے، نمبر بعد میں آئے گا','invoice is in queue, number will come later');
  if(sale.fbr_qr_svg)$('#fbrQr').innerHTML=sale.fbr_qr_svg}}
const VIEWS={
async dashboard(){const d=await api('/api/dashboard');const t=d.today;$('#main').innerHTML=`
 <h2 class="brand-strip"><svg class="goli-logo" viewBox="0 0 48 48" aria-hidden="true" focusable="false"><g transform="rotate(-35 24 24)"><rect x="5" y="15" width="38" height="18" rx="9" fill="#ffffff" stroke="#047857" stroke-width="3"/><path d="M24 15 L14 15 A9 9 0 0 0 14 33 L24 33 Z" fill="#047857"/><line x1="24" y1="15" x2="24" y2="33" stroke="#047857" stroke-width="2.5"/></g></svg><span class="wordmark" dir="ltr">Goli<span class="pos">POS</span></span> <span class="mut">${T('ڈیش بورڈ','Dashboard')}${d.shop&&d.shop.name?' · '+esc(d.shop.name):''}</span></h2>
 <div class="kpi-strip">
 <div class="kpi-card"><div class="kpi-label">${T('آج کی فروخت','Aaj Sale')}</div><div class="kpi">${rs(t.sales_total)}</div>
 <div class="mut">${t.sales_count} ${T('بل','bills')}</div></div>
 ${ME.role!=='counter'?`<div class="kpi-card"><div class="kpi-label">${T('آج کا منافع','Aaj Munafa')}</div><div class="kpi">${rs(d.today_profit)}</div>
 <div class="mut">${T('لاگت','Cost')} ${rs(d.today_cost)}</div></div>`:''}
 <div class="kpi-card"><div class="kpi-label">${T('ادھار باقی','Udhaar Baqi')}</div><div class="kpi">${rs(d.customer_udhaar)}</div>
 <div class="mut">${T('آج ادھار','Today udhaar')} ${rs(t.udhaar_today||0)}</div></div>
 <div class="kpi-card"><div class="kpi-label">${T('کیش دراز','Cash Drawer')}</div><div class="kpi">${rs(t.cash_received)}</div>
 <div class="mut">${T('بقایا واپس','Change given')} ${rs(t.change_given||0)} · ${T('واپسی','Returns')} ${rs(t.returns_total||0)}</div></div>
 <div class="kpi-card"><div class="kpi-label">${T('قریب ایکسپائری','Near Expiry')}</div>
 <div class="kpi ${d.near_expiry_count?'warn-num':''}"><bdi>${d.near_expiry_count}</bdi></div>
 <div class="alert-red">${T('Expire شدہ','Expired')}: ${d.expiry_counts.expired} · 30 ${T('دن','days')}: ${d.expiry_counts.d30}</div>
 <div class="alert-amber">60 ${T('دن','days')}: ${d.expiry_counts.d60} · 90 ${T('دن','days')}: ${d.expiry_counts.d90}</div>
 <div class="mut">${T('الرٹ حد','Alert limit')}: <bdi>${d.expiry_alert_days||30}</bdi> ${T('دن (ترتیبات)','days (Settings)')}</div></div>
 <div class="kpi-card"><div class="kpi-label">${T('رکے ہوئے بل','Held Bills')}</div><div class="kpi">${d.held_count||0}</div>
 <div class="mut">${d.medicines_count} ${T('دوائیاں','medicines')} · ${T('پاکستان فہرست','Catalogue')} <bdi>${d.catalogue?d.catalogue.pakistan_total:0}</bdi></div></div></div>
 ${ME.role==='owner'&&d.backup_stale?`<p class="alert-amber">⚠ ${T('بیک اپ پرانا ہے (7 دن سے زیادہ یا کبھی نہیں ہوا) — Settings سے بیک اپ لیں، ڈیٹا کی حفاظت کے لیے۔','Backup purana hai (7 din se zyada ya kabhi nahi hua) — Settings se backup lein, data ki hifazat ke liye.')}</p>`:''}
 <div class="grid">
 <div class="card"><h3>${T('کم اسٹاک','Low stock')} (${d.low_stock.length})</h3>
 ${d.low_stock.map(m=>`<div>${esc(m.brand)} — <bdi>${m.stock_units}</bdi></div>`).join('')||'<p class="mut">—</p>'}</div>
 <div class="card"><h3>${T('دوائی فہرست','Medicine Catalogue')}</h3>
 <p>${T('تصدیق شدہ','Verified')}: <bdi><b>${d.catalogue?d.catalogue.verified_total:0}</b></bdi> ·
 <span class="alert-amber">⚠ ${T('تصدیق باقی','Verify pending')}: <bdi>${d.catalogue?d.catalogue.verify_total:0}</bdi></span></p>
 <p class="mut">${esc(d.shop?d.shop.name:'')}</p></div></div>`},

async sale(){const p=await api('/api/parties');const dash=await api('/api/dashboard').catch(()=>null);
 const held=await api('/api/held').catch(()=>[]);
 const t=dash?dash.today:{sales_total:0,sales_count:0};
 $('#main').innerHTML=`
 <div class="counter-wrap">
 <div>
 <div class="counter-strip">
 <span>${T('آج فروخت','Aaj Sale')}: ${rs(t.sales_total)}</span>
 <span>${T('بل','Bills')}: <bdi>${t.sales_count}</bdi></span>
 <span>${T('ادھار','Udhaar')}: ${rs(dash?dash.customer_udhaar:0)}</span>
 <span class="${dash&&dash.near_expiry_count?'alert-amber':''}">${T('قریب ایکسپائری','Near Expiry')}: <bdi>${dash?dash.near_expiry_count:0}</bdi></span>
 <span><kbd>F1</kbd> ${T('مدد','Help')}</span></div>
 <div id="custHist"></div>
 <div id="heldRow">${held.map((h,hi)=>`<span class="held-chip">⏸ ${esc(h.label||T('رکا بل','Held bill'))}
  · ${h.items_count} ${T('آئٹم','items')} · ${rs(h.total_estimate)}
  <button data-resume="${h.id}">${T('واپس لائیں','Resume')}${hi===0?' <kbd>F7</kbd>':''}</button>
  <button class="del" data-held-del="${h.id}" aria-label="delete held">✖</button></span>`).join('')}</div>
  ${catChips('catChips','')}
  <div class="search-big"><input id="q" autocomplete="off"
   placeholder="${T('دوائی کا نام، salt یا barcode…','Dawaai ka naam, salt ya barcode…')}">
   <span class="fkey"><kbd>F3</kbd></span></div>
  <label style="margin-top:8px"><input type="checkbox" id="incVerify" style="width:auto;min-height:auto">
   ⚠ ${T('تصدیق باقی دوائیاں بھی دکھائیں','Also show verify-pending medicines')}</label>
  <div id="results" class="tiles"></div>
  <div id="altBox"></div>
 </div>
 <aside class="bill-card" aria-label="Bill">
  <h3>${T('بل','Bill')} <span class="mut" id="billCustLbl">${T('Walk-in کسٹمر','Walk-in Customer')} · Cash</span></h3>
  <div id="cart"></div>
  <label>${T('کسٹمر (ادھار کے لیے لازم)','Customer (required for udhaar)')} <kbd>F5</kbd>
  <select id="cust"><option value="">— Walk-in —</option>
  ${p.customers.map(c=>`<option value="${c.id}">${esc(c.name)}${c.balance?` (${T('بقیہ','Balance')} Rs ${Number(c.balance).toFixed(2)})`:''}</option>`).join('')}</select></label>
  <details class="rx-fields"><summary>${T('مریض / ڈاکٹر (نسخہ/کنٹرولڈ کے لیے)','Patient / Doctor (Rx/controlled)')}</summary>
  <div class="row"><div><label>${T('مریض','Patient')}<input id="patient"></label></div>
  <div><label>${T('ڈاکٹر','Doctor')}<input id="doctor"></label></div></div></details>
  <div class="row"><div><label>${T('رعایت %','Discount %')} (${T('حد','limit')} ${ME.discount_limit_pct}%) <kbd>F4</kbd>
  <input id="disc" type="number" value="0" dir="ltr"></label></div>
  <div><label>${T('رعایت Rs','Discount Rs')} <kbd>F4</kbd>
  <input id="discRs" type="number" value="0" dir="ltr"></label></div>
  <div><label>${T('ادا شدہ Rs','Paid Rs')} <kbd>F2</kbd>
  <input id="paid" type="number" dir="ltr" placeholder="0"></label></div></div>
  <div class="quick-cash">${[100,500,1000,5000].map(v=>`<button type="button" data-cash="${v}">Rs ${v}</button>`).join('')}
  <button type="button" id="fullPaid">✔ ${T('پورا','Full')}</button></div>
  <div class="net-total"><div class="lbl">NET TOTAL</div><div class="amt" id="cartTotal">Rs 0.00</div></div>
  <div class="pay-boxes">
   <div class="pay-box" id="paidBox"><div class="lbl">${T('ادا شدہ','Paid')}</div><div class="amt" id="paidAmt">Rs 0</div></div>
   <div class="pay-box" id="changeBox"><div class="lbl" id="changeLbl">${T('بقایا واپس','Change')}</div>
   <div class="amt" id="changeAmt">Rs 0</div></div></div>
  <p id="saleWarn" class="alert-red" role="alert"></p>
  <p id="saleErr" class="alert-red" role="alert"></p>
  <div id="lastSale" class="hidden" role="status"></div>
  <div class="row" style="margin-top:8px;align-items:stretch">
  <button class="big charge" id="sellBtn" style="flex:2;width:auto">${T('Charge Cash','Charge Cash')} · ${T('بل بنائیں','Make Bill')} <kbd>F9</kbd></button>
  <button class="big" id="holdBtn" style="flex:1">⏸ Hold <kbd>F8</kbd></button>
  <button class="big warn" id="cancelBtn" style="flex:1">✖ ${T('منسوخ','Cancel')} <kbd>F10</kbd></button></div>
</aside></div>
 <div class="card hidden" id="receiptCard"></div>`;
 let selIdx=0, searchTimer=null, lastQuery=null, discMode='pct', catFilter='';
 const units=c=>c.qty*(c.mode==='pack'?c.pack_units:c.mode==='strip'?c.strip_units:1);
 const rate=c=>c.pack_units?c.sale_price_pack/c.pack_units:0;
 const totals=()=>{const sub=cart.reduce((a,c)=>a+units(c)*rate(c),0);
  let discPct=0,discAmt=0;
  if(discMode==='rs'){discAmt=Math.min(Math.max(+($('#discRs')?$('#discRs').value:0)||0,0),sub);
   discPct=sub?discAmt/sub*100:0}
  else{discPct=Math.max(+($('#disc')?$('#disc').value:0)||0,0);
   discAmt=sub*discPct/100}
  return{sub,discPct,discAmt,total:Math.max(sub-discAmt,0)}};
 const persist=()=>{try{localStorage.setItem('pos_cart_v1',JSON.stringify(
  {cart,disc:$('#disc').value,discRs:$('#discRs').value,discMode,
   paid:$('#paid').value,cust:$('#cust').value}))}catch(e){}};
 const clearPersist=()=>{try{localStorage.removeItem('pos_cart_v1')}catch(e){}};
 const updateTotals=()=>{const{sub,discPct,discAmt,total}=totals();
  $('#cartTotal').innerHTML=rs(total);
  if(document.activeElement!==$('#discRs'))$('#discRs').value=discAmt?discAmt.toFixed(2):0;
  if(document.activeElement!==$('#disc'))$('#disc').value=discPct?Math.round(discPct*100)/100:0;
  const paidRaw=$('#paid').value.trim();
  const paid=paidRaw===''?total:(+paidRaw||0);
  $('#paidAmt').innerHTML=rs(paid);
  const diff=Math.round((paid-total)*100)/100;
  const box=$('#changeBox');
  if(diff>=0){$('#changeLbl').textContent=T('بقایا واپس','Change');$('#changeAmt').innerHTML=rs(diff);
   box.className='pay-box change-ok'}
  else{$('#changeLbl').textContent=T('ادھار باقی (Balance)','Balance (Udhaar)');
   $('#changeAmt').innerHTML=rs(-diff);box.className='pay-box balance-due'}
  const custSel=$('#cust');
  $('#billCustLbl').textContent=(custSel.value?custSel.options[custSel.selectedIndex].text
   :T('Walk-in کسٹمر','Walk-in Customer'))+' · Cash';
  const overLimit=discPct>ME.discount_limit_pct+1e-9;
  $('#disc').classList.toggle('invalid',overLimit);
  $('#discRs').classList.toggle('invalid',overLimit);
  let warn='';
  if(overLimit)warn='⛔ '+T('رعایت حد سے زیادہ ہے','Discount over your limit')
   +' — '+T('حد','limit')+' '+ME.discount_limit_pct+'% = Rs '
   +(sub*ME.discount_limit_pct/100).toFixed(2);
  else if(cart.length&&paidRaw!==''&&paid<total-0.005&&!custSel.value)
   warn='⛔ '+T('ادھار کے لیے پہلے کسٹمر چنیں (F5) — یا پورا پیسہ لیں',
    'Udhaar ke liye pehle customer chunein (F5), ya poora paisa lein');
  $('#saleWarn').textContent=warn;
  persist();
  return{sub,discPct,discAmt,total,overLimit}};
 const draw=()=>{const{sub}=totals();
  $('#cart').innerHTML=cart.length?`<table class="bill-lines"><colgroup><col style="width:36%"><col style="width:32%"><col style="width:14%"><col style="width:18%"></colgroup><tr><th>Item</th><th>Qty</th><th>Rate</th><th>Amount</th></tr>
  ${cart.map((c,i)=>`<tr><td><b>${esc(c.brand)}</b>${rxBadge(c)}<br>
   <span class="mut" data-units="${i}">${units(c)} ${esc(c.unit_name==='tablet'?T('گولیاں','goliyan'):c.unit_name)}</span>
   <select data-mode="${i}" aria-label="mode" style="min-height:34px;width:auto;max-width:118px;padding:2px 6px">
   <option value="unit" ${c.mode==='unit'?'selected':''}>${T('گولی','Unit')}</option>
   <option value="strip" ${c.mode==='strip'?'selected':''}>${T('پتہ','Strip')} (${c.strip_units})</option>
   <option value="pack" ${c.mode==='pack'?'selected':''}>${T('پیکٹ','Pack')} (${c.pack_units})</option></select></td>
  <td style="white-space:nowrap"><button class="qty-btn" data-qty="${i}:-1" aria-label="minus">−</button>
  <input type="number" class="qty-in" data-qtyin="${i}" value="${c.qty}" min="1" dir="ltr" style="width:50px;display:inline-block;min-height:36px;padding:4px" aria-label="qty">
  <button class="qty-btn" data-qty="${i}:1" aria-label="plus">+</button></td>
  <td><bdi dir="ltr">${rate(c).toFixed(2)}</bdi></td>
  <td><b><bdi dir="ltr" data-amt="${i}">${(units(c)*rate(c)).toFixed(2)}</bdi></b><br><button class="qty-btn" data-del="${i}" aria-label="remove">✖</button></td></tr>`).join('')}
  <tr><td colspan="3">${T('ذیلی کل','Sub Total')}</td><td><b><bdi dir="ltr" id="subTotal">${sub.toFixed(2)}</bdi></b></td></tr></table>`
  :'<p class="mut">'+T('ٹوکری خالی — اوپر تلاش کر کے دوائی شامل کریں','Cart empty — search above to add')+'</p>';
  const refreshLine=i=>{const c=cart[i];if(!c)return;
   const u=document.querySelector('[data-units="'+i+'"]');
   if(u)u.textContent=units(c)+' '+(c.unit_name==='tablet'?T('گولیاں','goliyan'):c.unit_name);
   const a=document.querySelector('[data-amt="'+i+'"]');
   if(a)a.textContent=(units(c)*rate(c)).toFixed(2);
   const st=$('#subTotal');if(st)st.textContent=totals().sub.toFixed(2);
   updateTotals()};
  document.querySelectorAll('[data-qty]').forEach(b=>b.onclick=()=>{
   const[i,d]=b.dataset.qty.split(':');cart[+i].qty=Math.max(1,cart[+i].qty+ +d);
   const inp=document.querySelector('[data-qtyin="'+i+'"]');if(inp)inp.value=cart[+i].qty;
   refreshLine(+i);$('#q').focus()});
  document.querySelectorAll('[data-del]').forEach(b=>b.onclick=()=>{
   cart.splice(+b.dataset.del,1);draw();beep('error');$('#q').focus()});
  document.querySelectorAll('[data-mode]').forEach(sel=>sel.onchange=()=>{
   cart[+sel.dataset.mode].mode=sel.value;refreshLine(+sel.dataset.mode);$('#q').focus()});
  document.querySelectorAll('[data-qtyin]').forEach(inp=>{
   const i=+inp.dataset.qtyin;
   inp.addEventListener('input',()=>{cart[i].qty=Math.max(1,+inp.value||1);refreshLine(i)});
   inp.addEventListener('keydown',e=>{
    if(e.key==='Enter'){e.preventDefault();cart[i].qty=Math.max(1,+inp.value||1);
     refreshLine(i);$('#q').focus();$('#q').select()}
    else if(e.key==='Delete'){e.preventDefault();cart.splice(i,1);draw();
     beep('error');$('#q').focus()}
    else if(['s','p','u','t'].includes(e.key.toLowerCase())&&!e.ctrlKey&&!e.metaKey){
     e.preventDefault();cart[i].mode=e.key.toLowerCase()==='s'?'strip'
      :e.key.toLowerCase()==='p'?'pack':'unit';
     draw();const n=document.querySelector('[data-qtyin="'+i+'"]');
     if(n){n.focus();n.select()}beep()}
    else if(e.key==='+'||e.key==='='){e.preventDefault();cart[i].qty+=1;inp.value=cart[i].qty;refreshLine(i)}
    else if(e.key==='-'){e.preventDefault();cart[i].qty=Math.max(1,cart[i].qty-1);inp.value=cart[i].qty;refreshLine(i)}})});
  updateTotals()};
 $('#q').addEventListener('refresh',draw);
 $('#disc').addEventListener('input',()=>{discMode='pct';updateTotals()});
 $('#discRs').addEventListener('input',()=>{discMode='rs';updateTotals()});
 $('#paid').addEventListener('input',updateTotals);
 $('#disc').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();$('#paid').focus();$('#paid').select()}});
 $('#discRs').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();$('#paid').focus();$('#paid').select()}});
 $('#cust').addEventListener('change',()=>{updateTotals();loadCustHist();
  if($('#cust').value){$('#paid').focus();$('#paid').select()}else $('#q').focus()});
 document.querySelectorAll('[data-cash]').forEach(b=>b.onclick=()=>{$('#paid').value=b.dataset.cash;updateTotals();$('#paid').focus();$('#paid').select()});
 $('#fullPaid').onclick=()=>{$('#paid').value=totals().total.toFixed(2);updateTotals();$('#paid').focus();$('#paid').select()};
 const qtyMode=()=>SETTINGS.default_qty_mode||'strip';
 const addMed=m=>{if(!m||(!m.price_verified&&SETTINGS.price_verify_required!==false)||m.stock_units<=0){beep('error');return}
  const mode=qtyMode();
  let idx=cart.findIndex(c=>c.id===m.id&&c.mode===mode);
  if(idx>=0)cart[idx].qty+=1;else{cart.push({...m,qty:1,mode});idx=cart.length-1}
  draw();$('#q').value='';lastQuery=null;search();beep('ok');
  speakUrdu(m.brand+' شامل ہو گئی');
  const inp=document.querySelector('[data-qtyin="'+idx+'"]');
  if(inp){inp.focus();inp.select()}else $('#q').focus()};
 async function loadCustHist(){const box=document.querySelector('#custHist');
  if(!box)return;const cid=$('#cust').value;
  if(!cid){box.innerHTML='';return}
  try{const h=await api('/api/customer-history?id='+cid);
   if(!h.items.length){box.innerHTML='';return}
   box.innerHTML='<div style="font-weight:800;margin-bottom:6px">↩ '
    +T('اس کسٹمر کی پرانی دوائیاں — ایک کلک بل میں','Customer previous medicines — one click to bill')+'</div>'
    +h.items.slice(0,8).map((r,i)=>`<span class="hist-chip">${esc(r.brand)}${rxBadge(r)}
     <span class="mut"><bdi>${r.last_qty_units}</bdi> · <bdi dir="ltr">${r.last_date}</bdi></span>
     <button data-hist="${i}" ${r.can_add?'':'disabled'}
      title="${r.can_add?T('بل میں شامل','Add to bill')
       :(r.block_reason==='price_not_verified'?T('قیمت تصدیق لازم','Price verify required')
         :T('اسٹاک ختم','Out of stock'))}">+ ${T('شامل','Add')}</button></span>`).join('');
   box.querySelectorAll('[data-hist]').forEach(b=>b.onclick=()=>{
    const r=h.items[+b.dataset.hist];
    if(!r.can_add){beep('error');return}
    const idx=cart.findIndex(c=>c.id===r.id&&c.mode==='unit');
    if(idx>=0)cart[idx].qty+=Math.max(1,r.last_qty_units||1);
    else cart.push({...r,qty:Math.max(1,r.last_qty_units||1),mode:'unit'});
    if(r.rx_note==='prescription_required'){
     const d=document.querySelector('details.rx-fields');if(d)d.open=true}
    draw();beep('ok');$('#q').focus()});
  }catch(e){box.innerHTML=''}}
 const search=async()=>{const inc=$('#incVerify').checked;
  lastQuery=$('#q').value;
  const list=await api('/api/search?q='+encodeURIComponent($('#q').value)+'&include_verify='+(inc?1:0)+'&category='+encodeURIComponent(catFilter));
  const shown=$('#q').value.trim()?list:list.filter(m=>m.stock_units>0);
  medsCache=shown;
  const firstEnabled=shown.slice(0,12).findIndex(m=>
   !((!m.price_verified&&SETTINGS.price_verify_required!==false)||m.stock_units<=0));
  selIdx=firstEnabled>=0?firstEnabled:0;
  $('#results').innerHTML=shown.slice(0,12).map((m,i)=>{
   const per=m.pack_units?m.sale_price_pack/m.pack_units:0;
   const expSoon=m.nearest_expiry&&m.nearest_expiry<new Date(Date.now()+90*864e5).toISOString().slice(0,10);
   return `<button type="button" class="tile ${i===selIdx?'sel':''}" data-add="${m.id}" data-idx="${i}"
    ${((!m.price_verified&&SETTINGS.price_verify_required!==false)||m.stock_units<=0)?'disabled':''}>
   <span class="price">${(m.price_verified||SETTINGS.price_verify_required===false)?rs(per):'⚠'}</span>
   <span class="brand">${esc(m.brand)}</span>${rxBadge(m)}<br>
   <span class="mut">${esc(m.generic)}${m.strength?' '+esc(m.strength):''}${m.company?' · '+esc(m.company):''}${m.pack_label?' · '+esc(m.pack_label):''}</span><br>
   <div class="badges"><span class="badge ${m.stock_units<=(m.effective_low_stock_units??m.low_stock_units)?'low':''}">${T('اسٹاک','Stock')} <bdi>${m.stock_units}</bdi></span>
   ${m.nearest_expiry?`<span class="badge ${expSoon?'exp':''}">Expiry <bdi dir="ltr">${m.nearest_expiry.slice(0,7)}</bdi></span>`:''}
   ${m.sold_units?`<span class="badge">★ <bdi>${m.sold_units}</bdi></span>`:''}
   ${m.item_category&&m.item_category!=='Medicine'?`<span class="badge">${catLabel(m.item_category)}</span>`:''}${m.warranty_note?`<span class="badge">🛡 ${esc(m.warranty_note)}</span>`:''}
   ${m.price_verified?`<span class="mut">Pack ${rs(m.sale_price_pack)}</span>`
     :'<span class="alert-amber">⚠ '+T('قیمت تصدیق لازم','Price verify required')+'</span>'}</div>
   </button>`}).join('')||'<p>'+T('نہیں ملی','Not found')+'</p>';
  document.querySelectorAll('[data-add]').forEach(b=>b.onclick=()=>
   addMed(medsCache.find(x=>x.id==b.dataset.add)))};
 $('#q').addEventListener('input',()=>{clearTimeout(searchTimer);searchTimer=setTimeout(search,80)});
 $('#incVerify').onchange=search;
 document.querySelectorAll('#catChips [data-cat]').forEach(b=>b.onclick=()=>{
  catFilter=b.dataset.cat;
  document.querySelectorAll('#catChips [data-cat]').forEach(x=>x.classList.toggle('sel',x===b));
  search();$('#q').focus()});
 $('#q').addEventListener('keydown',async e=>{
  const tiles=[...document.querySelectorAll('#results .tile:not(:disabled)')];
  if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();
   const cur=tiles.findIndex(x=>+x.dataset.idx===selIdx);
   const nxt=Math.max(0,Math.min(tiles.length-1,(cur<0?0:cur)+(e.key==='ArrowDown'?1:-1)));
   if(tiles[nxt]){selIdx=+tiles[nxt].dataset.idx;
    document.querySelectorAll('#results .tile').forEach(x=>x.classList.remove('sel'));
    tiles[nxt].classList.add('sel');tiles[nxt].scrollIntoView({block:'nearest'})}}
  else if(e.key==='Enter'){e.preventDefault();
   const code=$('#q').value.trim();
   if(code&&lastQuery!==$('#q').value){clearTimeout(searchTimer);await search()}
   const exact=medsCache.find(m=>(m.barcode||'')===code&&code);
   if(exact){addMed(exact);return}
   if(code.length>=4){try{const bc=await api('/api/barcode?code='+encodeURIComponent(code));
     if(bc&&bc.id){addMed(bc);return}}catch(err){}}
   const sel=document.querySelector('#results .tile.sel:not(:disabled)');
   if(sel)addMed(medsCache.find(x=>x.id==sel.dataset.add));
   else beep('error')}});
 const holdCurrent=async()=>{if(!cart.length)return false;
  const custSel=$('#cust');
  await post('/api/hold',{label:custSel.value?custSel.options[custSel.selectedIndex].text:'',
   payload:{cart,disc:$('#disc').value,discRs:$('#discRs').value,discMode,paid:$('#paid').value,cust:custSel.value,
    customer_name:custSel.value?custSel.options[custSel.selectedIndex].text:'',
    patient:$('#patient').value,doctor:$('#doctor').value,
    total_estimate:Math.round(totals().total*100)/100}});
  cart=[];clearPersist();return true};
 $('#holdBtn').onclick=async()=>{try{if(await holdCurrent()){beep();show('sale')}
   else{$('#saleErr').textContent=T('ٹوکری خالی ہے','Cart is empty');beep('error');$('#q').focus()}}
  catch(e){$('#saleErr').textContent=errMsg(e);beep('error')}};
 const resumeHeld=async id=>{try{
   if(cart.length)await holdCurrent();
   const r=await post('/api/held-resume',{held_id:+id});
   const pl=r.payload||{};cart=pl.cart||[];
   await show('sale');
   discMode=pl.discMode||'pct';
   $('#disc').value=pl.disc||0;$('#discRs').value=pl.discRs||0;
   $('#paid').value=pl.paid||'';$('#cust').value=pl.cust||'';
   $('#patient').value=pl.patient||'';$('#doctor').value=pl.doctor||'';
   $('#q').dispatchEvent(new Event('refresh'));beep('ok');$('#q').focus();
  }catch(e){alert(errMsg(e));beep('error')}};
 document.querySelectorAll('[data-resume]').forEach(b=>b.onclick=()=>resumeHeld(b.dataset.resume));
 document.querySelectorAll('[data-held-del]').forEach(b=>b.onclick=async()=>{
  if(!confirm(T('رکا ہوا بل حذف کریں؟','Delete this held bill?')))return;
  try{await post('/api/held-delete',{held_id:+b.dataset.heldDel});show('sale')}
  catch(e){alert(errMsg(e))}});
 $('#cancelBtn').onclick=()=>{if(!cart.length){$('#q').focus();return}
  if(!confirm(T('پورا بل منسوخ کریں؟ ٹوکری خالی ہو جائے گی۔','Cancel whole bill? Cart will be emptied.')))return;
  cart=[];$('#disc').value=0;$('#discRs').value=0;discMode='pct';$('#paid').value='';
  $('#cust').value='';$('#patient').value='';$('#doctor').value='';
  clearPersist();draw();$('#saleErr').textContent='';beep('error');$('#q').focus()};
 const charge=async(printAfter)=>{try{
   if(!cart.length)throw new Error('cart_empty');
   const{total,discPct,overLimit}=updateTotals();
   if(overLimit){$('#disc').focus();$('#disc').select();throw new Error('discount_limit')}
   const paidRaw=$('#paid').value.trim();
   const paid=paidRaw===''?Math.round(total*100)/100:(+paidRaw||0);
   if(paid<total-0.005&&!$('#cust').value){$('#cust').focus();throw new Error('udhaar_customer_required')}
   const sale=await post('/api/sale',{items:cart.map(c=>({medicine_id:c.id,qty:c.qty,mode:c.mode})),
    discount_pct:discPct,paid,customer_id:$('#cust').value||null,
    patient_name:$('#patient').value,doctor_name:$('#doctor').value});
   cart=[];$('#paid').value='';$('#disc').value=0;$('#discRs').value=0;discMode='pct';
   $('#cust').value='';clearPersist();draw();
   showReceipt(sale,$('#receiptCard'));
   const ls=$('#lastSale');ls.classList.remove('hidden');
   ls.innerHTML='✔ '+T('بل','Bill')+' #<bdi>'+sale.sale_id+'</bdi> · Net '+rs(sale.total)
    +(sale.change>0?' · '+T('بقایا واپس دیں','Change')+': <b>'+rs(sale.change)+'</b>':'')
    +(sale.balance>0?' · '+T('ادھار باقی','Balance (Udhaar)')+': <b>'+rs(sale.balance)+'</b>':'');
   if(sale.rx_warnings&&sale.rx_warnings.length)
    $('#saleErr').innerHTML='<span class="alert-amber">⚠ '+T('Rx تصدیق باقی دوائی بکی — فارماسسٹ کو بتائیں','Rx verify-pending sold — inform pharmacist')
     +': '+sale.rx_warnings.map(w=>esc(w.brand)).join('، ')+'</span>';
   else $('#saleErr').textContent='';
   beep('ok');$('#q').focus();
   speakUrdu('بل بن گیا۔ کل '+Math.round(sale.total)+' روپے'
    +(sale.change>0?'۔ بقایا '+Math.round(sale.change)+' روپے واپس دیں':'')
    +(sale.balance>0?'۔ ادھار باقی '+Math.round(sale.balance)+' روپے':''));
   if(printAfter||SETTINGS.auto_print){
    if(SETTINGS.printer_size==='58')directPrint(sale.receipt58||sale.receipt,58);
    else if(SETTINGS.printer_size==='A4')browserPrint(sale.receipt_a4||sale.receipt);
    else directPrint(sale.receipt80||sale.receipt,80)}
  }catch(e){$('#saleErr').textContent=errMsg(e);beep('error')}};
 $('#sellBtn').onclick=()=>charge(true);
 $('#paid').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();charge(true)}});
 document.onkeydown=e=>{if(!document.querySelector('#q'))return;
  // F-key map dono versions mein ek jaisa: F4 discount %/Rs toggle,
  // F5 customer, F6 aakhri line qty, F7 held, F8 hold, F9 save+print, F10 cancel.
  if(e.key==='F4'){e.preventDefault();const t=document.activeElement===$('#disc')?$('#discRs'):$('#disc');t.focus();t.select()}
  else if(e.key==='F5'){e.preventDefault();$('#cust').focus()}
  else if(e.key==='F6'){e.preventDefault();const q=document.querySelectorAll('[data-qtyin]');
   const last=q[q.length-1];if(last){last.focus();last.select()}else beep('error')}
  else if(e.key==='F7'){e.preventDefault();const b=document.querySelector('[data-resume]');
   if(b)resumeHeld(b.dataset.resume);else beep('error')}
  else if(e.key==='F8'){e.preventDefault();$('#holdBtn').click()}
  else if(e.key==='F9'){e.preventDefault();charge(true)}
  else if(e.key==='F10'){e.preventDefault();$('#cancelBtn').click()}
  else if(e.key==='Delete'&&e.ctrlKey){e.preventDefault();
   if(cart.length){cart.pop();draw();beep('error');$('#q').focus()}}};
 // Refresh par bill mehfooz: pichli adhuri tokri wapas (hold alag DB mein hai)
 if(!cart.length){try{const saved=JSON.parse(localStorage.getItem('pos_cart_v1')||'null');
   if(saved&&saved.cart&&saved.cart.length){cart=saved.cart;discMode=saved.discMode||'pct';
    $('#disc').value=saved.disc||0;$('#discRs').value=saved.discRs||0;
    $('#paid').value=saved.paid||'';$('#cust').value=saved.cust||''}}catch(e){}}
 const fitCounter=()=>{const w=document.querySelector('.counter-wrap');
  if(w&&innerWidth>900)w.style.height=Math.max(460,innerHeight-w.getBoundingClientRect().top-14)+'px'};
 fitCounter();window.addEventListener('resize',fitCounter);
 draw();search();loadCustHist();$('#q').focus()},

async bills(){$('#main').innerHTML=`
 <div class="card"><h2>${T('پرانا بل — تلاش / دوبارہ پرنٹ','Purana Bill — Search / Reprint')}</h2>
 <div class="search-big"><input id="bq" placeholder="${T('بل نمبر، کسٹمر نام یا تاریخ (2026-12-15)','Bill number, customer name or date')}">
 <span class="fkey"><kbd>Enter</kbd></span></div>
 <div id="blist"></div></div>
 <div class="card hidden" id="receiptCard"></div>`;
 const load=async()=>{const rows=await api('/api/sales?q='+encodeURIComponent($('#bq').value.trim()));
  $('#blist').innerHTML=rows.length?`<table><tr><th>${T('بل نمبر','Invoice No')}</th><th>${T('تاریخ','Date')}</th>
  <th>${T('کسٹمر','Customer')}</th><th>${T('کیشیئر','Cashier')}</th><th>Net Total</th><th>Paid</th><th>Balance</th><th></th></tr>
  ${rows.map(r=>`<tr><td><bdi>${r.sale_id}</bdi></td><td><bdi dir="ltr">${r.created_at.slice(0,16)}</bdi></td>
  <td>${esc(r.customer_name||'Walk-in')}</td><td>${esc(r.staff_name||'')}</td>
  <td>${rs(r.total)}</td><td>${rs(r.paid)}</td><td>${rs(Math.max(r.total-r.paid,0))}</td>
  <td><button class="big primary" data-reprint="${r.sale_id}">🖨 ${T('دوبارہ پرنٹ','Reprint')}</button></td></tr>`).join('')}</table>`
  :'<p class="mut">'+T('کوئی بل نہیں ملا','No bill found')+'</p>';
  document.querySelectorAll('[data-reprint]').forEach(b=>b.onclick=async()=>{
   const sale=await api('/api/sale-detail?id='+b.dataset.reprint);
   showReceipt(sale,$('#receiptCard'));
   $('#receiptCard').scrollIntoView({behavior:'smooth'})})};
 let bTimer=null;
 $('#bq').addEventListener('input',()=>{clearTimeout(bTimer);bTimer=setTimeout(load,120)});
 $('#bq').addEventListener('keydown',async e=>{if(e.key==='Enter'){e.preventDefault();
  await load();const b=document.querySelector('[data-reprint]');
  if(b)b.click();else beep('error');$('#bq').focus();$('#bq').select()}});
 load();$('#bq').focus();
 const wantBill=new URLSearchParams(location.search).get('bill');
 if(wantBill){try{const sale=await api('/api/sale-detail?id='+wantBill);
  showReceipt(sale,$('#receiptCard'))}catch(e){}}},

async returns(){$('#main').innerHTML=`
 <div class="card"><h2>${T('فروخت واپسی (Sales Return)','Sales Return')}</h2>
 <div class="row"><div><label>${T('اصل بل نمبر','Original Invoice No')}
 <input id="rq" type="number" dir="ltr"></label></div>
 <div><button class="big primary" id="rload" style="width:100%">${T('بل لائیں','Load Bill')}</button></div></div>
 <div id="rbody"></div><p id="rerr" class="alert-red" role="alert"></p></div>
 <div class="card hidden" id="receiptCard"></div>`;
 $('#rq').focus();
 $('#rq').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();$('#rload').click()}});
 $('#rload').onclick=async()=>{try{const sale=await api('/api/sale-detail?id='+$('#rq').value);
  $('#rbody').innerHTML=`<p><b>${T('بل','Bill')} #<bdi>${sale.sale_id}</bdi></b> · <bdi dir="ltr">${sale.created_at.slice(0,16)}</bdi>
   · ${esc(sale.customer_name||'Walk-in')} · Net Total ${rs(sale.total)} · Paid ${rs(sale.paid)} · Balance ${rs(sale.balance)}</p>
  <table><tr><th>Item</th><th>${T('بکی مقدار (گولیاں)','Sold (goliyan)')}</th><th>${T('پہلے واپس','Returned')}</th>
  <th>Rate</th><th>${T('واپسی مقدار','Return Qty')}</th></tr>
  ${sale.items.map(it=>`<tr><td><b>${esc(it.brand)}</b></td><td><bdi>${it.qty_units}</bdi></td>
  <td><bdi>${it.returned_units}</bdi></td><td>${rs(it.unit_price)}</td>
  <td><input type="number" min="0" max="${it.returnable_units}" value="0" dir="ltr" style="width:110px"
   data-ret="${it.medicine_id}" ${it.returnable_units<=0?'disabled':''}></td></tr>`).join('')}</table>
  <label>${T('وجہ','Reason')}<input id="rreason" placeholder="${T('مثلاً: غلط دوائی / ضرورت ختم','e.g. wrong medicine')}"></label>
  <p id="restimate" role="status"></p>
  <button class="big charge" id="rsubmit" style="margin-top:14px">${T('واپسی مکمل کریں','Complete Return')} ⏎</button>`;
  const factor=sale.subtotal?sale.total/sale.subtotal:1;
  const priceOf={};sale.items.forEach(it=>priceOf[it.medicine_id]=it.unit_price);
  const estimate=()=>{let amt=0;document.querySelectorAll('[data-ret]').forEach(i=>
    amt+=(+i.value||0)*(priceOf[i.dataset.ret]||0)*factor);
   $('#restimate').innerHTML=amt>0?T('واپسی رقم (اندازہ)','Refund (estimate)')+': <b>'+rs(Math.round(amt*100)/100)+'</b>':''};
  const retInputs=[...document.querySelectorAll('[data-ret]:not(:disabled)')];
  retInputs.forEach((inp,idx)=>{inp.addEventListener('input',estimate);
   inp.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();
    const nxt=retInputs[idx+1];if(nxt){nxt.focus();nxt.select()}else $('#rreason').focus()}})});
  $('#rreason').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();$('#rsubmit').click()}});
  if(retInputs.length){retInputs[0].focus();retInputs[0].select()}
  $('#rsubmit').onclick=async()=>{try{
   const items=[...document.querySelectorAll('[data-ret]')]
    .map(i=>({medicine_id:+i.dataset.ret,qty_units:+i.value||0})).filter(i=>i.qty_units>0);
   const ret=await post('/api/return',{sale_id:sale.sale_id,items,reason:$('#rreason').value});
   const box=$('#receiptCard');box.classList.remove('hidden');
   box.innerHTML=`<h3>✔ ${T('واپسی ہو گئی','Return done')} — Refund ${rs(ret.refund_total)}
    (${T('کیش','Cash')} ${rs(ret.cash_refund)}${ret.khata_credit?' · '+T('کھاتہ کم','Khata credit')+' '+rs(ret.khata_credit):''})</h3>
    <div class="receipt-box">${esc(ret.receipt)}</div>
    <div class="row"><button class="big" id="rprint">🖨 ${T('براؤزر پرنٹ','Browser Print')}</button>
    <button class="big" id="rprint80">🧾 80mm</button><button class="big" id="rprint58">🧾 58mm</button></div>
    <p id="printMsg" role="status"></p>`;
   $('#rprint').onclick=()=>browserPrint(ret.receipt);
   $('#rprint80').onclick=()=>directPrint(ret.receipt,80);
   $('#rprint58').onclick=()=>directPrint(ret.receipt58,58);
   beep('ok');$('#rq').focus();$('#rq').select();
  }catch(e){$('#rerr').textContent=errMsg(e);beep('error')}};
 }catch(e){$('#rerr').textContent=errMsg(e)}}},

async settings(){const d=await api('/api/pos-settings');const s=d.settings,f=s.fbr;
 let logoData=s.shop_logo||'';
 const chk=(id,on)=>`<input type="checkbox" id="${id}" ${on?'checked':''}>`;
 const sel=(id,val,opts)=>`<select id="${id}">${opts.map(o=>
  `<option value="${o[0]}" ${String(val)===String(o[0])?'selected':''}>${o[1]}</option>`).join('')}</select>`;
 $('#main').innerHTML=`
 <div class="card"><h2><svg class="goli-logo" viewBox="0 0 48 48" aria-hidden="true" focusable="false"><g transform="rotate(-35 24 24)"><rect x="5" y="15" width="38" height="18" rx="9" fill="#ffffff" stroke="#047857" stroke-width="3"/><path d="M24 15 L14 15 A9 9 0 0 0 14 33 L24 33 Z" fill="#047857"/><line x1="24" y1="15" x2="24" y2="33" stroke="#047857" stroke-width="2.5"/></g></svg> <span class="wordmark" dir="ltr">Goli<span class="pos">POS</span></span> — ⚙ ${T('ترتیبات','Settings')} <span class="mut">(${T('صرف مالک','Owner only')})</span></h2>
 <p class="mut">${T('خالی خانہ خالی ہی رہے گا — سسٹم کوئی نام، نمبر یا شرح خود نہیں بناتا۔ تبدیلی محفوظ کرنے پر اگلے بل/فروخت سے لاگو ہوگی۔',
  'Empty fields stay empty — the system never invents a name, number or rate. Changes apply from the next bill/sale after saving.')}</p>
 <div class="set-tabs" role="tablist">
 ${[['shop','🏪 '+T('دکان','Shop')],['print','🧾 '+T('بل / پرنٹ','Bill / Print')],
    ['counter','🛒 '+T('کاؤنٹر','Counter')],['fbr','🧮 Tax / FBR'],
    ['staff','👥 '+T('عملہ','Staff')],['backup','💾 '+T('بیک اپ','Backup')],
    ['licence','🔑 '+T('لائسنس','Licence')],
    ['lang','🌐 '+T('زبان / تھیم','Language / Theme')]].map((t,i)=>
  `<button data-tab="${t[0]}" aria-current="${i===0?'page':'false'}">${t[1]}</button>`).join('')}
 </div>

 <section data-panel="shop">
 <div class="row"><div><label>${T('دکان کا نام (English — تھرمل بل پر)','Shop name (English — thermal bill)')}
 <input id="st_shop_name" value="${esc(s.shop_name)}" placeholder="DEMO Medical Store"></label></div>
 <div><label>${T('دکان کا نام (اردو — WhatsApp/A4 بل پر)','Shop name (Urdu — WhatsApp/A4 bill)')}
 <input id="st_shop_name_ur" value="${esc(s.shop_name_ur)}" placeholder="${T('مثلاً: الشفا میڈیکل اسٹور','e.g. Urdu shop name')}"></label></div></div>
 <label>${T('پتہ','Address')}<input id="st_shop_address" value="${esc(s.shop_address)}"></label>
 <div class="row"><div><label>${T('فون','Phone')}<input id="st_shop_phone" dir="ltr" value="${esc(s.shop_phone)}" placeholder="0300-1234567"></label></div>
 <div><label>WhatsApp<input id="st_shop_whatsapp" dir="ltr" value="${esc(s.shop_whatsapp)}" placeholder="0300-1234567"></label></div></div>
 <div class="row"><div><label>${T('لائسنس نمبر','Licence No')}<input id="st_shop_licence" dir="ltr" value="${esc(s.shop_licence)}"></label></div>
 <div><label>${T('لائسنس قسم','Licence category')}
 ${sel('st_shop_licence_category',s.shop_licence_category,
   [['',T('— منتخب نہیں —','— Not set —')],['8A','Form 8(A)'],['8B','Form 8(B)']])}</label></div>
 <div><label>${T('فارماسسٹ کا نام','Pharmacist name')}<input id="st_shop_pharmacist_name" value="${esc(s.shop_pharmacist_name)}"></label></div></div>
 <label>${T('لوگو (چھوٹی تصویر، زیادہ سے زیادہ 200KB — براؤزر/A4 پرنٹ پر)','Logo (small image, max 200KB — browser/A4 print)')}
 <input type="file" id="st_logo_file" accept="image/png,image/jpeg,image/webp,image/gif"></label>
 <div class="row" style="align-items:center"><div id="logoBox">${logoData
   ?`<img class="logo-preview" src="${logoData}" alt="logo">`:'<span class="mut">'+T('لوگو نہیں لگا','No logo set')+'</span>'}</div>
 <button class="big warn" id="logoRemove" type="button" style="flex:0 0 auto">${T('لوگو ہٹائیں','Remove logo')}</button></div>
 <label>${T('بل فوٹر / واپسی پالیسی','Bill footer / return policy')}
 <input id="st_return_policy" value="${esc(s.return_policy)}" placeholder="Dawaai wapsi bill ke saath hi hogi"></label>
 </section>

 <section data-panel="print" class="hidden">
 <div class="row"><div><label>${T('پرنٹر سائز (default)','Printer size (default)')}
 ${sel('st_printer_size',s.printer_size,[['58','58mm'],['80','80mm'],['A4','A4']])}</label></div>
 <div><label>${T('کاپیاں','Copies')}${sel('st_print_copies',s.print_copies,[[1,'1'],[2,'2'],[3,'3']])}</label></div>
 <div><label>${T('بل کی زبان','Bill language')}
 ${sel('st_bill_language',s.bill_language,[['ur',T('اردو','Urdu')],['en','English']])}</label></div></div>
 <p class="mut">${T('اردو بل: تھرمل پر Roman Urdu (Urdu script تھرمل پر ? بن جاتا ہے)، WhatsApp/A4 پر اردو script۔',
  'Urdu bill: Roman Urdu on thermal (Urdu script prints as ?), Urdu script on WhatsApp/A4.')}</p>
 <label class="check-row">${chk('st_auto_print',s.auto_print)} ${T('فروخت کے بعد خودکار پرنٹ','Auto print after sale')}</label>
 <label class="check-row">${chk('st_cash_drawer',s.cash_drawer)} ${T('کیش دراز کھولیں (تھرمل پرنٹ کے ساتھ)','Open cash drawer (with thermal print)')}</label>
 <label class="check-row">${chk('st_bill_show_generic',s.bill_show_generic)} ${T('بل پر جینرک (salt) دکھائیں','Show generic (salt) on bill')}</label>
 <label class="check-row">${chk('st_bill_show_footer',s.bill_show_footer)} ${T('بل فوٹر دکھائیں (شکریہ + واپسی پالیسی)','Show bill footer (thanks + return policy)')}</label>
 <label class="check-row">${chk('st_bill_qr_enabled',s.bill_qr_enabled)} ${T('بل پر دکان معلومات QR (نام/فون/پتہ — براؤزر/A4 پرنٹ پر)','Shop info QR on bill (name/phone/address — browser/A4 print)')}</label>
 </section>

 <section data-panel="counter" class="hidden">
 <div class="row"><div><label>${T('مقدار کی default قسم','Default qty mode')}
 ${sel('st_default_qty_mode',s.default_qty_mode,
   [['unit',T('گولی','Unit')],['strip',T('پتہ','Strip')],['pack',T('پیکٹ','Pack')]])}
 <span class="en">${T('کاؤنٹر پر دوائی شامل کرتے وقت یہی قسم پہلے آئے گی','Cart starts in this mode')}</span></label></div>
 <div><label>${T('ادھار حد Rs (0 = کوئی حد نہیں)','Udhaar limit Rs (0 = no limit)')}
 <input id="st_udhaar_limit" type="number" min="0" dir="ltr" value="${s.udhaar_limit}">
 <span class="en">${T('پرانا بقیہ + نیا ادھار حد سے بڑھے تو بل رک جائے گا','Bill stops if old balance + new udhaar exceeds limit')}</span></label></div></div>
 <div class="row"><div><label>${T('ایکسپائری الرٹ (دن)','Expiry alert (days)')}
 <input id="st_expiry_alert_days" type="number" min="1" max="365" dir="ltr" value="${s.expiry_alert_days}">
 <span class="en">${T('ڈیش بورڈ پر اتنے دن کے اندر expire ہونے والی دوائیاں گنی جائیں گی','Dashboard counts batches expiring within these days')}</span></label></div>
 <div><label>${T('کم اسٹاک default حد','Low-stock default limit')}
 <input id="st_low_stock_default" type="number" min="0" dir="ltr" value="${s.low_stock_default}">
 <span class="en">${T('دوا کی اپنی حد یا یہ default — جو زیادہ ہو وہی الرٹ حد ہے (0 = صرف دوا کی اپنی حد)','Medicine limit or this default, whichever is higher (0 = medicine limit only)')}</span></label></div></div>
 <label class="check-row">${chk('st_sound_enabled',s.sound_enabled)}
 ${T('کاؤنٹر آواز اشارہ (شامل/بل پر خوش آواز، غلطی پر الگ)','Counter sound signal (pleasant on add/bill, different on error)')}</label>
 <label class="check-row">${chk('st_voice_enabled',s.voice_enabled)}
 ${T('اردو آواز ہدایت کاؤنٹر پر (دوائی شامل/بل بننے پر بولے گی)','Urdu voice guidance at counter (speaks on add/bill)')}</label>
 <button class="big" id="voiceTest" type="button">🔊 ${T('آواز آزمائیں','Test Voice')}</button>
 <span class="mut">${T('آواز browser کی ہے — Urdu voice نہ ہو تو قریبی آواز چلے گی۔','Voice comes from the browser — without an Urdu voice the closest voice is used.')}</span>
 <label class="check-row">${chk('st_loyalty_enabled',s.loyalty_enabled)}
 ${T('کسٹمر لائلٹی پوائنٹس','Customer loyalty points')}</label>
 <div class="row"><div><label>${T('کتنے روپے پر 1 پوائنٹ','Rs per 1 point')}
 <input id="st_loyalty_rs_per_point" type="number" min="1" dir="ltr" value="${s.loyalty_rs_per_point}"></label></div>
 <div><label>${T('1 پوائنٹ کی قیمت Rs','Value of 1 point (Rs)')}
 <input id="st_loyalty_point_value_rs" type="number" min="0" step="0.01" dir="ltr" value="${s.loyalty_point_value_rs}"></label></div>
 <div><label>${T('کم از کم redeem پوائنٹس','Minimum redeem points')}
 <input id="st_loyalty_min_redeem" type="number" min="1" dir="ltr" value="${s.loyalty_min_redeem}"></label></div></div>
 <label class="check-row">${chk('st_price_verify_required',s.price_verify_required)}
 ${T('قیمت تصدیق لازم (تصدیق کے بغیر بل بند)','Price verify required (no billing before verify)')}</label>
 <div class="warn-box" id="pvWarn" style="${s.price_verify_required?'display:none':''}">
 ⚠ ${T('خبردار: قیمت تصدیق بند کرنے سے درآمد شدہ پرانی قیمت پر بھی بل بن جائے گا۔ یہ صرف مالک کر سکتا ہے اور ریکارڈ میں درج ہوتا ہے۔',
  'Warning: turning price-verify off allows billing at old imported prices. Owner only, and it is recorded in the audit log.')}</div>
 </section>

 <section data-panel="fbr" class="hidden">
 <p>${T('قطار حالت','Queue')}: ${T('باقی','Pending')} <bdi><b>${d.fbr_counts.pending}</b></bdi> ·
 ${T('بھیجی گئیں','Sent')} <bdi><b>${d.fbr_counts.sent}</b></bdi> ·
 ${T('ناکام','Failed')} <bdi><b>${d.fbr_counts.failed}</b></bdi>
 <button class="big" id="fbrQueueBtn" type="button">${T('FBR قطار کھولیں','Open FBR Queue')}</button></p>
 <p class="alert-amber">⚠ ${T('ابھی اصل FBR کو کچھ نہیں بھیجا جاتا۔ Mock میں MOCK نمبر بنتا ہے، Sandbox میں credentials کے بغیر قطار رکتی ہے۔',
  'Nothing is sent to real FBR yet. Mock makes a MOCK number; Sandbox waits for credentials.')}</p>
 <label class="check-row">${chk('st_tax_enabled',f.tax_enabled)} ${T('ٹیکس/GST چالو','Tax/GST on')}</label>
 <label>${T('ٹیکس شرح % (خالی = کوئی شرح نہیں، مالک/ٹیکس مشیر بھرے گا)','Tax rate % (empty = no rate, owner/tax advisor fills)')}
 <input id="st_tax_pct" type="number" step="0.01" min="0" max="100" dir="ltr" value="${f.tax_pct||''}" placeholder="0"></label>
 <label class="check-row">${chk('st_fbr_enabled',f.enabled)} ${T('FBR قطار چالو','FBR queue on')}</label>
 <div class="row"><div><label>Mode${sel('st_fbr_mode',f.mode,
   [['off',T('بند','Off')],['mock','Mock ('+T('ٹیسٹ، اصل نہیں','test only')+')'],['sandbox','Sandbox-ready']])}</label></div>
 <div><label>NTN<input id="st_fbr_ntn" dir="ltr" value="${esc(f.ntn||'')}"></label></div>
 <div><label>STRN<input id="st_fbr_strn" dir="ltr" value="${esc(f.strn||'')}"></label></div>
 <div><label>POS ID<input id="st_fbr_pos_id" dir="ltr" value="${esc(f.pos_id||'')}"></label></div></div>
 <label>Token ${f.token_set?'('+T('محفوظ ہے','saved')+': <bdi dir="ltr">'+esc(f.token_masked)+'</bdi> — '+T('بدلنا ہو تو نیا لکھیں، خالی چھوڑیں تو پرانا رہے گا','write new to change, empty keeps old')+')':''}
 <input id="st_fbr_token" type="password" dir="ltr" autocomplete="off" placeholder="••••••••"></label>
 </section>

 <section data-panel="staff" class="hidden">
 <table><tr><th>${T('نام','Name')}</th><th>${T('کردار','Role')}</th><th>${T('رعایت حد','Discount limit')}</th></tr>
 ${d.staff.map(x=>`<tr><td>${esc(x.name)}</td><td>${esc(x.role)}</td><td><bdi>${x.discount_limit_pct}%</bdi></td></tr>`).join('')}</table>
 <h3>${T('نیا عملہ (صرف مالک)','New Staff (owner only)')}</h3><div class="row">
 <div><label>${T('نام','Name')}<input id="st_sname"></label></div>
 <div><label>PIN<input id="st_spin" dir="ltr"></label></div>
 <div><label>${T('کردار','Role')}${sel('st_srole','counter',
   [['counter',T('کاؤنٹر','Counter')],['pharmacist',T('فارماسسٹ','Pharmacist')],['owner',T('مالک','Owner')]])}</label></div>
 <div><label>${T('رعایت حد %','Discount limit %')}<input id="st_slimit" type="number" value="5" dir="ltr"></label></div></div>
 <p id="staffMsg" role="status"></p>
 <button class="big primary" id="staffAdd" type="button">${T('عملہ شامل کریں','Add Staff')}</button>
 </section>

 <section data-panel="backup" class="hidden">
 <p>${T('آخری بیک اپ','Last backup')}: <b>${s.last_backup_at
   ?'<bdi dir="ltr">'+esc(s.last_backup_at.replace('T',' '))+'</bdi> · <bdi dir="ltr">'+esc(s.last_backup_file)+'</bdi>'
   :T('ابھی کوئی بیک اپ نہیں ہوا','No backup yet')}</b></p>
 <label class="check-row">${chk('st_auto_backup',s.auto_backup)}
 ${T('خودکار بیک اپ (وقت گزرنے پر app شروع/فروخت کے بعد خود بنے گا)','Auto backup (runs at app start / after sale once time has passed)')}</label>
 <div class="row"><div><label>${T('خودکار بیک اپ وقت','Auto backup time')}
 <input id="st_auto_backup_time" type="time" dir="ltr" value="${esc(s.auto_backup_time)}"></label></div>
 <div><label>${T('بیک اپ فولڈر (خالی = default backups فولڈر)','Backup folder (empty = default backups folder)')}
 <input id="st_backup_folder" dir="ltr" value="${esc(s.backup_folder)}" placeholder="${esc(d.backups.dir)}"></label></div></div>
 <p class="mut">${T('موجودہ فولڈر','Current folder')}: <bdi dir="ltr">${esc(d.backups.dir)}</bdi></p>
 <button class="big primary" id="backupNow" type="button">💾 ${T('ابھی بیک اپ بنائیں','Backup Now')}</button>
 <p id="backupMsg" role="status"></p>
 <h3>${T('پچھلے بیک اپ','Previous backups')}</h3>
 ${d.backups.files.map(fl=>`<div class="row" style="align-items:center"><div><bdi dir="ltr">${esc(fl)}</bdi></div>
  <button class="big warn" data-restore="${esc(fl)}" type="button">↩ ${T('بحال کریں','Restore')}</button></div>`).join('')
  ||'<p class="mut">—</p>'}
 <p class="alert-amber">⚠ ${T('بحالی سے پہلے موجودہ ڈیٹا کی حفاظتی کاپی خود بن جاتی ہے۔ بحالی کے بعد دوبارہ لاگ ان کرنا ہوگا۔',
  'A safety copy of current data is made before restore. You will need to log in again after restore.')}</p>
 </section>

 <section data-panel="licence" class="hidden">
 ${(()=>{const lic=d.licence||{};const planName={trial:T('ٹرائل (30 دن مفت)','Trial (30 days free)'),monthly:T('ماہانہ','Monthly'),yearly:T('سالانہ','Yearly'),lifetime:'Lifetime'}[lic.plan]||lic.plan;
  const phaseName={active:T('چالو','Active'),grace:T('Grace — سب چل رہا ہے','Grace — everything works'),'soft-block':T('ختم — update/support بند، بل جلد بند','Expired — updates/support off, bills stop soon'),blocked:T('نیا بل بند — ڈیٹا کھلا ہے','New bills stopped — data stays open'),lifetime:T('ہمیشہ چالو','Always active')}[lic.phase]||lic.phase;
  return `<p>${T('موجودہ پلان','Current plan')}: <b>${planName}</b> · ${T('حالت','Status')}: <b>${phaseName}</b></p>
  <p>${lic.plan==='lifetime'?T('بل کبھی بند نہیں ہوگا','Bills never stop'):T('ختم ہونے کی تاریخ','Expiry date')+': <bdi dir="ltr"><b>'+esc(lic.expires_at)+'</b></bdi> · '+(lic.days_remaining>=0?T('دن باقی','Days remaining')+': <bdi><b>'+lic.days_remaining+'</b></bdi>':T('ختم ہوئے دن','Days overdue')+': <bdi><b>'+Math.abs(lic.days_remaining)+'</b></bdi>')}
  · update/support: <b>${lic.support_active?T('چالو','On'):T('بند','Off')}</b>${lic.support_until?' ('+T('تک','until')+' <bdi dir="ltr">'+esc(lic.support_until)+'</bdi>)':''}</p>
  <p>${T('آپ کا Shop Code','Your Shop Code')}: <bdi dir="ltr" style="font-size:1.3em"><b>${esc(lic.shop_code)}</b></bdi>
  <span class="mut">${T('ادائیگی کے وقت یہ کوڈ بھیجیں، بدلے میں لائسنس کوڈ ملے گا۔','Send this code when paying; you will receive a licence code in return.')}</span></p>`})()}
 <label>${T('لائسنس کوڈ (ادائیگی کے بعد ملا ہوا کوڈ یہاں ڈالیں)','Licence code (paste the code received after payment)')}
 <textarea id="lic_code" dir="ltr" rows="3" placeholder="GOLI-XXXXX-XXXXX-..."></textarea></label>
 <p id="licMsg" role="status"></p>
 <button class="big primary" id="licApply" type="button">🔑 ${T('کوڈ لگائیں — فوراً کھل جائے گا','Apply Code — opens immediately')}</button>
 <p class="mut">${T('کوڈ انٹرنیٹ کے بغیر چیک ہوتا ہے۔ لائسنس ختم ہونے پر بھی پرانا بل، کھاتا، رپورٹ اور اسٹاک ہمیشہ کھلا رہتا ہے۔','The code is checked without internet. Even after expiry, old bills, khata, reports and stock always stay open.')}</p>
 <p class="mut">${T('ٹرائل کا نشان ڈیٹا فولڈر سے باہر آپ کے یوزر فولڈر میں بھی رہتا ہے، اس لیے سافٹ ویئر دوبارہ انسٹال کرنے پر بھی پرانا ٹرائل اور Shop Code پہچانا جاتا ہے۔ حد یہ ہے: نشان فائل حذف کرنا، دوسرا ونڈوز یوزر یا دوسرا کمپیوٹر استعمال کرنے پر ٹرائل دوبارہ شروع ہو سکتا ہے — یہ آن لائن ایکٹیویشن نہیں ہے۔','The trial marker also lives in your user folder outside the data folder, so reinstalling still recognises the old trial and Shop Code. Limit: deleting the marker file, using another Windows user or another computer can restart the trial — this is not online activation.')}</p>
 </section>

 <section data-panel="lang" class="hidden">
 <div class="row"><div><label>${T('Default زبان','Default language')}
 ${sel('st_language',s.language,[['ur','اردو (Urdu)'],['en','English']])}</label></div>
 <div><label>${T('فونٹ سائز','Font size')}
 ${sel('st_font_size',s.font_size,[['normal',T('معمول','Normal')],['large',T('بڑا','Large')]])}</label></div></div>
 <p class="mut">${T('اوپر والے زبان بٹن سے وقتی تبدیلی بھی ہو سکتی ہے؛ یہاں والی default زبان نئے لاگ ان پر لاگو ہوگی۔',
  'The top language button changes it temporarily; this default applies on new login.')}</p>
 </section>

 <p id="setMsg" role="alert"></p>
 <button class="big charge" id="setSave" type="button">💾 ${T('تمام ترتیبات محفوظ کریں','Save All Settings')}</button>
 </div>`;
 document.querySelectorAll('[data-tab]').forEach(b=>b.onclick=()=>{
  document.querySelectorAll('[data-tab]').forEach(x=>x.setAttribute('aria-current','false'));
  b.setAttribute('aria-current','page');
  document.querySelectorAll('[data-panel]').forEach(p=>
   p.classList.toggle('hidden',p.dataset.panel!==b.dataset.tab))});
 const startTab=new URLSearchParams(location.search).get('tab');
 if(startTab){const tb=document.querySelector('[data-tab="'+startTab+'"]');if(tb)tb.click()}
 $('#voiceTest').onclick=()=>{SETTINGS.voice_enabled=$('#st_voice_enabled').checked;
  if(!SETTINGS.voice_enabled){$('#setMsg').textContent=T('آواز بند ہے — پہلے اوپر والا خانہ چالو کریں','Voice is off — tick the box above first');return}
  speakUrdu('السلام علیکم۔ یہ GoliPOS کی اردو آواز ہے')};
 $('#st_price_verify_required').onchange=e=>
  $('#pvWarn').style.display=e.target.checked?'none':'';
 $('#st_logo_file').onchange=e=>{const file=e.target.files[0];if(!file)return;
  if(file.size>200*1024){$('#setMsg').textContent=errMsg(new Error('settings_logo_too_large'));return}
  const rd=new FileReader();rd.onload=()=>{logoData=rd.result;
   $('#logoBox').innerHTML='<img class="logo-preview" src="'+logoData+'" alt="logo">'};rd.readAsDataURL(file)};
 $('#logoRemove').onclick=()=>{logoData='';
  $('#logoBox').innerHTML='<span class="mut">'+T('لوگو نہیں لگا','No logo set')+'</span>'};
 $('#fbrQueueBtn').onclick=()=>show('fbr');
 $('#licApply').onclick=async()=>{try{const lic=await post('/api/licence',{code:$('#lic_code').value});
  licenceBanner(lic);
  $('#licMsg').textContent='✔ '+T('لائسنس لگ گیا — سب کھل گیا','Licence applied — everything is open');
  setTimeout(()=>show('settings'),900)}catch(e){$('#licMsg').textContent=errMsg(e)}};
 $('#staffAdd').onclick=async()=>{try{await post('/api/staff',{name:$('#st_sname').value,
  pin:$('#st_spin').value,role:$('#st_srole').value,
  discount_limit_pct:+$('#st_slimit').value});
  $('#staffMsg').textContent='✔ '+T('عملہ شامل ہو گیا','Staff added');
  setTimeout(()=>show('settings'),800)}catch(e){$('#staffMsg').textContent=errMsg(e)}};
 $('#backupNow').onclick=async()=>{try{const r=await post('/api/backup',{});
  $('#backupMsg').textContent='✔ '+r.file+' · '+T('جانچ درست','verified OK');
  setTimeout(()=>show('settings'),900)}catch(e){$('#backupMsg').textContent=errMsg(e)}};
 document.querySelectorAll('[data-restore]').forEach(btn=>btn.onclick=async()=>{
  if(!confirm(T('کیا واقعی اس بیک اپ سے بحال کریں؟ موجودہ ڈیٹا بدل جائے گا۔','Really restore from this backup? Current data will be replaced.')))return;
  try{const r=await post('/api/restore-backup',{file:btn.dataset.restore});
   alert('✔ '+T('بحال ہو گیا','Restored')+': '+r.restored_from);location.reload()}
  catch(e){$('#backupMsg').textContent=errMsg(e)}});
 const val=id=>document.getElementById(id).value;
 const on=id=>document.getElementById(id).checked;
 $('#setSave').onclick=async()=>{try{
  const r=await post('/api/pos-settings',{
   shop_name:val('st_shop_name'),shop_name_ur:val('st_shop_name_ur'),
   shop_address:val('st_shop_address'),shop_phone:val('st_shop_phone'),
   shop_whatsapp:val('st_shop_whatsapp'),shop_licence:val('st_shop_licence'),
   shop_licence_category:val('st_shop_licence_category'),
   shop_pharmacist_name:val('st_shop_pharmacist_name'),shop_logo:logoData,
   return_policy:val('st_return_policy'),
   printer_size:val('st_printer_size'),auto_print:on('st_auto_print'),
   print_copies:+val('st_print_copies'),cash_drawer:on('st_cash_drawer'),
   bill_language:val('st_bill_language'),
   bill_show_generic:on('st_bill_show_generic'),
   bill_show_footer:on('st_bill_show_footer'),
   default_qty_mode:val('st_default_qty_mode'),
   udhaar_limit:val('st_udhaar_limit'),
   price_verify_required:on('st_price_verify_required'),
   sound_enabled:on('st_sound_enabled'),
   voice_enabled:on('st_voice_enabled'),
   loyalty_enabled:on('st_loyalty_enabled'),
   loyalty_rs_per_point:val('st_loyalty_rs_per_point'),
   loyalty_point_value_rs:val('st_loyalty_point_value_rs'),
   loyalty_min_redeem:val('st_loyalty_min_redeem'),
   bill_qr_enabled:on('st_bill_qr_enabled'),
   expiry_alert_days:val('st_expiry_alert_days'),
   low_stock_default:val('st_low_stock_default'),
   auto_backup:on('st_auto_backup'),auto_backup_time:val('st_auto_backup_time'),
   backup_folder:val('st_backup_folder'),
   language:val('st_language'),font_size:val('st_font_size'),
   fbr:{enabled:on('st_fbr_enabled'),mode:val('st_fbr_mode'),
    ntn:val('st_fbr_ntn'),strn:val('st_fbr_strn'),pos_id:val('st_fbr_pos_id'),
    token:val('st_fbr_token')||null,tax_enabled:on('st_tax_enabled'),
    tax_pct:val('st_tax_pct')}});
  SETTINGS={...SETTINGS,...r.settings};delete SETTINGS.fbr;
  $('#setMsg').innerHTML='<span style="color:var(--brand);font-weight:800">✔ '
   +T('محفوظ ہو گیا — اگلے بل/فروخت سے لاگو','Saved — applies from next bill/sale')+'</span>';
  if(r.settings.language!==LANG){localStorage.setItem('lang',r.settings.language);
   localStorage.removeItem('lang_manual');setTimeout(()=>location.reload(),700)}
  else applySettings();
 }catch(e){$('#setMsg').textContent='⚠ '+errMsg(e)}}},


async stock(){const d=await api('/api/stock');const cat=await api('/api/catalogue');$('#main').innerHTML=`
 <div class="card"><h2>${T('دوائی فہرست','Medicine Catalogue')}</h2>
 <p>${T('پاکستان فہرست','Pakistan catalogue')}: <bdi><b>${cat.pakistan_total.toLocaleString()}</b></bdi> ·
 ${T('تصدیق شدہ','Verified')}: <bdi><b>${cat.verified_total.toLocaleString()}</b></bdi> ·
 ${T('تصدیق باقی','Verify pending')}: <bdi><b>${cat.verify_total.toLocaleString()}</b></bdi></p>
 <p class="alert-amber">⚠ ${T('درآمد شدہ قیمت پرانی ہو سکتی ہے — قیمت تصدیق کیے بغیر بل نہ بنائیں۔ اسٹاک صفر ہے، مال وصولی سے اصل بیچ ڈالیں۔','Imported prices may be old — do not bill before verifying the price. Stock is zero; add real batches via Goods Receive.')}</p>
 ${cat.pakistan.map(s=>`<div>${esc(s.source)} — <bdi>${s.n.toLocaleString()}</bdi></div>`).join('')}
</div>
 <div class="card"><h2>${T('اسٹاک','Stock')}</h2>
 <label>${T('اسٹاک تلاش','Search stock')}<input id="sq" placeholder="Panadol / paracetamol"></label>
 <label><input type="checkbox" id="sPriceQueue" style="width:auto;min-height:auto">
 ⚠ ${T('صرف قیمت تصدیق باقی (اسٹاک والی پہلے)','Only price-verify pending (stocked first)')} — <bdi>${d.medicines.filter(m=>!m.price_verified).length}</bdi>
 (${T('اسٹاک والی','stocked')}: <bdi>${d.medicines.filter(m=>!m.price_verified&&m.stock_units>0).length}</bdi>)</label>
 ${catChips('stockCatChips','')}
 <p class="mut" id="scount"></p><table id="stable"><tr><th>${T('دوائی','Medicine')}</th><th>${T('جینرک','Generic')}</th>
 <th>${T('اسٹاک','Stock')}</th><th>Expire</th><th>${T('قیمت/پیکٹ','Price/pack')}</th></tr>
 ${[...d.medicines].sort((a,b)=>(b.stock_units>0)-(a.stock_units>0)).map(m=>`<tr data-cat="${esc(m.item_category||'Medicine')}" data-pv="${m.price_verified?1:0}" data-search="${esc((m.brand+' '+m.generic+' '+(m.company||'')).toLowerCase())}"><td><b>${esc(m.brand)}</b>${rxBadge(m)}</td>
 <td>${esc(m.generic)}</td><td><bdi>${m.stock_units}</bdi> ${esc(m.unit_name)}${m.stock_units-m.expired_units<=(m.effective_low_stock_units??m.low_stock_units)?' <span class="alert-amber">⚠ '+T('کم','Low')+'</span>':''}</td>
 <td class="alert-red"><bdi>${m.expired_units}</bdi></td><td>${m.price_verified?rs(m.sale_price_pack)
  :'<span class="alert-amber">MRP '+rs(m.mrp_pack)+' ⚠</span> <button class="big" data-verify="'+m.id+'">'+T('قیمت تصدیق','Verify price')+'</button>'}</td></tr>`).join('')}</table></div>
 <div class="card"><h3>${T('بیچ / ایکسپائری (FEFO — پہلے expire، پہلے فروخت)','Batches / Expiry (FEFO)')}</h3>
 <table><tr><th>${T('دوائی','Medicine')}</th><th>Batch</th><th>Expiry</th><th>${T('باقی دن','Days left')}</th><th>${T('مقدار','Qty')}</th><th>${T('درستگی','Adjust')}</th></tr>
 ${d.batches.map(b=>`<tr><td>${esc(b.brand)}</td><td><bdi dir="ltr">${esc(b.batch_no)}</bdi></td><td><bdi dir="ltr">${b.expiry_date}</bdi></td>
 <td class="${b.days_left<0?'alert-red':b.days_left<=90?'alert-amber':''}"><bdi>${b.days_left}</bdi></td><td><bdi>${b.qty_units}</bdi></td>
 <td><button class="big" data-adj="${b.id}">${T('درستگی','Adjust')}</button></td></tr>`).join('')}</table>
 <p class="mut">${T('سپلائر آرڈر لسٹ = کم اسٹاک والی دوائیاں','Supplier order list = low-stock medicines')}: ${d.low.map(m=>esc(m.brand)).join('، ')||'—'}</p></div>
 <div class="card"><h3>${T('نئی دوائی','New Medicine')}</h3><div class="row">
 <div><label>Brand<input id="nb"></label></div><div><label>Generic<input id="ng"></label></div>
 <div><label>Company<input id="nc"></label></div><div><label>Barcode<input id="nbar" dir="ltr"></label></div></div>
 <div class="row"><div><label>${T('پیکٹ میں یونٹ','Units/pack')}<input id="npu" type="number" value="100" dir="ltr"></label></div>
 <div><label>${T('پتے میں یونٹ','Units/strip')}<input id="nsu" type="number" value="10" dir="ltr"></label></div>
 <div><label>${T('قیمت/پیکٹ','Price/pack Rs')}<input id="nprice" type="number" dir="ltr"></label></div>
 <div><label>${T('کم اسٹاک حد','Low-stock limit')}<input id="nlow" type="number" value="100" dir="ltr"></label></div></div>
 <div class="row"><div><label>${T('قسم','Category')}<select id="ncat">${ITEM_CATS.slice(1).map(c=>`<option value="${c[0]}">${T(c[1],c[2])}</option>`).join('')}</select></label></div>
 <div><label>${T('وارنٹی نوٹ (آلات)','Warranty note (devices)')}<input id="nwarr" placeholder="1 year"></label></div></div>
 <label><input type="checkbox" id="nrx" style="width:auto;min-height:auto"> ${T('نسخہ لازم','Prescription required')}</label>
 <label><input type="checkbox" id="nctl" style="width:auto;min-height:auto"> Controlled</label>
 <button class="big primary" id="addMed">${T('محفوظ کریں','Save')}</button></div>`;
 let stockCat='';
 const sfilter=()=>{const q=$('#sq').value.trim().toLowerCase();let n=0;
  const pq=$('#sPriceQueue')&&$('#sPriceQueue').checked;
  document.querySelectorAll('#stable tr[data-search]').forEach(r=>{
   const show=(!q||r.dataset.search.includes(q))&&(!stockCat||r.dataset.cat===stockCat)
    &&(!pq||r.dataset.pv==='0');
   r.style.display=show?'':'none';if(show)n++});
  $('#scount').textContent=n+' '+T('آئٹم','items')};
 document.querySelectorAll('#stockCatChips [data-cat]').forEach(b=>b.onclick=()=>{
  stockCat=b.dataset.cat;
  document.querySelectorAll('#stockCatChips [data-cat]').forEach(x=>x.classList.toggle('sel',x===b));
  sfilter()});
 $('#sq').addEventListener('input',sfilter);
 if($('#sPriceQueue'))$('#sPriceQueue').addEventListener('change',sfilter);
 sfilter();$('#sq').focus();
 document.querySelectorAll('[data-adj]').forEach(b=>b.onclick=async()=>{
  const delta=prompt(T('کتنا کم/زیادہ؟ (مثال -5)','Delta units (e.g. -5)'));if(delta===null)return;
  const reason=prompt(T('وجہ (لازم)','Reason (required)'));if(!reason)return;
  try{await post('/api/adjust',{batch_id:+b.dataset.adj,delta_units:+delta,reason});show('stock')}catch(e){alert(errMsg(e))}});
 document.querySelectorAll('[data-verify]').forEach(b=>b.onclick=async()=>{
  const price=prompt(T('اصل فروخت قیمت فی پیکٹ (Rs)','Real sale price per pack (Rs)'));if(!price)return;
  try{await post('/api/verify-price',{medicine_id:+b.dataset.verify,sale_price_pack:+price});show('stock')}
  catch(e){alert(errMsg(e))}});
 $('#addMed').onclick=async()=>{await post('/api/medicine',{brand:$('#nb').value,generic:$('#ng').value,company:$('#nc').value,
  barcode:$('#nbar').value,pack_units:+$('#npu').value,strip_units:+$('#nsu').value,unit_name:'tablet',
  mrp_pack:+$('#nprice').value,sale_price_pack:+$('#nprice').value,low_stock_units:+$('#nlow').value,
  requires_prescription:$('#nrx').checked?1:0,controlled:$('#nctl').checked?1:0,item_category:$('#ncat').value,warranty_note:$('#nwarr').value});show('stock')}},

async catalogue(){const cat=await api('/api/catalogue');
 const params=new URLSearchParams(location.search);
 $('#main').innerHTML=`
 <div class="card"><h2>${T('دوائی فہرست','Medicine Catalogue')}</h2>
 <div class="grid">
 <div><div>${T('پاکستان فہرست کل','Pakistan catalogue total')}</div><div class="kpi"><bdi>${cat.pakistan_total.toLocaleString()}</bdi></div>
 ${cat.pakistan.slice(0,5).map(s=>`<div>${esc(s.source)} — <bdi>${s.n.toLocaleString()}</bdi></div>`).join('')}
 <div class="mut">${T('باقی ذرائع','Other sources')} — <bdi>${cat.pakistan.slice(5).reduce((a,s)=>a+s.n,0).toLocaleString()}</bdi></div></div>
 <div><div>${T('تصدیق شدہ (کاؤنٹر پر نظر آتی ہیں)','Verified (shown at counter)')}</div><div class="kpi"><bdi>${cat.verified_total.toLocaleString()}</bdi></div>
 <div>${T('پاکستان میں دستیاب','Pakistan-available')}: <bdi>${(cat.by_status['Pakistan-available']||0).toLocaleString()}</bdi></div>
 <div>${T('نئی دوائیاں','New medicines')}: <bdi>${(cat.by_status['Nayi (recent launch)']||0).toLocaleString()}</bdi></div>
 <div class="alert-amber">⚠ ${T('تصدیق باقی','Verify pending')}: <bdi>${cat.verify_total.toLocaleString()}</bdi></div>
 <div class="mut">${T('جینرک موجود','Generic present')}: <bdi>${cat.generic_present.toLocaleString()}</bdi></div></div></div>
 <p class="alert-amber">⚠ ${T('قیمت تصدیق کیے بغیر بل نہ بنائیں — درآمد شدہ قیمت پرانی ہو سکتی ہے۔','Do not bill before verifying the price — imported prices may be old.')}</p></div>
 <div class="card"><h3>${T('پاکستان فہرست تلاش','Search Pakistan catalogue')}</h3>
 <label>${T('برانڈ / جینرک','Brand / generic')}<input id="cq" placeholder="Panadol / paracetamol" value="${esc(params.get('q')||'')}"></label>
 ${catChips('catCatChips',params.get('category')||'')}
 <label><input type="checkbox" id="cIncVerify" style="width:auto;min-height:auto" ${params.get('verify')?'checked':''}> ⚠ ${T('تصدیق باقی دوائیاں بھی دکھائیں','Also show verify-pending medicines')}</label>
 <div id="cres"></div></div>`;
 let catCat=params.get('category')||'';
 const csearch=async()=>{const inc=$('#cIncVerify').checked;
  const list=await api('/api/search?q='+encodeURIComponent($('#cq').value)+'&include_verify='+(inc?1:0)+'&category='+encodeURIComponent(catCat));
  $('#cres').innerHTML=list.map(m=>`<div style="border-bottom:1px solid var(--line);padding:8px 0">
   ${medLine(m)}<br>
   ${T('اسٹاک','Stock')} <bdi>${m.stock_units}</bdi> · ${m.price_verified?rs(m.sale_price_pack)
    :'<span class="alert-amber">MRP '+rs(m.mrp_pack)+' — '+T('قیمت تصدیق لازم','verify price')+'</span>'}
   <span class="mut">· ${esc(m.source||'')}</span>
   <button class="big" data-calt="${m.id}">⇄ ${T('متبادل برانڈ','Alternatives')}</button>
   <div id="calt-${m.id}"></div></div>`).join('')||'<p>'+T('نہیں ملی','Not found')+'</p>';
  document.querySelectorAll('[data-calt]').forEach(b=>b.onclick=()=>showAlternatives(b.dataset.calt,'calt-'+b.dataset.calt,$('#cIncVerify').checked))};
 $('#cq').oninput=csearch;$('#cIncVerify').onchange=csearch;
 document.querySelectorAll('#catCatChips [data-cat]').forEach(b=>b.onclick=()=>{
  catCat=b.dataset.cat;
  document.querySelectorAll('#catCatChips [data-cat]').forEach(x=>x.classList.toggle('sel',x===b));
  csearch()});
 await csearch();
 if(params.get('alt')){const b=document.querySelector('[data-calt]');if(b)b.click()}},

async guidance(){const params=new URLSearchParams(location.search);
 const staffList=await api('/api/staff-list');
 const pharm=staffList.filter(x=>x.role==='owner'||x.role==='pharmacist');
 $('#main').innerHTML=`
 <div class="card"><h2>🩺 ${T('علامت سے دوائی','Medicine by Symptom')}</h2>
 <p><span class="demo-badge">⚠ Specialist/Pharmacist review pending</span></p>
 <p class="alert-amber">${T('یہ رہنمائی فارماسسٹ کی نگرانی کے لیے ہے، ڈاکٹر کے مشورے کا متبادل نہیں۔ نسخے والی دوائی اس سے تجویز نہیں ہوگی۔','This guidance is for pharmacist supervision, not a substitute for a doctor. Prescription medicines are never suggested here.')}</p>
 <label>${T('علامت تلاش — اردو / Roman / English','Search symptom — Urdu / Roman / English')}
 <input id="gq" placeholder="بخار / bukhar / fever" value="${esc(params.get('q')||'')}"></label>
 <div id="gsym"></div>
 <input type="hidden" id="gsid" value="${esc(params.get('symptom')||'')}">
 <p><b id="gchosen">${T('کوئی علامت منتخب نہیں','No symptom selected')}</b></p>
 <div class="row">
 <div><label>${T('عمر — سال','Age — years')} *<input id="gageY" type="number" min="0" dir="ltr" value="${esc(params.get('age_years')||'')}"></label></div>
 <div><label>${T('عمر — مہینے (بچہ ہو تو)','Age — months (child)')}<input id="gageM" type="number" min="0" dir="ltr" value="${esc(params.get('age_months')||'')}"></label></div>
 <div><label>${T('وزن kg (بچہ ہو تو)','Weight kg (child)')}<input id="gwt" type="number" step="0.1" dir="ltr"></label></div>
 <div><label>${T('کتنے دن سے؟','How many days?')}<input id="gdays" type="number" dir="ltr"></label></div></div>
 <div class="row">
 <div><label><input type="checkbox" id="gpreg" style="width:auto;min-height:auto"> ${T('حاملہ / دودھ پلانا','Pregnant / breastfeeding')}</label></div>
 <div><label>${T('الرجی','Allergy')}<input id="gallergy"></label></div>
 <div><label>${T('پرانی بیماری (شوگر/BP/دمہ/گردہ/جگر)','Chronic illness (sugar/BP/asthma/kidney/liver)')}<input id="gchronic"></label></div></div>
 <div id="gred" class="card" style="border-color:var(--red)"></div>
 <label class="alert-red"><input type="checkbox" id="gredflag" style="width:auto;min-height:auto"> 🚨 ${T('اوپر والی خطرے کی علامات میں سے کوئی ہے (red flag)','Any red-flag sign above is present')}</label>
 <p id="gerr" class="alert-red" role="alert"></p>
 <button class="big primary" id="gbtn" style="width:100%">${T('رہنمائی دیکھیں','See Guidance')} ✔</button>
 <div class="card" style="margin-top:14px"><h3>🌡 ${T('بخار کی قسم پہچان — سوالات','Fever Type Recognition — Questions')}</h3>
 <p class="mut">${T('یہ تشخیص نہیں ہے — صرف شک کی رہنمائی ہے، ٹیسٹ کروائیں اور ڈاکٹر سے تصدیق کروائیں۔','This is not a diagnosis — suspicion guidance only, get tested and confirm with a doctor.')}</p>
 <div class="row" id="feverQs">
 ${[['chills','ٹھنڈ / کپکپی','Chills / shivering'],['rash','دانے / rash','Rash'],
    ['body_pain','جسم / جوڑوں کا درد','Body / joint pain'],['eye_pain','آنکھوں کے پیچھے درد','Pain behind eyes'],
    ['cough','کھانسی','Cough'],['breathlessness','سانس پھولنا','Breathlessness'],
    ['urine_burning','پیشاب میں جلن','Burning urine'],['sore_throat','گلا خراب','Sore throat'],
    ['ear_pain','کان درد','Ear pain'],['jaundice','پیلا پن (یرقان)','Jaundice'],
    ['diarrhea_vomiting','دست / الٹی','Diarrhoea / vomiting'],['neck_stiffness','گردن اکڑی','Stiff neck'],
    ['heat_exposure','شدید گرمی / لو میں رہے','Heat / loo exposure'],['confusion','الجھن / غنودگی','Confusion / drowsy'],
    ['new_medicine','نئی دوائی شروع کی','Started a new medicine'],
    ['night_sweats_weight_loss','رات پسینہ / وزن کم','Night sweats / weight loss'],
    ['runny_nose','ناک بہنا / زکام','Runny nose'],['abdominal_pain','پیٹ درد','Abdominal pain']]
   .map(x=>`<div><label><input type="checkbox" data-fq="${x[0]}" style="width:auto;min-height:auto"> ${T(x[1],x[2])}</label></div>`).join('')}
 </div>
 <div class="row"><div><label>${T('علاقہ / موسم','Area / season')}<select id="fseason">
  <option value="">—</option><option value="barsaat">${T('برسات کے بعد','After monsoon')}</option>
  <option value="garmi">${T('شدید گرمی / لو','Extreme heat / loo')}</option>
  <option value="sardi">${T('سردی','Winter')}</option></select></label></div></div>
 <button class="big" id="fbtn" style="width:100%">🌡 ${T('بخار کی ممکنہ قسمیں دیکھیں','See Possible Fever Types')}</button>
 <div id="fout"></div></div>
 <div class="row"><div><label>${T('فارماسسٹ تصدیق — عملہ','Pharmacist confirm — staff')}
 <select id="gpharm">${pharm.map(x=>`<option value="${x.id}">${esc(x.name)} (${esc(x.role)})</option>`).join('')}</select></label></div>
 <div><label>${T('فارماسسٹ PIN (Verify دوائی کے لیے)','Pharmacist PIN (for Verify medicines)')}<input id="gpin" type="password" inputmode="numeric" dir="ltr"></label></div></div>
 <div id="gout"></div></div>`;
 let confirmed={};
 const listSym=async()=>{const r=await api('/api/guidance-symptoms?q='+encodeURIComponent($('#gq').value));
  $('#gsym').innerHTML=r.symptoms.map(x=>`<button class="big" data-sym="${x.symptom_id}"
   data-name="${esc(x.symptom_urdu)}" style="margin:4px">${esc(x.symptom_urdu)} · ${esc(x.symptom_english)}
   ${x.referral_only?' <span class="alert-red">🚨 '+T('صرف ڈاکٹر','Referral only')+'</span>':''}
   <span class="en">${esc(x.specialty)}</span></button>`).join('')
   ||'<p>'+T('علامت نہیں ملی','Symptom not found')+'</p>';
  document.querySelectorAll('[data-sym]').forEach(b=>b.onclick=()=>{$('#gsid').value=b.dataset.sym;
   $('#gchosen').textContent='✔ '+b.dataset.name;$('#gred').innerHTML='';$('#gout').innerHTML=''})};
 $('#gq').oninput=listSym;await listSym();
 if(params.get('symptom')){const b=document.querySelector(`[data-sym="${params.get('symptom')}"]`);if(b)b.click()}
 const brandRow=(o,b)=>`<div class="row" style="align-items:center;border-bottom:1px solid var(--line);padding:6px 0">
  <div>${medLine(b)}<br>${T('اسٹاک','Stock')} <bdi>${b.stock_units}</bdi> ·
  ${b.price_verified?rs(b.sale_price_pack)+'/'+T('پیکٹ','pack')
   :'<span class="alert-amber">⚠ '+T('قیمت تصدیق لازم — بل بند','Price verify required — billing blocked')+'</span>'}
  ${b.requires_prescription||b.controlled?'<br><span class="alert-red">'+T('نسخہ لازم — رہنمائی سے شامل نہیں ہوگی','Prescription required — not added from guidance')+'</span>'
   :b.rx_warning?'<br><span class="alert-amber">⚠ '+T('Rx تصدیق باقی — فارماسسٹ تصدیق کے بغیر رہنمائی سے شامل نہیں ہوگی','Rx verify pending — not added from guidance without pharmacist confirmation')+'</span>':''}
  ${b.stock_units<=0?'<br><span class="alert-amber">'+T('اسٹاک ختم','Out of stock')+'</span>':''}</div>
  <button class="big primary" data-gadd="${b.id}" data-generic="${esc(o.generic)}"
   data-verify="${o.requires_pharmacist_confirm?1:0}"
   ${b.guidance_addable?'':'disabled style="opacity:.45"'}>+ ${T('ٹوکری میں شامل','Add to Cart')}</button></div>`;
 let feverContext='';
 const feverCard=x=>`<div class="card" ${x.referral_only?'style="border:3px solid var(--red);background:#fef2f2"':''}>
  <b>${esc(x.name_urdu)} · ${esc(x.name_english)}</b> <span class="mut">${esc(x.specialty)}</span>
  ${x.referral_only?' <span class="alert-red">🚨 '+T('صرف ریفرل','Referral only')+'</span>':''}
  <br><b>${esc(x.shak_note_urdu)}</b>
  <br>🔎 ${esc(x.recognition_pattern_urdu)} · ${esc(x.typical_duration)}
  <br>🧪 ${T('ٹیسٹ کب','Test when')}: ${esc(x.test_guidance_urdu)} (${esc(x.test_timing)})
  <br>💧 ${T('کیا دینا محفوظ ہے','Safe support')}: ${esc(x.safe_otc_support_urdu)}
  <br><span class="alert-red">⛔ ${T('کیا نہیں دینا','Do not give')}: ${esc(x.do_not_give_urdu)}</span>
  ${x.age_pregnancy_note_urdu?'<br><span class="alert-amber">👶 '+esc(x.age_pregnancy_note_urdu)+'</span>':''}
  <br><span class="alert-red">🚨 ${esc(x.red_flags_urdu)}</span>
  <br><span class="mut">${T('ماخذ','Source')}: ${esc(x.source_name)} · ${esc(x.verification_status)}</span></div>`;
 const feverRun=async()=>{const answers={};
  document.querySelectorAll('[data-fq]').forEach(c=>{if(c.checked)answers[c.dataset.fq]=true});
  const ageM=($('#gageY').value!==''||$('#gageM').value!=='')
   ?(+$('#gageY').value||0)*12+(+$('#gageM').value||0):null;
  try{const r=await post('/api/guidance-fever-evaluate',{answers,
    days:$('#gdays').value||null,season_region:$('#fseason').value,age_months:ageM});
   feverContext=r.dengue_suspected?'dengue_fever':(r.top_fever_type||'');
   $('#fout').innerHTML=
    (r.result==='referral'?`<div class="card" style="border:3px solid var(--red);background:#fef2f2">
      <h2 class="alert-red">🚨 ${T('فوری ہسپتال بھیجیں','Send to Hospital Now')}</h2>
      <p><b>${esc(r.message_urdu)}</b></p></div>`:'')
    +(r.nsaid_block_warning_urdu?'<div class="card" style="border:3px solid var(--red);background:#fef2f2"><b class="alert-red">'
      +esc(r.nsaid_block_warning_urdu)+'</b></div>':'')
    +(r.possible_types.length?'<h3>'+T('ممکنہ قسمیں (شک کی رہنمائی، تشخیص نہیں)','Possible types (suspicion guidance, not diagnosis)')+'</h3>'
      +r.possible_types.map(feverCard).join('')
      :'<div class="card alert-amber">'+esc(r.message_urdu||'')+'</div>')
    +'<p class="mut">'+esc(r.disclaimer_urdu)+'</p>';
  }catch(e){$('#fout').innerHTML='<div class="card alert-red">'+esc(errMsg(e))+'</div>'}};
 $('#fbtn').onclick=feverRun;
 if(params.get('fever_answers')){params.get('fever_answers').split(',').forEach(k=>{
   const c=document.querySelector(`[data-fq="${k}"]`);if(c)c.checked=true});
  if(params.get('season'))$('#fseason').value=params.get('season');await feverRun()}
 const run=async()=>{const sid=$('#gsid').value;
  if(!sid){$('#gerr').textContent=T('پہلے علامت منتخب کریں','Select a symptom first');return}
  const ageM=($('#gageY').value!==''||$('#gageM').value!=='')
   ?(+$('#gageY').value||0)*12+(+$('#gageM').value||0):null;
  try{const r=await post('/api/guidance-evaluate',{symptom_id:sid,age_months:ageM,
    weight_kg:$('#gwt').value||null,days:$('#gdays').value||null,
    pregnant:$('#gpreg').checked,allergy:$('#gallergy').value,
    chronic:$('#gchronic').value,red_flag:$('#gredflag').checked,
    dengue_suspected:feverContext==='dengue_fever'});
   $('#gerr').textContent='';
   $('#gred').innerHTML='<b class="alert-red">🚨 '+T('خطرے کی علامات — یہ ہوں تو ڈاکٹر/ہسپتال','Red flags — if present, doctor/hospital')+
    ':</b><br>'+esc(r.red_flags_urdu)+'<br><span class="mut">'+esc(r.mandatory_questions_urdu)+'</span>';
   if(r.result==='age_required'){$('#gout').innerHTML='<div class="card alert-amber">⚠ '+esc(r.message_urdu)+'</div>';return}
   if(r.result==='referral'){$('#gout').innerHTML=`<div class="card" style="border:3px solid var(--red);background:#fef2f2">
    <h2 class="alert-red">🚨 ${T('ڈاکٹر / ہسپتال بھیجیں','Refer to Doctor / Hospital')}</h2>
    <p><b>${esc(r.message_urdu)}</b></p>
    <p>${esc(r.symptom_urdu)} · ${esc(r.specialty)}</p>
    <p class="alert-red">${esc(r.red_flags_urdu)}</p>
    <p class="mut">${esc(r.disclaimer_urdu)}</p></div>`;return}
   const brandsCache={};
   $('#gout').innerHTML='<h3>'+T('OTC اختیارات','OTC Options')+'</h3>'+
    (r.options.map(o=>{o.brands.forEach(b=>brandsCache[b.id]=b);return `<div class="card">
     <b>${o.choice_rank}. ${esc(o.generic)}</b> <span class="mut">${esc(o.otc_status)}</span>
     ${o.requires_pharmacist_confirm?'<span class="demo-badge">⚠ '+T('فارماسسٹ تصدیق لازم','Pharmacist confirm required')+'</span>':''}
     ${o.age_warning_urdu?'<br><span class="alert-amber">👶 '+esc(o.age_warning_urdu)+'</span>':''}
     ${o.form_by_age?'<br>'+T('عمر کے حساب سے قسم','Form by age')+': '+esc(o.form_by_age):''}
     ${o.do_not_give_urdu?'<br><span class="alert-red">⛔ '+T('کس کو نہیں دینی','Do not give')+': '+esc(o.do_not_give_urdu)+'</span>':''}
     ${o.side_effects_urdu?'<br><span class="mut">'+T('عام مضر اثرات','Common side effects')+': '+esc(o.side_effects_urdu)+'</span>':''}
     ${o.label_dosage_note?'<br>🏷 '+esc(o.label_dosage_note):''}
     ${o.non_drug_advice_urdu?'<br>💧 '+esc(o.non_drug_advice_urdu):''}
     <br><span class="mut">${T('ماخذ','Source')}: ${esc(o.source_name)} · ${esc(o.verification_status)}</span>
     ${o.brands.length?o.brands.map(b=>brandRow(o,b)).join('')
      :'<p class="mut">'+T('فہرست میں اس جینرک کی برانڈ نہیں ملی','No brand of this generic in catalogue')+'</p>'}
     </div>`}).join('')||'<p>'+T('کوئی OTC اختیار نہیں — فارماسسٹ/ڈاکٹر سے مشورہ','No OTC option — consult pharmacist/doctor')+'</p>')+
    (r.blocked.length?'<h3 class="alert-red">⛔ '+T('بند — وجہ دیکھیں','Blocked — see reason')+'</h3>'+
     r.blocked.map(o=>`<div class="card" style="opacity:.75"><b>${esc(o.generic)}</b>
      <br><span class="alert-red">${esc(o.blocked_reason_urdu)}</span></div>`).join(''):'')+
    '<p class="mut">'+esc(r.disclaimer_urdu)+'</p>';
   document.querySelectorAll('[data-gadd]').forEach(btn=>btn.onclick=async()=>{
    const generic=btn.dataset.generic;
    if(btn.dataset.verify==='1'&&!confirmed[generic]){
     try{const c=await post('/api/guidance-confirm',{staff_id:+$('#gpharm').value,
       pin:$('#gpin').value,symptom_id:sid,generic});
      confirmed[generic]=c.confirmed_by;
      alert('✔ '+T('فارماسسٹ تصدیق ہو گئی','Pharmacist confirmed')+': '+c.confirmed_by)}
     catch(e){alert('⚠ '+T('یہ Verify دوائی ہے — فارماسسٹ تصدیق لازم ہے۔ اوپر فارماسسٹ PIN درج کریں۔','Verify medicine — pharmacist confirmation required. Enter pharmacist PIN above.')+'\n'+errMsg(e));return}}
    const b=brandsCache[btn.dataset.gadd];
    const chk=await post('/api/guidance-cart-check',{medicine_ids:[...cart.map(c=>c.id),b.id],
     fever_context:feverContext});
    if(chk.warnings.length&&!confirm('⚠ '+chk.warnings.map(w=>w.message_urdu).join('\n')+'\n'+T('پھر بھی شامل کریں؟','Add anyway?')))return;
    cart.push({...b,qty:1,mode:'strip'});
    if(confirm('✔ '+b.brand+' '+T('ٹوکری میں شامل ہو گئی۔ فروخت کاؤنٹر کھولیں؟','added to cart. Open Sale Counter?')))show('sale')});
  }catch(e){$('#gerr').textContent=errMsg(e)}};
 $('#gbtn').onclick=run;
 if(params.get('symptom')&&(params.get('age_months')||params.get('age_years')))await run()},

async diseases(){const params=new URLSearchParams(location.search);
 $('#main').innerHTML=`
 <div class="card"><h2>🦠 ${T('بیماری رہنمائی — پاکستان','Disease Guidance — Pakistan')}</h2>
 <p><span class="demo-badge">⚠ Specialist/Pharmacist review pending</span></p>
 <p class="alert-amber">${T('یہ رہنمائی فارماسسٹ کی نگرانی کے لیے ہے، ڈاکٹر کے مشورے کا متبادل نہیں۔ بیماری کا علاج اس سے تجویز نہیں ہوگا — صرف پہچان، ٹیسٹ رہنمائی، محفوظ OTC سپورٹ اور بروقت ریفرل۔','For pharmacist supervision, not a doctor substitute. Disease treatment is never suggested here — only recognition, test guidance, safe OTC support and timely referral.')}</p>
 <label>${T('بیماری تلاش — اردو / Roman / English','Search disease — Urdu / Roman / English')}
 <input id="dq" placeholder="ڈینگی / dengue / typhoid" value="${esc(params.get('q')||'')}"></label>
 <div id="dlist"></div></div>`;
 const card=d=>`<div class="card"><b>${esc(d.name_urdu)} · ${esc(d.name_english)}</b>
  <span class="mut">${esc(d.category)} · ${esc(d.specialty)}</span>
  ${d.requires_pharmacist_confirm?'<span class="demo-badge">⚠ '+T('فارماسسٹ تصدیق لازم','Pharmacist confirm required')+'</span>':''}
  <br>🔎 ${T('عام علامات','Common symptoms')}: ${esc(d.common_symptoms_urdu)}
  <br>🧪 ${T('تصدیقی ٹیسٹ','Confirmatory test')}: ${esc(d.confirmatory_test)}
  <br><span class="mut">⏱ ${esc(d.test_timing_note)}</span>
  <br>💧 ${T('کاؤنٹر پر محفوظ سپورٹ','Safe counter support')}: ${esc(d.counter_safe_support_urdu)}
  <br><span class="alert-red">⛔ ${T('کیا بالکل نہیں دینا','Do not give')}: ${esc(d.do_not_give_urdu)}</span>
  <br><span class="alert-red">🚨 ${esc(d.red_flags_urdu)}</span>
  <br>👨‍⚕️ ${T('کس کو بھیجیں','Refer to')}: ${esc(d.specialist_referral)}
   <span class="mut">(${esc(d.referral_urgency)})</span>
  ${d.high_risk_groups_urdu?'<br><span class="alert-amber">👶 '+T('زیادہ خطرہ','High risk')+': '+esc(d.high_risk_groups_urdu)+'</span>':''}
  ${d.season_region_urdu?'<br><span class="mut">🌦 '+esc(d.season_region_urdu)+'</span>':''}
  <br><span class="mut">${T('ماخذ','Source')}: ${esc(d.source_name)} · ${esc(d.verification_status)}</span></div>`;
 const load=async()=>{const r=await api('/api/guidance-diseases?q='+encodeURIComponent($('#dq').value));
  $('#dlist').innerHTML='<p class="mut"><bdi>'+r.diseases.length+'</bdi> / <bdi>'+r.counts.diseases+'</bdi> '
   +T('بیماریاں','diseases')+'</p>'+(r.diseases.map(card).join('')
   ||'<p>'+T('بیماری نہیں ملی','Disease not found')+'</p>')};
 $('#dq').oninput=load;await load()},

async lab(){const params=new URLSearchParams(location.search);
 const r=await api('/api/guidance-lab');
 const panels=[...new Set(r.tests.map(t=>t.panel))];
 $('#main').innerHTML=`
 <div class="card"><h2>🧪 ${T('لیب رپورٹ رہنمائی','Lab Report Guidance')}</h2>
 <p><span class="demo-badge">⚠ Specialist/Pharmacist review pending</span></p>
 <p class="alert-amber">${T('یہ رہنمائی فارماسسٹ کی نگرانی کے لیے ہے، ڈاکٹر کے مشورے کا متبادل نہیں۔ لیب رپورٹ دیکھ کر نسخے والی دوائی شروع/بند/تبدیل نہیں کی جائے گی۔','For pharmacist supervision, not a doctor substitute. Prescription medicines are never started/stopped/changed from a lab report here.')}</p>
 <div class="row"><div><label>${T('ٹیسٹ پینل','Test panel')}<select id="lpanel">
 ${panels.map(pn=>`<option ${params.get('panel')===pn?'selected':''}>${esc(pn)}</option>`).join('')}</select></label></div>
 <div><label>${T('ٹیسٹ / value','Test / value')}<select id="ltest"></select></label></div></div>
 <div class="row">
 <div><label>${T('رپورٹ کی value','Report value')} *<input id="lvalue" type="number" step="any" dir="ltr" value="${esc(params.get('value')||'')}"></label></div>
 <div><label>Unit<input id="lunit" dir="ltr"></label></div>
 <div><label>${T('رپورٹ پر چھپی range — کم','Printed range — low')}<input id="llow" type="number" step="any" dir="ltr" value="${esc(params.get('low')||'')}"></label></div>
 <div><label>${T('رپورٹ پر چھپی range — زیادہ','Printed range — high')}<input id="lhigh" type="number" step="any" dir="ltr" value="${esc(params.get('high')||'')}"></label></div></div>
 <p class="mut">${T('Range رپورٹ پر چھپی ہوئی ہی درج کریں — ہر لیب کی range الگ ہوتی ہے، سسٹم اپنی range نہیں بناتا۔ Range نہ ہو تو رنگ نہیں لگے گا۔','Enter the range printed on the report — every lab differs, the system never invents a range. No range, no colour.')}</p>
 <p id="lerr" class="alert-red" role="alert"></p>
 <button class="big primary" id="lbtn" style="width:100%">${T('رہنمائی دیکھیں','See Guidance')} ✔</button>
 <div id="lout"></div></div>`;
 const fillTests=()=>{const pn=$('#lpanel').value;
  const list=r.tests.filter(t=>t.panel===pn);
  $('#ltest').innerHTML=list.map(t=>`<option value="${t.test_id}" ${params.get('test')===t.test_id?'selected':''}>
   ${esc(t.analyte_urdu)} · ${esc(t.analyte_english)}</option>`).join('');
  const cur=list.find(t=>t.test_id===$('#ltest').value)||list[0];
  if(cur)$('#lunit').value=cur.unit_options.split(' ')[0]};
 $('#lpanel').onchange=fillTests;
 if(params.get('test')){const t=r.tests.find(x=>x.test_id===params.get('test'));
  if(t)$('#lpanel').value=t.panel}
 fillTests();
 $('#ltest').onchange=()=>{const t=r.tests.find(x=>x.test_id===$('#ltest').value);
  if(t)$('#lunit').value=t.unit_options.split(' ')[0]};
 const run=async()=>{try{const o=await post('/api/guidance-lab-evaluate',{
    test_id:$('#ltest').value,value:$('#lvalue').value,
    range_low:$('#llow').value||null,range_high:$('#lhigh').value||null,
    unit:$('#lunit').value});
   $('#lerr').textContent='';
   const style={red:'border:3px solid var(--red);background:#fef2f2',
    yellow:'border:3px solid var(--amber);background:#fffbeb',
    green:'border:3px solid var(--teal2);background:#ecfdf5',
    no_range:'border:3px solid #999;background:#f9fafb'}[o.result];
   const head={red:'🔴 '+T('لال — فوری ڈاکٹر / ہسپتال','RED — Doctor / Hospital Now'),
    yellow:'🟡 '+T('پیلا — ڈاکٹر کو دکھائیں','YELLOW — Show to Doctor'),
    green:'🟢 '+T('سبز — range کے اندر','GREEN — Within Range'),
    no_range:'⚪ '+T('رنگ نہیں — range درج نہیں','No Colour — Range Not Entered')}[o.result];
   const summary=`${o.panel} — ${o.analyte_urdu} (${o.analyte_english}): ${o.value} ${o.unit}\n${head}\n${o.message_urdu}\n${o.explanation_urdu}\n${o.disclaimer_urdu}`;
   $('#lout').innerHTML=`<div class="card" style="${style}"><h2>${head}</h2>
    <p><b>${esc(o.panel)} — ${esc(o.analyte_urdu)} (${esc(o.analyte_english)})</b>:
    <bdi dir="ltr">${o.value} ${esc(o.unit)}</bdi>
    ${o.range_low!==null&&o.range_low!==''?' · Range <bdi dir="ltr">'+esc(o.range_low)+'–'+esc(o.range_high)+'</bdi>':''}</p>
    <p><b>${esc(o.message_urdu)}</b></p>
    <p>ℹ ${esc(o.explanation_urdu)}</p>
    ${o.result!=='red'&&o.otc_supportive_urdu?'<p>💧 '+esc(o.otc_supportive_urdu)+'</p>':''}
    ${o.repeat_test_note_urdu?'<p class="mut">↻ '+esc(o.repeat_test_note_urdu)+'</p>':''}
    ${o.age_sex_note_urdu?'<p class="mut">👶 '+esc(o.age_sex_note_urdu)+'</p>':''}
    ${o.fever_note_urdu?'<p class="alert-amber">🌡 '+esc(o.fever_note_urdu)+'</p>':''}
    <p class="mut">${T('ماخذ','Source')}: ${esc(o.source_name)} · ${esc(o.verification_status)} · ${esc(o.specialty)}</p>
    <p class="mut">${esc(o.disclaimer_urdu)}</p>
    <button class="big" id="lprint">🖨 ${T('اردو خلاصہ پرنٹ','Print Urdu Summary')}</button></div>`;
   $('#lprint').onclick=()=>{$('#print-area').innerHTML='<pre style="font-family:sans-serif;white-space:pre-wrap;max-width:80mm">'+esc(summary)+'</pre>';window.print()};
  }catch(e){$('#lerr').textContent=errMsg(e)}};
 $('#lbtn').onclick=run;
 if(params.get('test')&&params.get('value'))await run()},


async receive(){const p=await api('/api/parties');$('#main').innerHTML=`
 <div class="card"><h2>${T('مال وصولی','Goods Receive')}</h2>
 <label>${T('دوائی تلاش — برانڈ / جینرک','Search medicine — brand / generic')}<input id="rq2" placeholder="Panadol"></label>
 <div id="rpick"></div>
 <p><b id="rchosen">${T('کوئی دوائی منتخب نہیں','No medicine selected')}</b></p>
 <input type="hidden" id="rm">
 <div class="row"><div><label>Batch No<input id="rbatch" dir="ltr"></label></div>
 <div><label>Expiry<input id="rexp" type="date" dir="ltr"></label></div>
 <div><label>${T('مقدار (یونٹ)','Qty (units)')}<input id="rqty" type="number" dir="ltr"></label></div>
 <div><label>TP ${T('فی یونٹ','per unit Rs')}<input id="rtp" type="number" step="0.01" dir="ltr" placeholder="Trade Price"></label></div>
 <div><label>${T('رعایت %','Discount %')}<input id="rdisc" type="number" step="0.01" value="0" dir="ltr"></label></div>
 <div><label>${T('بونس مقدار (مفت)','Bonus qty (free)')}<input id="rbonus" type="number" value="0" dir="ltr"></label></div>
 <div><label>${T('دیگر خرچ','Other cost Rs')}<input id="rother" type="number" step="0.01" value="0" dir="ltr"></label></div>
 <div><label>${T('اسکیم نوٹ','Scheme note')}<input id="rscheme" placeholder="10+1"></label></div>
 <div><label>${T('سپلائر','Supplier')}<select id="rsup"><option value="">—</option>
 ${p.suppliers.map(s=>`<option value="${s.id}">${esc(s.name)}</option>`).join('')}</select></label></div></div>
 <p class="mut">${T('مثال: 100 یونٹ TP Rs 10، رعایت 10%، بونس 10 (10+1) = قابل ادائیگی Rs 900، کل 110 یونٹ، landed cost Rs 8.18/یونٹ۔ بونس مفت ہے، سپلائر کھاتے میں نہیں جاتا۔','Example: 100 units TP Rs 10, 10% discount, bonus 10 (10+1) = payable Rs 900, total 110 units, landed cost Rs 8.18/unit. Bonus is free, not in supplier khata.')}</p>
 <p id="rpreview" role="status"></p>
 <p id="rmsg" role="status"></p>
 <button class="big primary" id="rbtn">${T('وصول کریں','Receive')} ⏎</button></div>
 <div class="card"><h3>${T('حالیہ خریداری','Recent purchases')}</h3><div id="purch"></div></div>
 <div class="card"><h3>${T('ایکسپائری کلیم لسٹ (ڈسٹری بیوٹر)','Expiry claim list (distributor)')}</h3><div id="claims"></div></div>`;
 const pick=async()=>{const list=await api('/api/search?q='+encodeURIComponent($('#rq2').value));
  $('#rpick').innerHTML=list.slice(0,8).map(m=>`<div class="row" style="align-items:center;border-bottom:1px solid var(--line);padding:6px 0">
   <div><b>${esc(m.brand)}</b> <span class="mut">${esc(m.generic)} · ${esc(m.company)}${m.pack_label?' · '+esc(m.pack_label):''}</span></div>
   <button class="big" data-pick="${m.id}" data-name="${esc(m.brand)}">${T('منتخب','Select')}</button></div>`).join('');
  document.querySelectorAll('[data-pick]').forEach(b=>b.onclick=()=>{$('#rm').value=b.dataset.pick;
   $('#rchosen').textContent='✔ '+b.dataset.name;beep();$('#rbatch').focus()})};
 let rTimer=null;
 $('#rq2').addEventListener('input',()=>{clearTimeout(rTimer);rTimer=setTimeout(pick,100)});
 $('#rq2').addEventListener('keydown',async e=>{if(e.key==='Enter'){e.preventDefault();
  await pick();const b=document.querySelector('[data-pick]');
  if(b)b.click();else beep('error')}});
 const chain=['rbatch','rexp','rqty','rtp','rdisc','rbonus','rother','rscheme','rsup'];
 chain.forEach((id,idx)=>{const el=document.getElementById(id);
  el.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();
   const nxt=chain[idx+1];if(nxt)document.getElementById(nxt).focus();
   else $('#rbtn').click()}})});
 const rpreview=()=>{const qty=+$('#rqty').value||0,tp=+$('#rtp').value||0,
   disc=+$('#rdisc').value||0,bonus=+$('#rbonus').value||0,other=+$('#rother').value||0;
  if(qty>0&&tp>0){const payable=qty*tp*(1-disc/100)+other;
   $('#rpreview').innerHTML=T('قابل ادائیگی (اندازہ)','Payable (estimate)')+': <b>'+rs(payable)
    +'</b> · Landed '+rs(payable/Math.max(qty+bonus,1))+'/'+T('یونٹ','unit')}
  else $('#rpreview').textContent=''};
 ['rqty','rtp','rdisc','rbonus','rother'].forEach(id=>
  document.getElementById(id).addEventListener('input',rpreview));
 pick();$('#rq2').focus();
 const loadPurch=async()=>{const rows=await api('/api/purchases');const cl=await api('/api/expiry-claims');
  $('#purch').innerHTML='<table><tr><th>'+T('دوائی','Medicine')+'</th><th>'+T('سپلائر','Supplier')+'</th><th>'+T('خریدی+بونس','Bought+Bonus')+'</th><th>TP</th><th>'+T('رعایت','Discount')+'</th><th>'+T('قابل ادائیگی','Payable')+'</th><th>Landed</th></tr>'+
   rows.slice(0,15).map(g=>`<tr><td><b>${esc(g.brand)}</b> <span class="mut">${esc(g.scheme_note||'')}</span></td><td>${esc(g.supplier_name||'—')}</td>
   <td><bdi>${g.purchased_qty||g.qty_units}+${g.bonus_qty||0}</bdi></td><td>${rs(g.tp_per_unit||g.cost_per_unit)}</td>
   <td><bdi>${g.discount_pct||0}%</bdi></td><td>${rs(g.payable||g.qty_units*g.cost_per_unit)}</td><td>${rs(g.landed_cost_per_unit||g.cost_per_unit)}</td></tr>`).join('')+'</table>';
  $('#claims').innerHTML='<p>'+T('کل کلیم قیمت','Total claim value')+': <b>'+rs(cl.total_claim_value)+'</b> ('+cl.within_days+' '+T('دن کے اندر expire','days expiry')+')</p>'+
   cl.by_supplier.map(x=>`<div>${esc(x.supplier)} — <bdi>${x.batches}</bdi> batch · <bdi>${x.qty}</bdi> ${T('یونٹ','units')} · ${rs(x.claim_value)}</div>`).join('')+
   '<table><tr><th>'+T('دوائی','Medicine')+'</th><th>Batch</th><th>Expiry</th><th>'+T('سپلائر','Supplier')+'</th><th>'+T('مقدار','Qty')+'</th><th>'+T('کلیم','Claim')+'</th></tr>'+
   cl.rows.slice(0,20).map(b=>`<tr><td>${esc(b.brand)}</td><td><bdi dir="ltr">${esc(b.batch_no)}</bdi></td><td><bdi dir="ltr">${b.expiry_date}</bdi> (<bdi>${b.days_left}</bdi>)</td><td>${esc(b.supplier_name||'—')}</td><td><bdi>${b.qty_units}</bdi></td><td>${rs(b.claim_value)}</td></tr>`).join('')+'</table>'};
 loadPurch();
 $('#rbtn').onclick=async()=>{if(!$('#rm').value){$('#rmsg').textContent=T('پہلے دوائی منتخب کریں','Select a medicine first');return}
  try{const r=await post('/api/receive',{medicine_id:+$('#rm').value,batch_no:$('#rbatch').value,
  expiry_date:$('#rexp').value,qty_units:+$('#rqty').value,cost_per_unit:+$('#rtp').value||0,
  tp_per_unit:+$('#rtp').value||null,discount_pct:+$('#rdisc').value||0,
  bonus_qty:+$('#rbonus').value||0,other_cost:+$('#rother').value||0,
  scheme_note:$('#rscheme').value,supplier_id:$('#rsup').value||null});
  const g=r.receipt;$('#rmsg').innerHTML='✔ '+T('محفوظ','Saved')+' · '+T('خریدی','Bought')+' <bdi>'+g.purchased_qty+'</bdi> + '+T('بونس','bonus')+' <bdi>'+g.bonus_qty+'</bdi> · '+T('قابل ادائیگی','Payable')+' '+rs(g.payable)+' · Landed cost '+rs(g.landed_cost_per_unit)+'/'+T('یونٹ','unit');
  beep('ok');['rbatch','rqty','rtp','rscheme'].forEach(id=>document.getElementById(id).value='');
  $('#rdisc').value=0;$('#rbonus').value=0;$('#rother').value=0;rpreview();loadPurch();
  $('#rq2').focus();$('#rq2').select()}
  catch(e){$('#rmsg').textContent=errMsg(e);beep('error')}}},

async import(){const params=new URLSearchParams(location.search);
 const DEMO_CSV=['Medicine Name,Salt,Company,Pack Size,Qty,Exp Date,TP,MRP,Batch',
 'DEMO Panadol Extra,Paracetamol + Caffeine,DEMO Company,10x10s,50,06/2027,450,600,DEMO-IMP-1',
 'DEMO Nayi Dawa 250mg,DEMO Salt,DEMO Company,2x6s,20,2027-12-31,120,180,DEMO-IMP-2',
 'DEMO Expire Shuda,DEMO Salt,DEMO Company,10s,5,01/2020,50,80,DEMO-IMP-3',
 ',DEMO Salt,DEMO Company,10s,5,06/2027,50,80,DEMO-IMP-4'].join('\n');
 $('#main').innerHTML=`
 <div class="card"><h2>${T('اسٹاک لسٹ درآمد (Excel / CSV)','Stock List Import (Excel / CSV)')}</h2>
 <p class="mut">${T('دکان کی اپنی اسٹاک لسٹ ڈالیں — کالم خود پہچانے جائیں گے، پہلے جائزہ (preview) آئے گا، غلطیاں نظر آئیں گی، پھر درآمد ہوگی۔ فہرست میں پہلے سے موجود دوائی duplicate نہیں بنے گی۔','Load your shop stock list — columns are auto-detected, you see a preview with errors first, then import. Medicines already in the catalogue will not be duplicated.')}</p>
 <div class="row"><div><label>${T('فائل چنیں (.csv / .xlsx)','Choose file (.csv / .xlsx)')}<input id="impFile" type="file" accept=".csv,.tsv,.txt,.xlsx"></label></div>
 <div><label>${T('مقدار کس میں ہے؟','Qty is in')}<select id="impQtyMode">
  <option value="pack">${T('پیکٹ','Packs')}</option><option value="unit">${T('گولی/یونٹ','Units')}</option></select></label></div>
 <div><label>TP ${T('کس کا ہے؟','is per')}<select id="impTpMode">
  <option value="pack">${T('پیکٹ','Pack')}</option><option value="unit">${T('یونٹ','Unit')}</option></select></label></div>
 <div><label>${T('سپلائر نام (اختیاری)','Supplier name (optional)')}<input id="impSupplier"></label></div></div>
 <label>${T('یا CSV یہاں چسپاں کریں','Or paste CSV here')}<textarea id="impText" rows="5" dir="ltr" placeholder="Medicine Name,Salt,Company,Pack Size,Qty,Exp Date,TP,MRP"></textarea></label>
 <label><input type="checkbox" id="impConfirm" style="width:auto;min-height:auto"> ✔ ${T('میں تصدیق کرتا ہوں کہ اس لسٹ کی MRP قیمتیں اصل ہیں — بل بنانا کھول دیں','I confirm the MRP prices in this list are real — allow billing at these prices')}</label>
 <p class="alert-amber">⚠ ${T('یہ نہ چنیں تو قیمت تصدیق باقی رہے گی اور بل نہیں بنے گا (حفاظت)۔','If unticked, prices stay unverified and billing stays blocked (safety).')}</p>
 <p id="impMsg" role="status"></p>
 <button class="big primary" id="impPreviewBtn">👁 ${T('جائزہ دیکھیں','Preview')}</button>
 <div id="impMap"></div><div id="impOut"></div></div>`;
 let payload={filename:'',content_text:'',content_b64:''};
 const FIELD_LABEL={brand:T('برانڈ','Brand'),generic:T('جینرک/سالٹ','Generic/Salt'),
  strength:T('طاقت','Strength'),dosage_form:T('قسم','Form'),company:T('کمپنی','Company'),
  pack:T('پیک سائز','Pack size'),qty:T('مقدار','Qty'),expiry:'Expiry',tp:'TP',mrp:'MRP',
  batch:'Batch',barcode:'Barcode'};
 const ERR={brand_missing:T('برانڈ نام غائب','Brand missing'),qty_negative:T('مقدار منفی','Qty negative'),
  expiry_missing_or_invalid:T('ایکسپائری غائب/غلط','Expiry missing/invalid'),
  expiry_passed:T('ایکسپائری گزر چکی','Already expired'),
  duplicate_row_in_file:T('فائل میں duplicate قطار','Duplicate row in file'),
  tp_missing_cost_zero:T('TP غائب — لاگت صفر رہے گی','TP missing — cost will be zero'),
  mrp_missing_price_verify:T('MRP غائب — قیمت تصدیق لازم','MRP missing — price verify needed'),
  generic_missing:T('جینرک غائب','Generic missing'),
  catalogue_match_ambiguous:T('فہرست میں ایک سے زیادہ ملتی دوائیاں — جانچ لیں','Multiple catalogue matches — please check')};
 const readPayload=async()=>{const f=$('#impFile').files[0];
  if(f){payload.filename=f.name;
   if(f.name.toLowerCase().endsWith('.xlsx')){
    const buf=new Uint8Array(await f.arrayBuffer());let bin='';
    buf.forEach(b=>bin+=String.fromCharCode(b));
    payload.content_b64=btoa(bin);payload.content_text='';}
   else{payload.content_text=await f.text();payload.content_b64='';}}
  else{payload={filename:'pasted.csv',content_text:$('#impText').value,content_b64:''}}
  return payload};
 const opts=()=>({qty_mode:$('#impQtyMode').value,tp_mode:$('#impTpMode').value});
 const drawPreview=p=>{const s=p.summary;
  $('#impMap').innerHTML='<h3>'+T('کالم ملاپ','Column mapping')+'</h3><div class="grid">'+
   p.fields.map(f=>`<div><label>${FIELD_LABEL[f]||f}<select data-map="${f}">
    <option value="">— ${T('نہیں','none')} —</option>
    ${p.headers.map(h=>`<option value="${esc(h)}" ${p.mapping[f]===h?'selected':''}>${esc(h)}</option>`).join('')}
    </select></label></div>`).join('')+'</div>'+
   '<button class="big" id="impRemap">↻ '+T('ملاپ بدل کر دوبارہ جائزہ','Re-preview with this mapping')+'</button>';
  $('#impOut').innerHTML=`
   <h3>${T('جائزہ','Preview')}</h3>
   <p>${T('کل قطاریں','Total rows')} <bdi><b>${s.total_rows}</b></bdi> ·
   ✔ ${T('ٹھیک','OK')} <bdi><b>${s.ok_rows}</b></bdi> ·
   ✖ ${T('غلطی والی','With errors')} <bdi><b>${s.error_rows}</b></bdi> ·
   ${T('فہرست سے ملیں','Matched catalogue')} <bdi><b>${s.matched_catalogue}</b></bdi> ·
   ${T('نئی دوائیاں','New medicines')} <bdi><b>${s.new_medicines}</b></bdi></p>
   <table><tr><th>#</th><th>${T('دوائی','Medicine')}</th><th>${T('مقدار','Qty')}</th><th>Expiry</th>
   <th>TP</th><th>MRP</th><th>${T('حالت','Status')}</th></tr>
   ${p.rows.slice(0,50).map(r=>`<tr>
    <td><bdi>${r.line}</bdi></td>
    <td><b>${esc(r.data.brand||'—')}</b> <span class="mut">${esc(r.generic)}${r.strength?' '+esc(r.strength):''} · ${esc(r.data.company)}</span>
    ${r.match?'<br><span class="mut">✔ '+T('فہرست میں موجود','In catalogue')+': '+esc(r.match.brand)+'</span>'
             :'<br><span class="mut">✨ '+T('نئی دوائی بنے گی','Will be new')+'</span>'}</td>
    <td><bdi>${r.qty}</bdi></td><td><bdi dir="ltr">${r.expiry_iso||esc(r.data.expiry)||'—'}</bdi></td>
    <td>${rs(r.tp)}</td><td>${rs(r.mrp)}</td>
    <td>${r.errors.map(e=>'<div class="alert-red">✖ '+esc(ERR[e]||e)+'</div>').join('')}
        ${r.warnings.map(e=>'<div class="alert-amber">⚠ '+esc(ERR[e]||e)+'</div>').join('')}
        ${!r.errors.length&&!r.warnings.length?'✔':''}</td></tr>`).join('')}</table>
   ${p.rows.length>50?'<p class="mut">'+T('پہلی 50 قطاریں دکھائی ہیں','First 50 rows shown')+'</p>':''}
   <p id="impDone" role="status"></p>
   <button class="big primary" id="impCommitBtn" ${s.ok_rows?'':'disabled style="opacity:.45"'}>⬇ ${T('درآمد کریں','Import now')} (${s.ok_rows})</button>`;
  $('#impRemap').onclick=()=>preview(true);
  $('#impCommitBtn').onclick=async()=>{try{
    const mapping={};document.querySelectorAll('[data-map]').forEach(sel=>mapping[sel.dataset.map]=sel.value);
    const r=await post('/api/import-commit',{...payload,...opts(),mapping,
     supplier_name:$('#impSupplier').value,confirm_prices:$('#impConfirm').checked});
    $('#impDone').innerHTML='✔ <b>'+T('درآمد مکمل','Import done')+'</b>: '+
     T('قطاریں','rows')+' <bdi>'+r.imported_rows+'</bdi> · '+
     T('نئی دوائیاں','new medicines')+' <bdi>'+r.new_medicines+'</bdi> · '+
     T('فہرست سے ملیں','matched')+' <bdi>'+r.matched_catalogue+'</bdi> · '+
     'Batch <bdi>'+r.batches_created+'</bdi> · '+
     T('اسٹاک یونٹ','stock units')+' <bdi>'+r.stock_units_added+'</bdi> · '+
     T('چھوڑی گئیں (غلطی)','skipped errors')+' <bdi>'+r.skipped_error_rows+'</bdi> · '+
     T('پہلے سے درآمد شدہ','already imported')+' <bdi>'+r.skipped_already_imported+'</bdi> · '+
     T('قیمتیں تصدیق شدہ','prices verified')+' <bdi>'+r.prices_verified+'</bdi>';
   }catch(e){$('#impMsg').textContent=errMsg(e)}}};
 const preview=async(useMap)=>{try{await readPayload();
   let mapping=null;
   if(useMap){mapping={};document.querySelectorAll('[data-map]').forEach(sel=>mapping[sel.dataset.map]=sel.value)}
   const p=await post('/api/import-preview',{...payload,...opts(),mapping});
   $('#impMsg').textContent='';drawPreview(p);
  }catch(e){$('#impMsg').textContent=errMsg(e)}};
 $('#impPreviewBtn').onclick=()=>preview(false);
 if(params.get('demo')){$('#impText').value=DEMO_CSV;await preview(false)}},


async prescription(){const list=await api('/api/prescriptions');$('#main').innerHTML=`
 <div class="card"><h2>${T('نسخہ ریکارڈ','Prescription Record')}</h2>
 <div class="row"><div><label>${T('مریض/کسٹمر','Patient')}<input id="pp"></label></div>
 <div><label>${T('ڈاکٹر','Doctor')}<input id="pd"></label></div>
 <div><label>${T('تاریخ','Date')}<input id="pdate" type="date" dir="ltr"></label></div></div>
 <label>${T('نوٹ / تصویر کا راستہ','Notes / photo path')}<input id="pnotes"></label>
 <button class="big primary" id="pbtn">${T('محفوظ کریں','Save')}</button></div>
 <div class="card"><table><tr><th>#</th><th>${T('مریض','Patient')}</th><th>${T('ڈاکٹر','Doctor')}</th><th>${T('تاریخ','Date')}</th><th>${T('نوٹ','Notes')}</th></tr>
 ${list.map(r=>`<tr><td><bdi>${r.id}</bdi></td><td>${esc(r.customer_name)}</td><td>${esc(r.doctor_name)}</td>
 <td><bdi dir="ltr">${r.rx_date}</bdi></td><td>${esc(r.notes)}</td></tr>`).join('')}</table></div>`;
 $('#pbtn').onclick=async()=>{await post('/api/prescription',{customer_name:$('#pp').value,doctor_name:$('#pd').value,
  rx_date:$('#pdate').value||null,notes:$('#pnotes').value});show('prescription')}},

async controlled(){const list=await api('/api/controlled');$('#main').innerHTML=`
 <div class="card"><h2>${T('کنٹرولڈ دوائی رجسٹر','Controlled Medicine Register')}</h2>
 <p class="mut">${T('کنٹرولڈ دوائی کی ہر فروخت خودکار یہاں درج ہوتی ہے','Every controlled sale is auto-entered here')}</p>
 <table><tr><th>${T('وقت','Time')}</th><th>${T('دوائی','Medicine')}</th><th>Batch</th><th>${T('مقدار','Qty')}</th>
 <th>${T('مریض','Patient')}</th><th>${T('ڈاکٹر','Doctor')}</th><th>${T('عملہ','Staff')}</th><th>Bill</th></tr>
 ${list.map(r=>`<tr><td><bdi dir="ltr">${r.created_at}</bdi></td><td>${esc(r.brand)}</td><td><bdi dir="ltr">${esc(r.batch_no)}</bdi></td>
 <td><bdi>${r.qty_units}</bdi></td><td>${esc(r.patient_name)}</td><td>${esc(r.doctor_name)}</td>
 <td>${esc(r.staff_name||'')}</td><td><bdi>${r.sale_id}</bdi></td></tr>`).join('')||'<tr><td colspan="8">—</td></tr>'}</table></div>`},

async khata(){const p=await api('/api/parties');
 const tbl=(rows,type)=>`<table><tr><th>${T('نام','Name')}</th><th>Phone</th><th>${T('بقیہ','Balance')}</th><th></th></tr>
 ${rows.map(r=>`<tr data-krow="${type}:${r.id}" data-kname="${esc((r.name+' '+(r.phone||'')).toLowerCase())}">
 <td>${esc(r.name)}</td><td><bdi dir="ltr">${esc(r.phone||'')}</bdi></td>
 <td class="${r.balance>0?'alert-amber':''}">${rs(r.balance)}</td>
 <td><button class="big" data-k="${type}:${r.id}" data-klabel="${esc(r.name)}">${T('اندراج','Entry')}</button></td></tr>`).join('')}</table>`;
 $('#main').innerHTML=`<div class="card"><h2>${T('کھاتہ / ادھار','Khata (Udhaar)')}</h2>
 <label>${T('نام یا فون تلاش — Enter = پہلا منتخب','Search name or phone — Enter selects first')}
 <input id="kq" placeholder="Ahmed / 0300"></label>
 <div class="row" style="align-items:end">
 <div><label>${T('منتخب','Selected')}<input id="ksel" readonly value="—"></label></div>
 <div><label>${T('رقم Rs (وصولی/ادائیگی)','Amount Rs (received/paid)')}<input id="kamt" type="number" dir="ltr"></label></div>
 <div><label>${T('نوٹ','Note')}<input id="knote" value="Payment"></label></div>
 <button class="big primary" id="ksave" style="flex:0 0 auto">${T('اندراج محفوظ','Save Entry')} ⏎</button></div>
 <p id="kmsg" role="status"></p></div>
 <div class="card"><h2>${T('کسٹمر ادھار کھاتہ','Customer Udhaar Khata')}</h2>${tbl(p.customers,'customer')}</div>
 <div class="card"><h2>${T('سپلائر کھاتہ','Supplier Khata')}</h2>${tbl(p.suppliers,'supplier')}</div>
 <div class="card"><h3>${T('نیا کسٹمر/سپلائر','New Customer/Supplier')}</h3><div class="row">
 <div><label>${T('قسم','Type')}<select id="kt"><option value="customer">${T('کسٹمر','Customer')}</option>
 <option value="supplier">${T('سپلائر','Supplier')}</option></select></label></div>
 <div><label>${T('نام','Name')}<input id="kname"></label></div>
 <div><label>Phone<input id="kphone" dir="ltr"></label></div></div>
 <button class="big primary" id="kadd">${T('شامل کریں','Add')} ⏎</button></div>`;
 let kSelected=null;
 const selectParty=(type,id,label)=>{kSelected={type,id};
  $('#ksel').value=label;
  document.querySelectorAll('[data-krow]').forEach(r=>
   r.classList.toggle('khata-sel',r.dataset.krow===type+':'+id));
  $('#kamt').focus();$('#kamt').select()};
 document.querySelectorAll('[data-k]').forEach(b=>b.onclick=()=>{
  const[type,id]=b.dataset.k.split(':');selectParty(type,+id,b.dataset.klabel)});
 const kfilter=()=>{const q=$('#kq').value.trim().toLowerCase();
  document.querySelectorAll('[data-krow]').forEach(r=>
   r.style.display=(!q||r.dataset.kname.includes(q))?'':'none')};
 $('#kq').addEventListener('input',kfilter);
 $('#kq').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();
  const row=[...document.querySelectorAll('[data-krow]')].find(r=>r.style.display!=='none');
  if(row){const b=row.querySelector('[data-k]');b.click()}else beep('error')}});
 const ksave=async()=>{if(!kSelected){$('#kmsg').textContent=
    T('پہلے کسٹمر/سپلائر منتخب کریں','Select a customer/supplier first');
    beep('error');$('#kq').focus();return}
  try{const r=await post('/api/khata',{party_type:kSelected.type,party_id:kSelected.id,
    kind:'credit',amount:+$('#kamt').value||0,note:$('#knote').value||'Payment'});
   beep('ok');await show('khata');
   const m=document.querySelector('#kmsg');
   if(m)m.innerHTML='✔ '+T('اندراج ہو گیا — نیا بقیہ','Entry saved — new balance')+': <b>'+rs(r.balance)+'</b>';
   const kq=document.querySelector('#kq');if(kq)kq.focus();
  }catch(e){$('#kmsg').textContent=errMsg(e);beep('error')}};
 $('#ksave').onclick=ksave;
 $('#kamt').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();ksave()}});
 $('#knote').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();ksave()}});
 $('#kname').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();$('#kphone').focus()}});
 $('#kphone').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();$('#kadd').click()}});
 $('#kadd').onclick=async()=>{try{await post('/api/party',{party_type:$('#kt').value,name:$('#kname').value,phone:$('#kphone').value});
  beep('ok');await show('khata');const kq=document.querySelector('#kq');if(kq)kq.focus()}
  catch(e){$('#kmsg').textContent=errMsg(e);beep('error')}};
 $('#kq').focus()},

async reminders(){const rows=await api('/api/udhaar-reminders');$('#main').innerHTML=`
 <div class="card"><h2>${T('واٹس ایپ ادھار یاد دہانی','WhatsApp Udhaar Reminders')}</h2>
 <p class="mut">${T('پیغام تیار ہے — خودکار نہیں بھیجا جاتا، بٹن دبا کر خود بھیجیں۔','Messages are ready — nothing is auto-sent, tap to send yourself.')}</p>
 ${rows.length?rows.map(r=>`<div style="border-bottom:1px solid var(--line);padding:12px 0">
  <b>${esc(r.name)}</b> · <bdi dir="ltr">${esc(r.phone||'')}</bdi> · ${T('بقیہ','Balance')} <b>${rs(r.balance)}</b>
  · ${T('سب سے پرانا ادھار','Oldest udhaar')} <bdi>${r.days_old}</bdi> ${T('دن','days')}
  <label>${T('تیار پیغام','Ready message')}<textarea rows="3" readonly>${esc(r.message)}</textarea></label>
  <div class="row">${r.wa_link?`<a class="big primary" target="_blank" rel="noopener" style="text-decoration:none;text-align:center" href="${r.wa_link}">📲 WhatsApp ${T('بھیجیں','Send')}</a>`
   :'<span class="alert-amber">⚠ '+T('فون نمبر نہیں ہے','No phone number')+'</span>'}
  <button class="big" data-copy="${esc(r.message)}">${T('پیغام کاپی','Copy message')}</button></div></div>`).join('')
  :'<p>'+T('کوئی ادھار باقی نہیں','No udhaar pending')+' ✔</p>'}</div>`;
 document.querySelectorAll('[data-copy]').forEach(b=>b.onclick=()=>navigator.clipboard&&navigator.clipboard.writeText(b.dataset.copy))},

async fbr(){const d=await api('/api/fbr');const c=d.settings;$('#main').innerHTML=`
 <div class="card"><h2>${T('ایف بی آر انوائس قطار','FBR Invoice Queue')}</h2>
 <p>${T('حالت','Status')}: <b>${c.enabled?T('چالو','On')+' ('+esc(c.mode)+')':T('بند','Off')}</b> ·
 ${T('باقی','Pending')} <bdi><b>${d.counts.pending}</b></bdi> · ${T('بھیجی گئیں','Sent')} <bdi><b>${d.counts.sent}</b></bdi> ·
 ${T('ناکام','Failed')} <bdi><b>${d.counts.failed}</b></bdi></p>
 <p class="alert-amber">⚠ ${T('ابھی اصل FBR کو کچھ نہیں بھیجا جاتا۔ Mock میں MOCK نمبر بنتا ہے، Sandbox میں credentials کے بغیر قطار رکتی ہے۔','Nothing is sent to real FBR yet. Mock makes a MOCK number; Sandbox waits for credentials.')}</p>
 <button class="big primary" id="fbrGo">▶ ${T('قطار چلائیں','Process Queue')}</button>
 <p id="fbrOut" role="status"></p>
 <table><tr><th>Bill</th><th>${T('حالت','Status')}</th><th>Mode</th><th>FBR ${T('نمبر','Number')}</th><th>${T('کوششیں','Attempts')}</th><th>${T('نوٹ','Note')}</th></tr>
 ${d.queue.map(q=>`<tr><td><bdi>${q.sale_id}</bdi></td><td>${q.status==='sent'?'✔':q.status==='failed'?'✖':'⏳'} ${esc(q.status)}</td>
 <td>${esc(q.mode)}</td><td><bdi dir="ltr">${esc(q.fbr_invoice_no||'—')}</bdi></td><td><bdi>${q.attempts}</bdi></td>
 <td class="mut">${esc(q.last_error||'')}</td></tr>`).join('')||'<tr><td colspan="6">—</td></tr>'}</table></div>
 <div class="card"><h3>${T('ایف بی آر ترتیبات (صرف مالک)','FBR Settings (owner only)')}</h3>
 <label><input type="checkbox" id="fEnabled" style="width:auto;min-height:auto" ${c.enabled?'checked':''}> ${T('FBR قطار چالو','FBR queue on')}</label>
 <div class="row"><div><label>Mode<select id="fMode">
  <option value="off" ${c.mode==='off'?'selected':''}>${T('بند','Off')}</option>
  <option value="mock" ${c.mode==='mock'?'selected':''}>Mock (${T('ٹیسٹ، اصل نہیں','test only')})</option>
  <option value="sandbox" ${c.mode==='sandbox'?'selected':''}>Sandbox-ready</option></select></label></div>
 <div><label>${T('دکان کا نام','Shop name')}<input id="fShop" value="${esc(c.shop_name||'')}"></label></div>
 <div><label>NTN<input id="fNtn" dir="ltr" value="${esc(c.ntn||'')}"></label></div>
 <div><label>STRN<input id="fStrn" dir="ltr" value="${esc(c.strn||'')}"></label></div>
 <div><label>POS ID<input id="fPos" dir="ltr" value="${esc(c.pos_id||'')}"></label></div></div>
 <label>Token ${c.token_set?'('+T('محفوظ ہے','saved')+': <bdi dir="ltr">'+esc(c.token_masked)+'</bdi> — '+T('بدلنا ہو تو نیا لکھیں','write new to change')+')':''}
 <input id="fToken" type="password" dir="ltr" autocomplete="off" placeholder="••••••••"></label>
 <label><input type="checkbox" id="fTaxOn" style="width:auto;min-height:auto" ${c.tax_enabled?'checked':''}> ${T('ٹیکس/GST چالو','Tax/GST on')}</label>
 <label>${T('ٹیکس شرح % (مالک/ٹیکس مشیر بھرے گا)','Tax rate % (owner/tax advisor fills)')}
 <input id="fTax" type="number" step="0.01" dir="ltr" value="${c.tax_pct}"></label>
 <p id="fMsg" role="status"></p>
 <button class="big primary" id="fSave">${T('محفوظ کریں','Save')}</button></div>`;
 $('#fbrGo').onclick=async()=>{const r=await post('/api/fbr-process',{});
  $('#fbrOut').textContent='✔ '+T('بھیجی گئیں','Sent')+' '+r.sent+' · '+T('باقی','Pending')+' '+r.pending+(r.note?' · '+r.note:'');
  setTimeout(()=>show('fbr'),900)};
 $('#fSave').onclick=async()=>{try{await post('/api/fbr-settings',{enabled:$('#fEnabled').checked,
  mode:$('#fMode').value,shop_name:$('#fShop').value,ntn:$('#fNtn').value,strn:$('#fStrn').value,
  pos_id:$('#fPos').value,token:$('#fToken').value||null,tax_enabled:$('#fTaxOn').checked,
  tax_pct:+$('#fTax').value||0});$('#fMsg').textContent='✔ '+T('محفوظ ہو گیا','Saved');
  setTimeout(()=>show('fbr'),700)}catch(e){$('#fMsg').textContent=errMsg(e)}}},


async cash(){const params=new URLSearchParams(location.search);
 const day=params.get('date')||new Date().toISOString().slice(0,10);
 const d=await api('/api/day-cash?date='+encodeURIComponent(day));$('#main').innerHTML=`
 <div class="card"><h2>${T('روز کا کیش — دن بند (Z-Report)','Day Cash — Day Close (Z-Report)')}</h2>
 <div class="row" style="align-items:end">
 <div><label>${T('تاریخ','Date')}<input id="cdate" type="date" dir="ltr" value="${esc(d.date)}"></label></div>
 <button class="big primary" id="cgo" style="flex:0 0 auto">${T('دکھائیں','Show')} ⏎</button>
 <button class="big" id="cprint" style="flex:0 0 auto">🖨 ${T('Z-Report پرنٹ','Print Z-Report')} <kbd>F9</kbd></button></div>
 <div class="grid" style="margin-top:14px">
 <div><div>${T('بل','Bills')}</div><div class="kpi">${d.sales_count}</div></div>
 <div><div>${T('کل فروخت','Sales total')}</div><div class="kpi">${rs(d.sales_total)}</div></div>
 <div><div>${T('کیش دراز میں ہونا چاہیے','Cash should be in drawer')}</div><div class="kpi">${rs(d.cash_received)}</div></div>
 <div><div>${T('آج ادھار دیا','Udhaar given today')}</div><div class="kpi">${rs(d.udhaar_today)}</div></div>
 <div><div>${T('بقایا واپس دیا','Change given')}</div><div class="kpi">${rs(d.change_given)}</div></div>
 <div><div>${T('واپسی (refund)','Returns (refund)')}</div><div class="kpi">${rs(d.returns_total)} (${d.returns_count})</div></div>
 <div><div>${T('رعایت دی','Discount given')}</div><div class="kpi">${rs(d.discount_given)}</div></div></div>
 <h3>${T('آج کھاتہ اندراج','Khata today')}</h3>
 ${d.khata_today.map(k=>`<div>${esc(k.party_type)} · ${esc(k.kind)} · ${rs(k.amt)}</div>`).join('')||'<p class="mut">—</p>'}</div>`;
 const reload=()=>{const u=new URL(location.href);u.searchParams.set('date',$('#cdate').value);
  history.replaceState(null,'',u);show('cash')};
 $('#cgo').onclick=reload;
 $('#cdate').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();reload()}});
 const zprint=()=>{const lines=['Z-REPORT '+d.date,'Bills: '+d.sales_count,
   'Sales Total: Rs '+d.sales_total.toFixed(2),
   'Cash in Drawer: Rs '+d.cash_received.toFixed(2),
   'Udhaar Today: Rs '+d.udhaar_today.toFixed(2),
   'Change Given: Rs '+d.change_given.toFixed(2),
   'Returns: Rs '+d.returns_total.toFixed(2)+' ('+d.returns_count+')',
   'Discount: Rs '+d.discount_given.toFixed(2)];
  browserPrint(lines.join('\n'))};
 $('#cprint').onclick=zprint;
 document.onkeydown=e=>{if(!document.querySelector('#cdate'))return;
  if(e.key==='F9'){e.preventDefault();zprint()}};
 $('#cdate').focus()},

async reports(){const today=new Date().toISOString().slice(0,10);
 const monthAgo=new Date(Date.now()-29*864e5).toISOString().slice(0,10);
 $('#main').innerHTML=`<div class="card"><h2>${T('رپورٹس','Reports')}</h2><div class="row">
 <div><label>${T('سے','From')}<input id="rf" type="date" dir="ltr" value="${monthAgo}"></label></div>
 <div><label>${T('تک','To')}<input id="rt" type="date" dir="ltr" value="${today}"></label></div>
 <button class="big primary" id="rgo">${T('دکھائیں','Show')} ⏎</button></div>
 <div class="quick-cash" style="max-width:520px">
 <button type="button" data-range="0">${T('آج','Today')}</button>
 <button type="button" data-range="6">${T('7 دن','7 days')}</button>
 <button type="button" data-range="29">${T('30 دن','30 days')}</button></div>
 <div id="rout"></div></div>`;
 const load=async()=>{const r=await api(`/api/report?from=${$('#rf').value}&to=${$('#rt').value}`);
  $('#rout').innerHTML=`<div class="grid">
  <div><div>${T('فروخت','Sales')} (${r.sales_count})</div><div class="kpi">${rs(r.sales_total)}</div></div>
  <div><div>${T('منافع (فروخت − لاگت)','Profit (sales − cost)')}</div><div class="kpi">${rs(r.profit)}</div></div>
  <div><div>${T('رعایت','Discount')}</div><div class="kpi">${rs(r.discount_given)}</div></div>
  <div><div>${T('کم اسٹاک / ایکسپائری','Low / Expiry')}</div><div class="kpi">${r.low_stock_count} / ${r.expiry.expired+r.expiry.d30+r.expiry.d60+r.expiry.d90}</div></div></div>
  <h3>${T('عملہ فروخت','Staff sales')}</h3>${r.staff_sale.map(s=>`<div>${esc(s.name)} — ${s.n} ${T('بل','bills')} · ${rs(s.total)}</div>`).join('')||'—'}
  <h3>${T('سست دوائیاں','Slow medicines')}</h3>${r.slow.map(s=>`<div>${esc(s.brand)} — <bdi>${s.sold}</bdi></div>`).join('')}`};
 $('#rgo').onclick=load;
 $('#rf').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();$('#rt').focus()}});
 $('#rt').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();load()}});
 document.querySelectorAll('[data-range]').forEach(b=>b.onclick=()=>{
  const days=+b.dataset.range;
  $('#rt').value=new Date().toISOString().slice(0,10);
  $('#rf').value=new Date(Date.now()-days*864e5).toISOString().slice(0,10);load()});
 load();$('#rf').focus()},

async order(){const cover=new URLSearchParams(location.search).get('cover')||'30';
 const d=await api('/api/order-proposal?cover='+encodeURIComponent(cover));
 $('#main').innerHTML=`<div class="card"><h2>${T('کم اسٹاک — آرڈر تجویز','Low Stock — Order Proposal')}</h2>
 <p class="mut">${esc(d.method)}</p>
 <p class="alert-amber">⚠ ${T('یہ تجویز ہے، خودکار آرڈر نہیں بھیجا جاتا۔ پیغام تیار ہے — جانچ کر خود بھیجیں۔','This is a proposal — nothing is auto-ordered. Messages are ready; check and send yourself.')}</p>
 <div class="row" style="align-items:end"><div><label>${T('کتنے دن کا اسٹاک منگوائیں؟','Stock cover (days)')}
 <select id="ocover">${[7,15,30,60].map(v=>`<option value="${v}" ${String(v)===String(d.cover_days)?'selected':''}>${v} ${T('دن','days')}</option>`).join('')}</select></label></div>
 <div><div>${T('کل آئٹم','Items')}</div><div class="kpi"><bdi>${d.items_count}</bdi></div></div>
 <div><div>${T('اندازاً کل رقم','Estimated total')}</div><div class="kpi">${rs(d.est_total)}</div></div></div></div>
 ${d.groups.length?d.groups.map((g,gi)=>`<div class="card">
 <h3>${esc(g.supplier)} ${g.phone?'<bdi dir="ltr" class="mut">'+esc(g.phone)+'</bdi>':''}
 · <bdi>${g.total_packs}</bdi> pack · ${rs(g.est_total)}${g.est_unknown?' <span class="alert-amber">(+'+g.est_unknown+' '+T('کی لاگت نامعلوم','cost unknown')+')</span>':''}</h3>
 <table><tr><th>${T('دوائی','Medicine')}</th><th>${T('اسٹاک','Stock')}</th>
 <th>${T('بکی','Sold')} / ${d.history_days} ${T('دن','days')}</th><th>${T('روزانہ','Per day')}</th>
 <th>${T('اسٹاک کتنے دن','Days cover')}</th><th>${T('منگوائیں','Order')}</th><th>${T('اندازاً رقم','Est. amount')}</th></tr>
 ${g.items.map(r=>`<tr><td><b>${esc(r.brand)}</b>${rxBadge(r)}<br><span class="mut">${esc(r.generic)}${r.strength?' '+esc(r.strength):''} · ${esc(r.wajah)}</span></td>
 <td><bdi>${r.usable_units}</bdi>${r.expired_units?'<br><span class="alert-red">expire <bdi>'+r.expired_units+'</bdi></span>':''}</td>
 <td><bdi>${r.sold_history}</bdi></td><td><bdi>${r.daily_rate}</bdi></td>
 <td><bdi>${r.days_cover===null?'—':r.days_cover}</bdi></td>
 <td><b><bdi>${r.suggested_packs}</bdi> pack</b><br><span class="mut"><bdi>${r.order_units}</bdi> ${esc(r.unit_name)}</span></td>
 <td>${r.est_cost===null?'<span class="alert-amber">'+T('لاگت نامعلوم','cost unknown')+'</span>':rs(r.est_cost)}</td></tr>`).join('')}</table>
 ${msgBlock(g,gi)}</div>`).join('')
 :'<div class="card"><p>'+T('کوئی دوائی کم اسٹاک پر نہیں — آرڈر کی ضرورت نہیں ✔','Nothing is low — no order needed ✔')+'</p></div>'}`;
 $('#ocover').onchange=()=>{const u=new URL(location.href);
  u.searchParams.set('cover',$('#ocover').value);history.replaceState(null,'',u);show('order')};
 bindMsgButtons(d.groups)},

async expiryclaim(){const within=new URLSearchParams(location.search).get('within')||'90';
 const d=await api('/api/expiry-claims?within='+encodeURIComponent(within));
 $('#main').innerHTML=`<div class="card"><h2>${T('ایکسپائری کلیم / واپسی فہرست','Expiry Claim / Return List')}</h2>
 <p class="mut">${T('رقم = مقدار × landed cost۔ ڈسٹری بیوٹر کی پالیسی کے مطابق کلیم خود تصدیق کریں؛ پیغام خودکار نہیں بھیجا جاتا۔','Amount = qty x landed cost. Confirm claim per distributor policy; nothing is auto-sent.')}</p>
 <div class="row" style="align-items:end"><div><label>${T('کتنے دن کے اندر expire؟','Expiring within')}
 <select id="ewithin">${[30,60,90,180].map(v=>`<option value="${v}" ${String(v)===String(d.within_days)?'selected':''}>${v} ${T('دن','days')}</option>`).join('')}</select></label></div>
 <div><div>${T('کل کلیم رقم','Total claim')}</div><div class="kpi">${rs(d.total_claim_value)}</div></div></div></div>
 ${d.by_supplier.length?d.by_supplier.map((g,gi)=>`<div class="card">
 <h3>${esc(g.supplier)} ${g.phone?'<bdi dir="ltr" class="mut">'+esc(g.phone)+'</bdi>':''}
 · ${rs(g.claim_value)} <span class="mut">(${T('expire شدہ','expired')} ${rs(g.expired_value)} ·
 ${T('قریب expiry','near expiry')} ${rs(g.near_expiry_value)})</span></h3>
 <table><tr><th>${T('دوائی','Medicine')}</th><th>Batch</th><th>Expiry</th>
 <th>${T('باقی دن','Days left')}</th><th>${T('مقدار','Qty')}</th><th>${T('کلیم رقم','Claim')}</th></tr>
 ${g.items.map(r=>`<tr><td><b>${esc(r.brand)}</b> <span class="mut">${esc(r.generic)}</span></td>
 <td><bdi dir="ltr">${esc(r.batch_no)}</bdi></td><td><bdi dir="ltr">${r.expiry_date}</bdi></td>
 <td class="${r.days_left<0?'alert-red':'alert-amber'}"><bdi>${r.days_left}</bdi></td>
 <td><bdi>${r.qty_units}</bdi></td><td>${rs(r.claim_value)}</td></tr>`).join('')}</table>
 ${msgBlock(g,gi)}</div>`).join('')
 :'<div class="card"><p>'+T('اس مدت میں کوئی expiry کلیم نہیں ✔','No expiry claim in this period ✔')+'</p></div>'}`;
 $('#ewithin').onchange=()=>{const u=new URL(location.href);
  u.searchParams.set('within',$('#ewithin').value);history.replaceState(null,'',u);show('expiryclaim')};
 bindMsgButtons(d.by_supplier)},

async labels(){const copies=new URLSearchParams(location.search).get('copies')||'1';
 const d=await api('/api/barcode-labels?copies='+encodeURIComponent(copies));
 const sticker=l=>`<div class="sticker"><div class="st-shop">${esc(d.shop)}</div>
  <div class="st-brand">${esc(l.brand)}${l.strength?' '+esc(l.strength):''}</div>
  <div class="st-sub">${esc(l.generic)}${l.pack_label?' · '+esc(l.pack_label):''}</div>
  <div class="st-price">${l.price_verified?rs(l.price_pack):'MRP '+rs(l.price_pack)+' ⚠'}</div>
  <div class="st-bar">${l.svg}</div><div class="st-code"><bdi dir="ltr">${esc(l.barcode)}</bdi></div></div>`;
 $('#main').innerHTML=`<div class="card"><h2>${T('بارکوڈ اسٹیکر پرنٹ','Barcode Label Print')}</h2>
 <p class="mut">${T('A4 اسٹیکر شیٹ (3 کالم) — پرنٹ کر کے پیکٹ/شیلف پر لگائیں، اسکینر سے وہی دوائی کھلے گی۔ اصل پرنٹر/اسکینر پر NOT TESTED۔','A4 sticker sheet (3 columns) — print and stick on packs/shelf; scanning opens the same medicine. NOT TESTED on real printer/scanner.')}</p>
 <div class="row" style="align-items:end">
 <div><label>${T('ہر دوائی کے کتنے اسٹیکر؟','Copies per medicine')}
 <input id="lcopies" type="number" min="1" max="50" dir="ltr" value="${d.copies}"></label></div>
 <button class="big primary" id="lprint" style="flex:0 0 auto">🖨 ${T('اسٹیکر شیٹ پرنٹ','Print Label Sheet')}</button></div>
 <p><bdi><b>${d.labels.length}</b></bdi> ${T('دوائیاں','medicines')} × <bdi>${d.copies}</bdi>
 = <bdi><b>${d.labels.length*d.copies}</bdi></bdi> ${T('اسٹیکر','stickers')}</p>
 ${d.missing_barcode.length?`<div class="warn-box">⚠ ${T('ان دوائیوں کا barcode نہیں ہے — دکان کا اپنا کوڈ لگائیں تو اسٹیکر بنے گا:','These medicines have no barcode — assign a shop code to make stickers:')}
 ${d.missing_barcode.map(m=>`<div class="row" style="align-items:center;margin-top:6px">
  <div><b>${esc(m.brand)}</b></div>
  <button class="big" data-assign="${m.medicine_id}" style="flex:0 0 auto">${T('دکان کا کوڈ لگائیں','Assign shop code')}</button></div>`).join('')}</div>`:''}
 </div>
 <div class="card"><div class="label-sheet">${d.labels.map(sticker).join('')||'<p>—</p>'}</div></div>`;
 $('#lcopies').addEventListener('change',()=>{const u=new URL(location.href);
  u.searchParams.set('copies',$('#lcopies').value||'1');history.replaceState(null,'',u);show('labels')});
 document.querySelectorAll('[data-assign]').forEach(b=>b.onclick=async()=>{
  try{await post('/api/barcode-assign',{medicine_id:+b.dataset.assign});show('labels')}
  catch(e){alert(errMsg(e))}});
 $('#lprint').onclick=()=>{const all=[];
  d.labels.forEach(l=>{for(let i=0;i<d.copies;i++)all.push(sticker(l))});
  browserPrintHtml('<div class="label-sheet print-sheet">'+all.join('')+'</div>')}},

async refill(){const horizon=new URLSearchParams(location.search).get('horizon')||'7';
 const d=await api('/api/refill-reminders?horizon='+encodeURIComponent(horizon));
 $('#main').innerHTML=`<div class="card"><h2>${T('دوا refill یاد دہانی','Medicine Refill Reminders')}</h2>
 <p class="mut">${esc(d.note)}</p>
 <div class="row" style="align-items:end"><div><label>${T('اگلے کتنے دن میں ختم ہونے والی؟','Finishing within')}
 <select id="rhorizon">${[3,7,14,30].map(v=>`<option value="${v}" ${String(v)===String(d.horizon_days)?'selected':''}>${v} ${T('دن','days')}</option>`).join('')}</select></label></div>
 <div><div>${T('کل یاد دہانیاں','Reminders')}</div><div class="kpi"><bdi>${d.rows.length}</bdi></div></div></div></div>
 ${d.rows.length?d.rows.map((r,i)=>`<div class="card">
 <b>${esc(r.customer_name)}</b> · <bdi dir="ltr">${esc(r.phone||'')}</bdi> —
 <b>${esc(r.brand)}</b>${rxBadge(r)} <span class="mut">${esc(r.generic)}${r.strength?' '+esc(r.strength):''}</span><br>
 ${T('آخری خرید','Last bought')} <bdi dir="ltr">${r.last_sale_date}</bdi> (<bdi>${r.last_qty_units}</bdi> units) ·
 ${T('ختم ہونے کا اندازہ','Expected finish')} <bdi dir="ltr">${r.expected_finish}</bdi>
 (<b class="${r.days_left<0?'alert-red':'alert-amber'}"><bdi>${r.days_left}</bdi> ${T('دن','days')}</b>) ·
 ${T('اسٹاک','Stock')} <bdi>${r.stock_units}</bdi><br>
 <span class="mut">${T('بنیاد','Basis')}: ${esc(r.basis)}</span>
 <label>${T('تیار پیغام','Ready message')}<textarea rows="3" readonly>${esc(r.message)}</textarea></label>
 <div class="row">${r.wa_link?`<a class="big primary" target="_blank" rel="noopener" style="text-decoration:none;text-align:center" href="${r.wa_link}">📲 WhatsApp ${T('بھیجیں (خود)','Send (yourself)')}</a>`
  :'<span class="alert-amber">⚠ '+T('فون نمبر نہیں ہے','No phone number')+'</span>'}
 <button class="big" data-refill-copy="${i}">${T('پیغام کاپی','Copy message')}</button></div></div>`).join('')
 :'<div class="card"><p>'+T('اس مدت میں کوئی refill یاد دہانی نہیں ✔','No refill reminders in this period ✔')+'</p></div>'}`;
 $('#rhorizon').onchange=()=>{const u=new URL(location.href);
  u.searchParams.set('horizon',$('#rhorizon').value);history.replaceState(null,'',u);show('refill')};
 document.querySelectorAll('[data-refill-copy]').forEach(b=>b.onclick=()=>
  navigator.clipboard&&navigator.clipboard.writeText(d.rows[+b.dataset.refillCopy].message))},

async history(){const p=await api('/api/parties');
 const cid=new URLSearchParams(location.search).get('customer')||'';
 $('#main').innerHTML=`<div class="card"><h2>${T('کسٹمر کی پرانی دوائیاں','Customer History')}</h2>
 <p class="mut">${T('ایک کلک میں پرانی دوائی نئے بل میں شامل کریں۔ نسخہ/کنٹرولڈ پر مریض و ڈاکٹر کا نام پھر بھی لازم ہوگا، اور قیمت تصدیق باقی دوائی بل میں نہیں جائے گی۔','Add a previous medicine to a new bill in one click. Rx/controlled still needs patient + doctor, and price-unverified medicines stay blocked.')}</p>
 <label>${T('کسٹمر چنیں','Choose customer')}<select id="hcust">
 <option value="">— ${T('چنیں','Select')} —</option>
 ${p.customers.map(c=>`<option value="${c.id}" ${String(c.id)===String(cid)?'selected':''}>${esc(c.name)}${c.phone?' · '+esc(c.phone):''}</option>`).join('')}</select></label>
 <div id="hbody"></div></div>`;
 const load=async()=>{if(!$('#hcust').value){$('#hbody').innerHTML='';return}
  const h=await api('/api/customer-history?id='+$('#hcust').value);
  $('#hbody').innerHTML=`<p><b>${esc(h.customer.name)}</b>
   ${h.customer.balance!==null?'· '+T('ادھار بقیہ','Udhaar balance')+' <b>'+rs(h.customer.balance)+'</b>':''}</p>
  ${h.items.length?`<table><tr><th>${T('دوائی','Medicine')}</th><th>${T('آخری خرید','Last bought')}</th>
  <th>${T('آخری مقدار','Last qty')}</th><th>${T('کتنی بار','Times')}</th><th>${T('اسٹاک','Stock')}</th><th></th></tr>
  ${h.items.map((r,i)=>`<tr><td><b>${esc(r.brand)}</b>${rxBadge(r)}<br><span class="mut">${esc(r.generic)}${r.strength?' '+esc(r.strength):''}</span>
   ${r.rx_note==='prescription_required'?'<br><span class="alert-red">'+T('نسخہ لازم — بل پر مریض/ڈاکٹر لکھنا ہوگا','Prescription required — patient/doctor needed on bill')+'</span>':''}
   ${!r.can_add?'<br><span class="alert-amber">⚠ '+(r.block_reason==='price_not_verified'
     ?T('قیمت تصدیق لازم — پہلے اصل قیمت درج کریں','Price verify required first')
     :T('اسٹاک ختم ہے','Out of stock'))+'</span>':''}</td>
  <td><bdi dir="ltr">${r.last_date}</bdi></td><td><bdi>${r.last_qty_units}</bdi></td>
  <td><bdi>${r.times_bought}</bdi></td><td><bdi>${r.stock_units}</bdi></td>
  <td><button class="big primary" data-hist-add="${i}" ${r.can_add?'':'disabled style="opacity:.45"'}>
   + ${T('بل میں شامل','Add to bill')}</button></td></tr>`).join('')}</table>`
  :'<p>'+T('اس کسٹمر کی کوئی پرانی خرید نہیں','No previous purchases for this customer')+'</p>'}
  <h3>${T('پچھلے بل','Previous bills')}</h3>
  ${h.bills.map(b=>`<div>#<bdi>${b.sale_id}</bdi> · <bdi dir="ltr">${b.created_at.slice(0,16)}</bdi>
   · <bdi>${b.lines}</bdi> ${T('آئٹم','items')} · Net ${rs(b.total)} · Paid ${rs(b.paid)}</div>`).join('')||'<p class="mut">—</p>'}`;
  document.querySelectorAll('[data-hist-add]').forEach(btn=>btn.onclick=()=>{
   const r=h.items[+btn.dataset.histAdd];
   const next=[...cart,{...r,qty:Math.max(1,r.last_qty_units||1),mode:'unit'}];
   try{localStorage.setItem('pos_cart_v1',JSON.stringify(
    {cart:next,disc:0,discRs:0,discMode:'pct',paid:'',cust:String(h.customer.id)}))}catch(e){}
   cart=[];show('sale')})};
 $('#hcust').onchange=()=>{const u=new URL(location.href);
  u.searchParams.set('customer',$('#hcust').value);history.replaceState(null,'',u);load()};
 load();$('#hcust').focus()},

async daysummary(){const day=new URLSearchParams(location.search).get('date')
  ||new Date().toISOString().slice(0,10);
 const d=await api('/api/day-summary?date='+encodeURIComponent(day));
 const e=d.expiry;
 $('#main').innerHTML=`<div class="card"><h2>${T('دن کا خلاصہ','Day Summary')}</h2>
 <div class="row" style="align-items:end">
 <div><label>${T('تاریخ','Date')}<input id="dsdate" type="date" dir="ltr" value="${esc(d.date)}"></label></div>
 <button class="big primary" id="dsgo" style="flex:0 0 auto">${T('دکھائیں','Show')} ⏎</button>
 <button class="big" id="dsprint" style="flex:0 0 auto">🖨 ${T('خلاصہ پرنٹ','Print Summary')}</button></div>
 <div class="kpi-strip" style="margin-top:14px">
 <div class="kpi-card"><div class="kpi-label">${T('فروخت','Sale')} (${d.sales_count} ${T('بل','bills')})</div>
  <div class="kpi">${rs(d.sales_total)}</div><div class="mut">${T('رعایت','Discount')} ${rs(d.discount_given)} · ${T('واپسی','Returns')} ${rs(d.returns_total)}</div></div>
 <div class="kpi-card"><div class="kpi-label">${T('منافع','Profit')}</div>
  <div class="kpi">${rs(d.profit)}</div><div class="mut">${T('لاگت','Cost')} ${rs(d.cost)}</div></div>
 <div class="kpi-card"><div class="kpi-label">${T('کیش دراز اندازہ','Cash expected')}</div>
  <div class="kpi">${rs(d.cash_expected)}</div>
  <div class="mut">${T('بل کیش','Bill cash')} ${rs(d.cash_received)} · ${T('بقایا واپس','Change')} ${rs(d.change_given)}</div></div>
 <div class="kpi-card"><div class="kpi-label">${T('ادھار آج','Udhaar today')}</div>
  <div class="kpi">${rs(d.udhaar_today)}</div>
  <div class="mut">${T('وصول','Collected')} ${rs(d.udhaar_collected)} · ${T('کل باقی','Total due')} ${rs(d.customer_udhaar_total)}</div></div>
 <div class="kpi-card"><div class="kpi-label">${T('سپلائر','Supplier')}</div>
  <div class="kpi">${rs(d.supplier_payable_total)}</div>
  <div class="mut">${T('آج دیا','Paid today')} ${rs(d.supplier_paid)} · ${T('مال آیا','Goods')} ${rs(d.supplier_goods)}</div></div>
 <div class="kpi-card"><div class="kpi-label">${T('ایکسپائری','Expiry')}</div>
  <div class="kpi ${e.expired_batches?'warn-num':''}"><bdi>${e.expired_batches}</bdi> / <bdi>${e.near_batches}</bdi></div>
  <div class="mut">${T('expire شدہ','Expired')} ${rs(e.expired_value)} · ${T('قریب','Near')} (${e.alert_days} ${T('دن','days')}) ${rs(e.near_value)} · ${T('کم اسٹاک','Low')} <bdi>${d.low_stock_count}</bdi></div></div>
 </div>
 <h3>${T('آج زیادہ بکنے والی','Top sellers today')}</h3>
 ${d.top_sellers.map(t=>`<div><b>${esc(t.brand)}</b> — <bdi>${t.qty}</bdi> · ${rs(t.amount)}</div>`).join('')||'<p class="mut">—</p>'}
 <p class="mut">${T('کیش اندازہ = بل کیش + ادھار وصولی − سپلائر ادائیگی۔ دراز گن کر ملائیں۔','Cash estimate = bill cash + udhaar collected − supplier paid. Count the drawer to match.')}</p></div>`;
 const reload=()=>{const u=new URL(location.href);
  u.searchParams.set('date',$('#dsdate').value);history.replaceState(null,'',u);show('daysummary')};
 $('#dsgo').onclick=reload;
 $('#dsdate').addEventListener('keydown',ev=>{if(ev.key==='Enter'){ev.preventDefault();reload()}});
 $('#dsprint').onclick=()=>browserPrint(d.print_text);
 $('#dsdate').focus()},

async deadstock(){const days=new URLSearchParams(location.search).get('days')||'90';
 const d=await api('/api/dead-stock?days='+encodeURIComponent(days));
 $('#main').innerHTML=`<div class="card"><h2>${T('مردہ اسٹاک (Dead Stock)','Dead Stock')}</h2>
 <p class="mut">${T('جو دوائی اس مدت سے نہیں بکی اور اسٹاک پڑا ہے — بند پیسہ = قابلِ استعمال اسٹاک × landed cost۔ نئی آئی اسٹاک مردہ نہیں گنی جاتی۔','Medicines not sold in this period with stock sitting — tied money = usable stock x landed cost. Newly arrived stock is not counted dead.')}</p>
 <div class="row" style="align-items:end"><div><label>${T('کتنے دن سے نہ بکی؟','Not sold for')}
 <select id="ddays">${[60,90,180,365].map(v=>`<option value="${v}" ${String(v)===String(d.days)?'selected':''}>${v} ${T('دن','days')}</option>`).join('')}</select></label></div>
 <div><div>${T('کل بند پیسہ','Total tied money')}</div><div class="kpi">${rs(d.total_tied)}</div></div>
 <button class="big" id="dprint" style="flex:0 0 auto">🖨 ${T('پرنٹ','Print')}</button></div>
 ${d.rows.length?`<table><tr><th>${T('دوائی','Medicine')}</th><th>${T('اسٹاک','Stock')}</th>
 <th>${T('آخری بکی','Last sold')}</th><th>${T('دن گزرے','Days since')}</th><th>${T('بند پیسہ','Tied money')}</th></tr>
 ${d.rows.map(r=>`<tr><td><b>${esc(r.brand)}</b><br><span class="mut">${esc(r.generic)}${r.strength?' '+esc(r.strength):''}</span></td>
 <td><bdi>${r.usable_units}</bdi> ${esc(r.unit_name)}</td>
 <td>${r.last_sold?'<bdi dir="ltr">'+r.last_sold+'</bdi>':'<span class="alert-amber">'+T('کبھی نہیں بکی','Never sold')+'</span>'}</td>
 <td><bdi>${r.days_since_sale}</bdi></td><td><b>${rs(r.tied_value)}</b></td></tr>`).join('')}</table>`
 :'<p>'+T('کوئی مردہ اسٹاک نہیں ✔','No dead stock ✔')+'</p>'}
 ${d.total_expired_value?'<p class="alert-red">'+T('Expire شدہ اسٹاک کی الگ رقم','Expired stock value (separate)')+': '+rs(d.total_expired_value)+'</p>':''}
 </div>`;
 $('#ddays').onchange=()=>{const u=new URL(location.href);
  u.searchParams.set('days',$('#ddays').value);history.replaceState(null,'',u);show('deadstock')};
 $('#dprint').onclick=()=>browserPrint(d.print_text)},

async owner(){const url=location.protocol+'//'+location.hostname
  +(location.port?':'+location.port:'')+'/owner';
 const localOnly=['127.0.0.1','localhost'].includes(location.hostname);
 $('#main').innerHTML=`<div class="card"><h2>${T('مالک کا موبائل صفحہ','Owner Mobile View')}</h2>
 <p>${T('فون پر آج کی فروخت، منافع، اسٹاک، کھاتہ اور ایکسپائری دیکھیں — صرف دیکھنا، کوئی تبدیلی نہیں۔ صرف مالک کے PIN سے کھلتا ہے۔','See today sale, profit, stock, khata and expiry on your phone — read-only, no changes. Opens only with the owner PIN.')}</p>
 <ol>
 <li>${T('فون اور یہ کمپیوٹر ایک ہی Wi-Fi پر ہوں۔','Phone and this computer must be on the same Wi-Fi.')}</li>
 <li>${T('فون کے browser میں یہ پتہ کھولیں:','Open this address in the phone browser:')}
  <br><bdi dir="ltr" style="font-size:20px;font-weight:800">${esc(url)}</bdi></li>
 <li>${T('مالک منتخب کر کے PIN دیں۔','Choose the owner and enter the PIN.')}</li></ol>
 ${localOnly?'<p class="alert-amber">⚠ '+T('آپ ابھی 127.0.0.1 سے کھولے ہوئے ہیں — فون پر اس کمپیوٹر کا Wi-Fi IP لکھیں (مثلاً 192.168.1.10) اسی port کے ساتھ، آخر میں /owner۔ کمپیوٹر پر پروگرام چلتے وقت وہ پتہ screen پر بھی لکھا آتا ہے۔','You are on 127.0.0.1 — on the phone use this computer Wi-Fi IP (e.g. 192.168.1.10) with the same port and /owner at the end. The program also prints that address when it starts.')+'</p>':''}
 <p class="mut">${T('حفاظت: موبائل session سے کوئی POST/تبدیلی سرور پر بند ہے، PIN کی 5 غلط کوشش پر 5 منٹ بند ہو جاتا ہے، اور لاگ ان audit میں درج ہوتا ہے۔ نیٹ ورک بند کرنا ہو تو PHARMACY_HOST=127.0.0.1 چلائیں۔','Safety: the mobile session cannot change anything (server-blocked), 5 wrong PINs lock it for 5 minutes, and login is audit-logged. Run with PHARMACY_HOST=127.0.0.1 to disable network access.')}</p>
 <a class="big primary" href="/owner" target="_blank" rel="noopener"
  style="text-decoration:none;display:inline-block">📱 ${T('مالک صفحہ کھولیں','Open Owner Page')}</a>
 <p class="alert-amber">⚠ ${T('اصل فون/Wi-Fi پر NOT TESTED — اسی کمپیوٹر کے browser میں جانچا گیا ہے۔','NOT TESTED on a real phone/Wi-Fi — verified in this computer browser.')}</p></div>`},


async staff(){const list=await api('/api/staff-list');$('#main').innerHTML=`
 <div class="card"><h2>${T('عملہ','Staff')}</h2><table><tr><th>${T('نام','Name')}</th><th>${T('کردار','Role')}</th><th>${T('رعایت حد','Discount limit')}</th></tr>
 ${list.map(s=>`<tr><td>${esc(s.name)}</td><td>${esc(s.role)}</td><td><bdi>${s.discount_limit_pct}%</bdi></td></tr>`).join('')}</table></div>
 <div class="card"><h3>${T('نیا عملہ (صرف مالک)','New Staff (owner only)')}</h3><div class="row">
 <div><label>${T('نام','Name')}<input id="sname"></label></div>
 <div><label>PIN<input id="spin" dir="ltr"></label></div>
 <div><label>${T('کردار','Role')}<select id="srole">
  <option value="counter">${T('کاؤنٹر','Counter')}</option>
  <option value="pharmacist">${T('فارماسسٹ','Pharmacist')}</option>
  <option value="owner">${T('مالک','Owner')}</option></select></label></div>
 <div><label>${T('رعایت حد %','Discount limit %')}<input id="slimit" type="number" value="5" dir="ltr"></label></div></div>
 <p id="smsg" role="status"></p><button class="big primary" id="sadd">${T('شامل کریں','Add')}</button></div>`;
 $('#sadd').onclick=async()=>{try{await post('/api/staff',{name:$('#sname').value,pin:$('#spin').value,
  role:$('#srole').value,discount_limit_pct:+$('#slimit').value});show('staff')}catch(e){$('#smsg').textContent=errMsg(e)}}},

async backup(){const b=await api('/api/backups');$('#main').innerHTML=`
 <div class="card"><h2>${T('بیک اپ','Backup')}</h2>
 <p>${T('ڈیٹا اسی کمپیوٹر پر ہے۔ بیک اپ کاپی بنائیں اور USB/دوسری جگہ بھی رکھیں۔','Data stays on this computer. Make a backup copy and also keep it on USB/another place.')}</p>
 <p class="mut"><bdi dir="ltr">${esc(b.dir)}</bdi></p>
 <button class="big primary" id="bbtn">💾 ${T('ابھی بیک اپ بنائیں','Backup Now')}</button>
 <p><a href="/api/export"><button class="big" type="button">⬇ ${T('ڈیٹا ایکسپورٹ (CSV Zip)','Export Data (CSV Zip)')}</button></a></p>
 <p id="bmsg" role="status"></p>
 <h3>${T('پچھلے بیک اپ','Previous backups')}</h3>
 ${b.files.map(f=>`<div class="row" style="align-items:center"><div><bdi dir="ltr">${esc(f)}</bdi></div>
  <button class="big warn" data-restore="${esc(f)}">↩ ${T('بحال کریں','Restore')}</button></div>`).join('')||'<p class="mut">—</p>'}
 <p class="alert-amber">⚠ ${T('بحالی سے پہلے موجودہ ڈیٹا کی حفاظتی کاپی خود بن جاتی ہے۔ بحالی کے بعد دوبارہ لاگ ان کرنا ہوگا۔','A safety copy of current data is made before restore. You will need to log in again after restore.')}</p></div>`;
 $('#bbtn').onclick=async()=>{try{const r=await post('/api/backup',{});
  $('#bmsg').textContent='✔ '+r.file+' · '+T('جانچ درست','verified OK');setTimeout(()=>show('backup'),900)}
  catch(e){$('#bmsg').textContent=errMsg(e)}};
 document.querySelectorAll('[data-restore]').forEach(btn=>btn.onclick=async()=>{
  if(!confirm(T('کیا واقعی اس بیک اپ سے بحال کریں؟ موجودہ ڈیٹا بدل جائے گا۔','Really restore from this backup? Current data will be replaced.')))return;
  try{const r=await post('/api/restore-backup',{file:btn.dataset.restore});
   alert('✔ '+T('بحال ہو گیا','Restored')+': '+r.restored_from);location.reload()}
  catch(e){$('#bmsg').textContent=errMsg(e)}})}
};
/* ---- Upgrade 2026-12-15 hissa 2 screens (features2) ---- */
const barRow=(label,val,max,fmt,color)=>`<div style="display:flex;align-items:center;gap:10px;margin:7px 0">
 <div style="flex:0 0 34%;font-weight:700">${label}</div>
 <div style="flex:1;background:var(--mint);border-radius:999px;height:26px;overflow:hidden">
  <div style="height:100%;border-radius:999px;background:${color||'var(--brand2)'};width:${max>0&&val!==0?Math.max(2,Math.round(Math.abs(val)/max*100)):0}%"></div></div>
 <div style="flex:0 0 auto;font-weight:800">${fmt}</div></div>`;

VIEWS.loyalty=async()=>{const d=await api('/api/loyalty');const c=d.config;
 $('#main').innerHTML=`<div class="card"><h2>⭐ ${T('کسٹمر لائلٹی پوائنٹس','Customer Loyalty Points')}</h2>
 <p class="mut">${c.enabled
  ?T('ہر','Every')+' '+rs(c.rs_per_point)+' '+T('کی خرید پر 1 پوائنٹ (کسٹمر چنا ہو تو)۔ 1 پوائنٹ =','purchase = 1 point (when customer is selected). 1 point =')+' '+rs(c.point_value_rs)+' · '+T('کم از کم redeem','Minimum redeem')+' <bdi>'+c.min_redeem+'</bdi> '+T('پوائنٹس۔ Redeem پر رقم کھاتے میں credit ہو جاتی ہے (ادھار کم، ورنہ advance)۔ شرح Settings > کاؤنٹر سے بدلیں۔','points. Redeem credits the khata (udhaar kam, warna advance). Change rates in Settings > Counter.')
  :'<span class="alert-amber">⚠ '+T('لائلٹی بند ہے — Settings > کاؤنٹر سے چالو کریں۔','Loyalty is off — turn it on in Settings > Counter.')+'</span>'}</p>
 <div class="kpi-strip"><div class="kpi-card"><div class="kpi-label">${T('کل باقی پوائنٹس','Total points out')}</div>
 <div class="kpi"><bdi>${d.total_points_out}</bdi></div>
 <div class="mut">≈ ${rs(d.total_points_out*c.point_value_rs)}</div></div></div>
 ${d.customers.length?`<table><tr><th>${T('کسٹمر','Customer')}</th><th>${T('بل','Bills')}</th>
 <th>${T('کمائے','Earned')}</th><th>Redeem</th><th>${T('باقی پوائنٹس','Balance')}</th>
 <th>${T('قیمت','Value')}</th><th>${T('ادھار','Udhaar')}</th><th></th></tr>
 ${d.customers.map(r=>`<tr><td><b>${esc(r.name)}</b>${r.phone?'<br><bdi dir="ltr" class="mut">'+esc(r.phone)+'</bdi>':''}</td>
 <td><bdi>${r.bills}</bdi></td><td><bdi>${r.earned}</bdi></td><td><bdi>${r.redeemed}</bdi></td>
 <td><b style="font-size:20px"><bdi>${r.balance}</bdi></b></td><td>${rs(r.value_rs)}</td>
 <td>${rs(r.khata_balance)}</td>
 <td>${c.enabled&&r.balance>=c.min_redeem?`<button class="big primary" data-redeem="${r.id}" data-name="${esc(r.name)}" data-bal="${r.balance}">⭐ Redeem</button>`:''}</td></tr>`).join('')}</table>`
 :'<p>'+T('ابھی کوئی کسٹمر نہیں — کھاتہ میں کسٹمر شامل کریں، بل پر کسٹمر چنیں تو پوائنٹس خود بنیں گے۔','No customers yet — add a customer in Khata; points build automatically when a customer is selected on the bill.')+'</p>'}
 <p id="loyMsg" role="status"></p></div>`;
 document.querySelectorAll('[data-redeem]').forEach(b=>b.onclick=async()=>{
  const pts=prompt(T('کتنے پوائنٹس redeem کریں؟ باقی','How many points to redeem? Balance')+' '+b.dataset.bal+' ('+b.dataset.name+')',b.dataset.bal);
  if(pts===null)return;
  try{const r=await post('/api/loyalty-redeem',{customer_id:+b.dataset.redeem,points:+pts});
   alert('✔ '+r.points+' '+T('پوائنٹس =','points =')+' Rs '+r.value_rs+' '+T('کھاتے میں credit ہو گیا۔ باقی پوائنٹس','credited to khata. Points left')+': '+r.balance_after);
   show('loyalty')}catch(e){$('#loyMsg').textContent='⚠ '+errMsg(e)}})};

VIEWS.suppliersched=async()=>{const d=await api('/api/supplier-schedule');
 const bucket={overdue:['🔴 '+T('دیر ہو گئی','Overdue'),'alert-red'],
  today:['🟠 '+T('آج دینا ہے','Due today'),'alert-amber'],
  week:['🟡 '+T('اس ہفتے','This week'),'alert-amber'],
  later:['⚪ '+T('بعد میں','Later'),'mut'],paid:['✔ '+T('ادا ہو گیا','Paid'),'mut']};
 $('#main').innerHTML=`<div class="card"><h2>🗓 ${T('سپلائر ادائیگی شیڈول — یاد دہانی','Supplier Payment Schedule — Reminders')}</h2>
 <div class="kpi-strip">
 <div class="kpi-card"><div class="kpi-label">${T('کل دینا باقی (شیڈول)','Total scheduled pending')}</div><div class="kpi">${rs(d.pending_total)}</div></div>
 <div class="kpi-card"><div class="kpi-label">${T('دیر شدہ','Overdue')}</div><div class="kpi ${d.overdue_total?'warn-num':''}">${rs(d.overdue_total)}</div></div>
 <div class="kpi-card"><div class="kpi-label">${T('7 دن کے اندر دینا','Due within 7 days')}</div><div class="kpi">${rs(d.due_week_total)}</div></div></div>
 <h3>${T('نئی ادائیگی شامل کریں','Add Payment')}</h3><div class="row">
 <div><label>${T('سپلائر','Supplier')}<select id="ssSupp">${d.suppliers.map(s=>`<option value="${s.id}">${esc(s.name)} (${T('کھاتہ باقی','khata due')} Rs ${s.balance})</option>`).join('')}</select></label></div>
 <div><label>${T('دینے کی تاریخ','Due date')}<input id="ssDate" type="date" dir="ltr" value="${d.today}"></label></div>
 <div><label>${T('رقم Rs','Amount Rs')}<input id="ssAmt" type="number" min="0" dir="ltr"></label></div>
 <div><label>${T('نوٹ','Note')}<input id="ssNote" placeholder="${T('مثلاً: مال کا بل','e.g. goods bill')}"></label></div></div>
 <p id="ssMsg" role="status"></p>
 <button class="big primary" id="ssAdd">+ ${T('شیڈول میں شامل کریں','Add to Schedule')}</button></div>
 <div class="card"><h3>${T('ادائیگیاں','Payments')}</h3>
 ${d.rows.length?`<table><tr><th>${T('حالت','Status')}</th><th>${T('سپلائر','Supplier')}</th>
 <th>${T('تاریخ','Due')}</th><th>${T('دن باقی','Days left')}</th><th>${T('رقم','Amount')}</th>
 <th>${T('کھاتہ باقی','Khata due')}</th><th>${T('نوٹ','Note')}</th><th></th></tr>
 ${d.rows.map(r=>`<tr style="${r.status==='paid'?'opacity:.55':''}">
 <td class="${bucket[r.bucket][1]}"><b>${bucket[r.bucket][0]}</b></td>
 <td><b>${esc(r.supplier_name||'')}</b>${r.supplier_phone?'<br><bdi dir="ltr" class="mut">'+esc(r.supplier_phone)+'</bdi>':''}</td>
 <td><bdi dir="ltr">${r.due_date}</bdi></td>
 <td><bdi>${r.status==='paid'?'—':r.days_left}</bdi></td>
 <td><b>${rs(r.status==='paid'?r.paid_amount:r.amount)}</b></td>
 <td>${rs(r.supplier_balance)}</td><td>${esc(r.note||'')}</td>
 <td>${r.status==='pending'?`<button class="big primary" data-pay="${r.id}" data-amt="${r.amount}">✔ ${T('ادا کر دیا','Paid')}</button>
 <button class="big warn" data-del="${r.id}">🗑</button>`:''}</td></tr>`).join('')}</table>`
 :'<p>'+T('ابھی کوئی ادائیگی شیڈول میں نہیں۔ اوپر سے شامل کریں — تاریخ قریب آئے تو یہاں سرخ/پیلا نشان آئے گا۔','No payments scheduled yet. Add one above — it will flag red/yellow as the date nears.')+'</p>'}
 <p class="mut">${T('”ادا کر دیا“ پر رقم سپلائر کھاتے میں بھی credit ہو جاتی ہے (تصدیق میں choice ملے گی)۔ خودکار ادائیگی/پیغام نہیں بھیجا جاتا۔','Marking paid also credits the supplier khata (you choose in the confirm). Nothing is auto-paid or auto-sent.')}</p></div>`;
 $('#ssAdd').onclick=async()=>{try{await post('/api/supplier-schedule',
  {supplier_id:+$('#ssSupp').value,due_date:$('#ssDate').value,
   amount:+$('#ssAmt').value,note:$('#ssNote').value});show('suppliersched')}
  catch(e){$('#ssMsg').textContent='⚠ '+errMsg(e)}};
 document.querySelectorAll('[data-pay]').forEach(b=>b.onclick=async()=>{
  const amt=prompt(T('کتنی رقم ادا کی؟','How much was paid?'),b.dataset.amt);
  if(amt===null)return;
  const kh=confirm(T('یہ رقم سپلائر کھاتے میں بھی credit کریں؟ (OK = ہاں، Cancel = صرف شیڈول بند)','Also credit this amount in the supplier khata? (OK = yes, Cancel = schedule only)'));
  try{await post('/api/supplier-schedule-pay',{schedule_id:+b.dataset.pay,
   paid_amount:+amt,record_khata:kh});show('suppliersched')}
  catch(e){alert(errMsg(e))}});
 document.querySelectorAll('[data-del]').forEach(b=>b.onclick=async()=>{
  if(!confirm(T('یہ شیڈول حذف کریں؟','Delete this schedule entry?')))return;
  try{await post('/api/supplier-schedule-delete',{schedule_id:+b.dataset.del});
   show('suppliersched')}catch(e){alert(errMsg(e))}})};

VIEWS.attendance=async()=>{const month=new URLSearchParams(location.search).get('month')
  ||new Date().toISOString().slice(0,7);
 const d=await api('/api/attendance?month='+encodeURIComponent(month));
 const stName={present:'✔ '+T('حاضر','Present'),absent:'✘ '+T('غیر حاضر','Absent'),
  leave:'🌙 '+T('چھٹی','Leave'),half:'◐ '+T('آدھا دن','Half day')};
 const nameOf=id=>(d.staff.find(s=>s.id===id)||{}).name||id;
 $('#main').innerHTML=`<div class="card"><h2>🧑‍🤝‍🧑 ${T('عملہ حاضری','Staff Attendance')}</h2>
 <div class="row" style="align-items:end">
 <div><label>${T('مہینہ','Month')}<input id="atMonth" type="month" dir="ltr" value="${d.month}"></label></div>
 <button class="big primary" id="atGo" style="flex:0 0 auto">${T('دکھائیں','Show')}</button></div>
 <h3>${T('حاضری لگائیں','Mark Attendance')}</h3><div class="row">
 <div><label>${T('عملہ','Staff')}<select id="atStaff">${d.staff.map(s=>`<option value="${s.id}">${esc(s.name)} (${esc(s.role)})</option>`).join('')}</select></label></div>
 <div><label>${T('تاریخ','Date')}<input id="atDate" type="date" dir="ltr" value="${d.today}" max="${d.today}"></label></div>
 <div><label>${T('حالت','Status')}<select id="atStatus">
  <option value="present">✔ ${T('حاضر','Present')}</option>
  <option value="absent">✘ ${T('غیر حاضر','Absent')}</option>
  <option value="leave">🌙 ${T('چھٹی','Leave')}</option>
  <option value="half">◐ ${T('آدھا دن','Half day')}</option></select></label></div>
 <div><label>${T('آنے کا وقت','In time')}<input id="atIn" type="time" dir="ltr"></label></div>
 <div><label>${T('جانے کا وقت','Out time')}<input id="atOut" type="time" dir="ltr"></label></div></div>
 <p id="atMsg" role="status"></p>
 <button class="big primary" id="atSave">✔ ${T('حاضری محفوظ کریں','Save Attendance')}</button>
 <p class="mut">${T('ایک دن کی حاضری دوبارہ لگانے سے پرانی بدل جاتی ہے۔ آنے والے دن کی حاضری نہیں لگ سکتی۔','Marking the same day again replaces it. Future attendance cannot be marked.')}</p></div>
 <div class="card"><h3>${T('مہینے کا خلاصہ','Month Summary')} — <bdi dir="ltr">${d.month}</bdi></h3>
 <table><tr><th>${T('نام','Name')}</th><th>✔ ${T('حاضر','Present')}</th><th>◐ ${T('آدھا','Half')}</th>
 <th>🌙 ${T('چھٹی','Leave')}</th><th>✘ ${T('غیر حاضر','Absent')}</th><th>${T('کل دن لگے','Days marked')}</th></tr>
 ${d.summary.map(s=>`<tr><td><b>${esc(s.name)}</b> <span class="mut">(${esc(s.role)})</span></td>
 <td><bdi>${s.present}</bdi></td><td><bdi>${s.half}</bdi></td><td><bdi>${s.leave}</bdi></td>
 <td><bdi>${s.absent}</bdi></td><td><bdi>${s.marked_days}</bdi></td></tr>`).join('')}</table>
 <h3>${T('روز کی تفصیل','Daily Detail')}</h3>
 ${d.entries.length?`<table><tr><th>${T('تاریخ','Date')}</th><th>${T('نام','Name')}</th>
 <th>${T('حالت','Status')}</th><th>${T('آنا','In')}</th><th>${T('جانا','Out')}</th></tr>
 ${d.entries.map(e=>`<tr><td><bdi dir="ltr">${e.att_date}</bdi></td>
 <td>${esc(nameOf(e.staff_id))}</td><td>${stName[e.status]||esc(e.status)}</td>
 <td><bdi dir="ltr">${esc(e.in_time||'—')}</bdi></td>
 <td><bdi dir="ltr">${esc(e.out_time||'—')}</bdi></td></tr>`).join('')}</table>`
 :'<p>'+T('اس مہینے ابھی کوئی حاضری نہیں لگی۔','No attendance marked this month yet.')+'</p>'}</div>`;
 $('#atGo').onclick=()=>{const u=new URL(location.href);
  u.searchParams.set('month',$('#atMonth').value);history.replaceState(null,'',u);
  show('attendance')};
 $('#atSave').onclick=async()=>{try{await post('/api/attendance',
  {staff_id:+$('#atStaff').value,att_date:$('#atDate').value,
   status:$('#atStatus').value,in_time:$('#atIn').value,
   out_time:$('#atOut').value});
  const u=new URL(location.href);
  u.searchParams.set('month',$('#atDate').value.slice(0,7));
  history.replaceState(null,'',u);show('attendance')}
  catch(e){$('#atMsg').textContent='⚠ '+errMsg(e)}}};

VIEWS.cashcount=async()=>{const day=new URLSearchParams(location.search).get('date')
  ||new Date().toISOString().slice(0,10);
 const d=await api('/api/cash-count?date='+encodeURIComponent(day));const p=d.preview;
 $('#main').innerHTML=`<div class="card"><h2>🧮 ${T('روز کیش ملان — فرق رپورٹ','Daily Cash Count — Variance Report')}</h2>
 <div class="row" style="align-items:end">
 <div><label>${T('تاریخ','Date')}<input id="ccDate" type="date" dir="ltr" value="${p.date}"></label></div>
 <button class="big primary" id="ccGo" style="flex:0 0 auto">${T('دکھائیں','Show')}</button></div>
 <div class="kpi-strip" style="margin-top:14px">
 <div class="kpi-card"><div class="kpi-label">${T('فروخت','Sales')} (${p.sales_count} ${T('بل','bills')})</div><div class="kpi">${rs(p.sales_total)}</div></div>
 <div class="kpi-card"><div class="kpi-label">${T('دراز میں ہونا چاہیے (اندازہ)','Expected in drawer')}</div>
 <div class="kpi">${rs(p.cash_expected)}</div>
 <div class="mut">${T('بل کیش','Bill cash')} ${rs(p.cash_received)} · ${T('وصولی','Collected')} ${rs(p.udhaar_collected)} · ${T('سپلائر دیا','Supplier paid')} ${rs(p.supplier_paid)}</div></div></div>
 <h3>${T('دراز گنیں','Count the Drawer')}</h3>
 <div class="row"><div><label>${T('شروع کی کیش (opening) Rs','Opening cash Rs')}
 <input id="ccOpening" type="number" min="0" dir="ltr" value="0"></label></div></div>
 <div class="grid">${p.denominations.map(v=>`<label>Rs <bdi>${v}</bdi> ×
  <input type="number" min="0" dir="ltr" value="0" data-denom="${v}" style="width:110px"></label>`).join('')}</div>
 <p style="font-size:20px">${T('گنی ہوئی کل کیش','Counted total')}: <b id="ccTotal">Rs 0</b>
 · ${T('فرق','Variance')}: <b id="ccVar">—</b></p>
 <label>${T('نوٹ (فرق کی وجہ وغیرہ)','Note (reason for variance etc.)')}<input id="ccNote"></label>
 <p id="ccMsg" role="status"></p>
 <button class="big primary" id="ccSave">💾 ${T('ملان محفوظ کریں','Save Count')}</button>
 <p class="mut">${T('فرق = گنی ہوئی کیش − (شروع کی کیش + اندازہ)۔ نوٹ گننے سے خود جمع ہوتا ہے؛ خالی چھوڑیں تو اوپر کل رقم لکھ کر بھی محفوظ کر سکتے ہیں (نوٹ والے خانے صفر رہیں تو رقم پوچھی جائے گی)۔','Variance = counted − (opening + expected). Denominations add up automatically.')}</p></div>
 <div class="card"><h3>${T('پچھلے ملان','Previous Counts')}</h3>
 <p>${T('کل فرق','Total variance')} (آخری <bdi>${d.rows.length}</bdi>): <b>${rs(d.total_variance)}</b>
 · ${T('فرق والے دن','Days with variance')}: <bdi>${d.farq_wale_din}</bdi></p>
 ${d.rows.length?`<table><tr><th>${T('تاریخ','Date')}</th><th>${T('ہونا چاہیے','Expected')}</th>
 <th>${T('گنی ہوئی','Counted')}</th><th>${T('فرق','Variance')}</th><th>${T('کس نے گنا','Counted by')}</th><th>${T('نوٹ','Note')}</th></tr>
 ${d.rows.map(r=>`<tr><td><bdi dir="ltr">${r.count_date}</bdi></td>
 <td>${rs(r.expected_cash)}</td><td>${rs(r.counted_cash)}</td>
 <td class="${r.variance===0?'':'alert-red'}"><b>${r.variance>0?'+':''}${rs(r.variance)}</b>
 ${r.variance===0?' ✔':r.variance>0?' ('+T('زیادہ','extra')+')':' ('+T('کم','short')+')'}</td>
 <td>${esc(r.staff_name||'')}</td><td>${esc(r.note||'')}</td></tr>`).join('')}</table>`
 :'<p>'+T('ابھی کوئی ملان محفوظ نہیں ہوا۔','No cash count saved yet.')+'</p>'}</div>`;
 const recalc=()=>{let total=0;
  document.querySelectorAll('[data-denom]').forEach(i=>total+=(+i.dataset.denom)*(+i.value||0));
  const expected=(+$('#ccOpening').value||0)+p.cash_expected;
  const v=Math.round((total-expected)*100)/100;
  $('#ccTotal').textContent='Rs '+total.toLocaleString();
  $('#ccVar').innerHTML=(v>0?'+':'')+'Rs '+v.toLocaleString()
   +(v===0?' ✔ '+T('ٹھیک ہے','exact'):v>0?' ('+T('زیادہ','extra')+')':' ('+T('کم ہے','short')+')');
  $('#ccVar').style.color=v===0?'var(--brand)':'var(--red)';return total};
 document.querySelectorAll('[data-denom]').forEach(i=>i.oninput=recalc);
 $('#ccOpening').oninput=recalc;recalc();
 $('#ccGo').onclick=()=>{const u=new URL(location.href);
  u.searchParams.set('date',$('#ccDate').value);history.replaceState(null,'',u);
  show('cashcount')};
 $('#ccSave').onclick=async()=>{const denoms={};let any=false;
  document.querySelectorAll('[data-denom]').forEach(i=>{
   if(+i.value>0){denoms[i.dataset.denom]=+i.value;any=true}});
  let counted=null;
  if(!any){const v=prompt(T('گنی ہوئی کل کیش Rs لکھیں','Enter total counted cash Rs'),'');
   if(v===null)return;counted=+v}
  try{const r=await post('/api/cash-count',{date:$('#ccDate').value,
   opening_cash:+$('#ccOpening').value||0,denominations:any?denoms:null,
   counted_cash:counted,note:$('#ccNote').value});
   alert('✔ '+T('ملان محفوظ۔ فرق','Count saved. Variance')+': Rs '+r.variance
    +(r.variance===0?' ✔':''));show('cashcount')}
  catch(e){$('#ccMsg').textContent='⚠ '+errMsg(e)}}};

VIEWS.expirydiscount=async()=>{const within=new URLSearchParams(location.search).get('within')||'90';
 const d=await api('/api/expiry-discount?within='+encodeURIComponent(within));
 const act={discount_jaldi:'🏷 '+T('جلدی discount لگائیں','Discount soon'),
  discount:'🏷 '+T('discount تجویز','Discount suggested'),
  claim:'↩ '+T('discount کی گنجائش نہیں — کلیم/واپسی','No room for discount — claim/return')};
 $('#main').innerHTML=`<div class="card"><h2>🏷 ${T('ایکسپائری پر Discount تجویز','Expiry Discount Suggestion')}</h2>
 <p class="alert-amber">⚠ ${T('یہ صرف تجویز ہے — قیمت خود نہیں بدلتی۔ Discount لگانے سے پہلے مالک/فارماسسٹ تصدیق کریں۔ Expire شدہ دوائی discount پر بھی نہیں بکتی، اس کا کلیم بنتا ہے۔ تجویز لاگت (cost) سے نیچے نہیں جاتی۔','Suggestion only — prices do not change automatically. Owner/pharmacist must confirm. Expired medicine never sells, even discounted — claim it. Suggestions never go below cost.')}</p>
 <div class="row" style="align-items:end"><div><label>${T('کتنے دن کے اندر expire؟','Expiring within')}
 <select id="edWithin">${[30,60,90,180].map(v=>`<option value="${v}" ${String(v)===String(d.within_days)?'selected':''}>${v} ${T('دن','days')}</option>`).join('')}</select></label></div>
 <div><div>${T('کل بیچ','Batches')}</div><div class="kpi"><bdi>${d.rows.length}</bdi></div></div></div>
 ${d.rows.length?`<table><tr><th>${T('دوائی','Medicine')}</th><th>Expiry</th>
 <th>${T('باقی دن','Days left')}</th><th>${T('اسٹاک','Stock')}</th>
 <th>${T('موجودہ قیمت (پیکٹ)','Current pack price')}</th>
 <th>${T('تجویز discount','Suggested discount')}</th>
 <th>${T('نئی قیمت (پیکٹ)','New pack price')}</th><th>${T('مشورہ','Advice')}</th></tr>
 ${d.rows.map(r=>`<tr><td><b>${esc(r.brand)}</b><br><span class="mut">${esc(r.generic)}${r.strength?' '+esc(r.strength):''} · Batch <bdi dir="ltr">${esc(r.batch_no)}</bdi></span></td>
 <td><bdi dir="ltr">${r.expiry_date}</bdi></td>
 <td class="${r.days_left<=30?'alert-red':'alert-amber'}"><b><bdi>${r.days_left}</bdi></b></td>
 <td><bdi>${r.qty_units}</bdi> ${esc(r.unit_name)}<br><span class="mut">${T('پچھلے 30 دن بکی','Sold last 30d')}: <bdi>${r.sold_30d}</bdi></span></td>
 <td>${rs(r.sale_price_pack)}</td>
 <td>${r.suggested_pct?'<b style="font-size:20px;color:var(--brand)"><bdi>'+r.suggested_pct+'%</bdi></b>':'—'}</td>
 <td>${r.suggested_pct?'<b>'+rs(r.suggested_pack_price)+'</b>':'—'}</td>
 <td>${act[r.action]||esc(r.action)}</td></tr>`).join('')}</table>`
 :'<p>'+T('اس مدت میں کوئی قریب-expiry اسٹاک نہیں ✔','No near-expiry stock in this period ✔')+'</p>'}
 <p class="mut">${T('طریقہ: 15 دن کے اندر 25%، 30 دن 20%، 60 دن 10%، 90 دن 5% — سست بکنے والی پر +5%، مگر لاگت +2% سے نیچے کبھی نہیں۔','Method: within 15d 25%, 30d 20%, 60d 10%, 90d 5% — +5% if slow-selling, never below cost +2%.')}</p></div>`;
 $('#edWithin').onchange=()=>{const u=new URL(location.href);
  u.searchParams.set('within',$('#edWithin').value);
  history.replaceState(null,'',u);show('expirydiscount')}};

VIEWS.charts=async()=>{const days=new URLSearchParams(location.search).get('days')||'30';
 const d=await api('/api/charts?days='+encodeURIComponent(days)+'&months=12');
 const maxQty=Math.max(0,...d.top_sellers.map(t=>t.qty));
 const maxProfit=Math.max(0,...d.monthly_profit.map(m=>Math.abs(m.profit)));
 const maxSales=Math.max(0,...d.monthly_profit.map(m=>m.sales));
 $('#main').innerHTML=`<div class="card"><h2>📊 ${T('زیادہ بکنے والی دوائیاں','Top Selling Medicines')}</h2>
 <div class="row" style="align-items:end"><div><label>${T('مدت','Period')}
 <select id="chDays">${[7,30,90,180].map(v=>`<option value="${v}" ${String(v)===String(d.top_days)?'selected':''}>${T('پچھلے','Last')} ${v} ${T('دن','days')}</option>`).join('')}</select></label></div></div>
 ${d.top_sellers.length?d.top_sellers.map(t=>barRow(
   esc(t.brand)+(t.strength?' <span class="mut">'+esc(t.strength)+'</span>':''),
   t.qty,maxQty,'<bdi>'+t.qty+'</bdi> · '+rs(t.amount))).join('')
  :'<p>'+T('اس مدت میں کوئی فروخت نہیں ہوئی۔','No sales in this period.')+'</p>'}
 <p class="mut">${T('مقدار واپسی (return) گھٹا کر ہے۔','Qty is net of returns.')}</p></div>
 <div class="card"><h2>📈 ${T('مہینہ منافع چارٹ (12 مہینے)','Monthly Profit Chart (12 months)')}</h2>
 <h3>${T('منافع','Profit')}</h3>
 ${d.monthly_profit.map(m=>barRow('<bdi dir="ltr">'+m.month+'</bdi>',m.profit,maxProfit,
   rs(m.profit),m.profit<0?'var(--red)':'var(--brand2)')).join('')}
 <h3>${T('فروخت','Sales')}</h3>
 ${d.monthly_profit.map(m=>barRow('<bdi dir="ltr">'+m.month+'</bdi>',m.sales,maxSales,
   rs(m.sales)+' <span class="mut">('+m.bills+' '+T('بل','bills')+')</span>','var(--orange)')).join('')}
 <table><tr><th>${T('مہینہ','Month')}</th><th>${T('بل','Bills')}</th><th>${T('فروخت','Sales')}</th>
 <th>${T('لاگت','Cost')}</th><th>${T('واپسی','Returns')}</th><th>${T('منافع','Profit')}</th></tr>
 ${d.monthly_profit.map(m=>`<tr><td><bdi dir="ltr">${m.month}</bdi></td><td><bdi>${m.bills}</bdi></td>
 <td>${rs(m.sales)}</td><td>${rs(m.cost)}</td><td>${rs(m.returns)}</td>
 <td class="${m.profit<0?'alert-red':''}"><b>${rs(m.profit)}</b></td></tr>`).join('')}</table>
 <p class="mut">${T('منافع = فروخت − لاگت − واپسی + واپس آئی لاگت۔','Profit = sales − cost − returns + returned cost.')}</p></div>`;
 $('#chDays').onchange=()=>{const u=new URL(location.href);
  u.searchParams.set('days',$('#chDays').value);
  history.replaceState(null,'',u);show('charts')}};


(async()=>{await loadStaff();
 const params=new URLSearchParams(location.search);
 if(params.has('shot')){try{ME=await post('/api/demo-login',{});enter();return}catch(e){}}
 try{ME=await api('/api/me');enter()}catch(e){}})();
</script></body></html>"""

HTML = HTML.replace('__FONT_FACE_CSS__', FONT_FACE_CSS).replace('__URDU_FONT_STACK__', URDU_FONT_STACK)
OWNER_HTML = OWNER_HTML.replace('__FONT_FACE_CSS__', FONT_FACE_CSS).replace('__URDU_FONT_STACK__', URDU_FONT_STACK)

if __name__ == '__main__':
    print(f"GoliPOS: http://127.0.0.1:{PORT}  (DB: {DB_PATH})")
    if HOST == '0.0.0.0':
        import socket as _socket
        try:
            _lan = _socket.gethostbyname(_socket.gethostname())
        except Exception:
            _lan = '<computer-ka-IP>'
        print(f"Owner mobile (same Wi-Fi, sirf dekhna, owner PIN): "
              f"http://{_lan}:{PORT}/owner")
        print("Note: POS local network par hai — har screen PIN ke peeche "
              "hai. Band karna ho to PHARMACY_HOST=127.0.0.1 set karein.")
    ThreadingHTTPServer((HOST, PORT), H).serve_forever()
