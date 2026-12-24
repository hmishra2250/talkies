"""Invented words for the demo window: a developer called Sam, their colleagues and their calls.

Nobody here exists. Everything is spread over the weeks before the day it is run, so the pages
look lived in on any date.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta

DICTATIONS: dict[str, list[str]] = {
    "Ghostty": [
        "Look at the upload client and tell me why a retry can send the same file twice. Don't change anything yet, just explain what you find and point me at the lines.",
        "Add a retry with exponential backoff to the webhook sender, capped at five attempts, and log the final failure with the request ID.",
        "Run the tests for the importer only, then show me the slowest five.",
        "That's not what I meant. Keep the public API as it is and move the parsing into its own module.",
        "Write a migration that adds a nullable archived_at column to projects, and backfill it from the audit log in batches of a thousand.",
        "Why is the CI job for Linux taking eleven minutes when the Mac one takes four? Look at the workflow file first.",
        "Rename UserSession to Session everywhere, including the docs, and make sure the old name still imports with a warning.",
        "Read the last three commits and write release notes in plain English. No marketing words.",
        "Commit this with a message that says what was wrong for the user and what happens now.",
        "Before you start, tell me your plan in five lines and what you're unsure about.",
        "The dashboard flickers when the socket reconnects. I think we redraw the whole list. Can you check if we could only patch the rows that changed?",
        "Undo the last change to the config loader and try again with a dataclass.",
        "Use git bisect to find out when the search started missing accented names.",
        "Make the error message say which file it couldn't open and what the reader can do about it.",
        "Good. Now do the same for the export path and keep the function under forty lines.",
        "Set the port to 8080 and add a --dry-run flag.",
        "Check whether anything else calls normalize_path before you delete it.",
        "I want this to work offline first. If the network is there, sync in the background, and never block the window on it. If there's a conflict, keep both versions and show the newer one with a small note. Start with the data model, then the queue, then the UI. Stop after each step so I can look.",
    ],
    "Slack": [
        "Design review moved to Thursday at 2 since Ines is out tomorrow. I'll bring the new onboarding screens.",
        "Can someone with access restart the staging runner? It's been stuck for twenty minutes.",
        "Thanks Leo, that fixed it. I owe you a coffee.",
        "I'm fifteen minutes behind, start without me and I'll catch up from the notes.",
        "The beta build is up. Please try the importer with your own data and tell me the first thing that annoys you.",
        "Sounds good to me. Let's ship it on Tuesday and watch the error rate for a day before we tell everyone.",
        "Who owns the pricing page copy now? There's a typo in the second paragraph.",
        "Heads up, I'm turning off the old webhook endpoint at noon.",
        "Lunch at one? The Vietnamese place finally reopened.",
    ],
    "Mail": [
        "Hi Maya, here's the updated launch plan. The main change is the date: we're now aiming for January 20, so the beta fixes land first. Leo is confirming the release checklist by Friday. Best, Sam",
        "Hi Tomas, thanks for the detailed report. You're right that the export drops the second attachment. It's fixed in the version going out tomorrow, and I'll write again once it's live.",
        "Hi Priya, could we move our call to 3 PM on Wednesday? I'd like to have the numbers from the pilot first.",
        "Hello, I'd like to cancel the hosting plan at the end of the month. Please confirm the last day of service and that no further invoice will be sent.",
    ],
    "Visual Studio Code": [
        "Returns the newest entry first. Callers that need the original order should pass a copy.",
        "This looks at the clock twice on purpose: once before the lock and once after, so a slow writer can't make the lease look fresh.",
        "TODO: remove this once every client is on version four.",
        "The cache key includes the locale because date formats differ between regions.",
    ],
    "Google Chrome": [
        "best way to stream a large CSV from Postgres without loading it into memory",
        "I followed the steps in the guide and the second command fails with permission denied. I'm on version 4.2 and installed it with the package manager. Is there a flag I missed?",
        "quiet cafes with power sockets near the central station",
        "This change makes the importer skip rows it has already seen, so running it twice is safe. I tested it with the sample from the issue and with a file of two million rows.",
    ],
    "Notes": [
        "Things to ask at the dentist: the crown on the left, and whether I really need the night guard.",
        "Idea: show the first sentence of each write-up on the list, so you never have to open one to know what it was.",
        "Birthday present for Noor: the big atlas, or tickets for the planetarium.",
    ],
    "Linear": [
        "Steps to reproduce: open a project with more than two hundred files, switch branches in the terminal, then come back to the window. The list still shows the old branch until you click something.",
        "Acceptance: the importer can be run twice on the same file and the second run adds nothing.",
        "Not a bug. The timer counts from the first word, not from the key press. Let's explain that in the help text.",
    ],
}
# A name in the dictionary that keeps coming out another way: what Insights offers to put right.
MISHEARD = [
    ("Slack", "Tomash found it first, he should get the credit."),
    ("Mail", "Hi Tomaz, the fix is live. Could you try the March archive again?"),
    ("Linear", "Reported by Tomash with a sample file attached."),
    ("Slack", "Can Tomash join us for ten minutes on Friday?"),
    ("Slack", "I'll ask Tomasz whether the folder is complete now."),
    ("Ghostty", "Use the sample from Tomash as the fixture for the export test."),
    ("Mail", "Hi Tomaz, thanks for checking so quickly."),
    ("Slack", "Tomash says the archive opens now."),
    ("Notes", "Ask Tomaz what he exports every month and why."),
]
WEIGHTS = {
    "Ghostty": 44,
    "Slack": 20,
    "Visual Studio Code": 8,
    "Mail": 7,
    "Google Chrome": 9,
    "Linear": 7,
    "Notes": 5,
}
MODES = {"Ghostty": "exact"}

# A long one, hands-free, for Look it over: (what was said, the seconds of silence after it).
RAMBLE = [
    ("Okay, so the sync tool.", 0.5),
    ("It watches a folder, converts what lands there, and puts the result somewhere else.", 0.4),
    ("It works, mostly, and when it doesn't, nobody knows until a customer rings.", 1.9),
    ("The first problem is that it forgets what it did.", 0.4),
    (
        "If the machine restarts in the middle of a file, the file is half done and the tool thinks it's finished.",
        0.6,
    ),
    ("I think it has to remember, so let's use Redis for that, one entry for each file.", 2.1),
    ("The second problem is that nobody can see anything.", 0.4),
    (
        "I'd like a page, a very plain page, that lists the last hundred files with a green or a red dot.",
        0.5,
    ),
    ("If a file failed I want to read why, right there, the last twenty lines of the log.", 1.7),
    ("Actually, about remembering.", 0.5),
    ("It's one machine and we already run Postgres for everything else.", 0.7),
    ("So no, not Redis, use Postgres.", 0.4),
    ("One table, append only, one row for each step of a file.", 2.3),
    ("Another thing, the alerts.", 0.4),
    ("When a file fails twice in a row, send me a message.", 0.4),
    (
        "Not once, because once happens all the time: the scanner sends an empty file and then a good one.",
        1.6,
    ),
    ("Oh, and Sam's birthday is on Friday, I need to order the cake.", 1.8),
    ("For testing, take the last two hundred files and run the old and the new side by side.", 0.4),
    ("The results have to be the same, byte for byte.", 1.9),
    ("Write me a plan first.", 0.4),
    ("Don't change any code before I've read the plan.", 0.3),
]

# And what it writes about a meeting, by something said in it: the notes written up again.
WRITTEN_AGAIN = {
    "I have the numbers from the last two weeks": """**In short:** Nine of twelve people use the pilot every day. Priya needs a date for single sign-on, and the importer comes first.

**Decisions**
- The importer gets a dry run
- Single sign-on ships in February
- The pilot goes on for four weeks at the same price

**Action items**
- [ ] You: send Priya the export numbers by Thursday
- [ ] Priya: ask the two people who stopped what happened""",
}

# What it answers in "Ask about your meetings": each sentence, and words of the line it cites.
ANSWERS = {
    "What did we decide about single sign-on?": [
        (
            "It ships in February, not January, because you didn't want to rush it",
            "February is realistic",
        ),
        ("Priya is fine with that as long as the date holds", "it stays February"),
    ],
}

# What the made-up model says (serve.py, --model): (how the note begins, what is asked) -> answer.
SHAPES = {
    ("So thinking about search", "Tidy this voice note"): (
        "When I look for something I said, I almost never remember the words. I remember where I "
        "was and roughly when. So the first thing should be the time and the app, and then the "
        "words.\n\nIf I type a name it should show me the person, not every line where the name "
        "comes up.\n\nIt should be instant. If I have to press Return it has already lost."
    ),
    ("So thinking about search", "as a list"): (
        "- I almost never remember the words, I remember where I was and roughly when\n"
        "- First the time and the app, and then the words\n"
        "- If I type a name, show the person, not every line where the name comes up\n"
        "- Instant: if I have to press Return it has already lost"
    ),
    ("So thinking about search", "as a message"): (
        "I've been thinking about search. When I look for something I said, I almost never "
        "remember the words, I remember where I was and roughly when. So I'd like it to show the "
        "time and the app first, and then the words.\n\nIf I type a name, it should show me the "
        "person, not every line where the name comes up. And it should be instant: if I have to "
        "press Return, it has already lost."
    ),
    ("So thinking about search", "coding agent"): (
        "Change the search page so that I find something I said by where I was and roughly when, "
        "as I almost never remember the words.\n\n"
        "- Show the time and the app first, and then the words\n"
        "- If I type a name, show the person, not every line where the name comes up\n"
        "- It should be instant: results must not wait for Return"
    ),
    ("Okay I think I understand it now", "as a message"): (
        "I understand the sync bug now. The lease expires while the upload is still running, so "
        "a second worker picks it up after 30 seconds. That's why we only see it with big files. "
        "The fix is to renew the lease from the upload loop, not from a timer."
    ),
    ("Okay I think I understand it now", "coding agent"): (
        "Fix the sync queue so that the lease is renewed from the upload loop, not from a "
        "timer.\n\n"
        "- The lease expires while the upload is still running, so a second worker picks it up\n"
        "- We only see it with big files"
    ),
}

NOTES = [
    (
        "What I want from the search page",
        "So thinking about search. When I look for something I said, I almost never remember the words, I remember where I was and roughly when. So the first thing should be the time and the app, and then the words. And if I type a name it should show me the person, not every line where the name comes up. Also it should be instant. If I have to press Return it has already lost.",
        74,
    ),
    (
        "Talk outline for March",
        "Three parts. First the story about the outage, because it's funny and everybody has had one. Then the idea: a queue you can look at with your eyes is worth more than a clever one. Then the demo, five minutes, no slides. End with the one line people should take home.",
        58,
    ),
    (
        "Walk home, pricing",
        "I keep going back and forth on the price. A one-time price is easier to trust, and I'd rather have a thousand people who like it than a hundred who resent it. Maybe a price for teams that pays for support, and leave the rest alone. Ask Priya what the pilot group said about it.",
        66,
    ),
    (
        "Bug in the sync queue",
        "Okay I think I understand it now. The lease expires while the upload is still running, so a second worker picks it up. That's why we only see it with big files. The fix is to renew the lease from the upload loop, not from a timer.",
        49,
    ),
    (
        "Groceries and Saturday",
        "Lemons, rice, the good coffee, batteries for the smoke alarm. And call the bike shop before Saturday.",
        21,
    ),
]

PRIYA, LEO, MAYA, INES, TOMAS = (
    "Priya Raman",
    "Leo Brandt",
    "Maya Okafor",
    "Ines Duarte",
    "Tomas Lind",
)

MEETINGS = [
    {
        "title": "",
        "app": "Google Meet",
        "days": 0.2,
        "hour": 9,
        "folder": None,
        "voices": {"them-1": "", "them-2": "", "them-3": ""},
        "hints": {
            "them-1": {
                "offer": {"name": INES, "why": "introduced themselves"},
                "names": [INES],
            },
            "them-2": {"names": [LEO, MAYA]},
        },
        "notes": "- colours: ask again after the test\n- two weeks for the first version",
        "summary": "",
        "lines": [
            (
                "them-1",
                "Good morning. This is Ines, and I have the new onboarding screens with me.",
            ),
            (
                "you",
                "Lovely. Before we look at them, what did you want to find out with this version?",
            ),
            (
                "them-1",
                "Mostly whether people understand that nothing leaves their computer. In the last test, four out of five asked us about it before they pressed anything.",
            ),
            (
                "them-2",
                "I was in two of those tests. One person had her hand on the lid of the laptop the whole time.",
            ),
            ("you", "Then that has to be the first thing they see."),
            ("them-3", "Can I say something about the colours?"),
            ("you", "Of course."),
            (
                "them-3",
                "The blue on the second screen is hard to read for me, and I don't think I'm the only one. Could we have the same dark green as on the first screen?",
            ),
            (
                "them-1",
                "Yes, that's easy. I only used the blue because the picture behind it was dark, and the picture is gone now.",
            ),
            (
                "them-2",
                "How long would the first version take? I'd like to tell the support team something real.",
            ),
            ("them-1", "Two weeks if we leave out the animation. Three with it."),
            ("you", "Then two weeks, without. We can add it when people miss it."),
            ("them-2", "Nobody has ever missed an animation."),
            ("them-1", "I'd like that on a cup, please."),
            (
                "you",
                "Good. Ines, you change the green, and we test it again on Tuesday with five new people.",
            ),
            ("them-3", "I'll find the five people. I still have a list from last time."),
        ],
    },
    {
        "title": "Pilot review with Priya",
        "calendar": {
            "title": "Pilot review with Priya",
            "uid": "demo-pilot-review",
            "source": "system",
            "self_known": True,
            "you": "Sam Rivera",
            "attendees": [
                {"name": "Priya Raman", "email": "priya@example.com"},
                {"name": "Leo Brandt", "email": "leo@example.com"},
            ],
        },
        "app": "Google Meet",
        "days": 1,
        "hour": 15,
        "folder": "Pilot",
        "voices": {"them-1": PRIYA},
        "notes": "- 9 of 12 still use it daily\n- she wants a date for SSO\n- export numbers by Thu",
        "typed": [2, 8, 15],  # the line of the call each was typed at
        "summary": """**In short:** The pilot is going well: nine of twelve people use it every day. The importer is what slows new people down, and Priya needs a date for single sign-on before her team can roll it out.

**Decisions**
- The importer gets a dry run before anything else is added to it
- Single sign-on ships in February, not January
- The pilot runs four more weeks at the same price

**Action items**
- [ ] You: send Priya the export numbers by Thursday
- [ ] You: write one page on how single sign-on will work
- [ ] Priya: ask the two people who stopped what happened
- [x] Leo: turn on the bigger upload limit for the pilot

**What Priya's team said**
- Search is the part they'd miss most
- Two people stopped because their first import failed half way
- Nobody has asked for a mobile app yet""",
        "lines": [
            (
                "them-1",
                "Hi Sam, can you hear me? Great. So, I have the numbers from the last two weeks.",
            ),
            (
                "you",
                "Perfect, go ahead. I'll take notes but this is being recorded for the write-up, if that's all right with you.",
            ),
            (
                "them-1",
                "Yes, of course. So nine of the twelve are using it every single day. One uses it about twice a week, and two have stopped.",
            ),
            ("you", "Nine is better than I hoped. Do we know why the two stopped?"),
            (
                "them-1",
                "I think it's the import. Both of them had a big archive, and it failed half way, and then they didn't know whether to run it again or start over.",
            ),
            (
                "you",
                "That's on us. It should be safe to run it twice, but nothing on the screen says so.",
            ),
            (
                "them-1",
                "Exactly. They were afraid of getting everything double. If it could show them what it's going to do first, a dry run or something like that, I think they'd have trusted it.",
            ),
            (
                "you",
                "Okay. Then let's agree the dry run comes before anything else we add to the importer.",
            ),
            (
                "them-1",
                "I'd be very happy with that. The other thing is single sign-on. My security people keep asking for a date.",
            ),
            (
                "you",
                "I had said January, but honestly I don't want to rush it. February is realistic.",
            ),
            (
                "them-1",
                "February is fine, as long as I can tell them February and it stays February.",
            ),
            ("you", "You can. I'll write one page on how it will work so they can start reading."),
            (
                "them-1",
                "That would help a lot. And about the price, can we keep the pilot as it is until then?",
            ),
            ("you", "Yes, four more weeks at the same price. Then we talk about the real thing."),
            (
                "them-1",
                "Lovely. Oh, and everybody loves the search. If you took that away, they'd riot.",
            ),
            (
                "you",
                "I'll leave it exactly where it is, then. I'll send you the export numbers by Thursday.",
            ),
            (
                "them-1",
                "Thanks Sam. I'll talk to the two who stopped and ask what happened, in their own words.",
            ),
        ],
    },
    {
        "title": "Weekly planning",
        "app": "Zoom",
        "days": 2,
        "hour": 10,
        "folder": "Team",
        "voices": {"them-1": LEO, "them-2": INES, "them-3": MAYA},
        "notes": "Leo out Mon + Tue\nbeta closes Friday\nIncident review → Wed\nsupport mail over Christmas??",
        "typed": [0, 8, 11, 13],
        "summary": """**In short:** The launch stays on January 20 if the sync fix lands this week. Ines shows the new onboarding on Thursday. The team stops accepting new requests for the beta on Friday.

**Decisions**
- Launch stays on January 20
- No new requests for the beta after Friday
- The incident review moves to Wednesday

**Action items**
- [ ] You: renew the lease from the upload loop and test it with a 4 GB file
- [ ] Ines: bring the onboarding screens on Thursday
- [ ] Leo: confirm the release checklist by Friday
- [ ] Maya: tell the beta group about the cut-off

**Open questions**
- Who answers support mail between Christmas and New Year?""",
        "lines": [
            ("them-1", "Morning everyone. I'm out Monday and Tuesday next week, just so you know."),
            (
                "them-2",
                "Noted. The onboarding screens are nearly there. I'd like to show them on Thursday if we have twenty minutes.",
            ),
            ("you", "We do. Let's make that the main thing on Thursday."),
            (
                "them-3",
                "Before that, can we talk about the date? People keep asking me and I'd like to give them one answer.",
            ),
            (
                "you",
                "January 20, if the sync fix goes in this week. I found the cause yesterday. The lease runs out while a big upload is still going.",
            ),
            ("them-1", "Ah, that explains why we only ever see it with big files."),
            (
                "you",
                "Right. I'll renew it from the upload loop and test it with something like four gigabytes.",
            ),
            ("them-3", "So January 20. And we stop taking new requests for the beta?"),
            ("them-2", "Please. Friday would be good."),
            ("you", "Friday then. Maya, can you tell the group?"),
            ("them-3", "I'll write to them today."),
            (
                "them-1",
                "I'll have the release checklist confirmed by Friday as well. And can the incident review go to Wednesday? I'd like to be there.",
            ),
            ("you", "Wednesday it is."),
            (
                "them-2",
                "One thing nobody owns yet: who answers support mail between Christmas and New Year?",
            ),
            ("you", "Good question. Let's think about it and decide on Thursday."),
        ],
    },
    {
        "title": "Export bug with Tomas",
        "app": "Slack",
        "days": 4,
        "hour": 11,
        "folder": None,
        "voices": {"them-1": TOMAS},
        "notes": "",
        "summary": """**In short:** The export drops every attachment after the first. Tomas sent a sample file that shows it. A fix goes out tomorrow.

**Decisions**
- The export fails loudly when an attachment is missing, and names it

**Action items**
- [x] You: fix the export and write to Tomas when it is live
- [ ] Tomas: try the new version with the March archive""",
        "lines": [
            (
                "them-1",
                "So if I export a project with three attachments, I only get the first one.",
            ),
            ("you", "And no message at all?"),
            ("them-1", "Nothing. I only noticed because the folder was too small."),
            ("you", "That's the worst kind. It should say so loudly and name the file."),
            ("them-1", "I can send you the sample I used."),
            ("you", "Please do. I'll have a fix out tomorrow and write to you when it's live."),
            (
                "them-1",
                "Great, then I'll try it on the March archive, which is the really big one.",
            ),
        ],
    },
    {
        "title": "Hiring: second conversation with Noor",
        "app": "Google Meet",
        "days": 7,
        "hour": 16,
        "folder": "Hiring",
        "voices": {"them-1": "Noor Haddad"},
        "notes": "very clear about trade-offs\nstart date?",
        "summary": """**In short:** Noor talked through a queue she redesigned at her last job and was open about what went wrong. She can start in March. She asked how decisions get made in a team this small.

**Decisions**
- Noor meets Leo and Ines next week

**Action items**
- [ ] You: send Noor the two dates for next week
- [ ] You: write down how we make decisions, one page

**What stood out**
- She threw away her first design after a week and said why
- She asks good questions about people, not only about code""",
        "lines": [
            (
                "you",
                "Thanks for making the time again. I'd like to hear about something you built that didn't go to plan.",
            ),
            (
                "them-1",
                "Sure. At my last job I redesigned a job queue. The first version was very clever, and nobody could tell what it was doing.",
            ),
            ("you", "How did you find out?"),
            (
                "them-1",
                "The first incident. We looked at it for an hour and couldn't say which job was stuck. So I threw it away and built one you could read with a plain query.",
            ),
            ("you", "I like that. How long had the first one taken?"),
            ("them-1", "A week. It hurt a bit, but a week is cheap."),
            (
                "them-1",
                "Can I ask how you decide things here? In a team this small I imagine it's mostly you.",
            ),
            (
                "you",
                "Less than you'd think, but that's a fair question and I should write it down.",
            ),
            ("them-1", "I could start in March, by the way."),
            ("you", "March would be good. I'd like you to meet Leo and Ines next week."),
        ],
    },
    {
        "title": "Weekly planning",
        "app": "Zoom",
        "days": 9,
        "hour": 10,
        "folder": "Team",
        "voices": {"them-1": LEO, "them-2": INES, "them-3": MAYA},
        "notes": "",
        "summary": """**In short:** The importer is slower than it should be and nobody knows why yet. The old webhook endpoint goes away this month.

**Decisions**
- The old webhook endpoint is switched off on the 18th
- Retries: three tries, then fail loudly

**Action items**
- [x] Leo: measure the importer on the two million row file
- [x] You: warn everyone in the channel before the endpoint goes""",
        "lines": [
            ("them-1", "The importer took fourteen minutes on the big file. It used to be six."),
            ("you", "Do we know since when?"),
            ("them-1", "Not yet. I'll measure it properly today."),
            ("them-3", "And the old webhook endpoint, is anyone still using it?"),
            (
                "you",
                "Two callers, both ours. Let's switch it off on the 18th. I'll warn everybody first.",
            ),
            ("them-2", "What do we do when a delivery fails? Right now it retries forever."),
            ("you", "Three tries, then fail loudly. Forever is not a plan."),
        ],
    },
    {
        "title": "",
        "app": "Zoom",
        "days": 12,
        "hour": 14,
        "folder": None,
        "voices": {"them-1": ""},
        "notes": "",
        "summary": "",
        "lines": [
            ("them-1", "I can hear you now. Sorry about that, it was the other headset."),
            ("you", "No problem. I only have ten minutes, so shall we start with the invoice?"),
            ("them-1", "Yes. The one from October has the wrong address on it."),
            ("you", "I'll have it corrected and sent again today."),
        ],
    },
]

FOLDERS = ["Pilot", "Team", "Hiring"]
WORDS = {
    "cube control": "kubectl",
    "post gress": "Postgres",
    "ghosty": "Ghostty",
    "pria": "Priya",
    "in ease": "Ines",
    "normalise path": "normalize_path",
    "high dash": "HiDash",
    "noor hadad": "Noor Haddad",
    "sea sharp": "C#",
    "jason schema": "JSON Schema",
    "web hook": "webhook",
    "lynn are": "Linear",
    "tomasz": "Tomasz",
}
SNIPPETS = {
    "my address": "Sam Rivera\nLindenweg 14\n10115 Berlin",
    "sign off": "Best,\nSam",
    "bug template": "**What happened**\n\n**What I expected**\n\n**Steps**\n1. ",
}


def when(now: datetime, days: float, hour: int, minute: int) -> datetime:
    day = (now - timedelta(days=days)).replace(hour=hour, minute=minute, second=0, microsecond=0)
    return min(day, now - timedelta(minutes=3))


CUED = """## Goal
The checkout should keep a basket when somebody signs in.

## What I see
It is emptied after the second page, only in Safari.

## Leave alone
The payment form and its tests.

## Done when
The basket is still there after signing in, and there is a test for it."""


def dictations(now: datetime, weeks: int = 9, seed: int = 7) -> list[dict]:
    """Dictations over the last weeks: more on weekdays, few at the weekend, more lately."""

    pick = random.Random(seed)
    made = []
    apps, weights = list(WEIGHTS), list(WEIGHTS.values())
    for back in range(weeks * 7, -1, -1):
        weekday = (now - timedelta(days=back)).weekday()
        busy = (3 if weekday >= 5 else 13) + (weeks * 7 - back) // 9
        for _ in range(max(1, int(pick.gauss(busy, 3)))):
            app = pick.choices(apps, weights)[0]
            text = pick.choice(DICTATIONS[app])
            hour = pick.choice(
                [8, 9, 9, 10, 10, 10, 11, 11, 12, 14, 14, 15, 15, 16, 16, 17, 18, 21]
            )
            at = (now - timedelta(days=back)).replace(
                hour=hour, minute=pick.randrange(60), second=pick.randrange(60)
            )
            if back == 0:  # today, so far: also when it is looked at in the morning
                at = now - timedelta(minutes=pick.randrange(4, 420))
            made.append(
                {
                    "text": text,
                    "app": app,
                    "at": at,
                    "seconds": round(len(text.split()) / pick.uniform(2.1, 2.9), 1),
                    "fixed": pick.random() < 0.06,
                }
            )
    made.append(  # through cue words (cues.py)
        {
            "text": CUED,
            "app": "Ghostty",
            "at": now - timedelta(minutes=55),
            "seconds": 31.0,
            "fixed": False,
        }
    )
    for number, (app, text) in enumerate(MISHEARD):
        at = when(now, 1 + number * 2, 9 + number, 12 + number)
        seconds = round(len(text.split()) / 2.5, 1)
        made.append({"text": text, "app": app, "at": at, "seconds": seconds, "fixed": False})
    return sorted(made, key=lambda row: row["at"])


# What the made-up model writes of the Google Meet call that has no notes yet.
WRITTEN = """## Summary
Ines showed the new onboarding screens. They are to make clear, before anything is pressed, that nothing leaves the computer.

## Decisions
- The first version leaves out the animation and takes two weeks.
- The second screen gets the dark green of the first.

## Action items
- [ ] Ines: change the green on the second screen
- [ ] You: test it again on Tuesday with five new people
"""
