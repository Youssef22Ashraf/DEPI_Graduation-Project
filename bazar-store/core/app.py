from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import os
import re
import uuid

from dotenv import load_dotenv
from flask import Flask, abort, jsonify, render_template, request
from psycopg2.extras import RealDictCursor

from db import database_connection

load_dotenv(Path(__file__).resolve().parents[2] / ".env.development.local")

app = Flask(
    __name__,
    template_folder="templates",
    static_folder=None if os.getenv("VERCEL") else "static",
)

EMAIL_PATTERN = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
PAYMENT_METHODS = {"cash_on_delivery", "bank_transfer"}
MAX_CART_LINES = 50
MAX_ITEM_QUANTITY = 50
MAX_ORDER_QUANTITY = 100


def normalize_slug(value):
    return re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")


def serialize_book(row):
    book = dict(row)
    book["price"] = float(book["price"])
    return book


def load_categories(cursor):
    cursor.execute("SELECT DISTINCT topic FROM books ORDER BY topic")
    topics = [row["topic"] for row in cursor.fetchall()]
    return [{"name": topic, "slug": normalize_slug(topic)} for topic in topics]


def load_books(cursor, query=None, topic=None, ids=None):
    clauses = []
    params = []
    if query:
        term = query.casefold()
        clauses.append("(POSITION(%s IN LOWER(title)) > 0 OR POSITION(%s IN LOWER(author)) > 0 OR POSITION(%s IN LOWER(topic)) > 0)")
        params.extend([term, term, term])
    if topic is not None:
        clauses.append("topic = %s")
        params.append(topic)
    if ids is not None:
        clauses.append("id = ANY(%s)")
        params.append(ids)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    cursor.execute(f"SELECT id, title, author, price, quantity, topic, description FROM books{where} ORDER BY title", params)
    return [serialize_book(row) for row in cursor.fetchall()]


def categories_for_store():
    with database_connection() as connection:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            return load_categories(cursor)


def browse_page(query=""):
    with database_connection() as connection:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            books = load_books(cursor, query=query or None)
            categories = load_categories(cursor)
    return render_template(
        "browse.html",
        page_title="Browse books",
        books=books,
        categories=categories,
        query=query,
        active_nav="browse",
    )


@app.after_request
def add_security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy-Report-Only"] = (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; "
        "script-src 'self'; connect-src 'self'; font-src 'self'"
    )
    if request.headers.get("X-Forwarded-Proto", "").split(",", 1)[0].strip() == "https":
        response.headers["Strict-Transport-Security"] = "max-age=63072000"
    return response


@app.route("/")
@app.route("/browse")
def index():
    query = request.args.get("q", "").strip()[:100]
    return browse_page(query)


@app.route("/category/<category_slug>")
def category_page(category_slug):
    with database_connection() as connection:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            categories = load_categories(cursor)
            category = next((item for item in categories if item["slug"] == category_slug), None)
            if category is None:
                abort(404)
            books = load_books(cursor, topic=category["name"])
    return render_template(
        "category.html",
        page_title=category["name"],
        category=category,
        books=books,
        categories=categories,
        active_nav=category_slug,
    )


@app.route("/book/<int:book_id>")
def book_page(book_id):
    with database_connection() as connection:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                "SELECT id, title, author, price, quantity, topic, description FROM books WHERE id = %s",
                (book_id,),
            )
            row = cursor.fetchone()
            if row is None:
                abort(404)
            book = serialize_book(row)
            categories = load_categories(cursor)
    return render_template(
        "book_detail.html",
        page_title=book["title"],
        book=book,
        categories=categories,
        active_nav=normalize_slug(book["topic"]),
    )


@app.route("/cart")
def cart_page():
    return render_template("cart.html", page_title="Your cart", categories=categories_for_store(), active_nav="cart")


@app.route("/orders")
def orders_page():
    email = request.args.get("email", "").strip()[:254]
    return render_template("orders.html", page_title="Order history", categories=categories_for_store(), initial_email=email, active_nav="orders")


@app.route("/api/books")
def books_api():
    query = request.args.get("q", "").strip()[:100]
    ids_param = request.args.get("ids")
    ids = None
    if ids_param is not None:
        try:
            raw_ids = ids_param.split(",")
            if not raw_ids or len(raw_ids) > MAX_ORDER_QUANTITY:
                raise ValueError
            ids = list({int(value) for value in raw_ids})
            if any(value <= 0 for value in ids):
                raise ValueError
        except ValueError:
            return jsonify({"error": "Book IDs must be positive integers."}), 400
    with database_connection() as connection:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            books = load_books(cursor, query=query or None, ids=ids)
    return jsonify({"books": books})


@app.route("/api/books/<int:book_id>")
def book_api(book_id):
    with database_connection() as connection:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                "SELECT id, title, author, price, quantity, topic, description FROM books WHERE id = %s",
                (book_id,),
            )
            row = cursor.fetchone()
    if row is None:
        return jsonify({"error": "Book not found."}), 404
    return jsonify({"book": serialize_book(row)})


def validate_checkout(payload):
    if not isinstance(payload, dict):
        return None, "Checkout data must be an object."

    items = payload.get("items")
    if not isinstance(items, list) or not items or len(items) > MAX_CART_LINES:
        return None, f"Add between 1 and {MAX_CART_LINES} different books to your cart."

    quantities = {}
    total_quantity = 0
    for item in items:
        if not isinstance(item, dict):
            return None, "Each cart item must include a book ID and quantity."
        book_id = item.get("id")
        quantity = item.get("quantity")
        if isinstance(book_id, bool) or not isinstance(book_id, int) or book_id <= 0:
            return None, "Each book ID must be a positive integer."
        if isinstance(quantity, bool) or not isinstance(quantity, int) or not 1 <= quantity <= MAX_ITEM_QUANTITY:
            return None, f"Each quantity must be between 1 and {MAX_ITEM_QUANTITY}."
        quantities[book_id] = quantities.get(book_id, 0) + quantity
        total_quantity += quantity
    if total_quantity > MAX_ORDER_QUANTITY or any(qty > MAX_ITEM_QUANTITY for qty in quantities.values()):
        return None, f"An order can contain at most {MAX_ORDER_QUANTITY} copies in total."

    email = payload.get("customer_email", "")
    if not isinstance(email, str):
        return None, "Enter a valid email address."
    email = email.strip().lower()
    if len(email) > 254 or not EMAIL_PATTERN.fullmatch(email):
        return None, "Enter a valid email address."

    address = payload.get("shipping_address", "")
    if not isinstance(address, str):
        return None, "Enter a shipping address."
    address = address.strip()
    if not 5 <= len(address) <= 500:
        return None, "Shipping address must be between 5 and 500 characters."

    payment_method = payload.get("payment_method")
    if payment_method not in PAYMENT_METHODS:
        return None, "Choose cash on delivery or bank transfer."

    phone = payload.get("phone_number", "")
    if not isinstance(phone, str) or len(phone.strip()) > 32:
        return None, "Phone number must be 32 characters or fewer."

    try:
        idempotency_key = str(uuid.UUID(str(payload.get("idempotency_key", ""))))
    except (ValueError, TypeError, AttributeError):
        return None, "Refresh your cart and try checkout again."

    return {
        "items": quantities,
        "customer_email": email,
        "shipping_address": address,
        "payment_method": payment_method,
        "phone_number": phone.strip() or None,
        "idempotency_key": idempotency_key,
    }, None


@app.route("/api/checkout", methods=["POST"])
def checkout_api():
    payload, error = validate_checkout(request.get_json(silent=True))
    if error:
        return jsonify({"error": error}), 400

    try:
        with database_connection() as connection:
            with connection.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (payload["idempotency_key"],))
                cursor.execute(
                    "SELECT order_id, total_amount, customer_email FROM orders WHERE idempotency_key = %s",
                    (payload["idempotency_key"],),
                )
                existing = cursor.fetchone()
                if existing:
                    if payload["customer_email"] != existing["customer_email"]:
                        return jsonify({"error": "This checkout key is already in use."}), 409
                    connection.commit()
                    return jsonify({"success": True, "order_id": existing["order_id"], "total": float(existing["total_amount"]), "replayed": True})

                book_ids = sorted(payload["items"])
                cursor.execute(
                    "SELECT id, title, author, price, quantity, topic FROM books WHERE id = ANY(%s) ORDER BY id FOR UPDATE",
                    (book_ids,),
                )
                books = {row["id"]: dict(row) for row in cursor.fetchall()}
                if len(books) != len(book_ids):
                    return jsonify({"error": "One or more books are no longer available."}), 404
                for book_id, quantity in payload["items"].items():
                    if books[book_id]["quantity"] < quantity:
                        return jsonify({"error": f"Not enough stock for {books[book_id]['title']}."}), 409

                category_counts = {}
                for book_id, quantity in payload["items"].items():
                    topic = books[book_id]["topic"]
                    category_counts[topic] = category_counts.get(topic, 0) + quantity

                subtotal = Decimal("0.00")
                discount = Decimal("0.00")
                lines = []
                for book_id in book_ids:
                    book = books[book_id]
                    quantity = payload["items"][book_id]
                    unit_price = Decimal(book["price"])
                    line_subtotal = unit_price * quantity
                    line_discount = (
                        (line_subtotal * Decimal("0.15")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                        if category_counts[book["topic"]] >= 2
                        else Decimal("0.00")
                    )
                    subtotal += line_subtotal
                    discount += line_discount
                    lines.append((book, quantity, unit_price, line_subtotal - line_discount))

                total = subtotal - discount
                order_id = f"ORD-{uuid.uuid4().hex.upper()}"
                cursor.execute(
                    "INSERT INTO orders (order_id, idempotency_key, customer_email, shipping_address, payment_method, phone_number, subtotal, discount_amount, total_amount) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (order_id, payload["idempotency_key"], payload["customer_email"], payload["shipping_address"], payload["payment_method"], payload["phone_number"], subtotal, discount, total),
                )
                for book, quantity, unit_price, line_total in lines:
                    cursor.execute(
                        "UPDATE books SET quantity = quantity - %s WHERE id = %s AND quantity >= %s",
                        (quantity, book["id"], quantity),
                    )
                    if cursor.rowcount != 1:
                        raise RuntimeError("Inventory changed during checkout.")
                    cursor.execute(
                        "INSERT INTO order_items (order_id, item_id, title, author, quantity, unit_price, line_total) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                        (order_id, book["id"], book["title"], book["author"], quantity, unit_price, line_total),
                    )
            connection.commit()
        return jsonify({"success": True, "order_id": order_id, "subtotal": float(subtotal), "discount": float(discount), "total": float(total), "payment_status": "due_offline"}), 201
    except Exception:
        app.logger.exception("Checkout could not be completed")
        return jsonify({"error": "Checkout is temporarily unavailable. Please try again."}), 503


def valid_email(value):
    if not isinstance(value, str):
        return None
    email = value.strip().lower()
    if len(email) > 254 or not EMAIL_PATTERN.fullmatch(email):
        return None
    return email


@app.route("/api/orders")
def orders_api():
    email = valid_email(request.args.get("email", ""))
    order_id = request.args.get("order_id", "").strip().upper()
    if not email:
        return jsonify({"error": "Enter the email address used when placing the order."}), 400
    if not re.fullmatch(r"ORD-[A-F0-9]{32}", order_id):
        return jsonify({"error": "Enter the order number from your confirmation."}), 400
    with database_connection() as connection:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                "SELECT orders.order_id, orders.created_at AS order_date, orders.subtotal, orders.discount_amount, orders.total_amount, orders.payment_method, COUNT(order_items.id) AS item_count FROM orders JOIN order_items USING (order_id) WHERE lower(orders.customer_email) = %s AND orders.order_id = %s GROUP BY orders.order_id LIMIT 1",
                (email, order_id),
            )
            orders = []
            for row in cursor.fetchall():
                order = dict(row)
                order["order_date"] = order["order_date"].isoformat()
                for field in ("subtotal", "discount_amount", "total_amount"):
                    order[field] = float(order[field])
                orders.append(order)
    return jsonify({"orders": orders})


@app.route("/api/orders/<order_id>")
def order_detail_api(order_id):
    email = valid_email(request.args.get("email", ""))
    if not email:
        return jsonify({"error": "Enter the email address used when placing the order."}), 400
    with database_connection() as connection:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                "SELECT order_id, created_at AS order_date, subtotal, discount_amount, total_amount, payment_method FROM orders WHERE order_id = %s AND lower(customer_email) = %s",
                (order_id[:40], email),
            )
            order_row = cursor.fetchone()
            if order_row is None:
                return jsonify({"error": "Order not found for that email."}), 404
            cursor.execute(
                "SELECT item_id, title, author, quantity, unit_price, line_total FROM order_items WHERE order_id = %s ORDER BY id",
                (order_id[:40],),
            )
            items = []
            for row in cursor.fetchall():
                item = dict(row)
                item["unit_price"] = float(item["unit_price"])
                item["line_total"] = float(item["line_total"])
                items.append(item)
    order = dict(order_row)
    order["order_date"] = order["order_date"].isoformat()
    for field in ("subtotal", "discount_amount", "total_amount"):
        order[field] = float(order[field])
    return jsonify({"order": order, "items": items})


@app.route("/health")
def health():
    try:
        with database_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
        return jsonify({"status": "ok", "database": "connected"})
    except Exception:
        app.logger.exception("Database health check failed")
        return jsonify({"status": "error", "database": "unavailable"}), 503


@app.errorhandler(404)
def not_found(_error):
    return render_template("not_found.html", page_title="Not found", categories=categories_for_store()), 404


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5005)
