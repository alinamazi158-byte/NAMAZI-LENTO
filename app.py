import datetime, sqlite3, os, secrets, hmac, hashlib, json
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse
from pathlib import Path
ROOT=Path(__file__).parent
DB=os.environ.get('NAMAZI_DB',str(ROOT/'namazi.db'))
PASSWORD=os.environ.get('NAMAZI_PASSWORD')
SESSIONS={}
LOGIN_ATTEMPTS={}
SECURE_COOKIE="; Secure" if os.getenv("NAMAZI_HTTPS")=="1" else ""
import time
SESSION_TTL=8*3600
def connect():
 c=sqlite3.connect(DB,timeout=15); c.row_factory=sqlite3.Row; c.execute('PRAGMA foreign_keys=ON'); c.execute('PRAGMA busy_timeout=15000'); return c
def init():
 with connect() as c:
  c.executescript('''CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY,name TEXT NOT NULL,brand TEXT,sku TEXT UNIQUE,price INTEGER CHECK(price>=0),qty INTEGER DEFAULT 0 CHECK(qty>=0),cost INTEGER DEFAULT 0); CREATE TABLE IF NOT EXISTS parties(id INTEGER PRIMARY KEY,name TEXT NOT NULL,phone TEXT,kind TEXT); CREATE TABLE IF NOT EXISTS docs(id INTEGER PRIMARY KEY,token TEXT UNIQUE,kind TEXT,party INTEGER REFERENCES parties(id),product INTEGER REFERENCES products(id),qty INTEGER CHECK(qty>0),price INTEGER,paid INTEGER,cost INTEGER,created TEXT DEFAULT CURRENT_TIMESTAMP); CREATE TABLE IF NOT EXISTS journal(id INTEGER PRIMARY KEY,doc INTEGER REFERENCES docs(id),account TEXT,debit INTEGER DEFAULT 0,credit INTEGER DEFAULT 0);''')
  c.executescript("""CREATE TABLE IF NOT EXISTS extras(id INTEGER PRIMARY KEY, token TEXT UNIQUE, kind TEXT, doc INTEGER REFERENCES docs(id), amount INTEGER, note TEXT, due TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP); CREATE TABLE IF NOT EXISTS warranties(id INTEGER PRIMARY KEY, doc INTEGER REFERENCES docs(id), serial TEXT, provider TEXT, expiry TEXT, UNIQUE(serial,provider)); CREATE TABLE IF NOT EXISTS claims(id INTEGER PRIMARY KEY,warranty INTEGER REFERENCES warranties(id),note TEXT,created TEXT DEFAULT CURRENT_TIMESTAMP);""")
def migrate(c):
 c.execute("CREATE TABLE IF NOT EXISTS users(username TEXT PRIMARY KEY,salt TEXT NOT NULL,digest TEXT NOT NULL,active INTEGER DEFAULT 1)")
 if not any(r[1]=="role" for r in c.execute("PRAGMA table_info(users)")):c.execute("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'manager'")
 c.execute("CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, actor TEXT, action TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP)")
 c.executescript("""CREATE TABLE IF NOT EXISTS serials(serial TEXT PRIMARY KEY,product INTEGER REFERENCES products(id),purchase INTEGER REFERENCES docs(id),sale INTEGER REFERENCES docs(id)); CREATE TABLE IF NOT EXISTS finance(doc INTEGER PRIMARY KEY REFERENCES docs(id),fee INTEGER NOT NULL); CREATE TABLE IF NOT EXISTS schedules(doc INTEGER REFERENCES docs(id),number INTEGER,due TEXT,amount INTEGER,PRIMARY KEY(doc,number));""")
def create_user(c, username, password, role='manager'):
 if role not in ('manager','seller','accountant'):raise ValueError('نقش نامعتبر')
 if not isinstance(username,str) or username=="owner" or not username.strip() or len(username)>80 or len(password)<12:raise ValueError('نام کاربری یا رمز نامعتبر')
 salt=secrets.token_hex(16)
 digest=hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),600000).hex()
 c.execute('INSERT INTO users(username,salt,digest,role) VALUES(?,?,?,?)',(username,salt,digest,role))
def verify_user(c,username,password):
 row=c.execute('SELECT * FROM users WHERE username=? AND active=1',(username,)).fetchone()
 salt=row['salt'] if row else '00'*16
 digest=hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),600000).hex()
 return bool(row and hmac.compare_digest(digest,row['digest']))
def contract(c,d):
 doc=integer(d['doc'],1); fee=integer(d['fee']); count=integer(d['count'],1)
 if count>120:raise ValueError('حداکثر ۱۲۰ قسط')
 row=c.execute("SELECT * FROM docs WHERE id=? AND kind='sale'",(doc,)).fetchone()
 if not row:raise ValueError('فروش نامعتبر')
 if c.execute('SELECT 1 FROM finance WHERE doc=?',(doc,)).fetchone() or c.execute("SELECT 1 FROM extras WHERE doc=? AND kind IN ('receipt','installment')",(doc,)).fetchone():raise ValueError('سند دارای دریافت یا برنامه قبلی است')
 principal=row['qty']*row['price']-row['paid']; total=principal+fee
 if principal<=0 or total<count:raise ValueError('مانده نامعتبر')
 first=datetime.date.fromisoformat(d['due']); c.execute('INSERT INTO finance VALUES(?,?)',(doc,fee))
 import calendar
 for i in range(count):
  y,m=divmod(first.year*12+first.month-1+i,12); due=datetime.date(y,m+1,min(first.day,calendar.monthrange(y,m+1)[1]))
  c.execute('INSERT INTO schedules VALUES(?,?,?,?)',(doc,i+1,due.isoformat(),total//count+(i<total%count)))
 if fee:c.executemany('INSERT INTO journal(doc,account,debit,credit) VALUES(?,?,?,?)',[(doc,'receivable',fee,0),(doc,'finance_income',0,fee)])
def extra(c,d):
 kind=d['kind']; token=d['token']; amount=integer(d['amount'],1); doc=d.get('doc'); note=d.get('note',''); due=d.get('due','')
 if c.execute('SELECT 1 FROM extras WHERE token=?',(token,)).fetchone():return
 if kind in ('receipt','supplier_payment','installment'):
  row=c.execute('SELECT * FROM docs WHERE id=?',(doc,)).fetchone()
  if not row or row['kind']!=('purchase' if kind=='supplier_payment' else 'sale'):raise ValueError('سند نامعتبر')
  types=('installment',) if kind=='installment' else (kind,)
  prev=c.execute('SELECT coalesce(sum(amount),0) FROM extras WHERE doc=? AND kind=?',(doc,types[0])).fetchone()[0]
  fee=c.execute('SELECT fee FROM finance WHERE doc=?',(doc,)).fetchone()
  if kind=='installment' and fee:raise ValueError('قرارداد قبلا ثبت شده')
  if amount+prev>row['qty']*row['price']-row['paid']+(fee[0] if fee else 0):raise ValueError('مبلغ بیش از مانده سند')
 if kind=='receipt':lines=[('cash',amount,0),('receivable',0,amount)]
 elif kind=='supplier_payment':lines=[('payable',amount,0),('cash',0,amount)]
 elif kind=='expense':lines=[('expense',amount,0),('cash',0,amount)]
 elif kind=='deposit':lines=[('bank',amount,0),('cash',0,amount)]
 elif kind=='withdraw':lines=[('cash',amount,0),('bank',0,amount)]
 elif kind=='installment':lines=[]
 else:raise ValueError('نوع نامعتبر')
 c.execute('INSERT INTO extras(token,kind,doc,amount,note,due) VALUES(?,?,?,?,?,?)',(token,kind,doc,amount,note,due))
 c.executemany('INSERT INTO journal(doc,account,debit,credit) VALUES(?,?,?,?)',[(doc,*x) for x in lines])
def integer(v,minimum=0):
 if type(v) is not int or v<minimum or v>10**12: raise ValueError('عدد نامعتبر')
 return v
def post(c,d):
 kind=d['kind']; q=integer(d['qty'],1); price=integer(d['price']); paid=integer(d['paid']); total=q*price
 if total>10**15 or paid>total or kind not in ('sale','purchase'): raise ValueError('مبلغ یا نوع سند نامعتبر')
 token=d['token']; old=c.execute('SELECT id FROM docs WHERE token=?',(token,)).fetchone()
 if old:return old[0]
 p=c.execute('SELECT * FROM products WHERE id=?',(d['product'],)).fetchone(); party=c.execute('SELECT * FROM parties WHERE id=?',(d['party'],)).fetchone()
 if not p or not party:raise ValueError('کالا یا شخص نامعتبر')
 if kind=='sale' and p['qty']<q:raise ValueError('موجودی کافی نیست')
 serials=[x.strip() for x in d.get('serials','').split(',') if x.strip()]
 if serials and (len(serials)!=q or len(set(serials))!=q):raise ValueError('تعداد سریال‌ها نامعتبر')
 if kind=='sale':
  tracked=c.execute('SELECT count(*) FROM serials WHERE product=? AND sale IS NULL',(p['id'],)).fetchone()[0]
  if q-len(serials)>p['qty']-tracked:raise ValueError('سریال کالا را وارد کنید')
  for serial in serials:
   if not c.execute('SELECT 1 FROM serials WHERE serial=? AND product=? AND sale IS NULL',(serial,p['id'])).fetchone():raise ValueError('سریال موجود نیست')
 cost=total
 if kind=='sale':
  value=c.execute("SELECT coalesce(sum(CASE WHEN kind='purchase' THEN cost ELSE -cost END),0) FROM docs WHERE product=?",(p['id'],)).fetchone()[0]
  tracked_count,tracked_value=c.execute('SELECT count(*),coalesce(sum(docs.price),0) FROM serials JOIN docs ON docs.id=serials.purchase WHERE serials.product=? AND serials.sale IS NULL',(p['id'],)).fetchone()
  pool_qty=p['qty']-tracked_count; pool_value=value-tracked_value; untracked=q-len(serials)
  if pool_value<0 or (pool_qty==0 and pool_value!=0):raise ValueError('ارزش موجودی نیازمند بررسی حسابدار است')
  cost=(pool_value*untracked//pool_qty if untracked else 0)+sum(c.execute('SELECT docs.price FROM serials JOIN docs ON docs.id=serials.purchase WHERE serial=?',(x,)).fetchone()[0] for x in serials)
 i=c.execute('INSERT INTO docs(token,kind,party,product,qty,price,paid,cost) VALUES(?,?,?,?,?,?,?,?)',(token,kind,d['party'],d['product'],q,price,paid,cost)).lastrowid
 if kind=='purchase':
  c.executemany('INSERT INTO serials(serial,product,purchase) VALUES(?,?,?)',[(x,p['id'],i) for x in serials])
  newq=p['qty']+q; newcost=c.execute("SELECT coalesce(sum(CASE WHEN kind='purchase' THEN cost ELSE -cost END),0) FROM docs WHERE product=?",(p['id'],)).fetchone()[0]//newq
  c.execute('UPDATE products SET qty=?,cost=? WHERE id=?',(newq,newcost,p['id']))
  lines=[('inventory',total,0),('cash',0,paid),('payable',0,total-paid)]
 else:
  c.executemany('UPDATE serials SET sale=? WHERE serial=?',[(i,x) for x in serials])
  remaining=p['qty']-q
  c.execute('UPDATE products SET qty=?,cost=? WHERE id=?',(remaining,(value-cost)//remaining if remaining else 0,p['id']))
  lines=[('cash',paid,0),('receivable',total-paid,0),('sales',0,total),('cogs',cost,0),('inventory',0,cost)]
 c.executemany('INSERT INTO journal(doc,account,debit,credit) VALUES(?,?,?,?)',[(i,*x) for x in lines if x[1] or x[2]])
 return i
def permitted(role,path,d):
 if role=='manager':return True
 if role=='seller':return path in ('/api/party','/api/warranty','/api/claim') or (path=='/api/doc' and d.get('kind')=='sale')
 if role=='accountant':return path in ('/api/extra','/api/contract')
 return False
class Handler(BaseHTTPRequestHandler):
 def send(self,obj,status=200,cookie=None):
  b=json.dumps(obj,ensure_ascii=False).encode(); self.send_response(status); self.send_header('Content-Type','application/json; charset=utf-8'); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('X-Frame-Options','DENY');
  if cookie:self.send_header('Set-Cookie',cookie)
  self.end_headers(); self.wfile.write(b)
 def session(self):
  return next((x.strip()[8:] for x in self.headers.get('Cookie','').split(';') if x.strip().startswith('session=')), '')
 def auth(self):
  session=SESSIONS.get(self.session())
  if not session or session[0]<=time.time():return False
  if session[2]=="owner":return True
  with connect() as c:return bool(c.execute("SELECT 1 FROM users WHERE username=? AND active=1",(session[2],)).fetchone())
 def role(self):
  actor=SESSIONS[self.session()][2]
  if actor=='owner':return 'manager'
  with connect() as c:
   row=c.execute('SELECT role FROM users WHERE username=? AND active=1',(actor,)).fetchone()
   return row[0] if row else '' 
 def do_GET(self):
  if self.path in ('/manifest.json','/sw.js','/icon.svg','/icon-192.png','/icon-512.png'):
   f=ROOT/self.path[1:];self.send_response(200);self.send_header('Content-Type',{'/manifest.json':'application/manifest+json','/sw.js':'application/javascript','/icon.svg':'image/svg+xml','/icon-192.png':'image/png','/icon-512.png':'image/png'}[self.path]);self.end_headers();self.wfile.write(f.read_bytes());return
  if self.path=='/':
   self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.end_headers();self.wfile.write((ROOT/'index.html').read_bytes());return
  if not self.auth():return self.send({'error':'ابتدا وارد شوید'},401)
  if self.path=='/api/audit' and self.role()=='manager':
   with connect() as c:return self.send([dict(r) for r in c.execute('SELECT * FROM audit ORDER BY id DESC LIMIT 500')])
  if self.path=='/api/data':
   with connect() as c:
    result={k:[dict(r) for r in c.execute(sql)] for k,sql in {'serials':'SELECT * FROM serials','finance':'SELECT * FROM finance','schedules':'SELECT * FROM schedules','products':'SELECT * FROM products','parties':'SELECT * FROM parties','docs':'SELECT docs.*,products.name product_name,parties.name party_name FROM docs JOIN products ON products.id=docs.product JOIN parties ON parties.id=docs.party ORDER BY docs.id DESC','extras':'SELECT * FROM extras ORDER BY id DESC','warranties':'SELECT * FROM warranties','claims':'SELECT * FROM claims','journal':'SELECT account,sum(debit-credit) balance FROM journal GROUP BY account'}.items()}
    role=self.role();result['role']=role
    if role=='seller':
     for r in result['products']+result['docs']:r.pop('cost',None)
     result['docs']=[r for r in result['docs'] if r['kind']=='sale'];result['journal']=[];result['extras']=[];result['finance']=[];result['schedules']=[];result['serials']=[{k:v for k,v in r.items() if k!='purchase'} for r in result['serials']]
    return self.send(result)
  self.send({'error':'یافت نشد'},404)
 def do_POST(self):
  try:
   if self.headers.get('Sec-Fetch-Site')=='cross-site':return self.send({'error':'درخواست غیرمجاز'},403)
   if self.headers.get('Content-Type')!='application/json':return self.send({'error':'درخواست نامعتبر'},415)
   n=int(self.headers.get('Content-Length',0));
   if n<1 or n>100000:return self.send({'error':'درخواست بزرگ'},413)
   d=json.loads(self.rfile.read(n))
   if not isinstance(d,dict):raise ValueError('درخواست نامعتبر')
   if self.path=='/api/login':
    ip=self.client_address[0]; now=time.time(); attempts=[x for x in LOGIN_ATTEMPTS.get(ip,[]) if now-x<300]
    if len(attempts)>=5:return self.send({'error':'پنج دقیقه دیگر تلاش کنید'},429)
    username=str(d.get('username','')).strip(); password=str(d.get('password',''))
    with connect() as c:valid=verify_user(c,username,password) if username else hmac.compare_digest(password.encode(),PASSWORD.encode())
    if not valid:
     LOGIN_ATTEMPTS[ip]=attempts+[now];return self.send({'error':'رمز نادرست'},401)
    LOGIN_ATTEMPTS.pop(ip,None)
    t=secrets.token_urlsafe(32);SESSIONS[t]=(time.time()+SESSION_TTL,"manager",username or "owner");return self.send({'ok':True},cookie='session='+t+'; HttpOnly; SameSite=Strict; Path=/'+SECURE_COOKIE)
   if not self.auth():return self.send({'error':'ابتدا وارد شوید'},401)
   if self.path=='/api/logout':
    SESSIONS.pop(self.session(),None);return self.send({'ok':True},cookie='session=; Max-Age=0; HttpOnly; SameSite=Strict; Path=/'+SECURE_COOKIE)
   if not permitted(self.role(),self.path,d):return self.send({'error':'دسترسی غیرمجاز'},403)
   with connect() as c:
    c.execute('BEGIN IMMEDIATE')
    if self.path=='/api/user':
     if SESSIONS[self.session()][2]!='owner':return self.send({'error':'فقط مالک'},403)
     create_user(c,d['username'],d['password'],d.get('role','manager'))
    elif self.path=='/api/product':
     if not d['name'].strip() or not d['sku'].strip():raise ValueError('نام و کد لازم است')
     c.execute('INSERT INTO products(name,brand,sku,price) VALUES(?,?,?,?)',(d['name'],d['brand'],d['sku'],integer(d['price'])))
    elif self.path=='/api/party':
     if not d['name'].strip():raise ValueError('نام لازم است')
     c.execute('INSERT INTO parties(name,phone,kind) VALUES(?,?,?)',(d['name'],d['phone'],d['kind']))
    elif self.path=='/api/doc':post(c,d)
    elif self.path=='/api/contract':contract(c,d)
    elif self.path=='/api/extra':extra(c,d)
    elif self.path=='/api/warranty':
     if not c.execute("SELECT 1 FROM docs WHERE id=? AND kind='sale'",(d['doc'],)).fetchone():raise ValueError('فروش نامعتبر')
     datetime.date.fromisoformat(d['expiry'])
     if not c.execute('SELECT 1 FROM serials WHERE serial=? AND sale=?',(d['serial'],d['doc'])).fetchone():raise ValueError('سریال متعلق به این فروش نیست')
     c.execute('INSERT INTO warranties(doc,serial,provider,expiry) VALUES(?,?,?,?)',(d['doc'],d['serial'],d['provider'],d['expiry']))
    elif self.path=='/api/claim':c.execute('INSERT INTO claims(warranty,note) VALUES(?,?)',(d['warranty'],d['note']))
    else:return self.send({'error':'یافت نشد'},404)
    c.execute('INSERT INTO audit(actor,action) VALUES(?,?)',(SESSIONS[self.session()][2],self.path))
   self.send({'ok':True})
  except sqlite3.IntegrityError:self.send({'error':'اطلاعات تکراری یا نامعتبر'},400)
  except (ValueError,KeyError,TypeError) as e:self.send({'error':str(e)},400)
if __name__=='__main__':
 if not PASSWORD or len(PASSWORD)<12:raise SystemExit('Set NAMAZI_PASSWORD (minimum 12 characters)')
 init();
 with connect() as c:migrate(c)
 print('NAMAZI server');ThreadingHTTPServer((os.getenv('NAMAZI_HOST','127.0.0.1'),int(os.getenv('PORT','8080'))),Handler).serve_forever()
