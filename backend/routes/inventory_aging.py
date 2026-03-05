from fastapi import APIRouter, Query
from typing import Optional
from database import get_db
from datetime import date

router = APIRouter()

@router.get("/aging")
def get_inventory_aging(
    category: Optional[str] = Query(None),
    warehouse_id: Optional[int] = Query(None),
):
    """
    Returns per-item aging breakdown using item_batches.
    Each row = one item with its oldest batch date, avg days in warehouse,
    current stock, and stock-to-sales ratio.
    """
    conn   = get_db()
    cursor = conn.cursor()
    today  = date.today().isoformat()

    cursor.execute("""
        SELECT
            i.id            AS item_id,
            i.name          AS item_name,
            i.item_code,
            i.rice_grade,
            ic.name         AS category_name,
            w.id            AS warehouse_id,
            w.name          AS warehouse_name,

            -- Stock on hand
            COALESCE(ist.quantity, 0)  AS current_stock,

            -- Batch aging
            COUNT(ib.id)               AS batch_count,
            MIN(ib.production_date)    AS oldest_batch_date,
            MAX(ib.production_date)    AS newest_batch_date,
            SUM(ib.remaining_quantity) AS batch_remaining,

            -- Weighted avg days: sum(days * qty) / sum(qty)
            CASE
              WHEN SUM(ib.remaining_quantity) > 0
              THEN ROUND(
                SUM(
                  (JULIANDAY(?) - JULIANDAY(ib.production_date))
                  * ib.remaining_quantity
                ) / SUM(ib.remaining_quantity)
              , 1)
              ELSE NULL
            END AS avg_days_in_warehouse,

            -- Oldest batch age in days
            CASE
              WHEN MIN(ib.production_date) IS NOT NULL
              THEN CAST(JULIANDAY(?) - JULIANDAY(MIN(ib.production_date)) AS INTEGER)
              ELSE NULL
            END AS oldest_batch_days

        FROM items i
        LEFT JOIN item_categories  ic  ON ic.id  = i.category_id
        LEFT JOIN item_stock       ist ON ist.item_id = i.id
                                      AND ist.warehouse_id = (
                                          CASE WHEN ? IS NOT NULL THEN ? ELSE ist.warehouse_id END
                                      )
        LEFT JOIN warehouses       w   ON w.id   = ist.warehouse_id
        LEFT JOIN item_batches     ib  ON ib.item_id      = i.id
                                      AND ib.warehouse_id = ist.warehouse_id
                                      AND ib.remaining_quantity > 0
        WHERE i.is_active = 1
          AND ist.quantity > 0
    """, (today, today, warehouse_id, warehouse_id))

    # Simpler, more reliable query
    cursor.execute("""
        SELECT
            i.id            AS item_id,
            i.name          AS item_name,
            i.item_code,
            i.rice_grade,
            ic.name         AS category_name,
            ist.warehouse_id,
            w.name          AS warehouse_name,
            COALESCE(ist.quantity, 0) AS current_stock

        FROM items i
        JOIN item_stock      ist ON ist.item_id = i.id
        JOIN warehouses      w   ON w.id = ist.warehouse_id
        LEFT JOIN item_categories ic ON ic.id = i.category_id
        WHERE i.is_active = 1
          AND ist.quantity > 0
          AND (? IS NULL OR ist.warehouse_id = ?)
          AND (? IS NULL OR LOWER(ic.name) LIKE ?)
        ORDER BY ic.name, i.name
    """, (
        warehouse_id, warehouse_id,
        category, f"%{category}%" if category else None
    ))

    rows = [dict(r) for r in cursor.fetchall()]

    result = []
    for row in rows:
        item_id = row["item_id"]
        wh_id   = row["warehouse_id"]

        # Get batches for this item+warehouse
        cursor.execute("""
            SELECT
                id, batch_number, production_date,
                quantity, remaining_quantity,
                milling_job_id
            FROM item_batches
            WHERE item_id = ? AND warehouse_id = ?
              AND remaining_quantity > 0
            ORDER BY production_date ASC, id ASC
        """, (item_id, wh_id))
        batches = [dict(b) for b in cursor.fetchall()]

        # Compute aging from batches
        if batches:
            total_remaining = sum(b["remaining_quantity"] for b in batches)
            weighted_days   = sum(
                (
                    (date.fromisoformat(today) - date.fromisoformat(b["production_date"])).days
                    if b["production_date"] else 0
                ) * b["remaining_quantity"]
                for b in batches
            )
            avg_days = round(weighted_days / total_remaining, 1) if total_remaining > 0 else 0
            oldest   = batches[0]["production_date"]
            oldest_days = (date.fromisoformat(today) - date.fromisoformat(oldest)).days if oldest else None

            batch_details = []
            for b in batches:
                days = (
                    (date.fromisoformat(today) - date.fromisoformat(b["production_date"])).days
                    if b["production_date"] else None
                )
                batch_details.append({
                    "batch_number":     b["batch_number"],
                    "production_date":  b["production_date"],
                    "days_in_warehouse": days,
                    "original_qty":     b["quantity"],
                    "remaining_qty":    b["remaining_quantity"],
                    "milling_job_id":   b["milling_job_id"],
                })
        else:
            avg_days      = None
            oldest        = None
            oldest_days   = None
            total_remaining = 0
            batch_details = []

        # Stock-to-sales ratio: avg monthly sales for this item
        cursor.execute("""
            SELECT
                COALESCE(SUM(soi.quantity_sacks), 0) AS total_sold,
                COUNT(DISTINCT strftime('%Y-%m', so.sale_date)) AS months_active
            FROM sales_order_items soi
            JOIN sales_orders so ON so.id = soi.so_id
            WHERE soi.item_id = ?
              AND soi.warehouse_id = ?
              AND so.status != 'Cancelled'
              AND so.sale_date >= DATE('now', '-6 months')
        """, (item_id, wh_id))
        sales_row = cursor.fetchone()
        total_sold_6mo = sales_row["total_sold"] or 0
        months_active  = max(sales_row["months_active"] or 1, 1)
        avg_monthly_sales = round(total_sold_6mo / 6, 2)  # Always divide by 6 months window

        # Stock-to-sales ratio in months
        if avg_monthly_sales > 0:
            stock_to_sales_months = round(row["current_stock"] / avg_monthly_sales, 1)
        else:
            stock_to_sales_months = None  # No sales history

        # Aging bucket
        if oldest_days is None:
            aging_bucket = "No Batch Data"
        elif oldest_days <= 7:
            aging_bucket = "Fresh (≤7 days)"
        elif oldest_days <= 14:
            aging_bucket = "1–2 Weeks"
        elif oldest_days <= 30:
            aging_bucket = "2–4 Weeks"
        elif oldest_days <= 60:
            aging_bucket = "1–2 Months"
        else:
            aging_bucket = "Over 2 Months"

        result.append({
            **row,
            "avg_days_in_warehouse":  avg_days,
            "oldest_batch_date":      oldest,
            "oldest_batch_days":      oldest_days,
            "batch_remaining_total":  total_remaining,
            "batch_count":            len(batches),
            "batches":                batch_details,
            "avg_monthly_sales":      avg_monthly_sales,
            "total_sold_6mo":         total_sold_6mo,
            "stock_to_sales_months":  stock_to_sales_months,
            "aging_bucket":           aging_bucket,
        })

    # Summary stats
    items_with_data   = [r for r in result if r["oldest_batch_days"] is not None]
    over_30_days      = [r for r in items_with_data if (r["oldest_batch_days"] or 0) > 30]
    over_14_days      = [r for r in items_with_data if (r["oldest_batch_days"] or 0) > 14]
    slow_moving       = [r for r in result if r["stock_to_sales_months"] and r["stock_to_sales_months"] > 3]

    conn.close()
    return {
        "items": result,
        "summary": {
            "total_items":          len(result),
            "items_with_batch_data": len(items_with_data),
            "over_14_days":         len(over_14_days),
            "over_30_days":         len(over_30_days),
            "slow_moving":          len(slow_moving),
        }
    }


@router.get("/stock-to-sales")
def get_stock_to_sales(warehouse_id: Optional[int] = Query(None)):
    """Quick stock-to-sales ratio table without batch detail."""
    conn   = get_db()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT
            i.id, i.name AS item_name, i.item_code, i.rice_grade,
            ic.name AS category_name,
            ist.warehouse_id,
            w.name  AS warehouse_name,
            COALESCE(ist.quantity, 0) AS current_stock,

            COALESCE((
                SELECT SUM(soi.quantity_sacks)
                FROM sales_order_items soi
                JOIN sales_orders so ON so.id = soi.so_id
                WHERE soi.item_id = i.id
                  AND soi.warehouse_id = ist.warehouse_id
                  AND so.status != 'Cancelled'
                  AND so.sale_date >= DATE('now', '-30 days')
            ), 0) AS sold_last_30d,

            COALESCE((
                SELECT SUM(soi.quantity_sacks)
                FROM sales_order_items soi
                JOIN sales_orders so ON so.id = soi.so_id
                WHERE soi.item_id = i.id
                  AND soi.warehouse_id = ist.warehouse_id
                  AND so.status != 'Cancelled'
                  AND so.sale_date >= DATE('now', '-90 days')
            ), 0) AS sold_last_90d

        FROM items i
        JOIN item_stock      ist ON ist.item_id = i.id
        JOIN warehouses      w   ON w.id = ist.warehouse_id
        LEFT JOIN item_categories ic ON ic.id = i.category_id
        WHERE i.is_active = 1
          AND ist.quantity > 0
          AND (? IS NULL OR ist.warehouse_id = ?)
        ORDER BY ic.name, i.name
    """, (warehouse_id, warehouse_id))

    rows = []
    for r in cursor.fetchall():
        r = dict(r)
        daily_rate = r["sold_last_90d"] / 90 if r["sold_last_90d"] > 0 else 0
        r["days_of_stock"] = round(r["current_stock"] / daily_rate, 0) if daily_rate > 0 else None
        r["monthly_rate"]  = round(r["sold_last_30d"], 2)
        rows.append(r)

    conn.close()
    return {"items": rows}
