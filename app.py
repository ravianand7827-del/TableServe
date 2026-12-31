import os, secrets
from datetime import datetime, timezone
from functools import wraps
from flask import Flask, render_template, request, jsonify, redirect, url_for, session, abort
from flask_sqlalchemy import SQLAlchemy
from flask_socketio import SocketIO
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from werkzeug.security import generate_password_hash, check_password_hash
from dotenv import load_dotenv
load_dotenv()

app = Flask(__name__)
app.config['SECRET_KEY'] = os.getenv('SECRET_KEY', 'change-this-secret-before-deployment')
db_url = os.getenv('DATABASE_URL', 'sqlite:///tableserve-dev.db')
if db_url.startswith('postgres://'): db_url = db_url.replace('postgres://', 'postgresql://', 1)
app.config['SQLALCHEMY_DATABASE_URI'] = db_url
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {'pool_pre_ping': True, 'pool_recycle': 280}
db = SQLAlchemy(app)
socketio = SocketIO(app, cors_allowed_origins=os.getenv('CORS_ORIGINS', '*'), async_mode='threading')

class Table(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    number = db.Column(db.String(20), unique=True, nullable=False)
    token = db.Column(db.String(48), unique=True, nullable=False, default=lambda: secrets.token_urlsafe(18))
    active = db.Column(db.Boolean, default=True, nullable=False)

class MenuItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    category = db.Column(db.String(80), nullable=False, default='Main course')
    description = db.Column(db.String(300), default='')
    price = db.Column(db.Integer, nullable=False)  # INR paise-free whole rupees
    image_url = db.Column(db.String(500), default='')
    available = db.Column(db.Boolean, default=True, nullable=False)

class Order(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    public_id = db.Column(db.String(16), unique=True, nullable=False, default=lambda: secrets.token_hex(4).upper())
    table_id = db.Column(db.Integer, db.ForeignKey('table.id'), nullable=False, index=True)
    customer_name = db.Column(db.String(100), default='Guest')
    whatsapp = db.Column(db.String(20), default='')
    status = db.Column(db.String(24), default='New', nullable=False, index=True)
    total = db.Column(db.Integer, nullable=False)
    notes = db.Column(db.String(500), default='')
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), index=True)
    items = db.relationship('OrderItem', cascade='all, delete-orphan', lazy=True)
    table = db.relationship('Table')

class OrderItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('order.id'), nullable=False, index=True)
    menu_item_id = db.Column(db.Integer, db.ForeignKey('menu_item.id'), nullable=False)
    item_name = db.Column(db.String(120), nullable=False)
    unit_price = db.Column(db.Integer, nullable=False)
    quantity = db.Column(db.Integer, nullable=False)

class ServiceRequest(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    table_id = db.Column(db.Integer, db.ForeignKey('table.id'), nullable=False, index=True)
    kind = db.Column(db.String(30), nullable=False)
    note = db.Column(db.String(250), default='')
    status = db.Column(db.String(20), default='Open', nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    table = db.relationship('Table')

class Review(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('order.id'), nullable=False, unique=True)
    stars = db.Column(db.Integer, nullable=False)
    comment = db.Column(db.String(500), default='')
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

ADMIN_USER = os.getenv('ADMIN_USER', 'admin')
ADMIN_PASSWORD_HASH = os.getenv('ADMIN_PASSWORD_HASH', '')
def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get('admin'): return redirect(url_for('login', next=request.path))
        return fn(*args, **kwargs)
    return wrapper

def order_json(o):
    return {'id': o.public_id, 'table': o.table.number, 'status': o.status, 'total': o.total,
            'notes': o.notes, 'created_at': o.created_at.isoformat(),
            'items': [{'name': x.item_name, 'quantity': x.quantity, 'price': x.unit_price} for x in o.items]}

@app.get('/')
def home(): return render_template('home.html')

@app.get('/t/<token>')
def customer_menu(token):
    table = Table.query.filter_by(token=token, active=True).first_or_404()
    items = MenuItem.query.filter_by(available=True).order_by(MenuItem.category, MenuItem.name).all()
    categories = sorted({i.category for i in items})
    return render_template('menu.html', table=table, items=items, categories=categories)

@app.post('/api/orders')
def create_order():
    data = request.get_json(silent=True) or {}
    table = Table.query.filter_by(token=data.get('table_token'), active=True).first()
    if not table: return jsonify(error='This table QR code is invalid or inactive.'), 404
    raw_items = data.get('items') or []
    if not raw_items or len(raw_items) > 40: return jsonify(error='Please add between 1 and 40 menu items.'), 400
    ids = [int(x.get('id', 0)) for x in raw_items]
    menu = {m.id: m for m in MenuItem.query.filter(MenuItem.id.in_(ids), MenuItem.available.is_(True)).all()}
    lines, total = [], 0
    for row in raw_items:
        try: item_id, qty = int(row['id']), int(row['quantity'])
        except (KeyError, TypeError, ValueError): return jsonify(error='Invalid cart item.'), 400
        if item_id not in menu or qty < 1 or qty > 20: return jsonify(error='A menu item is unavailable or quantity is invalid.'), 400
        item = menu[item_id]; total += item.price * qty
        lines.append((item, qty))
    if total > 200000: return jsonify(error='Order total is above the allowed limit.'), 400
    # One database transaction keeps each customer's order and line items together.
    try:
        order = Order(table_id=table.id, customer_name=(data.get('name') or 'Guest')[:100],
                      whatsapp=(data.get('whatsapp') or '')[:20], total=total, notes=(data.get('notes') or '')[:500])
        db.session.add(order); db.session.flush()
        for item, qty in lines:
            db.session.add(OrderItem(order_id=order.id, menu_item_id=item.id, item_name=item.name, unit_price=item.price, quantity=qty))
        db.session.commit()
    except Exception:
        db.session.rollback(); app.logger.exception('Order transaction failed')
        return jsonify(error='Order could not be saved. Please try again.'), 503
    payload = order_json(order)
    socketio.emit('new_order', payload, namespace='/live')
    return jsonify(order_id=order.public_id, total=total, status=order.status), 201

@app.get('/api/orders/<public_id>')
def order_status(public_id):
    order = Order.query.filter_by(public_id=public_id).first_or_404()
    return jsonify(order_json(order))

@app.post('/api/service')
def service_request():
    data = request.get_json(silent=True) or {}
    table = Table.query.filter_by(token=data.get('table_token'), active=True).first()
    kind = data.get('kind')
    if not table or kind not in {'Waiter', 'Cleaning', 'Bill'}: return jsonify(error='Invalid service request.'), 400
    req = ServiceRequest(table_id=table.id, kind=kind, note=(data.get('note') or '')[:250])
    db.session.add(req); db.session.commit()
    socketio.emit('new_service', {'id': req.id, 'table': table.number, 'kind': kind, 'note': req.note}, namespace='/live')
    return jsonify(message=f'{kind} request sent to staff.'), 201

@app.get('/review/<public_id>')
def review_page(public_id):
    order = Order.query.filter_by(public_id=public_id).first_or_404()
    if order.status != 'Served': abort(403)
    return render_template('review.html', order=order)

@app.post('/api/review/<public_id>')
def submit_review(public_id):
    order = Order.query.filter_by(public_id=public_id).first_or_404()
    data = request.get_json(silent=True) or {}; stars = data.get('stars')
    if order.status != 'Served' or not isinstance(stars, int) or stars not in range(1, 6): return jsonify(error='Review not available.'), 400
    if Review.query.filter_by(order_id=order.id).first(): return jsonify(error='A review has already been submitted.'), 409
    db.session.add(Review(order_id=order.id, stars=stars, comment=(data.get('comment') or '')[:500])); db.session.commit()
    return jsonify(message='Thank you for your feedback!')

@app.route('/login', methods=['GET', 'POST'])
def login():
    error = None
    if request.method == 'POST':
        if not ADMIN_PASSWORD_HASH: error = 'Set ADMIN_PASSWORD_HASH in your environment before using admin login.'
        elif request.form.get('username') == ADMIN_USER and check_password_hash(ADMIN_PASSWORD_HASH, request.form.get('password', '')):
            session['admin'] = True; return redirect(request.args.get('next') or url_for('admin'))
        else: error = 'Incorrect username or password.'
    return render_template('login.html', error=error)

@app.post('/logout')
def logout(): session.clear(); return redirect(url_for('home'))

@app.get('/admin')
@admin_required
def admin():
    orders = Order.query.order_by(Order.created_at.desc()).limit(60).all()
    services = ServiceRequest.query.filter_by(status='Open').order_by(ServiceRequest.created_at.desc()).all()
    items = MenuItem.query.order_by(MenuItem.category, MenuItem.name).all()
    tables = Table.query.order_by(Table.number).all()
    reviews = Review.query.order_by(Review.created_at.desc()).limit(20).all()
    today = datetime.now(timezone.utc).date()
    sales = db.session.query(func.coalesce(func.sum(Order.total), 0)).filter(func.date(Order.created_at) == today, Order.status == 'Served').scalar()
    return render_template('admin.html', orders=orders, services=services, items=items, tables=tables, reviews=reviews, sales=sales)

@app.post('/admin/order/<int:order_id>/status')
@admin_required
def update_order(order_id):
    order = db.get_or_404(Order, order_id); status = request.form.get('status')
    if status not in {'Accepted', 'Preparing', 'Ready', 'Served', 'Cancelled'}: abort(400)
    order.status = status; db.session.commit(); payload = order_json(order)
    socketio.emit('order_update', payload, namespace='/live')
    if status == 'Served' and order.whatsapp:
        app.logger.info('Review message eligible for WhatsApp send: order=%s phone=%s', order.public_id, order.whatsapp)
    return redirect(url_for('admin'))

@app.post('/admin/service/<int:req_id>/done')
@admin_required
def close_service(req_id):
    req = db.get_or_404(ServiceRequest, req_id); req.status = 'Done'; db.session.commit(); return redirect(url_for('admin'))

@app.post('/admin/menu')
@admin_required
def add_menu_item():
    try:
        item = MenuItem(name=request.form['name'][:120], category=request.form['category'][:80], description=request.form.get('description','')[:300], price=int(request.form['price']), image_url=request.form.get('image_url','')[:500])
        if item.price < 1: raise ValueError()
        db.session.add(item); db.session.commit()
    except (ValueError, KeyError): db.session.rollback(); abort(400)
    return redirect(url_for('admin'))

@app.post('/admin/menu/<int:item_id>/toggle')
@admin_required
def toggle_menu_item(item_id):
    item = db.get_or_404(MenuItem, item_id); item.available = not item.available; db.session.commit(); return redirect(url_for('admin'))

@app.post('/admin/tables')
@admin_required
def add_table():
    number = (request.form.get('number') or '').strip()[:20]
    if not number: abort(400)
    db.session.add(Table(number=number))
    try: db.session.commit()
    except IntegrityError: db.session.rollback(); abort(409)
    return redirect(url_for('admin'))

@app.get('/admin/qr/<int:table_id>')
@admin_required
def table_qr(table_id):
    table = db.get_or_404(Table, table_id)
    from flask import make_response
    import qrcode, io
    url = request.url_root.rstrip('/') + url_for('customer_menu', token=table.token)
    img = qrcode.make(url); out = io.BytesIO(); img.save(out, format='PNG')
    response = make_response(out.getvalue()); response.headers['Content-Type'] = 'image/png'; response.headers['Content-Disposition'] = f'attachment; filename=table-{table.number}-qr.png'; return response

@app.get('/kitchen')
@admin_required
def kitchen():
    orders = Order.query.filter(Order.status.in_(['New','Accepted','Preparing','Ready'])).order_by(Order.created_at.asc()).all()
    return render_template('kitchen.html', orders=orders)

@app.get('/health')
def health(): return jsonify(status='ok')

with app.app_context():
    db.create_all()
    if Table.query.count() == 0:
        for n in range(1, 6): db.session.add(Table(number=f'{n:02d}'))
        db.session.commit()
    if MenuItem.query.count() == 0:
        db.session.add_all([
            MenuItem(name='Classic Margherita Pizza', category='Pizza', description='Tomato, mozzarella and fresh basil', price=299),
            MenuItem(name='Paneer Tikka', category='Starters', description='Char-grilled paneer with house spices', price=249),
            MenuItem(name='Veg Hakka Noodles', category='Chinese', description='Wok-tossed noodles and vegetables', price=219),
            MenuItem(name='Crispy French Fries', category='Sides', description='Golden fries with seasoning', price=129),
            MenuItem(name='Cold Coffee', category='Drinks', description='Chilled coffee with milk', price=149),
        ]); db.session.commit()

if __name__ == '__main__':
    socketio.run(app, host='0.0.0.0', port=int(os.getenv('PORT', 5000)), debug=False)
