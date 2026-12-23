def parse_row(line):
    return line.strip().split(",")


def load_csv(text):
    return [parse_row(line) for line in text.splitlines()]
