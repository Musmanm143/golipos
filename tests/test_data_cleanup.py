"""Data safai 2026-12-15 integration tests: saaf brand naam (asal search
mein), Verified-class Rx sakht, Verify-class Rx sirf chetawani,
generic/company fill, 23 merge (stock/sale/qeemat mehfooz), purani DB
migration + idempotent import."""
import csv, os, sys, tempfile, unittest
from datetime import date, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from core import PharmacyDB, PosError, seed_demo, import_bundled_catalogue

DATA = os.path.join(os.path.dirname(__file__), '..', 'data')
EXP = (date.today() + timedelta(days=365)).isoformat()


def fresh_db():
    tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    db = PharmacyDB(os.path.join(tmp.name, 'pos.db'))
    seed_demo(db)
    result = import_bundled_catalogue(db)
    return tmp, db, result


class DataCleanupCountsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp, cls.db, cls.result = fresh_db()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_counts_before_after(self):
        # Pehle 2,014 rows / Rx 115; baad 1,991 (23 merge) / sakht 773 /
        # chetawani 299 (merged rows ke flag nikal kar)
        self.assertEqual(self.result['pakistan_total'], 2836)
        self.assertEqual(self.result['rx_strict_total'], 920)
        self.assertEqual(self.result['rx_warning_total'], 351)
        self.assertEqual(self.result['verified_total'], 2074)
        self.assertEqual(self.result['verify_total'], 762)

    def test_brand_clean_original_searchable(self):
        n = self.db.one("""SELECT COUNT(*) n FROM medicines
                           WHERE source<>'' AND brand_original<>''""")['n']
        self.assertEqual(n, 244)  # 248 mapping - 8 merged + 4 Contains wali
        dirty = self.db.one("""SELECT COUNT(*) n FROM medicines
                               WHERE source<>'' AND brand LIKE '%Contains%'""")['n']
        self.assertEqual(dirty, 0)
        # Saaf naam se bhi mile, asal (purane) naam se bhi
        clean = self.db.search_medicines('Abofen 200Mg Tab')
        self.assertTrue(any(r['brand'] == 'Abofen 200Mg Tab' for r in clean))
        orig = self.db.search_medicines('Each Tablet Contains:- Ibuprofen')
        self.assertTrue(any(r['brand'] == 'Abofen 200Mg Tab' for r in orig))

    def test_generic_company_fills(self):
        generic_empty = self.db.one(
            "SELECT COUNT(*) n FROM medicines WHERE source<>'' AND generic=''")['n']
        self.assertEqual(generic_empty, 229)   # 288 - 59 saboot walay fill
        company_empty = self.db.one(
            """SELECT COUNT(*) n FROM medicines WHERE source<>''
               AND (company='' OR lower(company)='unknown')""")['n']
        self.assertEqual(company_empty, 781)   # 761 + 20 surgical items company Unknown

    def test_antibiotic_strict_rx(self):
        for brand in ('2SUM', 'Augmentin'):
            med = self.db.one("SELECT * FROM medicines WHERE brand=?", (brand,))
            self.assertEqual(med['requires_prescription'], 1, brand)
            self.assertEqual(med['rx_warning'], 0, brand)
            self.assertIn('Antibiotic', med['rx_class'])

    def test_idempotent_force_reimport(self):
        again = import_bundled_catalogue(self.db, force=True)
        self.assertEqual(again['pakistan_inserted'], 0)
        self.assertEqual(again['catalogue_merged'], 0)
        self.assertEqual(again['pakistan_total'], 2836)
        self.assertEqual(again['rx_strict_total'], 920)


class RxSaleBehaviourTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp, cls.db, _ = fresh_db()
        cls.owner = cls.db.login(1, '1234')

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def _stocked(self, med, price=500):
        self.db.receive_goods(med['id'], 'TEST-' + str(med['id']), EXP, 100, 2.0,
                              supplier_id=1)
        self.db.verify_price(med['id'], price)
        return med

    def test_strict_rx_sale_needs_patient_doctor(self):
        med = self._stocked(self.db.one(
            "SELECT * FROM medicines WHERE brand='Augmentin'"))
        with self.assertRaises(PosError) as cm:
            self.db.create_sale(self.owner,
                                [{'medicine_id': med['id'], 'qty': 1, 'mode': 'unit'}],
                                paid=500)
        self.assertEqual(str(cm.exception), 'prescription_required')
        sale = self.db.create_sale(
            self.owner, [{'medicine_id': med['id'], 'qty': 1, 'mode': 'unit'}],
            paid=500, patient_name='TEST Mareez', doctor_name='TEST Doctor')
        self.assertTrue(sale['prescription_id'])
        rx = self.db.one("SELECT * FROM prescriptions WHERE id=?",
                         (sale['prescription_id'],))
        self.assertEqual(rx['customer_name'], 'TEST Mareez')
        self.assertEqual(rx['doctor_name'], 'TEST Doctor')

    def test_verify_rx_warning_sale_not_blocked(self):
        med = self.db.one("""SELECT * FROM medicines WHERE rx_warning=1
                             AND requires_prescription=0
                             AND catalogue_status='Pakistan-available' LIMIT 1""")
        self.assertIsNotNone(med)
        self._stocked(med)
        sale = self.db.create_sale(
            self.owner, [{'medicine_id': med['id'], 'qty': 1, 'mode': 'unit'}],
            paid=500)  # mareez/doctor baghair — sakht block NAHI
        self.assertEqual([w['brand'] for w in sale['rx_warnings']], [med['brand']])
        audit = self.db.one(
            "SELECT * FROM audit_log WHERE action='rx_warning_sale' ORDER BY id DESC")
        self.assertIn(med['brand'], audit['detail'])

    def test_guidance_brand_rx_warning_not_addable(self):
        med = self.db.one("""SELECT * FROM medicines WHERE rx_warning=1
                             AND generic_key<>'' LIMIT 1""")
        brands = self.db._guidance_brands(med['generic'])
        mine = [b for b in brands if b['id'] == med['id']]
        if mine:  # top-5 mein aaye to addable nahi hona chahiye
            self.assertFalse(mine[0]['guidance_addable'])


class OldDbMigrationCleanupTest(unittest.TestCase):
    """Purani DB: stocked renamed row + stocked merged row + owner qeemat
    — migration ke baad sab mehfooz, duplicate nahi."""

    def test_old_db_stock_price_merge_preserved(self):
        with open(os.path.join(DATA, 'pakistan_medicines.csv'),
                  newline='', encoding='utf-8') as fh:
            cat = list(csv.DictReader(fh))
        abofen = next(r for r in cat if r['brand'] == 'Abofen 200Mg Tab')
        with open(os.path.join(DATA, 'catalogue_merges.csv'),
                  newline='', encoding='utf-8') as fh:
            merge = next(csv.DictReader(fh))

        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        path = os.path.join(tmp.name, 'old.db')
        db = PharmacyDB(path)
        seed_demo(db)
        owner = db.login(1, '1234')
        # (a) Purani pehchan wali stocked row (ganda naam, purana source_key)
        cur = db.conn.execute(
            """INSERT INTO medicines(brand,generic,company,pack_units,strip_units,
               unit_name,mrp_pack,sale_price_pack,source,country,pack_label,
               price_verified,source_key)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (abofen['brand_original'], 'Ibuprofen', abofen['company'], 1, 1,
             'tablet', 999, 999, abofen['source'], 'PK', abofen['pack_label'],
             1, abofen['prev_source_key']))
        abofen_id = cur.lastrowid
        db.receive_goods(abofen_id, 'OLD-ABOFEN', EXP, 40, 3.0, supplier_id=1)
        # (b) Merge honay wali stocked row, owner qeemat confirm
        cur = db.conn.execute(
            """INSERT INTO medicines(brand,generic,company,pack_units,strip_units,
               unit_name,mrp_pack,sale_price_pack,source,country,pack_label,
               price_verified,source_key)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (merge['merged_brand'], 'Acetylsalicylic Acid', '', 1, 1, 'tablet',
             555, 555, 'purana catalogue', 'PK', '', 1,
             merge['merged_source_key']))
        merged_id = cur.lastrowid
        db.receive_goods(merged_id, 'OLD-MERGED', EXP, 30, 2.0, supplier_id=1)
        # Merged row ki purani sale bhi mehfooz rehni chahiye
        sale = db.create_sale(owner, [{'medicine_id': merged_id, 'qty': 5,
                                       'mode': 'unit'}], paid=555 * 5)
        db.conn.execute("INSERT OR REPLACE INTO settings(key,value) "
                        "VALUES('catalogue_version','2026-12-15.1-expansion')")
        db.conn.commit(); db.conn.close()

        db2 = PharmacyDB(path)
        result = import_bundled_catalogue(db2)
        self.assertEqual(result['pakistan_total'], 2836)
        self.assertEqual(result['catalogue_merged'], 1)
        # (a) Wohi row, saaf naam, qeemat + stock mehfooz
        row = db2.one("SELECT * FROM medicines WHERE id=?", (abofen_id,))
        self.assertEqual(row['brand'], 'Abofen 200Mg Tab')
        self.assertEqual(row['brand_original'], abofen['brand_original'])
        self.assertEqual(row['price_verified'], 1)
        self.assertEqual(row['sale_price_pack'], 999)
        self.assertEqual(db2.one(
            "SELECT qty_units FROM batches WHERE medicine_id=?",
            (abofen_id,))['qty_units'], 40)
        # (b) Merged row gayi, stock (30-5) + sale + qeemat keeper par
        self.assertIsNone(db2.one("SELECT id FROM medicines WHERE id=?",
                                  (merged_id,)))
        keeper = db2.one("SELECT * FROM medicines WHERE source_key=?",
                         (merge['keeper_source_key'],))
        self.assertIsNotNone(keeper)
        self.assertEqual(db2.one(
            "SELECT COALESCE(SUM(qty_units),0) s FROM batches WHERE medicine_id=?",
            (keeper['id'],))['s'], 25)
        item = db2.one("SELECT * FROM sale_items WHERE sale_id=?",
                       (sale['sale_id'],))
        self.assertEqual(item['medicine_id'], keeper['id'])
        self.assertEqual(keeper['price_verified'], 1)
        self.assertEqual(keeper['sale_price_pack'], 555)
        # Dobara import: duplicate nahi, stock wohi
        again = import_bundled_catalogue(db2, force=True)
        self.assertEqual(again['pakistan_inserted'], 0)
        self.assertEqual(again['pakistan_total'], 2836)
        self.assertEqual(db2.one(
            "SELECT COALESCE(SUM(qty_units),0) s FROM batches WHERE medicine_id=?",
            (keeper['id'],))['s'], 25)
        tmp.cleanup()


if __name__ == '__main__':
    unittest.main(verbosity=2)
