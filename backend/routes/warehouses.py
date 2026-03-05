from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional
from database import get_db

router = APIRouter()

class WarehouseCreate(BaseModel):
    name: str
    location: Optional[str] = None
    description: Optional[str] = None

@router.get("/")
def get_warehouses():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT w.*,
            COUNT(DISTINCT ist.item_id) AS total_items,
            COALESCE(SUM(ist.quantity), 0) AS total_qty
        FROM warehouses w
        LEFT JOIN item_stock ist ON ist.warehouse_id = w.id
        WHERE w.is_active = 1
        GROUP BY w.id
        ORDER BY w.name
    """)
    data = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return data

@router.post("/", status_code=201)
def create_warehouse(data: WarehouseCreate):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO warehouses (name, location, description) VALUES (?,?,?)",
        (data.name, data.location, data.description)
    )
    conn.commit()
    new_id = cursor.lastrowid
    conn.close()
    return {"message": "Warehouse created", "id": new_id}

@router.delete("/{warehouse_id}")
def delete_warehouse(warehouse_id: int):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("UPDATE warehouses SET is_active = 0 WHERE id = ?", (warehouse_id,))
    conn.commit()
    conn.close()
    return {"message": "Warehouse deactivated"}
