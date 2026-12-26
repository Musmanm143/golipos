import json, os, sys, tempfile, unittest
from datetime import date, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tools'))
from core import (PharmacyDB, PosError, seed_demo, import_bundled_catalogue,
                  normalize_generic, escpos_bytes, print_receipt_escpos)
from build_catalogue import parse_pack

DATA = os.path.join(os.path.dirname(__file__), '..', 'data')

class CatalogueTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.db = PharmacyDB(os.path.join(cls.tmp.name, 'cat.db'))
        seed_demo(cls.db)
        cls.result = import_bundled_catalogue(cls.db)
        with open(os.path.join(DATA, 'catalogue_manifest.json'), encoding='utf-8') as fh:
            cls.manifest = json.load(fh)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_01_pakistan_counts_after_cleanup(self):
        self.assertEqual(self.result['pakistan_total'],
                         self.manifest['pakistan_total_after_cleanup'])
        self.assertEqual(self.result['pakistan_total'], 2836)
        self.assertEqual(self.result['verified_total'], 2074)
        self.assertEqual(self.result['verify_total'], 762)
        self.assertEqual(self.manifest['expansion']['added'], 144)
        self.assertEqual(self.manifest['expansion']['catalogue_before'], 1870)
        # Expansion 3: 87 candidates, Lovenox naam confusion par roka, 86 jude
        self.assertEqual(self.manifest['expansion3']['added'], 86)
        self.assertEqual(self.manifest['expansion3']['excluded_lovenox'], 1)
        self.assertFalse(self.db.search_medicines('Lovenox'))

    def test_02_reference_catalogue_removed(self):
        # Owner faisla 2026-12-14: India/Bangladesh reference hataya gaya
        self.assertFalse(os.path.isfile(os.path.join(DATA, 'reference_medicines.csv.gz')))
        tables = {r['name'] for r in self.db.q(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertNotIn('reference_medicines', tables)
        self.assertNotIn('reference_total', self.result)

    def test_03_idempotent_reimport_no_duplicates(self):
        again = import_bundled_catalogue(self.db, force=True)
        self.assertEqual(again['pakistan_inserted'], 0)
        self.assertEqual(again['pakistan_total'], 2836)
        skipped = import_bundled_catalogue(self.db)
        self.assertTrue(skipped['skipped'])

    def test_04_counter_search_pakistan_only(self):
        rows = self.db.search_medicines('Augmentin')
        self.assertTrue(rows)
        self.assertTrue(all(r['country'] == 'PK' for r in rows))
        self.assertFalse(any('DUO TABLET' in r['brand'].upper() for r in rows))

    def test_05_pakistan_search_panadol_paracetamol(self):
        self.assertTrue(any(r['brand'] == 'Panadol'
                            for r in self.db.search_medicines('Panadol')))
        self.assertTrue(self.db.search_medicines('paracetamol'))

    def test_06_imported_zero_stock_and_unverified_price(self):
        row = self.db.one("""SELECT COUNT(*) n FROM medicines
                             WHERE source<>'' AND price_verified=0""")
        self.assertEqual(row['n'], 2836)
        batches = self.db.one("""SELECT COUNT(*) n FROM batches b
                                JOIN medicines m ON m.id=b.medicine_id WHERE m.source<>''""")
        self.assertEqual(batches['n'], 0)

    def test_07_sale_blocked_until_price_verified(self):
        med = self.db.search_medicines('Panadol')[0]
        owner = self.db.login(1, '1234')
        exp = (date.today() + timedelta(days=365)).isoformat()
        self.db.receive_goods(med['id'], 'TEST-B1', exp, 100, 2.0, supplier_id=1)
        with self.assertRaises(PosError) as cm:
            self.db.create_sale(owner, [{'medicine_id': med['id'], 'qty': 1, 'mode': 'strip'}],
                                paid=100)
        self.assertEqual(str(cm.exception), 'price_not_verified')
        self.db.verify_price(med['id'], 360)
        # Latest price research 2026-12-15: Panadol pack 200, strip 10 —
        # verify qeemat pack 360 hai, strip (10 goliyan) ka kul 18 banta hai.
        sale = self.db.create_sale(owner, [{'medicine_id': med['id'], 'qty': 1, 'mode': 'strip'}],
                                   paid=18)
        self.assertEqual(sale['total'], 18.0)

    def test_08_demo_data_untouched(self):
        demo = self.db.q("SELECT brand FROM medicines WHERE demo=1")
        self.assertEqual(len(demo), 4)
        self.assertTrue(all(r['brand'].startswith('DEMO') for r in demo))

    def test_09_pack_parse(self):
        self.assertEqual(parse_pack("2x6's")[:2], (12, 6))
        self.assertEqual(parse_pack("1x14's")[:2], (14, 14))
        self.assertEqual(parse_pack('60ml'), (1, 1, 'bottle'))
        self.assertEqual(parse_pack('1 Vial')[2], 'vial')
        self.assertEqual(parse_pack('strip of 10 tablets')[:2], (10, 10))
        self.assertEqual(parse_pack('kuch bhi')[0], 1)
        self.assertEqual(parse_pack('')[0], 1)

    def test_10_low_stock_not_flooded_by_catalogue(self):
        names = [m['brand'] for m in self.db.low_stock()]
        self.assertIn('DEMO Dawa B Syrup', names)
        self.assertLess(len(names), 10)

    def test_11_generic_normalize(self):
        g, gk, st = normalize_generic('PARACETAMOL......500MG')
        self.assertEqual((g, gk, st), ('Paracetamol', 'paracetamol', '500 mg'))
        g, gk, st = normalize_generic('paracetamol 500mg, caffeine 65mg')
        self.assertEqual(gk, 'caffeine+paracetamol')
        self.assertEqual(st, '500 mg, 65 mg')
        self.assertEqual(normalize_generic('ASPIRIN 300MG')[1],
                         normalize_generic('ACETYLSALICYLIC ACID 300MG')[1])
        self.assertEqual(normalize_generic('Paracetamol 0.5GM')[2], '500 mg')

    def test_12_no_test3_company(self):
        n = self.db.one("SELECT COUNT(*) n FROM medicines WHERE lower(company)='test3'")['n']
        self.assertEqual(n, 0)

    def test_13_verified_only_default_search(self):
        default = self.db.search_medicines('Methotrexate')
        with_verify = self.db.search_medicines('Methotrexate', include_verify=True)
        self.assertLess(len(default), len(with_verify))
        self.assertTrue(all(r['catalogue_status'] != 'Verify karna hai' for r in default))
        self.assertTrue(any(r['catalogue_status'] == 'Verify karna hai' for r in with_verify))

    def test_14_same_generic_alternatives(self):
        pan = [r for r in self.db.search_medicines('Panadol') if r['brand'] == 'Panadol'][0]
        alt = self.db.alternatives(pan['id'])
        self.assertTrue(alt['alternatives'])
        self.assertTrue(all(a['generic_key'] == 'paracetamol' for a in alt['alternatives']))
        self.assertTrue(all(a['id'] != pan['id'] for a in alt['alternatives']))
        demo = self.db.q("SELECT id FROM medicines WHERE demo=1")[0]
        self.assertEqual(self.db.alternatives(demo['id'])['alternatives'], [])

    def test_15_escpos_bytes_and_fallback(self):
        b58 = escpos_bytes('Bill\n' + 'x' * 60, width_mm=58)
        self.assertTrue(b58.startswith(b'\x1b@'))
        self.assertIn(b'\x1bp', b58)
        self.assertIn(b'\x1dV', b58)
        self.assertTrue(all(len(line) <= 32 or 'easyraho.com' in line for line in b58.decode('cp437').split('\n')))
        self.assertFalse(print_receipt_escpos('test')['ok'])

class OldDbMigrationTest(unittest.TestCase):
    """Purani DB (reference table + purani catalogue + stock) par naya
    version mehfooz: reference drop, stocked row + confirm qeemat mehfooz."""

    def test_old_db_migration(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        path = os.path.join(tmp.name, 'old.db')
        db = PharmacyDB(path)
        seed_demo(db)
        db.conn.execute("""CREATE TABLE reference_medicines(id INTEGER PRIMARY KEY,
                           source TEXT, country TEXT, brand TEXT)""")
        db.conn.execute("INSERT INTO reference_medicines(source,country,brand) "
                        "VALUES('Indian-Medicine-Dataset (junioralive)','India','Augmentin Duo')")
        db.conn.execute("""INSERT INTO medicines(brand,generic,company,pack_units,strip_units,
                           unit_name,mrp_pack,sale_price_pack,source,country,pack_label,
                           price_verified,source_key)
                           VALUES('Panadol','paracetamol 500mg','',1,1,'tablet',
                                  0,360,'Medigyo (curated PK brands)','PK','tablet',1,'oldkey1')""")
        pan_id = db.one("SELECT id FROM medicines WHERE source_key='oldkey1'")['id']
        exp = (date.today() + timedelta(days=365)).isoformat()
        db.receive_goods(pan_id, 'OLD-B1', exp, 50, 2.0, supplier_id=1)
        db.conn.execute("INSERT OR REPLACE INTO settings(key,value) "
                        "VALUES('catalogue_version','2026-12-14.1')")
        db.conn.commit(); db.conn.close()

        db2 = PharmacyDB(path)
        tables = {r['name'] for r in db2.q("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertNotIn('reference_medicines', tables)
        result = import_bundled_catalogue(db2)
        self.assertEqual(result['pakistan_total'], 2836)
        pan = db2.one("SELECT * FROM medicines WHERE id=?", (pan_id,))
        self.assertIsNotNone(pan)
        self.assertEqual(pan['price_verified'], 1)
        self.assertEqual(pan['sale_price_pack'], 360)
        self.assertEqual(pan['generic_key'], 'paracetamol')
        self.assertEqual(db2.one("SELECT qty_units FROM batches WHERE medicine_id=?",
                                 (pan_id,))['qty_units'], 50)
        self.assertEqual(len(db2.q("SELECT id FROM medicines WHERE demo=1")), 4)
        tmp.cleanup()

if __name__ == '__main__':
    unittest.main(verbosity=2)
