from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional
from database import get_db

router = APIRouter()

class SupplierCreate(BaseModel):
    name: str
    contact_number: Optional[str] = None
    address: Optional[str] = None

class SupplierUpdate(BaseModel):
    name: Optional[str] = None
    contact_number: Optional[str] = None
    address: Optional[str] = None
    is_active: Optional[int] = None

@router.get("/")
def get_suppliers():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM suppliers WHERE is_active = 1 ORDER BY name")
    data = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return data

@router.post("/", status_code=201)
def create_supplier(data: SupplierCreate):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO suppliers (name, contact_number, address) VALUES (?,?,?)",
        (data.name, data.contact_number, data.address)
    )
    conn.commit()
    new_id = cursor.lastrowid
    conn.close()
    return {"message": "Supplier created", "id": new_id}

@router.put("/{supplier_id}")
def update_supplier(supplier_id: int, data: SupplierUpdate):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM suppliers WHERE id = ?", (supplier_id,))
    if not cursor.fetchone():
        raise HTTPException(status_code=404, detail="Supplier not found")
    fields = {k: v for k, v in data.dict().items() if v is not None}
    set_clause = ", ".join([f"{k} = ?" for k in fields])
    values = list(fields.values()) + [supplier_id]
    cursor.execute(f"UPDATE suppliers SET {set_clause} WHERE id = ?", values)
    conn.commit()
    conn.close()
    return {"message": "Supplier updated"}

@router.delete("/{supplier_id}")
def delete_supplier(supplier_id: int):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("UPDATE suppliers SET is_active = 0 WHERE id = ?", (supplier_id,))
    conn.commit()
    conn.close()
    return {"message": "Supplier deactivated"}
