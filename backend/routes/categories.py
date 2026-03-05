from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional
from database import get_db
from datetime import datetime

router = APIRouter()

# ─────────────────────────────────────────
# SCHEMAS
# ─────────────────────────────────────────
class CategoryCreate(BaseModel):
    name: str
    description: Optional[str] = None

class CategoryUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    is_active: Optional[int] = None

# ─────────────────────────────────────────
# GET ALL (active only, for dropdowns)
# ─────────────────────────────────────────
@router.get("/")
def get_categories(include_inactive: int = 0):
    conn = get_db()
    cursor = conn.cursor()
    if include_inactive:
        cursor.execute("SELECT * FROM item_categories ORDER BY name")
    else:
        cursor.execute("SELECT * FROM item_categories WHERE is_active = 1 ORDER BY name")
    data = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return data

# ─────────────────────────────────────────
# STATS SUMMARY
# ─────────────────────────────────────────
@router.get("/stats/summary")
def get_stats():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) AS total FROM item_categories")
    total = cursor.fetchone()["total"]
    cursor.execute("SELECT COUNT(*) AS active FROM item_categories WHERE is_active = 1")
    active = cursor.fetchone()["active"]
    # Items per category
    cursor.execute("""
        SELECT ic.name, COUNT(i.id) AS item_count
        FROM item_categories ic
        LEFT JOIN items i ON i.category_id = ic.id AND i.is_active = 1
        WHERE ic.is_active = 1
        GROUP BY ic.id
        ORDER BY item_count DESC
    """)
    per_cat = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return {"total": total, "active": active, "inactive": total - active, "per_category": per_cat}

# ─────────────────────────────────────────
# GET SINGLE
# ─────────────────────────────────────────
@router.get("/{category_id}")
def get_category(category_id: int):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM item_categories WHERE id = ?", (category_id,))
    row = cursor.fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Category not found")
    cat = dict(row)
    # Count items
    cursor.execute("SELECT COUNT(*) AS cnt FROM items WHERE category_id = ? AND is_active = 1", (category_id,))
    cat["item_count"] = cursor.fetchone()["cnt"]
    conn.close()
    return cat

# ─────────────────────────────────────────
# CREATE
# ─────────────────────────────────────────
@router.post("/", status_code=201)
def create_category(data: CategoryCreate):
    conn = get_db()
    cursor = conn.cursor()
    # Check duplicate name
    cursor.execute("SELECT id FROM item_categories WHERE LOWER(name) = LOWER(?)", (data.name,))
    if cursor.fetchone():
        conn.close()
        raise HTTPException(status_code=400, detail=f"Category '{data.name}' already exists")
    cursor.execute(
        "INSERT INTO item_categories (name, description) VALUES (?, ?)",
        (data.name.strip(), data.description)
    )
    conn.commit()
    new_id = cursor.lastrowid
    conn.close()
    return {"message": "Category created", "id": new_id}

# ─────────────────────────────────────────
# UPDATE
# ─────────────────────────────────────────
@router.put("/{category_id}")
def update_category(category_id: int, data: CategoryUpdate):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM item_categories WHERE id = ?", (category_id,))
    existing = cursor.fetchone()
    if not existing:
        conn.close()
        raise HTTPException(status_code=404, detail="Category not found")
    # Check duplicate name (excluding self)
    if data.name:
        cursor.execute(
            "SELECT id FROM item_categories WHERE LOWER(name) = LOWER(?) AND id != ?",
            (data.name, category_id)
        )
        if cursor.fetchone():
            conn.close()
            raise HTTPException(status_code=400, detail=f"Category '{data.name}' already exists")
    name        = data.name        if data.name        is not None else existing["name"]
    description = data.description if data.description is not None else existing["description"]
    is_active   = data.is_active   if data.is_active   is not None else existing["is_active"]
    cursor.execute(
        "UPDATE item_categories SET name=?, description=?, is_active=?, updated_at=? WHERE id=?",
        (name.strip(), description, is_active, datetime.now(), category_id)
    )
    conn.commit()
    conn.close()
    return {"message": "Category updated"}

# ─────────────────────────────────────────
# DELETE (soft)
# ─────────────────────────────────────────
@router.delete("/{category_id}")
def delete_category(category_id: int):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) AS cnt FROM items WHERE category_id = ? AND is_active = 1", (category_id,))
    if cursor.fetchone()["cnt"] > 0:
        conn.close()
        raise HTTPException(status_code=400, detail="Cannot deactivate — category has active items")
    cursor.execute("UPDATE item_categories SET is_active = 0, updated_at = ? WHERE id = ?", (datetime.now(), category_id))
    conn.commit()
    conn.close()
    return {"message": "Category deactivated"}
