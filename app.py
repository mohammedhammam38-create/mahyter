"""مخازن مايتر: inventory and approval workflow app."""
import csv
import io
import os
import secrets
import sqlite3
from datetime import date, datetime
from functools import wraps
from pathlib import Path
from flask import Flask, abort, flash, g, make_response, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

ROOT = Path(__file__).resolve().parent
DATABASE = Path(os.getenv('MAHYTTER_DB', str(ROOT / 'mahytter.db')))
app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'development-only-change-this-key')
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax', SESSION_COOKIE_SECURE=os.getenv('HTTPS', '0') == '1')
UNITS = ('كجم', 'عبوة', 'قطعة', 'كرتونة')
ROLES = {'admin': 'المدير العام', 'manager': 'المدير', 'keeper': 'أمين المخزن'}
STATUS = {'pending': 'قيد الانتظار', 'approved': 'تمت الموافقة', 'rejected': 'مرفوض'}
TYPES = {'in': 'وارد', 'out': 'صادر', 'transfer_in': 'تحويل وارد', 'transfer_out': 'تحويل صادر'}

def db():
    if 'db' not in g:
        DATABASE.parent.mkdir(parents=True, exist_ok=True)
        g.db = sqlite3.connect(str(DATABASE), timeout=15, isolation_level=None)
        g.db.row_factory = sqlite3.Row
        g.db.execute('PRAGMA foreign_keys=ON')
        g.db.execute('PRAGMA busy_timeout=15000')
    return g.db

@app.teardown_appcontext
def close_db(_):
    c = g.pop('db', None)
    if c: c.close()

def init_db():
    db().executescript('''
    CREATE TABLE IF NOT EXISTS warehouses(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
    CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT NOT NULL, username TEXT NOT NULL UNIQUE, password TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','manager','keeper')), warehouse_id INTEGER REFERENCES warehouses(id), active INTEGER NOT NULL DEFAULT 1);
    CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY, name TEXT NOT NULL, unit TEXT NOT NULL, UNIQUE(name,unit));
    CREATE TABLE IF NOT EXISTS representatives(id INTEGER PRIMARY KEY, name TEXT NOT NULL, warehouse_id INTEGER NOT NULL REFERENCES warehouses(id));
    CREATE TABLE IF NOT EXISTS stock(warehouse_id INTEGER NOT NULL REFERENCES warehouses(id), product_id INTEGER NOT NULL REFERENCES products(id), qty REAL NOT NULL DEFAULT 0 CHECK(qty>=0), PRIMARY KEY(warehouse_id,product_id));
    CREATE TABLE IF NOT EXISTS requests(id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('delivery','transfer')), status TEXT NOT NULL DEFAULT 'pending', from_id INTEGER NOT NULL REFERENCES warehouses(id), to_id INTEGER REFERENCES warehouses(id), product_id INTEGER NOT NULL REFERENCES products(id), qty REAL NOT NULL CHECK(qty>0), representative_id INTEGER REFERENCES representatives(id), note TEXT, created_by INTEGER NOT NULL REFERENCES users(id), decided_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL DEFAULT (datetime('now')), decided_at TEXT);
    CREATE TABLE IF NOT EXISTS movements(id INTEGER PRIMARY KEY, warehouse_id INTEGER NOT NULL REFERENCES warehouses(id), product_id INTEGER NOT NULL REFERENCES products(id), qty REAL NOT NULL CHECK(qty>0), type TEXT NOT NULL, ref_id INTEGER REFERENCES requests(id), created_by INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL DEFAULT (datetime('now')));
    CREATE TABLE IF NOT EXISTS notifications(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), message TEXT NOT NULL, read_at TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now')));
    CREATE INDEX IF NOT EXISTS movement_date_idx ON movements(created_at);
    CREATE INDEX IF NOT EXISTS requests_status_idx ON requests(status);
    ''')
    if not db().execute('SELECT 1 FROM users LIMIT 1').fetchone():
        password = os.environ.get('ADMIN_PASSWORD', 'ChangeMe123!')
        db().execute('INSERT INTO users(name,username,password,role) VALUES(?,?,?,?)', ('مدير النظام', 'admin', generate_password_hash(password), 'admin'))

@app.before_request
def before():
    init_db()
    g.user = None
    if 'uid' in session:
        g.user = db().execute('SELECT * FROM users WHERE id=? AND active=1', (session['uid'],)).fetchone()
        if not g.user: session.clear()
    if request.method == 'POST' and request.endpoint != 'login':
        if not g.user or not secrets.compare_digest(session.get('csrf',''), request.form.get('csrf','x')):
            abort(403)

def login_required(f):
    @wraps(f)
    def wrap(*a, **kw):
        if not g.user: return redirect(url_for('login'))
        return f(*a, **kw)
    return wrap

def roles(*allowed):
    def decorator(f):
        @wraps(f)
        @login_required
        def wrap(*a, **kw):
            if g.user['role'] not in allowed: abort(403)
            return f(*a, **kw)
        return wrap
    return decorator

def allowed_warehouse(wid):
    return g.user['role'] != 'keeper' or wid == g.user['warehouse_id']

def require_warehouse(wid):
    if not allowed_warehouse(wid): abort(403)
    if not db().execute('SELECT 1 FROM warehouses WHERE id=?', (wid,)).fetchone(): abort(404)

def number(name):
    try:
        v = float(request.form.get(name, ''))
        if not (0 < v <= 1_000_000_000) or v != v: raise ValueError
        return v
    except (ValueError, OverflowError):
        abort(400, 'كمية غير صحيحة')

def ident(name):
    try:
        n = int(request.form.get(name, ''))
        if n < 1: raise ValueError
        return n
    except ValueError: abort(400, 'معرف غير صحيح')

def notify(user_id, message):
    db().execute('INSERT INTO notifications(user_id,message) VALUES(?,?)', (user_id,message))

def notify_role(role, message):
    for u in db().execute('SELECT id FROM users WHERE role=? AND active=1', (role,)).fetchall():
        notify(u['id'], message)

def period_clause(column='m.created_at'):
    period = request.args.get('period','all')
    value = request.args.get('date', date.today().isoformat())
    try: d = date.fromisoformat(value)
    except ValueError: d = date.today()
    if period == 'day': return f'date({column})=?', [d.isoformat()], 'يوم ' + d.isoformat()
    if period == 'month': return f'substr({column},1,7)=?', [d.strftime('%Y-%m')], 'شهر ' + d.strftime('%Y-%m')
    if period == 'year': return f'substr({column},1,4)=?', [str(d.year)], 'سنة ' + str(d.year)
    return '1=1', [], 'كل الفترات'

@app.context_processor
def inject():
    notifs = []
    if g.user:
        notifs = db().execute('SELECT * FROM notifications WHERE user_id=? ORDER BY id DESC LIMIT 6', (g.user['id'],)).fetchall()
    return {'user': g.user, 'csrf': session.get('csrf',''), 'roles': ROLES, 'status_names': STATUS, 'type_names': TYPES, 'notifs': notifs, 'today': date.today().isoformat()}

@app.route('/login', methods=['GET','POST'])
def login():
    if request.method == 'POST':
        u = db().execute('SELECT * FROM users WHERE username=? AND active=1', (request.form.get('username','').strip(),)).fetchone()
        if u and check_password_hash(u['password'], request.form.get('password','')):
            session.clear(); session['uid'] = u['id']; session['csrf'] = secrets.token_hex(24)
            return redirect(url_for('dashboard'))
        flash('اسم المستخدم أو كلمة المرور غير صحيحين', 'error')
    return render_template('login.html')

@app.post('/logout')
@login_required
def logout():
    session.clear(); return redirect(url_for('login'))

@app.get('/')
@login_required
def dashboard():
    clause, args, label = period_clause()
    scope = ' AND m.warehouse_id=?' if g.user['role'] == 'keeper' else ''
    params = args + ([g.user['warehouse_id']] if scope else [])
    movements = db().execute(f'''SELECT m.*,w.name warehouse,p.name product,p.unit,u.name actor FROM movements m JOIN warehouses w ON w.id=m.warehouse_id JOIN products p ON p.id=m.product_id JOIN users u ON u.id=m.created_by WHERE {clause}{scope} ORDER BY m.id DESC LIMIT 100''', params).fetchall()
    agg = db().execute(f'''SELECT COALESCE(SUM(CASE WHEN type IN ('in','transfer_in') THEN qty ELSE 0 END),0) incoming, COALESCE(SUM(CASE WHEN type IN ('out','transfer_out') THEN qty ELSE 0 END),0) outgoing FROM movements m WHERE {clause}{scope}''', params).fetchone()
    wscope = 'WHERE s.warehouse_id=?' if g.user['role'] == 'keeper' else ''
    stocks = db().execute(f'''SELECT w.name warehouse,p.name product,p.unit,s.qty FROM stock s JOIN warehouses w ON w.id=s.warehouse_id JOIN products p ON p.id=s.product_id {wscope} ORDER BY w.name,p.name''', ([g.user['warehouse_id']] if wscope else [])).fetchall()
    pending = db().execute("SELECT COUNT(*) c FROM requests WHERE status='pending' AND kind=?", ('transfer' if g.user['role']=='admin' else 'delivery',)).fetchone()['c'] if g.user['role'] in ('admin','manager') else 0
    return render_template('dashboard.html', movements=movements, agg=agg, stocks=stocks, pending=pending, label=label, period=request.args.get('period','all'), filterdate=request.args.get('date',date.today().isoformat()))

@app.get('/catalog')
@login_required
def catalog():
    warehouses = db().execute('SELECT * FROM warehouses ORDER BY name').fetchall()
    products = db().execute('SELECT * FROM products ORDER BY name').fetchall()
    reps = db().execute('SELECT r.*,w.name warehouse FROM representatives r JOIN warehouses w ON w.id=r.warehouse_id ORDER BY w.name,r.name').fetchall()
    users = db().execute('SELECT u.id,u.name,u.username,u.role,u.active,w.name warehouse FROM users u LEFT JOIN warehouses w ON w.id=u.warehouse_id ORDER BY u.id').fetchall()
    return render_template('catalog.html', warehouses=warehouses, products=products, reps=reps, users=users, units=UNITS)

@app.post('/warehouses')
@roles('admin')
def warehouse_add():
    name = request.form.get('name','').strip()[:100]
    if not name: abort(400)
    try: db().execute('INSERT INTO warehouses(name) VALUES(?)', (name,))
    except sqlite3.IntegrityError: flash('هذا المخزن موجود بالفعل','error')
    return redirect(url_for('catalog'))

@app.post('/products')
@roles('admin','manager')
def product_add():
    name=request.form.get('name','').strip()[:100]; unit=request.form.get('unit','')
    if not name or unit not in UNITS: abort(400)
    try: db().execute('INSERT INTO products(name,unit) VALUES(?,?)', (name,unit))
    except sqlite3.IntegrityError: flash('المنتج موجود بالفعل','error')
    return redirect(url_for('catalog'))

@app.post('/reps')
@roles('admin','manager')
def rep_add():
    name=request.form.get('name','').strip()[:100]; wid=ident('warehouse_id')
    if not name: abort(400)
    require_warehouse(wid)
    db().execute('INSERT INTO representatives(name,warehouse_id) VALUES(?,?)', (name,wid))
    return redirect(url_for('catalog'))

@app.post('/users')
@roles('admin')
def user_add():
    name=request.form.get('name','').strip()[:100]; uname=request.form.get('username','').strip()[:60]
    password=request.form.get('password',''); role=request.form.get('role')
    wid=ident('warehouse_id') if role=='keeper' else None
    if not name or not uname or len(password)<10 or role not in ROLES: abort(400, 'تحقق من الاسم وكلمة المرور (10 أحرف على الأقل)')
    if wid: require_warehouse(wid)
    try: db().execute('INSERT INTO users(name,username,password,role,warehouse_id) VALUES(?,?,?,?,?)', (name,uname,generate_password_hash(password),role,wid))
    except sqlite3.IntegrityError: flash('اسم المستخدم مستخدم بالفعل','error')
    return redirect(url_for('catalog'))

@app.post('/stock/in')
@roles('admin','keeper')
def stock_in():
    wid=ident('warehouse_id'); pid=ident('product_id'); qty=number('qty')
    require_warehouse(wid)
    if not db().execute('SELECT 1 FROM products WHERE id=?', (pid,)).fetchone(): abort(404)
    con=db(); con.execute('BEGIN IMMEDIATE')
    try:
        con.execute('INSERT INTO stock(warehouse_id,product_id,qty) VALUES(?,?,?) ON CONFLICT(warehouse_id,product_id) DO UPDATE SET qty=qty+excluded.qty',(wid,pid,qty))
        con.execute("INSERT INTO movements(warehouse_id,product_id,qty,type,created_by) VALUES(?,?,?,'in',?)",(wid,pid,qty,g.user['id']))
        con.execute('COMMIT')
    except Exception: con.execute('ROLLBACK'); raise
    flash('تم تسجيل الوارد بنجاح','success'); return redirect(url_for('requests_page'))

@app.get('/requests')
@login_required
def requests_page():
    warehouses = db().execute('SELECT * FROM warehouses ORDER BY name').fetchall()
    products = db().execute('SELECT * FROM products ORDER BY name').fetchall()
    reps = db().execute('SELECT * FROM representatives ORDER BY name').fetchall()
    where = 'WHERE r.from_id=?' if g.user['role']=='keeper' else ''
    rows=db().execute(f'''SELECT r.*,w.name origin,tw.name destination,p.name product,p.unit,rep.name representative,u.name requester,dec.name decider FROM requests r JOIN warehouses w ON w.id=r.from_id LEFT JOIN warehouses tw ON tw.id=r.to_id JOIN products p ON p.id=r.product_id LEFT JOIN representatives rep ON rep.id=r.representative_id JOIN users u ON u.id=r.created_by LEFT JOIN users dec ON dec.id=r.decided_by {where} ORDER BY CASE r.status WHEN 'pending' THEN 0 ELSE 1 END,r.id DESC LIMIT 250''',([g.user['warehouse_id']] if where else [])).fetchall()
    return render_template('requests.html', warehouses=warehouses, products=products, reps=reps, rows=rows)

@app.post('/requests/new')
@roles('admin','keeper')
def request_new():
    kind=request.form.get('kind'); from_id=ident('from_id'); pid=ident('product_id'); qty=number('qty')
    if kind not in ('delivery','transfer'): abort(400)
    require_warehouse(from_id)
    if not db().execute('SELECT 1 FROM products WHERE id=?', (pid,)).fetchone(): abort(404)
    to_id=ident('to_id') if kind=='transfer' else None
    rep=ident('representative_id') if kind=='delivery' and request.form.get('representative_id') else None
    if kind=='transfer':
        if from_id==to_id: abort(400, 'اختر مخزنين مختلفين')
        if not db().execute('SELECT 1 FROM warehouses WHERE id=?',(to_id,)).fetchone(): abort(404)
    if rep and not db().execute('SELECT 1 FROM representatives WHERE id=? AND warehouse_id=?',(rep,from_id)).fetchone():
        abort(400,'المندوب غير مرتبط بالمخزن')
    note=request.form.get('note','').strip()[:500]
    cur=db().execute('INSERT INTO requests(kind,from_id,to_id,product_id,qty,representative_id,note,created_by) VALUES(?,?,?,?,?,?,?,?)',(kind,from_id,to_id,pid,qty,rep,note,g.user['id']))
    notify_role('admin' if kind=='transfer' else 'manager', f'طلب {"تحويل" if kind=="transfer" else "تسليم"} جديد رقم #{cur.lastrowid}')
    flash('تم إرسال الطلب للمراجعة','success'); return redirect(url_for('requests_page'))

@app.post('/requests/<int:rid>/decide')
@login_required
def decide(rid):
    action=request.form.get('action')
    if action not in ('approved','rejected'): abort(400)
    con=db(); con.execute('BEGIN IMMEDIATE')
    try:
        r=con.execute('SELECT * FROM requests WHERE id=?',(rid,)).fetchone()
        if not r: abort(404)
        responsible='admin' if r['kind']=='transfer' else 'manager'
        if g.user['role']!=responsible: abort(403)
        if r['status']!='pending': abort(409,'تمت مراجعة الطلب من قبل')
        if action=='approved':
            balance=con.execute('SELECT qty FROM stock WHERE warehouse_id=? AND product_id=?',(r['from_id'],r['product_id'])).fetchone()
            if not balance or balance['qty']+1e-9 < r['qty']:
                flash('المخزون غير كافٍ للموافقة، لم يتم تغيير الطلب','error')
                con.execute('ROLLBACK'); return redirect(url_for('requests_page'))
            con.execute('UPDATE stock SET qty=qty-? WHERE warehouse_id=? AND product_id=?',(r['qty'],r['from_id'],r['product_id']))
            out_type='transfer_out' if r['kind']=='transfer' else 'out'
            con.execute('INSERT INTO movements(warehouse_id,product_id,qty,type,ref_id,created_by) VALUES(?,?,?,?,?,?)',(r['from_id'],r['product_id'],r['qty'],out_type,rid,g.user['id']))
            if r['kind']=='transfer':
                con.execute('INSERT INTO stock(warehouse_id,product_id,qty) VALUES(?,?,?) ON CONFLICT(warehouse_id,product_id) DO UPDATE SET qty=qty+excluded.qty',(r['to_id'],r['product_id'],r['qty']))
                con.execute("INSERT INTO movements(warehouse_id,product_id,qty,type,ref_id,created_by) VALUES(?,?,?,'transfer_in',?,?)",(r['to_id'],r['product_id'],r['qty'],rid,g.user['id']))
        con.execute('UPDATE requests SET status=?,decided_by=?,decided_at=datetime(\'now\') WHERE id=?',(action,g.user['id'],rid))
        notify(r['created_by'], f'طلب رقم #{rid}: {STATUS[action]}')
        if r['kind']=='transfer':
            for u in con.execute('SELECT id FROM users WHERE role="keeper" AND warehouse_id IN (?,?) AND id!=?',(r['from_id'],r['to_id'],r['created_by'])).fetchall(): notify(u['id'],f'طلب تحويل رقم #{rid}: {STATUS[action]}')
        con.execute('COMMIT')
    except Exception:
        if con.in_transaction: con.execute('ROLLBACK')
        raise
    flash('تم تسجيل القرار','success'); return redirect(url_for('requests_page'))

@app.post('/notifications/read')
@login_required
def read_notifications():
    db().execute('UPDATE notifications SET read_at=datetime(\'now\') WHERE user_id=? AND read_at IS NULL',(g.user['id'],))
    return redirect(request.referrer if request.referrer and request.referrer.startswith(request.host_url) else url_for('dashboard'))

@app.get('/export')
@login_required
def export():
    report=request.args.get('report','movements')
    if report not in ('movements','stock','requests'): abort(400)
    buf=io.StringIO(); writer=csv.writer(buf)
    scope = g.user['warehouse_id'] if g.user['role']=='keeper' else None
    if report=='movements':
        clause,args,_=period_clause()
        if scope: clause+=' AND m.warehouse_id=?'; args.append(scope)
        writer.writerow(['التاريخ UTC','المخزن','المنتج','الوحدة','نوع الحركة','الكمية','رقم الطلب'])
        for r in db().execute(f'''SELECT m.*,w.name warehouse,p.name product,p.unit FROM movements m JOIN warehouses w ON w.id=m.warehouse_id JOIN products p ON p.id=m.product_id WHERE {clause} ORDER BY m.id DESC''',args):
            writer.writerow([r['created_at'],r['warehouse'],r['product'],r['unit'],TYPES[r['type']],r['qty'],r['ref_id'] or ''])
    elif report=='stock':
        writer.writerow(['المخزن','المنتج','الوحدة','الرصيد الحالي'])
        sql='SELECT w.name warehouse,p.name product,p.unit,s.qty FROM stock s JOIN warehouses w ON w.id=s.warehouse_id JOIN products p ON p.id=s.product_id'
        if scope: sql+=' WHERE s.warehouse_id=?'
        for r in db().execute(sql,(scope,) if scope else ()): writer.writerow(list(r))
    else:
        writer.writerow(['رقم','نوع الطلب','الحالة','المخزن المصدر','المخزن الوجهة','المنتج','الوحدة','الكمية','تاريخ الطلب UTC'])
        sql='''SELECT r.*,a.name source,b.name destination,p.name product,p.unit FROM requests r JOIN warehouses a ON a.id=r.from_id LEFT JOIN warehouses b ON b.id=r.to_id JOIN products p ON p.id=r.product_id'''
        if scope: sql+=' WHERE r.from_id=?'
        for r in db().execute(sql,(scope,) if scope else ()):
            writer.writerow([r['id'], 'تحويل' if r['kind']=='transfer' else 'تسليم',STATUS[r['status']],r['source'],r['destination'] or '',r['product'],r['unit'],r['qty'],r['created_at']])
    response=make_response('\ufeff'+buf.getvalue()); response.headers['Content-Type']='text/csv; charset=utf-8'
    response.headers['Content-Disposition']=f'attachment; filename="mahytter_{report}.csv"'
    return response

@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(409)
def errors(e):
    return render_template('error.html', message=getattr(e,'description','حدث خطأ'), code=e.code),e.code

if __name__=='__main__':
    app.run(host='127.0.0.1',port=int(os.getenv('PORT','5000')),debug=False)
