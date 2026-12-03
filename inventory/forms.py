from django import forms
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db.models import Q

from store.models import Category, Product


class VendorProductForm(forms.ModelForm):
    sku = forms.CharField(max_length=64)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        categories = Category.objects.filter(children__isnull=True)
        if self.instance.pk and self.instance.category_id:
            categories = Category.objects.filter(
                Q(children__isnull=True) | Q(pk=self.instance.category_id)
            )
        self.fields["category"].queryset = categories

    class Meta:
        model = Product
        fields = (
            "name",
            "sku",
            "description",
            "category",
            "price",
            "stock_quantity",
            "image",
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
        )
        widgets = {
            "description": forms.Textarea(attrs={"rows": 4}),
        }

    class Media:
        js = ("js/product_image_draft.js",)


class VendorPasswordSetupForm(forms.Form):
    password = forms.CharField(
        label="Create password",
        widget=forms.PasswordInput,
    )
    password_confirmation = forms.CharField(
        label="Confirm password",
        widget=forms.PasswordInput,
    )

    def clean(self):
        cleaned_data = super().clean()
        password = cleaned_data.get("password")
        confirmation = cleaned_data.get("password_confirmation")
        if password and confirmation and password != confirmation:
            self.add_error("password_confirmation", "The passwords do not match.")
        if password:
            try:
                validate_password(password)
            except ValidationError as error:
                self.add_error("password", error)
        return cleaned_data
