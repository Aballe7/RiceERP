from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional
from database import get_db

router = APIRouter()

class UOMCreate(BaseModel):
    name: str
    abbreviation: str

@router.get("/")
def get_uom():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM uom WHERE is_active = 1 ORDER BY name")
    data = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return data

@router.post("/", status_code=201)
def create_uom(data: UOMCreate):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO uom (name, abbreviation) VALUES (?,?)",
        (data.name, data.abbreviation)
    )
    conn.commit()
    new_id = cursor.lastrowid
    conn.close()
    return {"message": "UOM created", "id": new_id}

@router.delete("/{uom_id}")
def delete_uom(uom_id: int):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("UPDATE uom SET is_active = 0 WHERE id = ?", (uom_id,))
    conn.commit()
    conn.close()
    return {"message": "UOM deactivated"}
