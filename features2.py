"""GoliPOS upgrade 2026-12-15 (hissa 2) — naye features, alag file mein.

Doosri teams (surgical items, licence, naam) ke saath takrao kam rakhne ke
liye saara naya core kaam is file mein hai; core.py ke aakhir mein sirf
attach_features2() ki ek line hai. Purani DB mehfooz: sirf nayi tables
banti hain (CREATE TABLE IF NOT EXISTS), maujooda data nahi chheda jata.

Features:
1. Customer loyalty points — bill par points (customer chuna ho to),
   redeem par khata credit. Rate Settings se (default: Rs 100 = 1 point,
   1 point = Rs 1, kam az kam 100 points redeem).
2. Supplier payment schedule — kis supplier ko kab kitna dena hai,
   overdue/qareeb yaad dihani. Adaigi par khata credit (choice ke saath).
3. Staff attendance — roz hazri (present/absent/leave/half), mahina khulasa.
4. Roz cash milan — drawer gin kar expected se farq (variance) report.
5. Expiry discount tajweez — qareeb expiry par discount % tajweez,
   laagat (cost) se neeche nahi; sirf tajweez hai, qeemat khud nahi badalti.
6. Charts data — zyada bikne wali dawaaiyan + mahina munafa (12 mah).
7. Bill QR dukaan maloomat — maujooda pure-Python QR encoder reuse.
"""
import json, math
from datetime import date, datetime, timedelta

TABLES = """
CREATE TABLE IF NOT EXISTS loyalty_redemptions(id INTEGER PRIMARY KEY,
  customer_id INTEGER, points INTEGER, value_rs REAL, staff_id INTEGER,
  created_at TEXT, note TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS supplier_schedule(id INTEGER PRIMARY KEY,
  supplier_id INTEGER, due_date TEXT, amount REAL, note TEXT DEFAULT '',
  status TEXT DEFAULT 'pending', paid_at TEXT DEFAULT '',
  paid_amount REAL DEFAULT 0, staff_id INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS staff_attendance(id INTEGER PRIMARY KEY,
  staff_id INTEGER, att_date TEXT, status TEXT DEFAULT 'present',
  in_time TEXT DEFAULT '', out_time TEXT DEFAULT '', note TEXT DEFAULT '',
  marked_by INTEGER, created_at TEXT, UNIQUE(staff_id, att_date));
CREATE TABLE IF NOT EXISTS cash_counts(id INTEGER PRIMARY KEY,
  count_date TEXT, opening_cash REAL DEFAULT 0, expected_cash REAL,
  counted_cash REAL, variance REAL, denominations_json TEXT DEFAULT '{}',
  note TEXT DEFAULT '', staff_id INTEGER, created_at TEXT);
"""

DENOMINATIONS = (5000, 1000, 500, 100, 50, 20, 10, 5, 2, 1)
ATT_STATUSES = ('present', 'absent', 'leave', 'half')


def attach_features2(cls, pos_error, num, qr_svg):
    """PharmacyDB par naye methods lagao (core.py ke aakhir se bulaya jata hai)."""

    def _f2_ensure(self):
        if getattr(self, '_f2_ready', False):
            return
        with self.lock:
            self.conn.executescript(TABLES)
            self.conn.commit()
        self._f2_ready = True

    # ---------------- 1. Loyalty points ----------------
    def loyalty_config(self):
        return {
            'enabled': self._bool_setting('loyalty_enabled', True),
            'rs_per_point': max(1.0, num(self.get_setting(
                'loyalty_rs_per_point', '100'), 100) or 100),
            'point_value_rs': max(0.0, num(self.get_setting(
                'loyalty_point_value_rs', '1'), 1)),
            'min_redeem': max(1, int(num(self.get_setting(
                'loyalty_min_redeem', '100'), 100) or 100)),
        }

    def loyalty_balance(self, customer_id):
        """Points sale history se gine jate hain (purane bill bhi shamil),
        return par points wapas katte hain, redeem alag table mein hai."""
        self._f2_ensure()
        cfg = self.loyalty_config()
        rate = cfg['rs_per_point']
        earned = 0
        for r in self.q("SELECT total FROM sales WHERE customer_id=?",
                        (customer_id,)):
            earned += int(math.floor(max(r['total'] or 0, 0) / rate))
        returned = 0
        for r in self.q(
                """SELECT r.refund_total FROM sale_returns r
                   JOIN sales s ON s.id=r.sale_id WHERE s.customer_id=?""",
                (customer_id,)):
            returned += int(math.floor(max(r['refund_total'] or 0, 0) / rate))
        redeemed = self.one(
            "SELECT COALESCE(SUM(points),0) p FROM loyalty_redemptions "
            "WHERE customer_id=?", (customer_id,))['p']
        balance = earned - returned - int(redeemed)
        return {'customer_id': int(customer_id), 'earned': earned,
                'returned_points': returned, 'redeemed': int(redeemed),
                'balance': balance,
                'value_rs': round(max(balance, 0) * cfg['point_value_rs'], 2),
                'config': cfg}

    def loyalty_list(self):
        self._f2_ensure()
        out = []
        for c in self.parties('customer'):
            bal = self.loyalty_balance(c['id'])
            last = self.one(
                "SELECT MAX(date(created_at)) d, COUNT(*) n FROM sales "
                "WHERE customer_id=?", (c['id'],))
            out.append({**c, 'khata_balance': c['balance'],
                        **{k: bal[k] for k in
                                ('earned', 'returned_points', 'redeemed',
                                 'balance', 'value_rs')},
                        'bills': last['n'], 'last_sale': last['d'] or ''})
        out.sort(key=lambda r: -r['balance'])
        return {'config': self.loyalty_config(), 'customers': out,
                'total_points_out': sum(max(r['balance'], 0) for r in out)}

    def loyalty_redeem(self, customer_id, points, staff_id=None):
        self._f2_ensure()
        cfg = self.loyalty_config()
        if not cfg['enabled']:
            raise pos_error('loyalty_disabled')
        cust = self.one("SELECT * FROM customers WHERE id=?", (customer_id,))
        if not cust:
            raise pos_error('customer_not_found')
        points = int(num(points))
        if points < cfg['min_redeem']:
            raise pos_error('loyalty_min_redeem')
        bal = self.loyalty_balance(customer_id)
        if points > bal['balance']:
            raise pos_error('loyalty_points_kam')
        value = round(points * cfg['point_value_rs'], 2)
        with self.lock:
            self.conn.execute(
                "INSERT INTO loyalty_redemptions(customer_id,points,value_rs,"
                "staff_id,created_at,note) VALUES(?,?,?,?,?,?)",
                (customer_id, points, value, staff_id,
                 datetime.now().isoformat(timespec='seconds'),
                 'Loyalty points redeem'))
            # Khata credit: udhaar kam hoga; udhaar na ho to advance (minus
            # balance) ban jata hai jo agle bill mein kaam aayega.
            self._khata('customer', customer_id, 'credit', value,
                        f'Loyalty points redeem ({points} points)',
                        'LOYALTY')
            self.audit(staff_id, 'loyalty_redeem',
                       f"customer={customer_id} points={points} rs={value}")
            self.conn.commit()
        return {'ok': True, 'points': points, 'value_rs': value,
                'balance_after': self.loyalty_balance(customer_id)['balance'],
                'khata_balance': self.khata_balance('customer', customer_id)}

    # ---------------- 2. Supplier payment schedule ----------------
    def supplier_schedule_list(self, today=None):
        self._f2_ensure()
        today_d = self._as_day(today)
        rows = self.q(
            """SELECT ss.*, s.name AS supplier_name, s.phone AS supplier_phone
               FROM supplier_schedule ss
               LEFT JOIN suppliers s ON s.id=ss.supplier_id
               ORDER BY CASE ss.status WHEN 'pending' THEN 0 ELSE 1 END,
                        ss.due_date, ss.id""")
        for r in rows:
            try:
                r['days_left'] = (date.fromisoformat(r['due_date'])
                                  - today_d).days
            except Exception:
                r['days_left'] = 0
            if r['status'] != 'pending':
                r['bucket'] = 'paid'
            elif r['days_left'] < 0:
                r['bucket'] = 'overdue'
            elif r['days_left'] == 0:
                r['bucket'] = 'today'
            elif r['days_left'] <= 7:
                r['bucket'] = 'week'
            else:
                r['bucket'] = 'later'
            r['supplier_balance'] = self.khata_balance(
                'supplier', r['supplier_id']) if r['supplier_id'] else 0
        pending = [r for r in rows if r['status'] == 'pending']
        return {'today': today_d.isoformat(), 'rows': rows,
                'suppliers': self.parties('supplier'),
                'pending_total': round(sum(r['amount'] for r in pending), 2),
                'overdue_total': round(sum(
                    r['amount'] for r in pending
                    if r['bucket'] == 'overdue'), 2),
                'due_week_total': round(sum(
                    r['amount'] for r in pending
                    if r['bucket'] in ('overdue', 'today', 'week')), 2)}

    def supplier_schedule_add(self, supplier_id, due_date, amount, note='',
                              staff_id=None):
        self._f2_ensure()
        supp = self.one("SELECT * FROM suppliers WHERE id=?", (supplier_id,))
        if not supp:
            raise pos_error('supplier_not_found')
        try:
            due = date.fromisoformat(str(due_date)[:10]).isoformat()
        except Exception:
            raise pos_error('schedule_date_invalid')
        amount = round(num(amount), 2)
        if amount <= 0:
            raise pos_error('amount_zero')
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO supplier_schedule(supplier_id,due_date,amount,"
                "note,status,staff_id,created_at) VALUES(?,?,?,?,'pending',?,?)",
                (supplier_id, due, amount, str(note or '')[:300], staff_id,
                 datetime.now().isoformat(timespec='seconds')))
            self.audit(staff_id, 'supplier_schedule_add',
                       f"supplier={supplier_id} due={due} rs={amount}")
            self.conn.commit()
            return {'id': cur.lastrowid}

    def supplier_schedule_pay(self, schedule_id, paid_amount=None,
                              record_khata=True, staff_id=None):
        self._f2_ensure()
        row = self.one("SELECT * FROM supplier_schedule WHERE id=?",
                       (schedule_id,))
        if not row:
            raise pos_error('schedule_not_found')
        if row['status'] != 'pending':
            raise pos_error('schedule_already_paid')
        paid = round(num(paid_amount, row['amount'])
                     if paid_amount not in (None, '') else row['amount'], 2)
        if paid <= 0:
            raise pos_error('amount_zero')
        with self.lock:
            self.conn.execute(
                "UPDATE supplier_schedule SET status='paid', paid_at=?, "
                "paid_amount=? WHERE id=?",
                (datetime.now().isoformat(timespec='seconds'), paid,
                 schedule_id))
            if record_khata:
                self._khata('supplier', row['supplier_id'], 'credit', paid,
                            'Supplier payment (schedule)', f"SCHED-{schedule_id}")
            self.audit(staff_id, 'supplier_schedule_pay',
                       f"id={schedule_id} rs={paid} khata={bool(record_khata)}")
            self.conn.commit()
        return {'ok': True, 'paid_amount': paid,
                'supplier_balance': self.khata_balance(
                    'supplier', row['supplier_id'])}

    def supplier_schedule_delete(self, schedule_id, staff_id=None):
        self._f2_ensure()
        row = self.one("SELECT * FROM supplier_schedule WHERE id=?",
                       (schedule_id,))
        if not row:
            raise pos_error('schedule_not_found')
        if row['status'] != 'pending':
            raise pos_error('schedule_already_paid')
        with self.lock:
            self.conn.execute("DELETE FROM supplier_schedule WHERE id=?",
                              (schedule_id,))
            self.audit(staff_id, 'supplier_schedule_delete',
                       f"id={schedule_id}")
            self.conn.commit()
        return {'ok': True}

    # ---------------- 3. Staff attendance ----------------
    def attendance_list(self, month=None):
        self._f2_ensure()
        month = str(month or date.today().isoformat()[:7])[:7]
        try:
            y, m = int(month[:4]), int(month[5:7])
            date(y, m, 1)
        except Exception:
            raise pos_error('attendance_month_invalid')
        staff = self.q("SELECT id,name,role,demo FROM staff WHERE active=1 "
                       "ORDER BY name")
        entries = self.q(
            "SELECT * FROM staff_attendance WHERE substr(att_date,1,7)=? "
            "ORDER BY att_date DESC, staff_id", (month,))
        summary = []
        for s in staff:
            mine = [e for e in entries if e['staff_id'] == s['id']]
            counts = {st: sum(1 for e in mine if e['status'] == st)
                      for st in ATT_STATUSES}
            summary.append({**s, **counts, 'marked_days': len(mine)})
        return {'month': month, 'today': date.today().isoformat(),
                'staff': staff, 'entries': entries, 'summary': summary}

    def attendance_mark(self, staff_id, att_date, status='present',
                        in_time='', out_time='', note='', marked_by=None):
        self._f2_ensure()
        if status not in ATT_STATUSES:
            raise pos_error('attendance_status_invalid')
        try:
            day = date.fromisoformat(str(att_date)[:10])
        except Exception:
            raise pos_error('attendance_date_invalid')
        if day > date.today():
            raise pos_error('attendance_future')
        person = self.one("SELECT * FROM staff WHERE id=? AND active=1",
                          (staff_id,))
        if not person:
            raise pos_error('staff_not_found')
        with self.lock:
            self.conn.execute(
                """INSERT INTO staff_attendance(staff_id,att_date,status,
                     in_time,out_time,note,marked_by,created_at)
                   VALUES(?,?,?,?,?,?,?,?)
                   ON CONFLICT(staff_id,att_date) DO UPDATE SET
                     status=excluded.status, in_time=excluded.in_time,
                     out_time=excluded.out_time, note=excluded.note,
                     marked_by=excluded.marked_by""",
                (staff_id, day.isoformat(), status,
                 str(in_time or '')[:5], str(out_time or '')[:5],
                 str(note or '')[:300], marked_by,
                 datetime.now().isoformat(timespec='seconds')))
            self.audit(marked_by, 'attendance_mark',
                       f"staff={staff_id} date={day} status={status}")
            self.conn.commit()
        return {'ok': True, 'staff_id': int(staff_id),
                'att_date': day.isoformat(), 'status': status}

    # ---------------- 4. Roz cash milan (variance) ----------------
    def cash_count_preview(self, day=None):
        day_d = self._as_day(day)
        summary = self.day_summary(day_d.isoformat())
        return {'date': day_d.isoformat(),
                'cash_expected': summary['cash_expected'],
                'cash_received': summary['cash_received'],
                'udhaar_collected': summary['udhaar_collected'],
                'supplier_paid': summary['supplier_paid'],
                'sales_total': summary['sales_total'],
                'sales_count': summary['sales_count'],
                'denominations': list(DENOMINATIONS)}

    def cash_count_save(self, day=None, counted_cash=None, opening_cash=0,
                        denominations=None, note='', staff_id=None):
        self._f2_ensure()
        day_d = self._as_day(day)
        opening = round(num(opening_cash), 2)
        if opening < 0:
            raise pos_error('amount_zero')
        denoms = {}
        if denominations:
            for k, v in dict(denominations).items():
                d = int(num(k))
                n = int(num(v))
                if d in DENOMINATIONS and n > 0:
                    denoms[str(d)] = n
            counted = round(sum(int(d) * n for d, n in denoms.items()), 2)
        else:
            counted = round(num(counted_cash, -1), 2)
            if counted < 0:
                raise pos_error('cash_counted_required')
        expected = round(opening
                         + self.day_summary(day_d.isoformat())['cash_expected'],
                         2)
        variance = round(counted - expected, 2)
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO cash_counts(count_date,opening_cash,"
                "expected_cash,counted_cash,variance,denominations_json,"
                "note,staff_id,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (day_d.isoformat(), opening, expected, counted, variance,
                 json.dumps(denoms), str(note or '')[:300], staff_id,
                 datetime.now().isoformat(timespec='seconds')))
            self.audit(staff_id, 'cash_count',
                       f"date={day_d} expected={expected} counted={counted} "
                       f"farq={variance}")
            self.conn.commit()
            cid = cur.lastrowid
        return {'id': cid, 'date': day_d.isoformat(), 'opening_cash': opening,
                'expected_cash': expected, 'counted_cash': counted,
                'variance': variance,
                'status': ('theek' if variance == 0
                           else 'zyada' if variance > 0 else 'kam')}

    def cash_count_list(self, limit=30):
        self._f2_ensure()
        rows = self.q(
            """SELECT cc.*, st.name AS staff_name FROM cash_counts cc
               LEFT JOIN staff st ON st.id=cc.staff_id
               ORDER BY cc.id DESC LIMIT ?""", (int(limit),))
        for r in rows:
            try:
                r['denominations'] = json.loads(
                    r.pop('denominations_json') or '{}')
            except Exception:
                r['denominations'] = {}
        return {'rows': rows,
                'total_variance': round(sum(r['variance'] for r in rows), 2),
                'farq_wale_din': sum(1 for r in rows if r['variance'] != 0)}

    # ---------------- 5. Expiry discount tajweez ----------------
    def expiry_discount_suggestions(self, within_days=90, today=None):
        today_d = self._as_day(today)
        within = max(1, min(365, int(num(within_days, 90) or 90)))
        until = (today_d + timedelta(days=within)).isoformat()
        rows = self.q(
            """SELECT b.id AS batch_id, b.batch_no, b.expiry_date,
                      b.qty_units, b.cost_per_unit, m.id AS medicine_id,
                      m.brand, m.generic, m.strength, m.unit_name,
                      m.pack_units, m.sale_price_pack, m.demo
               FROM batches b JOIN medicines m ON m.id=b.medicine_id
               WHERE b.qty_units>0 AND b.expiry_date>=? AND b.expiry_date<=?
               ORDER BY b.expiry_date, m.brand""",
            (today_d.isoformat(), until))
        sold30 = {r['medicine_id']: r['q'] for r in self.q(
            """SELECT si.medicine_id, SUM(si.qty_units) q FROM sale_items si
               JOIN sales s ON s.id=si.sale_id
               WHERE date(s.created_at)>=date(?, '-30 days')
               GROUP BY si.medicine_id""", (today_d.isoformat(),))}
        out = []
        for r in rows:
            days_left = (date.fromisoformat(r['expiry_date'])
                         - today_d).days
            unit_price = (r['sale_price_pack'] / r['pack_units']
                          if r['pack_units'] else 0)
            cost = r['cost_per_unit'] or 0
            if days_left <= 15:
                tier = 25
            elif days_left <= 30:
                tier = 20
            elif days_left <= 60:
                tier = 10
            else:
                tier = 5
            daily = (sold30.get(r['medicine_id'], 0) or 0) / 30.0
            expected_sell = daily * max(days_left, 0)
            slow = r['qty_units'] > max(expected_sell * 2, 0) and daily >= 0
            if slow and days_left <= 30 and r['qty_units'] > expected_sell:
                tier = min(30, tier + 5)
            # Laagat se neeche tajweez nahi: discounted price >= cost x 1.02
            if unit_price > 0 and cost > 0:
                max_disc = math.floor(
                    (1 - (cost * 1.02) / unit_price) * 100)
            elif unit_price > 0:
                max_disc = tier  # cost maloom nahi, tier hi tajweez
            else:
                max_disc = 0
            suggested = max(0, min(tier, max_disc))
            sugg_price = round(unit_price * (1 - suggested / 100), 4)
            if suggested == 0:
                action = 'claim'      # discount ki gunjaish nahi, claim/return
            elif days_left <= 30:
                action = 'discount_jaldi'
            else:
                action = 'discount'
            out.append({**r, 'days_left': days_left,
                        'unit_price': round(unit_price, 4),
                        'stock_value': round(r['qty_units'] * cost, 2),
                        'sold_30d': sold30.get(r['medicine_id'], 0) or 0,
                        'tier_pct': tier, 'suggested_pct': suggested,
                        'suggested_unit_price': sugg_price,
                        'suggested_pack_price': round(
                            sugg_price * (r['pack_units'] or 1), 2),
                        'action': action})
        return {'today': today_d.isoformat(), 'within_days': within,
                'rows': out,
                'note': 'Sirf tajweez hai — qeemat khud nahi badalti. '
                        'Discount lagane se pehle owner/pharmacist confirm '
                        'karein; expire shuda dawaai discount par bhi '
                        'nahi bikti, us ka claim banta hai.'}

    # ---------------- 6. Charts data ----------------
    def charts_data(self, months=12, top_days=30, today=None):
        today_d = self._as_day(today)
        months = max(1, min(24, int(num(months, 12) or 12)))
        top_days = max(1, min(365, int(num(top_days, 30) or 30)))
        since = (today_d - timedelta(days=top_days - 1)).isoformat()
        top = self.q(
            """SELECT m.id AS medicine_id, m.brand, m.generic, m.strength,
                      SUM(si.qty_units) AS qty,
                      ROUND(SUM(si.line_total),2) AS amount
               FROM sale_items si JOIN sales s ON s.id=si.sale_id
               JOIN medicines m ON m.id=si.medicine_id
               WHERE date(s.created_at)>=?
               GROUP BY si.medicine_id ORDER BY qty DESC LIMIT 10""",
            (since,))
        returned = {r['medicine_id']: r for r in self.q(
            """SELECT ri.medicine_id, SUM(ri.qty_units) q,
                      SUM(ri.line_total) amt FROM sale_return_items ri
               JOIN sale_returns r ON r.id=ri.return_id
               WHERE date(r.created_at)>=? GROUP BY ri.medicine_id""",
            (since,))}
        for t in top:
            ret = returned.get(t['medicine_id'], {})
            t['qty'] = max((t['qty'] or 0) - (ret.get('q') or 0), 0)
            t['amount'] = round((t['amount'] or 0)
                                - (ret.get('amt') or 0), 2)
        top = sorted([t for t in top if t['qty'] > 0],
                     key=lambda x: -x['qty'])
        # Mahina munafa: pichle N mah, khali mah bhi 0 ke saath
        first = date(today_d.year, today_d.month, 1)
        keys = []
        y, m = first.year, first.month
        for _ in range(months):
            keys.append(f"{y:04d}-{m:02d}")
            m -= 1
            if m == 0:
                y, m = y - 1, 12
        keys.reverse()
        sales = {r['ym']: r for r in self.q(
            """SELECT substr(created_at,1,7) ym, COUNT(*) n,
                      COALESCE(SUM(total),0) total FROM sales
               WHERE substr(created_at,1,7)>=? GROUP BY ym""", (keys[0],))}
        costs = {r['ym']: r['c'] for r in self.q(
            """SELECT substr(s.created_at,1,7) ym,
                      COALESCE(SUM(si.qty_units*si.cost_per_unit),0) c
               FROM sale_items si JOIN sales s ON s.id=si.sale_id
               WHERE substr(s.created_at,1,7)>=? GROUP BY ym""", (keys[0],))}
        rets = {r['ym']: r for r in self.q(
            """SELECT substr(created_at,1,7) ym,
                      COALESCE(SUM(refund_total),0) refund
               FROM sale_returns WHERE substr(created_at,1,7)>=?
               GROUP BY ym""", (keys[0],))}
        ret_costs = {r['ym']: r['c'] for r in self.q(
            """SELECT substr(r.created_at,1,7) ym,
                      COALESCE(SUM(ri.qty_units*ri.cost_per_unit),0) c
               FROM sale_return_items ri
               JOIN sale_returns r ON r.id=ri.return_id
               WHERE substr(r.created_at,1,7)>=? GROUP BY ym""", (keys[0],))}
        monthly = []
        for ym in keys:
            s = sales.get(ym, {})
            total = round(s.get('total') or 0, 2)
            cost = round(costs.get(ym) or 0, 2)
            refund = round((rets.get(ym) or {}).get('refund') or 0, 2)
            rcost = round(ret_costs.get(ym) or 0, 2)
            monthly.append({'month': ym, 'bills': s.get('n') or 0,
                            'sales': total, 'cost': cost,
                            'returns': refund,
                            'profit': round(total - cost - refund + rcost, 2)})
        return {'top_days': top_days, 'top_sellers': top,
                'months': months, 'monthly_profit': monthly}

    # ---------------- 7. Bill QR dukaan maloomat ----------------
    def shop_qr_payload(self):
        shop = self.shop_info()
        lines = [shop['name'] or 'Medical Store']
        if shop.get('phone'):
            lines.append('Phone: ' + str(shop['phone']))
        if shop.get('whatsapp'):
            lines.append('WhatsApp: ' + str(shop['whatsapp']))
        if shop.get('address'):
            lines.append(str(shop['address']))
        if shop.get('licence'):
            lines.append('Licence: ' + str(shop['licence']))
        payload = '\n'.join(lines)
        # QR encoder version 1-6 (ECC M) ki hadd ke andar rakho
        return payload[:130]

    def shop_qr_svg(self):
        if not self._bool_setting('bill_qr_enabled', True):
            return ''
        try:
            return qr_svg(self.shop_qr_payload(), scale=5)
        except Exception:
            return ''

    for name, fn in list(locals().items()):
        if callable(fn) and not name.startswith('attach'):
            setattr(cls, name, fn)
    return cls
