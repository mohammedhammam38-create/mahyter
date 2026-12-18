/***** عدّل هذه السطور فقط *****/
const ADMIN_PIN   = 'CHANGE';  // كلمة سر المدير (6 خانات على الأقل)
const KEEPER_PIN  = 'CHANGE';  // كلمة سر أمين المخزن (6 خانات على الأقل)
const ADMIN_EMAIL = '';        // إيميل المدير لتصله الإشعارات
const KEEPER_EMAIL = '';       // إيميل أمين المخزن ليصله قرار المدير
/*******************************/

const UNITS = ['كجم', 'قطعة', 'علبة', 'كرتونة'];
const SHEETS = {
  products:   ['id', 'name', 'deleted'],
  warehouses: ['id', 'name', 'main', 'deleted'],
  stock:      ['wid', 'pid', 'unit', 'qty'],
  entries:    ['id', 'wid', 'pid', 'name', 'unit', 'type', 'qty', 'at', 'ref'],
  requests:   ['id', 'at', 'status', 'decidedAt', 'reason', 'kind', 'wid', 'towid', 'lines']
};
const TEXT_COLS = ['id', 'wid', 'pid', 'name', 'unit', 'type', 'status', 'reason', 'kind', 'towid', 'ref', 'lines'];
const MAIN_ID = 'wmain';

function doGet() {
  return HtmlService.createHtmlOutputFromFile('Index')
    .setTitle('مخازن مايتر')
    .addMetaTag('viewport', 'width=device-width, initial-scale=1');
}

/** الشيت المربوط، وإن لم يوجد ننشئ واحداً ونحفظ رقمه */
function ss_() {
  const bound = SpreadsheetApp.getActiveSpreadsheet();
  if (bound) return bound;
  const props = PropertiesService.getScriptProperties();
  const id = props.getProperty('SHEET_ID');
  if (id) return SpreadsheetApp.openById(id);
  const created = SpreadsheetApp.create('بيانات المخزن');
  props.setProperty('SHEET_ID', created.getId());
  return created;
}

/** شغّل هذه الدالة مرة واحدة بعد لصق الكود: تنشئ الجداول وتنقل بياناتك القديمة */
function setup() {
  const ss = ss_();
  const oldSheet = ss.getSheetByName('products');
  let legacy = null;
  if (oldSheet && oldSheet.getLastRow() >= 1 && oldSheet.getDataRange().getValues()[0][2] === 'unit') {
    const get = n => {
      const sh = ss.getSheetByName(n);
      return sh && sh.getLastRow() > 1 ? sh.getDataRange().getValues().slice(1).filter(r => r[0] !== '') : [];
    };
    legacy = { P: get('products'), E: get('entries'), R: get('requests') };
    ['products', 'entries', 'requests'].forEach(n => ss.getSheetByName(n).clear());
  }
  for (const n in SHEETS) {
    const sh = ss.getSheetByName(n) || ss.insertSheet(n);
    if (sh.getLastRow() === 0) {
      sh.getRange(1, 1, 1, SHEETS[n].length).setValues([SHEETS[n]]).setFontWeight('bold');
      sh.setFrozenRows(1);
    }
  }
  const db = { products: [], warehouses: read_('warehouses'), stock: [], entries: [], requests: [] };
  if (!db.warehouses.length) db.warehouses.push({ id: MAIN_ID, name: 'المخزن الماستر', main: true, deleted: false });
  write_('warehouses', db.warehouses);
  if (legacy) {
    const ms = v => v instanceof Date ? v.getTime() : v;
    legacy.P.forEach(r => {
      db.products.push({ id: String(r[0]), name: String(r[1]), deleted: r[4] === true });
      if (Number(r[3])) db.stock.push({ wid: MAIN_ID, pid: String(r[0]), unit: String(r[2]), qty: Number(r[3]) });
    });
    legacy.E.forEach(r => db.entries.push({ id: String(r[0]), wid: MAIN_ID, pid: String(r[1]), name: String(r[2]), unit: String(r[3]), type: String(r[4]), qty: Number(r[5]), at: ms(r[6]), ref: '' }));
    legacy.R.forEach(r => db.requests.push({ id: String(r[0]), at: ms(r[1]), status: String(r[2]), decidedAt: ms(r[3]), reason: r[4], kind: 'out', wid: MAIN_ID, towid: '', lines: JSON.parse(r[5]) }));
    ['products', 'stock', 'entries', 'requests'].forEach(n => write_(n, db[n]));
  }
  MailApp.getRemainingDailyQuota(); // لطلب صلاحية الإيميل
}

/* ---------- التخزين ---------- */
function read_(name) {
  const sh = ss_().getSheetByName(name);
  const cols = SHEETS[name];
  if (!sh) throw new Error('شغّل دالة setup من المحرر أولاً');
  const rows = sh.getDataRange().getValues();
  if (rows.length && rows[0].slice(0, cols.length).join() !== cols.join()) throw new Error('شغّل دالة setup من المحرر لتحديث الجداول');
  return rows.slice(1).filter(r => r[0] !== '').map(r => {
    const o = {};
    cols.forEach((c, i) => {
      let v = r[i];
      if (v instanceof Date) v = v.getTime();
      if (TEXT_COLS.indexOf(c) >= 0 && v !== '') v = String(v);
      o[c] = v;
    });
    if (name === 'requests') o.lines = JSON.parse(o.lines);
    if (name === 'products' || name === 'warehouses') { o.deleted = o.deleted === true || o.deleted === 'TRUE'; }
    if (name === 'warehouses') o.main = o.main === true || o.main === 'TRUE';
    return o;
  });
}
function write_(name, list) {
  const sh = ss_().getSheetByName(name);
  const cols = SHEETS[name];
  const rows = list.map(o => cols.map(c => {
    let v = o[c];
    if (c === 'lines') v = JSON.stringify(v);
    if ((c === 'at' || c === 'decidedAt') && v) return new Date(v);
    if (v === undefined || v === '') return '';
    return typeof v === 'string' ? "'" + v : v; // يمنع تحويل النص إلى معادلة أو تاريخ
  }));
  const last = sh.getLastRow();
  if (rows.length) sh.getRange(2, 1, rows.length, cols.length).setValues(rows);
  if (last > rows.length + 1) sh.getRange(rows.length + 2, 1, last - rows.length - 1, cols.length).clearContent();
}

/* ---------- الدخول ---------- */
function login(role, pin) {
  const cache = CacheService.getScriptCache();
  const fails = Number(cache.get('fail_' + role) || 0);
  if (fails >= 8) throw new Error('محاولات كثيرة. انتظر 10 دقائق');
  const real = role === 'admin' ? ADMIN_PIN : role === 'keeper' ? KEEPER_PIN : null;
  if (!real || real === 'CHANGE' || real.length < 6) throw new Error('ضع كلمة سر من 6 خانات في ملف Code.gs');
  if (String(pin) !== real) {
    cache.put('fail_' + role, String(fails + 1), 600);
    throw new Error('كلمة السر غير صحيحة');
  }
  cache.remove('fail_' + role);
  const token = Utilities.getUuid();
  cache.put('s_' + token, role, 21600);
  return { token: token, role: role };
}

/* ---------- كل العمليات تمر من هنا، والصلاحيات تُفحص على السيرفر ---------- */
const KEEPER_ACTIONS = ['state', 'submit', 'resend'];
const ADMIN_ACTIONS = ['state', 'approve', 'reject', 'saveProduct', 'removeProduct', 'addQty', 'setQty', 'saveWarehouse', 'removeWarehouse', 'deleteEntry'];

function api(token, action, data) {
  const role = CacheService.getScriptCache().get('s_' + token);
  if (!role) throw new Error('SESSION');
  if ((role === 'admin' ? ADMIN_ACTIONS : KEEPER_ACTIONS).indexOf(action) < 0) throw new Error('غير مسموح');
  data = data || {};
  const lock = LockService.getScriptLock();
  lock.waitLock(20000);
  let mail = null, state;
  try {
    const db = {};
    for (const n in SHEETS) db[n] = read_(n);
    if (action !== 'state') {
      const before = {};
      for (const n in SHEETS) before[n] = JSON.stringify(db[n]);
      mail = ACTIONS[action](db, data);
      for (const n in SHEETS) if (JSON.stringify(db[n]) !== before[n]) write_(n, db[n]);
      SpreadsheetApp.flush();
    }
    state = view_(role, db, data);
  } finally {
    lock.releaseLock();
  }
  if (mail) {
    const to = mail.to === 'admin' ? ADMIN_EMAIL : KEEPER_EMAIL;
    if (to) {
      try {
        MailApp.sendEmail(to, mail.subject, mail.body + '\n\n' + ScriptApp.getService().getUrl());
      } catch (e) { console.warn(e); }
    }
  }
  return state;
}

const r3_ = n => Math.round(n * 1000) / 1000;
const uid_ = () => 'i' + Utilities.getUuid().slice(0, 13).replace(/-/g, '');
const norm_ = s => String(s).toLowerCase().replace(/[ً-ْـ]/g, '').replace(/[أإآ]/g, 'ا').replace(/ى/g, 'ي').replace(/ة/g, 'ه').replace(/\s+/g, ' ').trim();
function qty_(v) {
  const n = Number(v || 0);
  if (!isFinite(n) || n < 0 || n > 1e9) throw new Error('كمية غير صحيحة');
  return r3_(n);
}
function unit_(u) {
  if (UNITS.indexOf(u) < 0) throw new Error('وحدة غير صحيحة');
  return u;
}
function product_(db, id) {
  const p = db.products.find(p => p.id === id && !p.deleted);
  if (!p) throw new Error('المنتج غير موجود');
  return p;
}
function wh_(db, id) {
  const w = db.warehouses.find(w => w.id === id && !w.deleted);
  if (!w) throw new Error('المخزن غير موجود');
  return w;
}
const whName_ = (db, id) => (db.warehouses.find(w => w.id === id) || { name: id }).name;
function line_(db, wid, pid, unit, create) {
  let s = db.stock.find(s => s.wid === wid && s.pid === pid && s.unit === unit);
  if (!s && create) { s = { wid: wid, pid: pid, unit: unit, qty: 0 }; db.stock.push(s); }
  return s;
}
const held_ = (db, wid, pid, unit) => r3_(db.requests
  .filter(r => r.status === 'pending' && r.wid === wid)
  .reduce((sum, r) => sum + r.lines.filter(l => l.pid === pid && l.unit === unit).reduce((a, l) => a + l.qty, 0), 0));
function avail_(db, wid, pid, unit) {
  const s = line_(db, wid, pid, unit, false);
  return s ? r3_(s.qty - held_(db, wid, pid, unit)) : 0;
}
function log_(db, wid, p, unit, type, qty, at, ref) {
  db.entries.push({ id: uid_(), wid: wid, pid: p.id, name: p.name, unit: unit, type: type, qty: qty, at: at || Date.now(), ref: ref || '' });
}
const txt_ = lines => lines.map(l => l.name + ': ' + l.qty + ' ' + l.unit).join('\n');
function head_(db, r) {
  return r.kind === 'transfer' ? 'تحويل من ' + whName_(db, r.wid) + ' إلى ' + whName_(db, r.towid) : 'تسليم (خارج) من ' + whName_(db, r.wid);
}
function checkOut_(db, wid, pid, unit, q) {
  const p = product_(db, pid);
  if (q <= 0) throw new Error('اكتب كمية أكبر من صفر');
  if (avail_(db, wid, pid, unit) < q) throw new Error('الكمية أكبر من المتاح: ' + p.name + ' (' + unit + ')');
  return { pid: p.id, name: p.name, unit: unit, qty: q };
}
function newRequest_(db, kind, wid, towid, lines) {
  const r = { id: uid_(), at: Date.now(), status: 'pending', decidedAt: '', reason: '', kind: kind, wid: wid, towid: towid || '', lines: lines };
  db.requests.push(r);
  return r;
}
function pending_(db, id) {
  const r = db.requests.find(r => r.id === id && r.status === 'pending');
  if (!r) throw new Error('تم التعامل مع هذا الطلب من قبل');
  return r;
}

const ACTIONS = {
  submit(db, d) {
    const mode = d.mode, wid = wh_(db, d.wid).id;
    if (['in', 'out', 'transfer'].indexOf(mode) < 0) throw new Error('نوع غير صحيح');
    if (!d.lines || !d.lines.length) throw new Error('لم تضف أي صنف');
    let towid = '';
    if (mode === 'transfer') {
      towid = wh_(db, d.towid).id;
      if (towid === wid) throw new Error('اختر مخزناً مختلفاً للتحويل');
    }
    const seen = {}, lines = [];
    d.lines.forEach(l => {
      const unit = unit_(l.unit), q = qty_(l.qty), k = l.pid + '|' + unit;
      if (seen[k]) throw new Error('صنف مكرر بنفس الوحدة');
      seen[k] = true;
      if (mode === 'in') {
        const p = product_(db, l.pid);
        if (q <= 0) throw new Error('اكتب كمية أكبر من صفر');
        lines.push({ pid: p.id, name: p.name, unit: unit, qty: q });
      } else lines.push(checkOut_(db, wid, l.pid, unit, q));
    });
    if (mode === 'in') {
      lines.forEach(l => {
        const s = line_(db, wid, l.pid, l.unit, true);
        s.qty = r3_(s.qty + l.qty);
        log_(db, wid, { id: l.pid, name: l.name }, l.unit, 'in', l.qty);
      });
      return { to: 'admin', subject: 'تم تسجيل مرتجع داخل ' + whName_(db, wid), body: 'تم تسجيل كميات داخلة في ' + whName_(db, wid) + ':\n' + txt_(lines) };
    }
    newRequest_(db, mode, wid, towid, lines);
    return { to: 'admin', subject: 'إذن جديد بانتظار موافقتك', body: 'طلب ' + head_(db, { kind: mode, wid: wid, towid: towid }) + ':\n' + txt_(lines) };
  },
  resend(db, d) {
    const old = db.requests.find(r => r.id === d.id && r.status === 'rejected');
    if (!old) throw new Error('لا يمكن إعادة إرسال هذا الطلب');
    wh_(db, old.wid);
    if (old.kind === 'transfer') wh_(db, old.towid);
    const lines = [];
    old.lines.forEach((l, i) => {
      const q = qty_(d.qtys[i]);
      if (q) lines.push(checkOut_(db, old.wid, l.pid, l.unit, q));
    });
    if (!lines.length) throw new Error('لم تدخل أي كمية');
    old.status = 'resent';
    newRequest_(db, old.kind, old.wid, old.towid, lines);
    return { to: 'admin', subject: 'إعادة إرسال إذن', body: 'أعاد أمين المخزن إرسال طلب ' + head_(db, old) + ':\n' + txt_(lines) };
  },
  approve(db, d) {
    const r = pending_(db, d.id), at = Date.now();
    wh_(db, r.wid);
    if (r.kind === 'transfer') wh_(db, r.towid);
    r.lines.forEach(l => {
      const p = product_(db, l.pid), s = line_(db, r.wid, l.pid, l.unit, false);
      if (!s || s.qty < l.qty) throw new Error('الرصيد لا يكفي: ' + p.name);
    });
    r.lines.forEach(l => {
      const p = db.products.find(p => p.id === l.pid), s = line_(db, r.wid, l.pid, l.unit, false);
      s.qty = r3_(s.qty - l.qty);
      if (r.kind === 'transfer') {
        const t = line_(db, r.towid, l.pid, l.unit, true);
        t.qty = r3_(t.qty + l.qty);
        log_(db, r.wid, p, l.unit, 'tout', l.qty, at, r.id);
        log_(db, r.towid, p, l.unit, 'tin', l.qty, at, r.id);
      } else log_(db, r.wid, p, l.unit, 'out', l.qty, at, r.id);
    });
    r.status = 'approved';
    r.decidedAt = at;
    return { to: 'keeper', subject: '✅ تمت الموافقة على الإذن', body: 'وافق المدير على ' + head_(db, r) + ':\n' + txt_(r.lines) };
  },
  reject(db, d) {
    const r = pending_(db, d.id);
    r.status = 'rejected';
    r.decidedAt = Date.now();
    r.reason = String(d.reason || '').slice(0, 200);
    return { to: 'keeper', subject: '❌ تم رفض الإذن', body: 'رفض المدير ' + head_(db, r) + ':\n' + txt_(r.lines) + (r.reason ? '\nالسبب: ' + r.reason : '') + '\nيمكنك إرسال الطلب مرة أخرى بعد التعديل.' };
  },
  saveProduct(db, d) {
    const name = String(d.name || '').trim().slice(0, 80);
    if (!name) throw new Error('اكتب اسم المنتج');
    if (db.products.some(p => !p.deleted && p.id !== d.id && norm_(p.name) === norm_(name))) throw new Error('هذا المنتج موجود بالفعل');
    if (d.id) product_(db, d.id).name = name;
    else db.products.push({ id: uid_(), name: name, deleted: false });
  },
  removeProduct(db, d) { product_(db, d.id).deleted = true; },
  addQty(db, d) {
    const w = wh_(db, d.wid), p = product_(db, d.pid), unit = unit_(d.unit), q = qty_(d.qty);
    if (!q) throw new Error('اكتب رقماً أكبر من صفر');
    const s = line_(db, w.id, p.id, unit, true);
    s.qty = r3_(s.qty + q);
    log_(db, w.id, p, unit, 'add', q);
  },
  setQty(db, d) {
    const w = wh_(db, d.wid), p = product_(db, d.pid), unit = unit_(d.unit), q = qty_(d.qty);
    const s = line_(db, w.id, p.id, unit, true);
    if (q < held_(db, w.id, p.id, unit)) throw new Error('الرصيد أقل من كميات بانتظار الموافقة');
    if (s.qty !== q) { const diff = r3_(q - s.qty); s.qty = q; log_(db, w.id, p, unit, 'adjust', diff); }
  },
  saveWarehouse(db, d) {
    const name = String(d.name || '').trim().slice(0, 60);
    if (!name) throw new Error('اكتب اسم المخزن');
    if (db.warehouses.some(w => !w.deleted && w.id !== d.id && norm_(w.name) === norm_(name))) throw new Error('هذا المخزن موجود بالفعل');
    if (d.id) wh_(db, d.id).name = name;
    else db.warehouses.push({ id: uid_(), name: name, main: false, deleted: false });
  },
  removeWarehouse(db, d) {
    const w = wh_(db, d.id);
    if (w.main) throw new Error('لا يمكن حذف المخزن الرئيسي');
    if (db.stock.some(s => s.wid === w.id && s.qty > 0)) throw new Error('انقل كميات هذا المخزن أولاً');
    if (db.requests.some(r => r.status === 'pending' && (r.wid === w.id || r.towid === w.id))) throw new Error('توجد أذونات معلقة على هذا المخزن');
    w.deleted = true;
  },
  deleteEntry(db, d) {
    const e = db.entries.find(e => e.id === d.id && (e.type === 'in' || e.type === 'out'));
    if (!e) throw new Error('الحركة غير موجودة');
    const s = line_(db, e.wid, e.pid, e.unit, true);
    const n = r3_(s.qty + (e.type === 'out' ? e.qty : -e.qty));
    if (n < 0) throw new Error('لا يمكن: سيصبح الرصيد سالباً');
    s.qty = n;
    db.entries.splice(db.entries.indexOf(e), 1);
  }
};

/* ---------- ما يراه كل دور ---------- */
function view_(role, db, d) {
  const prods = db.products.filter(p => !p.deleted).sort((a, b) => a.name.localeCompare(b.name, 'ar'));
  const byId = {}, okP = {}, okW = {};
  db.products.forEach(p => byId[p.id] = p);
  prods.forEach(p => okP[p.id] = 1);
  db.warehouses.filter(w => !w.deleted).forEach(w => okW[w.id] = 1);
  const stock = db.stock.filter(s => okP[s.pid] && okW[s.wid])
    .map(s => ({ wid: s.wid, pid: s.pid, unit: s.unit, qty: s.qty, held: held_(db, s.wid, s.pid, s.unit) }));

  const from = Number(d.from) || 0, to = Number(d.to) || 9e15, fw = d.fwid && d.fwid !== 'all' ? d.fwid : null;
  let moves = db.entries.filter(e => e.at >= from && e.at <= to && (!fw || e.wid === fw));
  if (role === 'keeper') moves = moves.filter(e => e.type !== 'add' && e.type !== 'adjust');

  const group = d.group === 'day' || d.group === 'month' ? d.group : 'none', off = Number(d.tz) || 0;
  const per = ms => group === 'none' ? '' : new Date(ms - off * 60000).toISOString().slice(0, group === 'day' ? 10 : 7);
  const F = { out: 1, 'in': 1, tout: 1, tin: 1 }, map = {};
  moves.forEach(e => {
    if (!F[e.type]) return;
    const p = byId[e.pid] || e, k = per(e.at) + '|' + e.pid + '|' + e.unit;
    const r = map[k] || (map[k] = { period: per(e.at), name: p.name, unit: e.unit, out: 0, 'in': 0, tout: 0, tin: 0 });
    r[e.type] = r3_(r[e.type] + e.qty);
  });
  const report = Object.keys(map).map(k => map[k])
    .sort((a, b) => b.period.localeCompare(a.period) || a.name.localeCompare(b.name, 'ar'));
  // المبيعات (الخارج − الداخل) تُحسب للمدير فقط، ولا تُرسل لأمين المخزن أبداً
  if (role === 'admin') report.forEach(r => r.sold = r3_(r.out - r['in']));

  const requests = db.requests.filter(r => r.status === 'pending' || r.status === 'rejected' || (r.at >= from && r.at <= to))
    .sort((a, b) => b.at - a.at);
  return {
    products: prods.map(p => ({ id: p.id, name: p.name })),
    warehouses: db.warehouses.map(w => ({ id: w.id, name: w.name, main: w.main, deleted: w.deleted })),
    stock: stock, requests: requests, report: report,
    entries: moves.slice(-1500).reverse(), units: UNITS
  };
}
