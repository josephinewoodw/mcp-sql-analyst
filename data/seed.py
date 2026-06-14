"""
Seed script: generates data/demo.db with a synthetic e-commerce/sales dataset.

Schema
------
customers     : 100 rows  — id, name, email, region, signup_date, tier
products      : 50 rows   — id, name, category, unit_price, sku
orders        : 200 rows  — id, customer_id, order_date, status, shipping_region
order_items   : 400 rows  — id, order_id, product_id, quantity, unit_price_at_sale

All data is synthetic. No real names, no real products, no real emails.
Primary keys are sequential integers; no UUIDs.

Usage
-----
    python data/seed.py            # writes data/demo.db (overwrites if exists)
    python data/seed.py --dry-run  # prints row counts, no write

The database is committed to the repo. Re-run this script if you want to
regenerate it (e.g., to add more rows or change the schema).
"""

import argparse
import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

RANDOM_SEED = 42  # keep output deterministic
random.seed(RANDOM_SEED)

DB_PATH = Path(__file__).parent / "demo.db"

# ---------------------------------------------------------------------------
# Synthetic data pools (no real personal data)
# ---------------------------------------------------------------------------

REGIONS = ["Northeast", "Southeast", "Midwest", "West", "Pacific Northwest"]

CUSTOMER_TIERS = ["Standard", "Premium", "Enterprise"]

PRODUCT_CATEGORIES = ["Hardware", "Software", "Services", "Accessories", "Support"]

ORDER_STATUSES = ["pending", "confirmed", "shipped", "delivered", "cancelled"]

# Fake but plausible-sounding product names
PRODUCT_NAMES = [
    "Core License - Annual",
    "Core License - Monthly",
    "Enterprise Suite",
    "Starter Pack",
    "Pro Bundle",
    "Data Connector",
    "Analytics Module",
    "Security Add-on",
    "API Access - 100k calls",
    "API Access - 1M calls",
    "Desktop Client",
    "Mobile Client",
    "Cloud Storage - 100GB",
    "Cloud Storage - 1TB",
    "Priority Support",
    "Standard Support",
    "Onboarding Services",
    "Training Package - Basic",
    "Training Package - Advanced",
    "Integration Kit",
    "Audit Log Extension",
    "SSO Connector",
    "SAML Module",
    "Custom Reporting",
    "White-label Option",
    "USB Hub - 4 Port",
    "USB Hub - 7 Port",
    "Webcam HD",
    "Webcam 4K",
    "Keyboard - Mechanical",
    "Keyboard - Membrane",
    "Monitor Arm",
    "Laptop Stand",
    "Power Adapter - USB-C",
    "Power Adapter - AC",
    "Headset - Standard",
    "Headset - Noise Cancelling",
    "Docking Station",
    "Portable SSD - 512GB",
    "Portable SSD - 1TB",
    "Wireless Mouse",
    "Ergonomic Mouse",
    "Display Cleaner Kit",
    "Cable Management Set",
    "Screen Privacy Filter",
    "Extended Warranty - 1yr",
    "Extended Warranty - 2yr",
    "Migration Service",
    "Deployment Service",
    "Custom Development - 10hrs",
]

assert len(PRODUCT_NAMES) == 50, "Expected exactly 50 product names"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def random_date(start: date, end: date) -> str:
    delta = (end - start).days
    return (start + timedelta(days=random.randint(0, delta))).isoformat()


def fake_email(customer_id: int) -> str:
    domains = ["example.com", "acme-corp.io", "contoso.net", "fabrikam.org", "demo.biz"]
    return f"customer{customer_id:04d}@{random.choice(domains)}"


# ---------------------------------------------------------------------------
# Row generators
# ---------------------------------------------------------------------------


def make_customers(n: int = 100) -> list[dict]:
    rows = []
    for i in range(1, n + 1):
        rows.append(
            {
                "id": i,
                "name": f"Customer {i:04d}",
                "email": fake_email(i),
                "region": random.choice(REGIONS),
                "signup_date": random_date(date(2020, 1, 1), date(2024, 12, 31)),
                "tier": random.choice(CUSTOMER_TIERS),
            }
        )
    return rows


def make_products() -> list[dict]:
    rows = []
    for i, name in enumerate(PRODUCT_NAMES, start=1):
        category = random.choice(PRODUCT_CATEGORIES)
        # Price range varies by category
        if category == "Services":
            price = round(random.uniform(500, 5000), 2)
        elif category == "Software":
            price = round(random.uniform(49, 999), 2)
        elif category == "Hardware":
            price = round(random.uniform(25, 400), 2)
        elif category == "Support":
            price = round(random.uniform(100, 2000), 2)
        else:  # Accessories
            price = round(random.uniform(10, 150), 2)

        rows.append(
            {
                "id": i,
                "name": name,
                "category": category,
                "unit_price": price,
                "sku": f"SKU-{i:04d}",
            }
        )
    return rows


def make_orders(n: int = 200, num_customers: int = 100) -> list[dict]:
    rows = []
    for i in range(1, n + 1):
        rows.append(
            {
                "id": i,
                "customer_id": random.randint(1, num_customers),
                "order_date": random_date(date(2023, 1, 1), date(2025, 6, 30)),
                "status": random.choice(ORDER_STATUSES),
                "shipping_region": random.choice(REGIONS),
            }
        )
    return rows


def make_order_items(
    n: int = 400, num_orders: int = 200, num_products: int = 50
) -> list[dict]:
    rows = []
    for i in range(1, n + 1):
        product_id = random.randint(1, num_products)
        quantity = random.randint(1, 10)
        # Slightly vary price from list price to simulate negotiated discounts
        rows.append(
            {
                "id": i,
                "order_id": random.randint(1, num_orders),
                "product_id": product_id,
                "quantity": quantity,
                "unit_price_at_sale": None,  # filled below after products exist
            }
        )
    return rows


# ---------------------------------------------------------------------------
# DDL
# ---------------------------------------------------------------------------

DDL = """
CREATE TABLE IF NOT EXISTS customers (
    id           INTEGER PRIMARY KEY,
    name         TEXT    NOT NULL,
    email        TEXT    NOT NULL UNIQUE,
    region       TEXT    NOT NULL,
    signup_date  TEXT    NOT NULL,   -- ISO 8601 YYYY-MM-DD
    tier         TEXT    NOT NULL    -- Standard | Premium | Enterprise
);

CREATE TABLE IF NOT EXISTS products (
    id           INTEGER PRIMARY KEY,
    name         TEXT    NOT NULL,
    category     TEXT    NOT NULL,
    unit_price   REAL    NOT NULL,
    sku          TEXT    NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS orders (
    id              INTEGER PRIMARY KEY,
    customer_id     INTEGER NOT NULL REFERENCES customers(id),
    order_date      TEXT    NOT NULL,   -- ISO 8601 YYYY-MM-DD
    status          TEXT    NOT NULL,   -- pending | confirmed | shipped | delivered | cancelled
    shipping_region TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS order_items (
    id                  INTEGER PRIMARY KEY,
    order_id            INTEGER NOT NULL REFERENCES orders(id),
    product_id          INTEGER NOT NULL REFERENCES products(id),
    quantity            INTEGER NOT NULL,
    unit_price_at_sale  REAL    NOT NULL
);
"""


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def seed(db_path: Path, dry_run: bool = False) -> None:
    customers = make_customers()
    products = make_products()
    orders = make_orders()

    # Build price lookup to populate unit_price_at_sale
    price_by_id = {p["id"]: p["unit_price"] for p in products}
    order_items = make_order_items()
    for item in order_items:
        base_price = price_by_id[item["product_id"]]
        # Apply a small random discount (0–15 %)
        discount = random.uniform(0, 0.15)
        item["unit_price_at_sale"] = round(base_price * (1 - discount), 2)

    if dry_run:
        print("DRY RUN — no file written")
        print(f"  customers:   {len(customers)} rows")
        print(f"  products:    {len(products)} rows")
        print(f"  orders:      {len(orders)} rows")
        print(f"  order_items: {len(order_items)} rows")
        return

    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(DDL)

        conn.executemany(
            "INSERT INTO customers VALUES (:id,:name,:email,:region,:signup_date,:tier)",
            customers,
        )
        conn.executemany(
            "INSERT INTO products VALUES (:id,:name,:category,:unit_price,:sku)",
            products,
        )
        conn.executemany(
            "INSERT INTO orders VALUES (:id,:customer_id,:order_date,:status,:shipping_region)",
            orders,
        )
        conn.executemany(
            "INSERT INTO order_items VALUES (:id,:order_id,:product_id,:quantity,:unit_price_at_sale)",
            order_items,
        )

        conn.commit()
        print(f"Seeded {db_path}")
        print(f"  customers:   {len(customers)} rows")
        print(f"  products:    {len(products)} rows")
        print(f"  orders:      {len(orders)} rows")
        print(f"  order_items: {len(order_items)} rows")
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Seed data/demo.db")
    parser.add_argument("--dry-run", action="store_true", help="Print counts, no write")
    args = parser.parse_args()
    seed(DB_PATH, dry_run=args.dry_run)
