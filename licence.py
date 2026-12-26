"""GoliPOS licence — signed code verify (P-256), baghair internet.

Software mein sirf PUBLIC key hai. Code banane wali private key owner ke
paas alag tool mein hai (files/golipos-licence-tool), software mein nahi —
dukaan dar code khud nahi bana sakta, code badle to signature fail.

Policy nizam:
- Trial 30 din muft, expiry se 7 din pehle yaad dihani.
- Expiry ke baad 15 din grace: sab chalta hai.
- Grace ke baad (din 16-60): update/support/cloud band nishan,
  naye bill par naram rok paigham (bill ban sakta hai).
- 60 din baad: naya bill band. Data kabhi band nahi — purana bill,
  khata, report, export, stock dekhna hamesha khula.
- Lifetime: bill kabhi band nahi; update/support pehla saal shamil.
"""
import base64, hashlib
from datetime import date, timedelta

TRIAL_DAYS = 30
REMINDER_DAYS = 7
GRACE_DAYS = 15
SOFT_BLOCK_DAYS = 60


# P-256 public key (private key owner tool mein, yahan nahi)
_P = 0xffffffff00000001000000000000000000000000ffffffffffffffffffffffff
_A = _P - 3
_GX = 0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296
_GY = 0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5
_N = 0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551
_PUB = (0x918ba97e3ce140c20b7a290781a043a7999c6fe379c12f80d30079a1525605b8,
        0xee127c2837fcfb740944060e51c058eac13fd73678a23175d3a3375c3defe8b3)
_PLAN = {'M': 'monthly', 'Y': 'yearly', 'L': 'lifetime'}


def _add(p1, p2):
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2 and (y1 + y2) % _P == 0:
        return None
    if p1 == p2:
        m = (3 * x1 * x1 + _A) * pow(2 * y1, -1, _P) % _P
    else:
        m = (y2 - y1) * pow(x2 - x1, -1, _P) % _P
    x = (m * m - x1 - x2) % _P
    return x, (m * (x1 - x) - y1) % _P


def _mul(k, point):
    result = None
    while k:
        if k & 1:
            result = _add(result, point)
        point = _add(point, point)
        k >>= 1
    return result


def _verify(payload: bytes, signature: bytes) -> bool:
    if len(signature) != 64:
        return False
    r = int.from_bytes(signature[:32], 'big')
    s = int.from_bytes(signature[32:], 'big')
    if not (1 <= r < _N and 1 <= s < _N):
        return False
    z = int.from_bytes(hashlib.sha256(payload).digest(), 'big')
    w = pow(s, -1, _N)
    point = _add(_mul(z * w % _N, (_GX, _GY)), _mul(r * w % _N, _PUB))
    return point is not None and point[0] % _N == r


def parse_code(code):
    """Code check karke maloomat do, ghalat code par None.

    Format: GOLI-XXXXX-... (base32: 1 byte lambai + payload + 64 byte signature)
    Payload: GP1|plan|expiry/LIFE|shop_code|serial|support_until
    """
    text = ''.join(str(code or '').upper().split()).replace('-', '')
    if text.startswith('GOLI'):
        text = text[4:]
    if not text:
        return None
    try:
        raw = base64.b32decode(text + '=' * (-len(text) % 8))
    except Exception:
        return None
    if len(raw) < 1 + 64:
        return None
    size = raw[0]
    payload, signature = raw[1:1 + size], raw[1 + size:]
    if len(payload) != size or not _verify(payload, signature):
        return None
    parts = payload.decode('utf-8', 'replace').split('|')
    if len(parts) != 6 or parts[0] != 'GP1' or parts[1] not in _PLAN:
        return None
    _, plan_code, expiry, shop_code, serial, support_until = parts
    plan = _PLAN[plan_code]
    if plan == 'lifetime':
        if expiry != 'LIFE':
            return None
        expiry = ''
    else:
        try:
            date.fromisoformat(expiry)
        except ValueError:
            return None
    try:
        date.fromisoformat(support_until)
    except ValueError:
        return None
    return {'plan': plan, 'expires_at': expiry, 'shop_code': shop_code,
            'serial': serial, 'support_until': support_until}


def licence_status(plan, expires_at, support_until, trial_started_at, today,
                   last_seen_at=''):
    """Status hisaab. today/last_seen date objects.

    Tareekh peeche karna pakda jata hai: effective tareekh kabhi last_seen
    se peeche nahi jati, clock_warning nishan lag jata hai.
    """
    clock_warning = bool(last_seen_at and today < last_seen_at)
    effective = max(today, last_seen_at) if last_seen_at else today
    if plan == 'lifetime':
        support_active = bool(support_until and effective <= support_until)
        return {'plan': 'lifetime', 'phase': 'lifetime', 'expires_at': '',
                'support_until': support_until.isoformat() if support_until else '',
                'days_remaining': None, 'reminder': False, 'can_sell': True,
                'soft_warning': False, 'updates_active': support_active,
                'support_active': support_active, 'cloud_active': support_active,
                'clock_warning': clock_warning,
                'effective_date': effective.isoformat()}
    if plan in ('monthly', 'yearly') and expires_at:
        expiry = expires_at
        shown_plan = plan
    else:
        shown_plan = 'trial'
        start = trial_started_at or effective
        expiry = start + timedelta(days=TRIAL_DAYS)
    days_remaining = (expiry - effective).days
    if days_remaining >= 0:
        phase, can_sell, soft, entitlements = 'active', True, False, True
    elif days_remaining >= -GRACE_DAYS:
        phase, can_sell, soft, entitlements = 'grace', True, False, True
    elif days_remaining >= -SOFT_BLOCK_DAYS:
        phase, can_sell, soft, entitlements = 'soft-block', True, True, False
    else:
        phase, can_sell, soft, entitlements = 'blocked', False, False, False
    return {'plan': shown_plan, 'phase': phase,
            'expires_at': expiry.isoformat(),
            'support_until': (support_until or expiry).isoformat(),
            'days_remaining': days_remaining,
            'reminder': 0 <= days_remaining <= REMINDER_DAYS,
            'can_sell': can_sell, 'soft_warning': soft,
            'updates_active': entitlements, 'support_active': entitlements,
            'cloud_active': entitlements, 'clock_warning': clock_warning,
            'effective_date': effective.isoformat()}


# ------------------------------------------------------------------
# Trial nishan (marker) — data folder ke BAHIR, user folder mein.
# Audit-fix 2026-12-15: pehle trial start sirf DB settings mein tha, is
# liye data folder saaf karke fresh install par trial dobara shuru ho
# jata tha. Ab trial start + last-seen + shop code user ke apne folder
# (Windows: %APPDATA%\\GoliPOS aur %LOCALAPPDATA%\\GoliPOS; Linux:
# ~/.local/share/golipos aur ~/.config/golipos) mein bhi likha jata hai,
# taake reinstall par purana trial pehchana jaye aur Shop Code wohi
# rahe (paid code dobara lag sakay).
#
# SACH HADD (yeh online activation nahi hai): jo shakhs computer ka
# malik hai woh marker file delete/edit kar sakta hai, doosra Windows
# user bana sakta hai, doosra computer/VM istemal kar sakta hai, ya
# Windows dobara install kar sakta hai — in sab par trial dobara shuru
# ho sakta hai. Checksum sirf aam edit pakarta hai, jaan boojh kar
# badalne wale ko nahi rokta. Sakht rok chahiye to online activation
# lagega (abhi nahi hai). Marker mein koi zaati maloomat nahi — sirf
# tareekhein aur shop code.
import json as _json
import os as _os

_MARKER_FILE = 'trial-marker.json'


def trial_marker_dirs():
    """Marker folders (data folder se bahir). GOLIPOS_TRIAL_MARKER_DIR
    set ho to sirf wohi (tests/portable jaanch ke liye)."""
    override = _os.environ.get('GOLIPOS_TRIAL_MARKER_DIR', '').strip()
    if override:
        return [override]
    dirs = []
    appdata = _os.environ.get('APPDATA', '').strip()
    localappdata = _os.environ.get('LOCALAPPDATA', '').strip()
    if appdata:
        dirs.append(_os.path.join(appdata, 'GoliPOS'))
    if localappdata:
        dirs.append(_os.path.join(localappdata, 'GoliPOS'))
    if not dirs:
        home = _os.path.expanduser('~')
        xdg = _os.environ.get('XDG_DATA_HOME', '').strip() or _os.path.join(
            home, '.local', 'share')
        dirs.append(_os.path.join(xdg, 'golipos'))
        dirs.append(_os.path.join(home, '.config', 'golipos'))
    seen, out = set(), []
    for d in dirs:
        if d not in seen:
            seen.add(d)
            out.append(d)
    return out


def _marker_checksum(trial_started_at, last_seen_at, shop_code):
    raw = f'golipos-trial|{trial_started_at}|{last_seen_at}|{shop_code}'
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]


def read_trial_marker():
    """Tamam marker folders parho: sab se purana trial, sab se naya
    last-seen. Checksum ghalat wali file nazar-andaz (edit shuda)."""
    trial = last_seen = None
    shop_code = ''
    for folder in trial_marker_dirs():
        try:
            with open(_os.path.join(folder, _MARKER_FILE),
                      encoding='utf-8') as fh:
                data = _json.load(fh)
        except Exception:
            continue
        t = str(data.get('trial_started_at') or '')
        seen = str(data.get('last_seen_at') or '')
        code = str(data.get('shop_code') or '')
        if data.get('checksum') != _marker_checksum(t, seen, code):
            continue
        try:
            t_date = date.fromisoformat(t) if t else None
            seen_date = date.fromisoformat(seen) if seen else None
        except ValueError:
            continue
        if t_date and (trial is None or t_date < trial):
            trial = t_date
        if seen_date and (last_seen is None or seen_date > last_seen):
            last_seen = seen_date
        if code and not shop_code:
            shop_code = code
    return {'trial_started_at': trial, 'last_seen_at': last_seen,
            'shop_code': shop_code}


def write_trial_marker(trial_started_at, last_seen_at, shop_code):
    """Marker tamam folders mein likho (best-effort). Kitni jagah likha
    gaya woh gintee wapas — 0 matlab user folder band/permission nahi,
    trial phir sirf DB par hai (purani hadd)."""
    t = trial_started_at.isoformat() if trial_started_at else ''
    seen = last_seen_at.isoformat() if last_seen_at else ''
    payload = {'trial_started_at': t, 'last_seen_at': seen,
               'shop_code': shop_code or '',
               'checksum': _marker_checksum(t, seen, shop_code or '')}
    written = 0
    for folder in trial_marker_dirs():
        try:
            _os.makedirs(folder, exist_ok=True)
            tmp = _os.path.join(folder, _MARKER_FILE + '.tmp')
            with open(tmp, 'w', encoding='utf-8') as fh:
                _json.dump(payload, fh)
            _os.replace(tmp, _os.path.join(folder, _MARKER_FILE))
            written += 1
        except Exception:
            continue
    return written
