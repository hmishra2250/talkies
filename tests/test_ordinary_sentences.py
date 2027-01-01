"""Ordinary sentences that no rule for text may change, in the Everyday mode or in Exact.

Each module has its own tests; this table holds what they do together. Prices, scores, heights,
times and years are here, and the words a developer says for signs ("dash", "slash",
"underscore", "dot") where they are only words. Every sentence is invented. To add one that is
changed wrongly today, put it here with the fix.
"""

from dataclasses import replace

import pytest

from talkies.cleanup import EXACT, CleanupProfile
from talkies.config import Config
from talkies.text import normalize_text, take_submit_command

SAID = """
# Prices.
It costs fourteen ninety nine.
It costs twenty four ninety nine.
It costs fifty dollars.
The budget is fifty thousand dollars.
The ticket was forty euros.
It costs sixty two dollars and fifty cents.
The ticket is twenty dollars.
Tickets are forty five.
I paid sixty two fifty for lunch.
I paid sixty two fifty.
The bill came to thirty eight fifty.
Lunch was twenty three fifty.
Dinner cost nineteen fifty.
# Scores, splits and odds.
It was two nil at half time.
It's a fifty fifty chance.
Seventy thirty split.
We split it sixty forty.
Nine times out of ten it works.
Status is ten out of ten.
Two thirds of them agreed.
They won twenty one fourteen.
We lost thirty one twenty eight.
The final score was twenty one seventeen.
# Heights, sizes and ages.
Her height is five ten.
The height is six two.
The size is ten twelve.
I am five ten.
The width is ten feet.
Windows ten feet high.
She turned forty in May.
She is in her late thirties.
He is two and a half.
The class size is thirty people.
# Times.
Let's meet at ten fifteen.
The flight leaves ten fifteen.
The meeting is at three thirty.
Call me at four thirty.
Come at ten to eight.
Half past eleven is fine.
We met at four oh four.
It takes ten fifteen minutes.
Wait ten minutes and try again.
# Amounts and counting.
There were twenty people in the room.
There were twenty thirty people at least.
About fifteen seventeen people.
Fifteen hundred people came.
I have told you a hundred times.
I'm ninety nine percent sure.
Testing one two three.
Take the exit twenty miles ahead.
We stood in line forty minutes.
In two thousand and eight we moved.
We grew two point five percent.
One of the two tests is failing.
# "Dash".
Make a dash for the door.
He made a mad dash for the train.
Add a dash of salt.
It was a dash dash of salt.
Go make a dash for it.
We dash off a note every Friday.
The project dash which is late dash needs help.
Claude dash can you check this?
Claude dash please run the tests.
Claude dash I need the tests fixed.
Codex dash I want you to stop.
Let's go dash I think this works.
The head of sales dash a great guy.
Java dash a language I like.
Let's find dash a better word.
The runners dash two three times a week.
We saw a double dash near the finish.
# "Slash".
There was a slash in the budget.
They want to slash prices by half.
We should slash costs before June.
Slash and burn is not a strategy.
It's a yes slash no question.
It's an and slash or question.
He slash she can decide.
Check one slash two for me.
We will fix slash replace the door.
Use a slash between the words.
# "Underscore".
I want to underscore the point.
The results underscore the need for care.
Both reports underscore serious risks.
We must underscore safety.
Let me underscore how big this is.
Events underscore risk.
This study will underscore the problem.
I can't underscore enough how important this is.
I cannot underscore enough how important this is.
We didn't underscore security enough.
I'd underscore one thing here.
The data underscore growing demand.
People underscore different things.
Use an underscore in the name.
# "Dot", "colon", "pipe" and cases.
Connect the dots.
She wore a polka dot dress.
He arrived on the dot.
The dot com bubble was wild.
The pipe burst last night.
Lay the pipe head first.
The camel case was heavy.
I prefer camel case names.
Camel case is easier to read.
The convention is camel case everywhere.
The names are all caps and separated by spaces.
# Places that are not addresses.
We met at the cafe in town.
Look at the clock at home.
Our team is at the office.
The mail arrived at noon.
# The key, in passing.
Please do not press enter.
It closes when I press enter.
Add a test for press enter.
Submit on press enter.
"""
SENTENCES = [line for line in SAID.strip().splitlines() if not line.startswith("#")]

EVERYDAY = CleanupProfile.from_config(Config(), "dictation")
PROFILES = {"everyday": EVERYDAY, "exact": replace(EVERYDAY, **EXACT)}


def written(said: str, profile: CleanupProfile) -> str:
    return normalize_text(
        said,
        spoken_commands=profile.spoken_commands,
        fillers=profile.remove_fillers,
        backtrack=profile.backtrack,
        lists=profile.spoken_lists,
        tics=profile.remove_verbal_tics,
        code=profile.spoken_code,
        numbers=profile.spoken_numbers,
        hesitations=profile.hesitations,
    )


@pytest.mark.parametrize("mode", PROFILES)
@pytest.mark.parametrize("said", SENTENCES)
def test_an_ordinary_sentence_stays_as_it_was_said(said: str, mode: str) -> None:
    assert written(said, PROFILES[mode]) == said
    if PROFILES[mode].press_enter_command:
        assert take_submit_command(said) == (said, False)


def test_the_modes_are_as_they_are_shipped() -> None:
    assert len(SENTENCES) >= 60
    assert EVERYDAY.spoken_numbers and not EVERYDAY.spoken_code
    assert PROFILES["exact"].spoken_code and EVERYDAY.press_enter_command
