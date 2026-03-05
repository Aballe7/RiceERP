from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from typing import Optional
from database import get_db
from datetime import date, datetime

router = APIRouter()

# ─────────────────────────────────────────
# SCHEMAS
# ─────────────────────────────────────────

class PalayPurchaseCreate(BaseModel):
    purchase_date:      str
    agent_id:           int
    vehicle_plate:      Optional[str] = None
    driver_name:        Optional[str] = None
    warehouse_id:       int
    variety_id:         Optional[int] = None
    number_of_sacks:    int
    gross_weight_kg:    float
    net_weight_kg:      float
    price_per_kg:       float
    notes:              Optional[str] = None

class PalayPurchaseUpdate(BaseModel):
    purchase_date:      Optional[str] = None
    agent_id:           Optional[int] = None
    vehicle_plate:      Optional[str] = None
    driver_name:        Optional[str] = None
    warehouse_id:       Optional[int] = None
    variety_id:         Optional[int] = None
    number_of_sacks:    Optional[int] = None
    gross_weight_kg:    Optional[float] = None
    net_weight_kg:      Optional[float] = None
    price_per_kg:       Optional[float] = None
    notes:              Optional[str] = None
    status:             Optional[str] = None

class PaymentCreate(BaseModel):
    purchase_id:        int
    payment_date:       str
    amount_paid:        float
    payment_method:     str = "Cash"
    reference_no:       Optional[str] = None
    notes:              Optional[str] = None

class AgentCreate(BaseModel):
    name:               str
    contact_number:     Optional[str] = None
    address:            Optional[str] = None
    notes:              Optional[str] = None

class VarietyCreate(BaseModel):
    name:               str
    description:        Optional[str] = None

# ─────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────

def generate_purchase_no(cursor) -> str:
    """Generate next purchase number e.g. PB-2025-001"""
    year = datetime.now().year
    cursor.execute(
        "SELECT COUNT(*) AS cnt FROM palay_purchases WHERE purchase_no LIKE ?",
        (f"PB-{year}-%",)
    )
    count = cursor.fetchone()["cnt"] + 1
    return f"PB-{year}-{str(count).zfill(3)}"

def get_full_purchase(cursor, purchase_id: int):
    """Get a single purchase with all joined data"""
    cursor.execute("""
        SELECT
            pp.*,
            a.name          AS agent_name,
            a.contact_number AS agent_contact,
            w.name          AS warehouse_name,
            pv.name         AS variety_name,
            u.full_name     AS created_by_name,
            COALESCE(
                (SELECT SUM(pay.amount_paid)
                 FROM palay_payments pay
                 WHERE pay.purchase_id = pp.id), 0
            ) AS total_paid
        FROM palay_purchases pp
        LEFT JOIN agents          a  ON a.id  = pp.agent_id
        LEFT JOIN warehouses      w  ON w.id  = pp.warehouse_id
        LEFT JOIN palay_varieties pv ON pv.id = pp.variety_id
        LEFT JOIN users           u  ON u.id  = pp.created_by
        WHERE pp.id = ?
    """, (purchase_id,))
    row = cursor.fetchone()
    if not row:
        return None
    purchase = dict(row)
    purchase["balance"] = round(purchase["total_amount"] - purchase["total_paid"], 2)

    # Get payments
    cursor.execute("""
        SELECT pay.*, u.full_name AS paid_by_name
        FROM palay_payments pay
        LEFT JOIN users u ON u.id = pay.created_by
        WHERE pay.purchase_id = ?
        ORDER BY pay.payment_date DESC
    """, (purchase_id,))
    purchase["payments"] = [dict(r) for r in cursor.fetchall()]
    return purchase

# ─────────────────────────────────────────
# GET ALL PURCHASES
# ─────────────────────────────────────────

@router.get("/")
def get_purchases(
    agent_id:         Optional[int] = Query(None),
    variety_id:       Optional[int] = Query(None),
    payment_status:   Optional[str] = Query(None, description="Unpaid, Paid"),
    status:           Optional[str] = Query(None, description="Received, Cancelled"),
    date_from:        Optional[str] = Query(None, description="YYYY-MM-DD"),
    date_to:          Optional[str] = Query(None, description="YYYY-MM-DD"),
    search:           Optional[str] = Query(None, description="Search by purchase no, agent, driver, plate"),
    limit:            int = Query(50, le=500),
    offset:           int = Query(0),
):
    conn = get_db()
    cursor = conn.cursor()

    query = """
        SELECT
            pp.*,
            a.name          AS agent_name,
            w.name          AS warehouse_name,
            pv.name         AS variety_name,
            COALESCE(
                (SELECT SUM(pay.amount_paid)
                 FROM palay_payments pay
                 WHERE pay.purchase_id = pp.id), 0
            ) AS total_paid
        FROM palay_purchases pp
        LEFT JOIN agents          a  ON a.id  = pp.agent_id
        LEFT JOIN warehouses      w  ON w.id  = pp.warehouse_id
        LEFT JOIN palay_varieties pv ON pv.id = pp.variety_id
        WHERE 1=1
    """
    params = []

    if agent_id:
        query += " AND pp.agent_id = ?"
        params.append(agent_id)

    if variety_id:
        query += " AND pp.variety_id = ?"
        params.append(variety_id)

    if payment_status:
        query += " AND pp.payment_status = ?"
        params.append(payment_status)

    if status:
        query += " AND pp.status = ?"
        params.append(status)

    if date_from:
        query += " AND pp.purchase_date >= ?"
        params.append(date_from)

    if date_to:
        query += " AND pp.purchase_date <= ?"
        params.append(date_to)

    if search:
        query += """
            AND (pp.purchase_no LIKE ?
              OR a.name         LIKE ?
              OR pp.driver_name LIKE ?
              OR pp.vehicle_plate LIKE ?)
        """
        s = f"%{search}%"
        params.extend([s, s, s, s])

    # Count total
    count_q = f"SELECT COUNT(*) AS total FROM ({query})"
    cursor.execute(count_q, params)
    total = cursor.fetchone()["total"]

    query += " ORDER BY pp.purchase_date DESC, pp.id DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])

    cursor.execute(query, params)
    purchases = []
    for row in cursor.fetchall():
        p = dict(row)
        p["balance"] = round(p["total_amount"] - p["total_paid"], 2)
        purchases.append(p)

    # Summary totals
    cursor.execute("""
        SELECT
            COUNT(*)             AS total_transactions,
            SUM(net_weight_kg)   AS total_kg,
            SUM(number_of_sacks) AS total_sacks,
            SUM(total_amount)    AS total_amount
        FROM palay_purchases
        WHERE status != 'Cancelled'
    """)
    summary = dict(cursor.fetchone())

    conn.close()
    return {
        "data":    purchases,
        "total":   total,
        "limit":   limit,
        "offset":  offset,
        "summary": summary
    }

# ─────────────────────────────────────────
# GET SINGLE PURCHASE
# ─────────────────────────────────────────

@router.get("/{purchase_id}")
def get_purchase(purchase_id: int):
    conn = get_db()
    cursor = conn.cursor()
    purchase = get_full_purchase(cursor, purchase_id)
    conn.close()
    if not purchase:
        raise HTTPException(status_code=404, detail="Purchase not found")
    return purchase

# ─────────────────────────────────────────
# CREATE PURCHASE
# ─────────────────────────────────────────

@router.post("/", status_code=201)
def create_purchase(data: PalayPurchaseCreate):
    conn = get_db()
    cursor = conn.cursor()

    # Validate agent
    cursor.execute("SELECT id FROM agents WHERE id = ? AND is_active = 1", (data.agent_id,))
    if not cursor.fetchone():
        raise HTTPException(status_code=404, detail="Agent not found")

    # Validate warehouse
    cursor.execute("SELECT id FROM warehouses WHERE id = ?", (data.warehouse_id,))
    if not cursor.fetchone():
        raise HTTPException(status_code=404, detail="Warehouse not found")

    # Validate net weight
    if data.net_weight_kg <= 0:
        raise HTTPException(status_code=400, detail="Net weight must be greater than 0")

    if data.price_per_kg <= 0:
        raise HTTPException(status_code=400, detail="Price per kg must be greater than 0")

    total_amount = round(data.net_weight_kg * data.price_per_kg, 2)
    purchase_no  = generate_purchase_no(cursor)

    # Insert purchase
    cursor.execute("""
        INSERT INTO palay_purchases (
            purchase_no, purchase_date,
            agent_id, vehicle_plate, driver_name,
            warehouse_id, variety_id,
            number_of_sacks, gross_weight_kg, net_weight_kg,
            price_per_kg, total_amount,
            payment_status, status, notes,
            created_at, updated_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'Unpaid','Received',?,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)
    """, (
        purchase_no, data.purchase_date,
        data.agent_id, data.vehicle_plate, data.driver_name,
        data.warehouse_id, data.variety_id,
        data.number_of_sacks, data.gross_weight_kg, data.net_weight_kg,
        data.price_per_kg, total_amount, data.notes
    ))
    purchase_id = cursor.lastrowid

    # ── AUTO-UPDATE INVENTORY ──
    # Get palay item linked to this variety (or fallback to any Raw Material)
    palay_item_id = None
    if data.variety_id:
        cursor.execute("""
            SELECT id FROM items
            WHERE palay_variety = (SELECT name FROM palay_varieties WHERE id = ?)
              AND is_active = 1
            LIMIT 1
        """, (data.variety_id,))
        row = cursor.fetchone()
        if row:
            palay_item_id = row["id"]

    if palay_item_id:
        # Get current stock
        cursor.execute("""
            SELECT quantity FROM item_stock
            WHERE item_id = ? AND warehouse_id = ?
        """, (palay_item_id, data.warehouse_id))
        stock_row   = cursor.fetchone()
        current_qty = stock_row["quantity"] if stock_row else 0
        new_qty     = current_qty + data.net_weight_kg

        # Update item_stock
        cursor.execute("""
            INSERT INTO item_stock (item_id, warehouse_id, quantity, updated_at)
            VALUES (?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(item_id, warehouse_id) DO UPDATE SET
                quantity = ?, updated_at = CURRENT_TIMESTAMP
        """, (palay_item_id, data.warehouse_id, new_qty, new_qty))

        # Add batch record
        cursor.execute("""
            INSERT INTO item_batches (
                item_id, warehouse_id, quantity, remaining_quantity,
                cost_per_unit, acquisition_date, supplier_id,
                reference_type, reference_id, created_at
            ) VALUES (?,?,?,?,?,?,(SELECT id FROM agents WHERE id = ? LIMIT 1),'Purchase',?,CURRENT_TIMESTAMP)
        """, (
            palay_item_id, data.warehouse_id,
            data.net_weight_kg, data.net_weight_kg,
            data.price_per_kg, data.purchase_date,
            data.agent_id, purchase_id
        ))
        batch_id = cursor.lastrowid

        # Log stock movement
        cursor.execute("""
            INSERT INTO stock_movements (
                item_id, warehouse_id, batch_id,
                movement_type, quantity, quantity_before, quantity_after,
                unit_cost, reference_type, reference_id, notes, created_at
            ) VALUES (?,?,?,'IN',?,?,?,?,'Purchase',?,'Palay purchase: '||?,CURRENT_TIMESTAMP)
        """, (
            palay_item_id, data.warehouse_id, batch_id,
            data.net_weight_kg, current_qty, new_qty,
            data.price_per_kg, purchase_id, purchase_no
        ))

    conn.commit()
    conn.close()
    return {
        "message":     "Palay purchase recorded successfully",
        "purchase_id": purchase_id,
        "purchase_no": purchase_no,
        "total_amount": total_amount,
        "inventory_updated": palay_item_id is not None
    }

# ─────────────────────────────────────────
# UPDATE PURCHASE
# ─────────────────────────────────────────

@router.put("/{purchase_id}")
def update_purchase(purchase_id: int, data: PalayPurchaseUpdate):
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("SELECT * FROM palay_purchases WHERE id = ?", (purchase_id,))
    existing = cursor.fetchone()
    if not existing:
        raise HTTPException(status_code=404, detail="Purchase not found")

    if existing["status"] == "Cancelled":
        raise HTTPException(status_code=400, detail="Cannot edit a cancelled purchase")

    fields = {k: v for k, v in data.dict().items() if v is not None}

    # Recalculate total if weight or price changed
    net_weight  = fields.get("net_weight_kg",  existing["net_weight_kg"])
    price_per_kg = fields.get("price_per_kg", existing["price_per_kg"])
    fields["total_amount"] = round(net_weight * price_per_kg, 2)
    fields["updated_at"]   = datetime.now().isoformat()

    set_clause = ", ".join([f"{k} = ?" for k in fields])
    values = list(fields.values()) + [purchase_id]
    cursor.execute(f"UPDATE palay_purchases SET {set_clause} WHERE id = ?", values)

    conn.commit()
    conn.close()
    return {"message": "Purchase updated successfully"}

# ─────────────────────────────────────────
# CANCEL PURCHASE
# ─────────────────────────────────────────

@router.delete("/{purchase_id}")
def cancel_purchase(purchase_id: int):
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("SELECT * FROM palay_purchases WHERE id = ?", (purchase_id,))
    existing = cursor.fetchone()
    if not existing:
        raise HTTPException(status_code=404, detail="Purchase not found")

    if existing["payment_status"] == "Paid":
        raise HTTPException(status_code=400, detail="Cannot cancel a paid purchase")

    cursor.execute("""
        UPDATE palay_purchases
        SET status = 'Cancelled', updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
    """, (purchase_id,))

    conn.commit()
    conn.close()
    return {"message": "Purchase cancelled"}

# ─────────────────────────────────────────
# RECORD PAYMENT
# ─────────────────────────────────────────

@router.post("/payments/")
def record_payment(data: PaymentCreate):
    conn = get_db()
    cursor = conn.cursor()

    # Get purchase
    cursor.execute("SELECT * FROM palay_purchases WHERE id = ?", (data.purchase_id,))
    purchase = cursor.fetchone()
    if not purchase:
        raise HTTPException(status_code=404, detail="Purchase not found")

    if purchase["status"] == "Cancelled":
        raise HTTPException(status_code=400, detail="Cannot pay a cancelled purchase")

    # Get total already paid
    cursor.execute("""
        SELECT COALESCE(SUM(amount_paid), 0) AS paid
        FROM palay_payments WHERE purchase_id = ?
    """, (data.purchase_id,))
    already_paid = cursor.fetchone()["paid"]
    balance      = purchase["total_amount"] - already_paid

    if data.amount_paid > balance:
        raise HTTPException(
            status_code=400,
            detail=f"Payment ₱{data.amount_paid:,.2f} exceeds balance ₱{balance:,.2f}"
        )

    # Insert payment
    cursor.execute("""
        INSERT INTO palay_payments (
            purchase_id, payment_date, amount_paid,
            payment_method, reference_no, notes,
            created_at
        ) VALUES (?,?,?,?,?,?,CURRENT_TIMESTAMP)
    """, (
        data.purchase_id, data.payment_date, data.amount_paid,
        data.payment_method, data.reference_no, data.notes
    ))

    # Update payment status
    new_total_paid = already_paid + data.amount_paid
    new_status = "Paid" if new_total_paid >= purchase["total_amount"] else "Unpaid"

    cursor.execute("""
        UPDATE palay_purchases
        SET payment_status = ?,
            payment_date   = ?,
            updated_at     = CURRENT_TIMESTAMP
        WHERE id = ?
    """, (new_status, data.payment_date, data.purchase_id))

    conn.commit()
    conn.close()
    return {
        "message":       "Payment recorded successfully",
        "amount_paid":   data.amount_paid,
        "total_paid":    new_total_paid,
        "balance":       round(purchase["total_amount"] - new_total_paid, 2),
        "payment_status": new_status
    }

# ─────────────────────────────────────────
# AGENTS CRUD
# ─────────────────────────────────────────

@router.get("/agents/all")
def get_agents():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT a.*,
            COUNT(pp.id) AS total_purchases,
            COALESCE(SUM(pp.total_amount), 0) AS total_amount
        FROM agents a
        LEFT JOIN palay_purchases pp ON pp.agent_id = a.id AND pp.status != 'Cancelled'
        WHERE a.is_active = 1
        GROUP BY a.id
        ORDER BY a.name
    """)
    data = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return data

@router.post("/agents/", status_code=201)
def create_agent(data: AgentCreate):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO agents (name, contact_number, address, notes) VALUES (?,?,?,?)",
        (data.name, data.contact_number, data.address, data.notes)
    )
    conn.commit()
    new_id = cursor.lastrowid
    conn.close()
    return {"message": "Agent created", "id": new_id}

@router.delete("/agents/{agent_id}")
def delete_agent(agent_id: int):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("UPDATE agents SET is_active = 0 WHERE id = ?", (agent_id,))
    conn.commit()
    conn.close()
    return {"message": "Agent deactivated"}

# ─────────────────────────────────────────
# PALAY VARIETIES CRUD
# ─────────────────────────────────────────

@router.get("/varieties/all")
def get_varieties():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM palay_varieties WHERE is_active = 1 ORDER BY name")
    data = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return data

@router.post("/varieties/", status_code=201)
def create_variety(data: VarietyCreate):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO palay_varieties (name, description) VALUES (?,?)",
        (data.name, data.description)
    )
    conn.commit()
    new_id = cursor.lastrowid
    conn.close()


@router.get("/varieties/stats")
def get_variety_stats():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) AS total FROM palay_varieties")
    total = cursor.fetchone()["total"]
    cursor.execute("SELECT COUNT(*) AS active FROM palay_varieties WHERE is_active = 1")
    active = cursor.fetchone()["active"]
    cursor.execute("""
        SELECT pv.name, COUNT(pp.id) AS purchase_count,
               COALESCE(SUM(pp.net_weight_kg),0) AS total_kg
        FROM palay_varieties pv
        LEFT JOIN palay_purchases pp ON pp.variety_id = pv.id AND pp.status != 'Cancelled'
        WHERE pv.is_active = 1
        GROUP BY pv.id ORDER BY total_kg DESC
    """)
    per_variety = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return {"total": total, "active": active, "inactive": total - active, "per_variety": per_variety}

@router.get("/varieties/{variety_id}")
def get_variety(variety_id: int):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM palay_varieties WHERE id = ?", (variety_id,))
    row = cursor.fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Variety not found")
    v = dict(row)
    cursor.execute("SELECT COUNT(*) AS cnt FROM palay_purchases WHERE variety_id = ? AND status != 'Cancelled'", (variety_id,))
    v["purchase_count"] = cursor.fetchone()["cnt"]
    conn.close()
    return v

@router.put("/varieties/{variety_id}")
def update_variety(variety_id: int, data: VarietyCreate):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM palay_varieties WHERE id = ?", (variety_id,))
    existing = cursor.fetchone()
    if not existing:
        conn.close()
        raise HTTPException(status_code=404, detail="Variety not found")
    cursor.execute("SELECT id FROM palay_varieties WHERE LOWER(name)=LOWER(?) AND id!=?", (data.name, variety_id))
    if cursor.fetchone():
        conn.close()
        raise HTTPException(status_code=400, detail=f"Variety '{data.name}' already exists")
    cursor.execute("UPDATE palay_varieties SET name=?, description=? WHERE id=?",
                   (data.name.strip(), data.description, variety_id))
    conn.commit()
    conn.close()
    return {"message": "Variety updated"}

@router.delete("/varieties/{variety_id}")
def delete_variety(variety_id: int):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) AS cnt FROM palay_purchases WHERE variety_id = ? AND status != 'Cancelled'", (variety_id,))
    if cursor.fetchone()["cnt"] > 0:
        conn.close()
        raise HTTPException(status_code=400, detail="Cannot deactivate — variety has active purchases")
    cursor.execute("UPDATE palay_varieties SET is_active = 0 WHERE id = ?", (variety_id,))
    conn.commit()
    conn.close()
    return {"message": "Variety deactivated"}

# ─────────────────────────────────────────
# DASHBOARD STATS
# ─────────────────────────────────────────

@router.get("/stats/summary")
def get_stats():
    conn = get_db()
    cursor = conn.cursor()

    # Today's stats
    cursor.execute("""
        SELECT
            COUNT(*)                AS today_transactions,
            COALESCE(SUM(net_weight_kg), 0)   AS today_kg,
            COALESCE(SUM(number_of_sacks), 0) AS today_sacks,
            COALESCE(SUM(total_amount), 0)    AS today_amount
        FROM palay_purchases
        WHERE purchase_date = DATE('now')
          AND status != 'Cancelled'
    """)
    today = dict(cursor.fetchone())

    # This month
    cursor.execute("""
        SELECT
            COUNT(*)                AS month_transactions,
            COALESCE(SUM(net_weight_kg), 0)   AS month_kg,
            COALESCE(SUM(number_of_sacks), 0) AS month_sacks,
            COALESCE(SUM(total_amount), 0)    AS month_amount
        FROM palay_purchases
        WHERE strftime('%Y-%m', purchase_date) = strftime('%Y-%m', 'now')
          AND status != 'Cancelled'
    """)
    month = dict(cursor.fetchone())

    # Unpaid balance
    cursor.execute("""
        SELECT COALESCE(
            SUM(pp.total_amount) - COALESCE(
                (SELECT SUM(pay.amount_paid) FROM palay_payments pay
                 WHERE pay.purchase_id = pp.id), 0
            ), 0
        ) AS total_unpaid
        FROM palay_purchases pp
        WHERE pp.payment_status = 'Unpaid'
          AND pp.status != 'Cancelled'
    """)
    unpaid = cursor.fetchone()["total_unpaid"]

    conn.close()
    return {
        "today": today,
        "month": month,
        "total_unpaid_balance": unpaid
    }
