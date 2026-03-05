from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from typing import Optional, List
from database import get_db
from datetime import datetime

router = APIRouter()

# ─────────────────────────────────────────
# SCHEMAS
# ─────────────────────────────────────────

class SaleItem(BaseModel):
    item_id:        int
    warehouse_id:   int
    quantity_sacks: int
    price_per_sack: float

class SalesOrderCreate(BaseModel):
    sale_date:       str
    customer_id:     Optional[int]  = None
    customer_name:   Optional[str]  = None
    customer_address: Optional[str] = None
    vehicle_plate:   Optional[str]  = None
    driver_name:     Optional[str]  = None
    payment_term:    str            = "Cash"
    initial_payment: float          = 0
    discount_amount: float          = 0
    notes:           Optional[str]  = None
    items:           List[SaleItem]

class SalesOrderUpdate(BaseModel):
    sale_date:        Optional[str]   = None
    customer_name:    Optional[str]   = None
    customer_address: Optional[str]   = None
    vehicle_plate:    Optional[str]   = None
    driver_name:      Optional[str]   = None
    payment_term:     Optional[str]   = None
    discount_amount:  Optional[float] = None
    notes:            Optional[str]   = None

class PaymentCreate(BaseModel):
    so_id:          int
    payment_date:   str
    amount_paid:    float
    payment_method: str  = "Cash"
    reference_no:   Optional[str] = None
    notes:          Optional[str] = None

class CustomerCreate(BaseModel):
    name:           str
    contact_number: Optional[str] = None
    address:        Optional[str] = None
    customer_type:  str = "Regular"
    notes:          Optional[str] = None

class CustomerUpdate(BaseModel):
    name:           Optional[str] = None
    contact_number: Optional[str] = None
    address:        Optional[str] = None
    customer_type:  Optional[str] = None
    notes:          Optional[str] = None
    is_active:      Optional[int] = None

# ─────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────

def generate_so_number(cursor) -> str:
    year = datetime.now().year
    cursor.execute(
        "SELECT COUNT(*) AS cnt FROM sales_orders WHERE so_number LIKE ?",
        (f"SO-{year}-%",)
    )
    count = cursor.fetchone()["cnt"] + 1
    return f"SO-{year}-{str(count).zfill(3)}"

def get_full_order(cursor, so_id: int):
    cursor.execute("""
        SELECT
            so.*,
            c.name          AS customer_full_name,
            c.customer_type,
            u.full_name     AS created_by_name
        FROM sales_orders so
        LEFT JOIN customers c ON c.id = so.customer_id
        LEFT JOIN users     u ON u.id = so.created_by
        WHERE so.id = ?
    """, (so_id,))
    row = cursor.fetchone()
    if not row:
        return None
    order = dict(row)

    # Line items
    cursor.execute("""
        SELECT soi.*, i.item_code, w.name AS warehouse_name
        FROM sales_order_items soi
        LEFT JOIN items      i ON i.id = soi.item_id
        LEFT JOIN warehouses w ON w.id = soi.warehouse_id
        WHERE soi.so_id = ?
        ORDER BY soi.id
    """, (so_id,))
    order["items"] = [dict(r) for r in cursor.fetchall()]

    # Payments
    cursor.execute("""
        SELECT sp.*, u.full_name AS paid_by_name
        FROM sales_payments sp
        LEFT JOIN users u ON u.id = sp.created_by
        WHERE sp.so_id = ?
        ORDER BY sp.payment_date DESC
    """, (so_id,))
    order["payments"] = [dict(r) for r in cursor.fetchall()]

    return order

# ─────────────────────────────────────────
# GET ALL ORDERS
# ─────────────────────────────────────────

@router.get("/")
def get_orders(
    customer_id:    Optional[int] = Query(None),
    payment_status: Optional[str] = Query(None),
    payment_term:   Optional[str] = Query(None),
    status:         Optional[str] = Query(None),
    date_from:      Optional[str] = Query(None),
    date_to:        Optional[str] = Query(None),
    search:         Optional[str] = Query(None),
    limit:          int = Query(50, le=500),
    offset:         int = Query(0),
):
    conn = get_db()
    cursor = conn.cursor()

    query = """
        SELECT
            so.*,
            c.name      AS customer_full_name,
            c.customer_type
        FROM sales_orders so
        LEFT JOIN customers c ON c.id = so.customer_id
        WHERE 1=1
    """
    params = []

    if customer_id:
        query += " AND so.customer_id = ?"
        params.append(customer_id)
    if payment_status:
        query += " AND so.payment_status = ?"
        params.append(payment_status)
    if payment_term:
        query += " AND so.payment_term = ?"
        params.append(payment_term)
    if status:
        query += " AND so.status = ?"
        params.append(status)
    if date_from:
        query += " AND so.sale_date >= ?"
        params.append(date_from)
    if date_to:
        query += " AND so.sale_date <= ?"
        params.append(date_to)
    if search:
        query += """
            AND (so.so_number      LIKE ?
              OR so.customer_name  LIKE ?
              OR so.vehicle_plate  LIKE ?
              OR so.driver_name    LIKE ?)
        """
        s = f"%{search}%"
        params.extend([s, s, s, s])

    # Count
    cursor.execute(f"SELECT COUNT(*) AS total FROM ({query})", params)
    total = cursor.fetchone()["total"]

    query += " ORDER BY so.sale_date DESC, so.id DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])

    cursor.execute(query, params)
    orders = [dict(r) for r in cursor.fetchall()]

    conn.close()
    return {"data": orders, "total": total, "limit": limit, "offset": offset}

# ─────────────────────────────────────────
# GET SINGLE ORDER
# ─────────────────────────────────────────

@router.get("/{so_id}")
def get_order(so_id: int):
    conn = get_db()
    cursor = conn.cursor()
    order = get_full_order(cursor, so_id)
    conn.close()
    if not order:
        raise HTTPException(status_code=404, detail="Sales order not found")
    return order

# ─────────────────────────────────────────
# CREATE SALES ORDER
# ─────────────────────────────────────────

@router.post("/", status_code=201)
def create_order(data: SalesOrderCreate):
    if not data.items:
        raise HTTPException(status_code=400, detail="Sales order must have at least one item")

    conn = get_db()
    cursor = conn.cursor()

    # Validate and get item details, check stock
    line_items = []
    subtotal = 0
    total_sacks = 0

    for line in data.items:
        if line.quantity_sacks <= 0:
            raise HTTPException(status_code=400, detail="Quantity must be greater than 0")
        if line.price_per_sack <= 0:
            raise HTTPException(status_code=400, detail="Price must be greater than 0")

        # Get item
        cursor.execute("""
            SELECT i.id, i.name, i.rice_grade, i.item_code
            FROM items i
            WHERE i.id = ? AND i.is_active = 1
        """, (line.item_id,))
        item = cursor.fetchone()
        if not item:
            raise HTTPException(status_code=404, detail=f"Item ID {line.item_id} not found")

        # Check stock
        cursor.execute("""
            SELECT COALESCE(quantity, 0) AS qty
            FROM item_stock
            WHERE item_id = ? AND warehouse_id = ?
        """, (line.item_id, line.warehouse_id))
        stock = cursor.fetchone()
        available = stock["qty"] if stock else 0

        if line.quantity_sacks > available:
            raise HTTPException(
                status_code=400,
                detail=f"Insufficient stock for '{item['name']}'. Available: {available} sacks, Requested: {line.quantity_sacks}"
            )

        line_subtotal = line.quantity_sacks * line.price_per_sack
        subtotal     += line_subtotal
        total_sacks  += line.quantity_sacks

        line_items.append({
            "item_id":       line.item_id,
            "warehouse_id":  line.warehouse_id,
            "item_name":     item["name"],
            "rice_grade":    item["rice_grade"] or "",
            "quantity_sacks": line.quantity_sacks,
            "price_per_sack": line.price_per_sack,
            "subtotal":      line_subtotal,
            "current_stock": available,
        })

    # Totals
    discount     = data.discount_amount or 0
    total_amount = round(subtotal - discount, 2)
    amount_paid  = min(data.initial_payment or 0, total_amount)
    balance      = round(total_amount - amount_paid, 2)

    # Payment status
    if amount_paid >= total_amount:
        payment_status = "Paid"
    elif amount_paid > 0:
        payment_status = "Partial"
    else:
        payment_status = "Unpaid"

    # Resolve customer name
    customer_name    = data.customer_name
    customer_address = data.customer_address
    if data.customer_id and not customer_name:
        cursor.execute("SELECT name, address FROM customers WHERE id = ?", (data.customer_id,))
        cust = cursor.fetchone()
        if cust:
            customer_name    = cust["name"]
            customer_address = cust["address"]

    so_number = generate_so_number(cursor)

    # Insert header
    cursor.execute("""
        INSERT INTO sales_orders (
            so_number, sale_date,
            customer_id, customer_name, customer_address,
            vehicle_plate, driver_name,
            payment_term, payment_status,
            total_sacks, subtotal, discount_amount, total_amount,
            amount_paid, balance,
            status, notes,
            created_at, updated_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'Completed',?,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)
    """, (
        so_number, data.sale_date,
        data.customer_id, customer_name, customer_address,
        data.vehicle_plate, data.driver_name,
        data.payment_term, payment_status,
        total_sacks, subtotal, discount, total_amount,
        amount_paid, balance,
        data.notes
    ))
    so_id = cursor.lastrowid

    # Insert line items + deduct inventory
    for line in line_items:
        cursor.execute("""
            INSERT INTO sales_order_items (
                so_id, item_id, warehouse_id,
                item_name, rice_grade,
                quantity_sacks, price_per_sack, subtotal,
                created_at
            ) VALUES (?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)
        """, (
            so_id, line["item_id"], line["warehouse_id"],
            line["item_name"], line["rice_grade"],
            line["quantity_sacks"], line["price_per_sack"], line["subtotal"]
        ))

        # Deduct from inventory
        new_qty = line["current_stock"] - line["quantity_sacks"]
        cursor.execute("""
            UPDATE item_stock
            SET quantity = ?, updated_at = CURRENT_TIMESTAMP
            WHERE item_id = ? AND warehouse_id = ?
        """, (new_qty, line["item_id"], line["warehouse_id"]))

        # ── FIFO batch depletion ──
        remaining_to_deduct = float(line["quantity_sacks"])
        cursor.execute("""
            SELECT id, remaining_quantity
            FROM item_batches
            WHERE item_id = ? AND warehouse_id = ?
              AND remaining_quantity > 0
            ORDER BY production_date ASC, id ASC
        """, (line["item_id"], line["warehouse_id"]))
        batches = cursor.fetchall()
        for batch in batches:
            if remaining_to_deduct <= 0:
                break
            take = min(float(batch["remaining_quantity"]), remaining_to_deduct)
            cursor.execute("""
                UPDATE item_batches
                SET remaining_quantity = remaining_quantity - ?
                WHERE id = ?
            """, (take, batch["id"]))
            remaining_to_deduct -= take

        # Log stock movement
        cursor.execute("""
            INSERT INTO stock_movements (
                item_id, warehouse_id,
                movement_type, quantity, quantity_before, quantity_after,
                unit_cost, reference_type, reference_id, notes, created_at
            ) VALUES (?,?,'OUT',?,?,?,?,'Sale',?,?,CURRENT_TIMESTAMP)
        """, (
            line["item_id"], line["warehouse_id"],
            -line["quantity_sacks"],
            line["current_stock"], new_qty,
            line["price_per_sack"],
            so_id, f"Sale: {so_number}"
        ))

    # Record initial payment if any
    if amount_paid > 0:
        cursor.execute("""
            INSERT INTO sales_payments (
                so_id, payment_date, amount_paid,
                payment_method, notes, created_at
            ) VALUES (?,?,?,'Cash','Initial payment on sale',CURRENT_TIMESTAMP)
        """, (so_id, data.sale_date, amount_paid))

    conn.commit()
    conn.close()
    return {
        "message":      "Sales order created successfully",
        "so_id":        so_id,
        "so_number":    so_number,
        "total_amount": total_amount,
        "amount_paid":  amount_paid,
        "balance":      balance,
        "payment_status": payment_status
    }

# ─────────────────────────────────────────
# UPDATE ORDER (header only, not line items)
# ─────────────────────────────────────────

@router.put("/{so_id}")
def update_order(so_id: int, data: SalesOrderUpdate):
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("SELECT * FROM sales_orders WHERE id = ?", (so_id,))
    existing = cursor.fetchone()
    if not existing:
        raise HTTPException(status_code=404, detail="Sales order not found")
    if existing["status"] == "Cancelled":
        raise HTTPException(status_code=400, detail="Cannot edit a cancelled order")

    fields = {k: v for k, v in data.dict().items() if v is not None}
    if not fields:
        raise HTTPException(status_code=400, detail="No fields to update")

    # Recalculate totals if discount changed
    if "discount_amount" in fields:
        new_total = round(existing["subtotal"] - fields["discount_amount"], 2)
        fields["total_amount"] = new_total
        fields["balance"]      = round(new_total - existing["amount_paid"], 2)

    fields["updated_at"] = datetime.now().isoformat()
    set_clause = ", ".join([f"{k} = ?" for k in fields])
    values     = list(fields.values()) + [so_id]
    cursor.execute(f"UPDATE sales_orders SET {set_clause} WHERE id = ?", values)

    conn.commit()
    conn.close()
    return {"message": "Sales order updated"}

# ─────────────────────────────────────────
# CANCEL ORDER (restores inventory)
# ─────────────────────────────────────────

@router.delete("/{so_id}")
def cancel_order(so_id: int):
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("SELECT * FROM sales_orders WHERE id = ?", (so_id,))
    order = cursor.fetchone()
    if not order:
        raise HTTPException(status_code=404, detail="Sales order not found")
    if order["status"] == "Cancelled":
        raise HTTPException(status_code=400, detail="Order already cancelled")
    if order["payment_status"] == "Paid":
        raise HTTPException(status_code=400, detail="Cannot cancel a fully paid order")

    # Restore inventory for each line item
    cursor.execute("SELECT * FROM sales_order_items WHERE so_id = ?", (so_id,))
    items = cursor.fetchall()

    for item in items:
        cursor.execute("""
            UPDATE item_stock
            SET quantity = quantity + ?, updated_at = CURRENT_TIMESTAMP
            WHERE item_id = ? AND warehouse_id = ?
        """, (item["quantity_sacks"], item["item_id"], item["warehouse_id"]))

        # Restore batches LIFO (reverse of FIFO depletion — restore most-recently-depleted first)
        remaining_to_restore = float(item["quantity_sacks"])
        cursor.execute("""
            SELECT id, quantity, remaining_quantity
            FROM item_batches
            WHERE item_id = ? AND warehouse_id = ?
              AND remaining_quantity < quantity
            ORDER BY production_date DESC, id DESC
        """, (item["item_id"], item["warehouse_id"]))
        batches = cursor.fetchall()
        for batch in batches:
            if remaining_to_restore <= 0:
                break
            space = float(batch["quantity"]) - float(batch["remaining_quantity"])
            restore = min(space, remaining_to_restore)
            cursor.execute("""
                UPDATE item_batches
                SET remaining_quantity = remaining_quantity + ?
                WHERE id = ?
            """, (restore, batch["id"]))
            remaining_to_restore -= restore

        # Log reversal movement
        cursor.execute("""
            SELECT quantity FROM item_stock
            WHERE item_id = ? AND warehouse_id = ?
        """, (item["item_id"], item["warehouse_id"]))
        new_qty = cursor.fetchone()["quantity"]

        cursor.execute("""
            INSERT INTO stock_movements (
                item_id, warehouse_id,
                movement_type, quantity, quantity_before, quantity_after,
                reference_type, reference_id, notes, created_at
            ) VALUES (?,?,'IN',?,?,?,'Sale Cancellation',?,?,CURRENT_TIMESTAMP)
        """, (
            item["item_id"], item["warehouse_id"],
            item["quantity_sacks"],
            new_qty - item["quantity_sacks"], new_qty,
            so_id, f"Cancelled: {order['so_number']}"
        ))

    # Cancel the order
    cursor.execute("""
        UPDATE sales_orders
        SET status = 'Cancelled', updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
    """, (so_id,))

    conn.commit()
    conn.close()
    return {"message": "Sales order cancelled and inventory restored"}

# ─────────────────────────────────────────
# RECORD PAYMENT
# ─────────────────────────────────────────

@router.post("/payments/")
def record_payment(data: PaymentCreate):
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("SELECT * FROM sales_orders WHERE id = ?", (data.so_id,))
    order = cursor.fetchone()
    if not order:
        raise HTTPException(status_code=404, detail="Sales order not found")
    if order["status"] == "Cancelled":
        raise HTTPException(status_code=400, detail="Cannot pay a cancelled order")

    balance = order["balance"]
    if data.amount_paid > balance:
        raise HTTPException(
            status_code=400,
            detail=f"Payment ₱{data.amount_paid:,.2f} exceeds balance ₱{balance:,.2f}"
        )

    # Insert payment
    cursor.execute("""
        INSERT INTO sales_payments (
            so_id, payment_date, amount_paid,
            payment_method, reference_no, notes, created_at
        ) VALUES (?,?,?,?,?,?,CURRENT_TIMESTAMP)
    """, (
        data.so_id, data.payment_date, data.amount_paid,
        data.payment_method, data.reference_no, data.notes
    ))

    # Update order totals
    new_paid    = order["amount_paid"] + data.amount_paid
    new_balance = round(order["total_amount"] - new_paid, 2)
    if new_paid >= order["total_amount"]:
        new_status = "Paid"
    elif new_paid > 0:
        new_status = "Partial"
    else:
        new_status = "Unpaid"

    cursor.execute("""
        UPDATE sales_orders
        SET amount_paid = ?, balance = ?, payment_status = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
    """, (new_paid, new_balance, new_status, data.so_id))

    conn.commit()
    conn.close()
    return {
        "message":        "Payment recorded",
        "amount_paid":    data.amount_paid,
        "total_paid":     new_paid,
        "balance":        new_balance,
        "payment_status": new_status
    }

# ─────────────────────────────────────────
# CUSTOMERS CRUD
# ─────────────────────────────────────────

@router.get("/customers/all")
def get_customers(search: Optional[str] = Query(None)):
    conn = get_db()
    cursor = conn.cursor()
    query  = """
        SELECT c.*,
            COUNT(so.id)                        AS total_orders,
            COALESCE(SUM(so.total_amount), 0)   AS total_purchases,
            COALESCE(SUM(so.balance), 0)        AS total_balance
        FROM customers c
        LEFT JOIN sales_orders so ON so.customer_id = c.id AND so.status != 'Cancelled'
        WHERE c.is_active = 1
    """
    params = []
    if search:
        query  += " AND c.name LIKE ?"
        params.append(f"%{search}%")
    query += " GROUP BY c.id ORDER BY c.name"
    cursor.execute(query, params)
    data = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return data

@router.post("/customers/", status_code=201)
def create_customer(data: CustomerCreate):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO customers (name, contact_number, address, customer_type, notes)
        VALUES (?,?,?,?,?)
    """, (data.name, data.contact_number, data.address, data.customer_type, data.notes))
    conn.commit()
    new_id = cursor.lastrowid
    conn.close()
    return {"message": "Customer created", "id": new_id}

@router.put("/customers/{customer_id}")
def update_customer(customer_id: int, data: CustomerUpdate):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM customers WHERE id = ?", (customer_id,))
    if not cursor.fetchone():
        raise HTTPException(status_code=404, detail="Customer not found")
    fields = {k: v for k, v in data.dict().items() if v is not None}
    fields["updated_at"] = datetime.now().isoformat()
    set_clause = ", ".join([f"{k} = ?" for k in fields])
    values     = list(fields.values()) + [customer_id]
    cursor.execute(f"UPDATE customers SET {set_clause} WHERE id = ?", values)
    conn.commit()
    conn.close()
    return {"message": "Customer updated"}

# ─────────────────────────────────────────
# DASHBOARD STATS
# ─────────────────────────────────────────

@router.get("/stats/summary")
def get_stats():
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT
            COUNT(*)                            AS today_orders,
            COALESCE(SUM(total_sacks), 0)       AS today_sacks,
            COALESCE(SUM(total_amount), 0)      AS today_amount
        FROM sales_orders
        WHERE sale_date = DATE('now') AND status != 'Cancelled'
    """)
    today = dict(cursor.fetchone())

    cursor.execute("""
        SELECT
            COUNT(*)                            AS month_orders,
            COALESCE(SUM(total_sacks), 0)       AS month_sacks,
            COALESCE(SUM(total_amount), 0)      AS month_amount
        FROM sales_orders
        WHERE strftime('%Y-%m', sale_date) = strftime('%Y-%m', 'now')
          AND status != 'Cancelled'
    """)
    month = dict(cursor.fetchone())

    cursor.execute("""
        SELECT COALESCE(SUM(balance), 0) AS total_receivable
        FROM sales_orders
        WHERE payment_status != 'Paid' AND status != 'Cancelled'
    """)
    receivable = cursor.fetchone()["total_receivable"]

    # Top selling items this month
    cursor.execute("""
        SELECT
            soi.item_name,
            soi.rice_grade,
            SUM(soi.quantity_sacks) AS total_sacks,
            SUM(soi.subtotal)       AS total_amount
        FROM sales_order_items soi
        JOIN sales_orders so ON so.id = soi.so_id
        WHERE strftime('%Y-%m', so.sale_date) = strftime('%Y-%m', 'now')
          AND so.status != 'Cancelled'
        GROUP BY soi.item_id
        ORDER BY total_sacks DESC
        LIMIT 5
    """)
    top_items = [dict(r) for r in cursor.fetchall()]

    conn.close()
    return {
        "today":            today,
        "month":            month,
        "total_receivable": receivable,
        "top_items":        top_items
    }
