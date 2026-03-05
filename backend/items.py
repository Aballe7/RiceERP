from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from typing import Optional
from database import get_db
from datetime import datetime

router = APIRouter()

# ─────────────────────────────────────────
# SCHEMAS (Request / Response Models)
# ─────────────────────────────────────────

class ItemCreate(BaseModel):
    item_code:              str
    name:                   str
    description:            Optional[str] = None
    category_id:            int
    uom_id:                 int
    cost_per_unit:          float = 0
    selling_price_per_unit: float = 0
    min_stock_level:        float = 0
    max_stock_level:        float = 0
    reorder_point:          float = 0
    kg_per_sack:            float = 50.0
    rice_grade:             Optional[str] = None
    palay_variety:          Optional[str] = None
    compatible_equipment:   Optional[str] = None
    warehouse_id:           int
    acquisition_date:       Optional[str] = None
    best_before_date:       Optional[str] = None
    initial_qty:            float = 0

class ItemUpdate(BaseModel):
    name:                   Optional[str] = None
    description:            Optional[str] = None
    category_id:            Optional[int] = None
    uom_id:                 Optional[int] = None
    cost_per_unit:          Optional[float] = None
    selling_price_per_unit: Optional[float] = None
    min_stock_level:        Optional[float] = None
    max_stock_level:        Optional[float] = None
    reorder_point:          Optional[float] = None
    kg_per_sack:            Optional[float] = None
    rice_grade:             Optional[str] = None
    palay_variety:          Optional[str] = None
    compatible_equipment:   Optional[str] = None
    best_before_date:       Optional[str] = None
    is_active:              Optional[int] = None

# ─────────────────────────────────────────
# GET ALL ITEMS
# ─────────────────────────────────────────

@router.get("/")
def get_items(
    category_id:  Optional[int] = Query(None, description="Filter by category"),
    warehouse_id: Optional[int] = Query(None, description="Filter by warehouse"),
    search:       Optional[str] = Query(None, description="Search by name or code"),
    status:       Optional[str] = Query(None, description="active or inactive"),
    low_stock:    Optional[bool] = Query(None, description="Show only low stock items"),
):
    conn = get_db()
    cursor = conn.cursor()

    query = """
        SELECT
            i.id,
            i.item_code,
            i.name,
            i.description,
            i.category_id,
            ic.name            AS category_name,
            i.uom_id,
            u.name             AS uom_name,
            u.abbreviation     AS uom_abbr,
            COALESCE(SUM(ist.quantity), 0) AS total_qty,
            i.cost_per_unit,
            i.selling_price_per_unit,
            i.min_stock_level,
            i.max_stock_level,
            i.reorder_point, COALESCE(i.kg_per_sack, 50) AS kg_per_sack,
            i.rice_grade,
            i.palay_variety,
            i.compatible_equipment,
            i.is_active,
            i.created_at,
            i.updated_at
        FROM items i
        LEFT JOIN item_categories ic ON ic.id = i.category_id
        LEFT JOIN uom u              ON u.id  = i.uom_id
        LEFT JOIN item_stock ist     ON ist.item_id = i.id
        WHERE 1=1
    """
    params = []

    if category_id:
        query += " AND i.category_id = ?"
        params.append(category_id)

    if warehouse_id:
        query += " AND ist.warehouse_id = ?"
        params.append(warehouse_id)

    if search:
        query += " AND (i.name LIKE ? OR i.item_code LIKE ?)"
        params.extend([f"%{search}%", f"%{search}%"])

    if status:
        query += " AND i.is_active = ?"
        params.append(1 if status == "active" else 0)

    query += " GROUP BY i.id ORDER BY i.item_code"

    cursor.execute(query, params)
    rows = cursor.fetchall()
    items = [dict(row) for row in rows]

    # Apply low stock filter after aggregation
    if low_stock:
        items = [i for i in items if i["total_qty"] <= i["min_stock_level"]]

    conn.close()
    return {"data": items, "total": len(items)}

# ─────────────────────────────────────────
# GET SINGLE ITEM
# ─────────────────────────────────────────

@router.get("/{item_id}")
def get_item(item_id: int):
    conn = get_db()
    cursor = conn.cursor()

    # Get item details
    cursor.execute("""
        SELECT
            i.*,
            ic.name AS category_name,
            u.name  AS uom_name,
            u.abbreviation AS uom_abbr
        FROM items i
        LEFT JOIN item_categories ic ON ic.id = i.category_id
        LEFT JOIN uom u              ON u.id  = i.uom_id
        WHERE i.id = ?
    """, (item_id,))
    item = cursor.fetchone()

    if not item:
        raise HTTPException(status_code=404, detail="Item not found")

    item = dict(item)

    # Get stock per warehouse
    cursor.execute("""
        SELECT
            ist.warehouse_id,
            w.name AS warehouse_name,
            ist.quantity
        FROM item_stock ist
        LEFT JOIN warehouses w ON w.id = ist.warehouse_id
        WHERE ist.item_id = ?
    """, (item_id,))
    item["stock_per_warehouse"] = [dict(r) for r in cursor.fetchall()]

    # Get latest batches
    cursor.execute("""
        SELECT * FROM item_batches
        WHERE item_id = ?
        ORDER BY created_at DESC
        LIMIT 10
    """, (item_id,))
    item["batches"] = [dict(r) for r in cursor.fetchall()]

    conn.close()
    return item

# ─────────────────────────────────────────
# CREATE ITEM
# ─────────────────────────────────────────

@router.post("/", status_code=201)
def create_item(data: ItemCreate):
    conn = get_db()
    cursor = conn.cursor()

    # Check if item code already exists
    cursor.execute("SELECT id FROM items WHERE item_code = ?", (data.item_code,))
    if cursor.fetchone():
        raise HTTPException(status_code=400, detail=f"Item code '{data.item_code}' already exists.")

    # Insert item
    cursor.execute("""
        INSERT INTO items (
            item_code, name, description, category_id, uom_id,
            cost_per_unit, selling_price_per_unit,
            min_stock_level, max_stock_level, reorder_point, kg_per_sack,
            rice_grade, palay_variety, compatible_equipment,
            is_active, created_at, updated_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)
    """, (
        data.item_code, data.name, data.description, data.category_id, data.uom_id,
        data.cost_per_unit, data.selling_price_per_unit,
        data.min_stock_level, data.max_stock_level, data.reorder_point, getattr(data, "kg_per_sack", 50) or 50,
        data.rice_grade, data.palay_variety, data.compatible_equipment
    ))
    item_id = cursor.lastrowid

    # Set initial stock if provided
    if data.initial_qty > 0:
        # Insert item_stock record
        cursor.execute("""
            INSERT INTO item_stock (item_id, warehouse_id, quantity)
            VALUES (?, ?, ?)
            ON CONFLICT(item_id, warehouse_id) DO UPDATE SET
                quantity = quantity + excluded.quantity,
                updated_at = CURRENT_TIMESTAMP
        """, (item_id, data.warehouse_id, data.initial_qty))

        # Insert batch record
        cursor.execute("""
            INSERT INTO item_batches (
                item_id, warehouse_id, quantity, remaining_quantity,
                cost_per_unit, acquisition_date, best_before_date,
                reference_type, created_at
            ) VALUES (?,?,?,?,?,?,?,'Opening Balance',CURRENT_TIMESTAMP)
        """, (
            item_id, data.warehouse_id,
            data.initial_qty, data.initial_qty,
            data.cost_per_unit,
            data.acquisition_date, data.best_before_date
        ))
        batch_id = cursor.lastrowid

        # Log stock movement
        cursor.execute("""
            INSERT INTO stock_movements (
                item_id, warehouse_id, batch_id, movement_type,
                quantity, quantity_before, quantity_after,
                unit_cost, reference_type, notes, created_at
            ) VALUES (?,?,?,'IN',?,0,?,?,'Opening Balance','Initial stock entry',CURRENT_TIMESTAMP)
        """, (
            item_id, data.warehouse_id, batch_id,
            data.initial_qty, data.initial_qty, data.cost_per_unit
        ))

    conn.commit()
    conn.close()
    return {"message": "Item created successfully", "item_id": item_id}

# ─────────────────────────────────────────
# UPDATE ITEM
# ─────────────────────────────────────────

@router.put("/{item_id}")
def update_item(item_id: int, data: ItemUpdate):
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("SELECT id FROM items WHERE id = ?", (item_id,))
    if not cursor.fetchone():
        raise HTTPException(status_code=404, detail="Item not found")

    # Build dynamic update query
    fields = {k: v for k, v in data.dict().items() if v is not None}
    if not fields:
        raise HTTPException(status_code=400, detail="No fields to update")

    fields["updated_at"] = datetime.now().isoformat()
    set_clause = ", ".join([f"{k} = ?" for k in fields])
    values = list(fields.values()) + [item_id]

    cursor.execute(f"UPDATE items SET {set_clause} WHERE id = ?", values)
    conn.commit()
    conn.close()
    return {"message": "Item updated successfully"}

# ─────────────────────────────────────────
# DELETE ITEM (Soft delete — sets inactive)
# ─────────────────────────────────────────

@router.delete("/{item_id}")
def delete_item(item_id: int):
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("SELECT id FROM items WHERE id = ?", (item_id,))
    if not cursor.fetchone():
        raise HTTPException(status_code=404, detail="Item not found")

    # Soft delete — never hard delete inventory items
    cursor.execute("""
        UPDATE items SET is_active = 0, updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
    """, (item_id,))
    conn.commit()
    conn.close()
    return {"message": "Item deactivated successfully"}

# ─────────────────────────────────────────
# GET INVENTORY SUMMARY (Dashboard Stats)
# ─────────────────────────────────────────

@router.get("/stats/summary")
def get_inventory_summary():
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT
            COUNT(DISTINCT i.id) AS total_items,
            SUM(CASE WHEN COALESCE(ist.quantity,0) > i.min_stock_level THEN 1 ELSE 0 END) AS in_stock,
            SUM(CASE WHEN COALESCE(ist.quantity,0) > 0
                      AND COALESCE(ist.quantity,0) <= i.min_stock_level THEN 1 ELSE 0 END) AS low_stock,
            SUM(CASE WHEN COALESCE(ist.quantity,0) = 0 THEN 1 ELSE 0 END) AS out_of_stock
        FROM items i
        LEFT JOIN item_stock ist ON ist.item_id = i.id
        WHERE i.is_active = 1
    """)
    stats = dict(cursor.fetchone())

    # Items expiring within 30 days
    cursor.execute("""
        SELECT COUNT(DISTINCT item_id) AS expiring_soon
        FROM item_batches
        WHERE best_before_date IS NOT NULL
          AND best_before_date <= DATE('now', '+30 days')
          AND best_before_date >= DATE('now')
          AND remaining_quantity > 0
    """)
    stats["expiring_soon"] = cursor.fetchone()["expiring_soon"]

    conn.close()
    return stats
