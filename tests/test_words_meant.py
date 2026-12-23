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


# ---- punctuation and bullets said by name --------------------------------------------------------

NOUNS_KEPT = (
    "The Christmas period is always busy.",
    "The onboarding period is too long.",
    "The sprint period ends in March.",
    "It was a difficult period for everyone.",
    "It was an exciting period.",
    "Over a longer period, sales went up.",
    "In the comparable period last year we sold more.",
    "After a reasonable period we can cancel.",
    "Every pay period we check the hours.",
    "We were profitable over the same period and I'd like to keep it that way.",
    "She's here until the end of the transition period and then she's off for three months.",
    "There's a busy period, a difficult period and a very difficult period.",
    "Send the numbers for the holiday period to finance.",
    "There's a big question mark next to the total.",
    "There's still a huge question mark over the date.",
    "The biggest question mark is the budget.",
    "That's one big question mark for the board.",
    "It's a brand new line of products.",
    "Can you add a bullet point about pricing and another bullet point about support?",
    "The second bullet point on slide 4 is wrong, and the last bullet point is missing.",
    "I'd cut each bullet point to one line, and I'd start every bullet point with a verb.",
    "The most important bullet point is retention. My second bullet point is the price.",
    "Bullet point one is fine, but bullet point three needs a source.",
    "The agenda bullet point is empty and the budget bullet point is too long.",
    "Replace the first new bullet with the next bullet.",
)
MARKS_WRITTEN = {
    "Thanks for the update period I'll read it tonight period": (
        "Thanks for the update. I'll read it tonight."
    ),
    "I finished the report period then I sent it": "I finished the report. Then I sent it",
    "We need the rest period": "We need the rest.",
    "The app is free period it costs nothing": "The app is free. It costs nothing",
    "The build failed period can you look": "The build failed. Can you look",
    "Add the test period and then run it": "Add the test. And then run it",
    "Fix the bug period run the tests period": "Fix the bug. Run the tests.",
    "This is good period": "This is good.",
    "That looks really great period ship it": "That looks really great. Ship it",
    "The code for the parser is good period": "The code for the parser is good.",
    "Did you read the report question mark I sent it on Monday": (
        "Did you read the report? I sent it on Monday"
    ),
    "Is this one too big question mark": "Is this one too big?",
    "Is that the biggest question mark": "Is that the biggest?",
    "After the meeting comma in the evening comma we talk": (
        "After the meeting, in the evening, we talk"
    ),
    "Here is the plan colon ship on Friday": "Here is the plan: ship on Friday",
    "Agenda bullet point budget bullet point hiring": "Agenda:\n- Budget\n- Hiring",
    "Here is the plan bullet point ship it bullet point tell Sam": (
        "Here is the plan:\n- Ship it\n- Tell Sam"
    ),
    "Bullet point fix the header, bullet point fix it.": "- Fix the header\n- Fix it",
    "New bullet milk new bullet eggs": "- Milk\n- Eggs",
}


@pytest.mark.parametrize("said", NOUNS_KEPT)
def test_a_noun_is_no_mark_and_no_list(said: str) -> None:
    assert normalize_text(said, **EVERYDAY) == said
    assert normalize_text(said, hesitations=True) == said  # nor in Exact


@pytest.mark.parametrize(("said", "written"), MARKS_WRITTEN.items())
def test_a_mark_said_as_a_command_is_still_written(said: str, written: str) -> None:
    assert normalize_text(said, **EVERYDAY) == written


# ---- a word said twice, in Hindi written in Roman letters ----------------------------------------

DOUBLED_KEPT = (
    "Har user ko do do licence dena hai.",
    "Do do minute ka gap rakho between the retries.",
    "Yaar kabhi kabhi the build fails without any reason.",
    "Ek ek karke sab services restart karo.",
    "Run the migrations ek ek karke, not in parallel.",
    "Dheere dheere the queue drains, so don't restart the worker.",
    "Woh baar baar wahi error deta hai.",
    "Create alag alag tables for each tenant.",
    "Thoda thoda karke migrate karo, ek saath nahi.",
    "Jaldi jaldi review kar do, Priya is waiting.",
    "Saath saath docs bhi update kar dena.",
    "Kya kya change kiya in the last commit?",
    "Please check kaun kaun se tests fail ho rahe hain.",
    "Jo jo log aa rahe hain unko mail bhejo.",
    "Chhota chhota kaam pehle khatam karo.",
    "Bade bade files ko ignore karo.",
    "Maine abhi abhi deploy kiya hai.",
    "Woh ghar ghar jaake bolta hai.",
    "Roz roz yahi problem hoti hai.",
    "Kahin kahin purana naam reh gaya hai.",
    "Sab log apna apna laptop le aana.",
    "Haan haan, main kar dunga.",
    "Nahi nahi, don't delete the staging DB.",
    "Are are, yeh kya ho gaya?",
    "Bhai log log in nahi kar pa rahe.",
    "Teen teen baar try karo, phir batao.",
    "Woh so so hai, ha ha, theek hai.",
    # And in English, to say it louder.
    "It has been a long long time, and it's much much better now.",
)
DOUBLED_TIDIED = {
    "Can you do do the review today?": "Can you do the review today?",
    "The tests are are green.": "The tests are green.",
    "Do do it again.": "Do it again.",
    "Open the the file.": "Open the file.",
    "Kal the the build fail ho gaya.": "Kal the build fail ho gaya.",
    "Check the log log file.": "Check the log file.",
    "The bar bar is hidden.": "The bar is hidden.",
}


@pytest.mark.parametrize("said", DOUBLED_KEPT)
def test_a_word_doubled_on_purpose_stays_doubled(said: str) -> None:
    assert normalize_text(said, **EVERYDAY) == said


@pytest.mark.parametrize(("said", "written"), DOUBLED_TIDIED.items())
def test_a_stumble_in_an_english_sentence_is_said_once(said: str, written: str) -> None:
    assert normalize_text(said, **EVERYDAY) == written
