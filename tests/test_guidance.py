"""Symptom + age + lab guidance tests (2026-12-15).
Usool: diagnosis nahi, prescription tajweez nahi, umar hard-block,
red flag/referral-only par doctor card, lab laal/peela/sabz,
range na ho to rang nahi, Verify par pharmacist confirm."""
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from core import PharmacyDB, PosError, seed_demo, import_bundled_guidance


class GuidanceBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = PharmacyDB(os.path.join(self.tmp, 't.db'))
        seed_demo(self.db)
        import_bundled_guidance(self.db)

    def tearDown(self):
        self.db.conn.close()


class TestImport(GuidanceBase):
    def test_counts_and_idempotent(self):
        c = self.db.guidance_counts()
        self.assertEqual(c['symptoms'], 27)
        self.assertEqual(c['mappings'], 54)
        self.assertEqual(c['lab_panels'], 14)
        self.assertEqual(c['lab_values'], 40)
        again = import_bundled_guidance(self.db)
        self.assertTrue(again['skipped'])
        self.assertEqual(self.db.guidance_counts(), c)

    def test_search_urdu_roman_english(self):
        for q in ('بخار', 'bukhar', 'Fever'):
            ids = [x['symptom_id'] for x in self.db.guidance_symptoms_list(q)]
            self.assertIn('fever', ids, q)


class TestSymptom(GuidanceBase):
    def test_age_required(self):
        r = self.db.guidance_evaluate('fever')
        self.assertEqual(r['result'], 'age_required')
        self.assertEqual(r['options'], [])

    def test_child_age_block(self):
        # 1 saal ka bachcha khansi: shehad (min 12 mah) chalega,
        # dextromethorphan (min 48 mah) umar ki wajah se blocked, wajah likhi
        r = self.db.guidance_evaluate('cough', age_months=12)
        self.assertEqual(r['result'], 'options')
        blocked = {b['generic']: b for b in r['blocked']}
        self.assertIn('Dextromethorphan', blocked)
        self.assertIn('Umar ki wajah se', blocked['Dextromethorphan']['blocked_reason_urdu'])
        # 2 mah ke bachche ko bukhar: red flag, seedha doctor referral
        r2 = self.db.guidance_evaluate('fever', age_months=2)
        self.assertEqual(r2['result'], 'referral')

    def test_max_age_block(self):
        # Zinc dast mein sirf 5 saal tak; 10 saal par blocked
        r = self.db.guidance_evaluate('diarrhea', age_months=120)
        self.assertIn('Zinc (bachchon ke dast mein)',
                      [b['generic'] for b in r['blocked']])

    def test_red_flag_referral_no_medicine(self):
        r = self.db.guidance_evaluate('fever', age_months=480, red_flag=True)
        self.assertEqual(r['result'], 'referral')
        self.assertEqual(r['options'], [])

    def test_referral_only_always(self):
        for sid in ('chest_pain', 'breathlessness', 'seizure'):
            r = self.db.guidance_evaluate(sid, age_months=480)
            self.assertEqual(r['result'], 'referral', sid)
            self.assertEqual(r['options'], [], sid)

    def test_newborn_always_referral(self):
        r = self.db.guidance_evaluate('fever', age_months=0)
        self.assertEqual(r['result'], 'referral')

    def test_verify_mapping_needs_pharmacist_confirm(self):
        r = self.db.guidance_evaluate('allergy', age_months=480)
        self.assertTrue(r['options'])
        self.assertTrue(all(o['requires_pharmacist_confirm'] for o in r['options']))
        # counter staff confirm nahi kar sakta
        counter = self.db.one("SELECT id FROM staff WHERE role='counter'")
        with self.assertRaises(PosError):
            self.db.guidance_confirm(counter['id'], '2222', 'allergy', 'Cetirizine')
        # ghalat PIN bhi nahi
        owner = self.db.one("SELECT id FROM staff WHERE role='owner'")
        with self.assertRaises(PosError):
            self.db.guidance_confirm(owner['id'], '9999', 'allergy', 'Cetirizine')
        # owner/pharmacist PIN se confirm hota hai
        ok = self.db.guidance_confirm(owner['id'], '1234', 'allergy', 'Cetirizine')
        self.assertTrue(ok['ok'])

    def test_verified_mapping_no_confirm_needed(self):
        r = self.db.guidance_evaluate('fever', age_months=480)
        para = [o for o in r['options'] if o['generic'] == 'Paracetamol'][0]
        self.assertFalse(para['requires_pharmacist_confirm'])

    def test_brands_stock_price_and_rx_block(self):
        mid = self.db.add_medicine(brand='TEST Panadol', generic='Paracetamol',
            company='TEST', pack_units=100, strip_units=10,
            mrp_pack=300, sale_price_pack=300)
        self.db.receive_goods(mid, 'T1', '2028-01-01', 100, 2.0)
        rx = self.db.add_medicine(brand='TEST Para Rx', generic='Paracetamol',
            company='TEST', pack_units=100, strip_units=10,
            mrp_pack=300, sale_price_pack=300, requires_prescription=1)
        self.db.receive_goods(rx, 'T2', '2028-01-01', 100, 2.0)
        r = self.db.guidance_evaluate('fever', age_months=480)
        para = [o for o in r['options'] if o['generic'] == 'Paracetamol'][0]
        brands = {b['brand']: b for b in para['brands']}
        self.assertTrue(brands['TEST Panadol']['guidance_addable'])
        self.assertFalse(brands['TEST Para Rx']['guidance_addable'])

    def test_duplicate_generic_warning(self):
        a = self.db.add_medicine(brand='TEST A', generic='Paracetamol',
            company='T', pack_units=100, strip_units=10,
            mrp_pack=100, sale_price_pack=100)
        b = self.db.add_medicine(brand='TEST B', generic='Paracetamol + Caffeine',
            company='T', pack_units=100, strip_units=10,
            mrp_pack=100, sale_price_pack=100)
        chk = self.db.guidance_cart_check([a, b])
        self.assertEqual(len(chk['warnings']), 1)
        self.assertIn('Paracetamol', chk['warnings'][0]['message_urdu'])
        self.assertEqual(self.db.guidance_cart_check([a])['warnings'], [])

    def test_log_written(self):
        self.db.guidance_evaluate('chest_pain', age_months=480, staff_id=1)
        log = self.db.guidance_log_list()
        self.assertTrue(any(x['kind'] == 'symptom' and x['result'] == 'referral'
                            for x in log))


class TestLab(GuidanceBase):
    def test_red_critical_no_medicine(self):
        r = self.db.guidance_lab_evaluate('LAB03', value=30,
                                          range_low=150, range_high=400)
        self.assertEqual(r['result'], 'red')
        self.assertIsNone(r['medicine_suggestion'])

    def test_red_even_without_range(self):
        r = self.db.guidance_lab_evaluate('LAB01', value=6)
        self.assertEqual(r['result'], 'red')

    def test_no_range_no_colour(self):
        r = self.db.guidance_lab_evaluate('LAB01', value=10)
        self.assertEqual(r['result'], 'no_range')
        self.assertIn('range', r['message_urdu'])

    def test_yellow_outside_report_range(self):
        r = self.db.guidance_lab_evaluate('LAB01', value=10,
                                          range_low=12, range_high=16)
        self.assertEqual(r['result'], 'yellow')

    def test_green_inside_report_range(self):
        r = self.db.guidance_lab_evaluate('LAB01', value=13,
                                          range_low=12, range_high=16)
        self.assertEqual(r['result'], 'green')

    def test_value_required(self):
        with self.assertRaises(PosError):
            self.db.guidance_lab_evaluate('LAB01')



class TestFeverTypesAndDiseases(GuidanceBase):
    """Pakistan bimariyan + bukhar kismain (Hissa 5, 2026-12-15)."""

    def test_counts_fever_diseases_idempotent(self):
        c = self.db.guidance_counts()
        self.assertEqual(c['fever_types'], 16)
        self.assertEqual(c['diseases'], 30)
        again = import_bundled_guidance(self.db, force=True)
        self.assertEqual(again['fever_types'], 16)
        self.assertEqual(again['diseases'], 30)
        self.assertEqual(self.db.guidance_counts(), c)

    def test_fever_type_flow_dengue_shak_not_diagnosis(self):
        r = self.db.guidance_fever_evaluate(
            {'rash': True, 'body_pain': True, 'eye_pain': True},
            days=3, season_region='barsaat', age_months=480)
        self.assertEqual(r['result'], 'possible_types')
        self.assertEqual(r['top_fever_type'], 'dengue_fever')
        self.assertTrue(r['dengue_suspected'])
        self.assertIn('NSAID', r['nsaid_block_warning_urdu'])
        top = r['possible_types'][0]
        self.assertIn('Shak ho sakta hai', top['shak_note_urdu'])
        self.assertIn('diagnosis nahi', top['shak_note_urdu'])
        self.assertIn('NS1', top['test_guidance_urdu'])
        self.assertIn('nahi', top['do_not_give_urdu'])

    def test_fever_malaria_chills_and_uti(self):
        r = self.db.guidance_fever_evaluate({'chills': True}, days=2,
                                            season_region='barsaat')
        self.assertEqual(r['top_fever_type'], 'malaria_fever')
        r2 = self.db.guidance_fever_evaluate({'urine_burning': True}, days=2)
        self.assertEqual(r2['top_fever_type'], 'uti_fever')

    def test_heat_stroke_referral_paracetamol_nahi(self):
        r = self.db.guidance_fever_evaluate(
            {'heat_exposure': True, 'confusion': True}, season_region='garmi')
        self.assertEqual(r['result'], 'referral')
        self.assertEqual(r['top_fever_type'], 'heat_stroke')
        self.assertIn('paracetamol nahi', r['message_urdu'])
        self.assertIn('thanda', r['message_urdu'])
        self.assertTrue(r['possible_types'][0]['referral_only'])

    def test_meningitis_referral_only(self):
        r = self.db.guidance_fever_evaluate({'neck_stiffness': True}, days=1)
        self.assertEqual(r['result'], 'referral')
        self.assertEqual(r['top_fever_type'], 'meningitis_fever')
        self.assertIn('hospital', r['message_urdu'])

    def test_dengue_nsaid_cart_warning(self):
        ibu = self.db.add_medicine(brand='TEST Ibu', generic='Ibuprofen',
            company='T', pack_units=100, strip_units=10,
            mrp_pack=100, sale_price_pack=100)
        para = self.db.add_medicine(brand='TEST Para', generic='Paracetamol',
            company='T', pack_units=100, strip_units=10,
            mrp_pack=100, sale_price_pack=100)
        chk = self.db.guidance_cart_check([ibu], fever_context='dengue_fever')
        self.assertEqual(len(chk['warnings']), 1)
        self.assertIn('DENGUE SHAK', chk['warnings'][0]['message_urdu'])
        # paracetamol dengue mein warning nahi; baghair context bhi nahi
        self.assertEqual(self.db.guidance_cart_check(
            [para], fever_context='dengue_fever')['warnings'], [])
        self.assertEqual(self.db.guidance_cart_check([ibu])['warnings'], [])
        # heat stroke mein paracetamol warning
        chk2 = self.db.guidance_cart_check([para], fever_context='heat_stroke')
        self.assertIn('HEAT STROKE', chk2['warnings'][0]['message_urdu'])

    def test_disease_search_urdu_roman_english_no_burden(self):
        for q in ('ڈینگی', 'dengue', 'Typhoid'):
            ids = [x['disease_id'] for x in self.db.guidance_diseases_list(q)]
            self.assertTrue(ids, q)
        self.assertIn('dengue',
                      [x['disease_id'] for x in self.db.guidance_diseases_list('dengue')])
        for row in self.db.guidance_diseases_list(''):
            self.assertNotIn('pakistan_burden_note', row)
        self.assertEqual(len(self.db.guidance_diseases_list('')), 30)

    def test_disease_verify_badge_and_detail(self):
        copd = self.db.guidance_disease_detail('copd')
        self.assertTrue(copd['requires_pharmacist_confirm'])
        dengue = self.db.guidance_disease_detail('dengue')
        self.assertFalse(dengue['requires_pharmacist_confirm'])
        self.assertIn('NSAID', dengue['do_not_give_urdu'])
        self.assertTrue(dengue['confirmatory_test'])
        with self.assertRaises(PosError):
            self.db.guidance_disease_detail('nahi_hai')

    def test_lab_fever_note_dengue_malaria_typhoid(self):
        for test_id, fid in (('LAB28', 'dengue_fever'), ('LAB27', 'malaria_fever'),
                             ('LAB30', 'typhoid_fever')):
            r = self.db.guidance_lab_evaluate(test_id, value=1,
                                              range_low=0, range_high=0)
            self.assertEqual(r['fever_type_id'], fid, test_id)
            self.assertIn('Bukhar kism note', r['fever_note_urdu'])
            self.assertIn('diagnosis nahi', r['fever_note_urdu'])
        r = self.db.guidance_lab_evaluate('LAB01', value=13,
                                          range_low=12, range_high=16)
        self.assertEqual(r['fever_note_urdu'], '')


class TestHardBlockParity(GuidanceBase):
    """Audit-fix 2026-12-15: hard-block list dono versions mein ek jaisi.
    Firebase: guidance.ts GUIDANCE_HARD_BLOCKS + guidance.test.ts."""
    EXPECTED = (
        'aspirin_under_16', 'codeine_under_18', 'tramadol_under_18',
        'honey_under_12_months', 'ibuprofen_under_5kg',
        'domperidone_under_35kg', 'nsaid_in_pregnancy',
        'nsaid_aspirin_dengue_suspected', 'paracetamol_heat_stroke',
        'duplicate_generic_cart',
    )

    def test_list_parity(self):
        self.assertEqual(self.db.GUIDANCE_HARD_BLOCKS, self.EXPECTED)

    def test_hard_block_cases(self):
        hb = self.db._guidance_hard_block
        self.assertIn('Aspirin', hb('Aspirin', 120, 30, False, False))
        self.assertIn('Aspirin', hb('Acetylsalicylic Acid', 120, 30, False, False))
        self.assertIsNone(hb('Aspirin', 360, 70, False, False))
        self.assertIn('Codeine', hb('Codeine', 180, 50, False, False))
        self.assertIn('Tramadol', hb('Tramadol', 180, 50, False, False))
        self.assertIn('Shehad', hb('Honey (shehad)', 6, 7, False, False))
        self.assertIn('5kg', hb('Ibuprofen', 24, 4, False, False))
        self.assertIsNone(hb('Ibuprofen', 24, 0, False, False))  # wazan darj nahi
        self.assertIn('35kg', hb('Domperidone', 360, 30, False, False))
        self.assertIn('Hamal', hb('Diclofenac gel (topical)', 360, 60, True, False))
        self.assertIn('Hamal', hb('Celecoxib', 360, 60, True, False))
        self.assertIn('Dengue', hb('Naproxen', 360, 70, False, True))
        self.assertIsNone(hb('Paracetamol', 360, 70, True, True))

    def test_evaluate_pregnant_ibuprofen_blocked(self):
        r = self.db.guidance_evaluate('fever', age_months=360, weight_kg=60,
                                      pregnant=True)
        blocked = {b['generic']: b for b in r['blocked']}
        self.assertIn('Ibuprofen', blocked)
        self.assertTrue(blocked['Ibuprofen']['hard_block'])
        self.assertIn('Paracetamol', [o['generic'] for o in r['options']])

    def test_evaluate_dengue_ibuprofen_blocked(self):
        r = self.db.guidance_evaluate('fever', age_months=360, weight_kg=70,
                                      dengue_suspected=True)
        self.assertIn('Ibuprofen', [b['generic'] for b in r['blocked']])
        self.assertIn('Paracetamol', [o['generic'] for o in r['options']])

    def test_evaluate_domperidone_weight_blocked(self):
        r = self.db.guidance_evaluate('vomiting', age_months=360, weight_kg=30)
        self.assertIn('Domperidone', [b['generic'] for b in r['blocked']])


if __name__ == '__main__':
    unittest.main()
