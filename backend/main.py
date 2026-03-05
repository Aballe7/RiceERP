from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from database import init_db
from routes import items, categories, uom, warehouses, stock_movements, suppliers, palay_buying, sales, milling, business_partners, inventory_aging, sacks
import os

app = FastAPI(
    title="Rice Mill ERP API",
    description="Backend API for Rice Mill ERP System",
    version="1.0.0"
)

# Allow frontend to talk to backend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register all route modules
app.include_router(items.router,              prefix="/api/items",             tags=["Items"])
app.include_router(categories.router,         prefix="/api/categories",         tags=["Categories"])
app.include_router(uom.router,                prefix="/api/uom",                tags=["Units of Measure"])
app.include_router(warehouses.router,         prefix="/api/warehouses",         tags=["Warehouses"])
app.include_router(stock_movements.router,    prefix="/api/stock-movements",    tags=["Stock Movements"])
app.include_router(suppliers.router,          prefix="/api/suppliers",          tags=["Suppliers"])
app.include_router(palay_buying.router,       prefix="/api/palay-buying",       tags=["Palay Buying"])
app.include_router(sales.router,              prefix="/api/sales",              tags=["Sales"])
app.include_router(milling.router,            prefix="/api/milling",            tags=["Milling Operations"])
app.include_router(business_partners.router,  prefix="/api/business-partners",  tags=["Business Partners"])
app.include_router(inventory_aging.router,    prefix="/api/inventory",           tags=["Inventory Aging"])
app.include_router(sacks.router,              prefix="/api/sacks",               tags=["Sacks & UOM"])

@app.on_event("startup")
def startup():
    init_db()
    from database import migrate_db
    migrate_db()
    print("✅ Rice Mill ERP API is running.")
    print("🌐 Open your browser at: http://127.0.0.1:8000")

@app.get("/api/health")
def health():
    return {"status": "ok"}

# ── Serve frontend HTML pages ──
FRONTEND = os.path.join(os.path.dirname(__file__), "..", "frontend")

@app.get("/")
def index():
    return FileResponse(os.path.join(FRONTEND, "index.html"))

@app.get("/{page}.html")
def serve_page(page: str):
    filepath = os.path.join(FRONTEND, f"{page}.html")
    if os.path.exists(filepath):
        return FileResponse(filepath)
    return FileResponse(os.path.join(FRONTEND, "index.html"))

# ── Serve static assets (theme.css, etc.) ──
app.mount("/", StaticFiles(directory=FRONTEND), name="frontend")
