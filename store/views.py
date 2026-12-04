from django.shortcuts import redirect, render
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required, user_passes_test
from django.db import transaction
from django.db.models import Q
from django.views.decorators.http import require_POST
from .models import *
import json
import logging
from decimal import Decimal
import re
import stripe
from stripe import StripeClient
from django.conf import settings
from .shippo import (
    ShippoClient,
    ShippoError,
    InvalidParcelError,
    find_rate,
    order_parcels,
    origin_address,
    recipient_address,
    serialize_rates,
    transaction_fields,
)
from .forms import SearchForm
from .cache import get_catalog_categories, get_catalog_products
from inventory.models import Vendor


logger = logging.getLogger(__name__)


US_STATES = (
    ("AL", "Alabama"), ("AK", "Alaska"), ("AZ", "Arizona"), ("AR", "Arkansas"),
    ("CA", "California"), ("CO", "Colorado"), ("CT", "Connecticut"), ("DE", "Delaware"),
    ("FL", "Florida"), ("GA", "Georgia"), ("HI", "Hawaii"), ("ID", "Idaho"),
    ("IL", "Illinois"), ("IN", "Indiana"), ("IA", "Iowa"), ("KS", "Kansas"),
    ("KY", "Kentucky"), ("LA", "Louisiana"), ("ME", "Maine"), ("MD", "Maryland"),
    ("MA", "Massachusetts"), ("MI", "Michigan"), ("MN", "Minnesota"), ("MS", "Mississippi"),
    ("MO", "Missouri"), ("MT", "Montana"), ("NE", "Nebraska"), ("NV", "Nevada"),
    ("NH", "New Hampshire"), ("NJ", "New Jersey"), ("NM", "New Mexico"), ("NY", "New York"),
    ("NC", "North Carolina"), ("ND", "North Dakota"), ("OH", "Ohio"), ("OK", "Oklahoma"),
    ("OR", "Oregon"), ("PA", "Pennsylvania"), ("RI", "Rhode Island"), ("SC", "South Carolina"),
    ("SD", "South Dakota"), ("TN", "Tennessee"), ("TX", "Texas"), ("UT", "Utah"),
    ("VT", "Vermont"), ("VA", "Virginia"), ("WA", "Washington"), ("WV", "West Virginia"),
    ("WI", "Wisconsin"), ("WY", "Wyoming"), ("DC", "District of Columbia"),
)
US_STATE_CODES = {code for code, _ in US_STATES}


def _json_data(req):
    try:
        data = json.loads(req.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _json_error(message, status):
    return JsonResponse({"error": message}, status=status)


def _shipping_address_error(data):
    required_fields = ("name", "address", "city", "state", "zipcode")
    if any(not isinstance(data.get(field), str) or not data[field].strip() for field in required_fields):
        return "Enter a street address, city, state, and ZIP code."
    if data["state"].upper() not in US_STATE_CODES:
        return "Choose a valid US state."
    if not re.fullmatch(r"\d{5}(?:-\d{4})?", data["zipcode"].strip()):
        return "Enter a valid US ZIP code."
    return None


def _shipment_rates_error(shipment, fallback):
    messages = shipment.get("messages")
    if isinstance(messages, str):
        details = [messages]
    elif isinstance(messages, list):
        details = [
            message.get("text") or message.get("message") or str(message)
            if isinstance(message, dict)
            else str(message)
            for message in messages
        ]
    else:
        details = []
    details = [detail.strip() for detail in details if detail.strip()]
    return f"{fallback} {' '.join(details)}" if details else fallback


# Create your views here.


def get_vendor(user):
    return Vendor.objects.filter(user=user).first() if user.is_authenticated else None


def _vendor_checkout_error(req):
    if get_vendor(req.user):
        return _json_error("Vendor accounts cannot use customer cart or checkout.", 403)
    return None


GUEST_CUSTOMER_SESSION_KEY = "dhfvbjoeirufw0fi4urjfcrivhfibj"


def _session_guest_customer(req):
    customer_id = req.session.get(GUEST_CUSTOMER_SESSION_KEY)
    if customer_id is None:
        return None
    try:
        customer_id = int(customer_id)
    except (TypeError, ValueError):
        req.session.pop(GUEST_CUSTOMER_SESSION_KEY, None)
        return None
    customer = Customer.objects.filter(pk=customer_id, user__isnull=True).first()
    if customer is None:
        req.session.pop(GUEST_CUSTOMER_SESSION_KEY, None)
    return customer


def _merge_guest_order(guest_customer, customer):
    with transaction.atomic():
        guest_order = (
            Order.objects.select_for_update()
            .filter(customer=guest_customer, complete=False)
            .first()
        )
        if guest_order is None:
            return

        customer_order = (
            Order.objects.select_for_update()
            .filter(customer=customer, complete=False)
            .first()
        )
        if customer_order is None:
            guest_order.customer = customer
            guest_order.save(update_fields=["customer"])
            ShippingModel.objects.filter(order=guest_order).update(customer=customer)
            return

        guest_items = guest_order.orderitem_set.select_for_update().all()
        for guest_item in guest_items:
            if guest_item.product_id is None:
                guest_item.delete()
                continue
            customer_item, _ = OrderItem.objects.get_or_create(
                order=customer_order,
                product_id=guest_item.product_id,
                defaults={"quantity": 0},
            )
            customer_item.quantity = (customer_item.quantity or 0) + (
                guest_item.quantity or 0
            )
            customer_item.save(update_fields=["quantity"])

        ShippingModel.objects.filter(
            order_id__in=(guest_order.pk, customer_order.pk)
        ).delete()
        guest_order.orderitem_set.all().delete()
        guest_order.delete()


def _get_cart_customer(req, create=False):
    if req.user.is_authenticated:
        guest_customer = _session_guest_customer(req)
        customer = Customer.objects.filter(user=req.user).first()
        if customer is None and guest_customer is not None:
            customer = guest_customer
            customer.user = req.user
            update_fields = ["user"]
            if not customer.email and req.user.email:
                customer.email = req.user.email
                update_fields.append("email")
            customer.save(update_fields=update_fields)
        elif customer is None and create:
            customer = Customer.objects.create(user=req.user)
        elif customer is not None and guest_customer is not None:
            _merge_guest_order(guest_customer, customer)

        if guest_customer is not None:
            req.session.pop(GUEST_CUSTOMER_SESSION_KEY, None)
        return customer

    customer = _session_guest_customer(req)
    if customer is not None or not create:
        return customer

    customer = Customer.objects.create()
    req.session[GUEST_CUSTOMER_SESSION_KEY] = customer.pk
    return customer


def get_product_categories(vendor=None):
    return get_catalog_categories(vendor.pk if vendor else None)


# Store function for rendering store view with category filtering
def store(req):
    vendor = get_vendor(req.user)
    cartItems = 0
    if not vendor:
        customer = _get_cart_customer(req, create=req.user.is_authenticated)
        if customer:
            if req.user.is_authenticated:
                order, _ = Order.objects.get_or_create(customer=customer, complete=False)
            else:
                order = Order.objects.filter(customer=customer, complete=False).first()
            cartItems = order.get_cart_items if order else 0

    # Get selected category from the query parameters (if any)
    selected_category = req.GET.get('category', None)

    products = get_catalog_products(
        vendor_id=vendor.pk if vendor else None,
        category_slug=selected_category,
    )

    context = {
        'products': products, 
        'cartItems': cartItems,
        'categories': get_product_categories(vendor),
        'selected_category': selected_category,
        'is_vendor': bool(vendor),
    }
    
    return render(req, 'store/store.html', context)


def categories(req):
    vendor = get_vendor(req.user)
    customer = _get_cart_customer(req)
    order = (
        Order.objects.filter(customer=customer, complete=False).first()
        if customer
        else None
    )
    context = {
        'categories': get_product_categories(vendor),
        'cartItems': order.get_cart_items if order and not vendor else 0,
        'is_vendor': bool(vendor),
    }
    return render(req, 'store/categories.html', context)


# Cart function for rendering cart view
def cart(req):
    if get_vendor(req.user):
        return redirect("inventory:dashboard")
    customer = _get_cart_customer(req, create=req.user.is_authenticated)
    if customer and req.user.is_authenticated:
        order, _ = Order.objects.get_or_create(customer=customer, complete=False)
        items = order.orderitem_set.all()
        cartItems = order.get_cart_items
    elif customer:
        order = Order.objects.filter(customer=customer, complete=False).first()
        items = order.orderitem_set.all() if order else []
        cartItems = order.get_cart_items if order else 0
    else:
        order = None

    if order is None:
        items = []
        order = {'get_cart_total': 0, 'get_cart_items': 0}
        cartItems = 0

    context = {'items': items, 'order': order, 'cartItems': cartItems}
    return render(req, 'store/cart.html', context)


# Checkout function for rendering checkout view
def checkout(req):
    if get_vendor(req.user):
        return redirect("inventory:dashboard")
    saved_addresses = []
    customer = _get_cart_customer(req, create=req.user.is_authenticated)
    if customer and req.user.is_authenticated:
        email = req.user.email
        order, _ = Order.objects.get_or_create(customer=customer, complete=False)
        items = order.orderitem_set.all()
        cartItems = order.get_cart_items
        latest_shipping = (
            ShippingModel.objects.filter(order=order)
            .order_by("-date_added")
            .first()
        )
        previous_shipping = (
            ShippingModel.objects.filter(customer=customer, order__complete=True)
            .exclude(address="")
            .select_related("order")
            .order_by("-order__date_ordered", "-date_added")
        )
        seen_addresses = set()
        for shipping in previous_shipping:
            address_key = tuple(
                (value or "").strip().casefold()
                for value in (
                    shipping.address,
                    shipping.city,
                    shipping.state,
                    shipping.zipcode,
                    shipping.country,
                )
            )
            if address_key not in seen_addresses:
                saved_addresses.append(shipping)
                seen_addresses.add(address_key)
        if latest_shipping is None:
            latest_shipping = saved_addresses.pop(0) if saved_addresses else None
    elif customer:
        order = Order.objects.filter(customer=customer, complete=False).first()
        items = order.orderitem_set.all() if order else []
        cartItems = order.get_cart_items if order else 0
        latest_shipping = (
            ShippingModel.objects.filter(order=order)
            .order_by("-date_added")
            .first()
            if order
            else None
        )
        email = latest_shipping.recipient_email if latest_shipping else None
    else:
        email = None
        items = []
        order = None
        cartItems = 0
        latest_shipping = None

    if order is None:
        order = {'get_cart_total': 0, 'get_cart_items': 0}

    if cartItems < 1:
        return redirect('cart')

    physical_items = [item for item in items if item.product and not item.product.digital]
    context = {
        'items': items,
        'order': order,
        'cartItems': cartItems,
        'email': email,
        'states': US_STATES,
        'requires_shipping': bool(physical_items),
        'latest_shipping': latest_shipping,
        'saved_addresses': saved_addresses,
    }
    return render(req, 'store/checkout.html', context)


# Update cart items
@require_POST
def updateItem(req):
    if get_vendor(req.user):
        return _json_error("Vendor accounts cannot use customer cart or checkout.", 403)
    data = _json_data(req)
    if data is None:
        return _json_error("Invalid cart update.", 400)
    product_id = data.get("productId")
    action = data.get("action")
    if action not in ("add", "remove"):
        return JsonResponse("Invalid action.", status=400, safe=False)
    try:
        product = Product.objects.get(pk=product_id)
    except (Product.DoesNotExist, TypeError, ValueError):
        return _json_error("Product not found.", 404)

    customer = _get_cart_customer(req, create=True)
    order, _ = Order.objects.get_or_create(customer=customer, complete=False)
    order_item, _ = OrderItem.objects.get_or_create(order=order, product=product)
    order_item.quantity = (order_item.quantity or 0) + (1 if action == "add" else -1)
    if order_item.quantity <= 0:
        order_item.delete()
    else:
        order_item.save(update_fields=["quantity"])
    return JsonResponse("Item was added.", safe=False)


def _checkout_details(req, data):
    customer = _get_cart_customer(req, create=True)
    order = Order.objects.filter(customer=customer, complete=False).first()
    if order is None or order.get_cart_items < 1:
        return None, _json_error("Cannot checkout with an empty cart.", 400)

    shipping = ShippingModel.objects.filter(order=order).order_by("-date_added").first()
    if shipping is None:
        return None, _json_error("Get a shipping quote before placing this order.", 400)
    try:
        parcels = order_parcels(order)
        submitted_shipping = data["shipping"]
        if not isinstance(submitted_shipping, dict):
            raise TypeError
        selected_rate_id = submitted_shipping["rate_id"]
    except (KeyError, TypeError, ShippoError):
        return None, _json_error("Order details are incomplete or the cart has changed.", 400)
    if parcels != shipping.parcel_manifest:
        return None, _json_error("Your cart changed. Please request a new shipping quote.", 400)
    if parcels:
        address_error = _shipping_address_error(submitted_shipping)
        if address_error:
            return None, _json_error(address_error, 400)
        try:
            quoted_address = (
                shipping.recipient_name,
                shipping.address,
                shipping.city,
                shipping.state,
                shipping.zipcode,
                shipping.recipient_email,
            )
            requested_address = (
                submitted_shipping["name"].strip(),
                submitted_shipping["address"].strip(),
                submitted_shipping["city"].strip(),
                submitted_shipping["state"].upper(),
                submitted_shipping["zipcode"].strip(),
                req.user.email or submitted_shipping.get("email", ""),
            )
        except (AttributeError, KeyError, TypeError):
            return None, _json_error("Order details are incomplete or the cart has changed.", 400)
        if requested_address != quoted_address:
            return None, _json_error("Your shipping address changed. Please request new rates.", 400)

    selected_rate = find_rate(shipping.rates, selected_rate_id)
    if not parcels:
        selected_rate = selected_rate or (
            {"object_id": "no_shipping_required", "amount": "0.00", "provider": "", "servicelevel": ""}
            if selected_rate_id == "no_shipping_required"
            else None
        )
    if selected_rate is None:
        return None, _json_error("Choose a valid shipping rate.", 400)
    shipping_cost = Decimal(str(selected_rate["amount"]))
    return {
        "order": order,
        "shipping": shipping,
        "selected_rate": selected_rate,
        "selected_rate_id": selected_rate_id,
        "shipping_cost": shipping_cost,
        "total": order.get_cart_total + shipping_cost,
    }, None


def _stripe_client():
    if not settings.STRIPE_SECRET_KEY:
        raise ValueError("Stripe is not configured.")
    return StripeClient(settings.STRIPE_SECRET_KEY)


@login_required
@require_POST
def create_payment_intent(req):
    vendor_error = _vendor_checkout_error(req)
    if vendor_error:
        return vendor_error
    data = _json_data(req)
    if data is None:
        return _json_error("Invalid order data.", 400)
    if not settings.STRIPE_PUBLISHABLE_KEY:
        return _json_error("Stripe is not configured.", 503)
    details, error = _checkout_details(req, data)
    if error:
        return error

    amount = int(details["total"] * 100)
    rate_key = re.sub(r"[^a-zA-Z0-9_-]", "", details["selected_rate_id"])[:80]
    try:
        payment_intent = _stripe_client().v1.payment_intents.create(
            params={
                "amount": amount,
                "currency": "usd",
                "automatic_payment_methods": {"enabled": True},
                "receipt_email": req.user.email or None,
                "metadata": {
                    "order_id": str(details["order"].pk),
                    "user_id": str(req.user.pk),
                    "rate_id": details["selected_rate_id"],
                },
            },
            options={
                "idempotency_key": (
                    f"order-{details['order'].pk}-{amount}-{rate_key}"
                ),
            },
        )
    except ValueError as exc:
        logger.error("%s", exc)
        return _json_error(str(exc), 503)
    except stripe.StripeError:
        logger.exception("Stripe could not create a payment intent.")
        return _json_error("Payment service is unavailable. Please try again.", 502)

    return JsonResponse({
        "client_secret": payment_intent.client_secret,
        "payment_intent_id": payment_intent.id,
        "amount": amount,
        "publishable_key": settings.STRIPE_PUBLISHABLE_KEY,
    })


@require_POST
def processOrder(req):
    if not req.user.is_authenticated:
        return JsonResponse('User is not logged in.', status=401, safe=False)
    vendor_error = _vendor_checkout_error(req)
    if vendor_error:
        return vendor_error

    data = _json_data(req)
    if data is None:
        return _json_error("Invalid order data.", 400)
    payment_intent_id = data.get("payment_intent_id")
    if not isinstance(payment_intent_id, str) or not payment_intent_id.startswith("pi_"):
        return _json_error("A valid payment is required to place this order.", 400)

    try:
        payment_intent = _stripe_client().v1.payment_intents.retrieve(payment_intent_id)
    except ValueError as exc:
        logger.error("%s", exc)
        return _json_error(str(exc), 503)
    except stripe.StripeError:
        logger.exception("Stripe could not verify the payment.")
        return _json_error("Payment could not be verified. Please try again.", 502)

    payment_metadata = payment_intent.metadata.to_dict()
    if payment_metadata.get("user_id") != str(req.user.pk):
        return _json_error("Payment does not match this order.", 400)
    customer = _get_cart_customer(req, create=True)
    if "shipping" not in data:
        order = Order.objects.filter(customer=customer, complete=False).first()
        shipping = (
            ShippingModel.objects.filter(order=order).order_by("-date_added").first()
            if order else None
        )
        if shipping is None:
            return _json_error("Get a shipping quote before placing this order.", 400)
        data["shipping"] = {
                "rate_id": payment_metadata.get("rate_id", ""),
            "name": shipping.recipient_name,
            "email": shipping.recipient_email,
            "address": shipping.address,
            "city": shipping.city,
            "state": shipping.state,
            "zipcode": shipping.zipcode,
        }
    details, error = _checkout_details(req, data)
    if error:
        return error
    order = details["order"]
    expected_amount = int(details["total"] * 100)
    if (
        payment_intent.status != "succeeded"
        or payment_intent.amount != expected_amount
        or payment_intent.amount_received != expected_amount
        or payment_intent.currency != "usd"
        or payment_metadata.get("order_id") != str(order.pk)
    ):
        return _json_error("Payment is incomplete or does not match this order.", 400)

    with transaction.atomic():
        order.transaction_id = payment_intent.id
        order.complete = True
        order.status = Order.STATUS_PENDING
        order.save()
        details["shipping"].selected_rate_id = details["selected_rate_id"]
        details["shipping"].shipping_cost = details["shipping_cost"]
        details["shipping"].carrier = details["selected_rate"].get("provider", "")
        details["shipping"].service_level = details["selected_rate"].get("servicelevel", "")
        details["shipping"].save()

    return JsonResponse({"message": "Order placed.", "order_id": order.pk})


@login_required
@require_POST
def mark_order_delivered(req):
    vendor_error = _vendor_checkout_error(req)
    if vendor_error:
        return vendor_error
    data = _json_data(req) or {}
    order_id = data.get("order_id")
    if not isinstance(order_id, int):
        try:
            order_id = int(order_id)
        except (TypeError, ValueError):
            return _json_error("Order not found.", 404)

    customer = Customer.objects.filter(user=req.user).first()
    order = Order.objects.filter(pk=order_id, customer=customer, complete=True, status=Order.STATUS_PENDING).first()
    if order is None:
        return _json_error("Order not found.", 404)

    order.status = Order.STATUS_DELIVERED
    order.save(update_fields=["status"])
    return JsonResponse({"status": order.status, "order_id": order.pk})


@require_POST
def shipping_rates(req):
    vendor_error = _vendor_checkout_error(req)
    if vendor_error:
        return vendor_error
    data = _json_data(req)
    if data is None:
        return _json_error("Invalid shipping address.", 400)

    customer = _get_cart_customer(req, create=req.user.is_authenticated)
    if customer is None:
        return _json_error("Your cart is empty.", 400)
    order = Order.objects.filter(customer=customer, complete=False).first()
    if order is None or order.get_cart_items < 1:
        return _json_error("Your cart is empty.", 400)
    try:
        parcels = order_parcels(order)
        if parcels:
            address_error = _shipping_address_error(data)
            if address_error:
                return _json_error(address_error, 400)
            sender = origin_address()
            recipient = recipient_address(
                data,
                (
                    req.user.email
                    if req.user.is_authenticated
                    else data.get("email", "")
                ),
            )
            shipment = ShippoClient().create_shipment(sender, recipient, parcels)
            rates = serialize_rates(shipment.get("rates", []))
            if not rates:
                logger.warning(
                    "Shippo returned no checkout rates: %s",
                    _shipment_rates_error(
                        shipment,
                        "Shippo did not return any available shipping rates.",
                    ),
                )
                return _json_error(
                    "No shipping rates are available right now. Please try again later.",
                    422,
                )
            shipment_id = shipment.get("object_id", "")
        else:
            rates = [{
                "object_id": "no_shipping_required",
                "amount": "0.00",
                "currency": "USD",
                "provider": "",
                "servicelevel": "No shipping required",
                "estimated_days": None,
                "duration_terms": "",
            }]
            shipment_id = ""
    except InvalidParcelError as exc:
        return _json_error(str(exc), 400)
    except ShippoError as exc:
        return _json_error(str(exc), 502)

    shipping, _ = ShippingModel.objects.update_or_create(
        order=order,
        defaults={
            "customer": customer,
            "address": data.get("address", "").strip(),
            "recipient_name": data.get("name", "").strip(),
            "recipient_email": (req.user.email if req.user.is_authenticated else "")
            or data.get("email", ""),
            "city": data.get("city", "").strip(),
            "state": data.get("state", "").upper(),
            "zipcode": data.get("zipcode", "").strip(),
            "country": "US",
            "shippo_shipment_id": shipment_id,
            "rates": rates,
            "parcel_manifest": parcels,
            "selected_rate_id": "",
            "shipping_cost": Decimal("0.00"),
            "carrier": "",
            "service_level": "",
        },
    )
    return JsonResponse({"rates": rates, "shipment_id": shipping.shippo_shipment_id})

# search view for products and categories

def search(request):
    query = request.GET.get('query', '')
    vendor = get_vendor(request.user)
    customer = _get_cart_customer(request)
    order = (
        Order.objects.filter(customer=customer, complete=False).first()
        if customer
        else None
    )
    products = get_catalog_products(
        vendor_id=vendor.pk if vendor else None,
        query=query,
    )
    
    context = {
        'products': products,
        'query': query,
        'cartItems': order.get_cart_items if order and not vendor else 0,
        'categories': get_product_categories(vendor),
        'is_vendor': bool(vendor),
    }
    return render(request, 'store/store.html', context)


@login_required
def account_profile(req):
    customer = _get_cart_customer(req)
    vendor = Vendor.objects.filter(user=req.user).first()
    order = Order.objects.filter(customer=customer, complete=False).first() if customer else None
    context = {
        'cartItems': order.get_cart_items if order and not vendor else 0,
        'categories': get_product_categories(vendor),
        'vendor': vendor,
        'is_vendor': bool(vendor),
    }
    return render(req, 'account/profile.html', context)


@login_required
def order_history(req):
    if get_vendor(req.user):
        return redirect("inventory:dashboard")
    customer = _get_cart_customer(req, create=True)
    orders = Order.objects.filter(
        customer=customer,
        complete=True,
    ).prefetch_related('orderitem_set__product', 'shippingmodel_set__returns').order_by('-date_ordered')
    sections = [
        {
            'label': label,
            'orders': orders.filter(status=status),
        }
        for status, label in Order.STATUS_CHOICES
    ]
    open_order = Order.objects.filter(customer=customer, complete=False).first()
    context = {
        'sections': sections,
        'cartItems': open_order.get_cart_items if open_order and not get_vendor(req.user) else 0,
        'categories': get_product_categories(),
        'is_vendor': False,
    }
    return render(req, 'store/order_history.html', context)


@login_required
@require_POST
def submit_review(req):
    if get_vendor(req.user):
        return redirect("inventory:dashboard")
    product_id = req.POST.get('product_id')
    order_id = req.POST.get('order_id')
    rating = req.POST.get('rating')
    message = (req.POST.get('message') or '').strip()
    customer = Customer.objects.filter(user=req.user).first()
    if not customer or not product_id or not order_id or not rating:
        return redirect('order_history')

    try:
        rating_value = int(rating)
    except (TypeError, ValueError):
        return redirect('order_history')
    if not 1 <= rating_value <= 5:
        return redirect('order_history')

    order = Order.objects.filter(
        pk=order_id,
        customer=customer,
        complete=True,
        status=Order.STATUS_DELIVERED,
    ).first()
    product = Product.objects.filter(pk=product_id).first()
    if order is None or product is None:
        return redirect('order_history')

    ProductReview.objects.update_or_create(
        product=product,
        customer=customer,
        order=order,
        defaults={
            'rating': rating_value,
            'message': message[:1000],
        },
    )
    return redirect('order_history')


@login_required
@require_POST
def create_return_rates(req, order_id):
    vendor_error = _vendor_checkout_error(req)
    if vendor_error:
        return vendor_error
    customer, _ = Customer.objects.get_or_create(user=req.user)
    order = Order.objects.filter(
        pk=order_id,
        customer=customer,
        complete=True,
    ).first()
    if order is None:
        return _json_error("Order not found.", 404)
    shipping = ShippingModel.objects.filter(order=order).order_by("-date_added").first()
    if shipping is None:
        return _json_error("This order has no shipping address.", 400)
    try:
        parcels = order_parcels(order)
        if not parcels:
            return _json_error("Digital orders do not need a return shipment.", 400)
        recipient = {
            "name": shipping.recipient_name or req.user.get_username(),
            "street1": shipping.address,
            "city": shipping.city,
            "state": shipping.state,
            "zip": shipping.zipcode,
            "country": "US",
            "email": shipping.recipient_email or req.user.email,
        }
        shipment = ShippoClient().create_shipment(recipient, origin_address(), parcels)
        rates = serialize_rates(shipment.get("rates", []))
        if not rates:
            logger.warning(
                "Shippo returned no return-shipping rates: %s",
                _shipment_rates_error(
                    shipment,
                    "Shippo did not return any return-shipping rates.",
                ),
            )
            return _json_error(
                "No return-shipping rates are available right now. Please try again later.",
                422,
            )
    except InvalidParcelError as exc:
        return _json_error(str(exc), 400)
    except ShippoError as exc:
        return _json_error(str(exc), 502)

    return_shipment = ReturnShipment.objects.create(
        shipping=shipping,
        shippo_shipment_id=shipment.get("object_id", ""),
        rates=rates,
    )
    return JsonResponse({
        "return_id": return_shipment.pk,
        "rates": rates,
    })


@login_required
@require_POST
def purchase_return_label(req, order_id, return_id):
    vendor_error = _vendor_checkout_error(req)
    if vendor_error:
        return vendor_error
    customer, _ = Customer.objects.get_or_create(user=req.user)
    return_shipment = ReturnShipment.objects.filter(
        pk=return_id,
        shipping__order__pk=order_id,
        shipping__order__customer=customer,
        shipping__order__complete=True,
    ).first()
    if return_shipment is None:
        return _json_error("Return shipment not found.", 404)
    data = _json_data(req)
    rate_id = data.get("rate_id") if data else None
    rate = find_rate(return_shipment.rates, rate_id)
    if rate is None:
        return _json_error("Choose a valid return-shipping rate.", 400)
    if return_shipment.selected_rate_id:
        return JsonResponse({
            "tracking_number": return_shipment.tracking_number,
            "label_url": return_shipment.label_url,
            "tracking_url": return_shipment.tracking_url,
        })
    try:
        transaction = ShippoClient().create_transaction(rate_id)
    except ShippoError as exc:
        return _json_error(str(exc), 502)
    for field, value in transaction_fields(transaction).items():
        setattr(return_shipment, field, value)
    return_shipment.selected_rate_id = rate_id
    return_shipment.shipping_cost = Decimal(str(rate["amount"]))
    return_shipment.carrier = return_shipment.carrier or rate.get("provider", "")
    return_shipment.service_level = rate.get("servicelevel", "")
    return_shipment.save()
    return JsonResponse({
        "tracking_number": return_shipment.tracking_number,
        "label_url": return_shipment.label_url,
        "tracking_url": return_shipment.tracking_url,
    })


@login_required
@user_passes_test(lambda user: user.is_staff)
@require_POST
def purchase_shipping_label(req, order_id):
    vendor_error = _vendor_checkout_error(req)
    if vendor_error:
        return vendor_error
    shipping = ShippingModel.objects.filter(
        order__pk=order_id,
        order__complete=True,
    ).order_by("-date_added").first()
    if shipping is None or not shipping.selected_rate_id:
        return _json_error("No purchased shipping rate is available for this order.", 400)
    if shipping.label_url:
        return JsonResponse({"label_url": shipping.label_url, "tracking_number": shipping.tracking_number})
    try:
        transaction = ShippoClient().create_transaction(shipping.selected_rate_id)
    except ShippoError as exc:
        return _json_error(str(exc), 502)
    for field, value in transaction_fields(transaction).items():
        setattr(shipping, field, value)
    shipping.save()
    return JsonResponse({
        "label_url": shipping.label_url,
        "tracking_number": shipping.tracking_number,
    })


@login_required
@require_POST
def refresh_tracking(req, order_id):
    vendor_error = _vendor_checkout_error(req)
    if vendor_error:
        return vendor_error
    customer, _ = Customer.objects.get_or_create(user=req.user)
    shipping = ShippingModel.objects.filter(
        order__pk=order_id,
        order__customer=customer,
        order__complete=True,
    ).order_by("-date_added").first()
    if shipping is None:
        return _json_error("Order shipment not found.", 404)
    data = _json_data(req) or {}
    return_id = data.get("return_id")
    if return_id:
        shipment = shipping.returns.filter(pk=return_id).first()
        if shipment is None:
            return _json_error("Return shipment not found.", 404)
    else:
        shipment = shipping
    if not shipment.tracking_number or not shipment.carrier:
        return _json_error("Tracking is not available until a shipping label is created.", 400)
    try:
        tracker = ShippoClient().track(shipment.carrier, shipment.tracking_number)
    except ShippoError as exc:
        return _json_error(str(exc), 502)
    tracking_status = tracker.get("tracking_status") or {}
    shipment.tracking_status = tracking_status.get("status") or shipment.tracking_status
    shipment.tracking_status_details = (
        tracking_status.get("status_details") or shipment.tracking_status_details
    )
    shipment.save()
    if shipment is shipping and shipment.tracking_status.lower() == "delivered":
        shipping.order.status = Order.STATUS_DELIVERED
        shipping.order.save(update_fields=["status"])
    return JsonResponse({
        "status": shipment.tracking_status,
        "details": shipment.tracking_status_details,
    })
