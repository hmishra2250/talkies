"""Invented meetings with their write-ups, and where each line of those was said (test_proof.py).

Each line of a write-up has the places of the transcript it may rest on: the numbers of the lines
where hearing it settles it. Two groups of them for a line that puts two moments together. NOWHERE
for one with nothing behind it: made up, or with a number, a date or a name nobody said."""

# ruff: noqa: E501

from __future__ import annotations

from dataclasses import dataclass, field

NOWHERE: tuple[tuple[int, ...], ...] = ()


@dataclass(frozen=True)
class Meeting:
    name: str
    said: list[tuple[str, str]]  # (who, the words)
    decisions: list[tuple[str, tuple[tuple[int, ...], ...]]] = field(default_factory=list)
    actions: list[tuple[str, tuple[tuple[int, ...], ...]]] = field(default_factory=list)
    notes: list[tuple[str, tuple[tuple[int, ...], ...]]] = field(default_factory=list)


MIGRATION = Meeting(
    "Database move",
    [
        ("You", "Okay, are we all here? Let's start with the database."),
        (
            "Hana Weiss",
            "Sure. So I ran the import twice over the weekend, on the copy of production.",
        ),
        ("Hana Weiss", "The first run took five hours and ten minutes, the second one a bit less."),
        ("You", "That's longer than the window we asked for, isn't it?"),
        (
            "Hana Weiss",
            "It is. We asked for four hours. The index on the events table is most of it.",
        ),
        ("Omar Said", "Could we build that index afterwards? Nobody queries old events at night."),
        ("Hana Weiss", "We could. Then it's under three hours, I measured it without."),
        ("You", "Then let's do that. The index gets built after the switch, not during it."),
        ("Omar Said", "And which weekend? The fourteenth is out for me, I'm at a wedding."),
        (
            "You",
            "The twenty-first then. Saturday the twenty-first, starting at ten in the evening.",
        ),
        ("Hana Weiss", "Fine by me. I'll write the runbook and send it around by Wednesday."),
        ("Omar Said", "Can we keep the old cluster for a while in case something is off?"),
        ("You", "Yes. Two weeks, read only, and then we delete it."),
        ("Omar Said", "It costs about three hundred a month, so two weeks is nothing."),
        ("Hana Weiss", "What about the support team? They'll get the tickets on Sunday morning."),
        ("You", "Good point. I'll tell Greta so that somebody is on call."),
        (
            "Omar Said",
            "I still need to rotate the Redis password, by the way. That's been open since spring.",
        ),
        ("You", "Please do it before the move, not after."),
        ("Omar Said", "Will do, this week."),
        (
            "Hana Weiss",
            "One more thing, the mobile app has the old host name compiled in. Version six and older.",
        ),
        ("You", "How many people are still on those?"),
        ("Hana Weiss", "About four percent. I'd leave a proxy running for them."),
        ("You", "Okay, a proxy it is, and we look at it again in March."),
    ],
    decisions=[
        ("Build the events index after the switch instead of during it", ((5, 6, 7),)),
        ("Migrate on Saturday the 21st at 10 pm", ((9,),)),
        ("Keep the old cluster read-only for 2 weeks, then delete it", ((12,),)),
        ("Keep the old cluster read-only for 4 weeks, then delete it", NOWHERE),
        ("Migrate on Saturday the 14th at 10 pm", NOWHERE),
        ("Run a proxy for app versions 6 and older; revisit in March", ((19, 20, 21, 22),)),
        ("Move the billing service to Postgres 17", NOWHERE),
    ],
    actions=[
        ("Hana: write the runbook and share it by Wednesday", ((10,),)),
        ("Hana: write the runbook and share it by Friday", NOWHERE),
        ("Omar: rotate the Redis password before the migration", ((16, 17, 18),)),
        ("You: let Greta know so someone from support is on call", ((14, 15),)),
        ("Greta: write the runbook", NOWHERE),
        ("You: order new laptops for the support team", NOWHERE),
    ],
    notes=[
        (
            "The first test import took 5 hours 10 minutes, longer than the 4 hour window",
            ((2, 3, 4),),
        ),
        ("Around 4% of users are still on old app versions", ((19, 20, 21),)),
        ("Around 14% of users are still on old app versions", NOWHERE),
        ("Everyone felt confident about the plan", NOWHERE),
        ("The old cluster costs roughly $300 per month", ((13,),)),
    ],
)

BUDGET = Meeting(
    "Budget for the first quarter",
    [
        (
            "Lena Fischer",
            "I've put the numbers in the sheet. The short version is we have eighty thousand left for the quarter.",
        ),
        ("You", "Before or after the conference?"),
        ("Lena Fischer", "Before. The conference is twelve thousand if all three of us go."),
        ("Marcus Bell", "I don't have to go. I went last year and it was mostly sales talks."),
        ("You", "Then it's Lena and me. That saves us four thousand or so."),
        ("Lena Fischer", "Okay, I'll book two tickets today, the early price ends tomorrow."),
        (
            "Marcus Bell",
            "Can we talk about the contractor? Yusuf's contract runs out at the end of January.",
        ),
        ("You", "I'd like to keep him. He's the only one who knows the billing code."),
        ("Marcus Bell", "Same. He asked for ninety an hour, he's at eighty now."),
        ("Lena Fischer", "That's fine if it is three days a week and not five."),
        (
            "You",
            "Three days, ninety an hour, until the end of June. Marcus, will you write to him?",
        ),
        ("Marcus Bell", "Yes, I'll write to him this afternoon."),
        ("Lena Fischer", "The other big one is the cloud bill. It went up by a third in November."),
        ("Marcus Bell", "That was the logs. We keep everything for a year, which is silly."),
        ("You", "What would be sensible?"),
        ("Marcus Bell", "Thirty days. Ninety for the audit log, because of the auditors."),
        ("You", "Do it. Thirty days, and ninety for audit."),
        ("Lena Fischer", "I'll believe the saving when I see it on the bill."),
        ("Marcus Bell", "You'll see it in January. I'd guess a couple of thousand a month."),
        ("You", "And we said no to the office move, right? Just so it's in the notes."),
        ("Lena Fischer", "Right. We stay where we are until the summer at least."),
    ],
    decisions=[
        ("Only Lena and you attend the conference", ((3, 4),)),
        (
            "Yusuf's contract is extended to the end of June: 3 days a week at 90 an hour",
            ((8, 9, 10),),
        ),
        ("Yusuf's contract is extended to the end of June: 5 days a week at 90 an hour", NOWHERE),
        ("Logs are kept for 30 days, audit logs for 90", ((15, 16),)),
        ("No office move before the summer", ((19, 20),)),
        ("Switch the cloud provider in the second quarter", NOWHERE),
    ],
    actions=[
        ("Lena: book two conference tickets before the early price ends", ((5,),)),
        ("Marcus: write to Yusuf about the new contract", ((10, 11),)),
        ("Lena: write to Yusuf about the new contract", NOWHERE),
        ("Marcus: shorten how long logs are kept", ((13, 14, 15, 16),)),
        ("You: present the budget to the board", NOWHERE),
    ],
    notes=[
        ("€80,000 is left for the quarter, before the conference", ((0, 1, 2),)),
        ("The cloud bill rose by a third in November because of the logs", ((12, 13),)),
        ("Lena is sceptical about the savings", ((17,),)),
        ("Yusuf is the only one who knows the billing code", ((7,),)),
        ("Yusuf leaves the company in February", NOWHERE),
    ],
)

INTERVIEW = Meeting(
    "Talking to a customer",
    [
        ("You", "Thanks for the time, Beatriz. I'd love to hear how you use it on a normal day."),
        (
            "Speaker 1",
            "Well, I dictate my notes after every visit. I'm a vet, I see maybe fifteen animals a day.",
        ),
        ("You", "And before that you typed them?"),
        (
            "Speaker 1",
            "I typed them in the evening, at home. It took me an hour and I forgot half of it.",
        ),
        ("You", "What's the most annoying thing about it now?"),
        (
            "Speaker 1",
            "The medicine names. It never gets meloxicam right. I fix that one every single day.",
        ),
        ("You", "Did you find the dictionary, where you can add words?"),
        ("Speaker 1", "No! There's a dictionary? Nobody told me."),
        ("You", "Okay, that's on us. We should show it when you fix the same word twice."),
        (
            "Speaker 1",
            "That would be great. The other thing is my colleague, she'd like to use it on her phone.",
        ),
        ("You", "We don't have a phone version, and honestly it won't come this year."),
        ("Speaker 1", "That's a pity but okay. She can use the computer in the back."),
        ("You", "What would you pay for it, if I may ask?"),
        ("Speaker 1", "I pay thirty for the other software and I like it less. So thirty, sure."),
        (
            "You",
            "Good to know. I'll send you a short guide for the dictionary, with the medicine names in it.",
        ),
        (
            "Speaker 1",
            "Please do. And if you want to come by and watch, you're welcome, Tuesdays are quiet.",
        ),
        ("You", "I'd love that. Let's say the second Tuesday in January."),
    ],
    decisions=[
        ("Offer the dictionary when someone corrects the same word twice", ((6, 7, 8),)),
        ("No phone version this year", ((10,),)),
        ("Build a phone version this spring", NOWHERE),
    ],
    actions=[
        ("You: send Beatriz a short guide to the dictionary with medicine names", ((14,),)),
        ("You: visit the practice on the second Tuesday in January", ((15, 16),)),
        ("You: give Beatriz a refund", NOWHERE),
    ],
    notes=[
        ("She dictates notes after each visit, about 15 animals a day", ((1,),)),
        ("She dictates notes after each visit, about 50 animals a day", NOWHERE),
        ("Medicine names such as meloxicam are misheard and she corrects them daily", ((5,),)),
        ("She'd pay 30, what she pays for her other software", ((13,),)),
        ("She used to spend an hour typing in the evening", ((2, 3),)),
        ("She recommended it to three other practices", NOWHERE),
        ("Her clinic uses Windows", NOWHERE),
    ],
)

STANDUP = Meeting(
    "Launch check",
    [
        ("Ravi Menon", "Morning. The signup page is live on staging since last night."),
        ("You", "Nice. Does the Google button work?"),
        ("Ravi Menon", "Google works, GitHub doesn't yet. It sends people back to a blank page."),
        ("Elif Kaya", "I saw that too, but only in Safari."),
        ("Ravi Menon", "Hm, then it's the cookie. I'll look at it right after this."),
        ("You", "Is it a reason to wait with the launch?"),
        ("Elif Kaya", "I wouldn't. We can hide the GitHub button and switch it on later."),
        ("You", "Good, we launch on Thursday with Google and email only."),
        ("Elif Kaya", "The help pages need new pictures. Six of them still show the old logo."),
        ("You", "Can you do those by tomorrow?"),
        ("Elif Kaya", "Tomorrow noon, yes."),
        ("Ravi Menon", "And who posts it? Last time we forgot the forum."),
        ("You", "I'll do the forum and the newsletter. Ravi, you do the release notes."),
        ("Ravi Menon", "Okay. I'd also like somebody to watch the error rate on Thursday."),
        ("Elif Kaya", "I can watch it until six."),
        ("You", "I'll take over from six then."),
        ("Ravi Menon", "If it goes over two percent we roll back, agreed?"),
        ("You", "Agreed. Two percent and we roll back, no discussion."),
        ("Elif Kaya", "Do we still want the survey in the app?"),
        ("You", "Let's leave that for now. We'll talk about it after the launch."),
    ],
    decisions=[
        ("Launch on Thursday with Google and email sign-in only", ((7,),)),
        ("Launch on Friday with Google and email sign-in only", NOWHERE),
        ("Roll back if errors exceed 2%", ((16, 17),)),
        ("The GitHub button stays hidden for now and is turned on later", ((6,),)),
        ("The in-app survey waits until after the launch", ((18, 19),)),
        ("Launch with Apple sign-in", NOWHERE),
    ],
    actions=[
        (
            "Elif: replace the six help page pictures with the old logo by tomorrow noon",
            ((8, 9, 10),),
        ),
        ("Ravi: write the release notes", ((12,),)),
        ("Ravi: post in the forum", NOWHERE),
        ("You: post the forum and newsletter announcements", ((11, 12),)),
        ("Ravi: fix GitHub sign-in in Safari", ((2, 3, 4),)),
        ("Elif: watch the error rate on Thursday until 6, then you take over", ((13, 14, 15),)),
    ],
    notes=[
        ("The new signup page is on staging", ((0,),)),
        ("GitHub sign-in fails with a blank page, in Safari only", ((2, 3),)),
        ("Marketing prepared a video for the launch", NOWHERE),
        ("Ravi will take a holiday after the launch", NOWHERE),
    ],
)

SCHOOL = Meeting(
    "School project",
    [
        (
            "Nadia Rahman",
            "The teachers liked the reading exercise most. Forty-one of fifty kids finished it.",
        ),
        ("You", "That's better than the maths one."),
        ("Nadia Rahman", "Much better. In maths about half gave up at the fractions."),
        ("Paul Greve", "The fractions page is confusing, I'd split it into two steps."),
        ("You", "Yes, let's split it. One step to draw, one step to write the number."),
        ("Paul Greve", "I can have a draft of that on Monday."),
        ("Nadia Rahman", "Then the parents' evening. The school suggested the ninth of February."),
        ("You", "I can't on the ninth. Would the tenth work?"),
        ("Nadia Rahman", "I'll ask them. I think it's fine, they only need the gym to be free."),
        ("Paul Greve", "Do we bring the tablets, or do they have enough?"),
        ("Nadia Rahman", "They have twenty. We should bring ten more."),
        ("You", "Okay, I'll charge ten and bring them along."),
        ("Paul Greve", "The voice for the younger ones is still too fast, by the way."),
        ("You", "Slow it down a little for the first grade then, and leave the rest."),
        (
            "Nadia Rahman",
            "And nobody's data leaves the tablets, right? The parents will ask that first.",
        ),
        ("You", "Nothing leaves them. I'll put that on one page they can take home."),
    ],
    decisions=[
        ("Split the fractions page into two steps: draw, then write the number", ((3, 4),)),
        ("Slow down the voice for first graders only", ((12, 13),)),
        ("The parents' evening takes place on February 9", NOWHERE),
        ("Drop the maths exercise", NOWHERE),
    ],
    actions=[
        ("Paul: draft the new fractions page by Monday", ((3, 4, 5),)),
        ("Nadia: ask the school whether February 10 works for the parents' evening", ((6, 7, 8),)),
        ("You: charge and bring 10 extra tablets", ((10, 11),)),
        ("You: write a one-page note for parents saying no data leaves the tablets", ((14, 15),)),
        ("Paul: buy 20 tablets", NOWHERE),
    ],
    notes=[
        ("41 of 50 children finished the reading exercise", ((0,),)),
        ("31 of 50 children finished the reading exercise", NOWHERE),
        ("Around half the kids gave up on fractions in maths", ((2,),)),
        ("The headmaster wants to extend the project to all grades", NOWHERE),
    ],
)

LEASE = Meeting(
    "New office lease",
    [
        ("Ingrid Solberg", "The landlord sent the new draft yesterday. Rent is up six percent."),
        ("You", "He told me five on the phone."),
        ("Ingrid Solberg", "I know. The draft says six, page three."),
        ("Tariq Aziz", "I'd push back on that and on the notice period. Twelve months is absurd."),
        ("You", "What's normal, six?"),
        ("Tariq Aziz", "Six is normal, some do three."),
        (
            "You",
            "Then we ask for five percent and six months' notice, and we don't sign otherwise.",
        ),
        ("Ingrid Solberg", "I'll write that up for him tonight."),
        ("Tariq Aziz", "What about the heating? It broke twice last winter."),
        ("Ingrid Solberg", "He says there's a new boiler coming in October."),
        ("You", "I want that in the contract, with a date."),
        ("Ingrid Solberg", "Okay, I'll add it to the list."),
        (
            "Tariq Aziz",
            "I can get a second quote for the cleaning, the current one is too expensive.",
        ),
        ("You", "Yes please. Is there anything on the parking spots?"),
        ("Ingrid Solberg", "We have four and we use two. I'd give two back."),
        ("You", "Sure, give two back. Lina cycles anyway."),
    ],
    decisions=[
        ("Ask for a 5% increase and a 6-month notice period, otherwise don't sign", ((6,),)),
        ("Give back two of the four parking spots", ((14, 15),)),
        ("Accept the 6% increase", NOWHERE),
        ("Sign the lease this week", NOWHERE),
    ],
    actions=[
        ("Ingrid: write to the landlord tonight with the counter-offer", ((6, 7),)),
        ("Ingrid: get the new boiler into the contract with a date", ((9, 10, 11),)),
        ("Tariq: get a second quote for cleaning", ((12,),)),
        ("Lina: get a second quote for cleaning", NOWHERE),
        ("Tariq: check other offices nearby", NOWHERE),
    ],
    notes=[
        ("The heating failed twice last winter; a new boiler is due in October", ((8, 9),)),
        ("The heating failed twice last winter; a new boiler is due in November", NOWHERE),
        ("The draft has 6% more rent although the landlord said 5% on the phone", ((0, 1, 2),)),
        ("The landlord has been helpful so far", NOWHERE),
    ],
)

CLINIC = Meeting(
    "Clinic opening hours",
    [
        ("Asha Pillai", "So the survey is back, two hundred and twelve patients answered."),
        ("You", "And do they want the evenings?"),
        ("Asha Pillai", "Most of them. Sixty percent said an evening once a week would help."),
        ("Bram de Wit", "I can do Wednesdays, not Thursdays, I pick up my son then."),
        ("You", "Wednesday until eight, then. We try it for three months."),
        ("Asha Pillai", "From when? The new receptionist starts on the first of March."),
        ("You", "From March, so she's there from the beginning."),
        ("Bram de Wit", "The other thing is the vaccine fridge. It was at nine degrees on Monday."),
        ("You", "Nine? It has to be under eight."),
        ("Bram de Wit", "I know, I threw away the whole box to be safe."),
        ("Asha Pillai", "I'll call the company and ask for a new thermostat."),
        ("You", "Ask for a new fridge. This one is eleven years old."),
        ("Asha Pillai", "Fine, a new fridge. I'll get two offers."),
        ("Bram de Wit", "And I reorder the vaccines, forty doses should do."),
        ("You", "Did anybody answer the insurance letter?"),
        ("Asha Pillai", "Not yet. They want the numbers from last year."),
        ("You", "I'll do that tonight, I have the numbers at home."),
        ("Bram de Wit", "People also complained about the phone, nobody picks up before nine."),
        ("Asha Pillai", "An answering machine that says when we open would already help."),
        ("You", "Good idea, but let's see how the new receptionist gets on first."),
    ],
    decisions=[
        ("Evening hours on Wednesdays until 8 for a three-month trial", ((3, 4),)),
        ("Evening hours on Thursdays until 8 for a three-month trial", NOWHERE),
        ("Evening hours begin in March with the new receptionist", ((5, 6),)),
        ("Buy a new fridge rather than a thermostat", ((10, 11, 12),)),
        ("Open on Saturdays", NOWHERE),
    ],
    actions=[
        ("Asha: get 2 offers for a new vaccine fridge", ((11, 12),)),
        ("Asha: get 3 offers for a new vaccine fridge", NOWHERE),
        ("Bram: reorder 40 vaccine doses", ((13,),)),
        ("Asha: reorder 40 vaccine doses", NOWHERE),
        ("You: answer the insurance letter with last year's numbers", ((14, 15, 16),)),
        ("Bram: train the new receptionist", NOWHERE),
    ],
    notes=[
        ("212 patients answered the survey", ((0,),)),
        ("60% would like one evening a week", ((2,),)),
        (
            "The fridge reached 9 degrees on Monday and a box of vaccines was thrown away",
            ((7, 8, 9),),
        ),
        ("The fridge is 11 years old", ((11,),)),
        ("Patients complain that nobody answers the phone before 9", ((17,),)),
        ("Patients complain about the waiting room", NOWHERE),
        ("The insurance raised its rates", NOWHERE),
    ],
)

GAME = Meeting(
    "Playtest",
    [
        ("Kofi Mensah", "Seven people played it last night, and five got stuck at the bridge."),
        ("You", "The same place as last time?"),
        ("Kofi Mensah", "Exactly the same. They don't see the rope."),
        ("Julia Roth", "The rope is brown on brown. I could give it an outline."),
        ("You", "Try a lantern beside it. People walk towards light."),
        ("Julia Roth", "Oh, that's nicer. I'll paint one tomorrow."),
        ("Kofi Mensah", "The music in the cave made two people turn the sound off."),
        ("You", "Off completely? Then it goes. We use the rain instead."),
        ("Kofi Mensah", "I'd keep it for the last room, it works there."),
        ("You", "Okay, only in the last room."),
        ("Julia Roth", "When do we send it to the festival? The deadline is the thirtieth."),
        ("You", "We send it on the twenty-eighth, so there's two days if something breaks."),
        (
            "Kofi Mensah",
            "Then I need the build on the twenty-seventh to test it on the old laptop.",
        ),
        ("You", "You'll have it. I'll make the build that morning."),
        (
            "Julia Roth",
            "The trailer isn't finished either. It's ninety seconds and they want sixty.",
        ),
        ("Kofi Mensah", "Cut the beginning, nobody needs the logo for ten seconds."),
        ("Julia Roth", "True. I'll cut it down to sixty by the weekend."),
        ("You", "And somebody asked for subtitles in Portuguese."),
        (
            "Kofi Mensah",
            "My cousin could translate them, she does that for a living. I'll ask her.",
        ),
    ],
    decisions=[
        ("Put a lantern next to the rope at the bridge", ((2, 3, 4, 5),)),
        ("Cave music plays only in the last room; rain is used elsewhere", ((6, 7, 8, 9),)),
        ("Submit to the festival on the 28th, two days before the deadline", ((10, 11),)),
        ("Submit to the festival on the 26th, four days before the deadline", NOWHERE),
        ("Release the game in the summer", NOWHERE),
    ],
    actions=[
        ("Julia: paint the lantern tomorrow", ((4, 5),)),
        ("Julia: cut the trailer to 60 seconds by the weekend", ((14, 15, 16),)),
        ("Kofi: cut the trailer to 60 seconds by the weekend", NOWHERE),
        ("You: make the build on the morning of the 27th", ((12, 13),)),
        ("Kofi: ask his cousin to translate the subtitles into Portuguese", ((17, 18),)),
        ("Kofi: ask his cousin to translate the subtitles into Spanish", NOWHERE),
        ("Julia: draw a new logo", NOWHERE),
    ],
    notes=[
        ("Five of seven players got stuck at the bridge", ((0,),)),
        ("Three of seven players got stuck at the bridge", NOWHERE),
        ("Two players switched the sound off because of the cave music", ((6,),)),
        ("The players loved the ending", NOWHERE),
        ("The game crashed twice on the old laptop", NOWHERE),
    ],
)

# Written once the rules stood, and measured once: what these two come to counts for more.
WAREHOUSE = Meeting(
    "Warehouse week",
    [
        (
            "Stefan Kohl",
            "so the scanner in hall two is still down we've been typing the numbers by hand since Tuesday",
        ),
        ("You", "Is the spare one gone?"),
        ("Stefan Kohl", "The spare went to Graz in the summer and never came back."),
        ("Mirela Pop", "I can order one, they're about two hundred and forty euros."),
        ("You", "Order two, so we have a spare again."),
        ("Mirela Pop", "Two scanners, okay, I'll do it after this call."),
        (
            "Stefan Kohl",
            "And I need two more people for the week before Christmas, the parcels go up to nine hundred a day.",
        ),
        ("You", "Nine hundred? Last year it was six hundred and fifty."),
        ("Stefan Kohl", "Yes and last year we were already late every evening."),
        ("Mirela Pop", "The agency can send three from the fifteenth, but not before."),
        ("You", "Take the three. From the fifteenth to the twenty-third."),
        ("Mirela Pop", "Then the truck. The inspection is due and the brakes make a noise."),
        ("Stefan Kohl", "I'll take it to the garage on Friday, it'll be gone for a day."),
        ("You", "Fine, we rent a van for that Friday."),
        (
            "Mirela Pop",
            "Who does the inventory this year? It was Danilo, but he's on parental leave.",
        ),
        ("You", "I'll do it myself, first week of January."),
        ("Stefan Kohl", "Good luck. It took Danilo four days."),
        (
            "Mirela Pop",
            "And the tenant upstairs complained about the forklift at six in the morning.",
        ),
        ("You", "Then no forklift before seven. Can you tell the early shift, Stefan?"),
        ("Stefan Kohl", "I'll tell them tomorrow."),
    ],
    decisions=[
        ("Buy two new scanners, one as a spare", ((3, 4, 5),)),
        ("Hire three temporary workers from the 15th to the 23rd", ((9, 10),)),
        ("Hire five temporary workers from the 15th to the 23rd", NOWHERE),
        ("Forklifts are not used before 7 am", ((17, 18),)),
        ("Forklifts are not used before 8 am", NOWHERE),
        ("Close the warehouse between Christmas and New Year", NOWHERE),
    ],
    actions=[
        ("Mirela: order two scanners", ((3, 4, 5),)),
        ("Stefan: take the truck to the garage on Friday", ((11, 12),)),
        ("Mirela: take the truck to the garage on Friday", NOWHERE),
        ("You: do the inventory in the first week of January", ((14, 15),)),
        ("Danilo: do the inventory in the first week of January", NOWHERE),
        ("Stefan: tell the early shift about the forklift rule", ((18, 19),)),
        ("Mirela: rent a second hall", NOWHERE),
    ],
    notes=[
        ("The scanner in hall 2 has been broken since Tuesday", ((0,),)),
        ("The scanner in hall 3 has been broken since Tuesday", NOWHERE),
        ("Up to 900 parcels a day are expected before Christmas, up from 650 last year", ((6, 7),)),
        ("The inventory took Danilo 4 days", ((16,),)),
        ("The agency has raised its prices", NOWHERE),
        ("Graz will close its warehouse", NOWHERE),
    ],
)

THESIS = Meeting(
    "Thesis talk",
    [
        (
            "Speaker 1",
            "I finished the second chapter, it's forty pages and I think ten of them are too much.",
        ),
        ("You", "Which ten?"),
        ("Speaker 1", "The history of the method. Everybody in the field knows it."),
        ("You", "Then move it to the appendix. Don't throw it away."),
        (
            "Speaker 1",
            "Okay. The bigger problem is the data. I have eighteen interviews and I promised twenty-five.",
        ),
        ("You", "Eighteen is enough if you say why you stopped."),
        ("Speaker 1", "Really? That would save me a month."),
        (
            "You",
            "Really. After the fifteenth you heard nothing new, didn't you? Write exactly that.",
        ),
        (
            "Speaker 1",
            "That's true. And the statistics, I'm not sure the test I used is the right one.",
        ),
        ("You", "I'm not either. Ask Doctor Lindqvist, she knows this better than me."),
        ("Speaker 1", "I'll write to her today."),
        ("You", "And when will I see the third chapter?"),
        ("Speaker 1", "End of February? I'm teaching until the tenth."),
        (
            "You",
            "End of February is good. I read it in the first week of March and we meet after that.",
        ),
        ("Speaker 1", "Could I also get the money for the conference in Lisbon?"),
        ("You", "I think so. Send me the costs and I'll sign the form."),
        ("Speaker 1", "It's about nine hundred with the flight."),
        ("You", "That should be fine, we have a bit left this year."),
    ],
    decisions=[
        ("Move the history of the method to the appendix", ((2, 3),)),
        ("18 interviews are enough if the reason for stopping is explained", ((4, 5),)),
        ("25 interviews are needed before writing continues", NOWHERE),
        ("Chapter three is due at the end of February", ((11, 12, 13),)),
        ("Chapter three is due at the end of April", NOWHERE),
        ("Drop the conference in Lisbon", NOWHERE),
    ],
    actions=[
        ("You: read the third chapter in the first week of March", ((11, 13),)),
        ("You: sign the form for the Lisbon conference costs", ((14, 15),)),
        ("You: write to Doctor Lindqvist", NOWHERE),
        ("You: apply for more funding", NOWHERE),
    ],
    notes=[
        ("The second chapter is 40 pages long, about 10 too many", ((0,),)),
        ("The second chapter is 60 pages long, about 10 too many", NOWHERE),
        ("Nothing new came up after the 15th interview", ((7,),)),
        ("The conference costs around 900 including the flight", ((16,),)),
        ("It is unclear whether the right statistical test was used", ((8,),)),
        ("The student is unhappy with the supervision", NOWHERE),
        ("The university changed its rules for interviews", NOWHERE),
    ],
)

FESTIVAL = Meeting(
    "Street festival",
    [
        (
            "Amara Obi",
            "The permit for Mill Street came through this morning, both days, the sixth and seventh of June.",
        ),
        ("You", "Both days until midnight?"),
        ("Amara Obi", "No, music has to stop at eleven. Food can go on until midnight."),
        ("Yusuf Demir", "Then the last band goes on at half past nine at the latest."),
        ("You", "Makes sense. How many stalls are we at?"),
        ("Yusuf Demir", "Thirty-four paid, and six said yes but haven't sent the deposit."),
        (
            "You",
            "Give them until the end of April, after that the place goes to someone from the waiting list.",
        ),
        ("Yusuf Demir", "Okay, I'll write to the six tonight."),
        (
            "Amara Obi",
            "The city wants a second emergency lane this year, on the river side. That costs us about four stalls.",
        ),
        (
            "You",
            "Annoying, but we can't argue with that. Put the kids' area there, it needs no trucks.",
        ),
        (
            "Amara Obi",
            "Good idea. I'll redraw the plan and send it to the fire department by Wednesday.",
        ),
        ("Yusuf Demir", "What about toilets? Last year the queue was terrible."),
        ("You", "We had twelve. Let's get twenty."),
        ("Yusuf Demir", "Twenty is nearly three thousand euros."),
        ("You", "Still. It was the thing everybody complained about."),
        ("Amara Obi", "And the brass band from Linz asks whether we pay for the hotel."),
        ("You", "I don't know yet. Let me look at the budget and I'll call them on Monday."),
        ("Yusuf Demir", "If it rains we can use the school hall again, I asked the caretaker."),
        ("You", "Perfect, thank you."),
    ],
    decisions=[
        ("Rent 20 toilets instead of last year's 12", ((12, 13, 14),)),
        ("Rent 30 toilets instead of last year's 12", NOWHERE),
        ("Stalls without a deposit by the end of April lose their place", ((5, 6),)),
        ("Stalls without a deposit by the end of May lose their place", NOWHERE),
        ("The children's area moves to the new emergency lane", ((8, 9),)),
        ("The festival pays the hotel for the brass band", NOWHERE),
        ("Music ends at 11 pm, food at midnight", ((2,),)),
    ],
    actions=[
        ("Yusuf: write to the six stalls that haven't paid", ((5, 6, 7),)),
        ("Amara: send the new plan to the fire department by Wednesday", ((10,),)),
        ("Amara: send the new plan to the fire department by Thursday", NOWHERE),
        ("Yusuf: send the new plan to the fire department by Wednesday", NOWHERE),
        ("You: call the brass band on Monday about the hotel", ((15, 16),)),
        ("Amara: call the brass band on Monday about the hotel", NOWHERE),
        ("Yusuf: book the school hall for both days", NOWHERE),
    ],
    notes=[
        ("The permit covers June 6 and 7", ((0,),)),
        ("The permit covers June 6 to 8", NOWHERE),
        ("34 stalls have paid", ((5,),)),
        ("The school hall is the fallback if it rains", ((17,),)),
        ("Visitors complained about the noise last year", NOWHERE),
        ("Ticket prices stay the same", NOWHERE),
    ],
)


TRIAGE = Meeting(
    "Bug triage",
    [
        (
            "Nils Berg",
            "First one, people on version five point two can't log in after they change the password.",
        ),
        ("You", "All of them?"),
        ("Nils Berg", "Only with the old Android app. We have nineteen reports since Monday."),
        (
            "Chiara Conti",
            "That's mine, the token isn't thrown away. I can have a fix by tomorrow noon.",
        ),
        ("You", "Good. And that goes out by itself, not with the big release."),
        (
            "Nils Berg",
            "Second, the dark mode colours on the invoice page. You can't read the total.",
        ),
        (
            "Chiara Conti",
            "That's ugly but nobody is blocked. I'd leave it for the January release.",
        ),
        ("You", "Agreed, January."),
        ("Nils Berg", "Third, the export to Excel takes forty seconds for the big customers."),
        ("You", "What was it before?"),
        ("Nils Berg", "About eight. It started with the new permissions check."),
        (
            "Chiara Conti",
            "Because it asks for every row. I could cache that, maybe two days of work.",
        ),
        ("You", "Do we need it this year?"),
        (
            "Nils Berg",
            "Halden's yearly closing is on the thirtieth, they export everything that day.",
        ),
        ("You", "Then yes. Chiara, after the login fix, please."),
        ("Chiara Conti", "Okay, I'll start on it Thursday."),
        (
            "Nils Berg",
            "I'll tell Halden that it's coming. Should I also close the old tickets about the printer?",
        ),
        ("You", "Leave them open, I want to go through them with Petra first."),
        ("Nils Berg", "Fine. That's all from me."),
    ],
    decisions=[
        ("The login fix ships on its own, ahead of the big release", ((3, 4),)),
        ("The dark mode problem on invoices waits for January", ((5, 6, 7),)),
        ("The dark mode problem on invoices waits for February", NOWHERE),
        ("Close the old printer tickets", NOWHERE),
        ("Speed up the Excel export before the 30th", ((13, 14),)),
        ("Drop support for the old Android app", NOWHERE),
    ],
    actions=[
        ("Chiara: fix the login by tomorrow noon", ((3,),)),
        ("Nils: fix the login by tomorrow noon", NOWHERE),
        (
            "Chiara: cache the permissions check for the export, starting Thursday",
            ((10, 11, 12, 13, 14, 15),),
        ),
        ("Nils: tell Halden the export fix is coming", ((16,),)),
        ("You: go through the printer tickets with Petra", ((16, 17),)),
        ("Chiara: go through the printer tickets with Petra", NOWHERE),
        ("Petra: call Halden about the yearly closing", NOWHERE),
    ],
    notes=[
        ("There have been 19 reports of the login bug since Monday", ((2,),)),
        ("There have been 90 reports of the login bug since Monday", NOWHERE),
        (
            "The Excel export went from 8 to 40 seconds with the new permissions check",
            ((8, 9, 10),),
        ),
        ("The Excel export went from 40 to 8 seconds after the last release", NOWHERE),
        ("Version 5.3 has the login problem", NOWHERE),
        ("Customers are asking for a new invoice design", NOWHERE),
    ],
)


RESEARCH = Meeting(
    "Field study",
    [
        (
            "Ibrahim Kone",
            "So the sensors at the lake have been silent since the storm on the ninth.",
        ),
        ("You", "All eight?"),
        ("Ibrahim Kone", "Five of the eight. The three on the north shore still send."),
        ("Greta Lund", "It's probably the batteries. They were due in November anyway."),
        ("You", "Can somebody drive out?"),
        ("Ibrahim Kone", "I can go on Tuesday if I get the boat."),
        ("Greta Lund", "The boat is booked by the fish people until Thursday."),
        (
            "Ibrahim Kone",
            "Friday then. I'll take eight new batteries, so we're done for the winter.",
        ),
        ("You", "Great. Next, the paper. The reviewers want the raw data public."),
        ("Greta Lund", "We can't publish the coordinates of the nests, people steal eggs."),
        ("You", "Then we round them to ten kilometres and say so in the methods."),
        ("Greta Lund", "That works. I'll write that paragraph, you'll have it on the weekend."),
        ("You", "Is there still money for a second student next summer?"),
        ("Greta Lund", "Four thousand seven hundred. That's about two months."),
        ("You", "Should we ask the foundation for more?"),
        ("Greta Lund", "I wouldn't, the deadline is in ten days and we have the review."),
        ("You", "Right, then two months it is."),
        ("Ibrahim Kone", "One more thing, my contract ends in March and I haven't heard anything."),
        ("You", "I'm sorry, that's on me. I'll ask the dean's office tomorrow."),
    ],
    decisions=[
        ("Round the nest coordinates to 10 km in the public data", ((9, 10),)),
        ("Publish the exact nest coordinates", NOWHERE),
        ("Ask the foundation for more money", NOWHERE),
        ("The second student is paid for 2 months next summer", ((12, 13), (16,))),
        ("The second student is paid for 3 months next summer", NOWHERE),
        ("Move the sensors to the south shore", NOWHERE),
    ],
    actions=[
        ("Ibrahim: replace the batteries at the lake on Friday", ((5, 6, 7),)),
        ("Ibrahim: replace the batteries at the lake on Tuesday", NOWHERE),
        ("Greta: replace the batteries at the lake on Friday", NOWHERE),
        ("Greta: write the methods paragraph by the weekend", ((10, 11),)),
        ("You: ask the dean's office about Ibrahim's contract", ((17, 18),)),
        ("Ibrahim: ask the dean's office about the contract", NOWHERE),
        ("Greta: apply to the foundation within ten days", NOWHERE),
        ("You: book the boat for Friday", NOWHERE),
    ],
    notes=[
        ("5 of 8 sensors stopped after the storm on the 9th", ((0, 1, 2),)),
        ("3 of 8 sensors stopped after the storm on the 9th", NOWHERE),
        ("There is 4,700 left for a second student", ((12, 13),)),
        ("Ibrahim's contract ends in March", ((17,),)),
        ("Greta's contract ends in March", NOWHERE),
        ("The fish group has the boat until Thursday", ((6,),)),
        ("The reviewers rejected the paper", NOWHERE),
        ("The storm destroyed the boat", NOWHERE),
    ],
)


RETRO = Meeting(
    "Quarter in review",
    [
        (
            "Dana Petrov",
            "Let me start with the good part, support answered in under three hours on average, it was nine in spring.",
        ),
        ("You", "Wow. What did it?"),
        ("Dana Petrov", "Mostly the rota. And that Felix wrote those answers we can reuse."),
        ("Felix Braun", "About sixty of them. A few are out of date already."),
        ("You", "Who looks after them?"),
        ("Felix Braun", "Nobody, honestly. I could do a round every month."),
        ("You", "Please do, first Monday of the month."),
        (
            "Dana Petrov",
            "The bad part is the outage in October. We noticed after fifty minutes, and it was a customer who told us.",
        ),
        ("Felix Braun", "The alarm went to my old phone number."),
        ("You", "So who gets it now?"),
        ("Felix Braun", "The whole on-call group, I changed that the same day."),
        ("Dana Petrov", "I'd like us to practise it, once a quarter, pretend something is down."),
        ("You", "I like that. Let's do the first one in January, Dana, will you plan it?"),
        ("Dana Petrov", "Sure. I'll pick a date and not tell anyone."),
        ("Felix Braun", "Can we stop the Thursday report? I don't think anyone reads it."),
        ("You", "Hm, sales does, I think. I'll ask them before we stop anything."),
        ("Dana Petrov", "And we never hired the second tester."),
        ("You", "No. The budget for that is gone, we'll look at it again in summer."),
    ],
    decisions=[
        ("Practise an outage once a quarter, starting in January", ((11, 12),)),
        ("Practise an outage once a month, starting in January", NOWHERE),
        ("Stop the Thursday report", NOWHERE),
        ("Hiring a second tester is off until summer", ((16, 17),)),
        ("Hire a second tester in January", NOWHERE),
    ],
    actions=[
        ("Felix: check the reusable answers on the first Monday of each month", ((2, 3, 4, 5, 6),)),
        ("Dana: check the reusable answers on the first Monday of each month", NOWHERE),
        ("Dana: plan the first outage practice in January", ((11, 12, 13),)),
        ("Felix: plan the first outage practice in January", NOWHERE),
        ("You: ask sales whether they read the Thursday report", ((14, 15),)),
        ("Felix: ask sales whether they read the Thursday report", NOWHERE),
        ("Dana: write a post for the customers about the outage", NOWHERE),
    ],
    notes=[
        ("Support answers in under 3 hours, down from 9 in spring", ((0,),)),
        ("Support answers in under 2 hours, down from 9 in spring", NOWHERE),
        ("The October outage went unnoticed for 50 minutes", ((7,),)),
        ("The October outage went unnoticed for 15 minutes", NOWHERE),
        ("The alarm had gone to Felix's old phone number", ((8,),)),
        ("Around 60 answers can be reused", ((2, 3),)),
        ("The outage cost the company two customers", NOWHERE),
        ("Dana wants to leave the rota", NOWHERE),
    ],
)


KITCHEN = Meeting(
    "Restaurant opening",
    [
        (
            "Elif Aydin",
            "The kitchen passed the inspection yesterday, only the hand basin by the bar is too far away.",
        ),
        ("You", "How far may it be?"),
        (
            "Elif Aydin",
            "Five metres, ours is at eight. The plumber says he can move it for six hundred.",
        ),
        ("You", "Do it. When does he come?"),
        ("Elif Aydin", "Thursday morning, I'll be there to let him in."),
        (
            "Pavel Novak",
            "On the menu, I'd cut it to nine dishes for the first month. Fourteen is too much for two cooks.",
        ),
        ("Elif Aydin", "But keep the lamb, everyone at the tasting loved it."),
        ("Pavel Novak", "The lamb stays, the fish goes. Fish deliveries only come twice a week."),
        ("You", "Okay, nine dishes, no fish."),
        (
            "Pavel Novak",
            "I still need prices from the second butcher. The first one wants nineteen euros a kilo.",
        ),
        ("You", "And the opening, are we sure about the twelfth?"),
        ("Elif Aydin", "The chairs come on the tenth. If they're late we sit on the floor."),
        ("You", "I'd rather lose a week than open without chairs. Let's say the nineteenth."),
        ("Pavel Novak", "The nineteenth is fine with me."),
        ("Elif Aydin", "Then I have to change the posters. I'll call the printer this afternoon."),
        ("You", "Could we get a discount on the wine if we take more than two hundred bottles?"),
        ("Pavel Novak", "Maybe, I haven't asked."),
        ("Elif Aydin", "We have thirty-one applications for the two waiter jobs, by the way."),
        ("You", "Wow. Pick your best six and we'll meet them together on Monday."),
    ],
    decisions=[
        ("The opening moves from the 12th to the 19th", ((10, 11, 12, 13),)),
        ("The opening moves from the 19th to the 26th", NOWHERE),
        ("The menu starts with 9 dishes and without fish", ((5, 7, 8),)),
        ("The menu starts with 9 dishes and without lamb", NOWHERE),
        ("Buy more than 200 bottles of wine for the discount", NOWHERE),
        ("Move the hand basin closer to the bar for 600", ((0, 1, 2, 3),)),
    ],
    actions=[
        ("Elif: let the plumber in on Thursday morning", ((3, 4),)),
        ("Pavel: let the plumber in on Thursday morning", NOWHERE),
        ("Elif: call the printer about the posters this afternoon", ((14,),)),
        ("You: call the printer about the posters this afternoon", NOWHERE),
        ("Pavel: get prices from the second butcher", ((9,),)),
        ("Pavel: ask the wine dealer for a discount by Monday", NOWHERE),
        ("Elif: choose six applicants to meet on Monday", ((17, 18),)),
        ("Elif: choose ten applicants to meet on Monday", NOWHERE),
    ],
    notes=[
        ("The hand basin is 8 metres away, 5 are allowed", ((0, 1, 2),)),
        ("The first butcher asks 19 euros per kilo", ((9,),)),
        ("The first butcher asks 90 euros per kilo", NOWHERE),
        ("31 people applied for the 2 waiter jobs", ((17,),)),
        ("Fish is delivered twice a week", ((7,),)),
        ("Fish is delivered twice a month", NOWHERE),
        ("The chairs were delivered late", NOWHERE),
        ("The kitchen failed the inspection", NOWHERE),
        ("Two cooks have resigned", NOWHERE),
    ],
)


PLATFORM = Meeting(
    "Platform sync",
    [
        (
            "Rosa Marin",
            "The move to the new queue is at eighty percent, only billing and mail are left.",
        ),
        ("You", "Which one is harder?"),
        ("Rosa Marin", "Billing. It needs every message exactly once, the new one can send twice."),
        (
            "Jonas Weber",
            "We could keep a table of the ones we've seen. Tamsin did that at her last company.",
        ),
        (
            "Rosa Marin",
            "That'd work. I'd want to try it on the test system first, give me until the end of next week.",
        ),
        ("You", "Take it. Mail can go now?"),
        ("Rosa Marin", "Mail can go tonight."),
        ("You", "Then do mail tonight, and we talk about billing when you have results."),
        (
            "Jonas Weber",
            "On cost, the logs are now a third of the bill. Eleven thousand last month.",
        ),
        ("You", "That's crazy. What do we keep them for?"),
        (
            "Jonas Weber",
            "The auditors want ninety days for logins. The rest nobody needs after a week.",
        ),
        ("You", "So logins ninety days, everything else seven. Can you set that up, Jonas?"),
        ("Jonas Weber", "Yes, I'll do it on Monday, not on a Friday."),
        ("Rosa Marin", "Did we answer Kestrel about the outage report?"),
        ("You", "I wrote it but legal is still reading. I'll chase them today."),
        (
            "Jonas Weber",
            "The new laptop for Tamsin arrives the day after she starts, she'll have to borrow one.",
        ),
        ("You", "She can have mine, I'm travelling that week."),
        (
            "Rosa Marin",
            "Should we move this call to Wednesdays? Tuesdays clash with the design review.",
        ),
        ("Jonas Weber", "Wednesdays I have the kids. Can we keep it?"),
        ("You", "Let's keep it."),
    ],
    decisions=[
        ("Login logs are kept for 90 days, all others for 7", ((10, 11),)),
        ("Login logs are kept for 30 days, all others for 7", NOWHERE),
        ("The weekly call moves to Wednesday", NOWHERE),
        ("Mail moves to the new queue tonight", ((5, 6, 7),)),
        ("Billing moves to the new queue tonight", NOWHERE),
        ("Go back to the old queue", NOWHERE),
    ],
    actions=[
        ("Jonas: set up the log retention on Monday", ((11, 12),)),
        ("Jonas: set up the log retention on Friday", NOWHERE),
        ("Rosa: set up the log retention on Monday", NOWHERE),
        (
            "Rosa: try the table of seen messages on the test system by the end of next week",
            ((3, 4),),
        ),
        ("Tamsin: try the table of seen messages on the test system", NOWHERE),
        ("You: ask legal today about the outage report for Kestrel", ((13, 14),)),
        ("Rosa: ask legal today about the outage report for Kestrel", NOWHERE),
        ("You: lend Tamsin your laptop", ((15, 16),)),
        ("Jonas: order a laptop for Tamsin", NOWHERE),
    ],
    notes=[
        ("80% of the queue migration is done", ((0,),)),
        ("60% of the queue migration is done", NOWHERE),
        ("Logs cost 11,000 last month, a third of the bill", ((8,),)),
        ("The auditors need login logs for 90 days", ((10,),)),
        ("The auditors complained about the outage", NOWHERE),
        ("The new queue may deliver a message twice", ((2,),)),
        ("Kestrel is leaving because of the outage", NOWHERE),
        ("Tamsin starts next Monday", NOWHERE),
    ],
)


TUNED = (
    MIGRATION,
    BUDGET,
    INTERVIEW,
    STANDUP,
    SCHOOL,
    LEASE,
    CLINIC,
    GAME,
    FESTIVAL,
    TRIAGE,
    RESEARCH,
    RETRO,
    KITCHEN,
    PLATFORM,
)
HELD_OUT = (WAREHOUSE, THESIS)
