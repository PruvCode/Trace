"""A short answer is saved as the choice it stands for, or not at all."""

import choice_cases
import pytest

from memory import choices

ONE = "The queue needs a database. Which one should we use?\n\n1. **SQLite** - one file, no server\n2. **Postgres** (Recommended) - many writers\n"
FOUR = """I need four answers before I start.

**1. Which database?**
   - A) SQLite
   - B) Postgres

**2. Which login method?**
   - A) Sessions
   - B) JWT

**3. Which host?**
   - A) AWS
   - B) Fly.io

**4. Which cache?**
   - A) Redis
   - B) No cache
"""
FOUR_NUMBERED = "\n\n".join(f"{q}\n1. {a}\n2. {b}" for q, a, b in (
    ("Which database?", "SQLite", "Postgres"), ("Which login method?", "Sessions", "JWT"),
    ("Which host?", "AWS", "Fly.io"), ("Which cache?", "Redis", "No cache")))
SAME_NUMBERS = "1. Which database?\n1. SQLite\n2. Postgres\n2. Which login method?\n1. Sessions\n2. JWT\n3. Which host?\n1. AWS\n2. Fly.io"


def chosen(message, reply):
    found, unclear = choices.resolve(message, reply)
    assert not (found and unclear)
    return "unclear" if unclear else [choice.choice for choice in found]


@pytest.mark.parametrize("reply", [
    "option 2", "Option 2.", "2", "2)", "#2", "the second one", "second", "let's go with option 2", "yes, use option 2 please",
    "Postgres", "Let's use Postgres"])
def test_one_question_keeps_the_question_and_the_whole_option(reply):
    (choice,), unclear = choices.resolve(ONE, reply)
    assert not unclear and choice.text == "The queue needs a database. Which one should we use? → Postgres - many writers"
    assert choice.not_chosen == ("SQLite - one file, no server",)


def test_what_the_user_added_is_kept():
    (choice,), _ = choices.resolve(ONE, "option 2 but with a read replica")
    assert choice.text.endswith("→ Postgres - many writers (user added: \"but with a read replica\")")


@pytest.mark.parametrize("message", [FOUR, FOUR_NUMBERED])
def test_every_answer_belongs_to_its_own_question(message):
    marks = {1: "A", 2: "B"} if message is FOUR else {1: "1", 2: "2"}
    for reply in ("option {2}, option {2}, option {2}, option {1}", "{2} {2} {2} {1}", "1. {2}\n2. {2}\n3. {2}\n4. option {1}",
                  "Q1: {2}, Q2: {2}, Q3: {2}, Q4: {1}", "option {2} for database, option {2} for login, option {2} for host and option {1} for cache"):
        reply = reply.replace("{1}", marks[1]).replace("{2}", marks[2])
        found, unclear = choices.resolve(message, reply)
        assert not unclear and [choice.text for choice in found] == [
            "Which database? → Postgres", "Which login method? → JWT", "Which host? → Fly.io", "Which cache? → Redis"], reply


@pytest.mark.parametrize(("reply", "expected"), [
    ("option B for all", ["Postgres", "JWT", "Fly.io", "No cache"]),
    ("1B 2A 3B 4A", ["Postgres", "Sessions", "Fly.io", "Redis"]),
    ("option B for the login method", ["JWT"]),
    ("JWT and Fly.io", ["JWT", "Fly.io"]),
])
def test_other_ways_to_answer_several_questions(reply, expected):
    assert chosen(FOUR, reply) == expected


@pytest.mark.parametrize("reply", [
    "option 2", "option 2, option 2, option 2", "option 2 thrice", "B", "the second one", "yes", "5. option 1", "option 7 for database",
    "not option 2", "1. option 1, 1. option 2", "option 1 or option 2 for database"])
def test_a_reply_that_could_mean_several_things_is_not_guessed(reply):
    assert chosen(FOUR, reply) == "unclear"


def test_questions_whose_options_reuse_the_same_numbers():
    assert [(q.text, q.options) for q in choices.questions(SAME_NUMBERS)] == [
        ("Which database?", ["SQLite", "Postgres"]), ("Which login method?", ["Sessions", "JWT"]), ("Which host?", ["AWS", "Fly.io"])]


@pytest.mark.parametrize("message", ["All done.", "I changed:\n1. the header\n2. the footer\n\nWhat next?"])
@pytest.mark.parametrize("reply", ["Run the tests first", "Fix the second bug and the third one", "Which option is faster?",
                                   "Add 2 tests", "First, tidy the readme"])
def test_ordinary_requests_choose_nothing(message, reply):
    assert chosen(message, reply) in ([], "unclear") and not choices.resolve(message, reply)[0]


@pytest.mark.parametrize(("message", "reply", "expected"), [
    ("SQLite locks under load. Should I switch the queue to Postgres?", "yes", "Should I switch the queue to Postgres? → Yes"),
    ("Should we keep the old endpoint?", "No.", "Should we keep the old endpoint? → No"),
    ("All green. Shall I run the tests again?", "yes", None),
    ("Should we use Redis? Or should we use Memcached?", "yes", None),
])
def test_a_yes_is_saved_with_the_one_design_question_it_answers(message, reply, expected):
    found, _ = choices.resolve(message, reply)
    assert [choice.text for choice in found] == ([expected] if expected else [])


def test_a_summary_list_beside_the_question_is_not_a_set_of_options():
    message = "Done so far:\n1. Added the header\n2. Fixed the footer\n\nWhich database?\n1. SQLite\n2. Postgres"
    assert chosen(message, "option 2") == ["Postgres"]


def test_the_question_window_names_its_own_questions():
    result = {"questions": [{"question": "Which database?", "options": [{"label": "SQLite"}, {"label": "Postgres (Recommended)", "description": "Many writers"}]},
                            {"question": "Which host?", "options": [{"label": "AWS"}]}, {"question": "Which cache?", "options": []}],
              "answers": {"Which database?": "Postgres (Recommended)", "Which host?": "Our own server",
                          "Which cache?": "[User did not answer this question — they sent a message instead.]"}}
    assert [(c.text, c.not_chosen) for c in choices.from_question_tool(result)] == [
        ("Which database? → Postgres: Many writers", ("SQLite",)), ("Which host? → Our own server", ("AWS",))]
    for broken in (None, [], {}, {"questions": [1, {"question": 2}], "answers": {}}, {"questions": [{}], "answers": []}):
        assert choices.from_question_tool(broken) == []


@pytest.mark.parametrize("case", [*choice_cases.TUNED, *choice_cases.SEEN, *choice_cases.FRESH], ids=lambda case: case[0])
def test_conversations_written_the_way_people_write(case):
    _title, message, reply, after, changed, wanted = case
    found = [choice.text.lower() for choice in choices.resolve(message, reply, after, "\n".join(changed))[0]]
    assert sum(1 + text.count(" + ") for text in found) == len(wanted) and all(any(want.lower() in text for text in found) for want in wanted)


def test_what_the_agent_did_overrules_a_number_that_was_read_wrongly():
    message = "Which theme should be the default?\n1. Dark\n2. Light"
    assert [c.choice for c in choices.resolve(message, "option 2", "The site opens in the light theme.")[0]] == ["Light"]
    found, possible = choices.resolve(message, "option 2", "The site opens in the dark theme.")
    assert not found and possible == [f"Which theme should be the default? → {name}" for name in ("Dark", "Light")]


def test_a_rejected_option_is_never_saved_as_chosen():
    message = "Which log level should production use?\n1. info\n2. warn"
    for reply in ("not info", "don't use info", "anything instead of info"):
        assert not [c for c in choices.resolve(message, reply, "Okay.")[0] if c.choice == "info"]


def test_conversations_that_were_not_used_for_building_it():
    right = 0
    for title, message, reply, after, changed, wanted in choice_cases.UNSEEN:
        found = [choice.text.lower() for choice in choices.resolve(message, reply, after, "\n".join(changed))[0]]
        assert all(any(want.lower() in text for want in wanted) for text in found), title  # A miss is fine. A wrong one is not.
        right += sum(any(want.lower() in text for text in found) for want in wanted)
    assert right >= 15
