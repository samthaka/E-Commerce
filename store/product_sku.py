from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.utils.text import slugify


SKU_MAX_LENGTH = 64


def _dimension_token(value, field_name):
    try:
        dimension = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError(f"{field_name} must be a valid positive dimension.") from exc
    if not dimension.is_finite() or dimension <= 0:
        raise ValidationError(f"{field_name} must be a valid positive dimension.")
    return format(dimension.normalize(), "f")


def _sku_parts(product):
    name = slugify(product.name or "", allow_unicode=True).upper() or "PRODUCT"
    category = getattr(product, "category", None)
    category_token = (
        slugify(category.slug, allow_unicode=True).upper()
        if category is not None
        else "UNCATEGORIZED"
    ) or "UNCATEGORIZED"

    if product.digital:
        size_token = "DIGITAL"
    else:
        width = _dimension_token(product.shipping_width, "shipping_width")
        height = _dimension_token(product.shipping_height, "shipping_height")
        length = _dimension_token(product.shipping_length, "shipping_length")
        size_token = f"W{width}H{height}L{length}"

    parts = [category_token, size_token]
    color_token = slugify(product.base_colour or "", allow_unicode=True).upper()
    if color_token:
        parts.append(color_token)
    return name, parts


def build_product_sku(product, sequence):
    name, other_parts = _sku_parts(product)
    parts = [name, *other_parts, f"{sequence:03d}"]
    name_length = SKU_MAX_LENGTH - sum(len(part) for part in parts[1:]) - len(parts[1:])
    if name_length < 1:
        raise ValidationError(
            "The category, size, and color values are too long to fit in a 64-character SKU."
        )
    parts[0] = parts[0][:name_length].rstrip("-")
    return "-".join(parts)


def validate_product_sku_components(product):
    build_product_sku(product, 1)


def generate_product_sku(product, reserved_skus=()):
    reserved_skus = set(reserved_skus)
    manager = product.__class__._default_manager
    sequence = 1
    while True:
        sku = build_product_sku(product, sequence)
        existing = manager.filter(sku=sku)
        if product.pk:
            existing = existing.exclude(pk=product.pk)
        if sku not in reserved_skus and not existing.exists():
            return sku
        sequence += 1
