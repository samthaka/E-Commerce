import csv
from decimal import Decimal, InvalidOperation
import io
from pathlib import PurePath

from django.core.exceptions import ValidationError
from django.db import DatabaseError, transaction
from PIL import Image, UnidentifiedImageError

from .cache import invalidate_catalog_cache
from .models import Category, Product
from .product_sku import generate_product_sku


REQUIRED_COLUMNS = {"name", "price", "category", "image_number"}
OPTIONAL_COLUMNS = {
    "sku",
    "description",
    "stock_quantity",
    "digital",
    "shipping_weight",
    "shipping_length",
    "shipping_width",
    "shipping_height",
    "gender",
    "base_colour",
    "season",
    "year",
    "usage",
}
IMAGE_EXTENSIONS = {".gif", ".jpeg", ".jpg", ".png", ".webp"}


class ProductImportError(Exception):
    pass


class CategoryResolutionRequired(ProductImportError):
    def __init__(self, issues):
        self.issues = issues
        super().__init__("Review the category values before importing.")


def _decimal(value, field, row_number, *, required=False, allow_negative=False):
    value = (value or "").strip()
    if not value and not required:
        return None
    try:
        number = Decimal(value)
    except (InvalidOperation, ValueError):
        number = None
    if number is None or not number.is_finite():
        raise ProductImportError(f"CSV row {row_number}: {field} must be a valid number.")
    if required and number <= 0:
        raise ProductImportError(
            f"CSV row {row_number}: {field} must be greater than zero."
        )
    if number < 0 and not allow_negative:
        raise ProductImportError(f"CSV row {row_number}: {field} must be zero or greater.")
    if number.as_tuple().exponent < -2 or abs(number) >= Decimal("100000"):
        raise ProductImportError(
            f"CSV row {row_number}: {field} allows at most two decimals and five digits."
        )
    return number


def _category_lookup():
    categories = list(Category.objects.prefetch_related("children"))
    matches = {}
    for category in categories:
        for key in {
            category.name.casefold(),
            category.slug.casefold(),
            category.full_path.casefold(),
        }:
            matches.setdefault(key, []).append(category)

    lookup = {}
    for key, candidates in matches.items():
        if len(candidates) == 1 and not candidates[0].children.all():
            lookup[key] = candidates[0]
    return lookup, matches


def _parse_rows(csv_file):
    try:
        text = csv_file.read().decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ProductImportError("The CSV must use UTF-8 encoding.") from exc

    reader = csv.DictReader(io.StringIO(text, newline=""))
    raw_headers = reader.fieldnames or []
    if not raw_headers or any(not header or not header.strip() for header in raw_headers):
        raise ProductImportError("The CSV is empty or has no header row.")
    headers = [header.strip().casefold() for header in raw_headers]
    if len(headers) != len(set(headers)):
        raise ProductImportError("The CSV contains duplicate column names.")
    missing = REQUIRED_COLUMNS - set(headers)
    if missing:
        raise ProductImportError(f"CSV is missing required columns: {', '.join(sorted(missing))}.")
    unknown = set(headers) - REQUIRED_COLUMNS - OPTIONAL_COLUMNS
    if unknown:
        raise ProductImportError(f"CSV has unsupported columns: {', '.join(sorted(unknown))}.")

    rows = []
    for row_number, values in enumerate(reader, start=2):
        if None in values:
            raise ProductImportError(f"CSV row {row_number} has more values than the header.")
        row = {
            header: (values.get(original) or "").strip()
            for header, original in zip(headers, reader.fieldnames)
        }
        if not any(row.values()):
            continue
        rows.append((row_number, row))
    if not rows:
        raise ProductImportError("The CSV contains no product rows.")
    return rows


def _positive_image_number(value):
    if not value or not value.isascii() or not value.isdecimal():
        return None
    try:
        image_number = int(value)
    except ValueError:
        return None
    return image_number if image_number > 0 else None


def _validate_image(upload, row_number):
    if PurePath(upload.name).suffix.casefold() not in IMAGE_EXTENSIONS:
        raise ProductImportError(f"Image for CSV row {row_number} must be a supported image file.")
    if len(PurePath(upload.name).name) > 100:
        raise ProductImportError(
            f"Image filename for CSV row {row_number} must be 100 characters or fewer."
        )
    try:
        upload.seek(0)
        with Image.open(upload) as image:
            image.verify()
        upload.seek(0)
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError, ValueError) as exc:
        raise ProductImportError(f"Image for CSV row {row_number} is not a valid image.") from exc


def import_products_from_uploads(uploads, vendor, category_overrides=None):
    category_overrides = category_overrides or {}
    csv_files, image_files, unsupported = [], [], []
    for upload in uploads:
        extension = PurePath(upload.name).suffix.casefold()
        if extension == ".csv":
            csv_files.append(upload)
        elif extension in IMAGE_EXTENSIONS:
            image_files.append(upload)
        elif not PurePath(upload.name).name.startswith("."):
            unsupported.append(upload.name)
    if len(csv_files) != 1:
        raise ProductImportError("Select exactly one CSV file.")
    if unsupported:
        raise ProductImportError(
            f"Unsupported file(s): {', '.join(sorted(PurePath(name).name for name in unsupported)[:5])}."
        )
    if not image_files:
        raise ProductImportError("The selected folder contains no supported product images.")

    rows = _parse_rows(csv_files[0])
    csv_image_numbers = {}
    for row_number, row in rows:
        image_number = _positive_image_number(row.get("image_number", ""))
        if image_number is None:
            raise ProductImportError(
                f"CSV row {row_number}: image_number must be a positive whole number."
            )
        if image_number in csv_image_numbers:
            raise ProductImportError(
                f"CSV row {row_number}: image_number {image_number} is already used "
                f"on CSV row {csv_image_numbers[image_number]}."
            )
        csv_image_numbers[image_number] = row_number

    images_by_number = {}
    for image_file in image_files:
        image_name = PurePath(image_file.name).name
        image_number = _positive_image_number(PurePath(image_name).stem)
        if image_number is None:
            raise ProductImportError(
                f"Image filename {image_name!r} must be a positive number with an "
                "image extension, for example 1.jpg."
            )
        if image_number in images_by_number:
            other_name = PurePath(images_by_number[image_number].name).name
            raise ProductImportError(
                f"Image files {other_name!r} and {image_name!r} use the same "
                f"image number {image_number}."
            )
        images_by_number[image_number] = image_file

    missing_images = sorted(csv_image_numbers.keys() - images_by_number.keys())
    unreferenced_images = sorted(images_by_number.keys() - csv_image_numbers.keys())
    if missing_images or unreferenced_images:
        problems = []
        if missing_images:
            problems.append(
                "No image file found for image_number(s): "
                + ", ".join(map(str, missing_images))
                + "."
            )
        if unreferenced_images:
            problems.append(
                "Image file number(s) not referenced by the CSV: "
                + ", ".join(map(str, unreferenced_images))
                + "."
            )
        raise ProductImportError(" ".join(problems))

    categories, category_matches = _category_lookup()
    prepared = []
    category_issues = []
    seen_skus = set()
    for row_number, row in rows:
        image_file = images_by_number[
            _positive_image_number(row.get("image_number", ""))
        ]
        if not row.get("name"):
            raise ProductImportError(f"CSV row {row_number}: name is required.")
        if len(row["name"]) > 200:
            raise ProductImportError(f"CSV row {row_number}: name must be 200 characters or fewer.")
        price = _decimal(row.get("price"), "price", row_number, required=True)
        category_value = row.get("category", "")
        override = category_overrides.get(str(row_number), "").strip()
        value_to_resolve = override or category_value
        category = categories.get(value_to_resolve.casefold())
        if category is None:
            matched_categories = category_matches.get(value_to_resolve.casefold(), [])
            parent_category = (
                matched_categories[0]
                if len(matched_categories) == 1 and matched_categories[0].children.all()
                else None
            )
            if override and not matched_categories:
                reason = f"The corrected value {override!r} does not match an existing leaf category."
            elif len(matched_categories) > 1:
                reason = "This value is ambiguous; use a category's full path."
            elif parent_category:
                reason = (
                    f"{parent_category.full_path!r} is a parent category, not a leaf; "
                    "choose one of its child categories."
                )
            elif matched_categories:
                reason = "This value is ambiguous; use a category's full path."
            else:
                reason = "No existing category matches this value."
            category_issues.append({
                "row_number": row_number,
                "product_name": row["name"],
                "value": category_value,
                "correction": override,
                "reason": reason,
                "parent_id": parent_category.pk if parent_category else None,
            })

        sku = row.get("sku") or None
        if sku and (len(sku) > 64 or sku in seen_skus or Product.objects.filter(sku=sku).exists()):
            raise ProductImportError(f"CSV row {row_number}: SKU is too long or already in use.")
        if sku:
            seen_skus.add(sku)

        try:
            stock_quantity = int(row.get("stock_quantity") or 0)
            if not 0 <= stock_quantity <= 2_147_483_647:
                raise ValueError
        except ValueError as exc:
            raise ProductImportError(
                f"CSV row {row_number}: stock_quantity must be a non-negative whole number."
            ) from exc

        digital_text = row.get("digital", "").casefold()
        if digital_text not in {"", "true", "false", "1", "0", "yes", "no"}:
            raise ProductImportError(f"CSV row {row_number}: digital must be true or false.")
        is_digital = digital_text in {"true", "1", "yes"}
        gender = row.get("gender", "")
        if gender and gender not in dict(Product.GENDER_CHOICES):
            raise ProductImportError(f"CSV row {row_number}: gender is not a supported value.")
        year_text = row.get("year", "")
        if year_text:
            try:
                year = int(year_text)
                if not 0 <= year <= 32767:
                    raise ValueError
            except ValueError as exc:
                raise ProductImportError(
                    f"CSV row {row_number}: year must be a whole number between 0 and 32767."
                ) from exc
        else:
            year = None

        values = {
            "name": row["name"],
            "sku": sku,
            "price": price,
            "stock_quantity": stock_quantity,
            "digital": is_digital,
            "description": row.get("description", ""),
            "category": category,
            "gender": gender,
            "base_colour": row.get("base_colour", ""),
            "season": row.get("season", ""),
            "year": year,
            "usage": row.get("usage", ""),
        }
        for field in ("shipping_weight", "shipping_length", "shipping_width", "shipping_height"):
            if not is_digital and not row.get(field):
                raise ProductImportError(
                    f"CSV row {row_number}: {field} is required for physical products "
                    "to support shipping labels."
                )
            values[field] = _decimal(
                row.get(field),
                field,
                row_number,
                required=not is_digital,
                allow_negative=is_digital,
            )
        for field, max_length in (("gender", 10), ("base_colour", 50), ("season", 20), ("usage", 30)):
            if len(values[field]) > max_length:
                raise ProductImportError(
                    f"CSV row {row_number}: {field} must be {max_length} characters or fewer."
                )
        _validate_image(image_file, row_number)
        prepared.append((row_number, values, image_file))

    if category_issues:
        raise CategoryResolutionRequired(category_issues)

    for row_number, values, _image_file in prepared:
        if values["sku"]:
            continue
        product = Product(vendor=vendor, **values)
        try:
            values["sku"] = generate_product_sku(product, reserved_skus=seen_skus)
        except ValidationError as exc:
            raise ProductImportError(
                f"CSV row {row_number}: {'; '.join(exc.messages)}"
            ) from exc
        seen_skus.add(values["sku"])

    saved_images = []
    try:
        with transaction.atomic():
            for _row_number, values, image_file in prepared:
                product = Product(vendor=vendor, **values)
                product.image.save(PurePath(image_file.name).name, image_file, save=False)
                saved_images.append(product.image.name)
                product.save()
    except (DatabaseError, OSError, ValueError):
        storage = Product._meta.get_field("image").storage
        for image_name in saved_images:
            storage.delete(image_name)
        raise

    invalidate_catalog_cache()
    return len(prepared)
