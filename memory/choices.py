"""What the user chose, when the reply only points at it.

"Option 2" means nothing without the question before it, and in a message with four questions it can mean four
things. So a reply is read together with the agent's last message, and every choice keeps its own question.
When more than one reading fits, nothing is chosen here: the agent, who knows what it asked, is told to settle it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from memory import transcript

MAX_REPLY = 500
_MAX_QUESTION, _MAX_OPTION = 160, 110

_CODE = re.compile(r"```.*?(?:```|\Z)", re.S)
_ITEM = re.compile(r"^(\s*)(?:[-*•]\s+)?(?:#+\s*)?(?:\*\*|__)?(?:option\s+|question\s+|q)?(\d{1,2}|[A-Za-z])(?:\*\*|__)?"
                   r"(?:\s*[.):]|\s+[–—-])(?:\*\*|__)?\s+(\S.*)$", re.I)
_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "last": -1}
_REF = re.compile(r"\b(?:option|choice|number)\s*#?\s*(\d{1,2}|[a-h])\b|#(\d{1,2})\b"
                  r"|\bthe\s+(first|second|third|fourth|fifth|last)\s+(?:one|option|choice)\b", re.I)
_VAGUE = re.compile(r"\b(?:go with|use|pick|choose|take|keep|stick with)\s+(?:(?:that|this|it|both|either)"
                    r"(?=\s*[.!,]?\s*$|\s+(?:one|option|approach|way)\b)|the\s+(?:former|latter|first|second|third|last)\s*[.!]?\s*$)", re.I)
_FILLER = re.compile(r"\b(?:let['’]?s|lets|go|going|with|for|use|pick|choose|take|i|we|you|will|would|['’]?ll|want|like|prefer|please|"
                     r"pls|yes|yeah|ok|okay|sure|the|a|an|one|is|it|my|answer|on|in|then|bro|man|question)\b|[^\w\s]", re.I)
_ALL = re.compile(r"\b(?:for\s+)?(?:all(?:\s+of\s+(?:them|those|these))?|everything|every\s+question|each(?:\s+(?:one|question))?)\b", re.I)
_NOT_A_PICK = re.compile(r"\b(?:not|don['’]?t|neither|none|never|except|instead|rather|skip|without|wrong|why|what|how|both|either|if|unless)\b"
                         r"|\?", re.I)
_LABEL = re.compile(r"^\s*(?:q(?:uestion)?\s*)?(\d{1,2})\s*(?:[.):=]|\s[-–—]|->|→)\s*(\S.*)$", re.I)
_YES = re.compile(r"^(?:yes|yeah|yep|sure|ok|okay|agreed|approved|sounds good|do it|go ahead|do that)(?:[\s,]+(?:please|do it|do that|go ahead))?[\s.!]*$", re.I)
_NO = re.compile(r"^(?:no|nope)(?:[\s,]+(?:thanks|thank you))?[\s.!]*$", re.I)
# "Yes" to one of these settles how something is built. "Yes" to "shall I run the tests?" does not.
_DESIGN = re.compile(r"\b(?:use|using|keep|switch|store|adopt|replace|move|stick|default|support|drop|remove|limit|allow|require|treat|build)\b", re.I)


@dataclass
class Question:
    text: str
    options: list[str]
    number: int
    asked: bool = field(default=False)


@dataclass(frozen=True)
class Choice:
    question: str
    choice: str
    not_chosen: tuple[str, ...] = ()
    words: str = ""  # What the user added, such as "but with a read replica".

    @property
    def text(self) -> str:
        said = f" (user added: \"{self.words}\")" if self.words else ""
        return f"{self.question} → {self.choice}{said}" if self.question else f"{self.choice}{said}"

    def as_record(self) -> dict:
        return {key: value for key, value in (("question", self.question), ("choice", self.choice),
                                              ("not_chosen", list(self.not_chosen))) if value}


def _plain(text: str, limit: int) -> str:
    text = " ".join(re.sub(r"\*\*|__|`|^\s*(?:#+|[-*•])\s+", "", text).split()).strip()
    text = re.sub(r"\s*\((?:recommended|default)\)", "", text, flags=re.I).rstrip(":").strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _index(marker: str) -> int:
    return int(marker) if marker.isdigit() else ord(marker.lower()) - 96


def questions(message: str) -> list[Question]:
    """The questions with listed options in an agent's message, in order."""
    lines = _CODE.sub("\n", message).splitlines()
    items = {}  # line number -> [indent, is a number, index, text, has options below it]
    for at, line in enumerate(lines):
        if match := _ITEM.match(line):
            items[at] = [len(match[1]), match[2].isdigit(), _index(match[2]), match[3], False]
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
            nested = above is not None and (item[0] > above[0] or item[1] != above[1] or _plain(above[3], 999).endswith(("?", ":")))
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
        found.append((Question(_plain(text, _MAX_QUESTION), [_plain(item[3], _MAX_OPTION) for item in members], number), after))
    if len(found) == 1:
        question, after = found[0]
        if not question.text.endswith("?") and _plain(after, 999).endswith("?"):
            question.text = _plain(f"{question.text}: {_plain(after, 999)}" if question.text else after, _MAX_QUESTION)
    out = [question for question, _after in found]
    for question in out:
        question.asked = question.text.endswith("?")
    # A summary list in the same message is not a question.
    if any(question.asked for question in out):
        out = [question for question in out if question.asked]
    for place, question in enumerate(out, 1):
        question.number = question.number or place
    return out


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
    return hits[0] if len(hits) == 1 else None


def resolve(message: str, reply: str) -> tuple[list[Choice], bool]:
    """What ``reply`` chose from the agent's ``message``, and whether it points at something that is not certain."""
    reply = reply.strip()
    if not reply or len(reply) > MAX_REPLY:
        return [], False
    asked = questions(message)
    if _YES.match(reply) or _NO.match(reply):
        final = re.findall(r"[^.!?\n]*\?", _CODE.sub("\n", message))
        if len(final) > 1 or final and re.search(r"\b(?:which|what|or)\b", final[0], re.I):
            return [], bool(_YES.match(reply) and any(question.asked for question in asked))  # Yes to which of them?
        if final and _DESIGN.search(final[0]):
            return [Choice(_plain(final[0], _MAX_QUESTION), "Yes" if _YES.match(reply) else "No")], False
        return [], False
    picks, extra, every, loosely = [], [], None, False  # picks: (question or None, option number)
    for segment in _segments(reply):
        label, rest = None, segment
        if match := _LABEL.match(segment):
            label, rest = int(match[1]), match[2]
        elif match := re.fullmatch(r"\s*(\d{1,2})\s*-?\s*([a-hA-H])[.)]?\s*", segment):
            label, rest = int(match[1]), match[2]
        refs = list(_REF.finditer(rest))
        core = _FILLER.sub(" ", rest).strip()
        if not refs and re.fullmatch(r"\d{1,2}|[a-hA-H]", rest.strip(" .)!")) or re.fullmatch(r"\d{1,2}", core) and not refs:
            option, left = _index(rest.strip(" .)!") if len(rest.strip(" .)!")) < 3 else core), ""
        elif len(refs) == 1:
            match = refs[0]
            option = _ORDINALS[match[3].lower()] if match[3] else _index(match[1] or match[2])
            left = f"{rest[:match.start()]} {rest[match.end():]}"
        elif refs:
            return [], True
        elif re.fullmatch(r"(?:first|second|third|fourth|fifth|last)", core, re.I):
            option, left, loosely = _ORDINALS[core.lower()], "", True
        else:
            named = _named(rest, asked)
            if named is None:
                extra += [segment] if core else []
                continue
            if label is not None and asked[named[0]].number != label:
                return [], True
            picks.append((named[0], named[1] + 1))
            continue
        if _NOT_A_PICK.search(left):
            return [], not left.rstrip().endswith("?")
        if _ALL.search(left):
            every, left = option, _ALL.sub(" ", left)
        place = None
        if label is not None:
            place = next((n for n, question in enumerate(asked) if question.number == label), None)
            if place is None:
                return [], True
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
        return [], False  # "First, tidy the readme" is a request.
    if not picks and every is None:
        return [], bool(_VAGUE.search(reply))
    if not asked:
        return [], True
    if every is not None:
        if picks:
            return [], True
        picks = [(n, every) for n in range(len(asked))]
    open_places = [n for n in range(len(asked)) if n not in {place for place, _option in picks}]
    loose = [option for place, option in picks if place is None]
    if len(asked) == 1:
        picks = [(0, option) for _place, option in picks]
    elif loose:
        # Answers in the same number and order as the questions fit one way. Anything else is a guess.
        if len(loose) != len(open_places) or len(loose) != len(picks) and len(loose) > 1:
            return [], True
        order = iter(open_places)
        picks = [(next(order) if place is None else place, option) for place, option in picks]
    chosen: dict[int, list[int]] = {}
    for place, option in picks:
        option = len(asked[place].options) if option == -1 else option
        if not 1 <= option <= len(asked[place].options):
            return [], True
        if option not in chosen.setdefault(place, []):
            chosen[place].append(option)
    if len(asked) > 1 and any(len(options) > 1 for options in chosen.values()):
        return [], True
    words = _plain("; ".join(extra), _MAX_OPTION)
    if words and len(chosen) > 1:
        words = ""  # It is not clear which choice the words belong to. The linked message keeps them.
    return [Choice(asked[n].text, " + ".join(asked[n].options[o - 1] for o in options),
                   tuple(text for o, text in enumerate(asked[n].options, 1) if o not in options), words)
            for n, options in sorted(chosen.items())], False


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
    return not re.match(r"(?:yes|no)\b", choice.choice, re.I) or bool(_DESIGN.search(choice.question))
