from django.db import migrations, models
import django.db.models.deletion


STARTER_CATEGORIES = {
    "Apparel": ("Tops", "Bottoms", "Dresses", "Outerwear"),
    "Accessories": ("Bags", "Watches", "Other accessories"),
}


def create_starter_categories(apps, schema_editor):
    Category = apps.get_model("store", "Category")
    database = schema_editor.connection.alias

    for parent_name, child_names in STARTER_CATEGORIES.items():
        parent_slug = parent_name.lower()
        parent, _ = Category.objects.using(database).get_or_create(
            slug=parent_slug,
            defaults={"name": parent_name, "parent_id": None},
        )
        for child_name in child_names:
            slug = f"{parent_slug}-{child_name.lower().replace(' ', '-')}"
            Category.objects.using(database).get_or_create(
                slug=slug,
                defaults={"name": child_name, "parent_id": parent.pk},
            )


class Migration(migrations.Migration):

    dependencies = [
        ("store", "0004_require_product_vendor"),
    ]

    operations = [
        migrations.AlterField(
            model_name="product",
            name="category",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="products",
                to="store.category",
            ),
        ),
        migrations.RunPython(
            create_starter_categories,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
