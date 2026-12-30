from urllib.parse import urlencode

from django.contrib import admin
from django.contrib import messages
from django import forms
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.text import slugify
from .models import *
from .shippo import ShippoClient, ShippoError, transaction_fields
from .forms import ProductImportForm
from .product_import import (
    CategoryResolutionRequired,
    ProductImportError,
    import_products_from_uploads,
)
from .product_sku import generate_product_sku, validate_product_sku_components

from django.utils.html import format_html

admin.site.site_header = 'E-commerce'
admin.site.site_title = 'E-commerce'
admin.site.index_title = 'Admin'


class CategoryAdminForm(forms.ModelForm):
    slug = forms.SlugField(
        required=False,
        max_length=160,
        help_text="Leave blank to generate a slug from the parent category and name.",
    )

    class Meta:
        model = Category
        fields = "__all__"

    def clean(self):
        cleaned_data = super().clean()
        name = cleaned_data.get("name")
        parent = cleaned_data.get("parent")

        if parent and self.instance.pk:
            ancestor = parent
            while ancestor:
                if ancestor.pk == self.instance.pk:
                    self.add_error("parent", "A category cannot be its own ancestor.")
                    break
                ancestor = ancestor.parent

        if name and not cleaned_data.get("slug"):
            parent_slug = parent.slug if parent else ""
            cleaned_data["slug"] = slugify("-".join(filter(None, (parent_slug, name))))
        return cleaned_data


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    form = CategoryAdminForm
    list_display = ("name", "parent", "slug")
    list_filter = ("parent",)
    search_fields = ("name", "slug")


class ProductAdminForm(forms.ModelForm):
    SHIPPING_FIELDS = (
        "shipping_weight",
        "shipping_length",
        "shipping_width",
        "shipping_height",
    )

    class Meta:
        model = Product
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.is_bound:
            field_name = self.add_prefix("digital")
            digital_value = self.fields["digital"].widget.value_from_datadict(
                self.data,
                self.files,
                field_name,
            )
            is_digital = digital_value is True
        else:
            is_digital = bool(
                self.initial.get("digital", getattr(self.instance, "digital", False))
            )
        for field_name in self.SHIPPING_FIELDS:
            self.fields[field_name].required = not is_digital

    def clean(self):
        cleaned_data = super().clean()
        is_digital = cleaned_data.get("digital")
        if not is_digital:
            for field_name in self.SHIPPING_FIELDS:
                value = cleaned_data.get(field_name)
                if value is not None and value <= 0:
                    self.add_error(
                        field_name,
                        "Enter a value greater than zero to support shipping labels.",
                    )

        shipping_values_valid = is_digital or all(
            cleaned_data.get(field_name) is not None
            and cleaned_data[field_name] > 0
            for field_name in self.SHIPPING_FIELDS
        )
        if self.instance._state.adding and shipping_values_valid:
            product = Product(
                name=cleaned_data.get("name"),
                category=cleaned_data.get("category"),
                digital=is_digital,
                base_colour=cleaned_data.get("base_colour"),
                shipping_width=cleaned_data.get("shipping_width"),
                shipping_height=cleaned_data.get("shipping_height"),
                shipping_length=cleaned_data.get("shipping_length"),
            )
            try:
                validate_product_sku_components(product)
            except ValidationError as exc:
                self.add_error(None, exc)
        return cleaned_data


class ProductAdmin(admin.ModelAdmin):
    form = ProductAdminForm
    change_list_template = "admin/store/product/change_list.html"
    list_display = (
        'name',
        'sku',
        'vendor',
        'price',
        'stock_quantity',
        'digital',
        'shipping_weight',
        'shipping_length',
        'shipping_width',
        'shipping_height',
        'image_preview',
    )
    search_fields = ('name', 'sku', 'vendor__shop_name')
    list_filter = ('vendor', 'price', 'digital')

    class Media:
        js = (
            "js/product_image_draft.js",
            "js/product_import_draft.js",
            "js/product_shipping_requirements.js",
        )

    def get_urls(self):
        custom_urls = [
            path(
                "import/",
                self.admin_site.admin_view(self.import_products_view),
                name="store_product_import",
            ),
        ]
        return custom_urls + super().get_urls()

    def import_products_view(self, request):
        if not self.has_add_permission(request):
            raise PermissionDenied

        form = ProductImportForm(request.POST or None, request.FILES or None)
        category_issues = []
        if request.method == "POST" and form.is_valid():
            try:
                imported_count = import_products_from_uploads(
                    form.cleaned_data["product_files"],
                    form.cleaned_data["vendor"],
                    category_overrides={
                        key.removeprefix("category_override_"): value
                        for key, value in request.POST.items()
                        if key.startswith("category_override_")
                    },
                )
            except CategoryResolutionRequired as exc:
                category_issues = exc.issues
                category_add_url = reverse("admin:store_category_add")
                for issue in category_issues:
                    initial = {}
                    if issue["parent_id"]:
                        initial["parent"] = issue["parent_id"]
                    elif issue["value"]:
                        initial["name"] = issue["value"]
                    issue["create_category_url"] = (
                        f"{category_add_url}?{urlencode(initial)}" if initial else category_add_url
                    )
            except ProductImportError as exc:
                form.add_error(None, str(exc))
            else:
                self.message_user(
                    request,
                    f"Successfully imported {imported_count} product(s).",
                    level=messages.SUCCESS,
                )
                return HttpResponseRedirect(reverse("admin:store_product_changelist"))

        request.current_app = self.admin_site.name
        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": "Import products",
            "form": form,
            "category_issues": category_issues,
            "category_options": Category.objects.filter(
                children__isnull=True
            ).order_by("slug"),
            "can_add_category": self.admin_site._registry[Category].has_add_permission(
                request
            ),
        }
        return TemplateResponse(request, "admin/store/product/import.html", context)

    def get_exclude(self, request, obj=None):
        exclude = super().get_exclude(request, obj) or ()
        if obj is None:
            return (*exclude, "source_id", "is_synthetic", "sku")
        return exclude

    def get_readonly_fields(self, request, obj=None):
        readonly_fields = (*super().get_readonly_fields(request, obj), "image_preview")
        if obj is not None:
            return (*readonly_fields, "source_id", "is_synthetic", "sku")
        return readonly_fields

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == 'vendor':
            kwargs['queryset'] = db_field.remote_field.model.objects.filter(
                Q(user__isnull=True) | Q(user__is_staff=False)
            )
        elif db_field.name == "category":
            kwargs["queryset"] = Category.objects.filter(children__isnull=True)
        formfield = super().formfield_for_foreignkey(db_field, request, **kwargs)
        return formfield

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        if obj and obj.category_id:
            form.base_fields["category"].queryset = Category.objects.filter(
                Q(children__isnull=True) | Q(pk=obj.category_id)
            )
        return form

    def save_model(self, request, obj, form, change):
        if not change:
            obj.sku = generate_product_sku(obj)
        super().save_model(request, obj, form, change)

    def image_preview(self, obj):
        if obj.image and obj.image.storage.exists(obj.image.name):
            return format_html(
                '<img src="{}" style="width: 100px;" alt="Product image preview"/>',
                obj.image.url,
            )
        return ""
    image_preview.short_description = 'Image Preview'


@admin.register(ShippingBox)
class ShippingBoxAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "distance_unit",
        "volume",
        "max_weight",
        "tare_weight",
        "is_active",
    )
    list_filter = ("distance_unit", "is_active")
    search_fields = ("name",)
    readonly_fields = ("volume",)

    @admin.display(description="Inside volume")
    def volume(self, obj):
        if obj is None or obj.max_volume is None:
            return "Save dimensions to calculate"
        return f"{obj.max_volume} {obj.distance_unit}^3"


admin.site.register(Customer)
admin.site.register(Product,ProductAdmin)
@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ("id", "customer", "date_ordered", "complete", "status")
    list_filter = ("complete", "status")
    actions = ("create_shippo_labels",)

    @admin.action(description="Create Shippo labels for selected orders")
    def create_shippo_labels(self, request, queryset):
        created = 0
        for order in queryset.filter(complete=True):
            shipping = order.shippingmodel_set.order_by("-date_added").first()
            if shipping is None or not shipping.selected_rate_id or shipping.label_url:
                continue
            try:
                transaction = ShippoClient().create_transaction(shipping.selected_rate_id)
            except ShippoError as exc:
                self.message_user(
                    request,
                    f"Order #{order.pk}: {exc}",
                    level=messages.ERROR,
                )
                continue
            for field, value in transaction_fields(transaction).items():
                setattr(shipping, field, value)
            shipping.save()
            created += 1
        if created:
            self.message_user(
                request,
                f"Created {created} Shippo label(s).",
                level=messages.SUCCESS,
            )
admin.site.register(OrderItem)
admin.site.register(ShippingModel)
admin.site.register(ReturnShipment)
