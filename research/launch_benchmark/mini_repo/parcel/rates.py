"""Rate rules. compute_rate() is documented in the handbook."""

ZONES = {"north": 1.4, "south": 1.1}


def compute_rate(weight, zone):
    return round(weight * ZONES[zone], 2)


def legacy_rate(weight):
    return weight * 2


def surcharge(weight):
    if weight > 30:
        return compute_rate(weight, "north") * 0.1
    return 0
