# forms.py
from django import forms
from django.db.models import Q

from inventory.models import Vendor


class SearchForm(forms.Form):
    query = forms.CharField(label='Search', max_length=100)


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    widget = MultipleFileInput

    def clean(self, data, initial=None):
        if not isinstance(data, (list, tuple)):
            data = [data] if data else []
        if self.required and not data:
            raise forms.ValidationError(self.error_messages["required"], code="required")
        return [forms.FileField.clean(self, upload, initial) for upload in data]


class ProductImportForm(forms.Form):
    vendor = forms.ModelChoiceField(
        queryset=Vendor.objects.none(),
        help_text="All imported products will be assigned to this vendor.",
    )
    product_files = MultipleFileField(
        label="Product folder",
        help_text=(
            "Select the folder containing one CSV and all product images. "
        ),
        widget=MultipleFileInput(attrs={
            "webkitdirectory": True,
            "directory": True,
            "accept": ".csv,image/*",
        }),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["vendor"].queryset = Vendor.objects.filter(
            Q(user__isnull=True) | Q(user__is_staff=False)
        )
