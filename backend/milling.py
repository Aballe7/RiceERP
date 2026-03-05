from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from typing import Optional, List
from database import get_db
from datetime import datetime

router = APIRouter()

# ─────────────────────────────────────────
# SCHEMAS
# ─────────────────────────────────────────

class MillingOutput(BaseModel):
    item_id:      int
    warehouse_id: int
    output_kg:    float

class MillingJobCreate(BaseModel):
    job_date:           str
    machine_id:         Optional[int]  = None
    palay_item_id:      int
    palay_warehouse_id: int
    variety_id:         Optional[int]  = None
    palay_input_kg:     float
    notes:              Optional[str]  = None
    outputs:            List[MillingOutput]

class MillingJobUpdate(BaseModel):
    job_date:       Optional[str] = None
    machine_id:     Optional[int] = None
    variety_id:     Optional[int] = None
    notes:          Optional[str] = None

class MachineCreate(BaseModel):
    name:        str
    description: Optional[str] = None

# ─────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────

def gen_job_number(cursor) -> str:
    year = datetime.now().year
    cursor.execute(
        "SELECT COUNT(*) AS cnt FROM milling_jobs WHERE job_number LIKE ?",
        (f"MJ-{year}-%",)
    )
    count = cursor.fetchone()["cnt"] + 1
    return f"MJ-{year}-{str(count).zfill(3)}"

def get_full_job(cursor, job_id: int):
    cursor.execute("""
        SELECT
            mj.*,
            mc.name         AS machine_name,
            i.name          AS palay_item_name,
            i.item_code     AS palay_item_code,
            w.name          AS palay_warehouse_name,
            pv.name         AS variety_name,
            u.full_name     AS created_by_name
        FROM milling_jobs mj
        LEFT JOIN machines         mc ON mc.id  = mj.machine_id
        LEFT JOIN items             i ON i.id   = mj.palay_item_id
        LEFT JOIN warehouses        w ON w.id   = mj.palay_warehouse_id
        LEFT JOIN palay_varieties  pv ON pv.id  = mj.variety_id
        LEFT JOIN users             u ON u.id   = mj.created_by
        WHERE mj.id = ?
    """, (job_id,))
    row = cursor.fetchone()
    if not row:
        return None
    job = dict(row)

    # Outputs
    cursor.execute("""
        SELECT mo.*, w.name AS warehouse_name
        FROM milling_outputs mo
        LEFT JOIN warehouses w ON w.id = mo.warehouse_id
        WHERE mo.job_id = ?
        ORDER BY mo.id
    """, (job_id,))
    outputs = [dict(r) for r in cursor.fetchall()]
    job["outputs"]       = outputs
    job["total_output_kg"] = sum(o["output_kg"] for o in outputs)
    job["recovery_rate"] = round(
        (job["total_output_kg"] / job["palay_input_kg"] * 100) if job["palay_input_kg"] > 0 else 0,
        1
    )
    return job

# ─────────────────────────────────────────
# GET ALL JOBS
# ─────────────────────────────────────────

@router.get("/")
def get_jobs(
    machine_id:  Optional[int] = Query(None),
    variety_id:  Optional[int] = Query(None),
    status:      Optional[str] = Query(None),
    date_from:   Optional[str] = Query(None),
    date_to:     Optional[str] = Query(None),
    search:      Optional[str] = Query(None),
    limit:       int = Query(50, le=500),
    offset:      int = Query(0),
):
    conn   = get_db()
    cursor = conn.cursor()

    query = """
        SELECT
            mj.*,
            mc.name     AS machine_name,
            i.name      AS palay_item_name,
            i.item_code AS palay_item_code,
            w.name      AS palay_warehouse_name,
            pv.name     AS variety_name,
            COALESCE(
                (SELECT SUM(mo.output_kg)
                 FROM milling_outputs mo
                 WHERE mo.job_id = mj.id), 0
            ) AS total_output_kg
        FROM milling_jobs mj
        LEFT JOIN machines        mc ON mc.id = mj.machine_id
        LEFT JOIN items            i ON i.id  = mj.palay_item_id
        LEFT JOIN warehouses       w ON w.id  = mj.palay_warehouse_id
        LEFT JOIN palay_varieties pv ON pv.id = mj.variety_id
        WHERE 1=1
    """
    params = []

    if machine_id:
        query += " AND mj.machine_id = ?"
        params.append(machine_id)
    if variety_id:
        query += " AND mj.variety_id = ?"
        params.append(variety_id)
    if status:
        query += " AND mj.status = ?"
        params.append(status)
    if date_from:
        query += " AND mj.job_date >= ?"
        params.append(date_from)
    if date_to:
        query += " AND mj.job_date <= ?"
        params.append(date_to)
    if search:
        query += " AND (mj.job_number LIKE ? OR mc.name LIKE ? OR pv.name LIKE ?)"
        s = f"%{search}%"
        params.extend([s, s, s])

    cursor.execute(f"SELECT COUNT(*) AS total FROM ({query})", params)
    total = cursor.fetchone()["total"]

    query += " ORDER BY mj.job_date DESC, mj.id DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])

    cursor.execute(query, params)
    jobs = []
    for row in cursor.fetchall():
        j = dict(row)
        j["recovery_rate"] = round(
            (j["total_output_kg"] / j["palay_input_kg"] * 100)
            if j["palay_input_kg"] > 0 else 0, 1
        )
        jobs.append(j)

    conn.close()
    return {"data": jobs, "total": total, "limit": limit, "offset": offset}

# ─────────────────────────────────────────
# GET SINGLE JOB
# ─────────────────────────────────────────

@router.get("/{job_id}")
def get_job(job_id: int):
    conn   = get_db()
    cursor = conn.cursor()
    job    = get_full_job(cursor, job_id)
    conn.close()
    if not job:
        raise HTTPException(status_code=404, detail="Milling job not found")
    return job

# ─────────────────────────────────────────
# CREATE MILLING JOB
# ─────────────────────────────────────────

@router.post("/", status_code=201)
def create_job(data: MillingJobCreate):
    if not data.outputs:
        raise HTTPException(status_code=400, detail="At least one output is required")
    if data.palay_input_kg <= 0:
        raise HTTPException(status_code=400, detail="Palay input weight must be greater than 0")

    conn   = get_db()
    cursor = conn.cursor()

    # Validate palay item exists and is a raw material
    cursor.execute("""
        SELECT i.id, i.name, ic.name AS category_name
        FROM items i
        LEFT JOIN item_categories ic ON ic.id = i.category_id
        WHERE i.id = ? AND i.is_active = 1
    """, (data.palay_item_id,))
    palay_item = cursor.fetchone()
    if not palay_item:
        raise HTTPException(status_code=404, detail="Palay item not found")

    # Check palay stock
    cursor.execute("""
        SELECT COALESCE(quantity, 0) AS qty
        FROM item_stock
        WHERE item_id = ? AND warehouse_id = ?
    """, (data.palay_item_id, data.palay_warehouse_id))
    stock = cursor.fetchone()
    available = stock["qty"] if stock else 0

    if data.palay_input_kg > available:
        raise HTTPException(
            status_code=400,
            detail=f"Insufficient palay stock. Available: {available} kg, Requested: {data.palay_input_kg} kg"
        )

    # Validate each output item
    outputs_validated = []
    for out in data.outputs:
        if out.output_kg <= 0:
            raise HTTPException(status_code=400, detail="Output weight must be greater than 0")

        cursor.execute("""
            SELECT i.id, i.name, i.rice_grade
            FROM items i
            WHERE i.id = ? AND i.is_active = 1
        """, (out.item_id,))
        item = cursor.fetchone()
        if not item:
            raise HTTPException(status_code=404, detail=f"Output item ID {out.item_id} not found")

        cursor.execute("SELECT id FROM warehouses WHERE id = ?", (out.warehouse_id,))
        if not cursor.fetchone():
            raise HTTPException(status_code=404, detail=f"Warehouse ID {out.warehouse_id} not found")

        outputs_validated.append({
            "item_id":     out.item_id,
            "warehouse_id": out.warehouse_id,
            "item_name":   item["name"],
            "rice_grade":  item["rice_grade"] or "",
            "output_kg":   out.output_kg,
        })

    job_number = gen_job_number(cursor)

    # ── INSERT JOB HEADER ──
    cursor.execute("""
        INSERT INTO milling_jobs (
            job_number, job_date, machine_id,
            palay_item_id, palay_warehouse_id, variety_id,
            palay_input_kg,
            status, notes, created_at, updated_at
        ) VALUES (?,?,?,?,?,?,?,'Completed',?,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)
    """, (
        job_number, data.job_date, data.machine_id,
        data.palay_item_id, data.palay_warehouse_id, data.variety_id,
        data.palay_input_kg,
        data.notes
    ))
    job_id = cursor.lastrowid

    # ── DEDUCT PALAY FROM INVENTORY ──
    new_palay_qty = available - data.palay_input_kg
    cursor.execute("""
        UPDATE item_stock
        SET quantity = ?, updated_at = CURRENT_TIMESTAMP
        WHERE item_id = ? AND warehouse_id = ?
    """, (new_palay_qty, data.palay_item_id, data.palay_warehouse_id))

    cursor.execute("""
        INSERT INTO stock_movements (
            item_id, warehouse_id, movement_type,
            quantity, quantity_before, quantity_after,
            reference_type, reference_id, notes, created_at
        ) VALUES (?,?,'OUT',?,?,?,'Milling',?,?,CURRENT_TIMESTAMP)
    """, (
        data.palay_item_id, data.palay_warehouse_id,
        -data.palay_input_kg, available, new_palay_qty,
        job_id, f"Milling input: {job_number}"
    ))

    # ── INSERT OUTPUTS + ADD TO INVENTORY ──
    for out in outputs_validated:
        cursor.execute("""
            INSERT INTO milling_outputs (
                job_id, item_id, warehouse_id,
                item_name, rice_grade, output_kg, created_at
            ) VALUES (?,?,?,?,?,?,CURRENT_TIMESTAMP)
        """, (
            job_id, out["item_id"], out["warehouse_id"],
            out["item_name"], out["rice_grade"], out["output_kg"]
        ))

        # Get current stock of output item
        cursor.execute("""
            SELECT COALESCE(quantity, 0) AS qty
            FROM item_stock
            WHERE item_id = ? AND warehouse_id = ?
        """, (out["item_id"], out["warehouse_id"]))
        out_stock = cursor.fetchone()
        current_out = out_stock["qty"] if out_stock else 0
        new_out_qty = current_out + out["output_kg"]

        # Update or insert stock
        cursor.execute("""
            INSERT INTO item_stock (item_id, warehouse_id, quantity, updated_at)
            VALUES (?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(item_id, warehouse_id) DO UPDATE SET
                quantity   = ?,
                updated_at = CURRENT_TIMESTAMP
        """, (out["item_id"], out["warehouse_id"], new_out_qty, new_out_qty))

        # ── Write batch record for aging/FIFO tracking ──
        batch_number = f"{job_number}-{out['item_id']}"
        cursor.execute("""
            INSERT INTO item_batches (
                item_id, warehouse_id, batch_number,
                quantity, remaining_quantity, cost_per_unit,
                production_date, acquisition_date,
                milling_job_id, reference_type, reference_id,
                created_at
            ) VALUES (?,?,?,?,?,0,?,?,?,'Milling',?,CURRENT_TIMESTAMP)
        """, (
            out["item_id"], out["warehouse_id"], batch_number,
            out["output_kg"], out["output_kg"],
            data.job_date, data.job_date,
            job_id, job_id
        ))

        # Log movement
        cursor.execute("""
            INSERT INTO stock_movements (
                item_id, warehouse_id, movement_type,
                quantity, quantity_before, quantity_after,
                reference_type, reference_id, notes, created_at
            ) VALUES (?,?,'IN',?,?,?,'Milling',?,?,CURRENT_TIMESTAMP)
        """, (
            out["item_id"], out["warehouse_id"],
            out["output_kg"], current_out, new_out_qty,
            job_id, f"Milling output: {job_number}"
        ))

    conn.commit()
    conn.close()
    return {
        "message":    "Milling job recorded successfully",
        "job_id":     job_id,
        "job_number": job_number,
        "palay_consumed_kg": data.palay_input_kg,
        "total_outputs": len(outputs_validated)
    }

# ─────────────────────────────────────────
# UPDATE JOB (header only, non-destructive)
# ─────────────────────────────────────────

@router.put("/{job_id}")
def update_job(job_id: int, data: MillingJobUpdate):
    conn   = get_db()
    cursor = conn.cursor()

    cursor.execute("SELECT * FROM milling_jobs WHERE id = ?", (job_id,))
    if not cursor.fetchone():
        raise HTTPException(status_code=404, detail="Milling job not found")

    fields = {k: v for k, v in data.dict().items() if v is not None}
    if not fields:
        raise HTTPException(status_code=400, detail="No fields to update")

    fields["updated_at"] = datetime.now().isoformat()
    set_clause = ", ".join([f"{k} = ?" for k in fields])
    values     = list(fields.values()) + [job_id]
    cursor.execute(f"UPDATE milling_jobs SET {set_clause} WHERE id = ?", values)

    conn.commit()
    conn.close()
    return {"message": "Milling job updated"}

# ─────────────────────────────────────────
# CANCEL JOB (reverses all inventory moves)
# ─────────────────────────────────────────

@router.delete("/{job_id}")
def cancel_job(job_id: int):
    conn   = get_db()
    cursor = conn.cursor()

    cursor.execute("SELECT * FROM milling_jobs WHERE id = ?", (job_id,))
    job = cursor.fetchone()
    if not job:
        raise HTTPException(status_code=404, detail="Milling job not found")
    if job["status"] == "Cancelled":
        raise HTTPException(status_code=400, detail="Job already cancelled")

    # ── RESTORE PALAY ──
    cursor.execute("""
        UPDATE item_stock
        SET quantity = quantity + ?, updated_at = CURRENT_TIMESTAMP
        WHERE item_id = ? AND warehouse_id = ?
    """, (job["palay_input_kg"], job["palay_item_id"], job["palay_warehouse_id"]))

    cursor.execute("""
        INSERT INTO stock_movements (
            item_id, warehouse_id, movement_type,
            quantity, reference_type, reference_id, notes, created_at
        ) VALUES (?,?,'IN',?,'Milling Cancellation',?,?,CURRENT_TIMESTAMP)
    """, (
        job["palay_item_id"], job["palay_warehouse_id"],
        job["palay_input_kg"], job_id, f"Cancelled: {job['job_number']}"
    ))

    # ── REVERSE OUTPUTS ──
    cursor.execute("SELECT * FROM milling_outputs WHERE job_id = ?", (job_id,))
    outputs = cursor.fetchall()

    for out in outputs:
        cursor.execute("""
            UPDATE item_stock
            SET quantity = MAX(0, quantity - ?), updated_at = CURRENT_TIMESTAMP
            WHERE item_id = ? AND warehouse_id = ?
        """, (out["output_kg"], out["item_id"], out["warehouse_id"]))

        # Zero out batch record
        cursor.execute("""
            UPDATE item_batches SET remaining_quantity = 0
            WHERE milling_job_id = ? AND item_id = ? AND warehouse_id = ?
        """, (job_id, out["item_id"], out["warehouse_id"]))

        cursor.execute("""
            INSERT INTO stock_movements (
                item_id, warehouse_id, movement_type,
                quantity, reference_type, reference_id, notes, created_at
            ) VALUES (?,?,'OUT',?,'Milling Cancellation',?,?,CURRENT_TIMESTAMP)
        """, (
            out["item_id"], out["warehouse_id"],
            -out["output_kg"], job_id, f"Cancelled output: {job['job_number']}"
        ))

    cursor.execute("""
        UPDATE milling_jobs SET status = 'Cancelled', updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
    """, (job_id,))

    conn.commit()
    conn.close()
    return {"message": "Milling job cancelled and inventory reversed"}

# ─────────────────────────────────────────
# MACHINES CRUD
# ─────────────────────────────────────────

@router.get("/machines/all")
def get_machines():
    conn   = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT m.*,
            COUNT(mj.id) AS total_jobs,
            COALESCE(SUM(mj.palay_input_kg), 0) AS total_palay_milled
        FROM machines m
        LEFT JOIN milling_jobs mj ON mj.machine_id = m.id AND mj.status != 'Cancelled'
        WHERE m.is_active = 1
        GROUP BY m.id
        ORDER BY m.name
    """)
    data = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return data

@router.post("/machines/", status_code=201)
def create_machine(data: MachineCreate):
    conn   = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO machines (name, description) VALUES (?,?)",
        (data.name, data.description)
    )
    conn.commit()
    new_id = cursor.lastrowid
    conn.close()
    return {"message": "Machine added", "id": new_id}

@router.delete("/machines/{machine_id}")
def delete_machine(machine_id: int):
    conn   = get_db()
    cursor = conn.cursor()
    cursor.execute("UPDATE machines SET is_active = 0 WHERE id = ?", (machine_id,))
    conn.commit()
    conn.close()
    return {"message": "Machine deactivated"}

# ─────────────────────────────────────────
# DASHBOARD STATS
# ─────────────────────────────────────────

@router.get("/stats/summary")
def get_stats():
    conn   = get_db()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT
            COUNT(*)                        AS today_jobs,
            COALESCE(SUM(palay_input_kg),0) AS today_palay_kg
        FROM milling_jobs
        WHERE job_date = DATE('now') AND status != 'Cancelled'
    """)
    today = dict(cursor.fetchone())

    cursor.execute("""
        SELECT
            COUNT(*)                        AS month_jobs,
            COALESCE(SUM(palay_input_kg),0) AS month_palay_kg
        FROM milling_jobs
        WHERE strftime('%Y-%m', job_date) = strftime('%Y-%m', 'now')
          AND status != 'Cancelled'
    """)
    month = dict(cursor.fetchone())

    # Total output this month by item
    cursor.execute("""
        SELECT
            mo.item_name,
            mo.rice_grade,
            SUM(mo.output_kg) AS total_kg
        FROM milling_outputs mo
        JOIN milling_jobs mj ON mj.id = mo.job_id
        WHERE strftime('%Y-%m', mj.job_date) = strftime('%Y-%m', 'now')
          AND mj.status != 'Cancelled'
        GROUP BY mo.item_id
        ORDER BY total_kg DESC
    """)
    month_outputs = [dict(r) for r in cursor.fetchall()]

    # Average recovery rate this month
    cursor.execute("""
        SELECT
            AVG(
                CASE WHEN palay_input_kg > 0
                THEN (
                    SELECT SUM(mo.output_kg)
                    FROM milling_outputs mo
                    WHERE mo.job_id = mj.id
                ) / palay_input_kg * 100
                ELSE NULL END
            ) AS avg_recovery
        FROM milling_jobs mj
        WHERE strftime('%Y-%m', job_date) = strftime('%Y-%m', 'now')
          AND status != 'Cancelled'
    """)
    avg_recovery = cursor.fetchone()["avg_recovery"] or 0

    conn.close()
    return {
        "today":        today,
        "month":        month,
        "month_outputs": month_outputs,
        "avg_recovery": round(avg_recovery, 1)
    }
