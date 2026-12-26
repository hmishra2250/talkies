import pytest

from talkies.text import apply_backtrack, normalize_text, remove_verbal_tics


def test_normalize_text_handles_spoken_layout_and_replacements() -> None:
    result = normalize_text(
        " hello   world new paragraph talkies new line done ",
        replacements={"talkies": "Talkies"},
    )
    assert result == "hello world\n\nTalkies\ndone"


def test_normalize_text_can_leave_spoken_commands_alone() -> None:
    result = normalize_text("a new line b", spoken_commands=False)
    assert result == "a new line b"


def test_fillers_are_removed_with_their_commas() -> None:
    from talkies.text import remove_fillers

    cases = {
        "Um, so we should ship it.": "So we should ship it.",
        "We should, um, ship it on Friday.": "We should ship it on Friday.",
        "I think, uh.": "I think.",
        "and uh then we left": "and then we left",
        "It works. Uh, mostly.": "It works. Mostly.",
        "Hmm... let me check.": "Let me check.",
        "Erm -- the numbers are fine": "The numbers are fine",
        "First line\nUm, second line": "First line\nSecond line",
        "Uhm, yes": "Yes",
    }
    for spoken, written in cases.items():
        assert remove_fillers(spoken) == written, spoken


def test_words_that_look_like_fillers_stay() -> None:
    from talkies.text import remove_fillers

    for kept in (
        "Take him to the ER now.",
        "Uh-huh, that's right.",
        "Uh-oh.",
        "A 5 mm screw.",
        "The umbrella and the hummus.",
        "Summer, user, her.",
    ):
        assert remove_fillers(kept) == kept


def test_normalize_text_removes_fillers_only_when_asked() -> None:
    assert normalize_text("Um, hello", fillers=True) == "Hello"
    assert normalize_text("Um, hello") == "Um, hello"


def test_made_up_segments_are_recognised() -> None:
    from talkies.text import is_hallucination

    for invented in (
        "Thanks for watching!",
        "Thank you so much for watching.",
        "Please subscribe to my channel.",
        "Subtitles by the Amara.org community",
        "[BLANK_AUDIO]",
        "[Music]",
        "(laughs)",
        "♪♪",
        "...",
    ):
        assert is_hallucination(invented), invented
    # Common words count only when Whisper doubted there was speech at all.
    assert is_hallucination("you", no_speech_prob=0.7)
    assert is_hallucination("Thank you.", avg_logprob=-1.3)
    for heard in ("Thank you.", "you", "Okay.", "Thanks for watching the kids tonight."):
        assert not is_hallucination(heard), heard
    assert is_hallucination("Ship it.", no_speech_prob=0.8, avg_logprob=-1.5)
    assert not is_hallucination("Ship it.", no_speech_prob=0.8, avg_logprob=-0.3)


def test_looping_lines_are_kept_once() -> None:
    from talkies.text import collapse_repeats

    assert collapse_repeats(["a", "b", "b", "b", "b", "c"]) == [0, 1, 5]
    assert collapse_repeats(["No.", "No.", "Fine."]) == [0, 1, 2]
    assert collapse_repeats([]) == []


def test_transcriber_keeps_only_what_was_heard() -> None:
    from types import SimpleNamespace

    from talkies.transcriber import keep_heard

    def seg(text, no_speech=0.0, logprob=-0.2):
        return SimpleNamespace(text=f" {text}", no_speech_prob=no_speech, avg_logprob=logprob)

    heard, dropped = keep_heard(
        [seg("Send the report."), seg("Thanks for watching!"), seg(" "), seg("you", 0.8)]
        + [seg("Okay.")] * 4
    )
    assert [s.text.strip() for s in heard] == ["Send the report.", "Okay."]
    assert dropped == ["Thanks for watching!", "you", "Okay.", "Okay.", "Okay."]


BACKTRACK = {
    "Meet at noon. Scratch that. Meet at one.": "Meet at one.",
    "Meet at noon scratch that meet at one": "Meet at one",
    "Hi team. The launch is Monday, scratch that, it's Tuesday.": "Hi team. It's Tuesday.",
    "Let's grab dinner tonight. Never mind.": "",
    "Let's get coffee at 2 actually 3.": "Let's get coffee at 3.",
    "Let's do Tuesday, no, Wednesday at noon.": "Let's do Wednesday at noon.",
    "It's 5 dollars, actually 6 dollars.": "It's 6 dollars.",
    "Send it to John, I mean Jane.": "Send it to Jane.",
    "We need two, sorry, three laptops.": "We need three laptops.",
    "Book it for March, make that April.": "Book it for April.",
}
KEPT = (
    "I said never mind to him.",
    "I actually enjoyed it.",
    "It costs 5, actually.",
    "Thanks, Sarah. Actually, can you send it?",
    "Delete that file.",
    "Send the deck. Delete that.",  # what an agent is asked to do; "scratch that" takes back
    "Lunch at noon. Forget that, dinner at six.",
    "Cancel that meeting.",
    "Let's scratch that itch.",
    "Can you scratch that item off the launch checklist?",
    "When I say five, I mean five sharp.",
)


def test_backtracking_takes_back_what_was_retracted() -> None:
    from talkies.text import apply_backtrack

    for spoken, written in BACKTRACK.items():
        assert apply_backtrack(spoken) == written, spoken
    for kept in KEPT:
        assert apply_backtrack(kept) == kept, kept


SPOKEN = {
    "Hello comma how are you question mark": "Hello, how are you?",
    "Hello, comma, how are you? Question mark.": "Hello, how are you?",
    "ship it period then, tell Sam exclamation point.": "ship it. Then, tell Sam!",
    "Agenda colon budget comma hiring": "Agenda: budget, hiring",
    "She said open quote hello close quote and left period.": "She said “hello” and left.",
    "Bring snacks open paren chips or fruit close paren period": "Bring snacks (chips or fruit).",
    "Dear Sam comma new line thanks for the notes full stop": "Dear Sam,\nthanks for the notes.",
    "Well dot dot dot maybe": "Well… maybe",
    "Done. New paragraph. Next topic.": "Done.\n\nNext topic.",
    "Line one next line line two": "Line one\nline two",
}
AS_WORDS = (
    "The trial period ends Friday.",
    "Wait for the grace period, then pay.",
    "That's a comma splice.",
    "What does the question mark mean?",
)


def test_spoken_punctuation_becomes_marks() -> None:
    for spoken, written in SPOKEN.items():
        assert normalize_text(spoken) == written, spoken
    for kept in AS_WORDS:
        assert normalize_text(kept) == kept, kept
    assert normalize_text("a comma b", spoken_commands=False) == "a comma b"


def test_a_closing_press_enter_is_taken_off() -> None:
    from talkies.text import take_submit_command

    assert take_submit_command("Thanks. Press enter.") == ("Thanks.", True)
    assert take_submit_command("on my way press enter") == ("on my way", True)
    assert take_submit_command("Ship it, hit return") == ("Ship it", True)
    assert take_submit_command("Press Enter") == ("", True)
    assert take_submit_command("Review it and send it.") == ("Review it and send it.", False)
    assert take_submit_command("Press enter to continue.") == ("Press enter to continue.", False)


SNIPPETS = {
    "my calendar link": "https://cal.example/me",
    "my calendar": "CAL",
    "sign off": "Best,\nSam",
    "loop": "say loop again",
}


@pytest.mark.parametrize(
    ("said", "written"),
    [
        ("My calendar link.", "https://cal.example/me"),
        ("Sign-off", "Best,\nSam"),
        ("Book a time: my calendar link, thanks.", "Book a time: https://cal.example/me, thanks."),
        ("Grab a slot: my calendar link.", "Grab a slot: https://cal.example/me"),
        ("Thanks for the help. Sign off.", "Thanks for the help. Best,\nSam"),
        ("Is it on my calendar?", "Is it on CAL?"),
        ("my calendar link and my calendar", "https://cal.example/me and CAL"),
        ("A loop here", "A say loop again here"),
        ("Loopholes and calendars stay.", "Loopholes and calendars stay."),
    ],
)
def test_snippets(said: str, written: str) -> None:
    assert normalize_text(said, snippets=SNIPPETS) == written


@pytest.mark.parametrize(
    ("said", "written"),
    [
        # What Parakeet wrote for spoken lists (macOS text-to-speech, Samantha).
        (
            "I need three things from the store. First, milk. Second, eggs. Third, bread. Thanks.",
            "I need three things from the store:\n1. Milk\n2. Eggs\n3. Bread\n\nThanks.",
        ),
        (
            "For the launch we have to do a few things first we update the docs second we email "
            "the customers and third we publish the post.",
            "For the launch we have to do a few things:\n1. We update the docs\n"
            "2. We email the customers\n3. We publish the post",
        ),
        (
            "The plan is number one, fix the login bug, number two, ship the release, number "
            "three, write the change log.",
            "The plan is:\n1. Fix the login bug\n2. Ship the release\n3. Write the change log",
        ),
        (
            "Agenda Bullet Point Budget Review Bullet Point Hiring Update Bullet Point Roadmap.",
            "Agenda:\n- Budget Review\n- Hiring Update\n- Roadmap",
        ),
        (
            "There are two options. One, we delay the launch. Two, we cut the scope.",
            "There are two options:\n1. We delay the launch\n2. We cut the scope",
        ),
        (
            "Steps: Firstly, open the settings, secondly, turn on sync, finally, restart the app.",
            "Steps:\n1. Open the settings\n2. Turn on sync\n3. Restart the app",
        ),
        (
            "Our goals are, first, to grow revenue, second, to hire, and finally to ship faster.",
            "Our goals are:\n1. To grow revenue\n2. To hire\n3. To ship faster",
        ),
        (
            "First, we need approval. Second, we need budget.",
            "1. We need approval\n2. We need budget",
        ),
    ],
)
def test_spoken_lists(said: str, written: str) -> None:
    assert normalize_text(said, lists=True) == written


@pytest.mark.parametrize(
    "said",
    [
        "First of all, thank you for coming today.",
        "At first I thought it was fine, but second thoughts made me check again.",
        "I came first and she came second.",
        "Give me a second, I will be right back.",
        "This is the first time we tried it, and the second time it worked.",
        "We finished first in the league, second in the cup, and third in the playoffs.",
        "My number one priority is speed, and my number two is cost.",
        "He said first and second, and then left.",
        "First we eat, then we talk, and finally we sleep.",
        "The meeting is at one, two at the latest.",
        "One, two, three, go!",
        "The first to arrive and the second to leave.",
    ],
)
def test_prose_with_ordinals_stays_prose(said: str) -> None:
    assert normalize_text(said, lists=True) == said


def test_lists_need_the_switch_and_keep_the_dictionary() -> None:
    said = "First, call cube control. Second, deploy."
    assert normalize_text(said) == said
    assert normalize_text(said, lists=True, replacements={"cube control": "kubectl"}) == (
        "1. Call kubectl\n2. Deploy"
    )


def test_styles_per_app() -> None:
    from talkies.text import DEFAULT_STYLES, apply_style, style_for

    assert style_for("Slack", DEFAULT_STYLES) == "casual"
    assert style_for("slack", DEFAULT_STYLES) == "casual"  # an X11 window class
    assert style_for("Terminal", DEFAULT_STYLES) == "as-said"  # code is left alone
    assert style_for("Safari", DEFAULT_STYLES) == "as-said"
    assert style_for(None, DEFAULT_STYLES) == "as-said"
    assert style_for("Slack", {**DEFAULT_STYLES, "Slack": "lowercase"}) == "lowercase"
    assert style_for("Mail", {**DEFAULT_STYLES, "email": "formal"}) == "formal"

    said = "Sounds good. See you at 3."
    assert apply_style(said, "as-said") == said
    assert apply_style(said, "casual") == "Sounds good. See you at 3"
    assert apply_style(said, "lowercase") == "sounds good. see you at 3"
    assert apply_style("sure thing", "formal") == "Sure thing."
    for kept in ("Can you send it?", "Wait...", "Shopping:\n1. Milk\n2. Eggs"):
        assert apply_style(kept, "casual") == kept
        assert apply_style(kept, "formal") == kept
    assert apply_style("I think NASA and iOS are fine. PostgreSQL too.", "lowercase") == (
        "I think NASA and iOS are fine. PostgreSQL too"
    )


def test_snippets_keep_their_case_in_lowercase_style() -> None:
    assert (
        normalize_text("Thanks. Sign off.", snippets={"sign off": "Best,\nSam"}, style="lowercase")
        == "thanks. Best,\nSam"
    )


VOCABULARY = ["GitHub", "PostgreSQL", "Priya", "useEffect", "API", "TypeScript", "GraphQL", "Aisha"]


@pytest.mark.parametrize(
    ("heard", "written"),
    [
        # What the speech models wrote in the benchmark, and in real dictations.
        ("The PostgresQL migration failed.", "The PostgreSQL migration failed."),
        ("It wraps the fetch call in use effect.", "It wraps the fetch call in useEffect."),
        ("I pushed a fix to Jithub today.", "I pushed a fix to GitHub today."),
        ("Hi Kriya, can you review it?", "Hi Priya, can you review it?"),
        ("Write it in type script.", "Write it in TypeScript."),
        ("Port it to Typescript.", "Port it to TypeScript."),
    ],
)
def test_vocabulary_spells_near_misses(heard: str, written: str) -> None:
    assert normalize_text(heard, vocabulary=VOCABULARY) == written


@pytest.mark.parametrize(
    "kept",
    [
        "run typescript --version in the terminal",  # all lowercase: may be the command
        "We meet in April.",  # not the acronym API
        "Mishra sent the notes.",  # a different name, starting the sentence anyway
        "Call Mr. Mishra tomorrow.",  # a different name: not alike enough
        "The Graph team owns it.",  # not the same length as GraphQL
        "The motion passed.",
        "Kriya said hi.",  # a near name starting a sentence: its capital tells nothing
    ],
)
def test_vocabulary_leaves_other_words_alone(kept: str) -> None:
    assert normalize_text(kept, vocabulary=VOCABULARY) == kept


def test_vocabulary_comes_from_the_glossary_and_the_dictionary() -> None:
    from talkies.text import vocabulary_terms

    terms = vocabulary_terms(
        "Glossary: TypeScript, Talkies, GraphQL.",
        {"cube control": "kubectl", "talkies": "Talkies", "sign": "Best,\nSam"},
    )
    assert terms == ["TypeScript", "Talkies", "GraphQL", "kubectl"]
    assert vocabulary_terms("Please spell names carefully.", {}) == []


@pytest.mark.parametrize(
    ("before", "after", "learned"),
    [
        # Benchmark transcripts fixed by hand.
        ("Hi Kriya, can you review it?", "Hi Priya, can you review it?", [("Kriya", "Priya")]),
        (
            "It wraps the call and use effect today.",
            "It wraps the call in useEffect today.",
            [("use effect", "useEffect")],
        ),
        ("I pushed it to github.", "I pushed it to GitHub.", [("github", "GitHub")]),
        ("The PostgresQL table.", "The PostgreSQL table.", [("PostgreSQL", "PostgreSQL")]),
        # Typed in lowercase, as terms are in a terminal: no English word, so a term.
        ("Run cube control apply.", "Run kubectl apply.", [("cube control", "kubectl")]),
        ("restart radish now", "restart redis now", [("radish", "redis")]),
        ("Radish is down again.", "Redis is down again.", [("Radish", "Redis")]),
        ("run pie test on the parser", "run pytest on the parser", [("pie test", "pytest")]),
        # The last word fixed, and what the shell printed after it.
        ("echo restart radish", "echo restart redis\nOK", [("radish", "redis")]),
        (
            "Scale it with kubanetes now.",
            "Scale it with Kubernetes now.",
            [("kubanetes", "Kubernetes")],
        ),
    ],
)
def test_an_edit_suggests_dictionary_entries(before, after, learned) -> None:
    from talkies.text import learn_corrections

    got = learn_corrections(before, after)
    assert [(entry["heard"], entry["written"]) for entry in got] == learned


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("I think their right.", "I think they're right."),  # an everyday word
        ("Can you check it?", "can you check it"),  # case and punctuation (a style)
        ("Meet on Tuesday.", "Meet on Wednesday."),  # a change of mind
        ("The budget is $45,000.", "The budget is 45,000 dollars."),  # number formatting
        ("Ship it on the 12 please.", "Ship it on the 12th please."),
        ("We should go now.", "Honestly, let's leave this for Monday and talk to Sam then."),
        ("<ol> <li>The repo.</li></ol>", "1. The repo."),
        ("Run the test again.", "Run the tests again."),
        ("Run test on the parser.", "Run pytest on the parser."),  # not every "test" is meant
        ("We are going to ship it.", "We are gonna ship it."),
        ("Is it cashed in the browser?", "Is it cached in the browser?"),
        # Another language: every fix would look like a term.
        ("Ich habe dem Mann gesehen und gegrüßt", "Ich habe den Mann gesehen und gegrüßt"),
    ],
)
def test_an_edit_suggests_nothing_for_ordinary_changes(before, after) -> None:
    from talkies.text import learn_corrections

    assert learn_corrections(before, after) == []


def test_why_a_fix_was_not_offered_is_counted_without_the_words() -> None:
    from collections import Counter

    from talkies.text import learn_corrections

    why: Counter[str] = Counter()
    learn_corrections("I think their right", "I think they're right", skipped=why)
    learn_corrections("Is it done", "Is it done then", skipped=why)
    learn_corrections("Ask Kriya.", "Ask Priya.", {"kriya": "Priya"}, skipped=why)
    learn_corrections("We should go now.", "Let's talk to Sam on Monday then.", skipped=why)
    assert why == {
        "an everyday word": 1,
        "words added": 1,
        "in the dictionary, or a date": 1,
        "rewritten": 1,
    }


def test_an_edit_suggests_nothing_the_dictionary_already_fixes() -> None:
    from talkies.text import learn_corrections

    before, after = "Hi Kriya, the PostgresQL one.", "Hi Priya, the PostgreSQL one."
    assert learn_corrections(before, after, {}, ["Priya", "PostgreSQL"]) == []
    assert learn_corrections("Ask Freya.", "Ask Priya.", {}, ["Priya"]) == [
        {"heard": "Freya", "written": "Priya"}  # a new mishearing of a known name
    ]
    assert learn_corrections("Ask Kriya.", "Ask Priya.", {"kriya": "Priya"}) == []


@pytest.mark.parametrize(
    ("said", "written"),
    [
        ("It was, you know, fine.", "It was fine."),
        ("You know, we should ship it.", "We should ship it."),
        ("I mean, it works.", "It works."),
        ("So we need like a better cache.", "So we need a better cache."),
        ("Like, can you check it?", "Can you check it?"),
        ("That is the the problem.", "That is the problem."),
        ("I I think so yeah, ship it.", "I think so, ship it."),
    ],
)
def test_verbal_tics_are_removed(said: str, written: str) -> None:
    assert normalize_text(said, tics=True) == written


@pytest.mark.parametrize(
    "kept",
    [
        "I like it.",
        "It feels like a bug.",
        "It looks like it works.",
        "Something like that.",
        "I would like a coffee.",
        "Use tools like Codex and Claude.",  # examples
        "It cost like 500 tokens.",  # about
        "Explain it to me like I'm five.",
        "Do you know where it is?",
        "Let you know tomorrow.",
        "You know how it goes.",
        "What I mean is simple.",
        "Yeah, that works.",  # an answer
        "He had had enough.",
        "No no, the other one.",
    ],
)
def test_verbal_tics_keep_meaningful_words(kept: str) -> None:
    assert normalize_text(kept, tics=True) == kept


def test_verbal_tics_are_off_unless_asked() -> None:
    assert normalize_text("It was, you know, fine.") == "It was, you know, fine."


def test_context_terms_are_names_and_terms_not_labels_or_words() -> None:
    from talkies.text import context_terms

    parts = [
        "Thanks Priya, I pushed the fix to GitHub and pinged Anita's team about useEffect.",
        "Re: Launch plan - Priya Raman",
        "Settings",
        "Hello everyone. Motion carried, see SETTINGS and MAX_RETRIES",
    ]
    assert context_terms(parts) == ["Priya", "GitHub", "Anita", "useEffect", "Raman"]


def test_apply_context_spells_names_and_terms_from_the_screen() -> None:
    from talkies.text import apply_context

    terms = ["Priya", "GitHub", "Anita", "useEffect"]
    assert apply_context("I told Kriya the hook uses use effect.", terms) == (
        "I told Priya the hook uses useEffect."
    )
    assert apply_context("It's on git hub, ask Anika.", terms) == "It's on GitHub, ask Anita."
    # Ordinary words, words already on screen and single words' case are left alone.
    assert apply_context("the motion passed, and Notion is open", ["Notion"]) == (
        "the motion passed, and Notion is open"
    )
    assert apply_context("Watch it on Youtube.", ["YouTube"]) == "Watch it on Youtube."
    assert apply_context("Ask Priya and Anita.", terms) == "Ask Priya and Anita."
    # Two names on screen that sound alike: no guess.
    assert apply_context("Ask Kriya.", ["Priya", "Kriyo"]) == "Ask Kriya."


def test_the_users_own_words_win_over_the_screen() -> None:
    from talkies.text import normalize_text

    text = normalize_text(
        "Ask Kriya about it.", vocabulary=["Kriya"], context=["Priya"], spoken_commands=False
    )
    assert text == "Ask Kriya about it."


def test_a_sentence_mentioning_amara_org_is_not_credits() -> None:
    from talkies.text import is_hallucination

    assert not is_hallucination("Please use amara.org to caption the interview.")
    assert is_hallucination("Sottotitoli creati dalla comunità Amara.org")
    assert is_hallucination("Untertitel der Amara.org-Community")
    # Doubted speech that names the site is still dropped.
    assert is_hallucination("Amara.org", no_speech_prob=0.5)


def test_a_negated_retraction_is_kept() -> None:
    from talkies.text import apply_backtrack

    assert apply_backtrack("Do not forget that.") == "Do not forget that."
    assert apply_backtrack("Don't cancel that. Lunch at noon. Scratch that. Lunch at one.") == (
        "Don't cancel that. Lunch at one."
    )


def test_i_mean_corrects_a_name_with_tics_removed_too() -> None:
    said = "Send it to John, I mean Jane."
    assert normalize_text(said, backtrack=True, tics=True, fillers=True) == "Send it to Jane."


def test_a_correction_stays_in_its_own_sentence() -> None:
    from talkies.text import apply_backtrack

    said = "The budget is 5. Actually 3 people are coming."
    assert apply_backtrack(said) == said
    said = "Meet at 2. Tom is coming, actually 3"
    assert apply_backtrack(said) == said
    assert apply_backtrack("Meet at 2, actually 3.") == "Meet at 3."


def test_press_enter_said_about_the_key_is_not_a_command() -> None:
    from talkies.text import take_submit_command

    for said in ("Please do not press Enter.", "Don't hit return", "Remember to press enter."):
        assert take_submit_command(said) == (said, False)
    assert take_submit_command("I want it. Press enter.") == ("I want it.", True)
    assert take_submit_command("Do not. Press enter.") == ("Do not.", True)


def test_vocabulary_leaves_accented_names_as_written() -> None:
    from talkies.text import apply_vocabulary

    assert apply_vocabulary("Meet José and Zoë.", ["José", "Zoë"]) == "Meet José and Zoë."
    assert apply_vocabulary("Meet Jose and Zoe.", ["José", "Zoë"]) == "Meet José and Zoë."


def test_newline_written_as_one_word_is_the_spoken_command() -> None:
    # Parakeet v3 heard "new line" as "Newline" between pauses.
    heard = "Ask Sam to update the dashboard, Newline, UM, thanks a lot."
    assert normalize_text(heard, fillers=True) == "Ask Sam to update the dashboard,\nthanks a lot."
    for heard in ("First line. Newline. Second line", "Hi Sam, newline"):
        assert normalize_text(heard) == normalize_text(heard.replace("ewline", "ew line"))
    assert normalize_text("Hi Sam, Newline, the build is green") == "Hi Sam,\nthe build is green"
    # The word inside a sentence is a word.
    assert normalize_text("Strip the newline character.") == "Strip the newline character."
    assert normalize_text("a newline, b", spoken_commands=False) == "a newline, b"


# ---- Standard false positives found in the cleanup comparison (Run 1) ------------------------
STANDARD = dict(fillers=True, backtrack=True, tics=True, lists=True)


@pytest.mark.parametrize(
    "kept",
    [
        # Layout words used as nouns or names are content.
        "The New Line Cinema logo appears first.",
        "New Line is the name of the poetry night my friend runs.",
        "Can you put a new line under each of the names?",
        "Counsel asked us to start a new paragraph at the indemnity clause.",
        "The file has a line break inside a quoted field.",
        # Punctuation words that name the mark.
        "The trailing comma in the header is deliberate.",
        "There is a trailing comma in the column list.",
        "The stack trace ends in dot dot dot, and nothing else.",
        "Write it without commas.",
        # Verbal-tic look-alikes that carry meaning.
        "I mean it when I say the launch is Thursday.",
        "I mean to tell him at the staff meeting.",
        "Like I said, the API is rate-limited.",
        "There is no harm in a place like this.",
        "We climbed the same mountain like everybody does.",
        # Words said twice on purpose.
        "sorry sorry sorry I am going to be late.",
        "The booking reference is GH four four seven one two.",
        "They were left in twenty twenty three.",
        "Dial 4 4 1 for the desk.",
    ],
)
def test_standard_keeps_words_that_only_look_like_commands_or_tics(kept: str) -> None:
    assert normalize_text(kept, **STANDARD) == kept


@pytest.mark.parametrize(
    ("said", "written"),
    [
        # Commands said bare still work.
        ("First line new line second line", "First line\nsecond line"),
        ("Thanks. New line. Best wishes", "Thanks.\nBest wishes"),
        ("Dear Sam comma thanks for the update period", "Dear Sam, thanks for the update."),
        ("Where is it from question mark", "Where is it from?"),
        ("Is this a question question mark", "Is this a question?"),
        ("Well dot dot dot maybe", "Well… maybe"),
        ("Please log in period", "Please log in."),
        ("Come in comma sit down", "Come in, sit down"),
        # Tics are still dropped.
        ("I mean, it works.", "It works."),
        ("I mean we could try again.", "We could try again."),
        ("Like, can you check it?", "Can you check it?"),
        ("That is the the problem.", "That is the problem."),
        # A dictation of only a hesitation leaves nothing behind.
        ("Um.", ""),
        ("Uh, um.", ""),
    ],
)
def test_standard_still_applies_commands_and_drops_tics(said: str, written: str) -> None:
    assert normalize_text(said, **STANDARD) == written


def _standard_level(said: str) -> str:
    """The Standard cleanup level as the service runs it: its switches, no personal words."""

    from talkies import cleanup
    from talkies.text import take_submit_command

    switches = cleanup.LEVEL_SWITCHES["standard"]
    value = normalize_text(
        said,
        replacements={},
        spoken_commands=True,
        fillers=switches["remove_fillers"],
        backtrack=switches["backtrack"],
        lists=switches["spoken_lists"],
        tics=switches["remove_verbal_tics"],
        vocabulary=None,
        context=[],
        style=None,
    )
    return take_submit_command(value)[0]


@pytest.mark.parametrize(
    "kept",
    [
        # "scratch that" with "that ..." as the object of the verb, not a retraction.
        "Can you scratch that item off the launch checklist?",
        "Please scratch that line from the doc.",
        "Scratch that off the list.",
        # "I mean" defining a word, not a tic or a correction.
        "When I say urgent, I mean before the Pune team logs off.",
        "When I say five, I mean five sharp.",
        "By urgent I mean before lunch.",
        "What I mean is we ship on Friday.",
        # "you know" the verb, followed by its object where it starts a clause.
        "You know the drill, tests first and then the PR.",
        "Tests first, you know the drill.",
        "You know my number.",
        "Do you know him?",
    ],
)
def test_standard_level_keeps_traps_that_look_like_commands_or_tics(kept: str) -> None:
    assert _standard_level(kept) == kept


@pytest.mark.parametrize(
    ("said", "written"),
    [
        # Retractions still work.
        ("Send it Monday, scratch that, Tuesday", "Tuesday"),
        ("Meet at noon scratch that meet at one", "Meet at one"),
        ("Meet at noon. Scratch that.", ""),
        ("Scratch that, let's meet at five.", "Let's meet at five."),
        # Corrections and tics still go.
        ("Send it to John, I mean Jane.", "Send it to Jane."),
        ("I mean, it was fine.", "It was fine."),
        ("I mean we could try again.", "We could try again."),
        ("it was, you know, fine", "it was fine"),
        ("You know, the build is green.", "The build is green."),
        ("It was you know the best demo.", "It was the best demo."),
        ("It's hard you know, but we will try.", "It's hard, but we will try."),
        # The comma around a hesitation goes with it (left as it is: "We could, uh, try again"
        # reads better without the comma, and the two can't be told apart by rule).
        (
            "The tests aren't flaky, uh, the environment is.",
            "The tests aren't flaky the environment is.",
        ),
        ("We could, uh, try again.", "We could try again."),
    ],
)
def test_standard_level_still_retracts_corrects_and_drops_tics(said: str, written: str) -> None:
    assert _standard_level(said) == written


# --- Hindi and Hinglish (invented sentences) ------------------------------------------------------

HINGLISH = [
    "मुझे कल की meeting के लिए slides बनानी हैं।",
    "धीरे धीरे करो, कोई जल्दी नहीं है।",
    "अलग अलग files में data है, like हर team का अपना folder।",
    "हम हम लोग Friday को deploy करेंगे।",
    "पहले code review करो, फिर merge करो।",
    "यह बहुत बहुत अच्छा है, you know, सच में।",
]


def test_hinglish_is_left_as_said_by_every_cleanup_rule() -> None:
    from talkies.text import normalize_text

    for sentence in HINGLISH:
        out = normalize_text(
            sentence,
            fillers=True,
            backtrack=True,
            lists=True,
            tics=True,
            vocabulary=["Kubernetes", "Talkies", "प्रिया"],
            context=["Grafana", "Friday", "Sentry"],
        )
        # English tics rules aren't run on Hindi: "अलग अलग" is grammar, not a stutter.
        assert out == sentence


def test_hindi_sentences_end_with_a_danda_in_formal_and_without_in_casual() -> None:
    from talkies.text import apply_style

    assert apply_style("कल मिलते हैं", "formal") == "कल मिलते हैं।"
    assert apply_style("कल मिलते हैं।", "formal") == "कल मिलते हैं।"
    assert apply_style("कल मिलते हैं।", "casual") == "कल मिलते हैं"
    assert apply_style("Call me at 5", "formal") == "Call me at 5."
    assert apply_style("ठीक है, see you", "formal") == "ठीक है, see you।"


def test_um_is_still_dropped_from_hinglish() -> None:
    from talkies.text import normalize_text

    assert normalize_text("um, कल call करते हैं", fillers=True) == "कल call करते हैं"


def test_a_dictionary_word_in_hindi_replaces_whole_words_only() -> None:
    from talkies.text import normalize_text

    replacements = {"है": "हैं", "data": "डेटा"}
    # "हैं" contains "है": a word boundary that \b would put after its vowel sign is not one.
    assert normalize_text("वो data यहाँ है", replacements=replacements) == "वो डेटा यहाँ हैं"
    assert normalize_text("वो लोग यहाँ हैं", replacements=replacements) == "वो लोग यहाँ हैं"


def test_a_snippet_said_in_hindi_expands() -> None:
    from talkies.text import normalize_text

    snippets = {"मेरा पता": "221B Example Street"}
    assert normalize_text("मैंने मेरा पता भेजा", snippets=snippets) == "मैंने 221B Example Street भेजा"
    assert normalize_text("मेरा पता।", snippets=snippets) == "221B Example Street"


def test_a_hindi_dictionary_word_keeps_its_vowel_signs_in_the_spelling_pass() -> None:
    from talkies.text import normalize_text, vocabulary_terms

    replacements = {"Kamala": "कमला"}
    vocabulary = vocabulary_terms("", replacements)
    out = normalize_text("मैं Kamala से मिली", replacements=replacements, vocabulary=vocabulary)
    assert out == "मैं कमला से मिली"
    # "कमल" (lotus) is another word, not a near spelling of "कमला".
    assert normalize_text("मैं कमल से मिली", vocabulary=["कमला"]) == "मैं कमल से मिली"


def test_scratch_that_takes_back_only_the_hindi_sentence_before_it() -> None:
    from talkies.text import normalize_text

    said = "पहली बात। दूसरी बात। Scratch that. तीसरी बात।"
    assert normalize_text(said, backtrack=True) == "पहली बात। तीसरी बात।"


def test_only_devanagari_gets_a_danda_in_formal() -> None:
    from talkies.text import apply_style

    assert apply_style("வணக்கம்", "formal") == "வணக்கம்."  # Tamil: a full stop, as before


def test_a_danda_without_a_space_still_ends_the_sentence_scratch_that_takes_back() -> None:
    from talkies.text import normalize_text

    said = "पहली बात।दूसरी बात। Scratch that। तीसरी बात।"
    assert normalize_text(said, backtrack=True) == "पहली बात। तीसरी बात।"


def test_actually_after_a_hindi_sentence_starts_new_words() -> None:
    from talkies.text import normalize_text

    said = "कुल 5 हैं। Actually 3 लोग आए।"
    assert normalize_text(said, backtrack=True) == said
    assert normalize_text("कल 2 बजे, actually 3 बजे", backtrack=True) == "कल 3 बजे"


def test_formal_looks_at_the_last_sentence_for_its_full_stop() -> None:
    from talkies.text import apply_style

    assert apply_style("ठीक है। வணக்கம்", "formal") == "ठीक है। வணக்கம்."
    assert apply_style("Done. कल मिलते हैं", "formal") == "Done. कल मिलते हैं।"


def test_a_longer_phrase_of_the_dictionary_goes_before_the_one_it_begins_with() -> None:
    # As the Dictionary page saves them: by the alphabet.
    replacements = {"grafanna": "Grafana", "grafanna clout": "Grafana Cloud"}
    said = "Open grafanna clout, not the grafanna page."
    expected = "Open Grafana Cloud, not the Grafana page."
    assert normalize_text(said, replacements=replacements) == expected


@pytest.mark.parametrize(
    ("said", "written"),
    [
        (
            "Can we move lunch to one? Actually no, let's say one thirty.",
            "Can we move lunch to one thirty?",
        ),
        ("Move it to 2. No, actually, let’s say 3 pm. Thanks.", "Move it to 3 pm. Thanks."),
        ("Let's meet on Tuesday. Actually, no. Let's make it Friday.", "Let's meet on Friday."),
        ("Move lunch to 1, wait no, make it 1:30.", "Move lunch to 1:30."),
    ],
)
def test_a_change_of_mind_in_a_sentence_of_its_own_is_followed(said: str, written: str) -> None:
    assert apply_backtrack(said) == written


@pytest.mark.parametrize(
    "said",
    [
        "Is it one? Actually no, let's say one thirty works for Priya.",  # a sentence of its own
        "Can we move lunch? Actually no, let's say two.",  # nothing of its kind before it
        "Can we meet at one? No, let's say two.",  # may be somebody else's answer
        "Isn't it at one? Actually no, let's say two.",  # the first was denied
        "We need twenty five. Actually no, let's say thirty.",  # the end of a longer number
        "Ask Priya? Actually no, let's say Tom.",  # names change more than one word
        "It takes one. Actually no one said two.",
    ],
)
def test_a_new_sentence_that_corrects_nothing_for_certain_stays(said: str) -> None:
    assert apply_backtrack(said) == said


@pytest.mark.parametrize(
    ("said", "written"),
    [
        ("Can we, like, move lunch?", "Can we move lunch?"),
        ("Do you, like, need it today?", "Do you need it today?"),
        ("What we, like, others, want is time.", "What we, like, others, want is time."),
        ("Can we like the post?", "Can we like the post?"),
        ("Would you like, say, a tea?", "Would you like, say, a tea?"),
    ],
)
def test_like_between_two_pauses_in_a_question_is_a_filler(said: str, written: str) -> None:
    assert remove_verbal_tics(said) == written


def test_a_long_text_takes_no_longer_a_word_than_a_short_one(monkeypatch) -> None:
    """Hours of a meeting are cleaned as one text. Every rule looks around a word, never back to
    the start of all that was said: letters read are counted, as a clock can't be trusted here."""

    from talkies import text as cleaning

    read = 0

    class Counted:
        """A pattern that says how much text it was given to look through."""

        def __init__(self, pattern) -> None:
            self.pattern = pattern

        def search(self, text, since=0, end=None):
            nonlocal read
            end = len(text) if end is None else end
            found = self.pattern.search(text, since, end)
            read += (found.start() if found else end) - since
            return found

    looking_back = "_SENTENCE_START _AFTER_STOP _NAME_BEFORE _JOINS _BE _HAS _LIKE_ASKED"
    looking_back += " _AND_YOU_KNOW _KNOWN _IT_IS _NOT_HESITATION _MID_PHRASE _LIST_BOUNDARY"
    looking_back += " _DENIED _I_MEAN_DEFINES _NEGATED _CONDITION _SCRATCH_VERB_BEFORE"
    for name in looking_back.split():
        monkeypatch.setattr(cleaning, name, Counted(getattr(cleaning, name)))

    said = (
        "Um, we asked Jithub about the camera, like, today, and it was you know the best. "
        "I know we need like a better cache, you know, but like, why, uh, not? "
        "Meet on Tuesday, no, Wednesday. When I say noon, I mean noon. First we eat. "
        "Never mind the shelf. Please scratch that line from the plan, and yeah, it works. "
    )
    words = ["Priya", "GitHub", "AtlasKit"]

    def looked_through(times: int) -> int:
        nonlocal read
        read = 0
        for hesitations in (False, True):
            normalize_text(
                said * times,
                fillers=not hesitations,
                hesitations=hesitations,
                backtrack=True,
                tics=True,
                lists=True,
                vocabulary=words,
                context=["Marcus"],
            )
        return read

    short, long = looked_through(10), looked_through(80)
    assert short > 0
    assert long < 12 * short  # 8 times the words; read from the start each time it is 64
