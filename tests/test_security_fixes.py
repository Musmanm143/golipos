"""Analysis fix tests (2026-12-15): duplicate cart stock, lock/race, RBAC,
PIN lockout, audit log, backup restore, body limit, logout/session expiry."""
import hashlib, http.client, json, os, sys, tempfile, threading, unittest
from datetime import date, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from core import PharmacyDB, PosError, seed_demo

def exp(days): return (date.today() + timedelta(days=days)).isoformat()

class CoreFixTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = PharmacyDB(os.path.join(self.tmp.name, 't.db'))
        seed_demo(self.db)
        self.owner = self.db.login(1, '1234')
        self.counter = self.db.login(2, '2222')
    def tearDown(self): self.tmp.cleanup()
    def stock(self, mid=1):
        return self.db.one("SELECT COALESCE(SUM(qty_units),0) s FROM batches WHERE medicine_id=?", (mid,))['s']

    def test_duplicate_cart_lines_cannot_go_negative(self):
        # F-01 regression: stock 500, cart 400+400 pehle sale ho jati thi
        self.assertEqual(self.stock(1), 500)
        with self.assertRaises(PosError) as cm:
            self.db.create_sale(self.counter, [
                {'medicine_id': 1, 'qty': 400, 'mode': 'unit'},
                {'medicine_id': 1, 'qty': 400, 'mode': 'unit'}], paid=9999)
        self.assertEqual(str(cm.exception), 'insufficient_stock')
        self.assertEqual(self.stock(1), 500)
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM sales")['n'], 0)

    def test_duplicate_cart_lines_merge_when_stock_enough(self):
        sale = self.db.create_sale(self.counter, [
            {'medicine_id': 1, 'qty': 200, 'mode': 'unit'},
            {'medicine_id': 1, 'qty': 2, 'mode': 'pack'}], paid=9999)
        self.assertEqual(len(sale['items']), 1)
        self.assertEqual(sale['items'][0]['qty_units'], 400)
        self.assertEqual(self.stock(1), 100)

    def test_concurrent_sales_no_oversell_unique_invoice(self):
        results, errors = [], []
        def buy():
            try:
                s = self.db.create_sale(self.counter,
                    [{'medicine_id': 1, 'qty': 100, 'mode': 'unit'}], paid=9999)
                results.append(s['sale_id'])
            except PosError as e:
                errors.append(str(e))
        threads = [threading.Thread(target=buy) for _ in range(10)]
        [t.start() for t in threads]; [t.join() for t in threads]
        self.assertEqual(len(results), 5)          # 500/100
        self.assertEqual(len(set(results)), 5)     # invoice number race nahi
        self.assertEqual(len(errors), 5)
        self.assertEqual(self.stock(1), 0)         # negative kabhi nahi

    def test_adjust_stock_negative_blocked(self):
        b = self.db.batches(1)[0]
        with self.assertRaises(PosError):
            self.db.adjust_stock(b['id'], -99999, 'test', self.owner['id'])

    def test_pin_pbkdf2_and_lockout(self):
        row = self.db.one("SELECT pin_hash FROM staff WHERE id=1")
        self.assertTrue(row['pin_hash'].startswith('pbkdf2$'))
        sid = self.db.add_staff('Test Staff', '7777', 'counter')
        for _ in range(4):
            self.assertIsNone(self.db.login(sid, '0000'))
        with self.assertRaises(PosError) as cm:
            self.db.login(sid, '0000')  # 5th fail = lock
        self.assertEqual(str(cm.exception), 'pin_locked')
        with self.assertRaises(PosError):
            self.db.login(sid, '7777')  # sahi PIN bhi lock mein band

    def test_legacy_pin_hash_upgrades_on_login(self):
        salt = 'aabbccddeeff0011'
        legacy = hashlib.sha256((salt + '5555').encode()).hexdigest()
        self.db.conn.execute(
            "INSERT INTO staff(name,pin_salt,pin_hash,role) VALUES('Legacy',?,?,'counter')",
            (salt, legacy)); self.db.conn.commit()
        sid = self.db.one("SELECT id FROM staff WHERE name='Legacy'")['id']
        self.assertIsNotNone(self.db.login(sid, '5555'))
        self.assertTrue(self.db.one("SELECT pin_hash FROM staff WHERE id=?", (sid,))
                        ['pin_hash'].startswith('pbkdf2$'))

    def test_change_pin_and_demo_must_change(self):
        self.assertEqual(self.owner['must_change_pin'], 1)
        self.db.change_pin(1, '1234', '9876')
        self.assertIsNone(self.db.login(1, '1234'))
        st = self.db.login(1, '9876')
        self.assertEqual(st['must_change_pin'], 0)

    def test_audit_log_records_changes(self):
        self.db.create_sale(self.counter, [{'medicine_id': 1, 'qty': 1, 'mode': 'strip'}], paid=30)
        b = self.db.batches(1)[0]
        self.db.adjust_stock(b['id'], -1, 'toot gaya', self.owner['id'])
        self.db.verify_price(1, 310, staff_id=self.owner['id'])
        cust = self.db.parties('customer')[0]
        self.db.khata_entry('customer', cust['id'], 'credit', 50, 'wasooli',
                            staff_id=self.owner['id'])
        actions = [r['action'] for r in self.db.audit_log_list()]
        for a in ('sale_created', 'stock_adjusted', 'price_verified', 'khata_entry'):
            self.assertIn(a, actions)
        sale_row = [r for r in self.db.audit_log_list() if r['action'] == 'sale_created'][0]
        self.assertEqual(sale_row['staff_name'], 'DEMO Counter Staff')

    def test_backup_verify_and_restore(self):
        dest = self.db.backup(os.path.join(self.tmp.name, 'bk'), staff_id=1)
        check = self.db.verify_backup(dest)
        self.assertTrue(check['ok']); self.assertEqual(check['integrity'], 'ok')
        self.db.create_sale(self.counter, [{'medicine_id': 1, 'qty': 100, 'mode': 'unit'}], paid=999)
        self.assertEqual(self.stock(1), 400)
        out = self.db.restore_backup(dest, staff_id=1)
        self.assertTrue(out['ok'])
        self.assertEqual(self.stock(1), 500)  # restore ke baad purana stock
        self.assertTrue(os.path.isfile(os.path.join(self.tmp.name, out['safety_copy'])))
        actions = [r['action'] for r in self.db.audit_log_list()]
        self.assertIn('backup_restored', actions)

    def test_restore_invalid_file_changes_nothing(self):
        bad = os.path.join(self.tmp.name, 'bad.db')
        with open(bad, 'wb') as f: f.write(b'ye database nahi hai')
        self.assertFalse(self.db.verify_backup(bad)['ok'])
        with self.assertRaises(PosError):
            self.db.restore_backup(bad, staff_id=1)
        self.assertEqual(self.stock(1), 500)

# ---- HTTP layer: RBAC / body limit / logout ----
_http_tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ['PHARMACY_DB'] = os.path.join(_http_tmp.name, 'http.db')
os.environ['PHARMACY_BACKUP_DIR'] = os.path.join(_http_tmp.name, 'backups')

class HttpRbacTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import app as appmod
        from http.server import ThreadingHTTPServer
        cls.app = appmod
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), appmod.H)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def req(self, method, path, body=None, cookie='', raw=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=30)
        headers = {'Content-Type': 'application/json'}
        if cookie: headers['Cookie'] = cookie
        payload = raw if raw is not None else (json.dumps(body) if body is not None else None)
        conn.request(method, path, payload, headers)
        r = conn.getresponse()
        data = r.read()
        conn.close()
        try: parsed = json.loads(data or b'{}')
        except Exception: parsed = {}
        return r.status, parsed, r.getheader('Set-Cookie') or ''

    def login(self, staff_id, pin):
        code, body, cookie = self.req('POST', '/api/login', {'staff_id': staff_id, 'pin': pin})
        self.assertEqual(code, 200, body)
        return cookie.split(';')[0]

    def test_counter_rbac_blocked(self):
        c = self.login(2, '2222')
        for method, path, body in [
                ('POST', '/api/verify-price', {'medicine_id': 1, 'sale_price_pack': 1}),
                ('POST', '/api/adjust', {'batch_id': 1, 'delta_units': -1, 'reason': 'x'}),
                ('POST', '/api/khata', {'party_type': 'customer', 'party_id': 1, 'kind': 'credit', 'amount': 1}),
                ('POST', '/api/import-preview', {'content_text': 'a,b'}),
                ('POST', '/api/backup', {}),
                ('POST', '/api/medicine', {'brand': 'X'}),
                ('POST', '/api/receive', {'medicine_id': 1}),
                ('POST', '/api/party', {'party_type': 'customer', 'name': 'X'}),
                ('GET', '/api/report', None), ('GET', '/api/controlled', None),
                ('GET', '/api/prescriptions', None), ('GET', '/api/backups', None),
                ('GET', '/api/audit-log', None), ('GET', '/api/fbr', None)]:
            code, body, _ = self.req(method, path, body, c)
            self.assertEqual(code, 403, f"{method} {path} -> {code} {body}")
            self.assertEqual(body.get('error'), 'forbidden')
        # counter ka asal kaam chalta hai: search + sale
        code, body, _ = self.req('GET', '/api/search?q=Dawa', cookie=c)
        self.assertEqual(code, 200)
        code, body, _ = self.req('POST', '/api/sale',
            {'items': [{'medicine_id': 1, 'qty': 1, 'mode': 'strip'}], 'paid': 30}, c)
        self.assertEqual(code, 200, body)
        # khata balance counter ko nahi dikhta
        code, body, _ = self.req('GET', '/api/parties', cookie=c)
        self.assertIsNone(body['customers'][0]['balance'])

    def test_owner_and_pharmacist_rbac(self):
        o = self.login(1, '1234')
        code, body, _ = self.req('POST', '/api/staff',
            {'name': 'Test Pharmacist', 'pin': '3333', 'role': 'pharmacist',
             'discount_limit_pct': 10}, o)
        self.assertEqual(code, 200, body)
        pharm_id = body['id']
        code, body, _ = self.req('POST', '/api/backup', {}, o)
        self.assertEqual(code, 200, body)
        self.assertTrue(body['verify']['ok'])
        code, body, _ = self.req('GET', '/api/audit-log', cookie=o)
        self.assertEqual(code, 200)
        self.assertTrue(any(r['action'] == 'backup_created' for r in body))
        ph = self.login(pharm_id, '3333')
        code, body, _ = self.req('POST', '/api/verify-price',
            {'medicine_id': 1, 'sale_price_pack': 300}, ph)
        self.assertEqual(code, 200, body)          # pharmacist qeemat kar sakta hai
        code, body, _ = self.req('POST', '/api/backup', {}, ph)
        self.assertEqual(code, 403)                # backup sirf owner
        code, body, _ = self.req('GET', '/api/report', cookie=ph)
        self.assertEqual(code, 200)

    def test_body_limit_and_bad_json_and_no_leak(self):
        c = self.login(2, '2222')
        # Sirf header bhejo jis mein hadd se bara Content-Length ho —
        # server body parhe baghair 413 de deta hai
        import socket
        with socket.create_connection(('127.0.0.1', self.port), timeout=10) as sk:
            sk.sendall((f"POST /api/sale HTTP/1.1\r\nHost: x\r\nCookie: {c}\r\n"
                        f"Content-Type: application/json\r\n"
                        f"Content-Length: {15 * 1024 * 1024 + 1}\r\n\r\n").encode())
            chunks = []
            while True:
                chunk = sk.recv(4096)
                if not chunk: break
                chunks.append(chunk)
            resp = b''.join(chunks).decode('utf-8', 'replace')
        self.assertIn('413', resp.splitlines()[0])
        self.assertIn('body_too_large', resp)
        code, body, _ = self.req('POST', '/api/sale', cookie=c, raw=b'{ghalat json')
        self.assertEqual(code, 400); self.assertEqual(body['error'], 'invalid_json')
        code, body, _ = self.req('GET', '/api/alternatives?id=abc', cookie=c)
        self.assertEqual(code, 400); self.assertEqual(body['error'], 'invalid_request')
        self.assertNotIn('Traceback', json.dumps(body))

    def test_logout_and_session_expiry(self):
        c = self.login(2, '2222')
        code, _, _ = self.req('GET', '/api/me', cookie=c)
        self.assertEqual(code, 200)
        code, _, _ = self.req('POST', '/api/logout', {}, c)
        self.assertEqual(code, 200)
        code, body, _ = self.req('GET', '/api/me', cookie=c)
        self.assertEqual(code, 401)
        c2 = self.login(2, '2222')
        tok = c2.split('=', 1)[1]
        st, _ = self.app.sessions[tok]
        self.app.sessions[tok] = (st, 0)  # expiry guzar gayi
        code, body, _ = self.req('GET', '/api/me', cookie=c2)
        self.assertEqual(code, 401)

if __name__ == '__main__':
    unittest.main()
