# E-Commerce

A Django storefront with product search, cart and checkout, order history, reviews, and Stripe and Shippo integrations.

## Vendor inventory

Vendors are created by an administrator from **Vendors** in Django admin. Enter the
vendor's name, shop name, email, and address; no Django user needs to be selected or
created. The app emails a seven-day setup link to the vendor, who can create a password
or continue with Google using that email address. Accepting the invitation verifies
their email without another confirmation email. If an invitation expires or email
delivery fails, administrators can resend it from the vendor list. Vendors can manage
their inventory at <http://127.0.0.1:8000/inventory/> and, in the storefront, see only
their own products. Vendor accounts do not have customer cart or checkout access.

Every product must belong to a vendor. Administrators can add products from the
Products page in Django admin, but must select a vendor; administrator accounts
cannot own products. Vendors can manage only their own products.

Product categories are managed by administrators from **Categories** in Django
admin. Migrations create starter categories under **Apparel** and **Accessories**;
staff can add more categories there, and vendors can select leaf categories when
adding or editing products. Existing products without a category remain valid, but
new product forms require one. A category in use by products cannot be deleted.
Product image selections are previewed locally and retained in the browser if form
validation fails, then uploaded with the next submission.

Imported products receive a stable `MNY-{id}` SKU and an initial stock quantity of
zero, in addition to the storefront's existing product, category, image, and shipping
fields.

## Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

On Linux, run `sudo apt install pkg-config libmysqlclient-dev build-essential` to install MySQL build tools and install MySQL or MariaDB client development headers before installing requirements; `mysqlclient` needs them to build.

Set `SECRET_KEY`, `ENV_CONFIG`, and the MySQL credentials in `.env`, then initialize the database and start the app. `ENV_CONFIG` accepts `dev`, `test`, or `prod`: development and production use MySQL by default, while tests use SQLite. In development, set `USE_SQLITE_IN_DEV=true` to use SQLite instead; this setting does not affect test or production database selection. Debug mode is enabled in development and tests, and disabled in production. The product importer is disabled in production.

The storefront uses Redis to cache product and category catalog queries for 60
seconds. Product, category, and review changes invalidate that catalog cache.
Set `REDIS_URL` to your Redis connection URL (the default is
`redis://127.0.0.1:6379/1`). Redis failures are logged and bypassed so the
storefront continues querying the database. Tests use Django's in-memory cache
and do not require a Redis server.

```bash
python manage.py migrate
python manage.py runserver
```

Open <http://127.0.0.1:8000/>. Create an admin account with
`python manage.py createsuperuser` before importing products or creating vendors.

## Shipping cartons

After running migrations, configure available cartons in Django Admin under
**Shipping boxes**. Enter each carton’s inside dimensions for packing, outside
dimensions for carrier rates, dimension unit (`in` or `cm`), empty-box tare
weight in pounds, maximum gross weight in pounds, and whether the box is active.
The displayed inside volume is calculated from its dimensions.

For carts with active boxes configured, checkout first tries the smallest
carton that can hold all packed products. If none can hold the whole order, it
uses multiple active cartons. Product shipping weights are summed and each
carton’s tare weight is added; product dimensions must fit inside the carton,
including rotations. If no active carton can fit an item within its weight
limit, checkout asks for a suitable box to be configured. If no active boxes
are configured, checkout retains the existing one-parcel-per-physical-unit
behavior.

## Import products

Product data and images are stored under `products/` (`MEDIA_ROOT`). The importer
expects `products/products.csv` and an `images/` directory containing `{id}.jpg`
files. Preview the import before writing to the database. A real import requires a
superuser account and automatically creates five verified demo vendor accounts,
then distributes imported products among them. The command prints each new
vendor's username and randomly generated password once; save these credentials
for testing. Re-running the import reuses the same vendor accounts and does not
show their passwords again.

```bash
python manage.py import_products products/products.csv --dry-run
python manage.py import_products products/products.csv
```

If you have not created an administrator yet, run
`python manage.py createsuperuser` first and then return to the import command.

If the CSV is missing, the command interactively offers to download and extract the products archive (about 2.6 GB). Ensure you have enough disk space. You can also use:

```bash
python manage.py import_products products/products.csv --limit 500
python manage.py import_products products/products.csv --wipe
python manage.py import_products --remove_products --dry-run
python manage.py import_products --remove_products
```

`--wipe` deletes previously imported products before importing; `--remove_products` deletes imported products without reimporting. Neither option removes image files.

## Tests

Tests are blocked unless `ENV_CONFIG=test`.

```bash
ENV_CONFIG=test pytest
```

## Production logs

The `ecommerce` systemd service sends application and Gunicorn output to the
journal. Unhandled application exceptions are logged with their traceback.
The service runs as `wizard`; deployment grants that user read/write access to
the media directory while allowing Nginx (`www-data`) to read product media.

```bash
sudo journalctl -u ecommerce.service -f
sudo journalctl -u ecommerce.service --since "1 hour ago"
```
