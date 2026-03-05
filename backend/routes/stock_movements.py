from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from typing import Optional
from database import get_db

router = APIRouter()

# ─────────────────────────────────────────
# SCHEMAS
# ─────────────────────────────────────────

class StockAdjustment(BaseModel):
    item_id:          int
    warehouse_id:     int
    movement_type:    str   # "IN" or "OUT"
    quantity:         float
    adjustment_reason: str
    notes:            Optional[str] = None
    unit_cost:        Optional[float] = None

# ─────────────────────────────────────────
# GET STOCK MOVEMENTS (with filters)
# ─────────────────────────────────────────

@router.get("/")
def get_movements(
    item_id:      Optional[int] = Query(None),
    warehouse_id: Optional[int] = Query(None),
    movement_type: Optional[str] = Query(None, description="IN or OUT"),
    date_from:    Optional[str] = Query(None, description="YYYY-MM-DD"),
    date_to:      Optional[str] = Query(None, description="YYYY-MM-DD"),
    limit:        int = Query(50, le=500),
    offset:       int = Query(0),
):
    conn = get_db()
    cursor = conn.cursor()

    query = """
        SELECT
            sm.id,
            sm.item_id,
            i.item_code,
            i.name          AS item_name,
            sm.warehouse_id,
            w.name          AS warehouse_name,
            sm.movement_type,
            sm.quantity,
            sm.quantity_before,
            sm.quantity_after,
            sm.unit_cost,
            sm.reference_type,
            sm.reference_id,
            sm.notes,
            sm.adjustment_reason,
            sm.created_by,
            u.full_name     AS created_by_name,
            sm.created_at
        FROM stock_movements sm
        LEFT JOIN items      i  ON i.id  = sm.item_id
        LEFT JOIN warehouses w  ON w.id  = sm.warehouse_id
        LEFT JOIN users      u  ON u.id  = sm.created_by
        WHERE 1=1
    """
    params = []

    if item_id:
        query += " AND sm.item_id = ?"
        params.append(item_id)

    if warehouse_id:
        query += " AND sm.warehouse_id = ?"
        params.append(warehouse_id)

    if movement_type:
        query += " AND sm.movement_type = ?"
        params.append(movement_type)

    if date_from:
        query += " AND DATE(sm.created_at) >= ?"
        params.append(date_from)

    if date_to:
        query += " AND DATE(sm.created_at) <= ?"
        params.append(date_to)

    # Get total count
    count_query = f"SELECT COUNT(*) AS total FROM ({query})"
    cursor.execute(count_query, params)
    total = cursor.fetchone()["total"]

    query += " ORDER BY sm.created_at DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])

    cursor.execute(query, params)
    movements = [dict(r) for r in cursor.fetchall()]

    conn.close()
    return {"data": movements, "total": total, "limit": limit, "offset": offset}

# ─────────────────────────────────────────
# MANUAL STOCK ADJUSTMENT
# ─────────────────────────────────────────

@router.post("/adjust")
def adjust_stock(data: StockAdjustment):
    conn = get_db()
    cursor = conn.cursor()

    # Validate item exists
    cursor.execute("SELECT id FROM items WHERE id = ? AND is_active = 1", (data.item_id,))
    if not cursor.fetchone():
        raise HTTPException(status_code=404, detail="Item not found")

    # Validate warehouse exists
    cursor.execute("SELECT id FROM warehouses WHERE id = ?", (data.warehouse_id,))
    if not cursor.fetchone():
        raise HTTPException(status_code=404, detail="Warehouse not found")

    # Get current stock
    cursor.execute("""
        SELECT quantity FROM item_stock
        WHERE item_id = ? AND warehouse_id = ?
    """, (data.item_id, data.warehouse_id))
    stock_row = cursor.fetchone()
    current_qty = stock_row["quantity"] if stock_row else 0

    # Validate OUT doesn't go negative
    if data.movement_type == "OUT" and data.quantity > current_qty:
        raise HTTPException(
            status_code=400,
            detail=f"Insufficient stock. Available: {current_qty}"
        )

    # Calculate new quantity
    if data.movement_type == "IN":
        new_qty = current_qty + data.quantity
        movement_qty = data.quantity
    else:
        new_qty = current_qty - data.quantity
        movement_qty = -data.quantity

    # Update item_stock
    cursor.execute("""
        INSERT INTO item_stock (item_id, warehouse_id, quantity, updated_at)
        VALUES (?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(item_id, warehouse_id) DO UPDATE SET
            quantity = ?,
            updated_at = CURRENT_TIMESTAMP
    """, (data.item_id, data.warehouse_id, new_qty, new_qty))

    # Log movement
    cursor.execute("""
        INSERT INTO stock_movements (
            item_id, warehouse_id, movement_type,
            quantity, quantity_before, quantity_after,
            unit_cost, reference_type,
            notes, adjustment_reason, created_at
        ) VALUES (?,?,?,?,?,?,?,'Adjustment',?,?,CURRENT_TIMESTAMP)
    """, (
        data.item_id, data.warehouse_id, data.movement_type,
        movement_qty, current_qty, new_qty,
        data.unit_cost, data.notes, data.adjustment_reason
    ))

    conn.commit()
    conn.close()
    return {
        "message": "Stock adjusted successfully",
        "qty_before": current_qty,
        "qty_after": new_qty,
        "adjustment": movement_qty
    }
