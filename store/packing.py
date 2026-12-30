from decimal import Decimal
from itertools import permutations


INCHES_PER_CENTIMETER = Decimal("2.54")


class PackingError(Exception):
    pass


def _volume(dimensions):
    return dimensions[0] * dimensions[1] * dimensions[2]


def _dimensions_in_inches(length, width, height, distance_unit):
    dimensions = (Decimal(length), Decimal(width), Decimal(height))
    if distance_unit == "cm":
        return tuple(value / INCHES_PER_CENTIMETER for value in dimensions)
    if distance_unit == "in":
        return dimensions
    raise PackingError("Shipping boxes must use inches or centimeters.")


def _box_inner_dimensions(box):
    return _dimensions_in_inches(
        box.inner_length,
        box.inner_width,
        box.inner_height,
        box.distance_unit,
    )


def _parcel_dimensions(parcel):
    return tuple(
        Decimal(parcel[field])
        for field in ("length", "width", "height")
    )


def _box_can_fit(box, parcels):
    gross_weight = box.tare_weight + sum(
        (Decimal(parcel["weight"]) for parcel in parcels),
        Decimal("0.00"),
    )
    if gross_weight > box.max_weight:
        return False

    free_spaces = [_box_inner_dimensions(box)]
    sorted_parcels = sorted(
        parcels,
        key=lambda parcel: (
            _volume(_parcel_dimensions(parcel)),
            Decimal(parcel["weight"]),
        ),
        reverse=True,
    )
    for parcel in sorted_parcels:
        dimensions = _parcel_dimensions(parcel)
        parcel_volume = _volume(dimensions)
        placement = None
        placement_score = None
        for space_index, space in enumerate(free_spaces):
            for orientation in sorted(set(permutations(dimensions))):
                if not all(
                    item_dimension <= space_dimension
                    for item_dimension, space_dimension in zip(orientation, space)
                ):
                    continue
                remaining = tuple(
                    space_dimension - item_dimension
                    for item_dimension, space_dimension in zip(orientation, space)
                )
                score = (
                    _volume(space) - parcel_volume,
                    orientation != dimensions,
                    max(remaining),
                    sum(remaining),
                    space_index,
                    orientation,
                )
                if placement_score is None or score < placement_score:
                    placement = (space_index, orientation)
                    placement_score = score

        if placement is None:
            return False

        space_index, orientation = placement
        space = free_spaces.pop(space_index)
        item_length, item_width, item_height = orientation
        split_spaces = (
            (space[0] - item_length, space[1], space[2]),
            (item_length, space[1] - item_width, space[2]),
            (item_length, item_width, space[2] - item_height),
        )
        free_spaces.extend(
            split_space
            for split_space in split_spaces
            if all(dimension > 0 for dimension in split_space)
        )
    return True


def _shipping_parcel(box, parcels):
    gross_weight = box.tare_weight + sum(
        (Decimal(parcel["weight"]) for parcel in parcels),
        Decimal("0.00"),
    )
    return {
        "length": str(box.outer_length),
        "width": str(box.outer_width),
        "height": str(box.outer_height),
        "distance_unit": box.distance_unit,
        "weight": f"{gross_weight:.2f}",
        "mass_unit": "lb",
    }


def pack_parcels(parcels, boxes):
    if not parcels:
        return []
    active_boxes = [box for box in boxes if box.is_active]
    if not active_boxes:
        return list(parcels)

    active_boxes.sort(
        key=lambda box: (_volume(_box_inner_dimensions(box)), box.name.lower())
    )
    single_box = next(
        (box for box in active_boxes if _box_can_fit(box, parcels)),
        None,
    )
    if single_box is not None:
        return [_shipping_parcel(single_box, parcels)]

    sorted_parcels = sorted(
        parcels,
        key=lambda parcel: (
            _volume(_parcel_dimensions(parcel)),
            Decimal(parcel["weight"]),
        ),
        reverse=True,
    )
    cartons = []

    for parcel in sorted_parcels:
        fitting_cartons = []
        for carton_index, carton in enumerate(cartons):
            candidate_parcels = carton["parcels"] + [parcel]
            if _box_can_fit(carton["box"], candidate_parcels):
                used_volume = sum(
                    (_volume(_parcel_dimensions(item)) for item in candidate_parcels),
                    Decimal("0"),
                )
                unused_volume = _volume(_box_inner_dimensions(carton["box"])) - used_volume
                fitting_cartons.append((unused_volume, carton_index))

        if fitting_cartons:
            _, carton_index = min(fitting_cartons)
            cartons[carton_index]["parcels"].append(parcel)
            continue

        box = next(
            (candidate for candidate in active_boxes if _box_can_fit(candidate, [parcel])),
            None,
        )
        if box is None:
            raise PackingError(
                "No active shipping box can fit every physical item within its dimensions and weight limit."
            )
        cartons.append({"box": box, "parcels": [parcel]})

    packed_parcels = []
    for carton in cartons:
        packed_parcels.append(_shipping_parcel(carton["box"], carton["parcels"]))
    return packed_parcels
