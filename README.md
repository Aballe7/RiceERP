# Rice Mill ERP — Setup Instructions

## Requirements
- Python 3.10 or higher
- A terminal / command prompt

---

## Step 1 — Install Dependencies

Open terminal inside the `backend` folder and run:

```bash
pip install -r requirements.txt
```

---

## Step 2 — Run the Backend API

```bash
uvicorn main:app --reload --port 8000
```

The API will be running at:
- API Base URL : http://localhost:8000
- API Docs     : http://localhost:8000/docs   ← Interactive API documentation
- Health Check : http://localhost:8000/api/health

---

## Step 3 — Open the Frontend

Open `frontend/inventory.html` in your browser.

> Note: For the frontend to connect to the backend, both must be running at the same time.

---

## API Endpoints — Inventory Module

### Items
| Method | Endpoint                  | Description              |
|--------|---------------------------|--------------------------|
| GET    | /api/items/               | Get all items            |
| GET    | /api/items/{id}           | Get single item          |
| POST   | /api/items/               | Create new item          |
| PUT    | /api/items/{id}           | Update item              |
| DELETE | /api/items/{id}           | Deactivate item          |
| GET    | /api/items/stats/summary  | Dashboard stats          |

### Stock Movements
| Method | Endpoint                      | Description              |
|--------|-------------------------------|--------------------------|
| GET    | /api/stock-movements/         | Get all movements        |
| POST   | /api/stock-movements/adjust   | Manual stock adjustment  |

### Lookup Tables
| Method | Endpoint             | Description       |
|--------|----------------------|-------------------|
| GET    | /api/categories/     | Get categories    |
| GET    | /api/uom/            | Get units         |
| GET    | /api/warehouses/     | Get warehouses    |
| GET    | /api/suppliers/      | Get suppliers     |

---

## Folder Structure

```
rice_mill_erp/
├── backend/
│   ├── main.py              ← FastAPI app entry point
│   ├── database.py          ← Database setup & connection
│   ├── requirements.txt     ← Python dependencies
│   ├── rice_mill_erp.db     ← SQLite database (auto-created)
│   └── routes/
│       ├── items.py         ← Item CRUD + stats
│       ├── stock_movements.py ← Stock movement log + adjustments
│       ├── categories.py    ← Item categories
│       ├── uom.py           ← Units of measure
│       ├── warehouses.py    ← Warehouse management
│       └── suppliers.py     ← Supplier management
└── frontend/
    └── inventory.html       ← Inventory UI
```

---

## Notes
- Database is auto-created on first run with default data
- All deletes are soft deletes (items are deactivated, not removed)
- Stock movements are automatically logged for every IN/OUT
- Switch to PostgreSQL by changing the database connection in `database.py`
