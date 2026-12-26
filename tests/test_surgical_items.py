"""Surgical/items 2026-12-15: category system + catalogue items."""
import csv
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import PharmacyDB, import_bundled_catalogue  # noqa: E402

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSV_PATH = os.path.join(BASE, 'data', 'pakistan_medicines.csv')
CATS = ('Surgical', 'Devices', 'Baby Care', 'Personal Care',
        'Nutrition', 'Ortho Support')


class SurgicalCatalogueCsv(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(CSV_PATH, newline='', encoding='utf-8') as fh:
            cls.rows = list(csv.DictReader(fh))
        cls.items = [r for r in cls.rows if r.get('item_category') in CATS]

    def test_items_present_all_categories(self):
        self.assertGreaterEqual(len(self.items), 500)
        for cat in CATS:
            self.assertGreater(
                sum(1 for r in self.items if r['item_category'] == cat), 0, cat)

    def test_syringe_tape_gloves_present(self):
        text = ' '.join((r['brand'] + ' ' + r['generic']).lower()
                        for r in self.items)
        for kw in ('syringe', 'tape', 'glove', 'cannula', 'catheter',
                   'diaper', 'thermometer', 'bandage', 'cotton'):
            self.assertIn(kw, text)

    def test_price_never_verified_and_source_present(self):
        for r in self.items:
            self.assertEqual(r['price_verified'], '0')
            self.assertIn('Saboot: http', r['note'])
            self.assertEqual(r['requires_prescription'], '0')


class SurgicalCategorySystem(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = PharmacyDB(os.path.join(self.tmp.name, 't.db'))
        import_bundled_catalogue(self.db)

    def tearDown(self):
        self.db.conn.close()
        self.tmp.cleanup()

    def test_import_categories_and_filter(self):
        surg = self.db.search_medicines('syringe', item_category='Surgical')
        self.assertTrue(surg)
        self.assertTrue(all(m['item_category'] == 'Surgical' for m in surg))
        meds = self.db.search_medicines('syringe', item_category='Medicine')
        self.assertTrue(all((m['item_category'] or 'Medicine') == 'Medicine'
                            for m in meds))

    def test_add_device_with_warranty(self):
        mid = self.db.add_medicine(
            brand='Test BP Monitor', generic='Digital BP monitor',
            company='TestCo', pack_units=1, strip_units=1, unit_name='piece',
            mrp_pack=5000, sale_price_pack=5000,
            item_category='Devices', warranty_note='1 year')
        row = self.db.one('SELECT * FROM medicines WHERE id=?', (mid,))
        self.assertEqual(row['item_category'], 'Devices')
        self.assertEqual(row['warranty_note'], '1 year')

    def test_reimport_idempotent(self):
        before = self.db.one('SELECT COUNT(*) n FROM medicines')['n']
        import_bundled_catalogue(self.db, force=True)
        after = self.db.one('SELECT COUNT(*) n FROM medicines')['n']
        self.assertEqual(before, after)


if __name__ == '__main__':
    unittest.main()
