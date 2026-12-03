from django.contrib import admin
from django.contrib import messages
from django import forms
from django.db.models import Q
from django.utils.text import slugify
from .models import *
from .shippo import ShippoClient, ShippoError, transaction_fields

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


class ProductAdmin(admin.ModelAdmin):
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
        js = ("js/product_image_draft.js",)

    def get_exclude(self, request, obj=None):
        exclude = super().get_exclude(request, obj) or ()
        if obj is None:
            return (*exclude, "source_id", "is_synthetic")
        return exclude

    def get_readonly_fields(self, request, obj=None):
        readonly_fields = (*super().get_readonly_fields(request, obj), "image_preview")
        if obj is not None:
            return (*readonly_fields, "source_id", "is_synthetic")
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

    def image_preview(self, obj):
        if obj.image and obj.image.storage.exists(obj.image.name):
            return format_html(
                '<img src="{}" style="width: 100px;" alt="Product image preview"/>',
                obj.image.url,
            )
        return ""
    image_preview.short_description = 'Image Preview'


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
