import base64, io, os, sys, tempfile, unittest, zipfile
from datetime import date, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from core import (PharmacyDB, PosError, seed_demo, parse_import_expiry,
                  parse_pack_label, suggest_import_mapping)

CSV = """Medicine Name,Salt,Company,Pack Size,Qty,Exp Date,TP,MRP,Batch
DEMO Panadol Extra,Paracetamol + Caffeine,DEMO Company,10x10s,50,06/2027,450,600,IMP-1
DEMO Nayi Dawa,DEMO Salt,DEMO Company,2x6s,20,2027-12-31,120,180,IMP-2
DEMO Expire Shuda,DEMO Salt,DEMO Company,10s,5,01/2020,50,80,IMP-3
,DEMO Salt,DEMO Company,10s,5,06/2027,50,80,IMP-4
DEMO Panadol Extra,Paracetamol + Caffeine,DEMO Company,10x10s,50,06/2027,450,600,IMP-1
"""

def make_xlsx():
    """Chhoti si asal XLSX (shared strings) stdlib se banao — test ke liye."""
    shared = ['Medicine Name', 'Salt', 'Qty', 'Exp Date', 'TP', 'MRP',
              'DEMO Xlsx Dawa', 'DEMO Salt']
    ss = ('<?xml version="1.0"?><sst xmlns="http://schemas.openxmlformats.org/'
          'spreadsheetml/2006/main" count="8" uniqueCount="8">'
          + ''.join(f'<si><t>{s}</t></si>' for s in shared) + '</sst>')
    expiry_serial = (date.today() + timedelta(days=365) - date(1899, 12, 30)).days
    sheet = ('<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/'
             'spreadsheetml/2006/main"><sheetData>'
             '<row r="1">' + ''.join(
                 f'<c r="{chr(65+i)}1" t="s"><v>{i}</v></c>' for i in range(6)) + '</row>'
             f'<row r="2"><c r="A2" t="s"><v>6</v></c><c r="B2" t="s"><v>7</v></c>'
             f'<c r="C2"><v>10</v></c><c r="D2"><v>{expiry_serial}</v></c>'
             '<c r="E2"><v>90</v></c><c r="F2"><v>150</v></c></row>'
             '</sheetData></worksheet>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        z.writestr('xl/sharedStrings.xml', ss)
        z.writestr('xl/worksheets/sheet1.xml', sheet)
    return base64.b64encode(buf.getvalue()).decode()


class ImportWizardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = PharmacyDB(os.path.join(self.tmp.name, 'imp.db'))
        seed_demo(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def test_01_mapping_and_helpers(self):
        m = suggest_import_mapping(['Medicine Name', 'Salt', 'Exp Date', 'TP'])
        self.assertEqual(m['brand'], 'Medicine Name')
        self.assertEqual(m['generic'], 'Salt')
        self.assertEqual(m['expiry'], 'Exp Date')
        self.assertEqual(parse_import_expiry('06/2027'), '2027-06-30')
        self.assertEqual(parse_import_expiry('Jun-27'), '2027-06-30')
        self.assertIsNone(parse_import_expiry('garbage'))
        self.assertEqual(parse_pack_label("2x6's")[:2], (12, 6))

    def test_02_preview_errors_and_duplicates(self):
        p = self.db.preview_stock_import('stock.csv', content_text=CSV)
        self.assertEqual(p['summary']['total_rows'], 5)
        self.assertEqual(p['summary']['ok_rows'], 2)
        self.assertEqual(p['summary']['error_rows'], 3)  # expired, brand khali, duplicate
        errs = [e for r in p['rows'] for e in r['errors']]
        self.assertIn('expiry_passed', errs)
        self.assertIn('brand_missing', errs)
        self.assertIn('duplicate_row_in_file', errs)

    def test_03_commit_stock_and_price_verify_guard(self):
        r = self.db.commit_stock_import('stock.csv', content_text=CSV)
        self.assertEqual(r['imported_rows'], 2)
        self.assertEqual(r['new_medicines'], 2)
        self.assertEqual(r['batches_created'], 2)
        # 50 packs x 100 + 20 packs x 12 = 5240 units
        self.assertEqual(r['stock_units_added'], 5240)
        med = self.db.one("SELECT * FROM medicines WHERE brand='DEMO Panadol Extra'")
        self.assertEqual(med['price_verified'], 0)   # hifazat barqarar
        self.assertEqual(med['mrp_pack'], 600)
        staff = {'id': 1, 'name': 't', 'discount_limit_pct': 20}
        with self.assertRaises(PosError) as ctx:
            self.db.create_sale(staff, [{'medicine_id': med['id'], 'qty': 1,
                                         'mode': 'strip'}], paid=100)
        self.assertEqual(str(ctx.exception), 'price_not_verified')

    def test_04_reimport_idempotent_and_confirm_prices(self):
        self.db.commit_stock_import('stock.csv', content_text=CSV)
        again = self.db.commit_stock_import('stock.csv', content_text=CSV)
        self.assertEqual(again['imported_rows'], 0)
        self.assertEqual(again['skipped_already_imported'], 2)
        # Owner qeemat confirm kare to billing khulti hai (nayi file/hash)
        csv2 = CSV.replace('IMP-1', 'IMP-9').replace('IMP-2', 'IMP-8')
        r = self.db.commit_stock_import('stock2.csv', content_text=csv2,
                                        confirm_prices=True)
        self.assertEqual(r['prices_verified'], 2)
        self.assertEqual(r['matched_catalogue'], 2)  # duplicate medicine nahi bani
        med = self.db.one("SELECT * FROM medicines WHERE brand='DEMO Panadol Extra'")
        self.assertEqual(med['price_verified'], 1)
        self.assertEqual(med['sale_price_pack'], 600)

    def test_05_xlsx_import(self):
        b64 = make_xlsx()
        p = self.db.preview_stock_import('stock.xlsx', content_b64=b64)
        self.assertEqual(p['summary']['ok_rows'], 1)
        self.assertEqual(p['rows'][0]['data']['brand'], 'DEMO Xlsx Dawa')
        r = self.db.commit_stock_import('stock.xlsx', content_b64=b64)
        self.assertEqual(r['imported_rows'], 1)
        self.assertEqual(r['stock_units_added'], 10)  # pack_units 1 (pack khali)

    def test_06_manual_mapping_and_unit_mode(self):
        csv_text = "Dawa,Ginti,Expire\nDEMO Unit Dawa,300,2028-01-31\n"
        p = self.db.preview_stock_import(
            'x.csv', content_text=csv_text,
            mapping={'brand': 'Dawa', 'qty': 'Ginti', 'expiry': 'Expire'})
        self.assertEqual(p['summary']['ok_rows'], 1)
        r = self.db.commit_stock_import(
            'x.csv', content_text=csv_text,
            mapping={'brand': 'Dawa', 'qty': 'Ginti', 'expiry': 'Expire'},
            qty_mode='unit')
        self.assertEqual(r['stock_units_added'], 300)


if __name__ == '__main__':
    unittest.main()
