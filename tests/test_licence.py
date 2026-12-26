"""GoliPOS licence nizam: trial/grace/soft/blocked, signed code, data khula.

Test code owner tool se TEST1234 shop ke liye banaye gaye hain (private key
software mein nahi, sirf public key se verify hota hai)."""
import os, sys, tempfile, unittest
from datetime import date, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from core import PharmacyDB, PosError, seed_demo
import licence

MONTHLY_CODE = ('GOLI-FVDVA-ML4JV-6DEMB-SG4WT-AMJNG-E2XYV-CFKNK-DCMRT-GR6DS-'
                'QRYIY-2DSQJ-SPQZD-AMRXF-UYDCL-JRGWZ-3UJYY-6FF3E-5EX6H-JMG2L-'
                'CAMDJ-GUN3K-JSHOH-ANWPW-NG6LB-K3FSK-MJ5GX-4R4V4-VD4KP-VW66C-'
                '44U4F-XRRIM-UOXSB-XKOOO-IY4VH-LHWRZ-B')  # expiry 2027-01-15
LIFETIME_CODE = ('GOLI-E5DVA-ML4JR-6EYSK-GIV6F-IRKTK-QYTEM-ZUPRB-DIRKF-HFDEM-'
                 'OL4GI-YDENZ-NGEZC-2MJV3-25WUI-XQQXZ-JMXI6-LRHLX-AMRLT-XO3EJ-'
                 '6RCYF-RUGKL-ZSXJM-4KBUW-P2PHW-NXFZS-ORTEG-KWIG5-ZTJKF-PIZJN-'
                 'WMNKC-RGICP-WZURN-GAGWP-MY')  # support 2027-12-15 tak
OTHER_SHOP_CODE = ('GOLI-FVDVA-ML4JV-6DEMB-SG4WT-AMJNG-E2XYT-2UJBC-VEOJZ-HF6EC-'
                   'RBTGV-CUMMB-TPQZD-AMRXF-UYDCL-JRGWB-KVLC2-MVBND-IN6IA-ONHYZ-'
                   '2BBX5-5V6HI-XG6HT-2XNZI-W6AON-OWUKL-AHMQ6-LVENQ-4VVIX-2CVRP-'
                   'ISI4P-XUTH3-SV6LJ-5A3MZ-F36HF-WHPT4-3')


class LicenceStatusTest(unittest.TestCase):
    def status(self, today, plan='trial', expiry=None, support=None,
               trial=date(2026, 12, 15), last_seen=None):
        return licence.licence_status(plan, expiry, support, trial, today,
                                      last_seen)

    def test_trial_30_din_aur_7_din_yaad_dihani(self):
        st = self.status(date(2026, 12, 15))
        self.assertEqual((st['plan'], st['phase'], st['days_remaining']),
                         ('trial', 'active', 30))
        self.assertFalse(st['reminder'])
        st = self.status(date(2027, 1, 10))
        self.assertEqual(st['days_remaining'], 4)
        self.assertTrue(st['reminder'])

    def test_grace_15_din_sab_chale(self):
        st = self.status(date(2027, 1, 29))  # expiry 14 Jan, 15 din baad
        self.assertEqual(st['phase'], 'grace')
        self.assertTrue(st['can_sell'] and st['updates_active'])

    def test_soft_block_update_band_bill_naram_rok(self):
        st = self.status(date(2027, 2, 1))
        self.assertEqual(st['phase'], 'soft-block')
        self.assertTrue(st['can_sell'] and st['soft_warning'])
        self.assertFalse(st['updates_active'] or st['support_active']
                         or st['cloud_active'])

    def test_60_din_baad_naya_bill_band(self):
        st = self.status(date(2027, 3, 16))
        self.assertEqual(st['phase'], 'blocked')
        self.assertFalse(st['can_sell'])

    def test_lifetime_bill_kabhi_band_nahi(self):
        st = self.status(date(2035, 1, 1), plan='lifetime',
                         support=date(2027, 12, 15))
        self.assertTrue(st['can_sell'])
        self.assertFalse(st['support_active'])  # support khatam, bill chale

    def test_tareekh_peeche_karna_pakda_jata_hai(self):
        st = self.status(date(2026, 12, 20), last_seen=date(2027, 2, 1))
        self.assertTrue(st['clock_warning'])
        self.assertEqual(st['effective_date'], '2027-02-01')
        self.assertEqual(st['phase'], 'soft-block')


class LicenceDbTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = PharmacyDB(os.path.join(self.tmp.name, 't.db'))
        seed_demo(self.db)
        self.owner = self.db.login(1, '1234')
        self.counter = self.db.login(2, '2222')
        self.db.set_setting('licence_shop_code', 'TEST1234')

    def tearDown(self):
        self.tmp.cleanup()

    def expire_long_ago(self):
        self.db.set_setting('licence_trial_started_at',
                            (date.today() - timedelta(days=200)).isoformat())
        self.db.set_setting('licence_last_seen_at', '')

    def test_signed_code_dalte_hi_khul_jata_hai(self):
        self.expire_long_ago()
        self.assertEqual(self.db.licence_status()['phase'], 'blocked')
        st = self.db.apply_licence_code(MONTHLY_CODE, staff_id=1)
        self.assertEqual(st['plan'], 'monthly')
        self.assertEqual(st['expires_at'], '2027-01-15')
        self.assertTrue(st['can_sell'])

    def test_ghalat_aur_doosri_dukaan_ka_code_rad(self):
        with self.assertRaises(PosError) as ctx:
            self.db.apply_licence_code(MONTHLY_CODE[:-2] + 'AA')
        self.assertEqual(str(ctx.exception), 'licence_code_invalid')
        with self.assertRaises(PosError) as ctx:
            self.db.apply_licence_code(OTHER_SHOP_CODE)
        self.assertEqual(str(ctx.exception), 'licence_code_other_shop')

    def test_lifetime_code_aur_support_renewal(self):
        st = self.db.apply_licence_code(LIFETIME_CODE, staff_id=1)
        self.assertEqual((st['plan'], st['phase']), ('lifetime', 'lifetime'))
        # Mahina code lifetime par sirf support barhaye, plan lifetime rahe
        st = self.db.apply_licence_code(MONTHLY_CODE, staff_id=1)
        self.assertEqual(st['plan'], 'lifetime')
        self.assertTrue(st['can_sell'])

    def test_blocked_par_naya_bill_band_data_khula(self):
        sale = self.db.create_sale(
            self.counter, [{'medicine_id': 1, 'qty': 1, 'mode': 'strip'}],
            paid=30)
        self.expire_long_ago()
        self.assertFalse(self.db.licence_status()['can_sell'])
        with self.assertRaises(PosError) as ctx:
            self.db.create_sale(
                self.counter, [{'medicine_id': 1, 'qty': 1, 'mode': 'strip'}],
                paid=30)
        self.assertEqual(str(ctx.exception), 'licence_blocked')
        # Data kabhi band nahi: purana bill, khata, report, stock sab khula
        self.assertEqual(self.db.get_sale(sale['sale_id'])['sale_id'],
                         sale['sale_id'])
        self.assertTrue(self.db.search_sales(str(sale['sale_id'])))
        self.assertTrue(self.db.parties('customer'))
        self.assertIn('sales_total', self.db.report(
            (date.today() - timedelta(days=7)).isoformat(),
            date.today().isoformat()))
        self.assertTrue(self.db.stock_list())
        self.assertTrue(self.db.dashboard())

    def test_shop_code_banta_hai_aur_rehta_hai(self):
        self.db.set_setting('licence_shop_code', '')
        code = self.db.licence_shop_code()
        self.assertEqual(len(code), 8)
        self.assertEqual(self.db.licence_shop_code(), code)



class TrialMarkerTest(unittest.TestCase):
    """Audit-fix 2026-12-15: trial nishan data folder ke bahir user
    folder mein — fresh install (naya DB) par purana trial + Shop Code
    pehchana jaye. Hadd: marker delete/edit ya doosra user/computer
    trial dobara shuru kar sakta hai (online activation nahi)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.marker_dir = os.path.join(self.tmp.name, 'user-folder')
        self._old_env = os.environ.get('GOLIPOS_TRIAL_MARKER_DIR')
        os.environ['GOLIPOS_TRIAL_MARKER_DIR'] = self.marker_dir

    def tearDown(self):
        if self._old_env is None:
            os.environ.pop('GOLIPOS_TRIAL_MARKER_DIR', None)
        else:
            os.environ['GOLIPOS_TRIAL_MARKER_DIR'] = self._old_env
        self.tmp.cleanup()

    def _db(self, folder):
        path = os.path.join(self.tmp.name, folder, 'data', 'pharmacy.db')
        return PharmacyDB(path)

    def test_reinstall_par_purana_trial_aur_shop_code(self):
        db1 = self._db('install1')
        st1 = db1.licence_status(today=date(2026, 12, 15))
        self.assertTrue(st1['trial_marker_saved'])
        self.assertEqual(st1['trial_started_at'], '2026-12-15')
        shop_code = st1['shop_code']
        db1.conn.close()
        # Fresh install: naya data folder/DB, wohi user folder marker
        db2 = self._db('install2')
        st2 = db2.licence_status(today=date(2027, 1, 20))
        self.assertEqual(st2['trial_started_at'], '2026-12-15')
        self.assertEqual(st2['shop_code'], shop_code)
        self.assertEqual(st2['phase'], 'grace')  # trial dobara nahi shuru hua
        db2.conn.close()

    def test_marker_last_seen_clock_warning(self):
        db1 = self._db('install1')
        db1.licence_status(today=date(2027, 2, 1))
        db1.conn.close()
        db2 = self._db('install2')
        st = db2.licence_status(today=date(2026, 12, 20))  # tareekh peeche
        self.assertTrue(st['clock_warning'])
        self.assertEqual(st['effective_date'], '2027-02-01')
        db2.conn.close()

    def test_marker_edit_checksum_se_pakda_jata_hai(self):
        # Hadd ki wazahat: jaan boojh kar edit/delete rok nahi sakta,
        # lekin aam edit checksum se nazar-andaz ho jata hai.
        db1 = self._db('install1')
        db1.licence_status(today=date(2026, 12, 15))
        db1.conn.close()
        marker = os.path.join(self.marker_dir, 'trial-marker.json')
        with open(marker, encoding='utf-8') as fh:
            text = fh.read()
        with open(marker, 'w', encoding='utf-8') as fh:
            fh.write(text.replace('2026-12-15', '2027-06-15'))
        self.assertIsNone(licence.read_trial_marker()['trial_started_at'])


if __name__ == '__main__':
    unittest.main()

