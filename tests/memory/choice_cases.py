"""Conversations with short answers, written the way agents and people really write.

Each case: the agent's message, the user's reply, what the agent said afterwards, the files and definitions that
changed, and the options that were chosen. An empty list means that nothing can be told for certain.
``TUNED``, ``SEEN`` and ``FRESH`` were used while building memory.choices. ``UNSEEN`` was written after that and scored before any
change was made for it: that first score (see docs/reference.md) says how it does on new conversations, not these tests.
"""

STACK = """Before I scaffold this I need a few calls from you.

**Database**
1. SQLite, single file, nothing to run
2. Postgres, handles many writers

**Login**
1. Server sessions in a cookie
2. JWT access tokens

**Hosting**
1. AWS ECS
2. Fly.io machines

**Cache**
1. Redis
2. No cache for now

Which ones do you want?"""

PROSE = """There are two ways to fix the slow dashboard. We could precompute the totals every night, which is cheap but a day
old. Or we could add a materialized view that refreshes every five minutes, which is fresher but costs more on the
primary. I lean towards the materialized view. Which way should I go?"""

BULLETS = """The upload can fail halfway, so we need a retry story. You have two choices:

- **Resumable chunks (what I'd do):** the browser sends 5 MB parts and continues where it stopped.
- **Plain retry:** the whole file is sent again. Simple, but painful on phones.

Tell me which one and I'll build it."""

TUNED = [
    ("four sections, one number for all, shown by what was built", STACK, "option 2",
     "All four are in place: Postgres with a connection pool, JWT access tokens, a fly.toml for Fly.io machines, and no cache.",
     ["fly.toml", "issue_jwt"], ["Postgres", "JWT", "Fly.io", "No cache"]),
    ("said three times, and the reply shows which three", STACK, "option 2, option 2, option 2",
     "I set up Postgres, JWT access tokens and Fly.io machines. You didn't pick a cache, so I left that open. Redis or none?",
     [], ["Postgres", "JWT", "Fly.io"]),
    ("said once, and nothing shows which", STACK, "option 2", "Okay, starting now.", [], []),
    ("mixed answer in order", STACK, "2 2 1 1", "Done.", [], ["Postgres", "JWT", "AWS", "Redis"]),
    ("prose alternatives, pointed at loosely", PROSE, "yeah go with the second one",
     "The dashboard now reads from a materialized view that refreshes every five minutes.", ["dashboard_totals.sql"], ["materialized view"]),
    ("prose alternatives, described", PROSE, "do the nightly one, fresh data doesn't matter",
     "A nightly job now precomputes the totals.", ["nightly_totals.py"], ["precompute the totals"]),
    ("bold bullets without numbers", BULLETS, "do the chunks one", "Uploads now continue where they stopped, in 5 MB parts.",
     ["resume_upload"], ["Resumable chunks"]),
    ("bold bullets, accepting the recommendation", BULLETS, "do what you recommended",
     "Uploads are now resumable: the browser sends 5 MB chunks.", [], ["Resumable chunks"]),
    ("two choices inside the question", "The parser is ready. Should errors stop the import, or should bad rows be skipped and listed?",
     "skip them", "Bad rows are now skipped and listed at the end of the import.", ["skipped_rows"], ["bad rows be skipped"]),
    ("the user asks back", BULLETS, "which one is faster on mobile?", "Resumable chunks, because only the lost part is sent again.", [], []),
    ("the user changes the subject", PROSE, "the login page is broken, look at that first", "The login page works again.", ["login.py"], []),
    ("only permission", "All tests pass. Should I push the branch and open a pull request?", "push it", "Pushed, and the pull request is open.", [], []),
]

SEEN = [
    ("the same words mean something else in the next question", """Two things are open for the billing service:

A. How do we store money?
  1) floats, as today
  2) integer cents

B. What happens to a failed charge?
  1) retry three times
  2) mark it failed and mail the customer""", "2 for the first, 1 for the other",
     "Amounts are integer cents now, and a failed charge is retried three times.", ["to_cents", "retry_charge"],
     ["integer cents", "retry three times"]),
    ("only one of two answered", """Quick check on the API:

1. Versioning
   - in the URL (/v1/users)
   - in a header
2. Pagination
   - page numbers
   - cursors

What do you prefer?""", "cursors for sure, dont care about the rest",
     "Lists now return a next cursor. I kept versions in the URL.", ["encode_cursor"], ["cursors"]),
    ("lettered options and a bare letter", """Where should the feature flags live?

(a) environment variables
(b) a table in the database, editable without a deploy
(c) LaunchDarkly""", "b", "Flags are now read from a feature_flags table.", ["feature_flags.sql"], ["a table in the database"]),
    ("bold option names with dashes", """Which queue should the workers use?

**Option A** – Celery with RabbitMQ
**Option B** – a Postgres table with SKIP LOCKED

B means one less service to run.""", "B sounds good", "Workers now claim jobs from Postgres with SKIP LOCKED.", ["claim_job"], ["SKIP LOCKED"]),
    ("the first is meant, described by its effect", """We can shrink the bundle in two ways. We could drop moment.js and use the built-in date functions, or we could load
the chart library only on the reports page. What would you like?""", "the date one",
     "moment.js is gone. Dates use Intl.DateTimeFormat.", ["format_date"], ["drop moment.js"]),
    ("both are wanted", """We can shrink the bundle in two ways:
1. Drop moment.js
2. Load the chart library only on the reports page""", "both", "moment.js is gone and the charts load only on the reports page.", ["lazy_charts"],
     ["Drop moment.js", "chart library"]),
    ("neither is wanted", BULLETS, "neither, just show an error", "A failed upload now shows an error message.", ["upload_error"], []),
    ("agent did something else than the number says", """Which theme should be the default?
1. Dark
2. Light""", "option 2", "The site now opens in the dark theme.", ["dark_theme"], []),
    ("typo and slang", """How should we ship the desktop app?
1. Electron, one codebase
2. Tauri, much smaller download""", "bro just go w the smaller download one", "The app is packaged with Tauri now, a 6 MB download.", ["tauri.conf"], ["Tauri"]),
    ("Hinglish", """How should we ship the desktop app?
1. Electron, one codebase
2. Tauri, much smaller download""", "2 wala karo", "The app is packaged with Tauri now.", ["tauri.conf"], ["Tauri"]),
    ("yes to a design question", "Search is case sensitive today, which surprises people. Should I make it ignore case everywhere?", "yes do it",
     "Search now ignores case everywhere.", ["normalize_case"], ["ignore case"]),
    ("no to a design question", "The old v1 endpoint is still used by two customers. Should we remove it in this release?", "no keep it",
     "The v1 endpoint stays.", [], ["remove it in this release"]),
    ("long unrelated message that mentions an option word", PROSE,
     "the second table on the settings page has the wrong header, and the export button does nothing in Safari",
     "Both are fixed: the header is right and the export works in Safari.", ["settings.css"], []),
    ("continue", STACK, "continue", "I still need your answers for the database, login, hosting and cache.", [], []),
    ("thanks", BULLETS, "ok thanks", "Tell me which one you'd like when you're ready.", [], []),
    ("permission in casual words", "Everything is green. Want me to merge it and delete the branch?", "yep go", "Merged, and the branch is deleted.", [], []),
    ("four questions, answers by name", STACK, "postgres, jwt, fly and skip the cache",
     "Postgres, JWT and Fly.io are set up, with no cache.", ["fly.toml"], ["Postgres", "JWT", "Fly.io", "No cache"]),
    ("four questions, three by number and one by name", STACK, "2, 1, 2 and redis", "Postgres, cookie sessions, Fly.io machines and Redis are ready.",
     ["fly.toml"], ["Postgres", "Server sessions", "Fly.io", "Redis"]),
    ("recommended for all", STACK.replace("handles many writers", "handles many writers (recommended)").replace("JWT access", "(recommended) JWT access"),
     "go with your recommendations", "Postgres and JWT access tokens are in. Hosting and cache are still open.", ["issue_jwt"], ["Postgres", "JWT"]),
]

FRESH = [
    ("headings with numbered options, twice the same number and one other", """A few things to settle for the mobile app:

### Offline storage
1. Realm
2. SQLite through Drift

### Push notifications
1. Firebase
2. OneSignal

### Crash reports
1. Sentry
2. Crashlytics

What should I go with?""", "2, 2 and sentry", "Added Drift for offline storage, OneSignal for push and Sentry for crash reports.", ["drift_schema.dart"],
     ["Drift", "OneSignal", "Sentry"]),
    ("option 1 for only one of three, named by topic", """1. Date format: a) ISO 8601 b) locale format
2. Currency: a) cents b) decimals
3. Time zone: a) UTC b) user's zone

Anything you'd change?""", "utc for time zone", "All timestamps are stored in UTC.", ["to_utc"], ["UTC"]),
    ("table of options", """| Option | Cost | Speed |
|---|---|---|
| A. Lambda | low | cold starts |
| B. Always-on VM | fixed | steady |

Which one should I set up?""", "B", "The service now runs on an always-on VM.", ["vm.tf"], ["Always-on VM"]),
    ("choice between two in a question with commas", "The export is slow for large accounts. Do you want a background job with an email when it's ready, or a streaming download?",
     "streaming", "The export now streams rows as they are read.", ["stream_export"], ["streaming download"]),
    ("keep what is there", "The config loader reads YAML today. Should we move to TOML, or keep YAML?", "keep yaml", "YAML stays, and I closed the TOML branch.", [],
     ["keep YAML"]),
    ("the latter", "For the date picker we could write our own, or we could use react-day-picker. Any preference?", "the latter", "The date picker now uses react-day-picker.",
     ["DatePicker.tsx"], ["react-day-picker"]),
    ("choice with a condition", """How do we handle duplicate webhooks?

1. Ignore them by event id
2. Process them again, handlers are idempotent""", "1 but keep the ids for 30 days", "Duplicate events are ignored by id, and ids are kept for 30 days.",
     ["seen_events"], ["Ignore them by event id"]),
    ("status list, then permission", """Done so far:
1. Moved the billing code
2. Added tests
3. Updated the docs

Should I push it?""", "yes", "Pushed.", [], []),
    ("status list, then a new request that shares a word", """Done so far:
1. Moved the billing code
2. Added tests
3. Updated the docs""", "add more tests for the billing code", "Added eleven tests for refunds and proration.", ["test_refunds"], []),
    ("steps, not options", """To see it locally:
1. Run make dev
2. Open localhost:3000
3. Sign in with the demo account""", "2 is not working", "Port 3000 was taken. It now uses 3001.", ["Makefile"], []),
    ("the number is a count", """Which log level should production use?
1. info
2. warn""", "2 users reported the login bug again", "Fixed the login bug.", ["login.py"], []),
    ("asks for more first", """Which log level should production use?
1. info
2. warn""", "what do we lose with option 2?", "Request logs. You'd only see problems.", [], []),
    ("rejects one of two", """Which log level should production use?
1. info
2. warn""", "not info, way too noisy", "Production now logs at warn.", ["log_level"], ["warn"]),
    ("undecided", BULLETS, "hmm not sure, you decide", "I went with resumable chunks.", ["resume_upload"], []),
    ("one yes for two questions", "Should I rename the package to core? And should I drop Python 3.9?", "yes", "Renamed it to core.", ["core/__init__.py"], []),
    ("yes with a change", "Should passwords need a symbol?", "yes but also allow passphrases over 20 characters",
     "Passwords need a symbol unless they're longer than 20 characters.", ["check_password"], ["need a symbol"]),
    ("polite no", "I could also cache the results for a day. Want that?", "nah, needs to be live", "Left uncached.", [], ["cache the results"]),
    ("three of the same number for four, none visible", STACK, "option 2 for three of them", "Got it, working on it.", [], []),
    ("recommendation stated in a sentence", """For search we can go with:
1. Postgres full text
2. Meilisearch

I'd go with Postgres, since you already run it.""", "sure, your call", "Search uses Postgres full text now.", ["search_vector"], ["Postgres full text"]),
    ("letters with words around", """How should old invoices be stored?
A) move them to S3 as PDFs
B) keep them in the main table""", "let's do a pls, storage is cheap there", "Old invoices are moved to S3 as PDFs every night.", ["archive_invoices"], ["S3"]),
]

UNSEEN = [
    ("numbered questions with sub-letters, answered in one line", """Three decisions before I write the importer:

1. How do we match customers?
   a. by email
   b. by external id
2. What about duplicates?
   a. keep the newest
   b. merge the fields
3. Where do errors go?
   a. a CSV report
   b. the audit table""", "1b 2b 3a", "The importer matches on external id, merges duplicates and writes a CSV report of errors.", ["merge_fields"],
     ["external id", "merge the fields", "CSV report"]),
    ("same again, only the letter repeated", """Three decisions before I write the importer:

1. How do we match customers?
   a. by email
   b. by external id
2. What about duplicates?
   a. keep the newest
   b. merge the fields
3. Where do errors go?
   a. a CSV report
   b. the audit table""", "option b for all three", "External ids, merged fields, and errors in the audit table.", [],
     ["external id", "merge the fields", "audit table"]),
    ("one of the two asked, with a reason", "Do we want tabs or a sidebar for the settings? Tabs are quicker to build.", "sidebar, we will add more sections later",
     "Settings now has a sidebar.", ["Sidebar.tsx"], ["sidebar"]),
    ("three ways in a sentence", "We can deploy with GitHub Actions, with Buildkite, or by hand from a laptop. Which do you prefer?", "github actions",
     "Added a deploy workflow for GitHub Actions.", ["deploy.yml"], ["GitHub Actions"]),
    ("bullets, called the cheap one", """Two options for image resizing:
- **Cloudinary**: no code, about $90 a month
- **sharp in our own worker**: free, we maintain it""", "the free one obviously", "Images are resized by a sharp worker.", ["resize_worker"], ["sharp"]),
    ("bullets, called the first", """Two options for image resizing:
- **Cloudinary**: no code, about $90 a month
- **sharp in our own worker**: free, we maintain it""", "first one", "Set up Cloudinary for resizing.", ["cloudinary.ts"], ["Cloudinary"]),
    ("agrees with the lean", "I'm torn between Zustand and Redux for the cart state. I'd pick Zustand because it needs less code. OK for you?", "ok",
     "The cart uses a Zustand store.", ["cartStore.ts"], ["Zustand"]),
    ("design proposal answered with go ahead", "The API returns 200 even for errors. I suggest we return proper 4xx codes. Shall we change that?", "go ahead",
     "Errors now return 4xx codes.", ["error_handler"], ["proper 4xx codes"]),
    ("no with a reason", "Should we split the monolith into services now?", "no, we're three people", "Kept as one app.", [], ["split the monolith"]),
    ("answer to an open question is not an option", "What should the session timeout be?", "30 minutes", "Sessions end after 30 minutes.", ["SESSION_TTL"], []),
    ("number inside a new request", """Pick a chart library:
1. Recharts
2. visx""", "first fix the 2 failing tests", "Both tests pass.", ["test_total"], []),
    ("mentions both options", """Pick a chart library:
1. Recharts
2. visx""", "is visx harder than recharts to learn", "Yes, a bit. It is lower level.", [], []),
    ("goes for a third thing", """Pick a chart library:
1. Recharts
2. visx""", "use chart.js instead", "Charts are drawn with Chart.js.", ["chart.ts"], []),
    ("permission with an if", "Tests are running. Should I merge once they pass?", "yes if windows passes too", "Merged after Windows passed.", [], []),
    ("two proposals in a row, one named", "I can add rate limiting, and I can add request logging. Which should come first?", "rate limiting",
     "Requests are limited to 100 a minute.", ["rate_limit"], ["rate limiting"]),
    ("frustrated reply after options", BULLETS, "bro why is this taking so long", "Sorry. I'm waiting for your choice between the two.", [], []),
    ("recommended option in a list of three", """Where do we keep secrets?
1. .env files
2. 1Password CLI (recommended)
3. AWS Secrets Manager""", "recommended one", "Secrets are read through the 1Password CLI.", ["op_inject"], ["1Password"]),
    ("two of three wanted", """What should the weekly email contain?
1. New signups
2. Revenue
3. Open bugs""", "1 and 3", "The weekly email lists new signups and open bugs.", ["weekly_email"], ["New signups", "Open bugs"]),
    ("four questions, vague, agent acts on two", STACK, "whatever is simplest", "I went with SQLite and no cache. For login and hosting I need your call.", [], []),
    ("report with findings, then an unrelated yes", """Findings:
- **Slow query:** the orders page scans the table
- **Missing index:** on customer_id

Should we add the index and drop the old one?""", "yes please", "Added an index on customer_id.", ["orders_customer_idx"], ["add the index"]),
]
