import json


def parse_row(raw):
    return json.loads(raw)


def load_json(text):
    return [parse_row(line) for line in text.splitlines()]
