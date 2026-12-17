"""Bounded, read-only evidence selection for explicit transcript questions."""

from collections import defaultdict
from datetime import datetime
import re

from memory import store

_HISTORY = re.compile(
    r"\b(previous\w*|earlier|before|original\w*|formerly|history|historical|past|changed|when|then|used to|as of)\b",
    re.I,
)
_SETTING = re.compile(
    r"(?:(set|increase|reduce|change|decrease) (?:the )?|(?:the )?)"
    r"([\w-]+(?: [\w-]+){0,6} (?:timeout|limit|interval|delay|size|capacity|port)) "
    r"(is|to) (\d+(?:\.\d+)?) ?(seconds?|minutes?|hours?|ms|s|mb|gb|bytes?)?\.?",
    re.I,
)
_UNSAFE = re.compile(
    r"\b(?:not|if|maybe|try|temporary|proposed|test|unless|might|could|would|should|experiment)\b", re.I
)
_WORD = re.compile(r"[\w'-]+")
_NAMES = re.compile(r"\b[A-Z][\w'-]*(?: (?:[a-z]{1,3} )?[A-Z][\w'-]*){0,5}")
_IGNORE = store._QUERY_STOP | set("what who where when which why how whose this these those name current".split())
# A copula or relational verb followed by a short noun phrase. Only matched
# values can seed another lookup. No relationships are written to the DB.
_RELATION = re.compile(
    r"(.{2,110}? (?:is|are|was|were|has|plays|speaks|works|died|moved|migrated|uses|owns|stores|store|stored|writes|written|contains|includes|maintains|maintained|handles|handled|escalates|reports|delegates|routes|depends|go|goes)"
    r"(?: [\w'-]+){0,8}? (?:of|to|by|for|in|at|with|on|from)(?: the [a-z]+ of)?|"
    r".{2,110} (?:is|are|uses|owns|has|for|stores|store|writes|contains|includes|maintains|handles|escalates|reports|delegates|routes)) ([\w'-]+(?: [\w'-]+){0,6})\.?$"
)


_SCOPE_KEYS = ("project", "subsystem", "scope", "environment", "env", "version", "api_version")
_VERIFIED = {"verified", "confirmed", "active", "approved"}


def _authority(m):
    """Coarse source authority: verified metadata > user/system > assistant > unverified/tool."""
    md = m.metadata or {}
    status = str(md.get("status") or "").casefold()
    if status in _VERIFIED or str(md.get("authority") or "").casefold() in _VERIFIED:
        return 3
    if status:
        return 0
    return {"user": 2, "system": 2, "assistant": 1}.get(m.role, 0)


def _scope_key(m):
    md = m.metadata or {}
    return tuple(sorted((k, str(md[k])) for k in _SCOPE_KEYS if md.get(k) is not None))


def _fact_parse(content):
    """(seq|None, subject_key, value) for a short assertion, numbering optional.

    Numbering is recorded only as corroborating sequence evidence; it is
    never trusted on its own in the default path (see ``temporal``).
    """
    body = content.strip()
    seq = re.match(r"(\d{1,9})\. (.+)", body)
    number = int(seq[1]) if seq else None
    text = seq[2] if seq else body
    fact = _RELATION.fullmatch(text)
    if not fact:
        return None
    return number, " ".join(fact[1].split()).casefold(), fact[2].strip().rstrip(".")


def temporal(query, messages, ordered=False):
    """Return a view only. Never deactivate events or alter transcript rows.

    Default (generalized) grouping: same-session short assertions about the
    same subject/predicate. An earlier value is hidden as possibly
    superseded only when ALL hold: the query is not historical; timestamps
    are timezone-aware and strictly increasing in insertion order (trusted
    chronology — physical row order or decorative numbering alone never
    suffices); scopes are identical; and the latest statement's authority
    is at least that of every earlier statement. Otherwise distinct values
    are flagged ``conflicts_with`` and retained. The experimental
    ``ordered`` flag additionally accepts strictly increasing record
    numbers with non-decreasing timestamps. Nothing is deleted or rewritten.
    """
    groups = defaultdict(list)
    notes = {}
    hidden = set()
    past = _HISTORY.search(query) or (
        not ordered and not re.search(r"\b(?:is|are|current|now|latest|today)\b", query, re.I)
    )
    for m in messages:
        if m.role == "tool" or len(m.content) > 200 or _UNSAFE.search(m.content) or m.content.rstrip().endswith("?"):
            continue
        match = _SETTING.fullmatch(m.content.strip())
        if match:
            verb, key, link, value, unit = match.groups()
            if bool(verb) == (link.lower() == "to"):
                groups[("setting", m.session_id, key.casefold(), (unit or "").lower())].append(
                    (m, value, bool(verb), None))
            continue
        parsed = _fact_parse(m.content)
        if parsed:
            number, subject, value = parsed
            groups[("fact", m.session_id, subject)].append((m, value, number, "fact"))
    for group in groups.values():
        if len(group) < 2:
            continue
        # Chronology follows trustworthy timestamps when available, never
        # physical storage order: sort the group by timestamp (id tiebreak).
        try:
            parsed_times = [datetime.fromisoformat(m.timestamp) for m, _, _, _ in group]
            ts_ok = all(t.tzinfo for t in parsed_times)
        except (ValueError, TypeError):
            parsed_times, ts_ok = [None] * len(group), False
        if ts_ok:
            pairs = sorted(zip(parsed_times, group), key=lambda p: (p[0], p[1][0].id))
            ordered_times = [t for t, _ in pairs]
            group = [item for _, item in pairs]
            ts_sorted = True
            ts_strict = all(a < b for a, b in zip(ordered_times, ordered_times[1:]))
        else:
            group.sort(key=lambda item: item[0].id)
            ts_sorted = ts_strict = False
        latest, _, update, kind = group[-1]
        ids = [m.id for m, _, _, _ in group]
        distinct = len({str(v).casefold() for _, v, _, _ in group}) > 1
        authority_ok = (
            _authority(latest) >= max(_authority(m) for m, _, _, _ in group[:-1])
        )
        scope_ok = len({_scope_key(m) for m, _, _, _ in group}) == 1
        if kind == "fact":
            seq_ok = all(n is not None for _, _, n, _ in group) and all(
                a[2] < b[2] for a, b in zip(group, group[1:])
            )
            chronology_ok = ts_strict or (ordered and seq_ok and ts_sorted)
            can_hide = bool(chronology_ok and distinct)
        else:  # explicit setting grammar keeps its Phase 14 update semantics
            can_hide = bool(update and ts_sorted)
        if can_hide and authority_ok and scope_ok and not past:
            notes[latest.id] = {"possible_supersedes": ids[:-1]}
            hidden.update(ids[:-1])
        elif distinct:
            for mid in ids:
                notes[mid] = {"conflicts_with": [i for i in ids if i != mid], "needs_revalidation": True}
    return [m for m in messages if m.id not in hidden], notes


def _terms(text):
    return {w.casefold() for w in _WORD.findall(text) if len(w) >= 3 and w.casefold() not in _IGNORE}


def _fact(text):
    return _RELATION.fullmatch(re.sub(r"^\d+\. ", "", text.strip())) if len(text) <= 200 else None


def expand(query, messages, lookup, ordered=False):
    """One recovery pass. At most one anchor query and three exact joins."""
    messages, notes = temporal(query, messages, ordered)
    if len(query) > 512 and not messages:
        words = [w for w in re.findall(r"\w+", query) if len(w) >= 3 and w.casefold() not in _IGNORE]
        terms = [w for w in words if len(w) < 50][:96]
        if len(set(terms)) >= 2:
            matches = lookup(" OR ".join(f'"{w}"' for w in terms))
            unique = _terms(" ".join(terms))
            messages = [m for m in matches if len(_terms(m.content) & unique) >= 2][:12]
        return messages, notes
    if len(query) > 512 or not query.endswith("?") or _HISTORY.search(query):
        return messages, notes

    terms = _terms(query)
    names = [n.removesuffix("'s") for n in _NAMES.findall(query) if _terms(n)]
    complex_query = (
        len(terms) >= 5
        or query.lower().count(" of ") >= 2
        or len(terms) >= 3
        and re.search(r"\b(?:of the|whose|by the|where|which|who)\b", query[1:], re.I)
    )
    if not messages and names and complex_query:
        anchor = max(names, key=len)
        messages = lookup('"' + anchor + '"')
        messages, notes = temporal(query, messages, ordered)
    if not messages or not complex_query:
        return messages, notes

    def overlap(m):
        words = _terms(m.content)
        return len(terms & words) + sum(w.endswith("er") and w[:-2] + "ed" in words for w in terms if len(w) > 5)

    def anchor_score(m):
        return (sum(1 for n in names if n in m.content), overlap(m))

    first = max(messages, key=anchor_score)
    if not overlap(first) or first.role != "user" or _UNSAFE.search(first.content):
        return messages, notes
    # A long attribute or proper name can look like a multi-part request.
    # Avoid following its value when the source already covers the question.
    words = _terms(first.content)
    if all(term in words or term + "s" in words for term in terms):
        return messages, notes
    chain = [first]
    seen = {first.id}
    last_join_unique = False
    for _ in range(3):
        fact = _fact(chain[-1].content)
        if not fact or not _terms(fact[2]) or _terms(fact[2]) <= terms:
            break
        value = fact[2]
        if (len(value) < 4 and not value.isupper()) or len(value) > 70:
            break
        hits = lookup(f'"{value}"')
        if len(hits) > 16:
            break
        related = []
        for m in hits:
            if m.id in seen or m.role != "user" or m.session_id != first.session_id:
                continue
            other = _fact(m.content)
            if (
                other
                and re.search(r"(?<!\w)" + re.escape(value) + r"(?!\w)", m.content, re.I)
                and not _UNSAFE.search(m.content)
            ):
                related.append(m)
        related, links = temporal(query, related, ordered)
        notes.update(links)
        if not related:
            break
        best = max(related, key=overlap)
        # A unique exact-subject join is deterministic evidence even without
        # query-term overlap; ambiguous joins (ties / multiple candidates
        # with equal overlap) still stop the chain.
        if not overlap(best) and len(related) != 1:
            break
        if any(m != best and overlap(m) == overlap(best) for m in related):
            break
        last_join_unique = len(related) == 1
        chain.append(best)
        seen.add(best.id)
    if len(chain) > 1 and (ordered or overlap(chain[-1]) or last_join_unique):
        # Keep alternate evidence for the starting subject, especially conflicts.
        return chain + [
            m for m in messages if m.id not in seen and (m.id in notes or anchor_score(m) >= anchor_score(first))
        ], notes
    return messages, notes
