from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from typing import Optional
from database import get_db
from datetime import datetime

router = APIRouter()

# ─────────────────────────────────────────
# SCHEMAS
# ─────────────────────────────────────────

class PartnerCreate(BaseModel):
    name:           str
    partner_type:   str   = "Supplier"   # Supplier, Customer, Both
    contact_person: Optional[str] = None
    contact_number: Optional[str] = None
    address:        Optional[str] = None
    city:           Optional[str] = None
    province:       Optional[str] = None
    credit_limit:   float = 0
    notes:          Optional[str] = None

class PartnerUpdate(BaseModel):
    name:           Optional[str]   = None
    partner_type:   Optional[str]   = None
    contact_person: Optional[str]   = None
    contact_number: Optional[str]   = None
    address:        Optional[str]   = None
    city:           Optional[str]   = None
    province:       Optional[str]   = None
    credit_limit:   Optional[float] = None
    notes:          Optional[str]   = None
    is_active:      Optional[int]   = None

# ─────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────

def generate_code(cursor, partner_type: str) -> str:
    prefix = "SUP" if partner_type == "Supplier" else "CUS" if partner_type == "Customer" else "BP"
    cursor.execute(
        "SELECT COUNT(*) AS cnt FROM business_partners WHERE code LIKE ?",
        (f"{prefix}-%",)
    )
    count = cursor.fetchone()["cnt"] + 1
    return f"{prefix}-{str(count).zfill(3)}"

# ─────────────────────────────────────────
# GET ALL PARTNERS
# ─────────────────────────────────────────

@router.get("/")
def get_partners(
    partner_type: Optional[str] = Query(None, description="Supplier, Customer, Both"),
    search:       Optional[str] = Query(None),
    is_active:    Optional[int] = Query(None),
    limit:        int = Query(100, le=500),
    offset:       int = Query(0),
):
    conn   = get_db()
    cursor = conn.cursor()

    query  = """
        SELECT
            bp.*,
            (SELECT COUNT(*) FROM palay_purchases pp
             WHERE pp.agent_id IN (
                SELECT id FROM agents WHERE name = bp.name
             ) AND pp.status != 'Cancelled') AS total_purchases,
            (SELECT COUNT(*) FROM sales_orders so
             WHERE so.customer_name = bp.name
               AND so.status != 'Cancelled') AS total_sales
        FROM business_partners bp
        WHERE 1=1
    """
    params = []

    if partner_type:
        query += " AND (bp.partner_type = ? OR bp.partner_type = 'Both')"
        params.append(partner_type)
    if is_active is not None:
        query += " AND bp.is_active = ?"
        params.append(is_active)
    if search:
        query += " AND (bp.name LIKE ? OR bp.code LIKE ? OR bp.city LIKE ? OR bp.contact_number LIKE ?)"
        s = f"%{search}%"
        params.extend([s, s, s, s])

    cursor.execute(f"SELECT COUNT(*) AS total FROM ({query})", params)
    total = cursor.fetchone()["total"]

    query += " ORDER BY bp.name ASC LIMIT ? OFFSET ?"
    params.extend([limit, offset])

    cursor.execute(query, params)
    partners = [dict(r) for r in cursor.fetchall()]

    conn.close()
    return {"data": partners, "total": total, "limit": limit, "offset": offset}

# ─────────────────────────────────────────
# GET SINGLE PARTNER
# ─────────────────────────────────────────

@router.get("/{partner_id}")
def get_partner(partner_id: int):
    conn   = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM business_partners WHERE id = ?", (partner_id,))
    row = cursor.fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Business partner not found")
    return dict(row)

# ─────────────────────────────────────────
# CREATE PARTNER
# ─────────────────────────────────────────

@router.post("/", status_code=201)
def create_partner(data: PartnerCreate):
    if data.partner_type not in ("Supplier", "Customer", "Both"):
        raise HTTPException(status_code=400, detail="partner_type must be Supplier, Customer, or Both")

    conn   = get_db()
    cursor = conn.cursor()

    # Check duplicate name
    cursor.execute("SELECT id FROM business_partners WHERE name = ? AND is_active = 1", (data.name,))
    if cursor.fetchone():
        raise HTTPException(status_code=400, detail=f"A partner named '{data.name}' already exists")

    code = generate_code(cursor, data.partner_type)

    cursor.execute("""
        INSERT INTO business_partners (
            code, name, partner_type,
            contact_person, contact_number,
            address, city, province,
            credit_limit, notes,
            created_at, updated_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)
    """, (
        code, data.name, data.partner_type,
        data.contact_person, data.contact_number,
        data.address, data.city, data.province,
        data.credit_limit, data.notes
    ))
    new_id = cursor.lastrowid
    conn.commit()
    conn.close()
    return {"message": "Business partner created", "id": new_id, "code": code}

# ─────────────────────────────────────────
# UPDATE PARTNER
# ─────────────────────────────────────────

@router.put("/{partner_id}")
def update_partner(partner_id: int, data: PartnerUpdate):
    conn   = get_db()
    cursor = conn.cursor()

    cursor.execute("SELECT id FROM business_partners WHERE id = ?", (partner_id,))
    if not cursor.fetchone():
        raise HTTPException(status_code=404, detail="Business partner not found")

    fields = {k: v for k, v in data.dict().items() if v is not None}
    if not fields:
        raise HTTPException(status_code=400, detail="No fields to update")

    fields["updated_at"] = datetime.now().isoformat()
    set_clause = ", ".join([f"{k} = ?" for k in fields])
    values     = list(fields.values()) + [partner_id]
    cursor.execute(f"UPDATE business_partners SET {set_clause} WHERE id = ?", values)

    conn.commit()
    conn.close()
    return {"message": "Business partner updated"}

# ─────────────────────────────────────────
# DEACTIVATE PARTNER
# ─────────────────────────────────────────

@router.delete("/{partner_id}")
def deactivate_partner(partner_id: int):
    conn   = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM business_partners WHERE id = ?", (partner_id,))
    if not cursor.fetchone():
        raise HTTPException(status_code=404, detail="Business partner not found")
    cursor.execute(
        "UPDATE business_partners SET is_active = 0, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
        (partner_id,)
    )
    conn.commit()
    conn.close()
    return {"message": "Business partner deactivated"}

# ─────────────────────────────────────────
# STATS
# ─────────────────────────────────────────

@router.get("/stats/summary")
def get_stats():
    conn   = get_db()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT
            COUNT(*)                                         AS total,
            SUM(CASE WHEN partner_type = 'Supplier' THEN 1 ELSE 0 END) AS total_suppliers,
            SUM(CASE WHEN partner_type = 'Customer' THEN 1 ELSE 0 END) AS total_customers,
            SUM(CASE WHEN partner_type = 'Both'     THEN 1 ELSE 0 END) AS total_both,
            SUM(CASE WHEN is_active = 0             THEN 1 ELSE 0 END) AS total_inactive
        FROM business_partners
    """)
    stats = dict(cursor.fetchone())
    conn.close()
    return stats
