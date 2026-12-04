# E-Commerce

A multi-vendor fashion marketplace built with Django. Customers can discover products, shop and manage orders, while vendors get a separate space to run their own inventory.

## What it does

- **Shop the catalog:** browse a three-level product category tree, search products, and read customer reviews.
- **Complete the purchase journey:** manage a cart, check out with Stripe, get shipping rates through Shippo, and view order and delivery information.
- **Manage a vendor shop:** vendors receive an email invitation, activate an account with a password or Google, and create, update, and remove their own products.
- **Keep storefronts separate:** vendors see only their own listings and cannot access customer carts or checkout; product ownership is enforced on inventory operations.
- **Support shipping after checkout:** buy shipping and return labels, and refresh tracking information.

## Engineering highlights

- A Django data model for products, nested categories, vendors, customers, orders, reviews, shipments, and returns.
- Catalog query caching with Redis and targeted invalidation when catalog data changes; the application falls back to database queries when Redis is unavailable.
- A re-runnable product import command that builds category hierarchies, associates images, and records source IDs. Imported synthetic product data is identified in the model rather than presented as real pricing or shipping information.
- Automated tests for storefront and vendor permissions, invitations, catalog behavior, and payment/shipping integrations.
- A Jenkins pipeline that runs tests and deploys the production branch with Gunicorn, Nginx, and systemd.

## Technology

| Area | Tools |
| --- | --- |
| Application | Python, Django 5.1 |
| Data and caching | MySQL, SQLite for tests, Redis |
| Payments and shipping | Stripe, Shippo |
| Accounts | django-allauth, Google OAuth |
| Testing and deployment | pytest, Jenkins, Gunicorn, Nginx, systemd |

## Run locally

Requires Python and a MySQL or MariaDB database. Development uses MySQL by default; to use SQLite instead, set `USE_SQLITE_IN_DEV=true` in `.env`.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Set `SECRET_KEY`, `ALLOWED_HOSTS`, and the database settings in `.env`. For MySQL, install the MySQL client development headers and build tools required by `mysqlclient`. Optional credentials enable Google sign-in, email invitations, Stripe payments, and Shippo shipping. Shippo test mode is enabled by default in the example configuration.

```bash
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Open <http://127.0.0.1:8000/>. The admin account can create vendors and manage the catalog. Redis is used for catalog caching outside tests; set `REDIS_URL` if Redis is not running at its default local address.

### Optional product catalog

The importer expects `products/products.csv` and product images under `products/`. Preview an import before writing to the database:

```bash
python manage.py import_products products/products.csv --dry-run
python manage.py import_products products/products.csv
```

If the CSV is absent, the command can offer to download the source archive (about 2.6 GB). Imported products are assigned to demo vendors. Review the generated data before treating it as production catalog content.

## Tests

```bash
ENV_CONFIG=test pytest
```

Tests use SQLite and an in-memory cache; external payment, shipping, and email services are not required.
