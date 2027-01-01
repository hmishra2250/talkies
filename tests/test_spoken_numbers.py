"""Numbers left in words, written as digits where a developer reads digits, and only there."""

import pytest

from talkies.spoken_numbers import write_numbers
from talkies.text import normalize_text

WRITTEN = """
The server is on port eighty eighty. -> The server is on port 8080.
Open port eighty eighty. -> Open port 8080.
It listens on port three thousand. -> It listens on port 3000.
Merge PR one zero three. -> Merge PR 103.
Look at issue four hundred and twelve. -> Look at issue 412.
We are on Node twenty two. -> We are on Node 22.
Use version two point one. -> Use version 2.1.
The request took two hundred milliseconds. -> The request took 200 milliseconds.
It returns a four oh four. -> It returns a 404.
Set the timeout to thirty seconds. -> Set the timeout to 30 seconds.
Check line two hundred and forty. -> Check line 240.
Bump it to one point zero point three. -> Bump it to 1.0.3.
Postgres sixteen is out. -> Postgres 16 is out.
Map port fifty four thirty two. -> Map port 5432.
Rebase PR ninety nine and PR one hundred and one. -> Rebase PR 99 and PR 101.
Look at port five five first. -> Look at port 55 first.
Merge PR one one two. -> Merge PR 112.
The API gives a five oh two after a while. -> The API gives a 502 after a while.
We need Node eighteen or later. -> We need Node 18 or later.
Use port three thousand for the web app. -> Use port 3000 for the web app.
It listens on port fifty four thirty two. -> It listens on port 5432.
Upgrade to Python three point twelve. -> Upgrade to Python 3.12.
Upgrade it to three point twelve. -> Upgrade it to 3.12.
We are on version two point fourteen point three. -> We are on version 2.14.3.
Try it with GPT five point two. -> Try it with GPT 5.2.
Can it run on the RTX fifty ninety? -> Can it run on the RTX 5090?
The request returns a four oh four. -> The request returns a 404.
It fails with status five hundred. -> It fails with status 500.
It returns a status code of five oh three. -> It returns a status code of 503.
Set the timeout to two hundred milliseconds. -> Set the timeout to 200 milliseconds.
The file is one hundred and twenty-eight megabytes. -> The file is 128 megabytes.
Give it sixteen gigabytes of memory. -> Give it 16 gigabytes of memory.
Look at line two hundred and forty. -> Look at line 240.
Look at lines forty to sixty. -> Look at lines 40 to 60.
Fix issue eleven eighty two first. -> Fix issue 1182 first.
Review pull request forty-seven. -> Review pull request 47.
Set the batch size to sixty four and run it again. -> Set the batch size to 64 and run it again.
It has a context of two hundred thousand tokens. -> It has a context of 200,000 tokens.
Cut the padding to twelve pixels. -> Cut the padding to 12 pixels.
Raise the timeout to thirty seconds. -> Raise the timeout to 30 seconds.
Use Node twenty two. -> Use Node 22.
Make it ten or twenty pixels wide. -> Make it 10 or 20 pixels wide.
Run the app on localhost eighty eighty. -> Run the app on localhost 8080.
npm start --port eighty eighty -> npm start --port 8080
Set max retries to twelve. -> Set max retries to 12.
It uses SHA two fifty six. -> It uses SHA 256.
A twelve hundred pixel column. -> A 1200 pixel column.
The exit code is one twenty seven. -> The exit code is 127.
Use Ubuntu twenty four point oh four. -> Use Ubuntu 24.04.
The server is still on eighty eighty. -> The server is still on 8080.
Stop the thing on fifty four thirty two if it runs. -> Stop the thing on 5432 if it runs.
Merge the one two three PR. -> Merge the 123 PR.
I have a Radeon fifty two hundred here. -> I have a Radeon 5200 here.
The card is a fifty two hundred. -> The card is a 5200.
It gives me a four oh four when I reload. -> It gives me a 404 when I reload.
The book is called nineteen eighty four. -> The book is called 1984.
Play it in ten eighty. -> Play it in 1080.
Put it back on twenty twenty six. -> Put it back on 2026.
It was nineteen fifty. -> It was 1950.
The total for twenty twenty six is high. -> The total for 2026 is high.
Close the ticket from twenty twenty six. -> Close the ticket from 2026.
Ticket eighteen fifty is done. -> Ticket 1850 is done.
We are back up to twenty twenty six. -> We are back up to 2026.
It moves fifteen fifty-five tons per hour. -> It moves 1555 tons per hour.
They live at thirteen seventy three Maple Street. -> They live at 1373 Maple Street.
The house was built in seventeen seventy six. -> The house was built in 1776.
They won the cup in twenty fourteen. -> They won the cup in 2014.
The firm was founded eighteen sixty five. -> The firm was founded 1865.
Set the width to ten eighty. -> Set the width to 1080.
Set the width to ten twenty four. -> Set the width to 1024.
Set the height to two fifty. -> Set the height to 250.
The height is ten eighty. -> The height is 1080.
It is still on fifty one seventy three. -> It is still on 5173.
"""

LEFT = """
There were twenty people in the room.
I have told you a hundred times.
She is in her late thirties.
Wait ten minutes and try again.
One of the two tests is failing.
Two and a half gigabytes is a lot.
I read twenty five pages of it.
We met at four oh four.
The meeting is at three thirty.
Line ten people up along the wall.
The issue is twenty of them never replied.
I used Python twenty times before.
She turned forty in May.
It costs fifty dollars.
He has two point five children on average.
We have three or four options.
Put the limit to twenty people.
A hundred and one ways to fail.
The next twenty are easy.
There are fifty windows in that house.
Windows ten feet high.
In two thousand and eight we moved.
Give me a hundred megabytes.
Come at ten to eight.
Fifty fifty is fair.
I'm ninety nine percent sure.
The point is one of us has to go.
That is the first two hundred pages.
There were twenty thirty people at least.
It takes ten fifteen minutes.
Call me at four thirty.
Testing one two three.
It is five oh three already.
Fifteen hundred people came.
The Smiths fifteen hundred times over.
He ran the fifteen hundred metres.
Two threads share one lock.
We use a four byte header.
It took three epochs.
It was seventeen seventeen pounds.
It costs fourteen ninety nine.
About fifteen seventeen people.
There were twenty twenty six people.
The answer is point five.
Hundred percent.
One hundred and one hundred.
Forty hundred twenty.
We scored twenty one seventeen on Sunday.
We beat them twenty one fourteen Saturday.
We won twenty fourteen.
It was sixty two fifty plus tax.
Lunch was twenty fifty.
The ticket was eighteen fifty.
The fee is twenty fifty.
The total comes to nineteen fifty.
We were up twenty eighteen.
We were down twenty fourteen.
It costs sixty two fifty dollars.
The repair was fifteen twenty six dollars.
I paid sixty two fifty John owes me half.
They won twenty one fourteen Arsenal were poor.
"""

# Beside a label, and still words.
DEVELOPER = """
Go through the issues one by one.
Use the Postgres one, not the MySQL one.
The Python one is slower.
I prefer the Windows one.
Try the GPT one first.
The other port, the one in the config, is taken.
Fix the lines one at a time.
Open the ports one after another.
Move the build one folder up.
Give the release two weeks.
Fix the errors two at a time.
Is there an issue one could raise here?
The React one and the Vue one should match.
Check the versions one by one and tell me.
We have issues ten times a day.
In Rust ten lines do the same.
On the pixel ten of them failed.
Add to the build ten more checks.
Of the two versions one is broken.
The exit code one gets depends on the shell.
I want the limit to one side.
Take the first ten and the last twenty.
Split it into twenty five smaller files.
Run it twenty or thirty times.
Between ten and twenty users see it.
Ask the model ten questions.
We are at version two of the plan, more or less.
In the last version ten people helped.
Each line one word.
Restart Redis one more time.
Restart node two times.
That gives Claude ten minutes to answer.
Send Claude two files.
Give Gemini twenty examples.
With Claude one of the tests is flaky.
Is it Claude one uses for this?
Tell Claude ten things to check.
Show Whisper thirty seconds of silence.
The version twenty people asked for.
On Android twenty percent of users see it.
The status one sees is wrong.
Set the size to one that fits.
Change the limit to one per user.
Set the delay to two or three.
Raise the count to one hundred percent.
I need the maximum of two values.
Take the minimum of ten and twenty.
Keep the size of one row.
It is the length of two words.
At line one I expected a comment.
The macOS one crashes, the Linux one does not.
He opened issue after issue, twenty in all.
It uses two threads and one lock.
We went from one to ten thousand users.
There are two hundred and fifty tests.
Sixty four is a power of two.
Ask Claude forty different ways.
I need one one line of code.
Close the issues one by one.
Check the ports one by one.
Review the versions two at a time.
Restart the pods three at a time.
The PR one of us opened is stale.
That PR has two reviewers and three comments.
Is this the version one would expect?
We have one port open and two closed.
Port one of the services to Go.
Port ten functions to Rust this week.
Version two files and leave the rest.
Model one user first, then the team.
The model two teams rely on is slow.
Give the ticket one more day.
Move the issue one column to the right.
Pull requests one after the other.
Give each port one owner.
Try the Python one first.
Use the Redis one, not the Kafka one.
The Node one is broken.
The GPT one was better.
Step one is done, so do step two.
Send it to one or two people.
Twenty or thirty files changed.
It took five to ten seconds.
Nine times out of ten it works.
It is one hundred percent my fault.
One zero is missing from that total.
The first ten lines are fine.
I said that a hundred times.
Line one of them up for review.
Line two people up for the call.
Page one of the engineers.
Issue two refunds today.
Branch one more time from main.
We tested the build ten times.
Add a comment on the PR one minute before you merge.
In the Docker one, two services fail.
Tell Claude one thing at a time.
Allow four four gigabytes.
Give me just one one line per file.
We saw five hundred errors overnight.
It took two hundred responses to see it.
We split it sixty forty.
The line eleven or twelve people stood in.
"""


@pytest.mark.parametrize("line", WRITTEN.strip().splitlines())
def test_a_developers_number_is_written_as_digits(line: str) -> None:
    said, written = line.split(" -> ")
    assert write_numbers(said) == written


@pytest.mark.parametrize("said", (LEFT.strip() + DEVELOPER.rstrip()).splitlines())
def test_other_numbers_stay_as_they_were_said(said: str) -> None:
    assert write_numbers(said) == said


def test_what_is_digits_already_is_left(tmp_path) -> None:
    for text in ("Use port 3000, or 3001.", "Python 3.12 and 2 threads", "", "No numbers here."):
        assert write_numbers(text) == text


def test_with_the_rest_of_the_cleanup() -> None:
    said = "npm start dash dash port eighty eighty comma then use GPT five point two period"
    assert normalize_text(said, code=True, numbers=True, vocabulary=["GPT"]) == (
        "npm start --port 8080, then use GPT 5.2."
    )
    assert "eighty eighty" in normalize_text("use port eighty eighty")
    # Across a line break or a full stop nothing is joined.
    assert write_numbers("Use the port. Eighty eighty is taken.\nTwenty bytes") == (
        "Use the port. 8080 is taken.\n20 bytes"
    )
