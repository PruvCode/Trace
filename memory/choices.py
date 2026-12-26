"""What the user chose, when the reply only points at it.

"Option 2" means nothing without its question, and people rarely even say that: they write "build it", "the smaller one"
or "cursors for sure". So a reply is treated like a search. The agent's offers are the candidates, and several weak
clues are combined: the number or order, the words, the closest meaning, what the agent said next, and what changed.
The last two tell apart replies that look the same. An offer counts only when the reply supports it and it is clearly
ahead of its alternatives. Otherwise nothing is chosen here, and the agent, who knows what it asked, settles it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from memory import transcript

MAX_REPLY = 500
_MAX_QUESTION, _MAX_OPTION, _MAX_NOTE = 160, 140, 200
_TAIL = 120  # Words after a list for it to still be what the message asks about.
_AHEAD = 0.34  # How far the best option must lead its alternatives.

_CODE = re.compile(r"```.*?(?:```|\Z)", re.S)
_ITEM = re.compile(r"^(\s*)(?:[-*•]\s+)?(?:#+\s*)?(?:\*\*|__)?\(?(?:option\s+|question\s+|q)?(\d{1,2}|[A-Za-z])(?:\*\*|__)?"
                   r"(?:\s*[.):]|\s+[–—-])(?:\*\*|__)?\s+(\S.*)$", re.I)
_BULLET = re.compile(r"^(\s*)[-*•]\s+(\S.*)$")
_OFFERS_CHOICE = re.compile(r"\b(?:which|either|prefer|choices?|options?|ways?|alternatives?|approach(?:es)?|pick|choose|decide)\b", re.I)
_ANNOUNCED = re.compile(r"\b(?:which|either|prefer|(?:your|two|three|four|five|the|these) (?:choices|options|ways|alternatives)|options?:|pick one|choose)\b", re.I)
_HEADING = re.compile(r"^(?:\w+ ){0,3}(?:options|choices|alternatives)\b", re.I)
_OPEN = re.compile(r"(?:so,?\s+|and\s+)?(?:which|what|how|where)\b", re.I)  # Not answered with yes or no.
_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "last": -1, "other": -1, "former": 1, "latter": -1}
_REF = re.compile(r"\b(?:option|choice|number)\s*#?\s*(\d{1,2}|[a-h])\b|#(\d{1,2})\b"
                  r"|\bthe\s+((?:first|second|third|fourth|fifth|last)(?=\s+(?:one|option|choice)\b)|former|latter)\b", re.I)
_VAGUE = re.compile(r"\b(?:go with|use|pick|choose|take|keep|stick with)\s+(?:(?:that|this|it|both|either)"
                    r"(?=\s*[.!,]?\s*$|\s+(?:one|option|approach|way)\b)|the\s+(?:former|latter|first|second|third|last)\s*[.!]?\s*$)", re.I)
_FILLER = re.compile(r"\b(?:let['’]?s|lets|go|going|with|w|for|use|pick|choose|take|i|we|you|will|would|['’]?ll|want|like|prefer|please|"
                     r"pls|yes|yeah|yep|ok|okay|sure|the|a|an|one|is|it|my|answer|on|in|then|bro|man|question|just|do|sounds|good)\b|[^\w\s]", re.I)
_ALL = re.compile(r"\b(?:for\s+)?(?:all(?:\s+of\s+(?:them|those|these))?|everything|every\s+question|each(?:\s+(?:one|question))?)\b", re.I)
_PLACE = re.compile(r"\bfor\s+(?:the\s+)?(first|second|third|fourth|fifth|last|other)(?:\s+(?:one|question))?\s*[.!]?\s*$", re.I)
_NOT_A_PICK = re.compile(r"\b(?:not|don['’]?t|neither|none|never|except|instead|rather|skip|without|wrong|why|what|how|both|either|if|unless)\b"
                         r"|\?", re.I)
_DENIED = re.compile(r"\b(?:not|don['’]?t|never|neither|none|except|instead|rather|wrong|why|what|how|if|unless|stop|remove)\b|\?", re.I)
_REJECTED = re.compile(r"\b(?:not|don['’]?t|never|neither|none|except|instead of|rather than|without)\b", re.I)
_LABEL = re.compile(r"^\s*(?:q(?:uestion)?\s*)?(\d{1,2})\s*(?:[.):=]|\s[-–—]|->|→)\s*(\S.*)$", re.I)
_YES = re.compile(r"^(?:yes|yeah|yep|yup|sure|ok|okay|agreed|approved|sounds good|do it|go ahead|do that)"
                  r"(?:[\s,]+(?:please|bro|man|do|it|that|go|ahead|build|sure|now))*[\s.!]*$", re.I)
_YES_AND = re.compile(r"^(?:yes|yeah|yep|yup|sure)[\s,]+(?:but|and|as long as|only if)\b", re.I)
_NO = re.compile(r"^(?:no|nope|nah)\b(?!\s+(?:problem|worries|idea))", re.I)
_REFUSED = re.compile(r"\b(?:neither|none of (?:them|these|those))\b", re.I)
_ADVISED = re.compile(r"\b(?:recommend\w*|your (?:pick|choice|suggestion|call)|what you(?:['’]d| would) do|you suggest\w*)\b", re.I)
_ADVICE = re.compile(r"\(?recommended\)?|what i(?:['’]d| would) do|\bi(?:['’]d| would)? (?:recommend|suggest|go with|pick|lean)\b|\bmy (?:pick|choice)\b", re.I)
_ASKS_BACK = re.compile(r"\?\s*$|^(?:which|what|how|why|who|when|where|is|are|does|did|can|could|do you)\b", re.I)
_PROPOSES = re.compile(r"\b(?:should|shall|want me|do you want|would you like|can i|may i)\b", re.I)
# Permission for one step says nothing about how the project is built, so it is not kept as a decision.
_STEP = re.compile(r"\b(?:should|shall|can|may|want|like|do)\b(?:\s+(?:i|we|me|you|to|also|now|then|start|go|ahead|and|want))*\s+"
                   r"(?:re-?run|run|merge|squash|push|commit|publish|deploy|release|open|create|delete|review|record|prepare|upgrade|update"
                   r"|install|set|mark|check|send|download|test|launch|post|restart|continue|click|share|show|look|verify)\b", re.I)
_SENTENCE = re.compile(r"(?<=[a-z\d`)*\"'][.!?])\s+|\n+", re.I)


@dataclass
class Question:
    text: str
    options: list[str]
    number: int = 0
    asked: bool = False  # Put as a question or announced as a choice, not just a list.
    advised: int | None = None  # The option the agent recommended.
    listed: bool = True  # Written as a list, so its options can be named by number.


@dataclass(frozen=True)
class Choice:
    question: str
    choice: str
    not_chosen: tuple[str, ...] = ()
    words: str = ""  # What the user added, such as "but with a read replica".
    why: str = ""
    result: str = field(default="", compare=False)  # What the agent reported after the reply.

    @property
    def text(self) -> str:
        said = f" (user added: \"{self.words}\")" if self.words else ""
        done = f". Result: {self.result}" if self.result and self.choice in ("Yes", "No") else ""
        return (f"{self.question} → " if self.question else "") + self.choice + said + done

    def as_record(self) -> dict:
        return {key: value for key, value in (
            ("question", self.question), ("choice", self.choice), ("not_chosen", list(self.not_chosen)), ("why", self.why),
            ("result", self.result)) if value}


def _plain(text: str, limit: int) -> str:
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = " ".join(re.sub(r"\*\*|__|`|^\s*(?:#+|[-*•])\s+", "", text).split()).strip()
    text = re.sub(r"\s*\((?:recommended|default|what i['’]d do)\)", "", text, flags=re.I).rstrip(":").strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _index(marker: str) -> int:
    return int(marker) if marker.isdigit() else ord(marker.lower()) - 96


# --- What the agent offered ----------------------------------------------------------------------------------------------

def _listed(lines: list[str]) -> list[Question]:
    items = {}  # line number -> [indent, kind, index, text, has options below it]
    bullets: dict[int, int] = {}
    for at, line in enumerate(lines):
        if match := _ITEM.match(line):
            items[at] = [len(match[1]), "number" if match[2].isdigit() else "letter", _index(match[2]), match[3], False]
            bullets = {}
        elif match := _BULLET.match(line):
            indent = len(match[1])
            bullets = {level: count for level, count in bullets.items() if level <= indent}
            bullets[indent] = bullets.get(indent, 0) + 1
            items[at] = [indent, "bullet", bullets[indent], match[2], False]
        elif line.strip() and not line.startswith(" "):
            bullets = {}
    groups, open_groups, previous = [], [], None
    for at, item in items.items():
        def follows(group, item=item):
            last = items[group["items"][-1]]
            return last[1] == item[1] and last[2] + 1 == item[2] and abs(last[0] - item[0]) <= 1
        fitting = [n for n, group in enumerate(open_groups) if follows(group)]
        if fitting:
            # "3. Which host?" after two options continues the questions, not the options.
            keep = fitting[0] if _plain(item[3], 999).endswith("?") else fitting[-1]
            del open_groups[keep + 1:]
            open_groups[keep]["items"].append(at)
        elif item[2] == 1:
            above = items.get(previous)
            nested = above is not None and (item[0] > above[0] or item[1] != above[1] and not any(
                line.strip() and n not in items for n, line in enumerate(lines[:at]) if n > previous)
                or _plain(above[3], 999).endswith(("?", ":")))
            if nested:
                above[4] = True
            else:
                open_groups = []
            group = {"items": [at], "parent": previous if nested else None}
            groups.append(group)
            open_groups.append(group)
        else:
            continue
        previous = at
    found = []
    for group in groups:
        members = [items[at] for at in group["items"]]
        if len(members) < 2 or any(item[4] or _plain(item[3], 999).endswith("?") for item in members):
            continue
        if group["parent"] is not None:
            parent = items[group["parent"]]
            text, number = parent[3], parent[2]
        else:
            before = [line for line in lines[:group["items"][0]] if line.strip()]
            text, number = "" if not before or _ITEM.match(before[-1]) else before[-1], 0
        after = next((line for line in lines[group["items"][-1] + 1:] if line.strip()), "")
        if members[0][1] == "bullet":  # Most bullet lists are reports. A choice is announced.
            around = f"{text} {after if after.strip().endswith('?') or _OFFERS_CHOICE.search(after) else ''}"
            if len(members) > 6 or group["parent"] is None and not _OFFERS_CHOICE.search(around):
                continue
        advised = [n for n, item in enumerate(members) if _ADVICE.search(item[3])]
        found.append((Question(_plain(text, _MAX_QUESTION), [_plain(item[3], _MAX_OPTION) for item in members], number,
                               advised=advised[0] if len(advised) == 1 else None), after))
    if len(found) == 1:
        question, after = found[0]
        if not question.text.endswith("?") and _plain(after, 999).endswith("?") and not _PROPOSES.search(after):
            question.text = _plain(f"{question.text}: {_plain(after, 999)}" if question.text else after, _MAX_QUESTION)
    out = [question for question, _after in found]
    for question in out:
        question.asked = question.text.endswith("?") and not re.match(r"(?:why|how (?:much|many|well|did))\b", question.text, re.I)
    if len(found) == 1 and not out[0].asked:
        question, after = found[0]
        around = f"{question.text} {after if re.search(r'[?]$|(?i:which|pick one|let me know)', _plain(after, 999)) else ''}"
        question.asked = bool(_ANNOUNCED.search(around)) and not _PROPOSES.search(after)
    elif not any(question.asked for question in out):
        # "Which ones do you want?" after several lists asks about all of them. A heading can also announce its options.
        last = _plain(next((line for line in reversed(lines) if line.strip()), ""), 999)
        every = last.endswith("?") and bool(_OPEN.match(last))
        for question in out:
            question.asked = every or bool(_ANNOUNCED.search(question.text) or _HEADING.search(question.text))
    # A summary list in the same message is not a question.
    if groups and len(" ".join(lines[max(groups[-1]["items"]) + 1:]).split()) > _TAIL:
        for question in out:
            question.asked = False  # People answer the end of a message. Much was said after this list.
    if any(question.asked for question in out):
        out = [question for question in out if question.asked]
    for place, question in enumerate(out, 1):
        question.number = question.number or place
    return out


def _table_rows(lines: list[str]) -> list[str]:
    """Turn a table of options into a numbered list."""
    out, number = [], None
    for at, line in enumerate(lines):
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")] if line.lstrip().startswith("|") else []
        if not cells:
            number = None
        elif number is None:
            following = lines[at + 1].strip() if at + 1 < len(lines) else ""
            if re.search(r"option|choice|approach|alternative", cells[0], re.I) and re.fullmatch(r"[|:\s-]+", following):
                number = 0
                continue
        elif not re.fullmatch(r"[|:\s-]+", line.strip()):
            number += 1
            name = _ITEM.match(cells[0])
            out.append(f"{number}. {name[3] if name else cells[0]}: {', '.join(cells[1:])}")
            continue
        else:
            continue
        out.append(line)
    return out


def _written_out(lines: list[str]) -> list[Question]:
    """Alternatives in plain sentences: "we could do this, or we could do that", "should I do this or that?"."""
    text = "\n".join(line for line in lines if not _ITEM.match(line) and not _BULLET.match(line) and not line.lstrip().startswith("|"))
    found = []
    for paragraph in re.split(r"\n\s*\n", text):
        paragraph = " ".join(paragraph.split())
        sentences = _SENTENCE.split(paragraph)
        clauses = [part for sentence in sentences for part in re.split(r",?\s+or\s+(?=(?:we|you|i)\b)", sentence, flags=re.I)]
        could = [part for part in clauses if re.search(r"\b(?:we|you|i) (?:could|can)\b", part, re.I) and not part.endswith("?")
                 and not re.search(r"\b(?:two|three|some|few) (?:\w+ )?(?:ways|options|choices)\b", part, re.I)]
        if len(could) == 2:
            asks = next((s for s in sentences if s.endswith("?")), "")
            advice = " ".join(s for s in sentences if _ADVICE.search(s))
            question = Question(_plain(f"{sentences[0]} {asks}" if sentences[0] not in could else asks, _MAX_QUESTION),
                                [_plain(re.sub(r"^.*?\b(?:we|you|i) (?:could|can)\s+(?:also\s+)?", "", part, flags=re.I).rstrip(".,"), _MAX_OPTION)
                                 for part in could], asked=True, listed=False)
            question.advised = _closest(advice, question.options)
            found.append(question)
            continue
        for sentence in sentences:
            parts = re.split(r",?\s+or\s+", re.sub(r"\s+or not\?$", "?", sentence)) if sentence.endswith("?") else []
            if len(parts) == 2 and min(len(transcript.informative_words(part)) for part in parts) > 0 and len(sentence) <= 400:
                left = parts[0].rsplit(": ", 1)[-1]
                found.append(Question(_plain(sentence, _MAX_QUESTION), [_plain(left, _MAX_OPTION), _plain(parts[1].rstrip("?"), _MAX_OPTION)],
                                      asked=True, listed=False))
    return found


def questions(message: str) -> list[Question]:
    """The questions with alternatives in an agent's message, in order."""
    lines = _table_rows(_CODE.sub("\n", message).splitlines())
    listed = _listed(lines)
    if len(listed) == 1 and listed[0].advised is None:
        for sentence in _SENTENCE.split(message):
            if _ADVICE.search(sentence) and not _ITEM.match(sentence):
                pointed = re.search(r"\boption\s+(\d{1,2}|[a-h])\b", sentence, re.I)
                number = _index(pointed[1]) - 1 if pointed else _closest(sentence, listed[0].options)
                listed[0].advised = number if number is not None and number < len(listed[0].options) else None
    return [*listed, *_written_out(lines)]


def _proposal(message: str) -> str:
    """The one yes-or-no question an agent's message ends with."""
    sentences = [s for s in _SENTENCE.split(_CODE.sub("\n", message)) if s.strip()]
    if len(sentences) > 1 and re.fullmatch(r"\W*want (?:that|this|it|me to)\W*", sentences[-1], re.I):
        return _plain(f"{sentences[-2]} {sentences[-1]}", 400)
    asked = [s for s in sentences if s.strip().endswith("?") and _PROPOSES.search(s)
             and not _OPEN.match(s.strip())]
    if len(asked) != 1:
        return ""
    # "Shall we change that?" needs the sentence before it.
    vague = len(asked[0].split()) <= 8 and re.search(r"\b(?:that|this|it)\s*\?", asked[0], re.I)
    before = sentences[max(0, sentences.index(asked[0]) - 1)] if vague else asked[0]
    return _plain(asked[0] if before == asked[0] or before.lstrip().startswith(("#", "|", "-")) else f"{before} {asked[0]}", 400)


_NAME_END = re.compile(r"[:(.,]\s|\s[–—-]\s")


# --- Clues ------------------------------------------------------------------------------------------------------------

def _terms(text: str) -> set[str]:
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    return {word for word in transcript.informative_words(re.sub(r"[_/.\-]", " ", text)) if word not in ("option", "options")}


def _same(a: str, b: str) -> bool:
    """Whether two words are forms of one, such as "skip" and "skipped"."""
    if a == b:
        return True
    a, b = (re.sub(r"(?<=\w{3})(?:ing|ed|es|s)$", "", word) for word in (a, b))
    if a == b:
        return True
    short = min(len(a), len(b))
    return short >= 4 and abs(len(a) - len(b)) <= 3 and a[:max(4, short - 2)] == b[:max(4, short - 2)]


def _shared(words: set[str], text: set[str]) -> set[str]:
    return {word for word in words if any(_same(word, other) for other in text)}


def _distinct(options: list[str], question: str = "") -> list[set[str]]:
    """The words that set each option apart from the others, without those of the question itself."""
    terms = [_terms(option) for option in options]
    apart = [words - set().union(*(_shared(words, other) for m, other in enumerate(terms) if m != n)) for n, words in enumerate(terms)]
    return [words - _shared(words, _terms(question)) or words for words in apart]


def _support(options: list[str], evidence: str, question: str = "") -> list[float]:
    """How much of what sets each option apart is found in later evidence."""
    seen = _terms(evidence)
    scores = []
    for option, words in zip(options, _distinct(options, question)):
        if absent := re.match(r"(?:no|without|skip)\s+(?:the\s+)?(\w+)", option, re.I):  # The word alone says the opposite.
            scores.append(float(bool(re.search(rf"\b(?:no|without|skip\w*|left out)\s+(?:\w+\s+)?{re.escape(absent[1])}", evidence, re.I))))
            continue
        name = _shared(words, _terms(_NAME_END.split(option)[0]))  # "Postgres" of "Postgres, handles many writers"
        scores.append(max((len(_shared(part, seen)) / min(len(part), 3) for part in (words, name) if part), default=0.0))
    return [min(1.0, score) for score in scores]


def _closest(text: str, options: list[str]) -> int | None:
    scores = _support(options, text)
    best = max(scores, default=0)
    return scores.index(best) if best and scores.count(best) == 1 else None


def _wording(reply: str, options: list[str]) -> list[float]:
    """How much of a part of the reply names something only this option has, then the closest meaning."""
    apart = _distinct(options)
    scores = [0.0] * len(options)
    for part in re.split(r"[,.;\n]| but ", reply):
        said = set() if _REJECTED.search(part) else _terms(_FILLER.sub(" ", part))
        for n, words in enumerate(apart):
            if said:
                scores[n] = max(scores[n], len(_shared(said, words)) / len(said))
    if max(scores) and sorted(scores)[-1] - sorted(scores)[-2] < 0.2:
        from memory import semantic

        near = semantic.text_scores(reply, options)
        if near and max(near) > 0.3:
            scores[near.index(max(near))] += 0.1
    return scores


# --- Reading the reply ------------------------------------------------------------------------------------------------

def is_reference(text: str) -> bool:
    """Whether a statement only points at something said elsewhere."""
    return bool(_REF.search(text) or _VAGUE.search(text))


def _segments(reply: str) -> list[str]:
    if re.fullmatch(r"\s*(?:(?:\d{1,2}[a-h]?|[a-h])[\s,]+)+(?:\d{1,2}[a-h]?|[a-h])\s*", reply, re.I):
        return re.split(r"[\s,]+", reply.strip())
    return [part.strip() for part in re.split(r"\n|[,;]|\s+and\s+|(?<=[a-z][a-z][.!])\s+|(?<=option [\da-h][.!])\s+", reply, flags=re.I)
            if re.search(r"\w", part)]


def _about(words: str, asked: list[Question]) -> int | None:
    """The one question these words name."""
    if not transcript.informative_words(words):
        return None
    scores = [transcript.query_coverage(words, question.text) for question in asked]
    best = max(scores)
    return scores.index(best) if best >= 0.5 and scores.count(best) == 1 else None


def _named(segment: str, asked: list[Question]) -> tuple[int, int] | None:
    """An option the user named, such as "Postgres"."""
    said = " ".join(_FILLER.sub(" ", segment).lower().split())
    hits = [(q, o) for q, question in enumerate(asked) for o, option in enumerate(question.options)
            if said and said in (" ".join(_FILLER.sub(" ", option).lower().split()),
                                 " ".join(_FILLER.sub(" ", re.split(r"[:(.,]|\s[–—-]\s", option)[0]).lower().split()))]
    if not hits and (without := re.match(r"\s*(?:skip|no|without)\s+(?:the\s+)?(\w+)\W*$", segment, re.I)):  # "No cache for now"
        hits = [(q, o) for q, question in enumerate(asked) for o, option in enumerate(question.options)
                if re.match(rf"(?:no|skip|without) {re.escape(without[1])}\b", option, re.I)]
    if not hits and said:  # "fly" for "Fly.io machines", when no other option has that word
        words = _terms(said)
        hits = [(q, o) for q, question in enumerate(asked) for o, option in enumerate(question.options)
                if words and _shared(words, _terms(option)) == words]
    return hits[0] if len(hits) == 1 else None


def _pointed(asked: list[Question], reply: str) -> tuple[dict[int, list[int]] | None, list[int], str]:
    """What the reply points at by number, order or name: options by question, or None if that is not certain.

    Also returns the option numbers it mentions, and what else it says.
    """
    numbers = [_ORDINALS[m[3].lower()] if m[3] else _index(m[1] or m[2]) for m in _REF.finditer(reply)]
    if not numbers and re.fullmatch(r"\W*(?:\d{1,2}|[a-h])\W*", reply, re.I):
        numbers = [_index(re.sub(r"\W", "", reply))]
    unsure = (None, numbers, "")
    picks, extra, every, loosely = [], [], None, False
    for segment in _segments(reply):
        label, rest, place = None, segment, None
        if match := _LABEL.match(segment):
            label, rest = int(match[1]), match[2]
        elif match := re.fullmatch(r"\s*(\d{1,2})\s*-?\s*([a-hA-H])[.)]?\s*", segment):
            label, rest = int(match[1]), match[2]
        if (match := _PLACE.search(rest)) and len(asked) > 1:
            place, rest = _ORDINALS[match[1].lower()] - 1, rest[:match.start()]
            if place == -2:
                place = len(asked) - 1
            if match[1].lower() == "other" and len(asked) != 2 or place >= len(asked):
                return unsure
        refs = list(_REF.finditer(rest))
        # "1 but keep the ids", "let's do a please". A number before a noun is a count.
        if not refs and (match := re.match(r"\W*(?:(?:let['’]?s\s+)?(?:do|go with|pick|take|use)\s+)?(\d{1,2}|[a-h])(?:\s+(but|with|pls|please)\b(.*)|\W*$)",
                                           rest, re.I)):
            option, left = _index(match[1]), " ".join(filter(None, (match[2] if match[2] in ("but", "with") else "", match[3])))
            if re.search(r"\b(?:not|don['’]?t|instead|unless)\b", left, re.I):
                return unsure
            picks.append((label if label is None else next((n for n, q in enumerate(asked) if q.number == label), None), option))
            extra += [left.strip(" ,.-")] if left.strip(" ,.-") else []
            continue
        core = _FILLER.sub(" ", rest).strip()
        if not refs and (match := re.fullmatch(r"(\d{1,2}|[a-hA-H])", rest.strip(" .)!")) or re.fullmatch(r"(\d{1,2}|[A-H])(?:\s+[a-z]{1,8}){0,2}", core)):
            option, left = _index(match[1]), ""
        elif len(refs) == 1:
            match = refs[0]
            option = _ORDINALS[match[3].lower()] if match[3] else _index(match[1] or match[2])
            left = f"{rest[:match.start()]} {rest[match.end():]}"
        elif refs:
            return unsure
        elif re.fullmatch(r"(?:first|second|third|fourth|fifth|last)", core, re.I):
            option, left, loosely = _ORDINALS[core.lower()], "", True
        else:
            named = None if _DENIED.search(rest) else _named(rest, asked)
            if named is None:
                extra += [segment] if core else []
                continue
            if label is not None and asked[named[0]].number != label:
                return unsure
            picks.append((named[0], named[1] + 1))
            continue
        if _NOT_A_PICK.search(left):
            return None, [], ""
        if _ALL.search(left):
            every, left = option, _ALL.sub(" ", left)
        if label is not None:
            place = next((n for n, question in enumerate(asked) if question.number == label), None)
            if place is None:
                return unsure
        words = " ".join(_FILLER.sub(" ", left).split())
        if words:
            named_question = _about(words, asked)
            if place is None and named_question is not None:
                place = named_question
            elif named_question is None:
                extra.append(left.strip(" ,.-"))
        if every is None:
            picks.append((place, option))
    if loosely and extra:
        return {}, [], ""  # "First, tidy the readme" is a request.
    if every is not None:
        if picks:
            return unsure
        picks = [(n, every) for n in range(len(asked))]
    if not picks:
        return {}, numbers, ""
    loose = [option for place, option in picks if place is None]
    if len(asked) == 1:
        picks = [(0, option) for _place, option in picks]
    elif loose:
        # Answers in the same number and order as the questions fit one way. Anything else is a guess.
        open_places = [n for n in range(len(asked)) if n not in {place for place, _option in picks}]
        if len(picks) == len(asked) and all(place in (None, n) for n, (place, _option) in enumerate(picks)):
            picks = [(n, option) for n, (_place, option) in enumerate(picks)]
        elif len(loose) == len(open_places) == 1:
            picks = [(open_places[0] if place is None else place, option) for place, option in picks]
        else:
            return unsure
    chosen: dict[int, list[int]] = {}
    for place, option in picks:
        option = len(asked[place].options) if option == -1 else option
        if not 1 <= option <= len(asked[place].options):
            return None, [], ""
        if option - 1 not in chosen.setdefault(place, []):
            chosen[place].append(option - 1)
    if len(asked) > 1 and any(len(options) > 1 for options in chosen.values()):
        return unsure
    # With several choices it is not clear which one the words belong to. The linked message keeps them.
    return chosen, numbers, _plain("; ".join(extra), _MAX_OPTION) if len(chosen) == 1 else ""


def _first_sentence(text: str) -> str:
    for part in _SENTENCE.split(_CODE.sub("\n", text)):
        if len(transcript.informative_words(part)) >= 2 and not part.lstrip().startswith(("#", "|")):
            return _plain(part, _MAX_NOTE)
    return ""


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w{3,}", text.lower()))


def _more(reply: str) -> str:
    """What a yes or no adds, such as "no, two customers still use it"."""
    return _plain(reply, _MAX_OPTION) if len(_terms(_FILLER.sub(" ", reply))) > 2 else ""


def _reason(message: str, option: str) -> str:
    """The agent's own reason for this option."""
    for part in _SENTENCE.split(_CODE.sub("\n", message)):
        if re.search(r"\b(?:because|since|so that)\b", part, re.I) and _ADVICE.search(part) and not part.endswith("?"):
            if _shared(_terms(option), _terms(part)) or "option" in part.lower():
                return _plain(part, _MAX_NOTE)
    return ""


def _told(after: str) -> str:
    """What the agent reports. What it still asks is no sign of a choice."""
    return "\n".join(part for part in _SENTENCE.split(after) if not part.rstrip(" *").endswith("?"))


def offers(message: str) -> list[str]:
    """Every option in an agent's message, each with its own question."""
    return [_plain(f"{question.text} → {option}" if question.text else option, 260)
            for question in questions(message) for option in question.options]


def resolve(message: str, reply: str, after: str = "", changed: str = "") -> tuple[list[Choice], list[str]]:
    """What ``reply`` chose from the agent's ``message``. When that is not certain, the offers it could mean.

    ``after`` is what the agent said once it had acted, and ``changed`` the files, definitions and commits of that turn.
    """
    reply = reply.strip()
    if not reply or len(reply) > MAX_REPLY or _ASKS_BACK.search(reply) or _REFUSED.search(reply):
        return [], []
    asked, evidence = questions(message), f"{_told(after)}\n{changed}"
    open_offers = [_plain(f"{question.text} → {option}" if question.text else option, 260)
                   for question in ([q for q in asked if q.asked] or asked) for option in question.options]
    agrees = _YES_AND.match(reply)
    said_yes, said_no = bool(_YES.match(reply)), bool(_NO.match(reply))
    proposal = _proposal(message)

    def chose(n: int, options: list[int], words: str = "") -> Choice:
        question = asked[n]
        names = [question.options[o] for o in sorted(options)]
        return Choice(question.text, " + ".join(names), tuple(o for o in question.options if o not in names), words,
                      _reason(message, names[0]), _first_sentence(after))

    listed = [question for question in asked if question.listed]
    if asked and not said_yes and not said_no:
        by_number = _REF.search(reply) or not _terms(_FILLER.sub(" ", reply))
        pool = [question for question in asked if question.asked and (question.listed or not by_number)] or (listed or asked if by_number else [])
        where = [next(n for n, other in enumerate(asked) if other is question) for question in pool]
        pointed, numbers, words = _pointed(pool, reply) if pool else ({}, [], "")
        if len(asked) == 1 and re.match(r"\W*(?:let['’]?s\s+)?(?:do\s+)?(?:both|all)\b(?:\s+(?:of them|please|bro))?\W*$", reply, re.I):
            return [chose(0, list(range(len(asked[0].options))))], []
        if pointed is None and not numbers:  # "Not option 2", or a number nobody offered.
            return [], open_offers if _REF.search(reply) else []
        if pointed:
            found = []
            for place, options in pointed.items():
                question = pool[place]
                support = _support(question.options, evidence, question.text)
                rival = max((s for o, s in enumerate(support) if o not in options), default=0)
                # The agent did the other one. Either the number was misread or the user was misunderstood.
                if rival - max(support[o] for o in options) >= 0.5:
                    return [], [f"{question.text} → {option}" for option in question.options]
                found.append(chose(where[place], options, words))
            return found, []
        # "Not info": of two options that leaves the other, once the agent went on with it.
        if len(pool) == 1 and len(pool[0].options) == 2 and (match := re.match(r"\s*not\s+(?:the\s+)?([^,.;]+)", reply, re.I)):
            out = _named(match[1], pool)
            support = _support(pool[0].options, evidence, pool[0].text)
            if out and support[1 - out[1]] - support[out[1]] >= _AHEAD:
                return [chose(where[0], [1 - out[1]], _plain(reply, _MAX_OPTION))], []
        found = []
        advised = _ADVISED.search(reply)
        for n, question in enumerate(asked):
            count = len(question.options)
            support = _support(question.options, evidence, question.text)
            if advised:
                if question.advised is not None:
                    found.append(chose(n, [question.advised]))
                continue
            if numbers:  # "Option 2" for several questions: only what happened next can tell which.
                option = numbers[0] - 1 if numbers[0] > 0 else count - 1
                if len(set(numbers)) == 1 and question.listed and option < count and support[option] - max(
                        (s for o, s in enumerate(support) if o != option), default=0) >= _AHEAD:
                    found.append(chose(n, [option]))
                continue
            if len(reply.split()) > 25 or not question.asked:
                continue
            wording = _wording(reply, question.options)
            total = [w + 0.6 * s if w else 0.0 for w, s in zip(wording, support)]
            best = max(range(count), key=total.__getitem__)
            second = max(t for o, t in enumerate(total) if o != best)
            if wording[best] >= 0.2 and total[best] >= 0.5 and total[best] - second >= _AHEAD:
                rest = _plain(reply, _MAX_OPTION) if wording[best] < 0.99 else ""
                found.append(chose(n, [best], rest))
        if numbers and len(numbers) > 1 and len(found) != len(numbers):
            found = []  # Three answers cannot be two choices, or four.
        found = [choice for choice in found if not _STEP.search(choice.choice)]
        if found:
            return found, []
        if numbers or pointed is None:
            return [], open_offers or ["the options in your last message"]
        if advised or _VAGUE.search(reply):
            return [], open_offers
    if proposal and not (asked and any(question.listed and question.asked for question in asked)):
        alone = not any(proposal.startswith(question.text[:60]) for question in asked)
        words = _terms(_FILLER.sub(" ", reply))
        repeats = words and len(reply.split()) <= 10 and len(_shared(words, _terms(proposal))) / len(words) >= 0.6
        # "Fix it and update main" repeats the verb of "should I fix the missing messages?".
        verb = re.match(r"(\w{3,}) (?:it|this|that|them|these|those)\b", reply, re.I)
        repeats = repeats or bool(verb and len(reply.split()) <= 25 and _shared({verb[1].lower()}, _words(proposal)))
        if alone and (said_yes or agrees or said_no or repeats) and not _STEP.search(proposal):
            pointed = re.search(r"\boption\s+(\d{1,2}|[a-h])\b", proposal, re.I)
            if pointed and len(listed) == 1 and _index(pointed[1]) <= len(listed[0].options) and not said_no:
                return [chose(asked.index(listed[0]), [_index(pointed[1]) - 1])], []
            return [Choice(_plain(proposal, _MAX_QUESTION), "No" if said_no else "Yes", (), _more(reply),
                           _reason(message, proposal), _first_sentence(after))], []
        return [], []
    if said_yes and asked:
        return [], open_offers  # Yes to which of them?
    if not asked and (_REF.search(reply) or _VAGUE.search(reply)) and not _NOT_A_PICK.search(reply):
        return [], ["the options in your last message"]
    return [], []


def from_question_tool(result: object) -> list[Choice]:
    """Answers given in Claude Code's own question window, where each one names its question."""
    if not isinstance(result, dict) or not isinstance(result.get("questions"), list) or not isinstance(result.get("answers"), dict):
        return []
    found = []
    for item in result["questions"]:
        question = item.get("question") if isinstance(item, dict) else None
        answer = result["answers"].get(question) if isinstance(question, str) else None
        if not isinstance(answer, str) or not answer.strip() or answer.startswith("[User did not answer"):
            continue
        options = [o for o in item.get("options") or [] if isinstance(o, dict) and isinstance(o.get("label"), str)]
        labels = [o["label"] for o in options]
        detail = next((o.get("description") for o in options if o["label"] == answer), "")
        text = f"{_plain(answer, _MAX_OPTION)}: {detail}" if isinstance(detail, str) and detail else answer
        found.append(Choice(_plain(question, _MAX_QUESTION), _plain(text, _MAX_OPTION + 60),
                            tuple(_plain(label, _MAX_OPTION) for label in labels if label not in answer)))
    return found


def settles_design(choice: Choice) -> bool:
    """Leave out permission for a single step, such as "shall I run the tests?"."""
    return not re.match(r"(?:yes|no)\b", choice.choice, re.I) or not _STEP.search(choice.question)
