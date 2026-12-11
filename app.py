import json
import os
import re
import sqlite3
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from flask import Flask, abort, jsonify, redirect, render_template, request, session, url_for
from werkzeug.utils import secure_filename

BASE = Path(__file__).resolve().parent
DATA = Path(os.environ.get('DILL_DATA_DIR', BASE / 'data'))
DATA.mkdir(parents=True, exist_ok=True)
DB = DATA / 'site.db'
IMAGES = BASE / 'static' / 'imgs'
IMAGES.mkdir(parents=True, exist_ok=True)
app = Flask(__name__)
app.secret_key = os.environ.get('DILL_SECRET_KEY', 'dev-only-change-me')
app.permanent_session_lifetime = timedelta(minutes=10)
app.config['MAX_CONTENT_LENGTH'] = 10 * 1024 * 1024
CATEGORIES = ['flower', 'voucher']
DELIVERY_RATES = {'collection': 0, 'local': int(os.environ.get('DILL_LOCAL_DELIVERY_PENCE', '400')), 'extended': int(os.environ.get('DILL_EXTENDED_DELIVERY_PENCE', '800'))}
AM_EXTRA = int(os.environ.get('DILL_AM_DELIVERY_PENCE', '500'))


def connect():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with connect() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS products (id INTEGER PRIMARY KEY, slug TEXT UNIQUE NOT NULL, name TEXT NOT NULL, description TEXT DEFAULT '', price_pence INTEGER NOT NULL, product_type TEXT DEFAULT 'flower', image TEXT DEFAULT '', active INTEGER DEFAULT 1, sort_order INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS content_images (slot TEXT PRIMARY KEY, image TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS orders (id INTEGER PRIMARY KEY, order_number TEXT UNIQUE, customer_name TEXT, email TEXT, phone TEXT, fulfilment TEXT, address TEXT, postcode TEXT, requested_date TEXT, am_delivery INTEGER, delivery_pence INTEGER, total_pence INTEGER, status TEXT DEFAULT 'request', submitted_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS order_items (id INTEGER PRIMARY KEY, order_id INTEGER, product_id INTEGER, product_name TEXT, unit_price_pence INTEGER, quantity INTEGER, preferences TEXT, florist_choice INTEGER, voucher_method TEXT);
        CREATE TABLE IF NOT EXISTS consultations (id INTEGER PRIMARY KEY, name TEXT, email TEXT, phone TEXT, event_type TEXT, event_date TEXT, venue TEXT, budget TEXT, message TEXT, submitted_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS newsletter (id INTEGER PRIMARY KEY, email TEXT UNIQUE, subscribed_at TEXT DEFAULT CURRENT_TIMESTAMP);
        """)
        for column, typ in [('postcode','TEXT'),('am_delivery','INTEGER DEFAULT 0'),('delivery_pence','INTEGER DEFAULT 0')]:
            if column not in {r[1] for r in c.execute('PRAGMA table_info(orders)')}:
                c.execute(f'ALTER TABLE orders ADD COLUMN {column} {typ}')
        for column, typ in [('florist_choice','INTEGER DEFAULT 0'),('voucher_method','TEXT')]:
            if column not in {r[1] for r in c.execute('PRAGMA table_info(order_items)')}:
                c.execute(f'ALTER TABLE order_items ADD COLUMN {column} {typ}')
        if not c.execute('SELECT 1 FROM products LIMIT 1').fetchone():
            c.executemany('INSERT INTO products(slug,name,description,price_pence,product_type,sort_order) VALUES (?,?,?,?,?,?)', [
                ('tier-1','Tier 1 flowers','A seasonal bouquet, made with care.',2500,'flower',1),
                ('tier-2','Tier 2 flowers','A fuller hand-tied bouquet.',3500,'flower',2),
                ('tier-3','Tier 3 flowers','A generous seasonal arrangement.',5000,'flower',3),
                ('voucher-25','£25 gift voucher','Choose a digital voucher, delivery or collection.',2500,'voucher',4),
                ('voucher-50','£50 gift voucher','Choose a digital voucher, delivery or collection.',5000,'voucher',5)])
        # Preserve existing product photos, prices and IDs while renaming old endpoints.
        for old, new, title in [('small-bouquet','tier-1','Tier 1 flowers'), ('hand-tied-bouquet','tier-2','Tier 2 flowers'), ('large-bouquet','tier-3','Tier 3 flowers')]:
            if c.execute('SELECT 1 FROM products WHERE slug=?',(old,)).fetchone() and not c.execute('SELECT 1 FROM products WHERE slug=?',(new,)).fetchone():
                c.execute('UPDATE products SET slug=?, name=? WHERE slug=?',(new,title,old))
        for slot in ('hero','wedding','funeral','about'):
            c.execute('INSERT OR IGNORE INTO content_images(slot,image) VALUES (?,?)',(slot,''))


def admin_required():
    if not session.get('admin_authenticated'): abort(401)
    session.permanent=True; session.modified=True


def image_path(name):
    return name if name and name in {p.name for p in IMAGES.iterdir() if p.is_file()} else ''


def cart_details():
    raw=session.get('basket',[])
    if not raw: return [],0
    ids=[int(x['product_id']) for x in raw]
    with connect() as c:
        products={r['id']:r for r in c.execute('SELECT * FROM products WHERE id IN ('+','.join('?' for _ in ids)+')',ids)}
    lines=[]; total=0
    for i,x in enumerate(raw):
        p=products.get(int(x['product_id']))
        if not p: continue
        q=max(1,min(10,int(x['quantity']))); cost=p['price_pence']*q; total+=cost
        lines.append(dict(index=i,product=p,quantity=q,preferences=x.get('preferences',''),florist_choice=bool(x.get('florist_choice')),voucher_method=x.get('voucher_method',''),cost=cost))
    return lines,total


@app.context_processor
def context(): return {'basket_count':sum(int(x['quantity']) for x in session.get('basket',[]))}


@app.get('/')
def home():
    with connect() as c:
        flowers=c.execute("SELECT * FROM products WHERE product_type='flower' AND active=1 ORDER BY sort_order,id").fetchall()
        vouchers=c.execute("SELECT * FROM products WHERE product_type='voucher' AND active=1 ORDER BY sort_order,id").fetchall()
        images={r['slot']:r['image'] for r in c.execute('SELECT * FROM content_images')}
    return render_template('index.html',flowers=flowers,vouchers=vouchers,images=images,subscribed=request.args.get('subscribed')=='1')


@app.get('/order/<slug>')
def order_product(slug):
    with connect() as c: p=c.execute('SELECT * FROM products WHERE slug=? AND active=1',(slug,)).fetchone()
    if not p: abort(404)
    return render_template('order_product.html',product=p)


@app.post('/basket/add/<int:product_id>')
def add_basket(product_id):
    with connect() as c: p=c.execute('SELECT * FROM products WHERE id=? AND active=1',(product_id,)).fetchone()
    if not p: abort(404)
    try: quantity=max(1,min(10,int(request.form.get('quantity','1'))))
    except ValueError: quantity=1
    voucher_method=request.form.get('voucher_method','collection') if p['product_type']=='voucher' else ''
    if voucher_method not in ('collection','delivery','evoucher'): voucher_method='collection'
    b=session.get('basket',[])
    b.append({'product_id':product_id,'quantity':quantity,'preferences':request.form.get('preferences','')[:1000], 'florist_choice':p['product_type']=='flower' and request.form.get('florist_choice')=='on','voucher_method':voucher_method})
    session['basket']=b
    return redirect(url_for('basket'))


@app.get('/basket')
def basket():
    lines,total=cart_details()
    return render_template('basket.html',lines=lines,total=total)


@app.post('/basket/remove/<int:index>')
def remove_basket(index):
    b=session.get('basket',[])
    if 0<=index<len(b): b.pop(index); session['basket']=b
    return redirect(url_for('basket'))


def delivery_quote(fulfilment,am):
    return DELIVERY_RATES.get(fulfilment,0)+(AM_EXTRA if am and fulfilment!='collection' else 0)


def delivery_error(fulfilment,day,am):
    if fulfilment=='collection': return None
    if not day: return 'Choose a delivery date.'
    try: d=date.fromisoformat(day)
    except ValueError: return 'Enter a valid delivery date.'
    now=datetime.now()
    if d<now.date(): return 'The delivery date cannot be in the past.'
    if d.weekday() in (6,0): return 'Delivery is available Tuesday to Saturday only.'
    if d==now.date() and now.hour>=12: return 'Same-day delivery orders must be placed before 12 noon.'
    if am and d==now.date(): return 'Guaranteed morning delivery is not available for same-day orders.'
    return None


@app.route('/checkout',methods=['GET','POST'])
def checkout():
    lines,subtotal=cart_details()
    if not lines: return redirect(url_for('basket'))
    if request.method=='POST':
        f=request.form; fulfilment=f.get('fulfilment','collection'); am=f.get('am_delivery')=='on'
        if fulfilment not in DELIVERY_RATES: fulfilment='collection'
        error=delivery_error(fulfilment,f.get('requested_date',''),am)
        if fulfilment!='collection' and not f.get('postcode','').strip(): error=error or 'Enter your delivery postcode.'
        if not all(f.get(x,'').strip() for x in ('name','email','phone')): error=error or 'Name, email and phone are required.'
        if error: return render_template('checkout.html',lines=lines,subtotal=subtotal,rates=DELIVERY_RATES,am_extra=AM_EXTRA,form=f,error=error),400
        shipping=delivery_quote(fulfilment,am); total=subtotal+shipping
        number='DF-'+uuid4().hex[:8].upper()
        with connect() as c:
            cursor=c.execute('INSERT INTO orders(order_number,customer_name,email,phone,fulfilment,address,postcode,requested_date,am_delivery,delivery_pence,total_pence) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                (number,f['name'].strip(),f['email'].strip(),f['phone'].strip(),fulfilment,f.get('address',''),f.get('postcode',''),f.get('requested_date',''),int(am),shipping,total))
            c.executemany('INSERT INTO order_items(order_id,product_id,product_name,unit_price_pence,quantity,preferences,florist_choice,voucher_method) VALUES (?,?,?,?,?,?,?,?)',
                [(cursor.lastrowid,x['product']['id'],x['product']['name'],x['product']['price_pence'],x['quantity'],x['preferences'],int(x['florist_choice']),x['voucher_method']) for x in lines])
        # Shopify checkout is only offered when every variant has been explicitly mapped.
        try:
            checkout_url=shopify_checkout(lines,f,fulfilment,am,shipping,number)
        except Exception:
            app.logger.exception('Shopify checkout unavailable')
            checkout_url=None
        session['basket']=[]
        return render_template('order_complete.html',number=number,checkout_url=checkout_url)
    return render_template('checkout.html',lines=lines,subtotal=subtotal,rates=DELIVERY_RATES,am_extra=AM_EXTRA,form={})


def shopify_checkout(lines,form,fulfilment,am,shipping,number):
    shop=os.environ.get('SHOPIFY_STORE_DOMAIN','').strip()
    token=os.environ.get('SHOPIFY_STOREFRONT_TOKEN','').strip()
    if not shop or not token: return None
    variants={}
    for line in lines:
        slug=line['product']['slug']
        raw=os.environ.get('SHOPIFY_VARIANT_'+slug.upper().replace('-','_'),'').strip()
        if not raw: return None
        variants[slug]=raw if raw.startswith('gid://') else 'gid://shopify/ProductVariant/'+raw
    cart_lines=[]
    for x in lines:
        attrs=[{'key':'Preferences','value':x['preferences'] or 'None'}, {'key':'Florist choice','value':'Yes' if x['florist_choice'] else 'No'}]
        if x['voucher_method']: attrs.append({'key':'Voucher fulfilment','value':x['voucher_method']})
        cart_lines.append({'merchandiseId':variants[x['product']['slug']],'quantity':x['quantity'],'attributes':attrs})
    attributes=[{'key':'Dill order reference','value':number},{'key':'Requested fulfilment','value':fulfilment},{'key':'Requested date','value':form.get('requested_date','')},{'key':'Delivery postcode','value':form.get('postcode','')},{'key':'Guaranteed AM requested','value':'Yes' if am else 'No'},{'key':'Indicative delivery charge GBP','value':f'{shipping/100:.2f}'}]
    query='mutation CreateCart($input:CartInput!){cartCreate(input:$input){cart{checkoutUrl}userErrors{field message}}}'
    payload=json.dumps({'query':query,'variables':{'input':{'lines':cart_lines,'attributes':attributes,'buyerIdentity':{'email':form['email']}}}}).encode()
    req=urllib.request.Request(f'https://{shop}/api/2026-10/graphql.json',data=payload,headers={'Content-Type':'application/json','X-Shopify-Storefront-Access-Token':token})
    with urllib.request.urlopen(req,timeout=10) as response: result=json.load(response)
    errors=result.get('errors') or result.get('data',{}).get('cartCreate',{}).get('userErrors')
    if errors: raise RuntimeError(str(errors))
    return result['data']['cartCreate']['cart']['checkoutUrl']


@app.post('/newsletter')
def newsletter():
    email=request.form.get('email','').strip().lower()
    if email:
        with connect() as c: c.execute('INSERT OR IGNORE INTO newsletter(email) VALUES (?)',(email,))
    return redirect(url_for('home',subscribed='1')+'#newsletter')


@app.route('/consultation/<kind>',methods=['GET','POST'])
def consultation(kind):
    if kind not in ('weddings-events','funerals'): abort(404)
    if request.method=='POST':
        f=request.form
        if not f.get('name') or not f.get('email'):
            return render_template('consultation.html',kind=kind,form=f,error='Name and email are required.'),400
        with connect() as c:
            c.execute('INSERT INTO consultations(name,email,phone,event_type,event_date,venue,budget,message) VALUES (?,?,?,?,?,?,?,?)',
                (f['name'],f['email'],f.get('phone',''),kind,f.get('event_date',''),f.get('venue',''),f.get('budget',''),f.get('message','')))
        return render_template('consultation_sent.html')
    return render_template('consultation.html',kind=kind,form={})


@app.get('/seasonal')
def seasonal(): return render_template('seasonal.html')


@app.get('/wedding-gallery')
def wedding_gallery():
    base=IMAGES/'wedding-events'; groups=[]
    if base.exists():
        for folder in sorted(p for p in base.iterdir() if p.is_dir()):
            photos=[p.relative_to(BASE/'static').as_posix() for p in sorted(folder.iterdir()) if p.suffix.lower() in ('.png','.jpg','.jpeg','.webp') and p.is_file()]
            if photos: groups.append((folder.name,photos))
    return render_template('wedding_gallery.html',groups=groups)


@app.post('/api/admin/login')
def login():
    if (request.get_json(silent=True) or {}).get('key')!=os.environ.get('DILL_ADMIN_KEY','change-me'):
        session.clear();return jsonify(error='Incorrect password'),401
    session.clear();session['admin_authenticated']=True;session.permanent=True
    return jsonify(ok=True)


@app.post('/api/admin/logout')
def logout(): session.clear();return jsonify(ok=True)


@app.get('/api/admin/status')
def status(): return jsonify(authenticated=bool(session.get('admin_authenticated')))


@app.post('/api/images/upload')
def upload():
    admin_required(); f=request.files.get('image')
    if not f or not f.filename: return jsonify(error='Choose a file'),400
    name=secure_filename(f.filename); ext=Path(name).suffix.lower()
    if ext not in ('.png','.jpg','.jpeg','.webp'):return jsonify(error='PNG, JPG or WebP only'),400
    name=uuid4().hex[:10]+ext;f.save(IMAGES/name)
    return jsonify(filename=name)


@app.patch('/api/content-image/<slot>')
def content_image(slot):
    admin_required()
    if slot not in ('hero','wedding','funeral','about'): abort(404)
    image=(request.get_json(silent=True) or {}).get('image','')
    if image and not image_path(image): return jsonify(error='Image not found'),400
    with connect() as c:c.execute('UPDATE content_images SET image=? WHERE slot=?',(image,slot))
    return jsonify(ok=True)


@app.patch('/api/products/<int:pid>')
def edit_product(pid):
    admin_required(); d=request.get_json(silent=True) or {}; updates={}
    for field in ('name','description','image'):
        if field in d:updates[field]=str(d[field]).strip()
    if 'price' in d: updates['price_pence']=round(float(d['price'])*100)
    if 'active' in d: updates['active']=int(bool(d['active']))
    if not updates:return jsonify(error='Nothing to update'),400
    with connect() as c:c.execute('UPDATE products SET '+','.join(k+'=?' for k in updates)+' WHERE id=?',[*updates.values(),pid])
    return jsonify(ok=True)


@app.get('/health')
def health():return jsonify(ok=True)

init_db()
if __name__=='__main__':app.run(debug=True)
