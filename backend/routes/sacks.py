from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from typing import Optional
from database import get_db
from datetime import datetime

router = APIRouter()

# ─────────────────────────────────────────
# SCHEMAS
# ─────────────────────────────────────────

class SackBrandCreate(BaseModel):
    name:           str
    description:    Optional[str] = None
    design_code:    Optional[str] = None
    capacity_kg:    float = 50.0
    cost_per_sack:  float = 0.0
    reorder_point:  int   = 100

class SackBrandUpdate(BaseModel):
    name:           Optional[str]   = None
    description:    Optional[str]   = None
    design_code:    Optional[str]   = None
    capacity_kg:    Optional[float] = None
    cost_per_sack:  Optional[float] = None
    reorder_point:  Optional[int]   = None

class SackReceive(BaseModel):
    sack_brand_id:  int
    quantity:       int
    notes:          Optional[str] = None

class SackAdjust(BaseModel):
    sack_brand_id:  int
    quantity:       int       # signed: positive=IN, negative=OUT
    transaction_type: str     # Received, Returned, Damaged, Lost, Adjustment
    notes:          Optional[str] = None

class UOMConvert(BaseModel):
    quantity:       float
    from_unit:      str   # kg, sack, mt
    to_unit:        str   # kg, sack, mt
    kg_per_sack:    float = 50.0

# ─────────────────────────────────────────
# UOM CONVERSION
# ─────────────────────────────────────────

def convert_quantity(quantity: float, from_unit: str, to_unit: str, kg_per_sack: float = 50.0) -> dict:
    """Convert between kg, sack, mt. All via kg as base."""
    from_unit = from_unit.lower().strip()
    to_unit   = to_unit.lower().strip()

    # Normalize aliases
    aliases = {'kilogram':'kg','kilograms':'kg','kilo':'kg','kilos':'kg',
               'sacks':'sack','bag':'sack','bags':'sack',
               'metric ton':'mt','metric tons':'mt','tonne':'mt','tonnes':'mt','ton':'mt','tons':'mt'}
    from_unit = aliases.get(from_unit, from_unit)
    to_unit   = aliases.get(to_unit, to_unit)

    if from_unit not in ('kg','sack','mt') or to_unit not in ('kg','sack','mt'):
        raise ValueError(f"Unknown unit: {from_unit} or {to_unit}")

    # Convert to kg first
    if   from_unit == 'kg':   kg = quantity
    elif from_unit == 'sack': kg = quantity * kg_per_sack
    elif from_unit == 'mt':   kg = quantity * 1000

    # Convert kg to target
    if   to_unit == 'kg':   result = kg
    elif to_unit == 'sack': result = kg / kg_per_sack
    elif to_unit == 'mt':   result = kg / 1000

    return {
        'quantity':     quantity,
        'from_unit':    from_unit,
        'to_unit':      to_unit,
        'result':       round(result, 4),
        'kg_per_sack':  kg_per_sack,
        'kg_equivalent': round(kg, 4),
        'all_units': {
            'kg':   round(kg, 4),
            'sack': round(kg / kg_per_sack, 4),
            'mt':   round(kg / 1000, 6),
        }
    }

@router.get("/convert")
def uom_convert(
    quantity:    float = Query(...),
    from_unit:   str   = Query(...),
    to_unit:     str   = Query(...),
    kg_per_sack: float = Query(50.0),
):
    try:
        return convert_quantity(quantity, from_unit, to_unit, kg_per_sack)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.get("/convert/all")
def uom_convert_all(
    quantity:    float = Query(...),
    from_unit:   str   = Query(...),
    kg_per_sack: float = Query(50.0),
):
    """Return quantity expressed in all 3 units at once."""
    try:
        r = convert_quantity(quantity, from_unit, 'kg', kg_per_sack)
        return r['all_units']
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.get("/item/{item_id}/units")
def get_item_units(item_id: int):
    """Get current stock of an item expressed in all 3 units."""
    conn   = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT i.id, i.name, i.item_code, i.kg_per_sack,
               COALESCE(SUM(ist.quantity), 0) AS total_stock
        FROM items i
        LEFT JOIN item_stock ist ON ist.item_id = i.id
        WHERE i.id = ?
        GROUP BY i.id
    """, (item_id,))
    row = cursor.fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Item not found")
    r = dict(row)
    kps = r['kg_per_sack'] or 50.0
    stock = r['total_stock'] or 0
    return {
        **r,
        'stock_kg':   round(stock, 2),
        'stock_sacks': round(stock / kps, 2),
        'stock_mt':   round(stock / 1000, 4),
    }

# ─────────────────────────────────────────
# SACK BRANDS — LIST & STATS
# ─────────────────────────────────────────

@router.get("/brands")
def get_sack_brands():
    conn   = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT sb.*,
            COALESCE((
                SELECT SUM(st.quantity)
                FROM sack_transactions st
                WHERE st.sack_brand_id = sb.id AND st.quantity > 0
            ), 0) AS total_received,
            COALESCE((
                SELECT ABS(SUM(st.quantity))
                FROM sack_transactions st
                WHERE st.sack_brand_id = sb.id AND st.quantity < 0
            ), 0) AS total_used
        FROM sack_brands sb
        WHERE sb.is_active = 1
        ORDER BY sb.name
    """)
    data = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return data

@router.get("/brands/stats")
def get_sack_stats():
    conn   = get_db()
    cursor = conn.cursor()

    cursor.execute("SELECT COUNT(*) AS total, SUM(current_stock) AS total_stock, SUM(current_stock * cost_per_sack) AS total_value FROM sack_brands WHERE is_active=1")
    summary = dict(cursor.fetchone())

    cursor.execute("SELECT COUNT(*) AS low FROM sack_brands WHERE is_active=1 AND current_stock <= reorder_point AND current_stock > 0")
    summary['low_stock'] = cursor.fetchone()['low']

    cursor.execute("SELECT COUNT(*) AS out FROM sack_brands WHERE is_active=1 AND current_stock = 0")
    summary['out_of_stock'] = cursor.fetchone()['out']

    # Recent transactions
    cursor.execute("""
        SELECT st.*, sb.name AS brand_name
        FROM sack_transactions st
        JOIN sack_brands sb ON sb.id = st.sack_brand_id
        ORDER BY st.created_at DESC LIMIT 20
    """)
    summary['recent_transactions'] = [dict(r) for r in cursor.fetchall()]

    conn.close()
    return summary

@router.get("/brands/{brand_id}")
def get_sack_brand(brand_id: int):
    conn   = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM sack_brands WHERE id = ?", (brand_id,))
    row = cursor.fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Sack brand not found")
    b = dict(row)
    cursor.execute("""
        SELECT * FROM sack_transactions WHERE sack_brand_id = ?
        ORDER BY created_at DESC LIMIT 50
    """, (brand_id,))
    b['transactions'] = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return b

# ─────────────────────────────────────────
# SACK BRANDS — CRUD
# ─────────────────────────────────────────

@router.post("/brands", status_code=201)
def create_sack_brand(data: SackBrandCreate):
    conn   = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM sack_brands WHERE LOWER(name)=LOWER(?)", (data.name,))
    if cursor.fetchone():
        conn.close()
        raise HTTPException(status_code=400, detail=f"Brand '{data.name}' already exists")
    cursor.execute("""
        INSERT INTO sack_brands (name, description, design_code, capacity_kg, cost_per_sack, reorder_point)
        VALUES (?,?,?,?,?,?)
    """, (data.name, data.description, data.design_code, data.capacity_kg, data.cost_per_sack, data.reorder_point))
    conn.commit()
    new_id = cursor.lastrowid
    conn.close()
    return {"message": "Sack brand created", "id": new_id}

@router.put("/brands/{brand_id}")
def update_sack_brand(brand_id: int, data: SackBrandUpdate):
    conn   = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM sack_brands WHERE id = ?", (brand_id,))
    if not cursor.fetchone():
        conn.close()
        raise HTTPException(status_code=404, detail="Brand not found")
    fields = {k: v for k, v in data.dict().items() if v is not None}
    if not fields:
        conn.close()
        raise HTTPException(status_code=400, detail="No fields to update")
    fields['updated_at'] = datetime.now().isoformat()
    set_clause = ", ".join([f"{k} = ?" for k in fields])
    cursor.execute(f"UPDATE sack_brands SET {set_clause} WHERE id = ?", list(fields.values()) + [brand_id])
    conn.commit()
    conn.close()
    return {"message": "Brand updated"}

@router.delete("/brands/{brand_id}")
def delete_sack_brand(brand_id: int):
    conn   = get_db()
    cursor = conn.cursor()
    cursor.execute("UPDATE sack_brands SET is_active = 0 WHERE id = ?", (brand_id,))
    conn.commit()
    conn.close()
    return {"message": "Brand deactivated"}

# ─────────────────────────────────────────
# SACK STOCK MOVEMENTS
# ─────────────────────────────────────────

@router.post("/brands/{brand_id}/receive")
def receive_sacks(brand_id: int, data: SackReceive):
    if data.quantity <= 0:
        raise HTTPException(status_code=400, detail="Quantity must be positive")
    conn   = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM sack_brands WHERE id = ?", (brand_id,))
    brand = cursor.fetchone()
    if not brand:
        conn.close()
        raise HTTPException(status_code=404, detail="Brand not found")
    before = brand['current_stock']
    after  = before + data.quantity
    cursor.execute("UPDATE sack_brands SET current_stock = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (after, brand_id))
    cursor.execute("""
        INSERT INTO sack_transactions (sack_brand_id, transaction_type, quantity, quantity_before, quantity_after, notes)
        VALUES (?, 'Received', ?, ?, ?, ?)
    """, (brand_id, data.quantity, before, after, data.notes))
    conn.commit()
    conn.close()
    return {"message": f"Received {data.quantity} sacks", "new_stock": after}

@router.post("/brands/{brand_id}/adjust")
def adjust_sacks(brand_id: int, data: SackAdjust):
    conn   = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM sack_brands WHERE id = ?", (brand_id,))
    brand = cursor.fetchone()
    if not brand:
        conn.close()
        raise HTTPException(status_code=404, detail="Brand not found")
    before = brand['current_stock']
    after  = max(0, before + data.quantity)
    cursor.execute("UPDATE sack_brands SET current_stock = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (after, brand_id))
    cursor.execute("""
        INSERT INTO sack_transactions (sack_brand_id, transaction_type, quantity, quantity_before, quantity_after, notes)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (brand_id, data.transaction_type, data.quantity, before, after, data.notes))
    conn.commit()
    conn.close()
    return {"message": "Adjustment recorded", "new_stock": after}
