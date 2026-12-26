"""GoliPOS core logic — Python stdlib + SQLite, offline.
Canonical storage (flutter-i18n rule): ASCII digits, ISO dates, PKR amounts.
Localize only at render (UI layer). Demo rows are labelled DEMO, never real data.
"""
import base64, calendar, csv, hashlib, hmac, io, json, math, os, re, secrets, shutil, socket, sqlite3, sys, tempfile, threading, zipfile
import xml.etree.ElementTree as ET
from urllib.parse import quote
from datetime import date, datetime, timedelta
import licence as _licence

SCHEMA = """
CREATE TABLE IF NOT EXISTS staff(id INTEGER PRIMARY KEY, name TEXT, pin_salt TEXT, pin_hash TEXT,
  role TEXT DEFAULT 'counter', discount_limit_pct REAL DEFAULT 5, active INTEGER DEFAULT 1, demo INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS medicines(id INTEGER PRIMARY KEY, brand TEXT, generic TEXT, company TEXT,
  barcode TEXT, pack_units INTEGER DEFAULT 100, strip_units INTEGER DEFAULT 10, unit_name TEXT DEFAULT 'tablet',
  mrp_pack REAL DEFAULT 0, sale_price_pack REAL DEFAULT 0, low_stock_units INTEGER DEFAULT 100,
  requires_prescription INTEGER DEFAULT 0, controlled INTEGER DEFAULT 0, demo INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS suppliers(id INTEGER PRIMARY KEY, name TEXT, phone TEXT, demo INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS customers(id INTEGER PRIMARY KEY, name TEXT, phone TEXT, demo INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS batches(id INTEGER PRIMARY KEY, medicine_id INTEGER, batch_no TEXT,
  expiry_date TEXT, qty_units INTEGER DEFAULT 0, cost_per_unit REAL DEFAULT 0,
  supplier_id INTEGER, received_date TEXT);
CREATE TABLE IF NOT EXISTS prescriptions(id INTEGER PRIMARY KEY, customer_name TEXT, doctor_name TEXT,
  rx_date TEXT, notes TEXT, photo_path TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS sales(id INTEGER PRIMARY KEY, staff_id INTEGER, customer_id INTEGER,
  prescription_id INTEGER, created_at TEXT, subtotal REAL, discount_pct REAL, discount_amount REAL,
  total REAL, paid REAL, payment_method TEXT);
CREATE TABLE IF NOT EXISTS sale_items(id INTEGER PRIMARY KEY, sale_id INTEGER, medicine_id INTEGER,
  batch_id INTEGER, qty_units INTEGER, unit_price REAL, cost_per_unit REAL, line_total REAL);
CREATE TABLE IF NOT EXISTS controlled_register(id INTEGER PRIMARY KEY, created_at TEXT, medicine_id INTEGER,
  batch_id INTEGER, qty_units INTEGER, patient_name TEXT, doctor_name TEXT, prescription_id INTEGER,
  staff_id INTEGER, sale_id INTEGER);
CREATE TABLE IF NOT EXISTS khata(id INTEGER PRIMARY KEY, party_type TEXT, party_id INTEGER,
  kind TEXT, amount REAL, note TEXT, created_at TEXT, ref TEXT);
CREATE TABLE IF NOT EXISTS goods_receipts(id INTEGER PRIMARY KEY, supplier_id INTEGER, medicine_id INTEGER,
  batch_id INTEGER, qty_units INTEGER, cost_per_unit REAL, created_at TEXT, staff_id INTEGER);
CREATE TABLE IF NOT EXISTS adjustments(id INTEGER PRIMARY KEY, batch_id INTEGER, delta_units INTEGER,
  reason TEXT, staff_id INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS stock_imports(id INTEGER PRIMARY KEY, file_hash TEXT, row_key TEXT,
  filename TEXT, medicine_id INTEGER, batch_id INTEGER, created_at TEXT,
  UNIQUE(file_hash, row_key));
CREATE TABLE IF NOT EXISTS guidance_symptoms(id INTEGER PRIMARY KEY,
  symptom_id TEXT, symptom_urdu TEXT, symptom_roman TEXT, symptom_english TEXT,
  specialty TEXT, mandatory_questions_urdu TEXT, red_flags_urdu TEXT,
  red_flags_english TEXT, referral_urgency TEXT, generic TEXT,
  choice_rank INTEGER DEFAULT 0, otc_status TEXT, min_age_months REAL,
  max_age_years REAL, age_warning_urdu TEXT, form_by_age TEXT,
  weight_based TEXT, do_not_give_urdu TEXT, side_effects_urdu TEXT,
  label_dosage_note TEXT, non_drug_advice_urdu TEXT,
  verification_status TEXT, source_name TEXT, source_url TEXT,
  UNIQUE(symptom_id, generic, choice_rank));
CREATE TABLE IF NOT EXISTS guidance_lab(id INTEGER PRIMARY KEY,
  test_id TEXT UNIQUE, panel TEXT, analyte_urdu TEXT, analyte_english TEXT,
  unit_options TEXT, specialty TEXT, explanation_urdu TEXT,
  range_rule_urdu TEXT, yellow_doctor_timing_urdu TEXT,
  critical_low TEXT, critical_high TEXT, critical_action_urdu TEXT,
  otc_supportive_urdu TEXT, repeat_test_note_urdu TEXT,
  age_sex_note_urdu TEXT, verification_status TEXT,
  source_name TEXT, source_url TEXT);
CREATE TABLE IF NOT EXISTS guidance_fever_types(id INTEGER PRIMARY KEY,
  fever_type_id TEXT UNIQUE, name_urdu TEXT, name_roman TEXT, name_english TEXT,
  specialty TEXT, recognition_pattern_urdu TEXT, typical_duration TEXT,
  associated_symptoms_urdu TEXT, test_guidance_urdu TEXT, test_timing TEXT,
  safe_otc_support_urdu TEXT, do_not_give_urdu TEXT, age_pregnancy_note_urdu TEXT,
  red_flags_urdu TEXT, referral_urgency TEXT, verification_status TEXT,
  source_name TEXT, source_url TEXT, source_date TEXT);
CREATE TABLE IF NOT EXISTS guidance_diseases(id INTEGER PRIMARY KEY,
  disease_id TEXT UNIQUE, name_urdu TEXT, name_roman TEXT, name_english TEXT,
  category TEXT, specialty TEXT, common_symptoms_urdu TEXT,
  confirmatory_test TEXT, test_timing_note TEXT, counter_safe_support_urdu TEXT,
  do_not_give_urdu TEXT, red_flags_urdu TEXT, referral_urgency TEXT,
  specialist_referral TEXT, high_risk_groups_urdu TEXT, season_region_urdu TEXT,
  verification_status TEXT, source_name TEXT, source_url TEXT, source_date TEXT);
CREATE TABLE IF NOT EXISTS guidance_log(id INTEGER PRIMARY KEY,
  created_at TEXT, staff_id INTEGER, kind TEXT, symptom_id TEXT,
  test_id TEXT, age_months REAL, result TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS audit_log(id INTEGER PRIMARY KEY, created_at TEXT,
  staff_id INTEGER, staff_name TEXT, action TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS held_bills(id INTEGER PRIMARY KEY, staff_id INTEGER,
  label TEXT DEFAULT '', payload_json TEXT DEFAULT '{}', total_estimate REAL DEFAULT 0,
  created_at TEXT);
CREATE TABLE IF NOT EXISTS sale_returns(id INTEGER PRIMARY KEY, sale_id INTEGER,
  staff_id INTEGER, created_at TEXT, reason TEXT DEFAULT '', refund_total REAL DEFAULT 0,
  cash_refund REAL DEFAULT 0, khata_credit REAL DEFAULT 0, refund_method TEXT DEFAULT 'cash');
CREATE TABLE IF NOT EXISTS sale_return_items(id INTEGER PRIMARY KEY, return_id INTEGER,
  medicine_id INTEGER, batch_id INTEGER, qty_units INTEGER, unit_price REAL,
  cost_per_unit REAL DEFAULT 0, line_total REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS fbr_queue(id INTEGER PRIMARY KEY, sale_id INTEGER UNIQUE,
  status TEXT DEFAULT 'pending', mode TEXT DEFAULT 'mock', fbr_invoice_no TEXT DEFAULT '',
  qr_payload TEXT DEFAULT '', payload_json TEXT DEFAULT '', attempts INTEGER DEFAULT 0,
  last_error TEXT DEFAULT '', created_at TEXT, sent_at TEXT);
"""

# Catalogue columns (2026-12-14 GitHub medicine lists import). Purani DB par
# mehfooz migration: sirf naye column add hote hain, maujooda data nahi chheda jata.
MEDICINE_MIGRATIONS = [
    ("source", "TEXT DEFAULT ''"),          # kis list se aayi (attribution)
    ("country", "TEXT DEFAULT 'PK'"),
    ("pack_label", "TEXT DEFAULT ''"),      # asal pack size text, masalan 2x6's
    ("price_verified", "INTEGER DEFAULT 1"),  # 0 = imported qeemat, billing se pehle verify lazmi
    ("source_key", "TEXT DEFAULT ''"),      # idempotent import key
    ("note", "TEXT DEFAULT ''"),
    # CEO plan cleanup 2026-12-14: generic normalize + status
    ("generic_key", "TEXT DEFAULT ''"),     # same-generic alternatives ke liye
    ("strength", "TEXT DEFAULT ''"),        # generic se alag, masalan 500 mg
    ("dosage_form", "TEXT DEFAULT ''"),
    ("catalogue_status", "TEXT DEFAULT ''"),  # Pakistan-available / Nayi / Verify karna hai
    ("verification_label", "TEXT DEFAULT ''"),
    ("drap_reg_no", "TEXT DEFAULT ''"),
    ("category", "TEXT DEFAULT ''"),
    # Data safai 2026-12-15: saaf brand naam + Rx class
    ("brand_original", "TEXT DEFAULT ''"),  # asal (ganda) naam, search ke liye mehfooz
    ("rx_warning", "INTEGER DEFAULT 0"),    # Verify-class Rx: sirf chetawani, sakht block nahi
    ("rx_class", "TEXT DEFAULT ''"),        # masalan Antibiotic/antibacterial
    # Surgical/items 2026-12-15: dawaai ke ilawa medical store items
    ("item_category", "TEXT DEFAULT 'Medicine'"),  # Medicine/Surgical/Devices/Baby Care/Personal Care/Nutrition/Ortho Support
    ("warranty_note", "TEXT DEFAULT ''"),   # device warranty note (dukaan bhare)
]

# CEO plan 30 din (2026-12-14): FBR queue + distributor bonus + tax.
# Purani DB par sirf naye column add hote hain, data mehfooz.
TABLE_MIGRATIONS = {
    'staff': [("failed_attempts", "INTEGER DEFAULT 0"),
              ("locked_until", "TEXT DEFAULT ''"),
              ("must_change_pin", "INTEGER DEFAULT 0")],
    'sales': [("tax_pct", "REAL DEFAULT 0"), ("tax_amount", "REAL DEFAULT 0")],
    'goods_receipts': [
        ("purchased_qty", "INTEGER DEFAULT 0"), ("bonus_qty", "INTEGER DEFAULT 0"),
        ("tp_per_unit", "REAL DEFAULT 0"), ("discount_pct", "REAL DEFAULT 0"),
        ("discount_amount", "REAL DEFAULT 0"), ("other_cost", "REAL DEFAULT 0"),
        ("payable", "REAL DEFAULT 0"), ("landed_cost_per_unit", "REAL DEFAULT 0"),
        ("scheme_note", "TEXT DEFAULT ''")],
    'batches': [("bonus_qty", "INTEGER DEFAULT 0")],
}

def normalize_digits(s):
    """Urdu/Arabic-Indic digits -> ASCII before parse (i18n rule)."""
    if isinstance(s, (int, float)): return s
    out = []
    for ch in str(s):
        o = ord(ch)
        if 0x06F0 <= o <= 0x06F9: out.append(str(o - 0x06F0))
        elif 0x0660 <= o <= 0x0669: out.append(str(o - 0x0660))
        elif ch == '٫': out.append('.')
        else: out.append(ch)
    return ''.join(out)

def num(v, default=0.0):
    try: return float(normalize_digits(v))
    except Exception: return default

def _finite(v):
    """NaN/Infinity paisay/qty mein kabhi nahi (red-team 2026-12-15:
    discount=NaN par total NaN bill ban gaya tha, paid=Infinity par
    change Infinity). JSON bhi ye values bhej sakta hai."""
    try: return math.isfinite(float(normalize_digits(v)))
    except Exception: return False

SYNONYMS = {
    'acetaminophen': 'Paracetamol',
    'aspirin': 'Acetylsalicylic Acid',
    'asprin': 'Acetylsalicylic Acid',
    'caffein': 'Caffeine',
    'tramadol hcl': 'Tramadol Hydrochloride',
    'tramadol hydrochloride': 'Tramadol Hydrochloride',
    'acetyl salicylic acid': 'Acetylsalicylic Acid',
}
DROP_TOKENS = {'bp', 'usp', 'anhydrous', 'anhudrous', 'lactose', 'starch'}
STRENGTH_RE = re.compile(
    r'(\d+(?:\.\d+)?)\s*(mcg|mg|gm|g|ml|iu|%|units?)\b(?:\s*/\s*(\d+(?:\.\d+)?)\s*(ml|g|mg))?',
    re.I)


def _fmt_strength(num, unit, per_num='', per_unit=''):
    unit = {'gm': 'g'}.get(unit.lower(), unit.lower())
    if unit == 'g' and float(num) < 1:  # 0.5 g = 500 mg, ek hi spelling
        num, unit = str(int(float(num) * 1000)), 'mg'
    if unit == 'g' and float(num) == 1:
        num, unit = '1000', 'mg'
    s = f"{num.rstrip('0').rstrip('.') if '.' in num else num} {unit}"
    if per_num:
        s += f"/{per_num} {per_unit.lower()}"
    return s


def _clean_text(s):
    return re.sub(r'\s+', ' ', str(s or '')).strip(' ,;')

def split_generic(raw):
    """Generic text -> (components list, strengths list).
    'PARACETAMOL 500MG, CAFFEINE 65MG' -> (['Paracetamol','Caffeine'], ['500 mg','65 mg'])"""
    text = _clean_text(raw).replace('□', ' ').replace('....', ' ')
    text = re.sub(r'\.\s+', ' ', text)
    text = re.sub(r'\*\(.*?\)', ' ', text)          # *(Acute Or Chronic Use) jaisi note
    text = re.sub(r'\((acetaminophen|paracetamol)\)', ' ', text, flags=re.I)
    text = re.sub(r'^(each\s+\w+\s+(contains|cotains)|contains)\s*[:-]*\s*', ' ', text, flags=re.I)
    # '37.5 mgParacetamol' jaisi chipki hui shaklein alag karo
    text = re.sub(r'(mg|mcg|ml|iu|%)([A-Z][a-z])', r'\1, \2', text)
    strengths = []

    def grab(m):
        strengths.append(_fmt_strength(m.group(1), m.group(2), m.group(3) or '', m.group(4) or ''))
        return ' '
    text = STRENGTH_RE.sub(grab, text)
    parts = re.split(r'[+,;/]', text)
    comps = []
    for p in parts:
        p = _clean_text(p).strip(' .-')
        if not p:
            continue
        p = re.split(r'\b(eq\.?\s+to|equivalent\s+to|as\s+\w+\s+salt)\b', p, flags=re.I)[0]
        tokens = [t for t in p.split() if t.lower().strip('.') not in DROP_TOKENS
                  and t.lower().strip('.') not in ('vial', 'tablet', 'capsule', 'mg', 'ml')]
        p = ' '.join(tokens).strip(' .-')
        if not p or len(p) < 3:
            continue
        canon = SYNONYMS.get(p.lower(), p.title())
        # Title() kuch naam bigaad deta hai, theek karo
        canon = (canon.replace('Hcl', 'HCl').replace('D3', 'D3')
                 .replace('Vitamin D', 'Vitamin D'))
        if canon not in comps:
            comps.append(canon)
    return comps, strengths


def normalize_generic(raw_generic, raw_strength=''):
    comps, strengths = split_generic(raw_generic)
    # Strength field se bhi strengths jama karo (dedupe)
    for m in STRENGTH_RE.finditer(_clean_text(raw_strength)):
        s = _fmt_strength(m.group(1), m.group(2), m.group(3) or '', m.group(4) or '')
        if s not in strengths:
            strengths.append(s)
    # Ek hi strength dohraayi gayi ho (300MG, 300Mg) to ek rakho
    seen, uniq = set(), []
    for s in strengths:
        if s.lower() not in seen:
            seen.add(s.lower()); uniq.append(s)
    comps_sorted = sorted(comps)
    generic = ' + '.join(comps_sorted)
    generic_key = '+'.join(c.lower() for c in comps_sorted)
    return generic, generic_key, ', '.join(uniq)



class PosError(Exception): pass

class PharmacyDB:
    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()  # ek connection, tamam threads isi lock se
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False, timeout=30)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout=30000")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(medicines)")}
        for name, decl in MEDICINE_MIGRATIONS:
            if name not in cols:
                self.conn.execute(f"ALTER TABLE medicines ADD COLUMN {name} {decl}")
        self.conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_med_source_key
            ON medicines(source_key) WHERE source_key IS NOT NULL AND source_key<>''""")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_med_generic_key ON medicines(generic_key)")
        # Speed (2026-12-15 rush test): index baghair counter search har
        # match par poori sale_items/batch history scan karti thi — 30k
        # purane bill par 10-item bill 20 second tak atka. Ye index purani
        # DB par pehli dafa khulne par khud ban jate hain, data nahi badalta.
        for _idx in (
            "CREATE INDEX IF NOT EXISTS idx_med_barcode ON medicines(barcode)",
            "CREATE INDEX IF NOT EXISTS idx_batches_med ON batches(medicine_id, expiry_date)",
            "CREATE INDEX IF NOT EXISTS idx_sale_items_med ON sale_items(medicine_id)",
            "CREATE INDEX IF NOT EXISTS idx_sale_items_sale ON sale_items(sale_id)",
            "CREATE INDEX IF NOT EXISTS idx_sales_created ON sales(created_at)",
            "CREATE INDEX IF NOT EXISTS idx_khata_party ON khata(party_type, party_id)",
        ):
            self.conn.execute(_idx)
        for table, migs in TABLE_MIGRATIONS.items():
            tcols = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            for name, decl in migs:
                if name not in tcols:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
        # Owner faisla 2026-12-14 (CEO plan): India/Bangladesh reference catalogue
        # hataya gaya. Backup: hidden_files/backup-reference-catalogue-2026-12-14/
        # Sirf reference table drop hoti hai, dukaan ka data (sale/batch/khata) mehfooz.
        self.conn.execute("DROP TABLE IF EXISTS reference_medicines")
        # Purani rows jin ka generic_key khali hai, normalize karke bharo
        for r in self.q("SELECT id,generic FROM medicines WHERE (generic_key IS NULL OR generic_key='') AND generic<>''"):
            g, gk, st = normalize_generic(r['generic'])
            self.conn.execute("UPDATE medicines SET generic=?, generic_key=?, strength=CASE WHEN strength='' THEN ? ELSE strength END WHERE id=?",
                              (g, gk, st, r['id']))
        self.conn.commit()

    def q(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args)]
    def one(self, sql, args=()):
        with self.lock:
            r = self.conn.execute(sql, args).fetchone()
            return dict(r) if r else None

    # ---- audit log (kis ne kya kab) ----
    def audit(self, staff_id, action, detail=''):
        name = ''
        if staff_id:
            r = self.one("SELECT name FROM staff WHERE id=?", (staff_id,))
            name = r['name'] if r else ''
        self.conn.execute(
            "INSERT INTO audit_log(created_at,staff_id,staff_name,action,detail) VALUES(?,?,?,?,?)",
            (datetime.now().isoformat(timespec='seconds'), staff_id, name,
             str(action), str(detail or '')[:500]))

    def audit_log_list(self, limit=100):
        return self.q("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (int(limit),))

    # ---- staff / PIN ----
    PIN_ITERATIONS = 120000
    PIN_MAX_FAILS = 5
    PIN_LOCK_MINUTES = 5

    @classmethod
    def _hash_pin(cls, pin, salt):
        dk = hashlib.pbkdf2_hmac('sha256', str(pin).encode(),
                                 bytes.fromhex(salt), cls.PIN_ITERATIONS)
        return f"pbkdf2${cls.PIN_ITERATIONS}${dk.hex()}"

    @classmethod
    def _pin_matches(cls, pin, salt, stored):
        if stored and stored.startswith('pbkdf2$'):
            try:
                _, iters, hexdk = stored.split('$')
                dk = hashlib.pbkdf2_hmac('sha256', str(pin).encode(),
                                         bytes.fromhex(salt), int(iters))
                return secrets.compare_digest(dk.hex(), hexdk)
            except Exception:
                return False
        h = hashlib.sha256((salt + str(pin)).encode()).hexdigest()
        return secrets.compare_digest(h, stored or '')

    def add_staff(self, name, pin, role='counter', discount_limit_pct=5, demo=0,
                  actor_id=None):
        if role not in ('owner', 'pharmacist', 'counter'):
            raise PosError("role_invalid")
        if len(str(pin)) < 4:
            raise PosError("pin_too_short")
        if not _finite(discount_limit_pct) or not (0 <= num(discount_limit_pct) <= 100):
            raise PosError("discount_limit_invalid")
        salt = secrets.token_hex(16)
        h = self._hash_pin(pin, salt)
        with self.lock:
            cur = self.conn.execute("INSERT INTO staff(name,pin_salt,pin_hash,role,discount_limit_pct,demo) VALUES(?,?,?,?,?,?)",
                                    (name, salt, h, role, discount_limit_pct, demo))
            sid = cur.lastrowid
            if actor_id:
                self.audit(actor_id, 'staff_added', f"{name} ({role})")
            self.conn.commit(); return sid

    def login(self, staff_id, pin):
        with self.lock:
            s = self.one("SELECT * FROM staff WHERE id=? AND active=1", (staff_id,))
            if not s: return None
            locked = (s.get('locked_until') or '')
            if locked and locked > datetime.now().isoformat(timespec='seconds'):
                raise PosError("pin_locked")
            if not self._pin_matches(pin, s['pin_salt'], s['pin_hash']):
                fails = int(s.get('failed_attempts') or 0) + 1
                if fails >= self.PIN_MAX_FAILS:
                    # Red-team: pehle fails reset ho jate thay, har 5 min
                    # mein naye 5 try (1440/day, 4-digit PIN ~7 din mein
                    # brute). Ab lock barhta hai: 5,10,20,40,60 min cap;
                    # fails sahi PIN par hi reset hote hain.
                    lock_min = min(60, self.PIN_LOCK_MINUTES
                                   * (2 ** (fails - self.PIN_MAX_FAILS)))
                    until = (datetime.now() + timedelta(minutes=lock_min)).isoformat(timespec='seconds')
                    self.conn.execute("UPDATE staff SET failed_attempts=?, locked_until=? WHERE id=?",
                                      (fails, until, staff_id))
                    self.audit(staff_id, 'pin_locked',
                               f"{fails} ghalat koshish, lock {lock_min} min")
                    self.conn.commit()
                    raise PosError("pin_locked")
                self.conn.execute("UPDATE staff SET failed_attempts=? WHERE id=?",
                                  (fails, staff_id))
                self.conn.commit()
                return None
            if not (s['pin_hash'] or '').startswith('pbkdf2$'):
                salt = secrets.token_hex(16)
                self.conn.execute("UPDATE staff SET pin_salt=?, pin_hash=? WHERE id=?",
                                  (salt, self._hash_pin(pin, salt), staff_id))
            self.conn.execute("UPDATE staff SET failed_attempts=0, locked_until='' WHERE id=?",
                              (staff_id,))
            self.conn.commit()
            return {'id': s['id'], 'name': s['name'], 'role': s['role'],
                    'discount_limit_pct': s['discount_limit_pct'],
                    'demo': s.get('demo', 0),
                    'must_change_pin': s.get('must_change_pin', 0)}

    def change_pin(self, staff_id, old_pin, new_pin):
        if len(str(new_pin)) < 4:
            raise PosError("pin_too_short")
        st = self.login(staff_id, old_pin)
        if not st: raise PosError("wrong_pin")
        salt = secrets.token_hex(16)
        with self.lock:
            self.conn.execute("UPDATE staff SET pin_salt=?, pin_hash=?, must_change_pin=0 WHERE id=?",
                              (salt, self._hash_pin(new_pin, salt), staff_id))
            self.audit(staff_id, 'pin_changed', '')
            self.conn.commit()
        return {'ok': True}

    # ---- settings / FBR (CEO plan 30 din) ----
    def get_setting(self, key, default=''):
        r = self.one("SELECT value FROM settings WHERE key=?", (key,))
        return r['value'] if r else default

    def set_setting(self, key, value):
        self.conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                          (key, '' if value is None else str(value)))
        self.conn.commit()

    # ---- GoliPOS licence (signed code, baghair internet) ----
    def _trial_marker_enabled(self):
        """Trial nishan user folder mein tab likha jata hai jab asal
        install ho. Test DB (system temp folder) par marker band hai
        taake tests asal user folder na chhedein; GOLIPOS_TRIAL_MARKER_DIR
        set ho to tests bhi marker jaanch sakte hain."""
        if os.environ.get('GOLIPOS_TRIAL_MARKER_DIR', '').strip():
            return True
        db_dir = os.path.dirname(os.path.abspath(self.path))
        return not db_dir.startswith(os.path.abspath(tempfile.gettempdir()))

    def licence_shop_code(self):
        code = self.get_setting('licence_shop_code')
        if not code and self._trial_marker_enabled():
            # Reinstall par purana Shop Code wapas — paid code dobara lagay.
            code = _licence.read_trial_marker()['shop_code']
            if code:
                self.set_setting('licence_shop_code', code)
        if not code:
            alphabet = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'
            code = ''.join(secrets.choice(alphabet) for _ in range(8))
            self.set_setting('licence_shop_code', code)
        return code

    @staticmethod
    def _setting_date(value):
        try:
            return date.fromisoformat(value) if value else None
        except ValueError:
            return None

    def licence_status(self, today=None):
        """Plan/phase/din baqi. Trial pehli dafa yahin se shuru hota hai.
        Tareekh peeche karne par last_seen se peeche nahi jata."""
        today = today or date.today()
        with self.lock:
            trial_start = self._setting_date(
                self.get_setting('licence_trial_started_at'))
            last_seen = self._setting_date(
                self.get_setting('licence_last_seen_at'))
            marker_on = self._trial_marker_enabled()
            if marker_on:
                # Data folder ke bahir wala nishan: fresh install par bhi
                # purana trial/last-seen pehchana jaye (hadd licence.py mein).
                marker = _licence.read_trial_marker()
                if marker['trial_started_at'] and (
                        not trial_start
                        or marker['trial_started_at'] < trial_start):
                    trial_start = marker['trial_started_at']
                if marker['last_seen_at'] and (
                        not last_seen or marker['last_seen_at'] > last_seen):
                    last_seen = marker['last_seen_at']
            if not trial_start:
                trial_start = today
            self.set_setting('licence_trial_started_at',
                             trial_start.isoformat())
            effective_seen = max(today, last_seen) if last_seen else today
            self.set_setting('licence_last_seen_at',
                             effective_seen.isoformat())
            shop_code = self.licence_shop_code()
            plan = self.get_setting('licence_plan', 'trial')
            expires = self._setting_date(
                self.get_setting('licence_expires_at'))
            support = self._setting_date(
                self.get_setting('licence_support_until'))
            tamper = False
            if plan in ('monthly', 'yearly', 'lifetime'):
                # Red-team: DB settings mein haath se licence_plan=
                # lifetime likhne se signed code baghair bill khul gaya
                # tha. Ab paid plan tabhi mana jata hai jab mehfooz
                # signed code dobara verify ho aur plan/expiry/shop
                # match karein; warna trial par wapas (code dobara
                # dalne se khul jata hai, data kabhi band nahi).
                parsed = _licence.parse_code(
                    self.get_setting('licence_code'))
                ok = bool(parsed and parsed['plan'] == plan
                          and parsed['shop_code'] == shop_code
                          and (plan == 'lifetime'
                               or parsed['expires_at'] == (
                                   expires.isoformat() if expires else '')))
                if not ok:
                    plan, expires, tamper = 'trial', None, True
            status = _licence.licence_status(
                plan, expires, support, trial_start, today, last_seen)
            status['licence_tamper'] = tamper
            status['shop_code'] = shop_code
            status['serial'] = self.get_setting('licence_serial')
            status['trial_started_at'] = trial_start.isoformat()
            status['trial_marker_saved'] = bool(marker_on and _licence.write_trial_marker(
                trial_start, effective_seen, status['shop_code']))
            return status

    def apply_licence_code(self, code, staff_id=None):
        """Signed code dalte hi licence khul jata hai, jurmana nahi.
        Ghalat/doosri dukaan ka code rad. Lifetime par mahina/saalana code
        sirf support/update barhata hai, bill kabhi band nahi hota."""
        parsed = _licence.parse_code(code)
        if not parsed:
            raise PosError('licence_code_invalid')
        if parsed['shop_code'] != self.licence_shop_code():
            raise PosError('licence_code_other_shop')
        with self.lock:
            current = self.get_setting('licence_plan', 'trial')
            # Lifetime asal mein signed code se hai ya sirf settings
            # tamper hai — support-renewal wala rasta sirf asal par.
            current_ok = bool(_licence.parse_code(
                self.get_setting('licence_code')))
            if current == 'lifetime' and current_ok \
                    and parsed['plan'] != 'lifetime':
                self.set_setting('licence_support_until',
                                 parsed['support_until'])
                self.set_setting('licence_support_code', str(code).strip())
            else:
                self.set_setting('licence_plan', parsed['plan'])
                self.set_setting('licence_expires_at', parsed['expires_at'])
                self.set_setting('licence_support_until',
                                 parsed['support_until'])
                # Signed code mehfooz: har status par dobara verify
                # hota hai (settings tamper se plan nahi banta).
                self.set_setting('licence_code', str(code).strip())
            self.set_setting('licence_serial', parsed['serial'])
            if staff_id:
                self.audit(staff_id, 'licence_applied',
                           f"{parsed['plan']} expiry={parsed['expires_at'] or 'lifetime'}")
            self.conn.commit()
        return self.licence_status()

    def _secret_key(self):
        """Token encryption key DB se alag file mein (0600). DB copy leak ho
        jaye to token seedha nahi parha ja sakta. Asal hifazat computer ki hai."""
        key_path = os.path.join(os.path.dirname(os.path.abspath(self.path)), '.pharmacy-secret-key')
        if os.path.isfile(key_path):
            with open(key_path, 'rb') as fh:
                # binary key hai — strip() nahi, aakhri byte whitespace
                # ho to key chhoti ho jati thi aur token decrypt fail
                return fh.read()
        key = secrets.token_bytes(32)
        os.makedirs(os.path.dirname(key_path), exist_ok=True)
        with open(key_path, 'wb') as fh:
            fh.write(key)
        try:
            os.chmod(key_path, 0o600)
        except Exception:
            pass
        return key

    def _encrypt_secret(self, plain):
        if not plain:
            return ''
        key = self._secret_key()
        nonce = secrets.token_bytes(16)
        data = str(plain).encode()
        stream = b''
        counter = 0
        while len(stream) < len(data):
            stream += hmac.new(key, nonce + counter.to_bytes(4, 'big'), hashlib.sha256).digest()
            counter += 1
        cipher = bytes(a ^ b for a, b in zip(data, stream))
        tag = hmac.new(key, nonce + cipher, hashlib.sha256).digest()[:16]
        return 'enc1:' + base64.b64encode(nonce + tag + cipher).decode()

    def _decrypt_secret(self, stored):
        if not stored or not stored.startswith('enc1:'):
            return ''
        try:
            raw = base64.b64decode(stored[5:])
            nonce, tag, cipher = raw[:16], raw[16:32], raw[32:]
            key = self._secret_key()
            expect = hmac.new(key, nonce + cipher, hashlib.sha256).digest()[:16]
            if not hmac.compare_digest(tag, expect):
                return ''
            stream = b''
            counter = 0
            while len(stream) < len(cipher):
                stream += hmac.new(key, nonce + counter.to_bytes(4, 'big'), hashlib.sha256).digest()
                counter += 1
            return bytes(a ^ b for a, b in zip(cipher, stream)).decode()
        except Exception:
            return ''

    # ---- mukammal Settings (2026-12-15): dukaan/print/counter/tax/backup/zaban ----
    LOGO_MAX_BYTES = 200 * 1024  # chhoti logo image, DB halki rahe
    LICENCE_CATEGORIES = ('', '8A', '8B')  # Form 8(A) / 8(B), khali = set nahi

    def _bool_setting(self, key, default=False):
        v = self.get_setting(key, '')
        return default if v == '' else v == '1'

    def shop_info(self):
        """Bill header ke liye dukaan maloomat (Settings se). Set na ho to
        DEMO naam — asal dukaan owner Settings mein bharega, andaza nahi.
        Urdu naam sirf WhatsApp/browser/A4 par (thermal par ? ban sakta hai)."""
        return {'name': self.get_setting('shop_name') or self.get_setting('fbr_shop_name')
                        or 'DEMO Medical Store',
                'name_ur': self.get_setting('shop_name_ur'),
                'address': self.get_setting('shop_address'),
                'phone': self.get_setting('shop_phone'),
                'whatsapp': self.get_setting('shop_whatsapp'),
                'licence': self.get_setting('shop_licence'),
                'licence_category': self.get_setting('shop_licence_category'),
                'pharmacist_name': self.get_setting('shop_pharmacist_name'),
                'logo': self.get_setting('shop_logo'),
                'return_policy': self.get_setting('return_policy'),
                'bill_language': self.get_setting('bill_language', 'en') or 'en',
                'show_generic': self._bool_setting('bill_show_generic', False),
                'show_footer': self._bool_setting('bill_show_footer', True)}

    def save_shop_settings(self, name='', address='', phone='', licence='',
                           return_policy='', staff_id=None, name_ur=None,
                           whatsapp=None, licence_category=None,
                           pharmacist_name=None, logo=None):
        pairs = [('shop_name', name), ('shop_address', address),
                 ('shop_phone', phone), ('shop_licence', licence),
                 ('return_policy', return_policy)]
        for k, v in (('shop_name_ur', name_ur), ('shop_whatsapp', whatsapp),
                     ('shop_licence_category', licence_category),
                     ('shop_pharmacist_name', pharmacist_name),
                     ('shop_logo', logo)):
            if v is not None:
                pairs.append((k, v))
        for k, v in pairs:
            self.set_setting(k, str(v or '').strip())
        self.audit(staff_id, 'shop_settings_saved', str(name or ''))
        self.conn.commit()
        return self.shop_info()

    def pos_settings(self):
        """Settings screen ki tamam values (owner). FBR token mask shuda.
        Khali field khali hi rehti hai — kuch invent nahi hota."""
        shop = self.shop_info()
        return {
            # Dukaan
            'shop_name': self.get_setting('shop_name'),
            'shop_name_ur': shop['name_ur'], 'shop_address': shop['address'],
            'shop_phone': shop['phone'], 'shop_whatsapp': shop['whatsapp'],
            'shop_licence': shop['licence'],
            'shop_licence_category': shop['licence_category'],
            'shop_pharmacist_name': shop['pharmacist_name'],
            'shop_logo': shop['logo'], 'return_policy': shop['return_policy'],
            # Bill / Print
            'printer_size': self.get_setting('printer_size', '80') or '80',
            'auto_print': self._bool_setting('auto_print', False),
            'print_copies': int(num(self.get_setting('print_copies', '1'), 1) or 1),
            'cash_drawer': self._bool_setting('cash_drawer', True),
            'bill_language': shop['bill_language'],
            'bill_show_generic': shop['show_generic'],
            'bill_show_footer': shop['show_footer'],
            # Counter
            'default_qty_mode': self.get_setting('default_qty_mode', 'strip') or 'strip',
            'udhaar_limit': num(self.get_setting('udhaar_limit', '0')),
            'price_verify_required': self._bool_setting('price_verify_required', True),
            'expiry_alert_days': int(num(self.get_setting('expiry_alert_days', '30'), 30) or 30),
            'low_stock_default': int(num(self.get_setting('low_stock_default', '0'))),
            'sound_enabled': self._bool_setting('sound_enabled', True),
            # Upgrade 2026-12-15 hissa 2: Urdu awaz, loyalty, bill QR
            'voice_enabled': self._bool_setting('voice_enabled', True),
            'loyalty_enabled': self._bool_setting('loyalty_enabled', True),
            'loyalty_rs_per_point': num(self.get_setting(
                'loyalty_rs_per_point', '100'), 100) or 100,
            'loyalty_point_value_rs': num(self.get_setting(
                'loyalty_point_value_rs', '1'), 1),
            'loyalty_min_redeem': int(num(self.get_setting(
                'loyalty_min_redeem', '100'), 100) or 100),
            'bill_qr_enabled': self._bool_setting('bill_qr_enabled', True),
            # Tax / FBR (token mask, asal kabhi wapas nahi)
            'fbr': self.fbr_settings(),
            # Backup
            'auto_backup': self._bool_setting('auto_backup', False),
            'auto_backup_time': self.get_setting('auto_backup_time', '21:00') or '21:00',
            'backup_folder': self.get_setting('backup_folder'),
            'last_backup_at': self.get_setting('last_backup_at'),
            'last_backup_file': self.get_setting('last_backup_file'),
            'last_auto_backup_date': self.get_setting('last_auto_backup_date'),
            # Zaban / Theme
            'language': self.get_setting('ui_language', 'ur') or 'ur',
            'font_size': self.get_setting('ui_font_size', 'normal') or 'normal',
        }

    def public_settings(self):
        """Counter/pharmacist ko sirf kaam ki settings — FBR/NTN/token,
        backup folder aur udhaar limit hassas hain, yahan nahi aate."""
        s = self.pos_settings()
        keys = ('shop_name', 'shop_name_ur', 'shop_address', 'shop_phone',
                'shop_whatsapp', 'shop_licence', 'shop_licence_category',
                'shop_pharmacist_name', 'shop_logo', 'return_policy',
                'printer_size', 'auto_print', 'print_copies', 'cash_drawer',
                'bill_language', 'bill_show_generic', 'bill_show_footer',
                'default_qty_mode', 'price_verify_required',
                'expiry_alert_days', 'low_stock_default', 'sound_enabled',
                'voice_enabled', 'loyalty_enabled', 'loyalty_rs_per_point',
                'loyalty_point_value_rs', 'loyalty_min_redeem',
                'bill_qr_enabled', 'language', 'font_size')
        return {k: s[k] for k in keys}

    @staticmethod
    def _valid_phone(value):
        if not value:
            return True
        digits = re.sub(r'\D', '', normalize_digits(value))
        return bool(re.fullmatch(r'\+?[\d\s\-()]+', str(value))) \
            and 10 <= len(digits) <= 13

    def _valid_logo(self, value):
        if not value:
            return ''
        m = re.fullmatch(r'data:image/(png|jpeg|jpg|webp|gif);base64,([A-Za-z0-9+/=]+)',
                         str(value).strip())
        if not m:
            raise PosError('settings_logo_invalid')
        try:
            raw = base64.b64decode(m.group(2), validate=True)
        except Exception:
            raise PosError('settings_logo_invalid')
        if len(raw) > self.LOGO_MAX_BYTES:
            raise PosError('settings_logo_too_large')
        return str(value).strip()

    def save_pos_settings(self, data, staff_id=None, actor_role=None):
        """Settings save — validation ke saath, ghalti par kuch save nahi
        hota. data mein jo key na ho wo purani value par rehti hai.
        Price-verify OFF sirf owner kar sakta hai (endpoint bhi owner-only)."""
        data = dict(data or {})
        fbr_in = data.pop('fbr', None) or {}
        for k in ('fbr_enabled', 'fbr_mode', 'fbr_ntn', 'fbr_strn', 'fbr_pos_id',
                  'fbr_token', 'tax_enabled', 'tax_pct'):
            if k in data:
                fbr_in[k.replace('fbr_', '', 1) if k != 'tax_enabled'
                       and k != 'tax_pct' else k] = data.pop(k)
        cur = self.pos_settings()
        merged = {**cur, **{k: v for k, v in data.items() if k in cur and k != 'fbr'}}

        def text(key, limit=300):
            v = str(merged.get(key) or '').strip()
            if len(v) > limit:
                raise PosError('settings_text_too_long')
            return v

        def boolean(key):
            v = merged.get(key)
            return v is True or v == 1 or str(v).lower() in ('1', 'true', 'on', 'yes')

        def choice(key, options, error):
            v = str(merged.get(key) or '').strip()
            if v not in options:
                raise PosError(error)
            return v

        def number(key, lo, hi, error, integer=False):
            raw = merged.get(key)
            if raw in ('', None):
                raw = 0
            try:
                v = float(normalize_digits(raw))
            except Exception:
                raise PosError(error)
            if v < lo or v > hi or (integer and v != int(v)):
                raise PosError(error)
            return int(v) if integer else round(v, 2)

        out = {
            'shop_name': text('shop_name'), 'shop_name_ur': text('shop_name_ur'),
            'shop_address': text('shop_address', 500),
            'shop_phone': text('shop_phone', 30),
            'shop_whatsapp': text('shop_whatsapp', 30),
            'shop_licence': text('shop_licence', 60),
            'shop_licence_category': choice('shop_licence_category',
                                             self.LICENCE_CATEGORIES,
                                             'settings_licence_category_invalid'),
            'shop_pharmacist_name': text('shop_pharmacist_name'),
            'shop_logo': self._valid_logo(merged.get('shop_logo') or ''),
            'return_policy': text('return_policy', 1000),
            'printer_size': choice('printer_size', ('58', '80', 'A4'),
                                    'settings_printer_size_invalid'),
            'auto_print': boolean('auto_print'),
            'print_copies': number('print_copies', 1, 3,
                                    'settings_copies_invalid', integer=True),
            'cash_drawer': boolean('cash_drawer'),
            'bill_language': choice('bill_language', ('ur', 'en'),
                                     'settings_bill_language_invalid'),
            'bill_show_generic': boolean('bill_show_generic'),
            'bill_show_footer': boolean('bill_show_footer'),
            'default_qty_mode': choice('default_qty_mode',
                                        ('unit', 'strip', 'pack'),
                                        'settings_qty_mode_invalid'),
            'udhaar_limit': number('udhaar_limit', 0, 100000000,
                                    'settings_udhaar_limit_invalid'),
            'price_verify_required': boolean('price_verify_required'),
            'expiry_alert_days': number('expiry_alert_days', 1, 365,
                                         'settings_expiry_days_invalid', integer=True),
            'low_stock_default': number('low_stock_default', 0, 100000,
                                         'settings_low_stock_invalid', integer=True),
            'sound_enabled': boolean('sound_enabled'),
            'voice_enabled': boolean('voice_enabled'),
            'loyalty_enabled': boolean('loyalty_enabled'),
            'loyalty_rs_per_point': number(
                'loyalty_rs_per_point', 1, 100000,
                'settings_loyalty_invalid'),
            'loyalty_point_value_rs': number(
                'loyalty_point_value_rs', 0, 1000,
                'settings_loyalty_invalid'),
            'loyalty_min_redeem': number(
                'loyalty_min_redeem', 1, 100000,
                'settings_loyalty_invalid', integer=True),
            'bill_qr_enabled': boolean('bill_qr_enabled'),
            'auto_backup': boolean('auto_backup'),
            'auto_backup_time': text('auto_backup_time', 5),
            'backup_folder': text('backup_folder', 500),
            'language': choice('language', ('ur', 'en'),
                                'settings_language_invalid'),
            'font_size': choice('font_size', ('normal', 'large'),
                                 'settings_font_size_invalid'),
        }
        if not self._valid_phone(out['shop_phone']):
            raise PosError('settings_phone_invalid')
        if not self._valid_phone(out['shop_whatsapp']):
            raise PosError('settings_whatsapp_invalid')
        if not re.fullmatch(r'([01]\d|2[0-3]):[0-5]\d', out['auto_backup_time']):
            raise PosError('settings_backup_time_invalid')
        if not out['price_verify_required'] and actor_role != 'owner':
            raise PosError('price_verify_owner_only')
        # FBR/Tax validation pehle (save_fbr_settings khud bhi check karta hai)
        fbr_cur = cur['fbr']
        fbr_mode = str(fbr_in.get('mode', fbr_cur['mode']) or 'mock')
        if fbr_mode not in self.FBR_MODES:
            raise PosError('fbr_mode_invalid')
        tax_raw = fbr_in.get('tax_pct', fbr_cur['tax_pct'])
        tax_pct = 0.0 if tax_raw in ('', None) else num(tax_raw, -1)
        if tax_pct < 0 or tax_pct > 100:
            raise PosError('tax_pct_invalid')
        key_map = {'language': 'ui_language', 'font_size': 'ui_font_size'}
        with self.lock:
            for k, v in out.items():
                stored = ('1' if v else '0') if isinstance(v, bool) else str(v)
                self.conn.execute(
                    "INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                    (key_map.get(k, k), stored))
            self.conn.commit()
        self.save_fbr_settings(
            enabled=bool(fbr_in.get('enabled', fbr_cur['enabled'])),
            mode=fbr_mode,
            ntn=fbr_in.get('ntn', fbr_cur['ntn']),
            strn=fbr_in.get('strn', fbr_cur['strn']),
            pos_id=fbr_in.get('pos_id', fbr_cur['pos_id']),
            shop_name=out['shop_name'],
            tax_enabled=bool(fbr_in.get('tax_enabled', fbr_cur['tax_enabled'])),
            tax_pct=tax_pct,
            token=fbr_in.get('token') or None, staff_id=staff_id)
        self.audit(staff_id, 'pos_settings_saved',
                   'price_verify=OFF (owner)' if not out['price_verify_required']
                   else 'settings updated')
        self.conn.commit()
        return self.pos_settings()

    FBR_MODES = ('off', 'mock', 'sandbox')

    def fbr_settings(self):
        """Screen ke liye settings — token hamesha mask, asal kabhi wapas nahi."""
        token = self._decrypt_secret(self.get_setting('fbr_token_enc'))
        return {
            'enabled': self.get_setting('fbr_enabled', '0') == '1',
            'mode': self.get_setting('fbr_mode', 'mock'),
            'ntn': self.get_setting('fbr_ntn'),
            'strn': self.get_setting('fbr_strn'),
            'pos_id': self.get_setting('fbr_pos_id'),
            'shop_name': self.get_setting('shop_name'),
            'tax_enabled': self.get_setting('tax_enabled', '0') == '1',
            'tax_pct': num(self.get_setting('tax_pct', '0')),
            'token_set': bool(token),
            'token_masked': ('****' + token[-4:]) if len(token) >= 4 else ('****' if token else ''),
        }

    def save_fbr_settings(self, enabled=False, mode='mock', ntn='', strn='',
                          pos_id='', shop_name='', tax_enabled=False,
                          tax_pct=0, token=None, staff_id=None):
        if mode not in self.FBR_MODES:
            raise PosError('fbr_mode_invalid')
        if num(tax_pct) < 0 or num(tax_pct) > 100:
            raise PosError('tax_pct_invalid')
        for k, v in [('fbr_enabled', '1' if enabled else '0'), ('fbr_mode', mode),
                     ('fbr_ntn', str(ntn or '').strip()), ('fbr_strn', str(strn or '').strip()),
                     ('fbr_pos_id', str(pos_id or '').strip()),
                     ('shop_name', str(shop_name or '').strip()),
                     ('tax_enabled', '1' if tax_enabled else '0'),
                     ('tax_pct', str(num(tax_pct)))]:
            self.conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (k, v))
        if token:  # khali token = purana mehfooz, badalna ho to naya likho
            self.conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('fbr_token_enc',?)",
                              (self._encrypt_secret(token),))
        self.audit(staff_id, 'fbr_settings_saved', f"mode={mode} enabled={bool(enabled)}")
        self.conn.commit()
        return self.fbr_settings()

    def fbr_enqueue(self, sale):
        """Sale ko FBR queue mein dalo. FBR band ho to kuch nahi hota.
        Asal FBR server ko yahan se kabhi kuch nahi bheja jata."""
        cfg = self.fbr_settings()
        if not cfg['enabled'] or cfg['mode'] == 'off':
            return None
        payload = {
            'sellerNTNCNIC': cfg['ntn'], 'sellerSTRN': cfg['strn'],
            'posId': cfg['pos_id'], 'invoiceRefNo': f"POS-{sale['sale_id']}",
            'invoiceDate': sale['created_at'][:10],
            'total': sale['total'], 'taxAmount': sale.get('tax_amount', 0),
            'items': [{'description': i['brand'], 'quantity': i['qty_units'],
                       'valueSalesExcludingST': i['line_total']} for i in sale['items']],
            'mode': cfg['mode'],
        }
        cur = self.conn.execute(
            """INSERT OR IGNORE INTO fbr_queue(sale_id,status,mode,payload_json,created_at)
               VALUES(?,?,?,?,?)""",
            (sale['sale_id'], 'pending', cfg['mode'], json.dumps(payload),
             datetime.now().isoformat(timespec='seconds')))
        self.conn.commit()
        return self.one("SELECT * FROM fbr_queue WHERE sale_id=?", (sale['sale_id'],))

    def fbr_queue_list(self, status=None, limit=100):
        if status:
            return self.q("SELECT * FROM fbr_queue WHERE status=? ORDER BY id DESC LIMIT ?",
                          (status, int(limit)))
        return self.q("SELECT * FROM fbr_queue ORDER BY id DESC LIMIT ?", (int(limit),))

    def fbr_queue_counts(self):
        rows = self.q("SELECT status, COUNT(*) n FROM fbr_queue GROUP BY status")
        out = {'pending': 0, 'sent': 0, 'failed': 0}
        for r in rows:
            out[r['status']] = r['n']
        return out

    def fbr_process_queue(self, limit=50):
        """Queue chalao. Mock mode: MOCK number bana kar sent mark (asal FBR
        ko kuch nahi gaya, number par MOCK wazeh hai). Sandbox mode:
        credentials/static IP ke baghair pending rehti hai, error note ke
        saath — asal server ko kuch nahi bheja jata is version mein."""
        cfg = self.fbr_settings()
        result = {'processed': 0, 'sent': 0, 'pending': 0, 'failed': 0, 'mode': cfg['mode']}
        if not cfg['enabled'] or cfg['mode'] == 'off':
            result['note'] = 'fbr_off'
            return result
        rows = self.q("SELECT * FROM fbr_queue WHERE status IN ('pending','failed') "
                      "ORDER BY id LIMIT ?", (int(limit),))
        for row in rows:
            result['processed'] += 1
            attempts = row['attempts'] + 1
            if cfg['mode'] == 'mock':
                stamp = datetime.now().strftime('%d%m%y%H%M%S')
                pos = (cfg['pos_id'] or 'MOCKPOS')[:6].upper()
                number = f"MOCK-{pos}-{stamp}-{row['sale_id']:04d}"
                qr = f"FBR-MOCK|{number}|Sale:{row['sale_id']}"
                self.conn.execute(
                    """UPDATE fbr_queue SET status='sent', fbr_invoice_no=?, qr_payload=?,
                       attempts=?, last_error='', sent_at=? WHERE id=?""",
                    (number, qr, attempts, datetime.now().isoformat(timespec='seconds'), row['id']))
                result['sent'] += 1
            else:  # sandbox-ready: credentials ke baghair rukti hai
                token = self._decrypt_secret(self.get_setting('fbr_token_enc'))
                missing = [n for n, v in [('NTN', cfg['ntn']), ('POS ID', cfg['pos_id']),
                                          ('token', token)] if not v]
                error = ('sandbox_credentials_missing:' + ','.join(missing)) if missing                     else 'sandbox_live_send_not_enabled'
                self.conn.execute(
                    "UPDATE fbr_queue SET status='pending', attempts=?, last_error=? WHERE id=?",
                    (attempts, error, row['id']))
                result['pending'] += 1
        self.conn.commit()
        return result

    def fbr_for_sale(self, sale_id):
        return self.one("SELECT * FROM fbr_queue WHERE sale_id=?", (sale_id,))

    # ---- catalogue / stock ----
    def add_medicine(self, **kw):
        actor_id = kw.pop('staff_id', None)
        if kw.get('generic') and not kw.get('generic_key'):
            g, gk, st = normalize_generic(kw['generic'], kw.get('strength', ''))
            kw['generic'], kw['generic_key'] = g, gk
            kw.setdefault('strength', st)
        if not kw.get('unit_name'):
            kw['unit_name'] = 'tablet'
        # Red-team validation: zero/negative qeemat ya pack=0 par muft/
        # negative bill banta tha; duplicate barcode par scan ghalat
        # dawaai khol sakta hai. Catalogue import is raste se nahi aata.
        if not str(kw.get('brand') or '').strip():
            raise PosError("brand_required")
        for field in ('pack_units', 'strip_units'):
            if kw.get(field) is not None and (
                    not _finite(kw[field]) or int(num(kw[field])) <= 0):
                raise PosError("pack_units_invalid")
            if kw.get(field) is not None:
                kw[field] = int(num(kw[field]))
        for field in ('mrp_pack', 'sale_price_pack'):
            if kw.get(field) is not None and (
                    not _finite(kw[field]) or num(kw[field]) < 0):
                raise PosError("price_invalid")
        barcode = str(kw.get('barcode') or '').strip()
        kw['barcode'] = barcode
        if barcode and self.one(
                "SELECT id FROM medicines WHERE barcode=?", (barcode,)):
            raise PosError("barcode_duplicate")
        cols = ['brand','generic','generic_key','strength','dosage_form','company','barcode','pack_units','strip_units','unit_name','mrp_pack',
                'sale_price_pack','low_stock_units','requires_prescription','controlled','demo','catalogue_status','item_category','warranty_note']
        kw.setdefault('item_category', 'Medicine')
        vals = [kw.get(c) for c in cols]
        cur = self.conn.execute(f"INSERT INTO medicines({','.join(cols)}) VALUES({','.join('?'*len(cols))})", vals)
        if actor_id:
            self.audit(actor_id, 'medicine_added', str(kw.get('brand') or ''))
        self.conn.commit(); return cur.lastrowid

    VERIFIED_STATUSES = ('Pakistan-available', 'Nayi (recent launch)')

    def search_medicines(self, text, include_verify=False, item_category=''):
        """Counter search: default sirf verified (Pakistan-available + Nayi)
        aur dukaan ki apni/demo dawaaiyan. 'Verify karna hai' wali sirf
        include_verify=True par, warning badge ke saath UI mein."""
        # LIKE wildcard (% _) escape: '%' search par tamam dawaaiyan
        # nahi aani chahiyein (red-team); asal naam wala %/_ bhi chale.
        esc = text.strip().replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        t = f"%{esc}%"
        prefix = f"{esc}%"
        status_sql = "" if include_verify else """ AND (m.catalogue_status IN
            ('Pakistan-available','Nayi (recent launch)')
            OR m.catalogue_status IS NULL OR m.catalogue_status='')"""
        # Smooth flow ranking: exact barcode sab se upar, phir brand-prefix,
        # phir generic-prefix, phir sab se zyada bikne wali (sale_items),
        # phir stock. Counter par pehla match hi aam tor par sahi hota hai.
        cat_sql = " AND COALESCE(NULLIF(m.item_category,''),'Medicine')=?" if item_category else ""
        cat_params = (item_category,) if item_category else ()
        rows = self.q(f"""SELECT m.*, COALESCE(SUM(CASE WHEN b.expiry_date>=date('now') THEN b.qty_units ELSE 0 END),0) AS stock_units,
            MIN(CASE WHEN b.qty_units>0 AND b.expiry_date>=date('now') THEN b.expiry_date END) AS nearest_expiry,
            COALESCE((SELECT SUM(si.qty_units) FROM sale_items si
                      WHERE si.medicine_id=m.id),0) AS sold_units
            FROM medicines m LEFT JOIN batches b ON b.medicine_id=m.id
            WHERE (m.brand LIKE ? ESCAPE '\\' OR m.brand_original LIKE ? ESCAPE '\\' OR m.generic LIKE ? ESCAPE '\\'
                   OR m.barcode=? OR m.company LIKE ? ESCAPE '\\')
            {status_sql}{cat_sql}
            GROUP BY m.id
            ORDER BY (CASE WHEN ?<>'' AND m.barcode=? THEN 1 ELSE 0 END) DESC,
              CASE WHEN m.brand LIKE ? ESCAPE '\\' THEN 0
                   WHEN m.generic LIKE ? ESCAPE '\\' THEN 1 ELSE 2 END,
              sold_units DESC, stock_units DESC, m.brand LIMIT 50""",
            (t, t, t, text.strip(), t) + cat_params + (text.strip(), text.strip(), prefix, prefix))
        for r in rows:
            r['effective_low_stock_units'] = self.effective_low_stock_limit(r)
        return rows

    def alternatives(self, medicine_id, include_verify=False, limit=20):
        """Same-generic doosri brands (sirf Pakistan catalogue), stock/qeemat ke saath.
        Generic khali ho to koi alternative nahi — andaza nahi lagaya jata."""
        med = self.one("SELECT * FROM medicines WHERE id=?", (medicine_id,))
        if not med or not (med.get('generic_key') or '').strip():
            return {'medicine': med, 'alternatives': []}
        status_sql = "" if include_verify else """ AND (m.catalogue_status IN
            ('Pakistan-available','Nayi (recent launch)')
            OR m.catalogue_status IS NULL OR m.catalogue_status='')"""
        rows = self.q(f"""SELECT m.*, COALESCE(SUM(CASE WHEN b.expiry_date>=date('now') THEN b.qty_units ELSE 0 END),0) AS stock_units,
            MIN(CASE WHEN b.qty_units>0 AND b.expiry_date>=date('now') THEN b.expiry_date END) AS nearest_expiry
            FROM medicines m LEFT JOIN batches b ON b.medicine_id=m.id
            WHERE m.generic_key=? AND m.id<>? {status_sql}
            GROUP BY m.id ORDER BY stock_units DESC, m.brand LIMIT ?""",
            (med['generic_key'], medicine_id, int(limit)))
        return {'medicine': med, 'alternatives': rows}

    def by_barcode(self, code):
        # Scanner safety: SIRF exact barcode. Fuzzy/partial match par
        # ghalat dawaai cart mein ja sakti hai — is liye koi fallback nahi.
        code = (code or '').strip()
        if not code:
            return None
        # Seedha exact-barcode lookup (index se) — pehle fuzzy search chala
        # kar filter hota tha, jo bare catalogue/history par scanner ko
        # sust karta tha. Wapsi wohi fields jo search deta hai.
        row = self.one("""SELECT m.*,
            COALESCE(SUM(CASE WHEN b.expiry_date>=date('now') THEN b.qty_units ELSE 0 END),0) AS stock_units,
            MIN(CASE WHEN b.qty_units>0 AND b.expiry_date>=date('now') THEN b.expiry_date END) AS nearest_expiry,
            COALESCE((SELECT SUM(si.qty_units) FROM sale_items si
                      WHERE si.medicine_id=m.id),0) AS sold_units
            FROM medicines m LEFT JOIN batches b ON b.medicine_id=m.id
            WHERE m.barcode=? GROUP BY m.id""", (code,))
        if row:
            row['effective_low_stock_units'] = self.effective_low_stock_limit(row)
        return row

    def receive_goods(self, medicine_id, batch_no, expiry_date, qty_units, cost_per_unit,
                      supplier_id=None, staff_id=None, tp_per_unit=None,
                      discount_pct=0, bonus_qty=0, other_cost=0, scheme_note=''):
        """Goods receive. Distributor hisaab (CEO 30 din): TP (trade price
        per unit) + discount % + bonus qty (10+1 jaisi scheme: khareedi qty
        alag, bonus alag) + doosra kharcha. Landed cost = kul payable /
        (khareedi + bonus) — munafa asal laagat par banta hai.
        TP na diya jaye to purana tareeqa (qty x cost_per_unit) chalta hai."""
        # Red-team: expiry 'abc'/'2026-99-99', ghost medicine/supplier,
        # negative cost/other_cost (payable negative, khata ulta) sab
        # qabool thay; 'abc' expiry string compare mein aaj se aage
        # par kar expired-jaisi stock bik bhi gayi. Past expiry jaan
        # boojh kar allowed hai (expiry claim stock record).
        if not all(_finite(v) for v in (qty_units, bonus_qty, cost_per_unit,
                                         discount_pct, other_cost)) or (
                tp_per_unit is not None and not _finite(tp_per_unit)):
            raise PosError("amount_invalid")
        qty = int(num(qty_units))
        bonus = int(num(bonus_qty))
        if qty <= 0: raise PosError("qty_zero")
        if bonus < 0: raise PosError("bonus_negative")
        if num(cost_per_unit) < 0 or num(other_cost) < 0 or (
                tp_per_unit is not None and num(tp_per_unit) < 0):
            raise PosError("amount_negative")
        if not expiry_date: raise PosError("expiry_required")
        try:
            expiry_date = date.fromisoformat(str(expiry_date).strip()).isoformat()
        except ValueError:
            raise PosError("expiry_invalid")
        if not self.one("SELECT id FROM medicines WHERE id=?",
                        (medicine_id,)):
            raise PosError("medicine_not_found")
        if supplier_id and not self.one(
                "SELECT id FROM suppliers WHERE id=?", (supplier_id,)):
            raise PosError("supplier_not_found")
        if tp_per_unit is not None and num(tp_per_unit) > 0:
            tp = num(tp_per_unit)
            disc_pct = num(discount_pct)
            if disc_pct < 0 or disc_pct > 100: raise PosError("discount_invalid")
            gross = qty * tp
            discount_amount = round(gross * disc_pct / 100, 2)
            payable = round(gross - discount_amount + num(other_cost), 2)
            total_qty = qty + bonus
            landed = round(payable / total_qty, 4) if total_qty else 0
        else:
            tp, disc_pct, discount_amount = num(cost_per_unit), 0.0, 0.0
            total_qty = qty + bonus
            payable = round(qty * tp + num(other_cost), 2)
            landed = round(payable / total_qty, 4) if total_qty else tp
        cur = self.conn.execute(
            "INSERT INTO batches(medicine_id,batch_no,expiry_date,qty_units,cost_per_unit,supplier_id,received_date,bonus_qty) VALUES(?,?,?,?,?,?,?,?)",
            (medicine_id, batch_no, expiry_date, total_qty, landed, supplier_id,
             date.today().isoformat(), bonus))
        bid = cur.lastrowid
        self.conn.execute(
            """INSERT INTO goods_receipts(supplier_id,medicine_id,batch_id,qty_units,
               cost_per_unit,created_at,staff_id,purchased_qty,bonus_qty,tp_per_unit,
               discount_pct,discount_amount,other_cost,payable,landed_cost_per_unit,scheme_note)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (supplier_id, medicine_id, bid, total_qty, landed,
             datetime.now().isoformat(timespec='seconds'), staff_id, qty, bonus, tp,
             disc_pct, discount_amount, num(other_cost), payable, landed,
             str(scheme_note or '')))
        if supplier_id:  # supplier khata: asal payable (bonus muft, khata mein nahi)
            note = 'Goods receive'
            if bonus:
                note += f' (bonus {bonus} muft)'
            if disc_pct:
                note += f' discount {disc_pct:g}%'
            self._khata('supplier', supplier_id, 'debit', payable, note, f'GR-{bid}')
        self.audit(staff_id, 'goods_received',
                   f"medicine={medicine_id} batch={batch_no} qty={total_qty} payable={payable}")
        self.conn.commit(); return bid

    def purchase_receipts(self, limit=50):
        return self.q("""SELECT g.*, m.brand, m.generic, s.name AS supplier_name,
            b.batch_no, b.expiry_date FROM goods_receipts g
            JOIN medicines m ON m.id=g.medicine_id
            LEFT JOIN suppliers s ON s.id=g.supplier_id
            LEFT JOIN batches b ON b.id=g.batch_id
            ORDER BY g.id DESC LIMIT ?""", (int(limit),))

    def expiry_claims(self, within_days=90, today=None):
        """Distributor expiry claim/return list (upgrade 2026-12-15):
        expire shuda + jald expire honay wali stock, supplier-wise rakam
        (qty x landed cost), har supplier ka tayyar WhatsApp message +
        print text. Auto-send NAHI — staff khud bheje/print kare."""
        today_d = self._as_day(today)
        rows = self.q("""SELECT b.*, m.brand, m.generic, m.strength, m.pack_units,
            s.name AS supplier_name, s.phone AS supplier_phone,
            CAST(julianday(b.expiry_date)-julianday(?) AS INTEGER) AS days_left,
            ROUND(b.qty_units*b.cost_per_unit,2) AS claim_value
            FROM batches b JOIN medicines m ON m.id=b.medicine_id
            LEFT JOIN suppliers s ON s.id=b.supplier_id
            WHERE b.qty_units>0
              AND CAST(julianday(b.expiry_date)-julianday(?) AS INTEGER)<=?
            ORDER BY s.name, b.expiry_date""",
            (today_d.isoformat(), today_d.isoformat(), int(within_days)))
        shop = self.shop_info()['name']
        by_supplier = {}
        for r in rows:
            r['status'] = 'expired' if r['days_left'] < 0 else 'near_expiry'
            key = r['supplier_id'] or 0
            g = by_supplier.setdefault(key, {
                'supplier_id': r['supplier_id'],
                'supplier': r['supplier_name'] or 'Supplier maloom nahi',
                'phone': r['supplier_phone'] or '', 'batches': 0, 'qty': 0,
                'claim_value': 0.0, 'expired_value': 0.0,
                'near_expiry_value': 0.0, 'items': []})
            g['batches'] += 1
            g['qty'] += r['qty_units']
            g['claim_value'] = round(g['claim_value'] + r['claim_value'], 2)
            g['expired_value' if r['days_left'] < 0 else 'near_expiry_value'] = \
                round(g['expired_value' if r['days_left'] < 0
                        else 'near_expiry_value'] + r['claim_value'], 2)
            g['items'].append(r)
        groups = []
        for g in by_supplier.values():
            lines = [f"Assalam-o-Alaikum, {shop} se expiry claim/return ki list hai "
                     f"({today_d.isoformat()}):"]
            for i, r in enumerate(g['items'], 1):
                halat = (f"EXPIRE ho chuki ({-r['days_left']} din pehle)"
                         if r['days_left'] < 0
                         else f"{r['days_left']} din mein expire")
                lines.append(
                    f"{i}. {r['brand']}"
                    + (f" {r['strength']}" if r.get('strength') else '')
                    + f" — Batch {r['batch_no']}, Expiry {r['expiry_date']} ({halat}), "
                      f"Qty {r['qty_units']} units, Claim Rs {r['claim_value']:,.2f}")
            lines.append(f"Kul claim: Rs {g['claim_value']:,.2f} "
                         f"({g['batches']} batch, {g['qty']} units). "
                         "Baraye meharbani return/claim ka tareeqa confirm kar dein. Shukriya!")
            g['message'] = '\n'.join(lines)
            g['wa_link'] = whatsapp_link(g['phone'], g['message']) \
                if g['supplier_id'] else ''
            g['print_text'] = self._report_print_text(
                'EXPIRY CLAIM / RETURN LIST',
                [f"Supplier: {g['supplier']}"
                 + (f" ({g['phone']})" if g['phone'] else ''),
                 f"Date: {today_d.isoformat()}  |  Agle {int(within_days)} din "
                 "mein expire + expire shuda",
                 '-' * 64]
                + [f"{r['brand'][:30]:30s} Batch {str(r['batch_no'])[:12]:12s} "
                   f"Exp {r['expiry_date']} Qty {r['qty_units']:>6} "
                   f"Rs {r['claim_value']:>10,.2f}" for r in g['items']]
                + ['-' * 64,
                   f"Kul claim: Rs {g['claim_value']:,.2f} "
                   f"(expire shuda Rs {g['expired_value']:,.2f} + "
                   f"qareeb expiry Rs {g['near_expiry_value']:,.2f})",
                   'Note: Rakam qty x landed cost hai. Distributor ki policy '
                   'ke mutabiq claim confirm karein.'])
            groups.append(g)
        groups.sort(key=lambda g: -g['claim_value'])
        return {'rows': rows, 'by_supplier': groups,
                'total_claim_value': round(sum(r['claim_value'] for r in rows), 2),
                'within_days': int(within_days), 'date': today_d.isoformat()}

    def adjust_stock(self, batch_id, delta_units, reason, staff_id=None):
        if not _finite(delta_units): raise PosError("qty_invalid")
        if not (reason or '').strip(): raise PosError("reason_required")
        with self.lock:
            b = self.one("SELECT * FROM batches WHERE id=?", (batch_id,))
            if not b: raise PosError("batch_not_found")
            cur = self.conn.execute(
                "UPDATE batches SET qty_units=qty_units+? WHERE id=? AND qty_units+?>=0",
                (int(delta_units), batch_id, int(delta_units)))
            if cur.rowcount != 1:
                self.conn.rollback(); raise PosError("stock_negative")
            self.conn.execute("INSERT INTO adjustments(batch_id,delta_units,reason,staff_id,created_at) VALUES(?,?,?,?,?)",
                (batch_id, int(delta_units), reason.strip(), staff_id, datetime.now().isoformat(timespec='seconds')))
            self.audit(staff_id, 'stock_adjusted',
                       f"batch={batch_id} delta={int(delta_units)} wajah={reason.strip()}")
            self.conn.commit()

    def stock_list(self, stocked_only=True):
        """Default sirf wo dawaaiyan jin ka kabhi batch aaya ho (catalogue ki
        2,000+ zero-stock rows stock page/low-stock ko na bhar dein)."""
        where = "WHERE EXISTS (SELECT 1 FROM batches bx WHERE bx.medicine_id=m.id)" if stocked_only else ""
        rows = self.q(f"""SELECT m.*, COALESCE(SUM(b.qty_units),0) AS stock_units,
            COALESCE(SUM(CASE WHEN b.expiry_date<date('now') THEN b.qty_units ELSE 0 END),0) AS expired_units
            FROM medicines m LEFT JOIN batches b ON b.medicine_id=m.id {where}
            GROUP BY m.id ORDER BY m.brand""")
        for r in rows:
            r['effective_low_stock_units'] = self.effective_low_stock_limit(r)
        return rows

    def batches(self, medicine_id=None):
        sql = """SELECT b.*, m.brand, m.generic, m.demo,
            CAST(julianday(b.expiry_date)-julianday(date('now')) AS INTEGER) AS days_left
            FROM batches b JOIN medicines m ON m.id=b.medicine_id"""
        args = ()
        if medicine_id: sql += " WHERE b.medicine_id=?"; args = (medicine_id,)
        return self.q(sql + " ORDER BY b.expiry_date", args)

    def expiry_alerts(self):
        """Buckets 30/60/90 barqarar; 'alert' Settings ke expiry_alert_days
        ke andar wale batch (dashboard ka near-expiry isi se banta hai)."""
        days = int(num(self.get_setting('expiry_alert_days', '30'), 30) or 30)
        out = {'expired': [], 'd30': [], 'd60': [], 'd90': [],
               'alert': [], 'alert_days': days}
        for b in self.batches():
            if b['qty_units'] <= 0: continue
            d = b['days_left']
            if d < 0: out['expired'].append(b)
            elif d <= 30: out['d30'].append(b)
            elif d <= 60: out['d60'].append(b)
            elif d <= 90: out['d90'].append(b)
            if 0 <= d <= days: out['alert'].append(b)
        return out

    def effective_low_stock_limit(self, med):
        """Wazeh tareeqa: dawaai ki apni limit ya Settings ka default —
        jo zyada ho wahi alert limit hai. Default 0 = purana rawaiya."""
        return max(int(med.get('low_stock_units') or 0),
                   int(num(self.get_setting('low_stock_default', '0'))))

    def low_stock(self):
        out = []
        for m in self.stock_list():
            m['effective_low_stock_units'] = self.effective_low_stock_limit(m)
            if m['stock_units'] - m['expired_units'] <= m['effective_low_stock_units']:
                out.append(m)
        return out

    # ---- sale (FEFO, expired blocked, discount limit, Rx/controlled) ----
    @staticmethod
    def units_for(med, qty, mode):
        qty = num(qty)
        if mode == 'pack': return int(round(qty * med['pack_units']))
        if mode == 'strip': return int(round(qty * med['strip_units']))
        return int(round(qty))

    def create_sale(self, staff, items, discount_pct=0, paid=0, payment_method='cash',
                    customer_id=None, patient_name='', doctor_name=''):
        """items: [{medicine_id, qty, mode}] mode=pack|strip|unit.
        Poori sale ek lock ke andar: do counter ek saath bill karein to
        stock/invoice number race nahi hota."""
        with self.lock:
            return self._create_sale_locked(staff, items, discount_pct, paid,
                payment_method, customer_id, patient_name, doctor_name)

    def _create_sale_locked(self, staff, items, discount_pct=0, paid=0,
                            payment_method='cash', customer_id=None,
                            patient_name='', doctor_name=''):
        # Licence: 60 din se zyada expiry guzar jaye to naya bill band.
        # Data (purana bill/khata/report/stock) kabhi band nahi hota.
        lic = self.licence_status()
        if not lic['can_sell']:
            raise PosError("licence_blocked")
        # Red-team: NaN discount par total NaN, Infinity paid par change
        # Infinity bill ban gaya tha — paisay finite lazmi.
        if not _finite(discount_pct) or not _finite(paid):
            raise PosError("amount_invalid")
        discount_pct = num(discount_pct)
        if discount_pct < 0 or discount_pct > 100:
            raise PosError("discount_invalid")
        if num(paid) < 0:
            raise PosError("paid_negative")
        if discount_pct > num(staff.get('discount_limit_pct')):
            raise PosError("discount_limit")
        if not items: raise PosError("cart_empty")
        if customer_id and not self.one(
                "SELECT id FROM customers WHERE id=?", (customer_id,)):
            # Ghost customer par udhaar khata hawa mein ban jata tha.
            raise PosError("customer_not_found")
        # Tareekh peeche karne par expired dawaai na bike: expiry
        # jaanch licence last-seen wali effective tareekh par hai.
        today = max(date.today().isoformat(),
                    lic.get('effective_date') or '')
        plan, subtotal = [], 0.0
        need_rx = False
        rx_warnings = []  # Verify-class Rx: chetawani hai, sakht block nahi
        # F-01 fix: ek hi dawaai cart mein kai lines mein ho to pehle
        # units jama karo — warna wohi stock do dafa gin kar negative ho jata tha
        merged, order = {}, []
        for it in items:
            med0 = self.one("SELECT * FROM medicines WHERE id=?", (it['medicine_id'],))
            if not med0: raise PosError("medicine_not_found")
            if it.get('mode', 'unit') not in ('pack', 'strip', 'unit'):
                raise PosError("qty_mode_invalid")
            if not _finite(it.get('qty')):
                raise PosError("qty_invalid")
            units0 = self.units_for(med0, it['qty'], it.get('mode', 'unit'))
            if units0 <= 0: raise PosError("qty_zero")
            if med0['id'] not in merged:
                merged[med0['id']] = {'units': 0, 'breakdown': {}}
                order.append(med0['id'])
            merged[med0['id']]['units'] += units0
            mode0 = it.get('mode', 'unit')
            part = merged[med0['id']]['breakdown'].setdefault(
                mode0, {'mode': mode0, 'qty': 0, 'units': 0})
            part['qty'] = round(part['qty'] + num(it['qty']), 4)
            part['units'] += units0
        items = [{'medicine_id': mid, 'qty': merged[mid]['units'], 'mode': 'unit',
                  'sale_breakdown': list(merged[mid]['breakdown'].values())}
                 for mid in order]
        for it in items:
            med = self.one("SELECT * FROM medicines WHERE id=?", (it['medicine_id'],))
            if not med: raise PosError("medicine_not_found")
            if not med.get('price_verified', 1) and \
                    self._bool_setting('price_verify_required', True):
                # Imported qeemat (purani ho sakti hai) verify kiye baghair
                # billing band — sirf owner Settings se ye hifazat band
                # kar sakta hai (default ON, warning ke saath)
                raise PosError("price_not_verified")
            units = self.units_for(med, it['qty'], it.get('mode', 'unit'))
            if units <= 0: raise PosError("qty_zero")
            if med['requires_prescription'] or med['controlled']: need_rx = True
            elif med.get('rx_warning'):
                rx_warnings.append({'brand': med['brand'],
                                    'rx_class': med.get('rx_class', '')})
            if not _finite(med['sale_price_pack']) \
                    or num(med['sale_price_pack']) <= 0 \
                    or int(num(med['pack_units'])) <= 0:
                # Zero/negative qeemat ya pack=0 par muft/negative bill
                # band — pehle qeemat theek/verify karo.
                raise PosError("price_invalid")
            unit_price = med['sale_price_pack'] / med['pack_units']
            # FEFO: earliest expiry first, expired never allocated.
            # GLOB: purani garbage expiry ('abc') wali batch kabhi na bike.
            avail = self.q("SELECT * FROM batches WHERE medicine_id=? AND qty_units>0 AND expiry_date>=? AND expiry_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]' ORDER BY expiry_date, id",
                           (med['id'], today))
            left, alloc = units, []
            for b in avail:
                take = min(left, b['qty_units'])
                if take: alloc.append((b, take)); left -= take
                if left == 0: break
            if left > 0:
                expired_qty = self.one("SELECT COALESCE(SUM(qty_units),0) s FROM batches WHERE medicine_id=? AND expiry_date<?",
                                       (med['id'], today))['s']
                raise PosError("expired_only" if expired_qty >= left else "insufficient_stock")
            subtotal += units * unit_price
            plan.append((med, units, unit_price, alloc, it.get('sale_breakdown', [])))
        if need_rx and not (patient_name.strip() and doctor_name.strip()):
            raise PosError("prescription_required")
        discount_amount = round(subtotal * discount_pct / 100, 2)
        # Tax/GST settings se, default band — rate owner/tax advisor bharega
        tax_pct = num(self.get_setting('tax_pct', '0')) \
            if self.get_setting('tax_enabled', '0') == '1' else 0.0
        tax_amount = round((subtotal - discount_amount) * tax_pct / 100, 2)
        total = round(subtotal - discount_amount + tax_amount, 2)
        paid = round(num(paid), 2)
        # QA paisay bug fix: paid < total matlab udhaar — customer chuna
        # lazmi hai, warna paisa bhi gaya aur khata record bhi nahi banta tha.
        if paid < total - 0.005 and not customer_id:
            raise PosError("udhaar_customer_required")
        # Udhaar limit (Settings, 0 = koi limit nahi): purana balance +
        # is bill ka udhaar limit se zyada ho to bill ruk jata hai
        udhaar_limit = num(self.get_setting('udhaar_limit', '0'))
        due_now = round(max(total - paid, 0), 2)
        if udhaar_limit > 0 and customer_id and due_now > 0:
            balance_now = self.khata_balance('customer', customer_id)
            if balance_now + due_now > udhaar_limit + 0.005:
                raise PosError("udhaar_limit_exceeded")
        now = datetime.now().isoformat(timespec='seconds')
        rx_id = None
        if need_rx:
            cur = self.conn.execute("INSERT INTO prescriptions(customer_name,doctor_name,rx_date,notes,created_at) VALUES(?,?,?,?,?)",
                                    (patient_name.strip(), doctor_name.strip(), today, '', now))
            rx_id = cur.lastrowid
        cur = self.conn.execute("INSERT INTO sales(staff_id,customer_id,prescription_id,created_at,subtotal,discount_pct,discount_amount,total,paid,payment_method,tax_pct,tax_amount) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (staff['id'], customer_id, rx_id, now, round(subtotal, 2), discount_pct, discount_amount, total, paid, payment_method, tax_pct, tax_amount))
        sale_id = cur.lastrowid
        receipt_items = []
        for med, units, unit_price, alloc, sale_breakdown in plan:
            for b, take in alloc:
                cur = self.conn.execute(
                    "UPDATE batches SET qty_units=qty_units-? WHERE id=? AND qty_units>=?",
                    (take, b['id'], take))
                if cur.rowcount != 1:  # stock kabhi negative nahi
                    self.conn.rollback(); raise PosError("insufficient_stock")
                self.conn.execute("INSERT INTO sale_items(sale_id,medicine_id,batch_id,qty_units,unit_price,cost_per_unit,line_total) VALUES(?,?,?,?,?,?,?)",
                    (sale_id, med['id'], b['id'], take, unit_price, b['cost_per_unit'], round(take * unit_price, 2)))
                if med['controlled']:
                    self.conn.execute("INSERT INTO controlled_register(created_at,medicine_id,batch_id,qty_units,patient_name,doctor_name,prescription_id,staff_id,sale_id) VALUES(?,?,?,?,?,?,?,?,?)",
                        (now, med['id'], b['id'], take, patient_name.strip(), doctor_name.strip(), rx_id, staff['id'], sale_id))
            receipt_items.append({'brand': med['brand'], 'generic': med['generic'], 'qty_units': units,
                                  'unit_name': med['unit_name'], 'strength': med.get('strength',''),
                                  'unit_price': round(unit_price, 4),
                                  'pack_units': med['pack_units'], 'strip_units': med['strip_units'],
                                  'sale_breakdown': sale_breakdown,
                                  'line_total': round(units * unit_price, 2), 'demo': med['demo'],
                                  'batches': [{'batch_no': b['batch_no'], 'expiry_date': b['expiry_date'], 'qty': t} for b, t in alloc]})
        due = round(max(total - paid, 0), 2)        # Balance (udhaar)
        change = round(max(paid - total, 0), 2)     # Baqaya wapas
        if customer_id and due > 0:
            self._khata('customer', customer_id, 'debit', due, 'Udhaar sale', f'SALE-{sale_id}')
        self.audit(staff['id'], 'sale_created',
                   f"bill={sale_id} total={total} paid={paid} discount={discount_pct}%")
        if rx_warnings:
            self.audit(staff['id'], 'rx_warning_sale',
                       f"bill={sale_id} " + ', '.join(w['brand'] for w in rx_warnings))
        self.conn.commit()
        sale = {'sale_id': sale_id, 'created_at': now, 'items': receipt_items, 'subtotal': round(subtotal, 2),
                'discount_pct': discount_pct, 'discount_amount': discount_amount, 'total': total,
                'tax_pct': tax_pct, 'tax_amount': tax_amount, 'rx_warnings': rx_warnings,
                'paid': paid, 'due': due, 'balance': due, 'change': change,
                'customer_id': customer_id,
                'customer_name': (self.one("SELECT name FROM customers WHERE id=?",
                                           (customer_id,)) or {}).get('name', '')
                                 if customer_id else '',
                'patient_name': patient_name.strip(), 'doctor_name': doctor_name.strip(),
                'shop': self.shop_info(),
                'staff_name': staff['name'], 'prescription_id': rx_id}
        # FBR queue (band ho to None) — sale kabhi FBR ki wajah se nahi rukti
        fbr = self.fbr_enqueue(sale)
        if fbr:
            sale['fbr'] = {k: fbr[k] for k in ('status', 'mode', 'fbr_invoice_no', 'qr_payload')}
        return sale

    # ---- khata / cash ----
    def _khata(self, party_type, party_id, kind, amount, note, ref=''):
        self.conn.execute("INSERT INTO khata(party_type,party_id,kind,amount,note,created_at,ref) VALUES(?,?,?,?,?,?,?)",
            (party_type, party_id, kind, round(num(amount), 2), note, datetime.now().isoformat(timespec='seconds'), ref))

    def khata_entry(self, party_type, party_id, kind, amount, note='', staff_id=None):
        if not _finite(amount): raise PosError("amount_invalid")
        if num(amount) <= 0: raise PosError("amount_zero")
        if party_type not in ('customer', 'supplier') or kind not in ('debit', 'credit'):
            raise PosError("khata_invalid")
        table = 'customers' if party_type == 'customer' else 'suppliers'
        if not self.one(f"SELECT id FROM {table} WHERE id=?", (party_id,)):
            raise PosError("party_not_found")
        with self.lock:
            self._khata(party_type, party_id, kind, amount, note)
            self.audit(staff_id, 'khata_entry',
                       f"{party_type}={party_id} {kind} {num(amount)} {note}")
            self.conn.commit()

    def khata_balance(self, party_type, party_id):
        r = self.one("SELECT COALESCE(SUM(CASE WHEN kind='debit' THEN amount ELSE -amount END),0) b FROM khata WHERE party_type=? AND party_id=?",
                     (party_type, party_id))
        return round(r['b'], 2)

    def parties(self, party_type):
        table = 'customers' if party_type == 'customer' else 'suppliers'
        rows = self.q(f"SELECT * FROM {table} ORDER BY name")
        for r in rows: r['balance'] = self.khata_balance(party_type, r['id'])
        return rows

    def add_party(self, party_type, name, phone='', demo=0, staff_id=None):
        if party_type not in ('customer', 'supplier'):
            raise PosError("party_type_invalid")
        table = 'customers' if party_type == 'customer' else 'suppliers'
        cur = self.conn.execute(f"INSERT INTO {table}(name,phone,demo) VALUES(?,?,?)", (name, phone, demo))
        if staff_id:
            self.audit(staff_id, 'party_added', f"{party_type}: {name}")
        self.conn.commit(); return cur.lastrowid

    def day_cash(self, day=None):
        day = day or date.today().isoformat()
        # cash_received = drawer mein asal aaya paisa: har bill par
        # min(paid, total) — zyada paid ka change wapas jata hai, ginna nahi.
        s = self.one("""SELECT COUNT(*) n, COALESCE(SUM(total),0) total,
            COALESCE(SUM(CASE WHEN paid>total THEN total ELSE paid END),0) cash_in,
            COALESCE(SUM(CASE WHEN paid>total THEN paid-total ELSE 0 END),0) change_given,
            COALESCE(SUM(CASE WHEN total>paid THEN total-paid ELSE 0 END),0) udhaar,
            COALESCE(SUM(discount_amount),0) discount FROM sales WHERE date(created_at)=?""", (day,))
        ret = self.one("""SELECT COUNT(*) n, COALESCE(SUM(refund_total),0) refund,
            COALESCE(SUM(cash_refund),0) cash_refund FROM sale_returns
            WHERE date(created_at)=?""", (day,))
        kh = self.q("SELECT party_type, kind, COALESCE(SUM(amount),0) amt FROM khata WHERE date(created_at)=? GROUP BY party_type,kind", (day,))
        return {'date': day, 'sales_count': s['n'], 'sales_total': round(s['total'], 2),
                'cash_received': round(s['cash_in'] - ret['cash_refund'], 2),
                'cash_in': round(s['cash_in'], 2),
                'change_given': round(s['change_given'], 2),
                'udhaar_today': round(s['udhaar'], 2),
                'returns_count': ret['n'], 'returns_total': round(ret['refund'], 2),
                'cash_refunded': round(ret['cash_refund'], 2),
                'discount_given': round(s['discount'], 2), 'khata_today': kh}


    # ---- purana bill search / reprint ----
    def get_sale(self, sale_id):
        """Purana bill dobara: receipt/whatsapp ke liye wohi shakl jo
        create_sale deta hai. Batch number bill par nahi aata (andar mehfooz)."""
        sale = self.one("""SELECT s.*, st.name AS staff_name, c.name AS customer_name
            FROM sales s LEFT JOIN staff st ON st.id=s.staff_id
            LEFT JOIN customers c ON c.id=s.customer_id WHERE s.id=?""", (sale_id,))
        if not sale:
            return None
        rows = self.q("""SELECT si.medicine_id, m.brand, m.generic, m.strength, m.unit_name,
            m.pack_units, m.strip_units, m.demo, SUM(si.qty_units) qty_units,
            si.unit_price, SUM(si.line_total) line_total
            FROM sale_items si JOIN medicines m ON m.id=si.medicine_id
            WHERE si.sale_id=? GROUP BY si.medicine_id, si.unit_price
            ORDER BY MIN(si.id)""", (sale_id,))
        returned = {r['medicine_id']: r['q'] for r in self.q(
            """SELECT ri.medicine_id, SUM(ri.qty_units) q FROM sale_return_items ri
               JOIN sale_returns r ON r.id=ri.return_id WHERE r.sale_id=?
               GROUP BY ri.medicine_id""", (sale_id,))}
        items = []
        for r in rows:
            r = dict(r)
            r['returned_units'] = returned.get(r['medicine_id'], 0)
            r['returnable_units'] = max(r['qty_units'] - r['returned_units'], 0)
            items.append(r)
        due = round(max(sale['total'] - sale['paid'], 0), 2)
        return {'sale_id': sale['id'], 'created_at': sale['created_at'],
                'items': items, 'subtotal': sale['subtotal'],
                'discount_pct': sale['discount_pct'],
                'discount_amount': sale['discount_amount'],
                'tax_pct': sale.get('tax_pct') or 0,
                'tax_amount': sale.get('tax_amount') or 0,
                'total': sale['total'], 'paid': sale['paid'],
                'due': due, 'balance': due,
                'change': round(max(sale['paid'] - sale['total'], 0), 2),
                'customer_id': sale['customer_id'],
                'customer_name': sale['customer_name'] or '',
                'staff_name': sale['staff_name'] or '',
                'payment_method': sale['payment_method'],
                'returns': self.q("SELECT * FROM sale_returns WHERE sale_id=? ORDER BY id",
                                  (sale_id,)),
                'shop': self.shop_info()}

    def search_sales(self, text='', limit=30):
        """Purana bill dhoondho: bill number, customer naam, ya tareekh."""
        t = (text or '').strip()
        like = f"%{t}%"
        return self.q("""SELECT s.id AS sale_id, s.created_at, s.total, s.paid,
            s.discount_amount, c.name AS customer_name, st.name AS staff_name,
            (SELECT COUNT(*) FROM sale_items si WHERE si.sale_id=s.id) AS lines
            FROM sales s LEFT JOIN customers c ON c.id=s.customer_id
            LEFT JOIN staff st ON st.id=s.staff_id
            WHERE (?='' OR CAST(s.id AS TEXT)=? OR c.name LIKE ?
                   OR date(s.created_at)=? OR s.created_at LIKE ?)
            ORDER BY s.id DESC LIMIT ?""",
            (t, t, like, t, like, int(limit)))

    # ---- hold / park bill (multi-tab) ----
    def hold_bill(self, staff, payload, label=''):
        """Bill park karo: cart/settings JSON mehfooz, stock nahi kat-ta.
        Wapas laane par wohi cart counter par khul jata hai."""
        if not isinstance(payload, dict) or not payload.get('cart'):
            raise PosError("cart_empty")
        now = datetime.now().isoformat(timespec='seconds')
        cur = self.conn.execute(
            "INSERT INTO held_bills(staff_id,label,payload_json,total_estimate,created_at) VALUES(?,?,?,?,?)",
            (staff['id'], str(label or '')[:80],
             json.dumps(payload, ensure_ascii=False),
             round(num(payload.get('total_estimate')), 2), now))
        self.audit(staff['id'], 'bill_held', f"held={cur.lastrowid} {label}")
        self.conn.commit()
        return {'held_id': cur.lastrowid, 'created_at': now}

    def list_held(self):
        rows = self.q("""SELECT h.id, h.label, h.total_estimate, h.created_at,
            h.payload_json, st.name AS staff_name FROM held_bills h
            LEFT JOIN staff st ON st.id=h.staff_id ORDER BY h.id""")
        for r in rows:
            try:
                payload = json.loads(r.pop('payload_json') or '{}')
            except Exception:
                payload = {}
            r['items_count'] = len(payload.get('cart') or [])
            r['customer_name'] = payload.get('customer_name', '')
        return rows

    def _held_owned(self, row, actor):
        # Counter sirf apna held bill resume/delete kare; owner/
        # pharmacist kisi ka bhi (red-team: counter ne owner ka
        # held bill delete kar diya tha).
        if actor and actor.get('role') == 'counter' \
                and row['staff_id'] != actor.get('id'):
            raise PosError("forbidden")

    def resume_held(self, held_id, staff_id=None, actor=None):
        """Held bill wapas lao aur list se hatao (ek bill do jagah nahi)."""
        with self.lock:
            row = self.one("SELECT * FROM held_bills WHERE id=?", (held_id,))
            if not row:
                raise PosError("held_not_found")
            self._held_owned(row, actor)
            self.conn.execute("DELETE FROM held_bills WHERE id=?", (held_id,))
            self.audit(staff_id, 'bill_resumed', f"held={held_id}")
            self.conn.commit()
        try:
            payload = json.loads(row['payload_json'] or '{}')
        except Exception:
            payload = {}
        return {'held_id': held_id, 'label': row['label'], 'payload': payload}

    def delete_held(self, held_id, staff_id=None, actor=None):
        with self.lock:
            row = self.one("SELECT * FROM held_bills WHERE id=?", (held_id,))
            if not row:
                raise PosError("held_not_found")
            self._held_owned(row, actor)
            cur = self.conn.execute("DELETE FROM held_bills WHERE id=?", (held_id,))
            if cur.rowcount != 1:
                raise PosError("held_not_found")
            self.audit(staff_id, 'bill_hold_deleted', f"held={held_id}")
            self.conn.commit()
        return {'ok': True}

    # ---- sales return (wapsi) ----
    def create_return(self, staff, sale_id, items, reason='',
                      refund_method='cash'):
        """Purane bill se wapsi: stock asal batch mein wapas, refund hisaab
        discount/tax ke baad wali asal qeemat par. Udhaar bill ho to pehle
        khata kam hota hai, baqi cash refund. Sold se zyada wapsi band."""
        with self.lock:
            sale = self.one("SELECT * FROM sales WHERE id=?", (sale_id,))
            if not sale:
                raise PosError("sale_not_found")
            if not items:
                raise PosError("cart_empty")
            # Red-team CRITICAL: duplicate return lines (10+10, sold 10)
            # par refund double aur stock zyada wapas ho gaya tha —
            # pehle ek medicine ki qty jama karo (sale F-01 jaisa).
            merged_ret, ret_order = {}, []
            for it in items:
                if not _finite(it.get('qty_units')):
                    raise PosError("qty_invalid")
                q = int(num(it.get('qty_units')))
                if q < 0:
                    raise PosError("qty_invalid")
                if q == 0:
                    continue
                mid = it.get('medicine_id')
                if mid not in merged_ret:
                    merged_ret[mid] = 0; ret_order.append(mid)
                merged_ret[mid] += q
            items = [{'medicine_id': mid, 'qty_units': merged_ret[mid]}
                     for mid in ret_order]
            if not items:
                raise PosError("cart_empty")
            # Asal ada qeemat ka factor (discount/tax samet)
            factor = (sale['total'] / sale['subtotal']) if sale['subtotal'] else 1.0
            plan, refund = [], 0.0
            for it in items:
                mid, qty = it.get('medicine_id'), int(num(it.get('qty_units')))
                if qty <= 0:
                    continue
                sold = self.q("""SELECT si.*, m.brand, m.controlled FROM sale_items si
                    JOIN medicines m ON m.id=si.medicine_id
                    WHERE si.sale_id=? AND si.medicine_id=? ORDER BY si.id""",
                    (sale_id, mid))
                if not sold:
                    raise PosError("return_item_not_in_sale")
                already = self.one("""SELECT COALESCE(SUM(ri.qty_units),0) q
                    FROM sale_return_items ri JOIN sale_returns r ON r.id=ri.return_id
                    WHERE r.sale_id=? AND ri.medicine_id=?""", (sale_id, mid))['q']
                if qty > sum(x['qty_units'] for x in sold) - already:
                    raise PosError("return_qty_exceeds_sale")
                # Asal batches mein wapas (pehle batch se), cost wohi purani
                left = qty
                for si in sold:
                    if left <= 0:
                        break
                    returned_here = self.one(
                        """SELECT COALESCE(SUM(qty_units),0) q FROM sale_return_items
                           WHERE batch_id=? AND return_id IN
                           (SELECT id FROM sale_returns WHERE sale_id=?)""",
                        (si['batch_id'], sale_id))['q']
                    take = min(left, si['qty_units'] - returned_here)
                    if take <= 0:
                        continue
                    line = round(take * si['unit_price'] * factor, 2)
                    plan.append((si, take, line))
                    refund += line
                    left -= take
                if left > 0:
                    raise PosError("return_qty_exceeds_sale")
            if not plan:
                raise PosError("cart_empty")
            refund = round(refund, 2)
            # Udhaar bill: pehle khata kam, baqi cash
            due = round(max(sale['total'] - sale['paid'], 0), 2)
            prev_credit = self.one(
                "SELECT COALESCE(SUM(khata_credit),0) c FROM sale_returns WHERE sale_id=?",
                (sale_id,))['c']
            khata_credit = round(min(refund, max(due - prev_credit, 0)), 2) \
                if sale['customer_id'] else 0.0
            cash_refund = round(refund - khata_credit, 2)
            now = datetime.now().isoformat(timespec='seconds')
            cur = self.conn.execute(
                """INSERT INTO sale_returns(sale_id,staff_id,created_at,reason,
                   refund_total,cash_refund,khata_credit,refund_method)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (sale_id, staff['id'], now, str(reason or '')[:200], refund,
                 cash_refund, khata_credit, refund_method or 'cash'))
            return_id = cur.lastrowid
            receipt_items = []
            for si, take, line in plan:
                self.conn.execute(
                    "UPDATE batches SET qty_units=qty_units+? WHERE id=?",
                    (take, si['batch_id']))
                self.conn.execute(
                    """INSERT INTO sale_return_items(return_id,medicine_id,batch_id,
                       qty_units,unit_price,cost_per_unit,line_total)
                       VALUES(?,?,?,?,?,?,?)""",
                    (return_id, si['medicine_id'], si['batch_id'], take,
                     round(si['unit_price'] * factor, 4), si['cost_per_unit'], line))
                if si['controlled']:
                    # Controlled register mein wapsi negative line se balance
                    self.conn.execute(
                        """INSERT INTO controlled_register(created_at,medicine_id,
                           batch_id,qty_units,patient_name,doctor_name,
                           prescription_id,staff_id,sale_id)
                           VALUES(?,?,?,?,?,?,?,?,?)""",
                        (now, si['medicine_id'], si['batch_id'], -take,
                         'RETURN', '', sale['prescription_id'], staff['id'], sale_id))
                receipt_items.append({'brand': si['brand'], 'qty_units': take,
                                      'unit_price': round(si['unit_price'] * factor, 4),
                                      'line_total': line})
            if khata_credit > 0:
                self._khata('customer', sale['customer_id'], 'credit', khata_credit,
                            f'Sale return bill #{sale_id}', f'RETURN-{return_id}')
            self.audit(staff['id'], 'sale_return',
                       f"bill={sale_id} return={return_id} refund={refund} "
                       f"cash={cash_refund} khata={khata_credit} {reason}")
            self.conn.commit()
            return {'return_id': return_id, 'sale_id': sale_id, 'created_at': now,
                    'items': receipt_items, 'refund_total': refund,
                    'cash_refund': cash_refund, 'khata_credit': khata_credit,
                    'reason': reason, 'staff_name': staff['name'],
                    'shop': self.shop_info()}

    # ---- prescription / controlled ----
    def add_prescription(self, customer_name, doctor_name, rx_date=None, notes='', photo_path=''):
        cur = self.conn.execute("INSERT INTO prescriptions(customer_name,doctor_name,rx_date,notes,photo_path,created_at) VALUES(?,?,?,?,?,?)",
            (customer_name, doctor_name, rx_date or date.today().isoformat(), notes, photo_path,
             datetime.now().isoformat(timespec='seconds')))
        self.conn.commit(); return cur.lastrowid

    def prescriptions(self): return self.q("SELECT * FROM prescriptions ORDER BY id DESC LIMIT 100")
    def controlled_register(self):
        return self.q("""SELECT c.*, m.brand, b.batch_no, b.expiry_date, s.name AS staff_name
            FROM controlled_register c JOIN medicines m ON m.id=c.medicine_id
            JOIN batches b ON b.id=c.batch_id LEFT JOIN staff s ON s.id=c.staff_id ORDER BY c.id DESC LIMIT 200""")

    # ---- reports ----
    def report(self, date_from, date_to):
        s = self.one("""SELECT COUNT(*) n, COALESCE(SUM(total),0) total, COALESCE(SUM(discount_amount),0) discount
            FROM sales WHERE date(created_at) BETWEEN ? AND ?""", (date_from, date_to))
        cost = self.one("""SELECT COALESCE(SUM(si.qty_units*si.cost_per_unit),0) c FROM sale_items si
            JOIN sales s ON s.id=si.sale_id WHERE date(s.created_at) BETWEEN ? AND ?""", (date_from, date_to))['c']
        staff_sale = self.q("""SELECT st.name, COUNT(*) n, COALESCE(SUM(s.total),0) total FROM sales s
            JOIN staff st ON st.id=s.staff_id WHERE date(s.created_at) BETWEEN ? AND ? GROUP BY st.id ORDER BY total DESC""",
            (date_from, date_to))
        slow = self.q("""SELECT m.brand, COALESCE(SUM(si.qty_units),0) sold FROM medicines m
            LEFT JOIN sale_items si ON si.medicine_id=m.id
            LEFT JOIN sales s ON s.id=si.sale_id AND date(s.created_at) BETWEEN ? AND ?
            GROUP BY m.id ORDER BY sold ASC LIMIT 10""", (date_from, date_to))
        return {'from': date_from, 'to': date_to, 'sales_count': s['n'], 'sales_total': round(s['total'], 2),
                'discount_given': round(s['discount'], 2), 'cost': round(cost, 2),
                'profit': round(s['total'] - cost, 2), 'staff_sale': staff_sale, 'slow': slow,
                'expiry': {k: len(v) for k, v in self.expiry_alerts().items()
                           if isinstance(v, list)},
                'low_stock_count': len(self.low_stock())}


    def udhaar_reminders(self):
        """Udhaar reminder list: kis ka kitna baqi, sab se purana udhaar kitne
        din ka. Message tayyar milta hai, bhejna staff khud karega."""
        out = []
        for c in self.parties('customer'):
            if c['balance'] <= 0:
                continue
            oldest = self.one("""SELECT MIN(created_at) AS first_at FROM khata
                WHERE party_type='customer' AND party_id=? AND kind='debit'""", (c['id'],))
            days = 0
            if oldest and oldest['first_at']:
                try:
                    days = (date.today() - date.fromisoformat(oldest['first_at'][:10])).days
                except Exception:
                    days = 0
            shop = self.get_setting('shop_name') or 'Medical Store'
            msg = (f"Assalam-o-Alaikum {c['name']} sahab, {shop} se yaad dehani hai: "
                   f"aap ke khate mein Rs {c['balance']:,.2f} udhaar baqi hai"
                   + (f" (sab se purana udhaar {days} din purana hai)" if days else "")
                   + ". Baraye meharbani jald ada kar dein. Shukriya!")
            out.append({**c, 'days_old': days, 'message': msg,
                        'wa_link': whatsapp_link(c.get('phone', ''), msg)})
        return sorted(out, key=lambda r: -r['days_old'])

    # ---- upgrade 2026-12-15: order proposal / refill / dead stock /
    # din ka khulasa / customer history / owner mobile / barcode labels ----
    @staticmethod
    def _as_day(today=None):
        if today is None:
            return date.today()
        if isinstance(today, date):
            return today
        return date.fromisoformat(str(today)[:10])

    def _report_print_text(self, title, lines):
        shop = self.shop_info()
        head = [shop['name']]
        if shop.get('address'):
            head.append(str(shop['address']))
        if shop.get('phone'):
            head.append(f"Phone: {shop['phone']}")
        head += [SOFTWARE_NAME, title, '=' * 64]
        return '\n'.join(head + list(lines) + ['', BILL_CREDIT_LINE])

    def order_proposal(self, cover_days=30, history_days=30, today=None):
        """Low-stock auto order proposal: pichle `history_days` ki bikri
        raftaar (sale - return) se agle `cover_days` ka target, maujooda
        usable stock ghata kar, pack mein round-up. Supplier = aakhri
        batch wala distributor. WhatsApp message tayyar, auto-send NAHI.
        Bikri record na ho to sirf low-stock limit tak ka mashwara, wajah
        wazeh likhi jati hai — raftaar invent nahi hoti."""
        cover_days = max(1, min(int(num(cover_days, 30) or 30), 180))
        history_days = max(1, min(int(num(history_days, 30) or 30), 365))
        today_d = self._as_day(today)
        since = (today_d - timedelta(days=history_days - 1)).isoformat()
        sold = {r['medicine_id']: r['q'] for r in self.q(
            """SELECT si.medicine_id, SUM(si.qty_units) q FROM sale_items si
               JOIN sales s ON s.id=si.sale_id
               WHERE date(s.created_at) BETWEEN ? AND ? GROUP BY si.medicine_id""",
            (since, today_d.isoformat()))}
        returned = {r['medicine_id']: r['q'] for r in self.q(
            """SELECT ri.medicine_id, SUM(ri.qty_units) q
               FROM sale_return_items ri JOIN sale_returns r ON r.id=ri.return_id
               WHERE date(r.created_at) BETWEEN ? AND ? GROUP BY ri.medicine_id""",
            (since, today_d.isoformat()))}
        meds = self.q(
            """SELECT m.*,
               COALESCE(SUM(CASE WHEN b.expiry_date>=? THEN b.qty_units ELSE 0 END),0)
                 AS usable_units,
               COALESCE(SUM(CASE WHEN b.expiry_date<? THEN b.qty_units ELSE 0 END),0)
                 AS expired_units,
               (SELECT b2.supplier_id FROM batches b2 WHERE b2.medicine_id=m.id
                ORDER BY b2.received_date DESC, b2.id DESC LIMIT 1) AS last_supplier_id,
               (SELECT b3.cost_per_unit FROM batches b3 WHERE b3.medicine_id=m.id
                AND b3.cost_per_unit>0
                ORDER BY b3.received_date DESC, b3.id DESC LIMIT 1) AS last_cost
               FROM medicines m JOIN batches b ON b.medicine_id=m.id
               GROUP BY m.id ORDER BY m.brand""",
            (today_d.isoformat(), today_d.isoformat()))
        suppliers = {s['id']: s for s in self.q("SELECT * FROM suppliers")}
        shop = self.shop_info()['name']
        groups = {}
        for m in meds:
            usable = int(m['usable_units'] or 0)
            limit = self.effective_low_stock_limit(m)
            net_sold = max(int(sold.get(m['id'], 0)) - int(returned.get(m['id'], 0)), 0)
            daily = net_sold / history_days
            days_cover = round(usable / daily, 1) if daily > 0 else None
            is_low = usable <= limit
            will_run_out = daily > 0 and usable < daily * cover_days
            if not (is_low or will_run_out):
                continue
            if daily > 0:
                target = math.ceil(daily * cover_days)
                need = max(target - usable, 0)
                wajah = (f"pichle {history_days} din mein {net_sold} biki "
                         f"({daily:.2f}/din), {cover_days} din ka target {target}")
            else:
                need = max(limit - usable, 0)
                wajah = (f"pichle {history_days} din bikri record nahi — "
                         f"sirf low-stock limit ({limit}) tak ka mashwara")
            if need <= 0:
                continue
            pack = int(m['pack_units'] or 1) or 1
            packs = math.ceil(need / pack)
            order_units = packs * pack
            cost = float(m['last_cost'] or 0)
            est = round(order_units * cost, 2) if cost > 0 else None
            sup = suppliers.get(m['last_supplier_id']) or {}
            row = {'medicine_id': m['id'], 'brand': m['brand'],
                   'generic': m['generic'], 'strength': m.get('strength') or '',
                   'company': m.get('company') or '', 'unit_name': m['unit_name'],
                   'pack_units': pack, 'usable_units': usable,
                   'expired_units': int(m['expired_units'] or 0),
                   'low_stock_limit': limit, 'sold_history': net_sold,
                   'daily_rate': round(daily, 3), 'days_cover': days_cover,
                   'suggested_units': need, 'suggested_packs': packs,
                   'order_units': order_units, 'est_cost': est,
                   'last_cost_per_unit': cost or None, 'wajah': wajah,
                   'requires_prescription': m['requires_prescription'],
                   'controlled': m['controlled'],
                   'price_verified': m.get('price_verified', 1),
                   'supplier_id': sup.get('id'),
                   'supplier': sup.get('name') or 'Supplier maloom nahi'}
            g = groups.setdefault(sup.get('id') or 0, {
                'supplier_id': sup.get('id'),
                'supplier': row['supplier'], 'phone': sup.get('phone') or '',
                'items': [], 'total_packs': 0, 'est_total': 0.0,
                'est_unknown': 0})
            g['items'].append(row)
            g['total_packs'] += packs
            if est is None:
                g['est_unknown'] += 1
            else:
                g['est_total'] = round(g['est_total'] + est, 2)
        out_groups = []
        for g in groups.values():
            g['items'].sort(key=lambda r: (r['days_cover'] is None,
                                           r['days_cover'] or 0, r['brand']))
            lines = [f"Assalam-o-Alaikum, {shop} se dawaai order hai "
                     f"({today_d.isoformat()}):"]
            for i, r in enumerate(g['items'], 1):
                lines.append(
                    f"{i}. {r['brand']}"
                    + (f" {r['strength']}" if r['strength'] else '')
                    + f" — {r['suggested_packs']} pack"
                    + (f" ({r['order_units']} {r['unit_name']})"
                       if r['pack_units'] > 1 else ''))
            lines.append('Baraye meharbani availability aur rate confirm kar '
                         'dein. Shukriya!')
            g['message'] = '\n'.join(lines)
            g['wa_link'] = whatsapp_link(g['phone'], g['message']) \
                if g['supplier_id'] else ''
            g['print_text'] = self._report_print_text(
                'ORDER PROPOSAL (LOW STOCK)',
                [f"Supplier: {g['supplier']}"
                 + (f" ({g['phone']})" if g['phone'] else ''),
                 f"Date: {today_d.isoformat()}  |  Bikri raftaar: pichle "
                 f"{history_days} din  |  Cover: {cover_days} din", '-' * 64]
                + [f"{r['brand'][:30]:30s} Stock {r['usable_units']:>6} "
                   f"Biki/{history_days}d {r['sold_history']:>6} "
                   f"Order {r['suggested_packs']:>4} pack"
                   + (f"  Rs {r['est_cost']:,.2f}" if r['est_cost'] is not None
                      else '  Rs ? (cost maloom nahi)')
                   for r in g['items']]
                + ['-' * 64,
                   f"Kul {g['total_packs']} pack, andazan Rs "
                   f"{g['est_total']:,.2f} (aakhri landed cost par"
                   + (f", {g['est_unknown']} item ki cost maloom nahi"
                      if g['est_unknown'] else '') + ')',
                   'Note: Ye tajweez hai — order se pehle stock aur rate '
                   'khud confirm karein.'])
            out_groups.append(g)
        out_groups.sort(key=lambda g: -len(g['items']))
        return {'date': today_d.isoformat(), 'cover_days': cover_days,
                'history_days': history_days, 'groups': out_groups,
                'items_count': sum(len(g['items']) for g in out_groups),
                'est_total': round(sum(g['est_total'] for g in out_groups), 2),
                'method': (f"Pichle {history_days} din ki net bikri (sale-return) "
                           f"/ {history_days} = rozana raftaar; target = raftaar x "
                           f"{cover_days} din; order = target - usable stock, "
                           "pack mein round-up. Expire stock usable mein nahi gina.")}

    def refill_reminders(self, horizon_days=7, overdue_days=30, today=None):
        """Customer refill reminder: purani bikri se din gin kar kis ki
        dawaai khatam honay wali hai. Do khareedon ka waqfa mile to wohi
        bunyaad, warna 'andaaza 1 unit rozana' wazeh likha jata hai —
        dosage ka mashwara NAHI diya jata, Rx par nuskha lazmi note.
        Message tayyar, auto-send NAHI."""
        horizon_days = max(0, min(int(num(horizon_days, 7)), 90))
        overdue_days = max(0, min(int(num(overdue_days, 30)), 365))
        today_d = self._as_day(today)
        rows = self.q(
            """SELECT s.customer_id, c.name AS customer_name, c.phone,
               si.medicine_id, m.brand, m.generic, m.strength,
               m.requires_prescription, m.controlled, m.rx_warning,
               date(s.created_at) AS sale_day, SUM(si.qty_units) AS qty
               FROM sales s JOIN sale_items si ON si.sale_id=s.id
               JOIN customers c ON c.id=s.customer_id
               JOIN medicines m ON m.id=si.medicine_id
               WHERE s.customer_id IS NOT NULL
               GROUP BY s.customer_id, si.medicine_id, date(s.created_at)
               ORDER BY s.customer_id, si.medicine_id, sale_day""")
        by_pair = {}
        for r in rows:
            by_pair.setdefault((r['customer_id'], r['medicine_id']), []).append(r)
        shop = self.shop_info()['name']
        out = []
        for hist in by_pair.values():
            last = hist[-1]
            last_day = date.fromisoformat(last['sale_day'])
            if len(hist) >= 2:
                prev_day = date.fromisoformat(hist[-2]['sale_day'])
                interval = (last_day - prev_day).days
            else:
                interval = 0
            if interval >= 7:
                expected = last_day + timedelta(days=interval)
                basis = f"pichli do khareedon ka waqfa {interval} din"
            else:
                expected = last_day + timedelta(days=int(last['qty']))
                basis = (f"andaaza: {int(last['qty'])} units, 1 unit rozana "
                         "(dosage confirm karein)")
            days_left = (expected - today_d).days
            if days_left > horizon_days or days_left < -overdue_days:
                continue
            stock = self.one(
                """SELECT COALESCE(SUM(qty_units),0) q FROM batches
                   WHERE medicine_id=? AND expiry_date>=?""",
                (last['medicine_id'], today_d.isoformat()))['q']
            rx_note = (' Note: Ye dawaai nuskhe (prescription) se milti hai — '
                       'doctor ka nuskha saath layein.'
                       if (last['requires_prescription'] or last['controlled'])
                       else '')
            when = ('aaj khatam honay wali hai' if days_left == 0 else
                    f"{days_left} din mein khatam honay wali hai" if days_left > 0
                    else f"{-days_left} din pehle khatam ho chuki hogi")
            msg = (f"Assalam-o-Alaikum {last['customer_name']} sahab, {shop} se "
                   f"yaad dehani hai: aap ki dawaai {last['brand']}"
                   + (f" {last['strength']}" if last.get('strength') else '')
                   + f" {when} (aakhri khareed {last['sale_day']}). "
                   "Agar doctor ne jari rakhne ko kaha hai to refill ke liye "
                   "tashreef layein ya reply kar dein." + rx_note + " Shukriya!")
            out.append({
                'customer_id': last['customer_id'],
                'customer_name': last['customer_name'],
                'phone': last['phone'] or '',
                'medicine_id': last['medicine_id'], 'brand': last['brand'],
                'generic': last['generic'], 'strength': last.get('strength') or '',
                'requires_prescription': last['requires_prescription'],
                'controlled': last['controlled'],
                'rx_warning': last.get('rx_warning') or 0,
                'last_sale_date': last['sale_day'],
                'last_qty_units': int(last['qty']),
                'purchases': len(hist), 'expected_finish': expected.isoformat(),
                'days_left': days_left, 'basis': basis,
                'stock_units': int(stock), 'message': msg,
                'wa_link': whatsapp_link(last['phone'] or '', msg)})
        out.sort(key=lambda r: (r['days_left'], r['customer_name']))
        return {'date': today_d.isoformat(), 'horizon_days': horizon_days,
                'overdue_days': overdue_days, 'rows': out,
                'note': ('Tareekh ka andaaza purani bikri se hai, dosage ka '
                         'mashwara nahi. Bhejne se pehle confirm karein; '
                         'auto-send nahi hota.')}

    def dead_stock(self, days=90, today=None):
        """Dead stock: `days` din se na bikne wali dawaai jis ka usable
        stock para hai — band paisa = usable qty x batch landed cost.
        Nayi aayi stock (pehla batch `days` ke andar) dead nahi gini jati.
        Expire stock ki rakam alag dikhti hai."""
        days = max(1, min(int(num(days, 90) or 90), 730))
        today_d = self._as_day(today)
        cutoff = (today_d - timedelta(days=days)).isoformat()
        rows = self.q(
            """SELECT m.id, m.brand, m.generic, m.strength, m.company,
               m.unit_name, m.sale_price_pack, m.price_verified,
               SUM(CASE WHEN b.expiry_date>=? THEN b.qty_units ELSE 0 END)
                 AS usable_units,
               SUM(CASE WHEN b.expiry_date>=?
                        THEN b.qty_units*b.cost_per_unit ELSE 0 END)
                 AS tied_value,
               SUM(CASE WHEN b.expiry_date<?
                        THEN b.qty_units*b.cost_per_unit ELSE 0 END)
                 AS expired_value,
               MIN(b.received_date) AS first_received,
               (SELECT MAX(date(s.created_at)) FROM sale_items si
                JOIN sales s ON s.id=si.sale_id
                WHERE si.medicine_id=m.id) AS last_sold
               FROM medicines m JOIN batches b ON b.medicine_id=m.id
               GROUP BY m.id HAVING usable_units>0""",
            (today_d.isoformat(), today_d.isoformat(), today_d.isoformat()))
        out = []
        for r in rows:
            last_sold = r['last_sold']
            if last_sold and last_sold > cutoff:
                continue
            if not last_sold and (r['first_received'] or '') > cutoff:
                continue  # nayi stock, abhi dead nahi
            ref = last_sold or r['first_received']
            r = dict(r)
            r['medicine_id'] = r['id']
            r['days_since_sale'] = (today_d - date.fromisoformat(ref)).days \
                if ref else None
            r['never_sold'] = 0 if last_sold else 1
            r['tied_value'] = round(r['tied_value'] or 0, 2)
            r['expired_value'] = round(r['expired_value'] or 0, 2)
            out.append(r)
        out.sort(key=lambda r: -r['tied_value'])
        return {'date': today_d.isoformat(), 'days': days, 'rows': out,
                'total_tied': round(sum(r['tied_value'] for r in out), 2),
                'total_expired_value': round(
                    sum(r['expired_value'] for r in out), 2),
                'print_text': self._report_print_text(
                    f'DEAD STOCK REPORT ({days} din se na biki)',
                    [f"Date: {today_d.isoformat()}", '-' * 64]
                    + [f"{r['brand'][:30]:30s} Stock {r['usable_units']:>6} "
                       f"Aakhri bikri {r['last_sold'] or 'kabhi nahi':12s} "
                       f"Band paisa Rs {r['tied_value']:>10,.2f}"
                       for r in out]
                    + ['-' * 64,
                       f"Kul band paisa: Rs "
                       f"{sum(r['tied_value'] for r in out):,.2f}",
                       'Note: Rakam usable stock x landed cost hai. '
                       'Expire stock is mein shamil nahi.'])}

    def day_summary(self, day=None):
        """Din ka khulasa ek screen + print: sale, munafa, udhaar, cash,
        expiry. Munafa = sale - laagat - refund + wapas aayi laagat.
        Cash andaaza = bill cash + khata wasooli (return credit alag)."""
        day_d = self._as_day(day)
        day = day_d.isoformat()
        dc = self.day_cash(day)
        cost = self.one(
            """SELECT COALESCE(SUM(si.qty_units*si.cost_per_unit),0) c
               FROM sale_items si JOIN sales s ON s.id=si.sale_id
               WHERE date(s.created_at)=?""", (day,))['c']
        ret_cost = self.one(
            """SELECT COALESCE(SUM(ri.qty_units*ri.cost_per_unit),0) c
               FROM sale_return_items ri JOIN sale_returns r ON r.id=ri.return_id
               WHERE date(r.created_at)=?""", (day,))['c']
        profit = round(dc['sales_total'] - cost - dc['returns_total']
                       + ret_cost, 2)
        kh = {}
        for r in self.q(
                """SELECT party_type, kind,
                   CASE WHEN ref LIKE 'RETURN-%' THEN 'return' ELSE 'normal' END
                     AS src, COALESCE(SUM(amount),0) amt, COUNT(*) n
                   FROM khata WHERE date(created_at)=?
                   GROUP BY party_type, kind, src""", (day,)):
            kh[(r['party_type'], r['kind'], r['src'])] = r
        cust_credit = kh.get(('customer', 'credit', 'normal'), {}).get('amt', 0)
        cust_debit = kh.get(('customer', 'debit', 'normal'), {}).get('amt', 0)
        supp_credit = kh.get(('supplier', 'credit', 'normal'), {}).get('amt', 0)
        supp_debit = kh.get(('supplier', 'debit', 'normal'), {}).get('amt', 0)
        alerts = self.expiry_alerts()
        exp_val = self.one(
            """SELECT COALESCE(SUM(qty_units*cost_per_unit),0) v FROM batches
               WHERE qty_units>0 AND expiry_date<?""", (day,))['v']
        near_val = self.one(
            """SELECT COALESCE(SUM(qty_units*cost_per_unit),0) v FROM batches
               WHERE qty_units>0 AND expiry_date>=?
                 AND expiry_date<=date(?, '+' || ? || ' days')""",
            (day, day, alerts.get('alert_days', 30)))['v']
        top = self.q(
            """SELECT m.brand, SUM(si.qty_units) qty,
               ROUND(SUM(si.line_total),2) amount FROM sale_items si
               JOIN sales s ON s.id=si.sale_id
               JOIN medicines m ON m.id=si.medicine_id
               WHERE date(s.created_at)=? GROUP BY si.medicine_id
               ORDER BY amount DESC LIMIT 5""", (day,))
        cust_udhaar_total = round(sum(
            p['balance'] for p in self.parties('customer')
            if p['balance'] > 0), 2)
        supp_payable_total = round(sum(
            p['balance'] for p in self.parties('supplier')
            if p['balance'] > 0), 2)
        out = {'date': day, **dc, 'cost': round(cost, 2),
               'return_cost_back': round(ret_cost, 2), 'profit': profit,
               'udhaar_collected': round(cust_credit, 2),
               'udhaar_given_khata': round(cust_debit, 2),
               'supplier_paid': round(supp_credit, 2),
               'supplier_goods': round(supp_debit, 2),
               'cash_expected': round(dc['cash_received'] + cust_credit
                                      - supp_credit, 2),
               'customer_udhaar_total': cust_udhaar_total,
               'supplier_payable_total': supp_payable_total,
               'expiry': {'expired_batches': len(alerts['expired']),
                          'expired_value': round(exp_val, 2),
                          'near_batches': len(alerts.get('alert', [])),
                          'near_value': round(near_val, 2),
                          'alert_days': alerts.get('alert_days', 30),
                          'd30': len(alerts['d30']), 'd60': len(alerts['d60']),
                          'd90': len(alerts['d90'])},
               'low_stock_count': len(self.low_stock()), 'top_sellers': top}
        out['print_text'] = self._report_print_text(
            'DIN KA KHULASA / DAY SUMMARY',
            [f"Date: {day}", '-' * 64,
             f"Bills: {dc['sales_count']}   Sale: Rs {dc['sales_total']:,.2f}",
             f"Laagat (cost): Rs {cost:,.2f}   Munafa: Rs {profit:,.2f}",
             f"Discount: Rs {dc['discount_given']:,.2f}   "
             f"Returns: Rs {dc['returns_total']:,.2f} ({dc['returns_count']})",
             f"Bill cash: Rs {dc['cash_received']:,.2f}   "
             f"Change wapas: Rs {dc['change_given']:,.2f}",
             f"Udhaar diya (aaj): Rs {dc['udhaar_today']:,.2f}   "
             f"Udhaar wasool: Rs {cust_credit:,.2f}",
             f"Supplier ko diya: Rs {supp_credit:,.2f}   "
             f"Maal aaya (khata): Rs {supp_debit:,.2f}",
             f"Cash drawer andaaza: Rs {out['cash_expected']:,.2f}",
             '-' * 64,
             f"Kul customer udhaar baqi: Rs {cust_udhaar_total:,.2f}",
             f"Kul supplier dena baqi: Rs {supp_payable_total:,.2f}",
             f"Expire stock: {len(alerts['expired'])} batch, "
             f"Rs {exp_val:,.2f}   Qareeb expiry "
             f"({alerts.get('alert_days', 30)} din): "
             f"{len(alerts.get('alert', []))} batch, Rs {near_val:,.2f}",
             f"Low stock: {out['low_stock_count']} dawaaiyan",
             '-' * 64, 'Top sellers:']
            + [f"  {t['brand'][:34]:34s} {t['qty']:>5}  Rs {t['amount']:,.2f}"
               for t in top]
            + ['Note: Cash andaaza bill cash + khata wasooli - supplier '
               'adaigi hai; drawer gin kar milayein.'])
        return out

    def customer_history(self, customer_id, limit=30):
        """Customer ki purani dawaaiyan — ek click bill mein dobara ke
        liye. Har item par maujooda stock, price-verify aur Rx/controlled
        hifazat ki halat saath aati hai; bill bante waqt server phir wohi
        tamam check lagata hai (history koi shortcut nahi)."""
        cust = self.one("SELECT * FROM customers WHERE id=?", (customer_id,))
        if not cust:
            raise PosError("customer_not_found")
        rows = self.q(
            """SELECT m.*, COUNT(DISTINCT s.id) AS times_bought,
               SUM(si.qty_units) AS total_qty,
               MAX(date(s.created_at)) AS last_date,
               (SELECT SUM(si2.qty_units) FROM sale_items si2
                JOIN sales s2 ON s2.id=si2.sale_id
                WHERE s2.customer_id=? AND si2.medicine_id=m.id
                  AND date(s2.created_at)=MAX(date(s.created_at)))
                 AS last_qty_units,
               COALESCE((SELECT SUM(b.qty_units) FROM batches b
                         WHERE b.medicine_id=m.id AND b.expiry_date>=date('now')),0)
                 AS stock_units
               FROM sales s JOIN sale_items si ON si.sale_id=s.id
               JOIN medicines m ON m.id=si.medicine_id
               WHERE s.customer_id=? GROUP BY m.id
               ORDER BY last_date DESC, times_bought DESC LIMIT ?""",
            (customer_id, customer_id, int(limit)))
        verify_required = self._bool_setting('price_verify_required', True)
        for r in rows:
            r['medicine_id'] = r['id']
            r['effective_low_stock_units'] = self.effective_low_stock_limit(r)
            if not r.get('price_verified', 1) and verify_required:
                r['can_add'], r['block_reason'] = 0, 'price_not_verified'
            elif r['stock_units'] <= 0:
                r['can_add'], r['block_reason'] = 0, 'out_of_stock'
            else:
                r['can_add'], r['block_reason'] = 1, ''
            r['rx_note'] = ('prescription_required'
                            if (r['requires_prescription'] or r['controlled'])
                            else 'rx_warning' if r.get('rx_warning') else '')
        bills = self.q(
            """SELECT s.id AS sale_id, s.created_at, s.total, s.paid,
               (SELECT COUNT(*) FROM sale_items si WHERE si.sale_id=s.id) AS lines
               FROM sales s WHERE s.customer_id=? ORDER BY s.id DESC LIMIT 15""",
            (customer_id,))
        return {'customer': {**cust,
                             'balance': self.khata_balance('customer',
                                                           customer_id)},
                'items': rows, 'bills': bills}

    def owner_summary(self, day=None):
        """Owner mobile view ka data — sirf dekhna, tabdeeli nahi.
        Endpoint owner role + owner-mobile session par band hai."""
        day_d = self._as_day(day)
        ds = self.day_summary(day_d)
        stock_val = self.one(
            """SELECT COALESCE(SUM(CASE WHEN expiry_date>=? 
                        THEN qty_units*cost_per_unit ELSE 0 END),0) usable,
               COALESCE(SUM(CASE WHEN expiry_date<?
                        THEN qty_units*cost_per_unit ELSE 0 END),0) expired,
               COALESCE(SUM(CASE WHEN expiry_date>=? THEN qty_units ELSE 0 END),0)
                 AS units FROM batches WHERE qty_units>0""",
            (day_d.isoformat(), day_d.isoformat(), day_d.isoformat()))
        debtors = sorted(
            ({'name': p['name'], 'phone': p['phone'] or '',
              'balance': p['balance']}
             for p in self.parties('customer') if p['balance'] > 0),
            key=lambda p: -p['balance'])[:10]
        return {'date': day_d.isoformat(), 'shop': self.shop_info(),
                'today': ds, 'stock_value': round(stock_val['usable'], 2),
                'expired_stock_value': round(stock_val['expired'], 2),
                'stock_units': int(stock_val['units']),
                'low_stock': [{'brand': m['brand'],
                               'stock_units': m['stock_units']
                               - m['expired_units'],
                               'limit': m['effective_low_stock_units']}
                              for m in self.low_stock()[:15]],
                'top_debtors': debtors, 'read_only': True}

    def barcode_labels(self, medicine_ids=None, copies=1, stocked_only=True):
        """Barcode sticker sheet ka data: naam/rate/barcode + Code128 SVG.
        Barcode na ho to item 'missing' mein jata hai — khud se number
        invent nahi hota; assign_internal_barcode se dukaan ka apna code
        lag sakta hai (audit ke saath)."""
        copies = max(1, min(int(num(copies, 1) or 1), 50))
        if medicine_ids:
            ids = [int(i) for i in medicine_ids][:200]
            rows = self.q(
                f"SELECT * FROM medicines WHERE id IN "
                f"({','.join('?' * len(ids))}) ORDER BY brand", ids) if ids else []
        else:
            where = ("WHERE EXISTS (SELECT 1 FROM batches b "
                     "WHERE b.medicine_id=m.id AND b.qty_units>0)") \
                if stocked_only else ""
            rows = self.q(f"SELECT m.* FROM medicines m {where} "
                          "ORDER BY m.brand LIMIT 300")
        labels, missing = [], []
        for m in rows:
            code = (m.get('barcode') or '').strip()
            if not code:
                missing.append({'medicine_id': m['id'], 'brand': m['brand']})
                continue
            labels.append({
                'medicine_id': m['id'], 'brand': m['brand'],
                'generic': m['generic'], 'strength': m.get('strength') or '',
                'company': m.get('company') or '',
                'pack_label': m.get('pack_label') or '',
                'price_pack': m['sale_price_pack'] if m.get('price_verified', 1)
                              else m['mrp_pack'],
                'price_verified': m.get('price_verified', 1),
                'barcode': code, 'svg': code128_svg(code),
                'copies': copies})
        return {'labels': labels, 'missing_barcode': missing,
                'copies': copies, 'shop': self.shop_info()['name']}

    def assign_internal_barcode(self, medicine_id, staff_id=None):
        """Jis dawaai ka barcode na ho, dukaan ka apna code (POS + id)
        lagao taake sticker scan ho kar wohi dawaai khule. Maujooda
        barcode kabhi badla nahi jata. Audit lazmi."""
        with self.lock:
            m = self.one("SELECT * FROM medicines WHERE id=?", (medicine_id,))
            if not m:
                raise PosError("medicine_not_found")
            if (m.get('barcode') or '').strip():
                return {'medicine_id': medicine_id, 'barcode': m['barcode'],
                        'already': True}
            code = f"POS{int(medicine_id):06d}"
            clash = self.one("SELECT id FROM medicines WHERE barcode=?", (code,))
            if clash:
                raise PosError("barcode_clash")
            self.conn.execute("UPDATE medicines SET barcode=? WHERE id=?",
                              (code, medicine_id))
            self.audit(staff_id, 'barcode_assigned',
                       f"medicine={medicine_id} barcode={code}")
            self.conn.commit()
            return {'medicine_id': medicine_id, 'barcode': code,
                    'already': False}

    # ---- medicine catalogue (GitHub lists import, 2026-12-14) ----
    def verify_price(self, medicine_id, sale_price_pack, mrp_pack=None, staff_id=None):
        """Owner asal qeemat confirm kare to billing khul jati hai."""
        if not _finite(sale_price_pack) or (
                mrp_pack is not None and not _finite(mrp_pack)):
            raise PosError("price_invalid")
        if num(sale_price_pack) <= 0: raise PosError("price_zero")
        if mrp_pack is not None and num(mrp_pack) < 0:
            raise PosError("price_invalid")
        if not self.one("SELECT id FROM medicines WHERE id=?",
                        (medicine_id,)):
            raise PosError("medicine_not_found")
        if mrp_pack is None:
            self.conn.execute("UPDATE medicines SET sale_price_pack=?, price_verified=1 WHERE id=?",
                              (num(sale_price_pack), medicine_id))
        else:
            self.conn.execute("UPDATE medicines SET sale_price_pack=?, mrp_pack=?, price_verified=1 WHERE id=?",
                              (num(sale_price_pack), num(mrp_pack), medicine_id))
        self.audit(staff_id, 'price_verified',
                   f"medicine={medicine_id} price={num(sale_price_pack)}")
        self.conn.commit()

    def catalogue_counts(self):
        cached = self.one("SELECT value FROM settings WHERE key='catalogue_counts'")
        if cached:
            try:
                return json.loads(cached['value'])
            except Exception:
                pass
        return self._catalogue_counts_query()

    def _catalogue_counts_query(self):
        pk = self.q("""SELECT source, COUNT(*) n FROM medicines
                       WHERE source IS NOT NULL AND source<>'' GROUP BY source ORDER BY n DESC""")
        by_status = {r['catalogue_status']: r['n'] for r in self.q(
            """SELECT catalogue_status, COUNT(*) n FROM medicines
               WHERE source IS NOT NULL AND source<>'' GROUP BY catalogue_status""")}
        return {'pakistan': pk, 'pakistan_total': sum(r['n'] for r in pk),
                'by_status': by_status,
                'verified_total': sum(by_status.get(k, 0) for k in self.VERIFIED_STATUSES),
                'verify_total': by_status.get('Verify karna hai', 0),
                'generic_present': self.one(
                    "SELECT COUNT(*) n FROM medicines WHERE source<>'' AND generic_key<>''")['n'],
                'rx_strict_total': self.one(
                    "SELECT COUNT(*) n FROM medicines WHERE source<>'' "
                    "AND requires_prescription=1")['n'],
                'rx_warning_total': self.one(
                    "SELECT COUNT(*) n FROM medicines WHERE source<>'' "
                    "AND rx_warning=1 AND requires_prescription=0")['n'],
                'medicines_total': self.one("SELECT COUNT(*) n FROM medicines")['n']}

    # ---- dukaan stock-list import wizard (CEO plan 90 din) ----
    # Excel/CSV stock list -> column mapping -> preview/ghalti report ->
    # duplicate check catalogue se -> import summary. Qeemat-verify hifazat
    # barqarar: import shuda MRP se billing tabhi khulti hai jab owner
    # confirm_prices khud tick kare. Opening stock par supplier khata NAHI
    # banta (maal pehle se dukaan ka hai, nayi khareed nahi).
    def preview_stock_import(self, filename='', content_text=None, content_b64=None,
                             mapping=None, qty_mode='pack', tp_mode='pack'):
        table = parse_stock_table(filename, content_text, content_b64)
        if not table:
            raise PosError('import_empty_file')
        headers = [str(h).strip() for h in table[0]]
        use_map = dict(suggest_import_mapping(headers))
        if mapping:
            for k, v in mapping.items():
                if v in headers:
                    use_map[k] = v
                elif v == '':
                    use_map.pop(k, None)
        idx = {h: i for i, h in enumerate(headers)}
        rows, seen_keys = [], set()
        summary = {'total_rows': 0, 'ok_rows': 0, 'error_rows': 0,
                   'matched_catalogue': 0, 'new_medicines': 0, 'duplicate_rows': 0}
        for line_no, raw in enumerate(table[1:], start=2):
            if not any(str(c).strip() for c in raw):
                continue
            summary['total_rows'] += 1
            def cell(field):
                h = use_map.get(field)
                if h is None or idx[h] >= len(raw):
                    return ''
                return str(raw[idx[h]]).strip()
            data = {f: cell(f) for f in IMPORT_FIELDS}
            errors, warnings = [], []
            if not data['brand']:
                errors.append('brand_missing')
            qty = num(data['qty'].replace(',', '')) if data['qty'] else 0
            if qty < 0:
                errors.append('qty_negative')
            expiry = parse_import_expiry(data['expiry'])
            if qty > 0 and not expiry:
                errors.append('expiry_missing_or_invalid')
            if expiry and expiry < date.today().isoformat():
                errors.append('expiry_passed')
            tp = num(data['tp'].replace(',', '')) if data['tp'] else 0
            mrp = num(data['mrp'].replace(',', '')) if data['mrp'] else 0
            if qty > 0 and tp <= 0:
                warnings.append('tp_missing_cost_zero')
            if mrp <= 0:
                warnings.append('mrp_missing_price_verify')
            generic, generic_key, strength = normalize_generic(
                data['generic'], data['strength'])
            if not generic_key:
                warnings.append('generic_missing')
            pack_units, strip_units, unit_name = parse_pack_label(
                data['pack'], data['dosage_form'])
            match = self._find_catalogue_match(
                data['brand'], generic_key, strength, data['company']) \
                if data['brand'] else None
            if match and match.get('ambiguous'):
                warnings.append('catalogue_match_ambiguous')
            row_key = _source_key('stock-import', data['brand'].lower(),
                                  generic_key, strength.lower(),
                                  data['batch'].lower(), expiry or '',
                                  str(qty))
            if row_key in seen_keys:
                errors.append('duplicate_row_in_file')
                summary['duplicate_rows'] += 1
            seen_keys.add(row_key)
            if errors:
                summary['error_rows'] += 1
            else:
                summary['ok_rows'] += 1
                if match:
                    summary['matched_catalogue'] += 1
                else:
                    summary['new_medicines'] += 1
            rows.append({
                'line': line_no, 'data': data, 'errors': errors,
                'warnings': warnings, 'row_key': row_key,
                'generic': generic, 'generic_key': generic_key,
                'strength': strength, 'expiry_iso': expiry or '',
                'qty': qty, 'tp': tp, 'mrp': mrp,
                'pack_units': pack_units, 'strip_units': strip_units,
                'unit_name': unit_name,
                'match': ({'id': match['id'], 'brand': match['brand'],
                           'company': match.get('company', ''),
                           'catalogue_status': match.get('catalogue_status', ''),
                           'price_verified': match.get('price_verified', 1)}
                          if match else None),
            })
        return {'headers': headers, 'mapping': use_map, 'fields': IMPORT_FIELDS,
                'rows': rows, 'summary': summary, 'qty_mode': qty_mode,
                'tp_mode': tp_mode,
                'file_hash': hashlib.sha1(
                    (content_text or content_b64 or '').encode()).hexdigest()}

    def _find_catalogue_match(self, brand, generic_key, strength, company):
        cands = self.q("SELECT * FROM medicines WHERE lower(brand)=?",
                       (brand.strip().lower(),))
        if not cands:
            return None
        def score(m):
            s = 0
            if generic_key and m.get('generic_key') == generic_key:
                s += 4
            if strength and (m.get('strength') or '').lower() == strength.lower():
                s += 2
            if company and (m.get('company') or '').lower() == company.strip().lower():
                s += 2
            if m.get('source'):
                s += 1
            return s
        cands.sort(key=score, reverse=True)
        best = cands[0]
        if len(cands) > 1 and score(cands[1]) == score(best):
            best = dict(best); best['ambiguous'] = True
        return best

    def commit_stock_import(self, filename='', content_text=None, content_b64=None,
                            mapping=None, qty_mode='pack', tp_mode='pack',
                            supplier_name='', confirm_prices=False, staff_id=None):
        """Preview dobara chala kar sirf theek rows import karo. Wohi file
        dobara import ho to pehle se import shuda rows skip (idempotent)."""
        prev = self.preview_stock_import(filename, content_text, content_b64,
                                         mapping, qty_mode, tp_mode)
        supplier_id = None
        if (supplier_name or '').strip():
            row = self.one("SELECT id FROM suppliers WHERE lower(name)=?",
                           (supplier_name.strip().lower(),))
            supplier_id = row['id'] if row else self.add_party(
                'supplier', supplier_name.strip())
        out = {'imported_rows': 0, 'skipped_error_rows': 0,
               'skipped_already_imported': 0, 'new_medicines': 0,
               'matched_catalogue': 0, 'batches_created': 0,
               'stock_units_added': 0, 'prices_verified': 0,
               'preview_summary': prev['summary']}
        for r in prev['rows']:
            if r['errors']:
                out['skipped_error_rows'] += 1
                continue
            if self.one("SELECT id FROM stock_imports WHERE file_hash=? AND row_key=?",
                        (prev['file_hash'], r['row_key'])):
                out['skipped_already_imported'] += 1
                continue
            d = r['data']
            med_id = r['match']['id'] if r['match'] else None
            if med_id:
                out['matched_catalogue'] += 1
                med = self.one("SELECT * FROM medicines WHERE id=?", (med_id,))
                # Khali fields bharo; maujooda (verified) data kabhi overwrite nahi
                self.conn.execute(
                    """UPDATE medicines SET
                       generic=CASE WHEN generic='' THEN ? ELSE generic END,
                       generic_key=CASE WHEN generic_key='' THEN ? ELSE generic_key END,
                       strength=CASE WHEN strength='' THEN ? ELSE strength END,
                       company=CASE WHEN company='' THEN ? ELSE company END,
                       pack_label=CASE WHEN pack_label='' THEN ? ELSE pack_label END,
                       mrp_pack=CASE WHEN mrp_pack<=0 THEN ? ELSE mrp_pack END
                       WHERE id=?""",
                    (r['generic'], r['generic_key'], r['strength'], d['company'],
                     d['pack'], r['mrp'], med_id))
            else:
                cur = self.conn.execute(
                    """INSERT INTO medicines(brand,generic,generic_key,strength,
                       dosage_form,company,barcode,pack_units,strip_units,unit_name,
                       mrp_pack,sale_price_pack,low_stock_units,price_verified,
                       source,country,pack_label,catalogue_status,note)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (d['brand'], r['generic'], r['generic_key'], r['strength'],
                     d['dosage_form'].lower(), d['company'], d['barcode'],
                     r['pack_units'], r['strip_units'], r['unit_name'],
                     r['mrp'], 0, r['pack_units'], 0,
                     'Dukaan stock import', 'PK', d['pack'], '',
                     f"Stock list import {date.today().isoformat()}: {filename}"))
                med_id = cur.lastrowid
                out['new_medicines'] += 1
            if confirm_prices and r['mrp'] > 0:
                # Sirf owner ke khud tick karne par qeemat verified hoti hai
                self.conn.execute(
                    "UPDATE medicines SET mrp_pack=?, sale_price_pack=?, "
                    "price_verified=1 WHERE id=?", (r['mrp'], r['mrp'], med_id))
                out['prices_verified'] += 1
            batch_id = None
            if r['qty'] > 0:
                med = self.one("SELECT pack_units FROM medicines WHERE id=?",
                               (med_id,))
                pu = med['pack_units'] or r['pack_units'] or 1
                units = int(round(r['qty'] * pu)) if qty_mode == 'pack' \
                    else int(round(r['qty']))
                cost_unit = (r['tp'] / pu) if (tp_mode == 'pack' and pu) else r['tp']
                cur = self.conn.execute(
                    """INSERT INTO batches(medicine_id,batch_no,expiry_date,
                       qty_units,cost_per_unit,supplier_id,received_date)
                       VALUES(?,?,?,?,?,?,?)""",
                    (med_id, d['batch'] or f"IMPORT-{date.today():%Y%m%d}-{r['line']}",
                     r['expiry_iso'], units, round(cost_unit, 4), supplier_id,
                     date.today().isoformat()))
                batch_id = cur.lastrowid
                out['batches_created'] += 1
                out['stock_units_added'] += units
            self.conn.execute(
                """INSERT OR IGNORE INTO stock_imports(file_hash,row_key,filename,
                   medicine_id,batch_id,created_at) VALUES(?,?,?,?,?,?)""",
                (prev['file_hash'], r['row_key'], filename, med_id, batch_id,
                 datetime.now().isoformat(timespec='seconds')))
            out['imported_rows'] += 1
        self.audit(staff_id, 'stock_imported',
                   f"file={filename} rows={out['imported_rows']} units={out['stock_units_added']}")
        self.conn.commit()
        return out

    # ---- medicine guidance: alamat + umar + lab report (2026-12-15) ----
    # Usool: diagnosis nahi, prescription-only tajweez nahi, dosage/range
    # invent nahi. Specialist/Pharmacist review pending badge UI mein lazmi.
    def guidance_counts(self):
        return {'symptoms': self.one("SELECT COUNT(DISTINCT symptom_id) n FROM guidance_symptoms")['n'],
                'mappings': self.one("SELECT COUNT(*) n FROM guidance_symptoms")['n'],
                'lab_panels': self.one("SELECT COUNT(DISTINCT panel) n FROM guidance_lab")['n'],
                'lab_values': self.one("SELECT COUNT(*) n FROM guidance_lab")['n'],
                'fever_types': self.one("SELECT COUNT(*) n FROM guidance_fever_types")['n'],
                'diseases': self.one("SELECT COUNT(*) n FROM guidance_diseases")['n']}

    def guidance_symptoms_list(self, text=''):
        t = f"%{str(text or '').strip()}%"
        return self.q("""SELECT symptom_id, symptom_urdu, symptom_roman,
            symptom_english, specialty, referral_urgency,
            MAX(CASE WHEN otc_status='ReferralOnly' THEN 1 ELSE 0 END) referral_only
            FROM guidance_symptoms
            WHERE symptom_urdu LIKE ? OR symptom_roman LIKE ? OR symptom_english LIKE ?
            GROUP BY symptom_id ORDER BY referral_only DESC, symptom_english""", (t, t, t))

    def _guidance_brands(self, generic, limit=5):
        """Generic ke brand options catalogue se: stock/qeemat ke saath.
        Prescription/controlled aur Rx-chetawani (Verify-class, pharmacist
        tasdeeq pending) brand guidance se add nahi hoga (disabled)."""
        _, gk, _ = normalize_generic(generic)
        if not gk: return []
        rows = self.q("""SELECT m.*, COALESCE(SUM(CASE WHEN b.expiry_date>=date('now')
            THEN b.qty_units ELSE 0 END),0) AS stock_units
            FROM medicines m LEFT JOIN batches b ON b.medicine_id=m.id
            WHERE m.generic_key=? GROUP BY m.id
            ORDER BY stock_units DESC, m.brand LIMIT ?""", (gk, int(limit)))
        for r in rows:
            r['guidance_addable'] = bool(r['stock_units'] > 0 and r.get('price_verified', 1)
                                         and not r['requires_prescription']
                                         and not r.get('rx_warning') and not r['controlled'])
        return rows

    def _guidance_log(self, staff_id, kind, result, symptom_id='', test_id='',
                      age_months=None, detail=''):
        self.conn.execute("""INSERT INTO guidance_log(created_at,staff_id,kind,
            symptom_id,test_id,age_months,result,detail) VALUES(?,?,?,?,?,?,?,?)""",
            (datetime.now().isoformat(timespec='seconds'), staff_id, kind,
             symptom_id, test_id, age_months, result, detail))
        self.conn.commit()

    def guidance_evaluate(self, symptom_id, age_months=None, weight_kg=None,
                          red_flag=False, pregnant=False, allergy='',
                          chronic='', days=None, staff_id=None,
                          dengue_suspected=False):
        """Alamat guidance: umar lazmi, red flag/referral-only par doctor card,
        umar se bahar wali dawaai blocked (wajah ke saath), Verify mapping par
        pharmacist confirm lazmi (cart add UI/API gate se)."""
        rows = self.q("SELECT * FROM guidance_symptoms WHERE symptom_id=? ORDER BY choice_rank, generic",
                      (symptom_id,))
        if not rows: raise PosError("symptom_not_found")
        head = rows[0]
        base = {'symptom_id': symptom_id, 'symptom_urdu': head['symptom_urdu'],
                'symptom_roman': head['symptom_roman'], 'symptom_english': head['symptom_english'],
                'specialty': head['specialty'], 'mandatory_questions_urdu': head['mandatory_questions_urdu'],
                'red_flags_urdu': head['red_flags_urdu'], 'red_flags_english': head['red_flags_english'],
                'referral_urgency': head['referral_urgency'],
                'review_pending': True,
                'disclaimer_urdu': 'Ye rehnumai pharmacist ki nigrani ke liye hai, doctor ke mashware ka mutabadil nahi.',
                'options': [], 'blocked': []}
        if age_months is None or str(age_months) == '':
            base['result'] = 'age_required'
            base['message_urdu'] = 'Umar lazmi hai — umar diye baghair dawaai options nahi khulenge.'
            return base
        age_m = num(age_months, -1)
        if age_m < 0: raise PosError("age_invalid")
        referral_only = any(r['otc_status'] == 'ReferralOnly' for r in rows)
        if referral_only or red_flag or age_m < 1 or (symptom_id == 'fever' and age_m < 3):
            base['result'] = 'referral'
            base['message_urdu'] = ('Naujayda (0-28 din) ko guidance se dawaai nahi — doctor/hospital bhejen.'
                                    if age_m < 3 and not referral_only else
                                    'Dawaai tajweez band — mareez ko doctor/hospital bhejen.')
            self._guidance_log(staff_id, 'symptom', 'referral', symptom_id=symptom_id,
                               age_months=age_m,
                               detail='referral_only' if referral_only else ('red_flag' if red_flag else 'newborn'))
            return base
        for r in rows:
            if r['otc_status'] == 'ReferralOnly': continue
            item = dict(r)
            item['requires_pharmacist_confirm'] = bool(
                r['verification_status'] != 'Verified' or 'Verify' in (r['otc_status'] or ''))
            min_m = r['min_age_months']
            max_y = r['max_age_years']
            if min_m is not None and age_m < min_m:
                item['blocked_reason_urdu'] = (f"Umar ki wajah se nahi di ja sakti — kam az kam "
                    f"{int(min_m)} mah umar lazmi hai. {r['age_warning_urdu'] or ''}").strip()
                base['blocked'].append(item); continue
            if max_y is not None and age_m > max_y * 12:
                item['blocked_reason_urdu'] = (f"Umar ki wajah se nahi di ja sakti — sirf "
                    f"{int(max_y)} saal tak ke liye hai. {r['age_warning_urdu'] or ''}").strip()
                base['blocked'].append(item); continue
            hard = self._guidance_hard_block(
                r['generic'], age_m, weight_kg, pregnant, dengue_suspected)
            if hard:
                item['blocked_reason_urdu'] = hard
                item['hard_block'] = True
                base['blocked'].append(item); continue
            item['brands'] = [] if r['otc_status'] == 'Non-drug' else self._guidance_brands(r['generic'])
            base['options'].append(item)
        base['result'] = 'options'
        self._guidance_log(staff_id, 'symptom', 'options', symptom_id=symptom_id,
                           age_months=age_m,
                           detail=f"options={len(base['options'])} blocked={len(base['blocked'])}")
        return base

    def guidance_confirm(self, staff_id, pin, symptom_id='', generic=''):
        """Verify mapping cart mein dalne se pehle pharmacist/owner PIN confirm."""
        st = self.login(staff_id, pin)
        if not st: raise PosError("wrong_pin")
        if st['role'] not in ('owner', 'pharmacist'):
            raise PosError("pharmacist_confirm_required")
        self._guidance_log(st['id'], 'confirm', 'confirmed', symptom_id=symptom_id,
                           detail=generic)
        return {'ok': True, 'confirmed_by': st['name'], 'role': st['role']}

    NSAID_GENERICS = ('ibuprofen', 'diclofenac', 'acetylsalicylic', 'aspirin',
                      'naproxen', 'ketorolac', 'mefenamic', 'celecoxib',
                      'meloxicam', 'piroxicam', 'indomethacin', 'etoricoxib',
                      'flurbiprofen', 'dexketoprofen')

    # Sakht hard-block list — dono versions (offline + Firebase) mein EK
    # jaisi (audit-fix 2026-12-15). Firebase: guidance.ts GUIDANCE_HARD_BLOCKS.
    # List badlo to dono jagah + dono tests badlo.
    GUIDANCE_HARD_BLOCKS = (
        'aspirin_under_16', 'codeine_under_18', 'tramadol_under_18',
        'honey_under_12_months', 'ibuprofen_under_5kg',
        'domperidone_under_35kg', 'nsaid_in_pregnancy',
        'nsaid_aspirin_dengue_suspected', 'paracetamol_heat_stroke',
        'duplicate_generic_cart',
    )

    def _guidance_hard_block(self, generic, age_months, weight_kg,
                             pregnant, dengue_suspected):
        """Ek generic par sakht rok ki wajah (Urdu) ya None. Ye rok
        mapping ki umar hadd se alag hai — umar theek ho tab bhi lagti hai."""
        g = str(generic or '').lower()
        age_years = (age_months or 0) / 12
        weight = num(weight_kg, 0) or 0
        if ('aspirin' in g or 'acetylsalicylic' in g) and age_years < 16:
            return 'Aspirin 16 saal se kam ko nahi (Reye khatra).'
        if 'codeine' in g and age_years < 18:
            return 'Codeine bachchon/nojawanon ko guidance se nahi.'
        if 'tramadol' in g and age_years < 18:
            return 'Tramadol bachchon ko guidance se nahi.'
        if ('honey' in g or 'shehad' in g) and (age_months or 0) < 12:
            return 'Shehad 1 saal se kam ko nahi (botulism).'
        if 'ibuprofen' in g and 0 < weight < 5:
            return 'Ibuprofen 5kg se kam wazan par nahi.'
        if 'domperidone' in g and 0 < weight < 35:
            return 'Domperidone 35kg se kam par nahi — pharmacist/doctor faisla.'
        if pregnant and any(n in g for n in self.NSAID_GENERICS):
            return ('Hamal mein NSAID (ibuprofen/diclofenac/aspirin waghera) '
                    'guidance se nahi — 20 haftay ke baad sakht mana, pehle '
                    'bhi doctor mashwara.')
        if dengue_suspected and any(n in g for n in self.NSAID_GENERICS):
            return ('Dengue shak hai — NSAID/aspirin khoon behne ke khatray '
                    'ki wajah se nahi deni, sirf paracetamol label se.')
        return None

    def guidance_cart_check(self, medicine_ids, fever_context=''):
        """Duplicate generic warning + bukhar kism context warning:
        dengue shak mein NSAID/aspirin cart par sakht warning (khoon ka
        khatra), heat stroke mein paracetamol warning. Warning hai, sale
        ka final faisla pharmacist/doctor ka — lekin wajah wazeh likhi."""
        seen, warnings = {}, []
        ctx = str(fever_context or '').strip().lower()
        for mid in medicine_ids or []:
            med = self.one("SELECT id,brand,generic,generic_key FROM medicines WHERE id=?", (mid,))
            if not med: continue
            comps = [c for c in (med.get('generic_key') or '').split('+') if c]
            for c in comps:
                if c in seen and seen[c]['id'] != med['id']:
                    warnings.append({'generic': c.title(),
                        'message_urdu': f"Duplicate generic warning: {c.title()} cart mein pehle se hai "
                                        f"({seen[c]['brand']}) — doosri dawaai ({med['brand']}) ke saath "
                                        f"zyada miqdaar ka khatra, pharmacist se confirm karen."})
                else:
                    seen[c] = med
            if ctx in ('dengue_fever', 'dengue') and any(
                    n in (med.get('generic_key') or '') or n in (med.get('generic') or '').lower()
                    for n in self.NSAID_GENERICS):
                warnings.append({'generic': med['generic'], 'severity': 'red',
                    'message_urdu': f"🚨 DENGUE SHAK WARNING: {med['brand']} ({med['generic']}) "
                                    f"NSAID/aspirin hai — dengue shak mein ye bilkul nahi deni, "
                                    f"khoon behne ka khatra hai. Sirf paracetamol label se, "
                                    f"test/doctor rehnumai karen."})
            if ctx in ('heat_stroke', 'loo') and 'paracetamol' in (med.get('generic_key') or ''):
                warnings.append({'generic': med['generic'], 'severity': 'red',
                    'message_urdu': f"🚨 HEAT STROKE (LOO) WARNING: {med['brand']} paracetamol hai — "
                                    f"loo bukhar nahi hai, paracetamol faida nahi degi. Foran thanda "
                                    f"karen aur hospital bhejen."})
        return {'warnings': warnings, 'fever_context': ctx}

    def guidance_lab_list(self, text=''):
        t = f"%{str(text or '').strip()}%"
        return self.q("""SELECT * FROM guidance_lab WHERE panel LIKE ?
            OR analyte_urdu LIKE ? OR analyte_english LIKE ?
            ORDER BY panel, test_id""", (t, t, t))

    @staticmethod
    def _critical_hit(expr, value):
        expr = str(expr or '').strip()
        m = re.match(r'^(<=|>=|<|>)\s*(-?[\d.]+)$', expr)
        if not m: return False
        op, lim = m.group(1), float(m.group(2))
        return {'<=': value <= lim, '>=': value >= lim,
                '<': value < lim, '>': value > lim}[op]

    def guidance_lab_evaluate(self, test_id, value=None, range_low=None,
                              range_high=None, unit='', staff_id=None):
        """Lab rehnumai: critical hadd par laal (dawaai tajweez band, foran
        doctor), report range se bahar peela, andar sabz. Range darj na ho
        aur critical bhi na ho to rang NAHI — range invent nahi hoti."""
        r = self.one("SELECT * FROM guidance_lab WHERE test_id=?", (test_id,))
        if not r: raise PosError("lab_test_not_found")
        if value is None or str(value) == '': raise PosError("lab_value_required")
        v = num(value, None)
        if v is None: raise PosError("lab_value_invalid")
        out = dict(r); out.update({'value': v, 'unit': unit or r['unit_options'],
            'range_low': range_low, 'range_high': range_high, 'review_pending': True,
            'disclaimer_urdu': 'Ye rehnumai pharmacist ki nigrani ke liye hai, doctor ke mashware ka mutabadil nahi.',
            'medicine_suggestion': None})
        if self._critical_hit(r['critical_low'], v) or self._critical_hit(r['critical_high'], v):
            out['result'] = 'red'
            out['message_urdu'] = r['critical_action_urdu'] or 'Laal (critical): dawaai tajweez band, foran doctor/hospital bhejen.'
        elif range_low in (None, '') or range_high in (None, ''):
            out['result'] = 'no_range'
            out['message_urdu'] = ('Report par chhapi reference range darj nahi hui, is liye rang nahi lagaya gaya. '
                                   'Report ki range se muqabla karen — system range invent nahi karta.')
        elif v < num(range_low) or v > num(range_high):
            out['result'] = 'yellow'
            out['message_urdu'] = 'Value report ki range se bahar hai — doctor ko dikhayen. ' + (r['yellow_doctor_timing_urdu'] or '')
        else:
            out['result'] = 'green'
            out['message_urdu'] = 'Value report ki range ke andar hai. Alamat hon to doctor/pharmacist se mashwara karen.'
        fever_map = {'LAB27': 'malaria_fever', 'LAB28': 'dengue_fever',
                     'LAB29': 'dengue_fever', 'LAB30': 'typhoid_fever',
                     'LAB31': 'typhoid_fever'}
        fid = fever_map.get(test_id)
        out['fever_type_id'] = fid or ''
        out['fever_note_urdu'] = ''
        if fid:
            fr = self.one("SELECT * FROM guidance_fever_types WHERE fever_type_id=?", (fid,))
            if fr:
                out['fever_note_urdu'] = (
                    f"Bukhar kism note — {fr['name_urdu']}: {fr['test_guidance_urdu']} "
                    f"({fr['test_timing']}). Kya nahi dena: {fr['do_not_give_urdu']} "
                    f"Ye test akela diagnosis nahi hai, doctor se tasdeeq karwayen.")
        self._guidance_log(staff_id, 'lab', out['result'], test_id=test_id,
                           detail=f"value={v}")
        return out

    # Bukhar kism pehchan: jawab -> (fever_type_id, weight). Ye scoring
    # sirf "shak ho sakta hai" rehnumai hai, diagnosis hargiz nahi.
    FEVER_ANSWER_WEIGHTS = {
        'chills': [('malaria_fever', 3), ('uti_fever', 1), ('pneumonia_fever', 1)],
        'rash': [('dengue_fever', 3), ('measles_fever', 3), ('drug_fever', 2)],
        'body_pain': [('dengue_fever', 3), ('viral_fever', 1), ('covid_flu_fever', 2),
                      ('malaria_fever', 1)],
        'eye_pain': [('dengue_fever', 3)],
        'cough': [('viral_fever', 2), ('pneumonia_fever', 2), ('covid_flu_fever', 2),
                  ('tb_fever', 1)],
        'breathlessness': [('pneumonia_fever', 3), ('covid_flu_fever', 1)],
        'urine_burning': [('uti_fever', 4)],
        'sore_throat': [('throat_fever', 4), ('viral_fever', 1)],
        'ear_pain': [('ear_fever', 4)],
        'jaundice': [('hepatitis_fever', 4)],
        'diarrhea_vomiting': [('gastro_fever', 4), ('typhoid_fever', 1)],
        'neck_stiffness': [('meningitis_fever', 5)],
        'heat_exposure': [('heat_stroke', 5)],
        'confusion': [('heat_stroke', 3), ('meningitis_fever', 3)],
        'new_medicine': [('drug_fever', 4)],
        'night_sweats_weight_loss': [('tb_fever', 4)],
        'runny_nose': [('viral_fever', 3), ('covid_flu_fever', 1)],
        'abdominal_pain': [('typhoid_fever', 2), ('uti_fever', 1), ('dengue_fever', 1)],
    }
    FEVER_REFERRAL_ONLY = ('meningitis_fever', 'heat_stroke')

    def guidance_fever_types_list(self, text=''):
        t = f"%{str(text or '').strip()}%"
        return self.q("""SELECT * FROM guidance_fever_types
            WHERE name_urdu LIKE ? OR name_roman LIKE ? OR name_english LIKE ?
            ORDER BY name_english""", (t, t, t))

    def guidance_fever_evaluate(self, answers=None, days=None, season_region='',
                                age_months=None, staff_id=None):
        """Bukhar kism pehchan sawalat se mumkin kismain (shak rehnumai,
        diagnosis nahi). Meningitis/heat stroke referral-only: foran
        hospital card. Dengue shak par NSAID block warning saath."""
        answers = answers or {}
        if isinstance(answers, (list, tuple)):
            answers = {a: True for a in answers}
        scores = {}
        for key, yes in answers.items():
            if not yes: continue
            for fid, w in self.FEVER_ANSWER_WEIGHTS.get(key, []):
                scores[fid] = scores.get(fid, 0) + w
        d = num(days, None) if days not in (None, '') else None
        if d is not None:
            if d >= 3: scores['typhoid_fever'] = scores.get('typhoid_fever', 0) + 2
            if d >= 14: scores['tb_fever'] = scores.get('tb_fever', 0) + 3
            if 2 <= d <= 7: scores['dengue_fever'] = scores.get('dengue_fever', 0) + 1
        season = str(season_region or '').lower()
        if any(k in season for k in ('barsaat', 'barish', 'monsoon', 'aug', 'sep', 'oct')):
            for fid in ('dengue_fever', 'malaria_fever'):
                scores[fid] = scores.get(fid, 0) + 1
        if any(k in season for k in ('garmi', 'garam', 'loo', 'summer', 'heat')):
            scores['heat_stroke'] = scores.get('heat_stroke', 0) + 1
            scores['typhoid_fever'] = scores.get('typhoid_fever', 0) + 1
        if any(k in season for k in ('sardi', 'winter', 'dec', 'jan')):
            scores['covid_flu_fever'] = scores.get('covid_flu_fever', 0) + 1
            scores['pneumonia_fever'] = scores.get('pneumonia_fever', 0) + 1
        rows = {r['fever_type_id']: r for r in self.q("SELECT * FROM guidance_fever_types")}
        ranked = sorted(((fid, sc) for fid, sc in scores.items() if sc > 0 and fid in rows),
                        key=lambda x: (-x[1], x[0]))[:5]
        possible = []
        for fid, sc in ranked:
            item = dict(rows[fid]); item['score'] = sc
            item['referral_only'] = fid in self.FEVER_REFERRAL_ONLY
            item['shak_note_urdu'] = (f"Shak ho sakta hai: {item['name_urdu']} — ye diagnosis "
                                      f"nahi hai, test karwayen aur doctor se tasdeeq karwayen.")
            possible.append(item)
        top = possible[0]['fever_type_id'] if possible else ''
        emergency = top in self.FEVER_REFERRAL_ONLY
        dengue_suspected = any(x['fever_type_id'] == 'dengue_fever' and x['score'] >= 3
                               for x in possible)
        out = {'result': 'referral' if emergency else 'possible_types',
               'possible_types': possible, 'top_fever_type': top,
               'dengue_suspected': dengue_suspected,
               'nsaid_block_warning_urdu': (
                   '🚨 Dengue ka shak hai — NSAID/aspirin/diclofenac/ibuprofen bilkul nahi deni '
                   '(khoon ka khatra). Sirf paracetamol label se, NS1/IgM test din gin kar, '
                   'doctor rehnumai.' if dengue_suspected else ''),
               'review_pending': True,
               'disclaimer_urdu': 'Ye rehnumai pharmacist ki nigrani ke liye hai, doctor ke '
                                  'mashware ka mutabadil nahi. Ye diagnosis nahi hai.'}
        if emergency:
            t = rows[top]
            out['message_urdu'] = (
                '🚨 Foran hospital bhejen — ghar par dawaai de kar intezar nahi karna. '
                + ('Loo (heat stroke) bukhar nahi hai: paracetamol nahi deni, foran thanda '
                   'karen (geeli chadar/pankha/thanda pani) aur hospital le jayen. '
                   'Behosh ko munh se kuch nahi.' if top == 'heat_stroke' else
                   'Gardan-tor (meningitis) ka shak hai — sirf referral hai, counter par '
                   'antibiotic/steroid nahi dena.'))
            out['referral_card'] = t
        elif not possible:
            out['message_urdu'] = ('Sawalat se koi kism wazeh nahi hui — bukhar 3 din se zyada ho, '
                                   'ya red flag ho to doctor ko dikhayen. Paracetamol label se, '
                                   'pani/ORS, araam.')
        self._guidance_log(staff_id, 'fever_type', out['result'],
                           symptom_id=top, age_months=num(age_months, None),
                           detail=','.join(f"{x['fever_type_id']}:{x['score']}" for x in possible))
        return out

    def guidance_diseases_list(self, text=''):
        """30 bimariyan search Urdu/Roman/English. Burden numbers screen par
        NAHI (DB mein rakhe hi nahi). Verify rows par pharmacist confirm badge."""
        t = f"%{str(text or '').strip()}%"
        rows = self.q("""SELECT * FROM guidance_diseases
            WHERE name_urdu LIKE ? OR name_roman LIKE ? OR name_english LIKE ?
               OR category LIKE ? OR specialty LIKE ?
            ORDER BY category, name_english""", (t, t, t, t, t))
        for r in rows:
            r['requires_pharmacist_confirm'] = r['verification_status'] != 'Verified'
            r['review_pending'] = True
        return rows

    def guidance_disease_detail(self, disease_id, staff_id=None):
        r = self.one("SELECT * FROM guidance_diseases WHERE disease_id=?", (disease_id,))
        if not r: raise PosError("disease_not_found")
        r['requires_pharmacist_confirm'] = r['verification_status'] != 'Verified'
        r['review_pending'] = True
        r['disclaimer_urdu'] = ('Ye rehnumai pharmacist ki nigrani ke liye hai, doctor ke '
                                'mashware ka mutabadil nahi. Bimari ka ilaaj guidance se '
                                'tajweez nahi hota.')
        self._guidance_log(staff_id, 'disease', r['referral_urgency'],
                           symptom_id=disease_id)
        return r

    def guidance_log_list(self, limit=50):
        return self.q("""SELECT g.*, s.name staff_name FROM guidance_log g
            LEFT JOIN staff s ON s.id=g.staff_id ORDER BY g.id DESC LIMIT ?""", (int(limit),))


    # ---- backup / restore ----
    def backup(self, dest_dir, staff_id=None):
        os.makedirs(dest_dir, exist_ok=True)
        stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
        dest = os.path.join(dest_dir, f'golipos-backup-{stamp}.db')
        with self.lock:
            self.conn.commit()
            src = sqlite3.connect(self.path); dst = sqlite3.connect(dest)
            src.backup(dst); dst.close(); src.close()
            ok = self.verify_backup(dest)
            # Backup file akeli honi chahiye: WAL mode hata kar -wal/-shm saaf karo
            c = sqlite3.connect(dest)
            c.execute("PRAGMA journal_mode=DELETE"); c.close()
            for suffix in ('-wal', '-shm'):
                if os.path.exists(dest + suffix):
                    os.remove(dest + suffix)
            if not ok['ok']:
                raise PosError("backup_verify_failed")
            self.audit(staff_id, 'backup_created', os.path.basename(dest))
            for k, v in (('last_backup_at',
                          datetime.now().isoformat(timespec='seconds')),
                         ('last_backup_file', os.path.basename(dest))):
                self.conn.execute(
                    "INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (k, v))
            self.conn.commit()
        return dest

    def auto_backup_if_due(self, default_dir, now=None, staff_id=None):
        """Auto backup asal chalao: Settings mein ON ho, waqt guzar gaya
        ho aur aaj ka auto backup na hua ho to backup banao (Settings
        wala folder ya default backups/). Warna None. App start par aur
        har sale ke baad bulaya jata hai; nakami sale nahi rokti (app
        taraf try/except), lekin error setting mein note ho jata hai."""
        if not self._bool_setting('auto_backup', False):
            return None
        now = now or datetime.now()
        due_time = self.get_setting('auto_backup_time', '21:00') or '21:00'
        last = self.get_setting('last_auto_backup_date') or ''
        if last == now.date().isoformat():
            return None
        # Catch-up: kal ka backup miss ho gaya tha (computer band tha) to
        # aaj due waqt se pehle bhi backup ban jata hai.
        missed = bool(last) and last < (now.date() - timedelta(days=1)).isoformat()
        if now.strftime('%H:%M') < due_time and not missed:
            return None
        folder = self.get_setting('backup_folder').strip() or default_dir
        try:
            path = self.backup(folder, staff_id=staff_id)
        except Exception as e:
            self.set_setting('last_auto_backup_error',
                             f"{now.isoformat(timespec='seconds')} {e}")
            raise
        self.set_setting('last_auto_backup_date', now.date().isoformat())
        self.set_setting('last_auto_backup_error', '')
        self.audit(staff_id, 'auto_backup_created', os.path.basename(path))
        self.conn.commit()
        return path

    # Restore ke liye zaroori tables+base columns (migration columns
    # purani backup mein na hon to restore par khud add ho jate hain).
    BACKUP_REQUIRED = {
        'staff': {'id', 'name', 'pin_salt', 'pin_hash', 'role'},
        'medicines': {'id', 'brand', 'barcode', 'pack_units',
                      'sale_price_pack'},
        'sales': {'id', 'staff_id', 'created_at', 'total', 'paid'},
        'sale_items': {'id', 'sale_id', 'medicine_id', 'batch_id',
                       'qty_units'},
        'batches': {'id', 'medicine_id', 'batch_no', 'expiry_date',
                    'qty_units'},
        'customers': {'id', 'name'}, 'suppliers': {'id', 'name'},
        'khata': {'id', 'party_type', 'party_id', 'kind', 'amount'},
        'settings': {'key', 'value'},
    }

    @staticmethod
    def verify_backup(path):
        """Backup jaanch: integrity + zaroori tables/columns + trigger
        nahi. Red-team: sirf table-naam wali crafted DB (ghalat
        columns) verify pass karke restore par app tod gayi thi, aur
        trigger-wali backup sale par stock 999999 kar gayi thi."""
        if not os.path.isfile(path):
            return {'ok': False, 'error': 'file_not_found'}
        try:
            c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                integrity = c.execute("PRAGMA integrity_check").fetchone()[0]
                tables = {r[0] for r in c.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
                triggers = [r[0] for r in c.execute(
                    "SELECT name FROM sqlite_master WHERE type='trigger'")]
                counts, missing = {}, []
                for t, cols in PharmacyDB.BACKUP_REQUIRED.items():
                    if t not in tables:
                        missing.append(t); continue
                    have = {r[1] for r in c.execute(
                        f"PRAGMA table_info({t})")}
                    if not cols <= have:
                        missing.append(f"{t}:{','.join(sorted(cols - have))}")
                    counts[t] = c.execute(
                        f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            finally:
                c.close()
        except Exception:
            return {'ok': False, 'error': 'not_a_database'}
        ok = integrity == 'ok' and not missing and not triggers
        return {'ok': ok, 'integrity': integrity, 'counts': counts,
                'missing': missing, 'triggers': triggers,
                'size_bytes': os.path.getsize(path)}

    def restore_backup(self, backup_path, staff_id=None):
        """Backup se restore. Pehle integrity jaanch, phir maujooda DB ki
        safety copy (pre-restore), phir restore. Ghalat file par kuch nahi badalta."""
        check = self.verify_backup(backup_path)
        if not check['ok']:
            raise PosError("backup_invalid")
        with self.lock:
            self.conn.commit()
            stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
            safety = self.path + f'.pre-restore-{stamp}.db'
            src = sqlite3.connect(self.path); dst = sqlite3.connect(safety)
            src.backup(dst); dst.close(); src.close()
            self.conn.close()
            try:
                shutil.copyfile(backup_path, self.path)
                for suffix in ('-wal', '-shm'):
                    if os.path.exists(self.path + suffix):
                        os.remove(self.path + suffix)
                self.conn = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
                self.conn.row_factory = sqlite3.Row
                self.conn.execute("PRAGMA journal_mode=WAL")
                self.conn.execute("PRAGMA busy_timeout=30000")
                self.conn.executescript(SCHEMA)
                for table, migs in TABLE_MIGRATIONS.items():
                    tcols = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}
                    for name, decl in migs:
                        if name not in tcols:
                            self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
                # Asal jaanch: zaroori query chalti hai ya nahi
                self.conn.execute(
                    "SELECT id,name,role FROM staff LIMIT 1").fetchone()
                self.conn.execute(
                    "SELECT id,brand FROM medicines LIMIT 1").fetchone()
                self.conn.commit()
                self.audit(staff_id, 'backup_restored',
                           f"{os.path.basename(backup_path)} safety={os.path.basename(safety)}")
                self.conn.commit()
            except Exception:
                # Restore aadha fail ho to safety copy khud wapas —
                # dukaan tooti DB par na reh jaye.
                try:
                    self.conn.close()
                except Exception:
                    pass
                shutil.copyfile(safety, self.path)
                for suffix in ('-wal', '-shm'):
                    if os.path.exists(self.path + suffix):
                        os.remove(self.path + suffix)
                self.conn = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
                self.conn.row_factory = sqlite3.Row
                self.conn.execute("PRAGMA journal_mode=WAL")
                self.conn.execute("PRAGMA busy_timeout=30000")
                raise PosError("backup_invalid")
        return {'ok': True, 'restored_from': os.path.basename(backup_path),
                'safety_copy': os.path.basename(safety), 'counts': check['counts']}

    def export_csv_zip(self, staff_id=None):
        """Data export (owner): sales/stock/khata/customers/suppliers/
        medicines CSV zip. Licence band par bhi chalta hai (data
        kabhi band nahi). PIN hash/settings/FBR token export mein
        NAHI jate."""
        tables = {
            'sales.csv': "SELECT id,staff_id,customer_id,created_at,subtotal,"
                         "discount_pct,discount_amount,total,paid,"
                         "payment_method FROM sales ORDER BY id",
            'sale_items.csv': "SELECT si.sale_id,m.brand,si.batch_id,"
                              "si.qty_units,si.unit_price,si.line_total "
                              "FROM sale_items si JOIN medicines m "
                              "ON m.id=si.medicine_id ORDER BY si.id",
            'stock.csv': "SELECT m.brand,m.generic,m.barcode,b.batch_no,"
                         "b.expiry_date,b.qty_units,b.cost_per_unit "
                         "FROM batches b JOIN medicines m "
                         "ON m.id=b.medicine_id ORDER BY m.brand,b.expiry_date",
            'medicines.csv': "SELECT id,brand,generic,company,barcode,"
                             "pack_units,strip_units,mrp_pack,"
                             "sale_price_pack FROM medicines ORDER BY brand",
            'customers.csv': "SELECT id,name,phone FROM customers ORDER BY name",
            'suppliers.csv': "SELECT id,name,phone FROM suppliers ORDER BY name",
            'khata.csv': "SELECT id,party_type,party_id,kind,amount,note,"
                         "created_at,ref FROM khata ORDER BY id",
        }
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
            for fname, sql in tables.items():
                rows = self.q(sql)
                out = io.StringIO()
                if rows:
                    w = csv.DictWriter(out, fieldnames=list(rows[0].keys()))
                    w.writeheader(); w.writerows(rows)
                z.writestr(fname, out.getvalue())
        self.audit(staff_id, 'data_exported', 'csv zip')
        self.conn.commit()
        return buf.getvalue()

    def dashboard(self):
        alerts = self.expiry_alerts()
        today = date.today().isoformat()
        cost = self.one("""SELECT COALESCE(SUM(si.qty_units*si.cost_per_unit),0) c
            FROM sale_items si JOIN sales s ON s.id=si.sale_id
            WHERE date(s.created_at)=?""", (today,))['c']
        ret = self.one("""SELECT COALESCE(SUM(ri.qty_units*ri.cost_per_unit),0) c
            FROM sale_return_items ri JOIN sale_returns r ON r.id=ri.return_id
            WHERE date(r.created_at)=?""", (today,))['c']
        dc = self.day_cash()
        # Munafa: aaj sale - laagat - return refund + wapas aayi laagat
        profit = round(dc['sales_total'] - cost - dc['returns_total'] + ret, 2)
        # Near expiry = expire shuda + Settings ke alert dinon ke andar
        near = len(alerts.get('alert', [])) + len(alerts.get('expired', []))
        # Backup purana hai? Kabhi na hua ya 7 din se zyada — dashboard warning.
        last_backup = (self.get_setting('last_backup_at') or '')[:10]
        try:
            backup_stale = (not last_backup) or (
                date.today() - date.fromisoformat(last_backup)).days > 7
        except ValueError:
            backup_stale = True
        return {'today': dc, 'low_stock': self.low_stock(),
                'backup_stale': backup_stale, 'last_backup_at': last_backup,
                'expiry_counts': {k: len(v) for k, v in alerts.items()
                                  if isinstance(v, list)},
                'expiry_alert_days': alerts.get('alert_days', 30),
                'near_expiry_count': near, 'today_profit': profit,
                'settings': self.public_settings(),
                'today_cost': round(cost, 2),
                'medicines_count': self.one("SELECT COUNT(*) n FROM medicines")['n'],
                'catalogue': self.catalogue_counts(), 'shop': self.shop_info(),
                'held_count': self.one("SELECT COUNT(*) n FROM held_bills")['n'],
                'customer_udhaar': round(sum(p['balance'] for p in self.parties('customer') if p['balance'] > 0), 2)}

# ---- stock import helpers (CSV/TSV/XLSX, stdlib only) ----
IMPORT_FIELDS = ['brand', 'generic', 'strength', 'dosage_form', 'company',
                 'pack', 'qty', 'expiry', 'tp', 'mrp', 'batch', 'barcode']
_IMPORT_SYNONYMS = {
    'brand': ['brand', 'medicine', 'medicine name', 'product', 'product name',
              'item', 'item name', 'name', 'dawaai', 'dawai'],
    'generic': ['generic', 'salt', 'generic name', 'composition', 'formula'],
    'strength': ['strength', 'power', 'mg'],
    'dosage_form': ['dosage form', 'form', 'type', 'dosage'],
    'company': ['company', 'manufacturer', 'mfr', 'brand company'],
    'pack': ['pack', 'pack size', 'packing', 'pack label'],
    'qty': ['qty', 'quantity', 'stock', 'packs', 'qty packs', 'balance',
            'closing stock', 'units'],
    'expiry': ['expiry', 'expiry date', 'exp', 'exp date', 'expire'],
    'tp': ['tp', 'trade price', 'cost', 'cost price', 'purchase price',
           'rate', 'tp pack'],
    'mrp': ['mrp', 'retail price', 'sale price', 'price', 'mrp pack'],
    'batch': ['batch', 'batch no', 'batch number', 'lot'],
    'barcode': ['barcode', 'bar code', 'ean'],
}

def suggest_import_mapping(headers):
    norm = {re.sub(r'[^a-z0-9 ]', ' ', str(h).lower()).strip(): h
            for h in headers}
    out, used = {}, set()
    for field, syns in _IMPORT_SYNONYMS.items():
        for s in syns:
            if s in norm and norm[s] not in used:
                out[field] = norm[s]; used.add(norm[s]); break
    return out

def parse_pack_label(pack_label, dosage_form=''):
    """'2x6s' -> (12,6,'tablet'); '100ml' -> (1,1,'bottle'); khali -> (1,1,form)."""
    text = str(pack_label or '').lower().replace("'", '').replace('’', '')
    m = re.search(r'(\d+)\s*x\s*(\d+)', text)
    if m:
        strips, per = int(m.group(1)), int(m.group(2))
        return strips * per, per, 'tablet'
    m = re.search(r'(\d+)\s*(?:s|tabs?|tablets?|caps?|capsules?)\b', text)
    if m:
        n = int(m.group(1))
        return n, min(n, 10), 'tablet'
    if re.search(r'\d+\s*ml\b', text):
        return 1, 1, 'bottle'
    form = str(dosage_form or '').lower()
    unit = {'syrup': 'bottle', 'suspension': 'bottle', 'drops': 'bottle',
            'injection': 'vial', 'cream': 'tube', 'ointment': 'tube',
            'capsule': 'capsule', 'tablet': 'tablet'}.get(form, 'unit')
    return 1, 1, unit

def parse_import_expiry(raw):
    """Expiry text -> ISO date ya None. Formats: 2027-06-30, 30-06-2027,
    30/06/2027, 06/2027 (mahina aakhir), Jun-27, Excel serial number."""
    text = normalize_digits(str(raw or '')).strip()
    if not text:
        return None
    if re.fullmatch(r'\d+(\.\d+)?', text) and float(text) > 20000:
        # Excel serial (1899-12-30 bunyaad)
        return (date(1899, 12, 30) + timedelta(days=int(float(text)))).isoformat()
    for fmt in ('%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y', '%d-%m-%y', '%d/%m/%y',
                '%Y/%m/%d'):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            pass
    m = re.fullmatch(r'(\d{1,2})[/-](\d{4})', text)
    if m:
        month, year = int(m.group(1)), int(m.group(2))
        if 1 <= month <= 12:
            return date(year, month, calendar.monthrange(year, month)[1]).isoformat()
        return None
    for fmt in ('%b-%y', '%b %Y', '%B %Y', '%b-%Y'):
        try:
            d = datetime.strptime(text.title(), fmt).date()
            return date(d.year, d.month,
                        calendar.monthrange(d.year, d.month)[1]).isoformat()
        except ValueError:
            pass
    return None

def parse_stock_table(filename='', content_text=None, content_b64=None):
    """CSV/TSV text ya XLSX (base64) -> rows ki list (pehli row headers)."""
    name = str(filename or '').lower()
    if content_b64 and (name.endswith('.xlsx') or not content_text):
        try:
            return _parse_xlsx(base64.b64decode(content_b64))
        except Exception:
            raise PosError('import_xlsx_unreadable')
    text = content_text or ''
    if not text.strip():
        raise PosError('import_empty_file')
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=',;\t|')
    except csv.Error:
        dialect = csv.excel
    rows = [r for r in csv.reader(io.StringIO(text), dialect)]
    return [r for r in rows if any(str(c).strip() for c in r)]

def _parse_xlsx(raw):
    """Minimal XLSX reader (stdlib zip+xml): pehli sheet, shared strings."""
    ns = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
    zf = zipfile.ZipFile(io.BytesIO(raw))
    shared = []
    if 'xl/sharedStrings.xml' in zf.namelist():
        root = ET.fromstring(zf.read('xl/sharedStrings.xml'))
        for si in root.findall('m:si', ns):
            shared.append(''.join(t.text or '' for t in si.iter(
                '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t')))
    sheets = sorted(n for n in zf.namelist()
                    if re.fullmatch(r'xl/worksheets/sheet\d+\.xml', n))
    if not sheets:
        raise PosError('import_xlsx_no_sheet')
    root = ET.fromstring(zf.read(sheets[0]))
    rows = []
    for row in root.iter('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}row'):
        cells = {}
        for c in row.findall('m:c', ns):
            ref = c.get('r', '')
            col = 0
            for ch in re.match(r'[A-Z]+', ref).group(0) if re.match(r'[A-Z]+', ref) else '':
                col = col * 26 + (ord(ch) - 64)
            col -= 1
            t = c.get('t')
            v = c.find('m:v', ns)
            if t == 's' and v is not None:
                val = shared[int(v.text)] if int(v.text) < len(shared) else ''
            elif t == 'inlineStr':
                val = ''.join(x.text or '' for x in c.iter(
                    '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t'))
            elif v is not None:
                val = v.text or ''
            else:
                val = ''
            if col >= 0:
                cells[col] = val
        if cells:
            rows.append([cells.get(i, '') for i in range(max(cells) + 1)])
    return rows

def seed_demo(db):
    """Demo data — har entry par DEMO label. Asal dawaai/qeemat nahi."""
    if db.one("SELECT COUNT(*) n FROM staff")['n']: return False
    db.add_staff('DEMO Malik (Owner)', '1234', 'owner', 20, demo=1)
    db.add_staff('DEMO Counter Staff', '2222', 'counter', 5, demo=1)
    db.conn.execute("UPDATE staff SET must_change_pin=1 WHERE demo=1")
    db.conn.commit()
    sup = db.add_party('supplier', 'DEMO Supplier', '0300-0000000', demo=1)
    db.add_party('customer', 'DEMO Customer', '0300-0000000', demo=1)
    today = date.today()
    def exp(days): return (today + timedelta(days=days)).isoformat()
    m1 = db.add_medicine(brand='DEMO Dawa A 500mg', generic='DEMO Generic A', company='DEMO Company',
        barcode='DEMO-001', pack_units=100, strip_units=10, unit_name='tablet', mrp_pack=300, sale_price_pack=300,
        low_stock_units=100, demo=1)
    db.receive_goods(m1, 'DEMO-B1', exp(25), 200, 2.0, sup)     # 30 din alert
    db.receive_goods(m1, 'DEMO-B2', exp(200), 300, 2.0, sup)
    m2 = db.add_medicine(brand='DEMO Dawa B Syrup', generic='DEMO Generic B', company='DEMO Company',
        barcode='DEMO-002', pack_units=1, strip_units=1, unit_name='bottle', mrp_pack=250,
        sale_price_pack=250, low_stock_units=10, demo=1)
    db.receive_goods(m2, 'DEMO-B3', exp(55), 8, 180, sup)       # low + 60 din
    m3 = db.add_medicine(brand='DEMO Dawa C (Rx)', generic='DEMO Generic C', company='DEMO Company',
        barcode='DEMO-003', pack_units=30, strip_units=10, unit_name='tablet', mrp_pack=600, sale_price_pack=600,
        low_stock_units=30, requires_prescription=1, controlled=1, demo=1)
    db.receive_goods(m3, 'DEMO-B4', exp(80), 90, 15, sup)       # 90 din, controlled
    m4 = db.add_medicine(brand='DEMO Dawa D (Expired Demo)', generic='DEMO Generic D', company='DEMO Company',
        barcode='DEMO-004', pack_units=50, strip_units=10, unit_name='tablet', mrp_pack=200, sale_price_pack=200,
        low_stock_units=50, demo=1)
    db.receive_goods(m4, 'DEMO-B5-EXPIRED', exp(-10), 50, 3, sup)  # expired — sale band
    return True

def _source_key(source, *parts):
    raw = '|'.join([source or ''] + [str(p or '').strip().lower() for p in parts])
    return hashlib.sha1(raw.encode('utf-8')).hexdigest()

def bundled_data_dir():
    """Bundled data/ folder: dev mein software/data, EXE (PyInstaller) mein
    sys._MEIPASS/data. Dukaan DB EXE ke saath rehti hai (app.py dekhein)."""
    meipass = getattr(sys, '_MEIPASS', None)
    if meipass and os.path.isdir(os.path.join(meipass, 'data')):
        return os.path.join(meipass, 'data')
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')

def _merge_medicine_into(db, merged_id, keeper_id, detail=''):
    """Duplicate catalogue row keeper mein merge: stock/sale/controlled/
    goods/stock-import references keeper par, owner confirm qeemat mehfooz
    (keeper ki qeemat confirm na ho aur merged ki ho to wohi muntaqil),
    phir merged row delete. Audit log mein nishan rehta hai."""
    if merged_id == keeper_id:
        return False
    merged = db.one("SELECT * FROM medicines WHERE id=?", (merged_id,))
    keeper = db.one("SELECT * FROM medicines WHERE id=?", (keeper_id,))
    if not merged or not keeper:
        return False
    for table in ('batches', 'sale_items', 'controlled_register',
                  'goods_receipts', 'stock_imports'):
        db.conn.execute(f"UPDATE {table} SET medicine_id=? WHERE medicine_id=?",
                        (keeper_id, merged_id))
    if merged.get('price_verified') and not keeper.get('price_verified'):
        db.conn.execute(
            "UPDATE medicines SET sale_price_pack=?, mrp_pack=?, "
            "price_verified=1 WHERE id=?",
            (merged['sale_price_pack'], merged['mrp_pack'], keeper_id))
    db.conn.execute("DELETE FROM medicines WHERE id=?", (merged_id,))
    db.audit(None, 'catalogue_merge',
             f"{merged['brand']} (id={merged_id}) -> {keeper['brand']} "
             f"(id={keeper_id}) {detail}".strip())
    return True


def import_bundled_catalogue(db, data_dir=None, force=False):
    """Bundled Pakistan catalogue DB mein import karo (idempotent, mehfooz).

    CEO plan cleanup 2026-12-14 ke baad sirf Pakistan catalogue hai;
    India/Bangladesh reference owner faislay par hataya gaya (backup
    hidden_files/backup-reference-catalogue-2026-12-14/ mein hai).
    Naya version aane par: catalogue ki wo rows jin ka koi batch/sale/
    controlled/goods reference nahi, saaf karke dobara dalti hain (dedupe/
    normalize ka asar). Jin catalogue dawaaiyon par stock/sale hai, wo
    rehti hain aur un ke catalogue fields update ho jate hain. Demo aur
    dukaan ki apni dawaaiyan (source khali) kabhi nahi chhedi jatin.
    Qeemat verify kiye baghair billing band rehti hai (price_verified=0),
    lekin owner ki confirm ki hui qeemat (price_verified=1) mehfooz rehti hai.

    Data safai 2026-12-15: saaf brand naam (asal brand_original mein,
    search dono par), Verified-class Rx sakht (requires_prescription),
    Verify-class Rx sirf rx_warning chetawani badge. Jin rows ki pehchan
    badli un ka prev_source_key purani stocked row ko wohi update karta
    hai. 23 duplicate merge rows (data/catalogue_merges.csv) ka
    stock/sale keeper par muntaqil ho jata hai, kuch zaya nahi hota.
    """
    data_dir = data_dir or bundled_data_dir()
    manifest_path = os.path.join(data_dir, 'catalogue_manifest.json')
    version = ''
    if os.path.isfile(manifest_path):
        with open(manifest_path, encoding='utf-8') as fh:
            version = json.load(fh).get('version', '')
    done = db.one("SELECT value FROM settings WHERE key='catalogue_version'")
    if not force and version and done and done['value'] == version:
        return {'skipped': True, 'version': version, **db.catalogue_counts()}
    pk_path = os.path.join(data_dir, 'pakistan_medicines.csv')
    inserted = updated = removed_old = merged_count = 0
    if os.path.isfile(pk_path):
        with open(pk_path, newline='', encoding='utf-8') as fh:
            cleaned = list(csv.DictReader(fh))
        merges = []
        merges_path = os.path.join(data_dir, 'catalogue_merges.csv')
        if os.path.isfile(merges_path):
            with open(merges_path, newline='', encoding='utf-8') as fh:
                merges = list(csv.DictReader(fh))
        merge_keys = {m['merged_source_key'] for m in merges}
        # Stock/sale wali catalogue rows mehfooz; baqi purani catalogue saaf
        referenced = {r['medicine_id'] for r in db.q(
            """SELECT medicine_id FROM batches UNION SELECT medicine_id FROM sale_items
               UNION SELECT medicine_id FROM controlled_register
               UNION SELECT medicine_id FROM goods_receipts""")}
        def _key(r):
            return _source_key(r['source'], r['brand'], r.get('generic_key', ''),
                               r.get('strength', ''), r.get('dosage_form', ''),
                               r['company'], r['pack_label'], r.get('drap_reg_no', ''))
        new_keys = {_key(r) for r in cleaned}
        prev_keys = {(r.get('prev_source_key') or '') for r in cleaned} - {''}
        old_cat = db.q("SELECT id,brand,company,pack_label,price_verified,sale_price_pack,mrp_pack,source_key "
                       "FROM medicines WHERE source IS NOT NULL AND source<>''")
        keep = {}
        for r in old_cat:
            if r['source_key'] in merge_keys:
                continue  # merge wali row neeche keeper mein jayegi, match na bane
            if r['id'] in referenced:
                keep.setdefault((r['brand'].lower(), (r['company'] or '').lower()), []).append(r)
            elif r['source_key'] in new_keys or r['source_key'] in prev_keys:
                continue  # wohi row hai, neeche update ho jayegi (idempotent)
            else:
                db.conn.execute("DELETE FROM medicines WHERE id=?", (r['id'],))
                removed_old += 1

        def _update_med(med_id, r, key):
            db.conn.execute(
                """UPDATE medicines SET brand=?,brand_original=?,generic=?,generic_key=?,
                   strength=?,dosage_form=?,company=?,
                   barcode=CASE WHEN COALESCE(barcode,'')='' THEN ? ELSE barcode END,
                   pack_units=?,strip_units=?,
                   unit_name=?,mrp_pack=CASE WHEN price_verified=1 THEN mrp_pack ELSE ? END,
                   requires_prescription=?,rx_warning=?,rx_class=?,source=?,country=?,
                   pack_label=?,catalogue_status=?,verification_label=?,drap_reg_no=?,
                   category=?,item_category=?,warranty_note=CASE WHEN warranty_note<>'' THEN warranty_note ELSE ? END,source_key=?,note=? WHERE id=?""",
                (r['brand'], r.get('brand_original', ''), r['generic'],
                 r.get('generic_key', ''), r.get('strength', ''),
                 r.get('dosage_form', ''), r['company'],
                 (r.get('barcode') or '').strip(),
                 int(float(r['pack_units'] or 1)), int(float(r['strip_units'] or 1)),
                 r['unit_name'] or 'unit', float(r['mrp_pack'] or 0),
                 int(r['requires_prescription'] or 0),
                 int(float(r.get('rx_warning') or 0)), r.get('rx_class', ''),
                 r['source'], 'PK', r['pack_label'], r.get('status', ''),
                 r.get('verification_label', ''), r.get('drap_reg_no', ''),
                 r.get('category', ''), r.get('item_category', '') or 'Medicine', r.get('warranty_note', ''), key, r['note'], med_id))

        for r in cleaned:
            key = _key(r)
            existing = db.one("SELECT id FROM medicines WHERE source_key=?", (key,))
            prev = None
            if r.get('prev_source_key'):
                prev = db.one("SELECT id FROM medicines WHERE source_key=?",
                              (r['prev_source_key'],))
            if existing and prev and existing['id'] != prev['id']:
                # Purani pehchan wali row bhi maujood hai: stock/sale nayi
                # pehchan wali row par le jao, duplicate khatam karo.
                if _merge_medicine_into(db, prev['id'], existing['id'],
                                        'prev_source_key duplicate'):
                    merged_count += 1
                prev = None
            target = existing or prev
            if target:
                _update_med(target['id'], r, key)
                updated += 1
                continue
            # Stock/sale wali purani row isi dawaai ki ho to usi ko update karo
            match = None
            cands = keep.get((r['brand'].lower(), r['company'].lower()), [])
            if len(cands) == 1:
                match = cands[0]
            elif len(cands) > 1:
                same_pack = [c for c in cands if (c['pack_label'] or '') == r['pack_label']]
                if len(same_pack) == 1:
                    match = same_pack[0]
            if match:
                _update_med(match['id'], r, key)
                updated += 1
                keep[(r['brand'].lower(), r['company'].lower())].remove(match)
                continue
            cur = db.conn.execute(
                """INSERT OR IGNORE INTO medicines(brand,brand_original,generic,generic_key,
                   strength,dosage_form,company,barcode,pack_units,strip_units,unit_name,
                   mrp_pack,sale_price_pack,low_stock_units,requires_prescription,
                   rx_warning,rx_class,controlled,demo,source,country,pack_label,
                   price_verified,catalogue_status,verification_label,drap_reg_no,
                   category,item_category,warranty_note,source_key,note)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (r['brand'], r.get('brand_original', ''), r['generic'],
                 r.get('generic_key', ''), r.get('strength', ''),
                 r.get('dosage_form', ''), r['company'],
                 (r.get('barcode') or '').strip(),
                 int(float(r['pack_units'] or 1)), int(float(r['strip_units'] or 1)),
                 r['unit_name'] or 'unit', float(r['mrp_pack'] or 0), 0,
                 int(float(r['pack_units'] or 1)),
                 int(r['requires_prescription'] or 0),
                 int(float(r.get('rx_warning') or 0)), r.get('rx_class', ''),
                 0, 0, r['source'], 'PK', r['pack_label'], 0,
                 r.get('status', ''), r.get('verification_label', ''),
                 r.get('drap_reg_no', ''), r.get('category', ''), r.get('item_category', '') or 'Medicine', r.get('warranty_note', ''), key, r['note']))
            inserted += cur.rowcount
        # Duplicate merge: merged row ka stock/sale keeper par (mehfooz)
        for m in merges:
            merged = db.one("SELECT id FROM medicines WHERE source_key=?",
                            (m['merged_source_key'],))
            keeper = db.one("SELECT id FROM medicines WHERE source_key=?",
                            (m['keeper_source_key'],))
            if merged and keeper and _merge_medicine_into(
                    db, merged['id'], keeper['id'], 'data safai merge 2026-12-15'):
                merged_count += 1
            elif merged and not keeper:
                # Keeper nahi mila to merged row delete NAHI karte — data mehfooz
                db.audit(None, 'catalogue_merge_skipped',
                         f"{m.get('merged_brand', '')} keeper nahi mila, row mehfooz")
    if version:
        db.conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('catalogue_version',?)",
                        (version,))
    counts = db._catalogue_counts_query()
    db.conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('catalogue_counts',?)",
                    (json.dumps(counts),))
    db.conn.commit()
    return {'skipped': False, 'version': version, 'pakistan_inserted': inserted,
            'pakistan_updated_stocked': updated, 'old_catalogue_rows_removed': removed_old,
            'catalogue_merged': merged_count, **counts}


GUIDANCE_SYMPTOM_COLS = ['symptom_id','symptom_urdu','symptom_roman','symptom_english',
 'specialty','mandatory_questions_urdu','red_flags_urdu','red_flags_english',
 'referral_urgency','generic','choice_rank','otc_status','min_age_months',
 'max_age_years','age_warning_urdu','form_by_age','weight_based','do_not_give_urdu',
 'side_effects_urdu','label_dosage_note','non_drug_advice_urdu',
 'verification_status','source_name','source_url']
GUIDANCE_LAB_COLS = ['test_id','panel','analyte_urdu','analyte_english','unit_options',
 'specialty','explanation_urdu','range_rule_urdu','yellow_doctor_timing_urdu',
 'critical_low','critical_high','critical_action_urdu','otc_supportive_urdu',
 'repeat_test_note_urdu','age_sex_note_urdu','verification_status',
 'source_name','source_url']

GUIDANCE_FEVER_COLS = ['fever_type_id','name_urdu','name_roman','name_english',
 'specialty','recognition_pattern_urdu','typical_duration',
 'associated_symptoms_urdu','test_guidance_urdu','test_timing',
 'safe_otc_support_urdu','do_not_give_urdu','age_pregnancy_note_urdu',
 'red_flags_urdu','referral_urgency','verification_status','source_name',
 'source_url','source_date']
# Burden note jaan boojh kar DB/screen mein nahi rakha (research hadood).
GUIDANCE_DISEASE_COLS = ['disease_id','name_urdu','name_roman','name_english',
 'category','specialty','common_symptoms_urdu','confirmatory_test',
 'test_timing_note','counter_safe_support_urdu','do_not_give_urdu',
 'red_flags_urdu','referral_urgency','specialist_referral',
 'high_risk_groups_urdu','season_region_urdu','verification_status',
 'source_name','source_url','source_date']

def import_bundled_guidance(db, data_dir=None, force=False):
    """Bundled symptom/lab/fever/disease guidance CSV DB mein import
    (idempotent upsert). Data files/*-guidance-data.csv +
    fever-types-data.csv se aaya hai (research 2026-12-15, har row
    source ke saath). Purani DB par sirf nayi tables banti hain."""
    data_dir = data_dir or bundled_data_dir()
    paths = [os.path.join(data_dir, 'symptom-guidance-data.csv'),
             os.path.join(data_dir, 'lab-guidance-data.csv'),
             os.path.join(data_dir, 'fever-types-data.csv'),
             os.path.join(data_dir, 'disease-guidance-data.csv')]
    digest = hashlib.sha1()
    for path in paths:
        if os.path.isfile(path):
            with open(path, 'rb') as fh: digest.update(fh.read())
    version = digest.hexdigest()[:16]
    done = db.one("SELECT value FROM settings WHERE key='guidance_version'")
    if not force and done and done['value'] == version:
        return {'skipped': True, 'version': version, **db.guidance_counts()}
    for path, table, cols, key in (
            (paths[0], 'guidance_symptoms', GUIDANCE_SYMPTOM_COLS,
             'symptom_id,generic,choice_rank'),
            (paths[1], 'guidance_lab', GUIDANCE_LAB_COLS, 'test_id'),
            (paths[2], 'guidance_fever_types', GUIDANCE_FEVER_COLS, 'fever_type_id'),
            (paths[3], 'guidance_diseases', GUIDANCE_DISEASE_COLS, 'disease_id')):
        if not os.path.isfile(path): continue
        with open(path, newline='', encoding='utf-8') as fh:
            for row in csv.DictReader(fh):
                vals = []
                for c in cols:
                    v = (row.get(c) or '').strip()
                    if c in ('choice_rank',): v = int(num(v, 0))
                    elif c in ('min_age_months', 'max_age_years'):
                        v = num(v, None) if v != '' else None
                    vals.append(v)
                updates = ','.join(f"{c}=excluded.{c}" for c in cols)
                db.conn.execute(f"INSERT INTO {table}({','.join(cols)}) "
                    f"VALUES({','.join('?' * len(cols))}) "
                    f"ON CONFLICT({key}) DO UPDATE SET {updates}", vals)
    db.set_setting('guidance_version', version)
    db.conn.commit()
    return {'skipped': False, 'version': version, **db.guidance_counts()}

def _unit_label(unit_name, qty):
    """Bill par unit ka saaf naam: tablet -> goli/goliyan, baqi unit waisa hi."""
    unit = str(unit_name or 'unit').strip().lower() or 'unit'
    labels = {
        'tablet': ('goli', 'goliyan'), 'tablets': ('goli', 'goliyan'),
        'capsule': ('capsule', 'capsules'), 'capsules': ('capsule', 'capsules'),
        'bottle': ('bottle', 'bottles'), 'vial': ('vial', 'vials'),
        'ampoule': ('ampoule', 'ampoules'), 'injection': ('injection', 'injections'),
        'sachet': ('sachet', 'sachets'), 'tube': ('tube', 'tubes'),
        'strip': ('strip', 'strips'), 'pack': ('pack', 'packs'),
        'unit': ('unit', 'units'),
    }
    one, many = labels.get(unit, (unit, unit))
    return one if num(qty) == 1 else many


def _qty_text(qty):
    qty = num(qty)
    return str(int(qty)) if qty == int(qty) else f'{qty:g}'


def _unit_price_text(price):
    price = num(price)
    if round(price, 2) == round(price, 4):
        return f'{price:.2f}'
    return f'{price:.4f}'.rstrip('0')


def _money_text(amount):
    amount = num(amount)
    if amount == int(amount):
        return str(int(amount))
    return f'{amount:.2f}'


def _bill_widths(width):
    # (sr, item, qty, rate, amount) column widths, darmiyan 1 space
    if width <= 32:   # 58mm
        return (2, 8, 4, 6, 8)
    if width <= 40:   # WhatsApp
        return (2, 17, 4, 6, 7)
    if width <= 48:   # 80mm
        return (3, 19, 5, 8, 9)
    return (3, 40, 6, 10, 12)  # A4 / browser


def bill_heading(width=48):
    """Market bill heading: Sr  Item  Qty  Rate  Amount"""
    w = _bill_widths(width)
    return ('Sr'.ljust(w[0]) + ' ' + 'Item'.ljust(w[1]) + ' '
            + 'Qty'.rjust(w[2]) + ' ' + 'Rate'.rjust(w[3]) + ' '
            + 'Amount'.rjust(w[4]))


def bill_item_detail(it):
    """(goliyan, ek goli price, kul) — pack/strip ho tab bhi goliyan qty."""
    qty = it.get('qty_units', it.get('quantity', 0))
    unit_price = it.get('unit_price')
    if unit_price is None:
        unit_price = (num(it.get('line_total')) / num(qty)) if num(qty) else 0
    price = (_money_text(unit_price)
             if round(num(unit_price), 2) == round(num(unit_price), 4)
             else _unit_price_text(unit_price))
    return (_qty_text(qty), price, _money_text(it.get('line_total')))


def bill_item_lines(it, width=48, sr=1):
    """Saaf column line: 1  Panadol    10    3    30
    Lamba naam agli line par wrap, number apne column mein rehte hain.
    Batch number bill par NAHI aata (owner hidayat)."""
    w = _bill_widths(width)
    qty, price, total = bill_item_detail(it)
    nums = (qty.rjust(w[2]) + ' ' + price.rjust(w[3]) + ' '
            + total.rjust(w[4]))
    name = str(it.get('brand', ''))
    sr_text = str(sr).ljust(w[0])
    if len(name) <= w[1]:
        return [sr_text + ' ' + name.ljust(w[1]) + ' ' + nums]
    lines = _wrap_bill_line(f"{sr} {name}", width)
    lines.append(' ' * (w[0] + 1 + w[1] + 1) + nums)
    return lines


def _wrap_bill_line(text, width, indent=''):
    """Lambi line saaf wrap karo; rakam wala hissa kabhi kaato nahi."""
    import textwrap
    return textwrap.wrap(str(text), width=width, initial_indent=indent,
                         subsequent_indent=indent, break_long_words=False,
                         break_on_hyphens=False) or [indent.rstrip()]


def _shop_of(sale, shop_name=None):
    shop = dict(sale.get('shop') or {})
    if shop_name:
        shop['name'] = shop_name
    shop.setdefault('name', 'DEMO Medical Store')
    return shop


def _balance_change(sale):
    """Balance kabhi negative nahi; zyada paid = Change alag."""
    total, paid = num(sale.get('total')), num(sale.get('paid'))
    balance = sale.get('balance', sale.get('due'))
    balance = max(num(balance), 0) if balance is not None else max(total - paid, 0)
    change = sale.get('change')
    change = max(num(change), 0) if change is not None else max(paid - total, 0)
    return round(balance, 2), round(change, 2)


_BILL_LABELS = {
    'en': {'invoice': 'Invoice No', 'customer': 'Customer', 'cashier': 'Cashier',
           'sub': 'Sub Total', 'discount': 'Discount', 'tax': 'Tax/GST',
           'net': 'NET TOTAL Rs', 'net_wa': 'Net Total', 'paid': 'Paid', 'balance': 'Balance',
           'change': 'Change', 'thanks': 'Shukriya / Thank you',
           'policy': 'Dawaai wapsi bill ke saath hi hogi',
           'doctor': 'Dawaai doctor ke mashware se lein',
           'phone': 'Phone', 'whatsapp': 'WhatsApp', 'licence': 'Licence No',
           'pharmacist': 'Pharmacist', 'generic': 'Generic'},
    # Thermal printer Urdu script nahi chhap sakta (? ban jata hai),
    # is liye thermal par Roman Urdu, WhatsApp/browser/A4 par Urdu script
    'ur_roman': {'invoice': 'Bill No', 'customer': 'Customer', 'cashier': 'Cashier',
           'sub': 'Sub Total', 'discount': 'Riayat', 'tax': 'Tax/GST',
           'net': 'KUL RAQAM Rs', 'net_wa': 'Kul Raqam', 'paid': 'Ada Shuda', 'balance': 'Baqi Udhaar',
           'change': 'Baqaya Wapas', 'thanks': 'Shukriya!',
           'policy': 'Dawaai wapsi bill ke saath hi hogi',
           'doctor': 'Dawaai doctor ke mashware se lein',
           'phone': 'Phone', 'whatsapp': 'WhatsApp', 'licence': 'Licence No',
           'pharmacist': 'Pharmacist', 'generic': 'Generic'},
    'ur': {'invoice': 'بل نمبر', 'customer': 'کسٹمر', 'cashier': 'کیشیئر',
           'sub': 'ذیلی کل', 'discount': 'رعایت', 'tax': 'ٹیکس/GST',
           'net': 'کل رقم Rs', 'net_wa': 'کل رقم', 'paid': 'ادا شدہ', 'balance': 'بقیہ ادھار',
           'change': 'بقایا واپس', 'thanks': 'شکریہ!',
           'policy': 'دوائی واپسی بل کے ساتھ ہی ہوگی',
           'doctor': 'دوائی ڈاکٹر کے مشورے سے لیں',
           'phone': 'فون', 'whatsapp': 'واٹس ایپ', 'licence': 'لائسنس نمبر',
           'pharmacist': 'فارماسسٹ', 'generic': 'جینرک'},
}

# Software ka naam (owner final 2026-12-15): GoliPOS — bill header,
# WhatsApp bill aur report print par nazar aata hai.
SOFTWARE_NAME = 'GoliPOS'

# Software credit line — har bill ke bilkul aakhir mein lazmi aati hai.
# Settings se band/hatayi nahi ja sakti (owner hidayat 2026-12-15).
BILL_CREDIT_LINE = 'GoliPOS'

def _credit_lines(width):
    # Hamesha EK line — 58mm (32 chars) par bhi nahi tootti; thermal print
    # par escpos_bytes is line ke liye chhota Font B laga deta hai.
    return [BILL_CREDIT_LINE.center(max(width, len(BILL_CREDIT_LINE)))]

def _bill_labels(shop, thermal=False):
    lang = (shop or {}).get('bill_language') or 'en'
    if lang == 'ur':
        return _BILL_LABELS['ur_roman' if thermal else 'ur']
    return _BILL_LABELS['en']

def _licence_text(shop, labels):
    if not shop.get('licence'):
        return ''
    cat = {'8A': ' (Form 8(A))', '8B': ' (Form 8(B))'}.get(
        shop.get('licence_category') or '', '')
    return f"{labels['licence']}: {shop['licence']}{cat}"

def _shop_header_lines(shop, width, labels, urdu_name=False):
    out = []
    if urdu_name and shop.get('name_ur'):
        out += [ln.center(width) for ln in _wrap_bill_line(shop['name_ur'], width)]
    out += [ln.center(width) for ln in _wrap_bill_line(shop['name'], width)]
    rows = [(shop.get('address'), ''),
            (shop.get('phone'), labels['phone'] + ': '),
            (shop.get('whatsapp'), labels['whatsapp'] + ': '),
            (_licence_text(shop, labels), ''),
            (shop.get('pharmacist_name'), labels['pharmacist'] + ': ')]
    for value, label in rows:
        if value:
            out += [ln.center(width) for ln in
                    _wrap_bill_line(label + str(value), width)]
    out.append(SOFTWARE_NAME.center(width))
    return out

def _generic_line(it, labels):
    generic = str(it.get('generic') or '').strip()
    if not generic:
        return ''
    strength = str(it.get('strength') or '').strip()
    return f"    {labels['generic']}: {generic}" + (f" {strength}" if strength else '')

def receipt_text(sale, shop_name=None, width=48, urdu_name=False):
    """Market bill format (58mm=32, 80mm=48, A4/browser=80 chars/line):
    dukaan header (naam/address/phone/WhatsApp/licence+category/pharmacist
    agar set), Invoice No/Date/Customer/Cashier, Sr Item Qty Rate Amount,
    Sub Total/Discount/Net Total/Paid/Balance/Change, footer shukriya +
    wapsi policy. Qty goliyan, Rate ek goli. Batch number NAHI.
    Settings asar: bill_language (thermal par Roman Urdu, A4 par Urdu
    script), bill_show_generic, bill_show_footer. Urdu dukaan naam sirf
    urdu_name=True (browser/A4) par — thermal par English naam."""
    shop = _shop_of(sale, shop_name)
    labels = _bill_labels(shop, thermal=width <= 48)
    balance, change = _balance_change(sale)

    def line(a='', b=''):
        b = str(b)
        if len(str(a)) + len(b) + 1 > width:
            return _wrap_bill_line(a, width) + [b.rjust(width)]
        a = str(a)
        return [a + ' ' * max(1, width - len(a) - len(b)) + b]

    out = ['=' * width]
    out += _shop_header_lines(shop, width, labels, urdu_name=urdu_name)
    out += ['=' * width]
    out += line(f"{labels['invoice']}: {sale['sale_id']}", sale['created_at'][:16])
    out += line(labels['customer'], sale.get('customer_name') or 'Walk-in Customer')
    out += line(labels['cashier'], sale.get('staff_name', ''))
    out += ['-' * width, bill_heading(width)]
    for i, it in enumerate(sale['items'], 1):
        out += bill_item_lines(it, width, sr=i)
        if shop.get('show_generic'):
            g = _generic_line(it, labels)
            if g:
                out += _wrap_bill_line(g, width, indent='    ')
    out += ['-' * width]
    out += line(labels['sub'], f"{sale['subtotal']:.2f}")
    if sale.get('discount_amount'):
        out += line(f"{labels['discount']} {sale['discount_pct']:g}%",
                    f"-{sale['discount_amount']:.2f}")
    if sale.get('tax_amount'):
        out += line(f"{labels['tax']} {sale.get('tax_pct', 0):g}%",
                    f"{sale['tax_amount']:.2f}")
    out += line(labels['net'], f"{sale['total']:.2f}")
    out += line(labels['paid'], f"{sale['paid']:.2f}")
    out += line(labels['balance'], f"{balance:.2f}")
    out += line(labels['change'], f"{change:.2f}")
    if shop.get('show_footer', True):
        out += ['=' * width, labels['thanks'].center(width)]
        policy = shop.get('return_policy') or labels['policy']
        out += [ln.center(width) for ln in _wrap_bill_line(policy, width)]
        out += [ln.center(width) for ln in
                _wrap_bill_line(labels['doctor'], width)]
    fbr = sale.get('fbr')
    if fbr:
        out.append('-' * width)
        if fbr.get('fbr_invoice_no'):
            out += line('FBR Invoice', fbr['fbr_invoice_no'])
            out += _wrap_bill_line(f"QR: {fbr.get('qr_payload', '')}", width)
        else:
            out += [ln.center(width) for ln in _wrap_bill_line(
                '*** FBR PENDING - invoice queue mein hai ***', width)]
    out += ['-' * width] + _credit_lines(width)
    return '\n'.join(out)


def return_receipt_text(ret, width=48, urdu_name=False):
    """Wapsi ki raseed: asal bill number, items, refund hisaab."""
    shop = _shop_of(ret)
    labels = _bill_labels(shop, thermal=width <= 48)

    def line(a='', b=''):
        b = str(b)
        a = str(a)
        if len(a) + len(b) + 1 > width:
            return _wrap_bill_line(a, width) + [b.rjust(width)]
        return [a + ' ' * max(1, width - len(a) - len(b)) + b]

    out = ['=' * width]
    out += _shop_header_lines(shop, width, labels, urdu_name=urdu_name)
    out += ['SALE RETURN / WAPSI'.center(width), '=' * width]
    out += line(f"Return No: {ret['return_id']}", ret['created_at'][:16])
    out += line('Asal Bill No', ret['sale_id'])
    out += line(labels['cashier'], ret.get('staff_name', ''))
    out += ['-' * width, bill_heading(width)]
    for i, it in enumerate(ret['items'], 1):
        out += bill_item_lines(it, width, sr=i)
        if shop.get('show_generic'):
            g = _generic_line(it, labels)
            if g:
                out += _wrap_bill_line(g, width, indent='    ')
    out += ['-' * width]
    out += line('Refund Total Rs', f"{ret['refund_total']:.2f}")
    if ret.get('khata_credit'):
        out += line('Khata kam hua', f"{ret['khata_credit']:.2f}")
    out += line('Cash Refund', f"{ret['cash_refund']:.2f}")
    if shop.get('show_footer', True):
        out += ['=' * width, labels['thanks'].center(width)]
    out += ['-' * width] + _credit_lines(width)
    return '\n'.join(out)


def whatsapp_text(sale, shop_name=None):
    """WhatsApp bill: Urdu dukaan naam + Urdu labels (bill_language=ur),
    generic/footer Settings ke mutabiq. Logo text mein nahi ja sakta."""
    shop = _shop_of(sale, shop_name)
    labels = _bill_labels(shop, thermal=False)
    balance, change = _balance_change(sale)
    lines = []
    if shop.get('name_ur'):
        lines.append(shop['name_ur'])
    lines += [f"{shop['name']} — Bill #{sale['sale_id']}", SOFTWARE_NAME,
              sale['created_at'][:16]]
    if shop.get('address'):
        lines.append(str(shop['address']))
    if shop.get('phone'):
        lines.append(f"{labels['phone']}: {shop['phone']}")
    if shop.get('whatsapp'):
        lines.append(f"{labels['whatsapp']}: {shop['whatsapp']}")
    licence = _licence_text(shop, labels)
    if licence:
        lines.append(licence)
    if shop.get('pharmacist_name'):
        lines.append(f"{labels['pharmacist']}: {shop['pharmacist_name']}")
    lines.append(labels['customer'] + ': '
                 + (sale.get('customer_name') or 'Walk-in Customer'))
    lines.append(bill_heading(40))
    for i, it in enumerate(sale['items'], 1):
        lines += bill_item_lines(it, 40, sr=i)
        if shop.get('show_generic'):
            g = _generic_line(it, labels)
            if g:
                lines.append(g.strip())
    lines.append(f"{labels['sub']}: Rs {sale['subtotal']:.2f}")
    if sale.get('discount_amount'):
        lines.append(f"{labels['discount']} {sale['discount_pct']:g}%: -Rs {sale['discount_amount']:.2f}")
    if sale.get('tax_amount'):
        lines.append(f"{labels['tax']} {sale.get('tax_pct', 0):g}%: Rs {sale['tax_amount']:.2f}")
    lines += [f"{labels['net_wa']}: Rs {sale['total']:.2f}",
              f"{labels['paid']}: Rs {sale['paid']:.2f}",
              f"{labels['balance']}: Rs {balance:.2f}",
              f"{labels['change']}: Rs {change:.2f}"]
    fbr = sale.get('fbr')
    if fbr and fbr.get('fbr_invoice_no'):
        lines.append(f"FBR Invoice: {fbr['fbr_invoice_no']}")
    elif fbr:
        lines.append('FBR invoice pending hai, number jald mil jayega.')
    if shop.get('show_footer', True):
        if shop.get('return_policy'):
            lines.append(str(shop['return_policy']))
        lines.append(labels['thanks'].split(' / ')[0] + '!')
    lines.append(BILL_CREDIT_LINE)
    return '\n'.join(lines)


def whatsapp_link(phone, text):
    """wa.me link tayyar — auto-send NAHI, staff khud click karke bheje.
    Pakistan number 03XX ko 92XX mein badla jata hai."""
    digits = re.sub(r'\D', '', normalize_digits(phone or ''))
    if digits.startswith('0'):
        digits = '92' + digits[1:]
    if not digits:
        return ''
    return f"https://wa.me/{digits}?text={quote(str(text))}"

# ---- ESC/POS thermal print (58/80mm, cash drawer) ----
# Asal printer par NOT TESTED (hardware nahi hai). Code path tayyar hai:
# network printer (host:9100) ya USB device file par raw ESC/POS bytes.
# Printer na mile to app browser print par fallback karti hai.
def escpos_bytes(text, width_mm=80, drawer_kick=True, cut=True):
    """Receipt text -> ESC/POS bytes. 58mm=32 chars, 80mm=48 chars (Font A)."""
    width = 32 if int(width_mm) <= 58 else 48
    out = bytearray(b'\x1b@')                    # initialize
    for raw in str(text).split('\n'):
        if raw.strip() == BILL_CREDIT_LINE:
            # Credit line hamesha EK line: chhota Font B + spacing 0,
            # phir Font A wapas. 58mm par bhi do line mein nahi tootti.
            out += b'\x1bM\x01\x1b \x00'         # Font B, char spacing 0
            out += BILL_CREDIT_LINE.encode('cp437', 'replace') + b'\n'
            out += b'\x1bM\x00'                  # Font A wapas
            continue
        while len(raw) > width:
            out += raw[:width].encode('cp437', 'replace') + b'\n'
            raw = raw[width:]
        out += raw.encode('cp437', 'replace') + b'\n'
    out += b'\n\n\n'
    if drawer_kick:
        out += b'\x1bp\x00\x19\xfa'              # cash drawer kick (pin 2)
    if cut:
        out += b'\x1dV\x42\x00'                  # partial cut
    return bytes(out)

def print_receipt_escpos(text, width_mm=80, host='', port=9100, device='',
                         drawer_kick=True, copies=1):
    """Direct thermal print ki koshish. Kamyab ho to {'ok':True,'method':...},
    na ho to {'ok':False,'error':...} — caller browser print fallback kare."""
    data = escpos_bytes(text, width_mm=width_mm,
                        drawer_kick=drawer_kick) * max(1, min(3, int(copies or 1)))
    try:
        if device:
            with open(device, 'wb') as fh:
                fh.write(data)
            return {'ok': True, 'method': f'device:{device}', 'bytes': len(data)}
        if host:
            with socket.create_connection((host, int(port)), timeout=3) as sock:
                sock.sendall(data)
            return {'ok': True, 'method': f'network:{host}:{port}', 'bytes': len(data)}
        return {'ok': False, 'error': 'printer_not_configured'}
    except Exception as e:
        return {'ok': False, 'error': str(e)}

# ---- QR code (pure Python, byte mode, ECC level M, version 1-6) ----
# Koi external library nahi. FBR QR payload (invoice number) ke liye hai.
# Asal FBR QR format/verification live test mein confirm hoga (NOT TESTED).
_QR_M = {  # version: (total_codewords, ecc_per_block, blocks, alignment_centers, remainder_bits)
    1: (26, 10, 1, [], 0), 2: (44, 16, 1, [6, 18], 7), 3: (70, 26, 1, [6, 22], 7),
    4: (100, 18, 2, [6, 26], 7), 5: (134, 24, 2, [6, 30], 7), 6: (172, 16, 4, [6, 34], 7),
}
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x; _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100: _x ^= 0x11d
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]

def _gf_mul(a, b):
    return 0 if a == 0 or b == 0 else _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]

def _rs_ecc(data, ecc_len):
    """Reed-Solomon ECC (GF(256), primitive 0x11d, generator roots alpha^0..)."""
    gen = [1]
    for i in range(ecc_len):
        nxt = [0] * (len(gen) + 1)
        for j, coef in enumerate(gen):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, _GF_EXP[i])
        gen = nxt
    # gen coefficients highest-degree pehle hain; division ke liye
    res = [0] * ecc_len
    for byte in data:
        factor = byte ^ res.pop(0)
        res.append(0)
        for i in range(ecc_len):
            res[i] ^= _gf_mul(gen[i + 1], factor)
    return res

def qr_matrix(text):
    """Text -> QR modules ki list of lists (True=kaala). Version 1-6, ECC M."""
    data = str(text).encode('utf-8')
    version = None
    for v in sorted(_QR_M):
        total, ecc_len, blocks, _align, _rem = _QR_M[v]
        data_cw = total - ecc_len * blocks
        if 2 + len(data) <= data_cw:
            version = v; break
    if version is None:
        raise PosError('qr_text_too_long')
    total, ecc_len, blocks, align, remainder = _QR_M[version]
    data_cw = total - ecc_len * blocks
    bits = []
    def push(val, length):
        for i in range(length - 1, -1, -1):
            bits.append((val >> i) & 1)
    push(0b0100, 4); push(len(data), 8)
    for b in data:
        push(b, 8)
    capacity = data_cw * 8
    push(0, min(4, capacity - len(bits)))
    while len(bits) % 8:
        bits.append(0)
    codewords = []
    for i in range(0, len(bits), 8):
        byte = 0
        for bit in bits[i:i + 8]:
            byte = (byte << 1) | bit
        codewords.append(byte)
    pad = [0xEC, 0x11]
    i = 0
    while len(codewords) < data_cw:
        codewords.append(pad[i % 2]); i += 1
    # blocks mein baanto (barabar size, is version range mein sab barabar)
    per_block = data_cw // blocks
    block_data = [codewords[i * per_block:(i + 1) * per_block] for i in range(blocks)]
    block_ecc = [_rs_ecc(b, ecc_len) for b in block_data]
    final = []
    for i in range(per_block):
        for b in block_data:
            final.append(b[i])
    for i in range(ecc_len):
        for e in block_ecc:
            final.append(e[i])
    final_bits = []
    for byte in final:
        push_bits = [(byte >> i) & 1 for i in range(7, -1, -1)]
        final_bits.extend(push_bits)
    final_bits.extend([0] * remainder)

    size = 17 + 4 * version
    mod = [[None] * size for _ in range(size)]
    def set_mod(x, y, val):
        if 0 <= x < size and 0 <= y < size:
            mod[y][x] = val
    def finder(cx, cy):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                x, y = cx + dx, cy + dy
                if 0 <= x < size and 0 <= y < size:
                    dist = max(abs(dx), abs(dy))
                    mod[y][x] = dist != 2 and dist != 4
    finder(3, 3); finder(size - 4, 3); finder(3, size - 4)
    for i in range(size):
        if mod[6][i] is None: mod[6][i] = i % 2 == 0
        if mod[i][6] is None: mod[i][6] = i % 2 == 0
    for cy in align:
        for cx in align:
            if mod[cy][cx] is not None:
                continue
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    mod[cy + dy][cx + dx] = max(abs(dx), abs(dy)) != 1
    # format info ke liye jagah reserve
    for i in range(9):
        if mod[8][i] is None: mod[8][i] = False
        if mod[i][8] is None: mod[i][8] = False
    for i in range(8):
        if mod[8][size - 1 - i] is None: mod[8][size - 1 - i] = False
        if mod[size - 1 - i][8] is None: mod[size - 1 - i][8] = False
    mod[size - 8][8] = True  # dark module
    # data zigzag, mask 0: (x+y) even ho to ulta
    idx = 0
    upward = True
    x = size - 1
    while x > 0:
        if x == 6:
            x -= 1
        ys = range(size - 1, -1, -1) if upward else range(size)
        for y in ys:
            for xx in (x, x - 1):
                if mod[y][xx] is None:
                    bit = final_bits[idx] if idx < len(final_bits) else 0
                    idx += 1
                    if (xx + y) % 2 == 0:
                        bit ^= 1
                    mod[y][xx] = bool(bit)
        upward = not upward
        x -= 2
    # format information: ECC M = 00, mask 000 -> data bits 00000
    fmt_data = 0b00000
    rem = fmt_data
    for _ in range(10):
        rem = (rem << 1) ^ (0x537 if (rem >> 9) & 1 else 0)
    fmt = ((fmt_data << 10) | (rem & 0x3FF)) ^ 0x5412
    fmt_bits = [(fmt >> i) & 1 for i in range(14, -1, -1)]
    pos1 = [(8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
            (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8)]
    for (fx, fy), bit in zip(pos1, fmt_bits):
        mod[fy][fx] = bool(bit)
    for i in range(8):
        mod[8][size - 1 - i] = bool(fmt_bits[i])
    for i in range(7):
        mod[size - 7 + i][8] = bool(fmt_bits[8 + i])
    mod[size - 8][8] = True
    return [[bool(c) for c in row] for row in mod]

def qr_svg(text, scale=6, border=4):
    """QR payload ka SVG (receipt screen/print ke liye)."""
    matrix = qr_matrix(text)
    size = len(matrix)
    dim = (size + border * 2) * scale
    rects = []
    for y, row in enumerate(matrix):
        for x, cell in enumerate(row):
            if cell:
                rects.append(f'<rect x="{(x + border) * scale}" y="{(y + border) * scale}" '
                             f'width="{scale}" height="{scale}"/>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{dim}" height="{dim}" '
            f'viewBox="0 0 {dim} {dim}"><rect width="{dim}" height="{dim}" fill="#fff"/>'
            f'<g fill="#000">{"".join(rects)}</g></svg>')

# ---- Code128 barcode (sticker labels, upgrade 2026-12-15) ----
# Standard Code 128 width table (values 0..106, stop=106). Har pattern
# 6 widths, kul 11 modules; stop 7 widths, 13 modules.
CODE128_PATTERNS = (
    '212222 222122 222221 121223 121322 131222 122213 122312 132212 221213 '
    '221312 231212 112232 122132 122231 113222 123122 123221 223211 221132 '
    '221231 213212 223112 312131 311222 321122 321221 312212 322112 322211 '
    '212123 212321 232121 111323 131123 131321 112313 132113 132311 211313 '
    '231113 231311 112133 112331 132131 113123 113321 133121 313121 211331 '
    '231131 213113 213311 213131 311123 311321 331121 312113 312311 332111 '
    '314111 221411 431111 111224 111422 121124 121421 141122 141221 112214 '
    '112412 122114 122411 142112 142211 241211 221114 413111 241112 134111 '
    '111242 121142 121241 114212 124112 124211 411212 421112 421211 212141 '
    '214121 412121 111143 111341 131141 114113 114311 411113 411311 113141 '
    '114131 311141 411131 211412 211214 211232 2331112').split()

def code128_values(text):
    """Code128 subset B values: Start B(104) + data + checksum + Stop(106).
    Sirf printable ASCII (32..126); is se bahar character ho to PosError —
    ghalat barcode chhapne se behtar hai ruk jana."""
    text = str(text or '')
    if not text:
        raise PosError('barcode_empty')
    values = []
    for ch in text:
        o = ord(ch)
        if o < 32 or o > 126:
            raise PosError('barcode_charset')
        values.append(o - 32)
    check = (104 + sum((i + 1) * v for i, v in enumerate(values))) % 103
    return [104] + values + [check, 106]

def code128_svg(text, height=44, module=2):
    """Barcode sticker ke liye inline SVG (koi library nahi, offline)."""
    values = code128_values(text)
    bars, x = [], 10 * module  # quiet zone
    for v in values:
        for i, w in enumerate(CODE128_PATTERNS[v]):
            w = int(w) * module
            if i % 2 == 0:  # bar, space, bar, ...
                bars.append(f'<rect x="{x}" y="0" width="{w}" height="{height}"/>')
            x += w
    width = x + 10 * module
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" '
            f'height="{height}" viewBox="0 0 {width} {height}" '
            f'role="img" aria-label="barcode '
            + str(text).replace('&','&amp;').replace('"','&quot;') + '">'
            + ''.join(bars) + '</svg>')

# ---- Upgrade 2026-12-15 hissa 2 (features2.py): loyalty, supplier schedule,
# attendance, cash milan, expiry discount tajweez, charts, bill QR ----
try:
    from features2 import attach_features2 as _attach_features2
    _attach_features2(PharmacyDB, PosError, num, qr_svg)
except Exception as _e:  # naya module na mile to bhi POS chale
    print('features2 load nahi hua:', _e)
