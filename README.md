# E-Commerce

A multi-vendor fashion marketplace built with Django. Customers can discover products, shop and manage orders, while vendors get a separate space to run their own inventory.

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

Set `SECRET_KEY`, `ALLOWED_HOSTS`, and the database settings in `.env`. For MySQL, install the MySQL client development headers and build tools required by `mysqlclient`. Optional credentials enable Google sign-in, email invitations, Stripe payments, and Shippo shipping. Shippo test mode is enabled by default in the example configuration.

```bash
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Open <http://127.0.0.1:8000/>. Create an admin account with
`python manage.py createsuperuser` before importing products or creating vendors.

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

If the CSV is absent, the command can offer to download the source archive (about 2.6 GB). Imported products are assigned to demo vendors. Review the generated data before treating it as production catalog content.

## Tests

```bash
ENV_CONFIG=test pytest
```

Tests use SQLite and an in-memory cache; external payment, shipping, and email services are not required.
