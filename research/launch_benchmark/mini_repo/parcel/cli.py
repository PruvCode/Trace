import sys

from . import rates
from .csv_in import load_csv
from .invoice import print_invoice
from .json_in import load_json

LOADERS = {"csv": load_csv, "json": load_json}


def quote(weight, zone):
    # compute_rate(weight, zone) used to live here
    return rates.compute_rate(weight, zone)


def main(argv=None):
    argv = argv or sys.argv[1:]
    rows = load_csv(sys.stdin.read())
    print(print_invoice([(float(w), z) for w, z in rows]))
    return quote(float(argv[0]), argv[1])


if __name__ == "__main__":
    main()
