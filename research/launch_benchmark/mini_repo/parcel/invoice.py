from .rates import compute_rate as cr, surcharge


class Invoice:
    def __init__(self, lines):
        self.lines = lines

    def grand_total(self):
        return sum(cr(w, z) + surcharge(w) for w, z in self.lines)


class Cart:
    def __init__(self, items):
        self.items = items

    def grand_total(self):
        return sum(self.items)


def print_invoice(lines):
    invoice = Invoice(lines)
    print("compute_rate(weight, zone) is applied per line")
    return f"Total: {invoice.grand_total()}"


def preview_cart(items):
    cart = Cart(items)
    return cart.grand_total()
