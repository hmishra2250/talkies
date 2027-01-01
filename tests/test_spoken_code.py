"""Code said aloud, in a terminal or an editor. ``CODE`` is (said, written); ``PROSE`` must come
through untouched. Both were written before the module; every sentence is invented."""

import time

import pytest

from talkies.spoken_code import spoken_code
from talkies.text import normalize_text

CODE = {
    # Cased names, and where they end: a pause, a small word, a verb, the next command.
    "Rename it to camel case user id": "Rename it to userId",
    "Create a function called Camel Case Format Currency, and export it.": (
        "Create a function called formatCurrency, and export it."
    ),
    "Add .env to .getignore.": "Add .env to .gitignore.",
    "Rename it to camel case user ID.": "Rename it to userId.",
    "Camel case user id returns null.": "userId returns null.",
    "Add a column called snake case created at and index it": (
        "Add a column called created_at and index it"
    ),
    "Call snake case get user by id from the handler": "Call get_user_by_id from the handler",
    "Name the file kebab case user profile card": "Name the file user-profile-card",
    "Create a component called pascal case user profile card, then export it.": (
        "Create a component called UserProfileCard, then export it."
    ),
    "Read constant case max retry count at startup": "Read MAX_RETRY_COUNT at startup",
    "Set screaming snake case api base url in the shell": "Set API_BASE_URL in the shell",
    "The function camel case fetch open orders is slow": "The function fetchOpenOrders is slow",
    "Pass camel case on click to the button": "Pass onClick to the button",
    "Add a flag called camel case is loading": "Add a flag called isLoading",
    "Replace camel case user id with snake case user id": "Replace userId with user_id",
    "Rename camel case parse date end case helper": "Rename parseDate helper",
    "Call camel case get user function twice": "Call getUser function twice",
    "Use camel-case order total please": "Use orderTotal please",
    "Rename it to snake case v2 users": "Rename it to v2_users",
    "Constant case timeout is too low": "TIMEOUT is too low",
    # Flags.
    "Run it with dash dash dry run": "Run it with --dry-run",
    "Run it with dash dash dry run.": "Run it with --dry-run.",
    "npm install dash dash save dev vitest": "npm install --save-dev vitest",
    "git commit dash dash amend dash dash no edit": "git commit --amend --no-edit",
    "Use dash dash output json for the report": "Use --output json for the report",
    "Start it with dash dash port 3000 and dash dash verbose": (
        "Start it with --port 3000 and --verbose"
    ),
    "Add the dash dash no verify flag": "Add the --no-verify flag",
    "Pass dash dash format equals json": "Pass --format=json",
    "git push dash dash force with lease": "git push --force-with-lease",
    "Run pytest dash q dash x": "Run pytest -q -x",
    "git commit dash m": "git commit -m",
    "ls dash la": "ls -la",
    "Run npm test dash dash dash dash watch": "Run npm test -- --watch",
    # Files and paths.
    "Open slash src slash index dot ts": "Open /src/index.ts",
    "Open src slash index dot ts and fix the import": "Open src/index.ts and fix the import",
    "Look at index dot tsx.": "Look at index.tsx.",
    "Look at index dot t s x.": "Look at index.tsx.",
    "Edit config dot json and package dot json": "Edit config.json and package.json",
    "Add it to dot env": "Add it to .env",
    "Put it in the dot env file": "Put it in the .env file",
    "Dot env is missing the key": ".env is missing the key",
    "Add it to dot git ignore": "Add it to .gitignore",
    "Copy dot env dot example to dot env dot local": "Copy .env.example to .env.local",
    "Run dot slash scripts slash build dot sh": "Run ./scripts/build.sh",
    "Import it from dot dot slash utils slash dates": "Import it from ../utils/dates",
    "cd tilde slash work slash api": "cd ~/work/api",
    "Read slash etc slash hosts": "Read /etc/hosts",
    "Rebase on origin slash main": "Rebase on origin/main",
    "Check out feature slash login dash fix": "Check out feature/login-fix",
    "Delete star dot log": "Delete *.log",
    "Open src slash pascal case auth provider dot tsx": "Open src/AuthProvider.tsx",
    "The slash api slash users endpoint is slow": "The /api/users endpoint is slow",
    "git add dot": "git add .",
    "cd dot dot": "cd ..",
    # Members, dunders, versions, addresses.
    "Log it with console dot log": "Log it with console.log",
    "Read process dot env dot node underscore env": "Read process.env.node_env",
    "Set self dot retries to zero": "Set self.retries to zero",
    "Rename max underscore retries": "Rename max_retries",
    "Override underscore underscore init underscore underscore": "Override __init__",
    "Override dunder init": "Override __init__",
    "Upgrade to version 3 dot 12 dot 1": "Upgrade to version 3.12.1",
    "Open localhost colon 3000": "Open localhost:3000",
    "Open http colon slash slash localhost colon 8080 slash health": (
        "Open http://localhost:8080/health"
    ),
    "Use std colon colon vector": "Use std::vector",
    "It is on example dot com": "It is on example.com",
    # Symbols.
    "Wrap backtick user id backtick in quotes": "Wrap `user id` in quotes",
    "Run backtick npm test backtick first": "Run `npm test` first",
    "Rename backtick camel case user id backtick everywhere": "Rename `userId` everywhere",
    "Type open brace name close brace": "Type {name}",
    "Return open bracket close bracket": "Return []",
    "Call camel case get user open paren close paren": "Call getUser()",
    "Check that a double equals b": "Check that a == b",
    "Use triple equals here": "Use === here",
    "cat notes dot txt pipe grep todo": "cat notes.txt | grep todo",
    # The agent's own commands.
    "Slash compact": "/compact",
    "Slash clear": "/clear",
    "Then run slash review": "Then run /review",
    "Slash review the last commit": "/review the last commit",
    "The variable is snake case user id": "The variable is user_id",
    "The job is camel case settlement retry job": "The job is settlementRetryJob",
    "The class name is Pascal case user invite flow": "The class name is UserInviteFlow",
    "The function is camel case get user by id": "The function is getUserById",
    "Run deploy with dash dash preview dash only": "Run deploy with --preview-only",
    "Pass dash dash invite dash only": "Pass --invite-only",
    "Set all cap service underscore port": "Set SERVICE_PORT",
    "git checkout dash dash src slash index dot ts": "git checkout -- src/index.ts",
    "git checkout dash dash dash dash src slash index dot ts": "git checkout -- src/index.ts",
    "git restore dash dash readme dot md": "git restore -- readme.md",
    "rm dash dash file dot txt": "rm -- file.txt",
    "npm run test dash dash user dot spec dot ts": "npm run test -- user.spec.ts",
    "npm test dash dash config jest dot config dot js": "npm test --config jest.config.js",
    "npm run build dash dash output dot slash dist": "npm run build --output ./dist",
    # A flag that no list has, and the path that is its value.
    "npm run build dash dash outdir dot slash dist": "npm run build --outdir ./dist",
    "pytest dash dash rootdir dot slash tests": "pytest --rootdir ./tests",
    "npx jest dash dash rootdir dot slash packages": "npx jest --rootdir ./packages",
    "node dash dash require dot slash setup dot js": "node --require ./setup.js",
    "curl dash dash cacert dot slash ca dot pem https colon slash slash example dot com": (
        "curl --cacert ./ca.pem https://example.com"
    ),
    "claude dash dash settings dot slash settings dot json": "claude --settings ./settings.json",
    "make install dash dash prefix slash usr slash local": "make install --prefix /usr/local",
    "docker run dash dash volume slash tmp slash data": "docker run --volume /tmp/data",
    "npm run build dash dash outdir slash tmp": "npm run build --outdir /tmp",
    "git diff dash dash billing slash invoice dot py": "git diff -- billing/invoice.py",
    "npm test dash dash auth dot service dot ts": "npm test -- auth.service.ts",
    "npx eslint dash dash src slash app": "npx eslint -- src/app",
    "Open https colon slash slash api dot acme dot com": "Open https://api.acme.com",
    "Open https colon slash slash docs dot acme dot dev slash guide": "Open https://docs.acme.dev/guide",
    "curl https colon slash slash api dot acme dot io slash v1": "curl https://api.acme.io/v1",
    "Open https colon slash slash my dash app dot acme dot app": "Open https://my-app.acme.app",
    "https colon slash slash docs dot acme dot org is down": "https://docs.acme.org is down",
    "The prefix is https colon slash slash and then the host.": (
        "The prefix is https: slash slash and then the host."
    ),
    "git commit dash a dash m fix": "git commit -a -m fix",
    "git commit dash am fix": "git commit -am fix",
    "docker ps dash a dash q": "docker ps -a -q",
    "ls dash a dash l": "ls -a -l",
    "kubectl get pods dash A": "kubectl get pods -A",
    "grep dash i todo": "grep -i todo",
    "go build dash a": "go build -a",
    "go build dash a dot slash cmd": "go build -a ./cmd",
    "cat dash A notes dot txt": "cat -A notes.txt",
    "sort dash i names dot txt": "sort -i names.txt",
    "make dash i": "make -i",
    "git add dot and commit": "git add . and commit",
    "git add dot then commit": "git add . then commit",
    "cd dot dot and list the files": "cd .. and list the files",
    "kill dash 9 1234": "kill -9 1234",
    "head dash 20 notes dot txt": "head -20 notes.txt",
    "Rename user underscore data": "Rename user_data",
    "Open the data underscore loader module": "Open the data_loader module",
    "Set data underscore dir to temp": "Set data_dir to temp",
    "data underscore loader": "data_loader",
    "data underscore loader dot py": "data_loader.py",
    "The data underscore loader dot py file is broken": "The data_loader.py file is broken",
    "People underscore table dot sql": "People_table.sql",
    "Check out feature slash two factor login": "Check out feature/two factor login",
    "release slash one dot two dot three": "release/1.2.3",
    "Check out release slash two": "Check out release/2",
    "Check out release slash two and build it": "Check out release/2 and build it",
    "git diff main dot dot dot head": "git diff main...head",
    "git log main dot dot head": "git log main..head",
    "git log dash dash oneline main dot dot head": "git log --oneline main..head",
    "git diff dash dash stat main dot dot dot head": "git diff --stat main...head",
    "git diff dash dash stat dot dot slash src": "git diff --stat ../src",
    "git diff dash dash cached dot dot slash src": "git diff --cached ../src",
    "git diff dash dash name only dot dot slash src": "git diff --name-only ../src",
    "git log dash dash oneline dot dot slash docs": "git log --oneline ../docs",
    "Run git diff then cd dot dot and list the files": (
        "Run git diff then cd .. and list the files"
    ),
    "git log then cd dot dot then ls": "git log then cd .. then ls",
    "git reset head tilde one": "git reset HEAD~1",
    "Well dot dot dot maybe": "Well... maybe",
    "Call slash users slash colon ID": "Call /users/:id",
    "Call slash api slash V one slash users": "Call /api/v1/users",
    "claude dash dash max turns five": "claude --max-turns 5",
    "Run slash code review": "Run /code-review",
    "Slash security review the last commit": "/security-review the last commit",
    "Open localhost colon 3000 slash login": "Open localhost:3000/login",
    "Open localhost colon three thousand slash login": "Open localhost:3000/login",
    "Open localhost colon 3,000 slash login": "Open localhost:3000/login",
    "Open localhost colon eighty eighty": "Open localhost:8080",
    "Open localhost colon fifty one seventy three.": "Open localhost:5173.",
    "curl http colon slash slash localhost colon eighty eighty slash health": "curl http://localhost:8080/health",
    # The escape.
    "Write literal dash dash in the title": "Write dash dash in the title",
}

PROSE = (
    "The camel case was heavy.",
    "The camel case broke when it fell off the truck.",
    "Camel case is easier to read.",
    "We use camel case for functions and snake case for columns.",
    "I prefer camel case names.",
    "Use camel case everywhere.",
    "Convert it to camel case.",
    "Convert everything to snake case, please.",
    "Is it camel case or snake case?",
    "The snake case study was dull.",
    "Our style guide wants kebab case file names.",
    "Kebab case file names look better.",
    "We use snake case database columns.",
    "Camel case makes sense here.",
    "Pascal case wins for components.",
    "Write it in camel case because the linter wants it.",
    "Camel case, not snake case.",
    "In the snake case the zoo lost its appeal.",
    "Dot the i's and cross the t's.",
    "Connect the dots.",
    "The red dot moved across the screen.",
    "She wore a polka dot dress.",
    "He arrived on the dot.",
    "A dot on the map marks the office.",
    "Compute the dot product of both vectors.",
    "Use dot notation for the lookup.",
    "The dot com bubble burst in 2000.",
    "Each dot is one build.",
    "Put a dot after the name.",
    "Dot said she would call back.",
    "There was a slash in the budget.",
    "They want to slash prices by half.",
    "Slash the deadline by two weeks.",
    "We should slash costs before June.",
    "Slash public spending and see what happens.",
    "Use a slash between the words.",
    "The slash key is stuck.",
    "A forward slash goes at the end.",
    "Slash and burn is not a strategy.",
    "It can read slash write at the same time.",
    "Make a dash for the door.",
    "He made a mad dash for the train.",
    "Add a dash of salt.",
    "We dash off a note every Friday.",
    "Put a dash between the two words.",
    "Dash is a good name for a dog.",
    "I want to underscore the point.",
    "The results underscore the need for tests.",
    "Studies underscore risks we ignored.",
    "Let me underscore that this is urgent.",
    "It only underscores the problem.",
    "Use an underscore in the name.",
    "The underscore is easy to miss.",
    "Open the bracket on the wall.",
    "Brace yourself for the release.",
    "He opened a brace of beers.",
    "The tax bracket changed this year.",
    "Pipe it into the drain.",
    "The pipe burst last night.",
    "A pipe head came loose.",
    "The backtick key is under escape.",
    "Put a backtick on each side.",
    "Remove the open brace on line four.",
    "The function returns a list of users.",
    "Please run the tests and tell me what fails.",
    "The star of the show was late.",
    "Tilde is hard to find on this keyboard.",
    "The hyphen is optional.",
    "Use a hyphen between the words.",
    "Both teams equals twelve people.",
    "The constant case of the flu wore her down.",
    "In case the build fails, call me.",
    "Just in case user ids change, keep both.",
    "Case closed.",
    "Look at the time, it is three thirty.",
    "I dot my notes with stars.",
    "Origin stories and main characters bore me.",
    "We have a slash code review process.",
    "He said the head tilde one is odd.",
    "Run it with the limit of five people.",
    "It is late. Our data underscore growing demand.",
    "Claude dash a few things.",
    "Claude dash a question.",
    "Go dash I insist.",
    "Java dash a language I like.",
    "Let's go dash a walk would help.",
    "We use git dash I like it.",
    "We went head dash 10 minutes later he won.",
    "Kill the dash 9 entry.",
    "Go over what we add dot and be done.",
    "The output is snake case json.",
    "The files are kebab case per the style guide.",
    "The keys are camel case right now.",
    "The api response is camel case json keys.",
    "The convention is camel case everywhere.",
    "The default is snake case across the board.",
    "The name is camel case, like the rest.",
    "The result is snake case too.",
    "The sign said all cap letters.",
)


@pytest.mark.parametrize(("said", "written"), CODE.items())
def test_code_said_aloud_is_written_as_code(said: str, written: str) -> None:
    assert normalize_text(said, code=True) == written


@pytest.mark.parametrize("said", PROSE)
def test_prose_comes_through_untouched(said: str) -> None:
    assert spoken_code(said) == said
    assert normalize_text(said, code=True) == said


@pytest.mark.parametrize("said", CODE)
def test_nothing_is_written_as_code_unless_asked(said: str) -> None:
    from talkies.spoken_marks import keep_mentions, release

    plain = normalize_text(said, spoken_commands=False)
    assert plain == release(keep_mentions(plain)) or "literal" in plain
    assert "_" not in plain and "--" not in plain and "`" not in plain


def test_a_long_dictation_costs_little() -> None:
    said = " ".join([*CODE, *PROSE])
    spoken_code(said)
    clock = time.perf_counter()
    for _ in range(5):
        spoken_code(said)
    words = len(said.split())
    assert (time.perf_counter() - clock) / 5 < 0.00025 * words  # 150 words: under 40 ms, anywhere


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("Read all caps service underscore api underscore key now.", "Read SERVICE_API_KEY now."),
        ("Use all caps App underscore id, then stop.", "Use APP_ID, then stop."),
        ("Set all caps http_port to zero", "Set HTTP_PORT to zero"),
        (
            "Please use version underscore one as the example.",
            "Please use version_one as the example.",
        ),
        ("Run with double dash log dash level equals debug.", "Run with --log-level=debug."),
        (
            "Add double dash create dash test dash files only after review.",
            "Add --create-test-files only after review.",
        ),
        ("Run with double-dash verbose", "Run with --verbose"),
        ("Try dash dash no dash cache and dash dash port 1234", "Try --no-cache and --port 1234"),
        ("Open lib slash v3 underscore one underscore zero dot json", "Open lib/v3_1_0.json"),
        (
            "Read files slash two zero two seven underscore zero one underscore init dot sql",
            "Read files/2027_01_init.sql",
        ),
        ("Open src slash test dash one zero two four, please.", "Open src/test-1024, please."),
    ],
)
def test_developer_spelling_in_both_code_paths(said, expected):
    for commands in (False, True):
        assert normalize_text(said, code=True, spoken_commands=commands) == expected
    assert normalize_text(said, code=False, spoken_commands=False) == said


@pytest.mark.parametrize(
    "said",
    [
        "The results underscore one basic point.",
        "The names are all caps and separated by spaces.",
        "I heard all caps in the instructions.",
        "The double-dash punctuation looks odd.",
        "We saw a double dash near the finish.",
        "The runners dash two three times a week.",
        "Check one slash two for me.",
        "The file is route_one or route_two.",
    ],
)
def test_extra_code_cues_leave_ordinary_words_alone(said):
    assert spoken_code(said) == said


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("Write literal all caps api_key here.", "Write all caps api_key here."),
        ("Use literal double-dash verbose here.", "Use double-dash verbose here."),
        ("Use literal double dash verbose here.", "Use double dash verbose here."),
        ("git push dash dash force dash with dash lease", "git push --force-with-lease"),
        ("git push dash dash force dash with lease", "git push --force-with-lease"),
        ("git push dash dash force with dash lease", "git push --force-with-lease"),
        ("Use dash dash set dash upstream dash to origin", "Use --set-upstream-to origin"),
    ],
)
def test_explicit_flag_components_and_literal_escapes(said, expected):
    assert normalize_text(said, code=True, spoken_commands=False) == expected


@pytest.mark.parametrize("code", [False, True])
@pytest.mark.parametrize(
    ("said", "written"),
    [
        ("Open localhost colon 5173.", "Open localhost:5173."),
        ("Open localhost colon 3,000", "Open localhost:3000"),
        ("Open localhost colon three thousand", "Open localhost:3000"),
        ("Open localhost colon eighty eighty please", "Open localhost:8080 please"),
        ("Ping 127.0.0.1 colon 8080", "Ping 127.0.0.1:8080"),
        ("Two hosts colon 3000 users each", "Two hosts: 3000 users each"),
    ],
)
def test_a_port_is_written_against_its_host_in_every_mode(said, written, code) -> None:
    assert normalize_text(said, code=code, numbers=True) == written
    assert normalize_text(said, spoken_commands=False) == said


def test_what_a_number_after_localhost_counts_is_no_port() -> None:
    said = "On localhost colon twenty users saw it"
    assert normalize_text(said, numbers=True) == "On localhost: twenty users saw it"
