"""Everyday tidies what was said, and takes out only what was certainly not meant: ordinary
sentences keep every word, and plain fillers, stumbles and spoken marks still go. Every sentence
is invented; both lists were written before the rules were changed."""

import pytest

from talkies.text import normalize_text

EVERYDAY = {"fillers": True, "backtrack": True, "lists": True, "tics": True}

# ---- "like", "you know", "I mean", "yeah" --------------------------------------------------------

TICS_KEPT = (
    # "Like" compares.
    "We need someone like you on the team.",
    "Our plan is like yours.",
    "Please treat them like adults.",
    "Do it like last time.",
    "It was like a dream.",
    "The new page is like the old one.",
    "For a team like ours that's expensive.",
    "He's a bit like his brother.",
    "Like most people, I forgot the password.",
    "But like my manager says, we ship on Friday.",
    "So like last year, we close early.",
    "Write the handler like the other two, with one early return.",
    "It fails like before.",
    "Working with that API is like trying to herd cats.",
    "What was it like for you?",
    "What's the weather like in Lisbon?",
    # "Like" is what somebody said, thought or does.
    "She was like, no way.",
    "I was, like, no thanks.",
    "People you know, like and trust.",
    "Users can follow, like, and share a post.",
    "Like, comment and subscribe.",
    "If you like, we can move it to Friday.",
    # About so much, as "like 500".
    "We need like a week for the migration.",
    "It takes like an hour to build.",
    # "You know" is the verb.
    "Let me know what you know.",
    "Tell them what you know, and I'll do the rest.",
    "That's all you know.",
    "Talk to people you know.",
    "He's better than you know.",
    "I'll let you know, you know I always do.",
    "You know we can't ship without tests.",
    "All that matters is you know the risks.",
    "So you know, the office is closed on Monday.",
    "I know, and you know, that the plan is late.",
    "You know, right?",
    "I think you know, but I'll say it again.",
    # A question, not a statement turned into one.
    "It's not easy, you know?",
    # "Yeah" is the answer.
    "He said yeah to the offer.",
    "I asked twice and she said yeah.",
    "No, yeah, I agree with you.",
    "Is that a yeah or a no?",
    # Never taken out.
    "So basically the hook runs twice.",
    "Actually, let's keep the old name.",
    "The old one is actually faster, so keep it.",
)
TICS_TIDIED = {
    "It was like really slow.": "It was really slow.",
    "It's like super hard to read.": "It's super hard to read.",
    "And like we could move the call.": "And we could move the call.",
    "We can wait, but like, why would we?": "We can wait, but why would we?",
    "So like what do we do now?": "So what do we do now?",
    "It was, like, really hard.": "It was really hard.",
    "I'd do it later, because, like, most people are away.": (
        "I'd do it later, because most people are away."
    ),
    "Like, can you check the logs?": "Can you check the logs?",
    "We need like a better cache.": "We need a better cache.",
    "There's like a delay before it opens.": "There's a delay before it opens.",
    "I was like thinking we could wait.": "I was thinking we could wait.",
    "It's, you know, a bit scary.": "It's a bit scary.",
    "I know you've, you know, been waiting.": "I know you've been waiting.",
    "It's, you know, like, hard to say.": "It's hard to say.",
    "I mean, like, the thing is that nobody asked.": "The thing is that nobody asked.",
    "You know, we should ship it.": "We should ship it.",
    "But you know, it still works.": "But it still works.",
    "It was you know the best demo.": "It was the best demo.",
    "It's hard you know, but we will try.": "It's hard, but we will try.",
    "It's done, you know.": "It's done.",
    "I mean, the thing is, like, too big.": "The thing is too big.",
    "So yeah, that's the plan.": "So, that's the plan.",
    "I think so yeah, ship it.": "I think so, ship it.",
    "We tried it and, yeah, it failed.": "We tried it and it failed.",
}


@pytest.mark.parametrize("said", TICS_KEPT)
def test_a_word_that_carries_meaning_is_no_tic(said: str) -> None:
    assert normalize_text(said, **EVERYDAY) == said


@pytest.mark.parametrize(("said", "written"), TICS_TIDIED.items())
def test_a_plain_filler_still_goes(said: str, written: str) -> None:
    assert normalize_text(said, **EVERYDAY) == written
