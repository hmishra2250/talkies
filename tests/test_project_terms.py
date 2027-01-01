"""Names spelled as the project in front spells them. Every project here is invented."""

import time
from pathlib import Path

import pytest

from talkies.project_terms import (
    Name,
    Project,
    WrittenBefore,
    apply_project_terms,
    apply_written_before,
    everyday_word,
)
from talkies.text import normalize_text

FILES = (
    "README.md",
    "package.json",
    "vite.config.ts",
    ".gitignore",
    "src/AuthProvider.tsx",
    "src/index.ts",
    "src/app.tsx",
    "src/hooks/useSessionHook.ts",
    "src/hooks/useDebouncedValue.ts",
    "src/components/UserProfile.tsx",
    "src/components/OrderTable.tsx",
    "src/components/date-range-picker.tsx",
    "src/components/date-range-picker.test.tsx",
    "src/lib/cache_manager.py",
    "src/lib/order_total.py",
    "src/lib/session_store.py",
    "src/pages/checkout/index.ts",
    "src/pages/checkout/PaymentForm.tsx",
    "tests/test_order_total.py",
    "docs/getting-started.md",
)
IDENTIFIERS = [
    "chatgpt",
    "AcmeRepl",
    "githubStars",
    "typescript",
    "created_at",
    "systemAudio",
    "clipboardManager",
    "MAC_APP_STORE",
    "EnvironmentVariables",
    "shouldShow",
    "readOnly",
    "copyAgain",
    "copyAgainKey",
    "apiEndpoint",
    "useSessionHook",
    "useDebouncedValue",
    "AuthProvider",
    "UserProfile",
    "updateUserProfile",
    "fetchOpenOrders",
    "parse_order_total",
    "order_total_cents",
    "MAX_RETRY_COUNT",
    "SessionStore",
    "session_store",
    "createOrder",
    "getUserById",
    "isLoading",
    "handleSubmit",
    "onClose",
    "OrderTable",
    "PaymentForm",
    "userId",
    "orderId",
    "cacheManager",
    "CacheManager",
    "refreshToken",
    "deleteAccount",
    "openFile",
    "lastWeek",
    "runTests",
    "fixBug",
    "OAuthClient",
    "validateJwtToken",
    "ctxManager",
    "retry_with_backoff",
]


@pytest.fixture(scope="module")
def shop() -> Project:
    names = [Name(path.rpartition("/")[2], "file", path) for path in FILES]
    folders = dict.fromkeys(
        "/".join(path.split("/")[:depth])
        for path in FILES
        for depth in range(1, path.count("/") + 1)
    )
    names += [Name(path.rpartition("/")[2], "folder", path) for path in folders]
    names += [Name("fix/checkout-redirect", "branch"), Name("main", "branch")]
    names += [Name("react-query", "package"), Name("@tanstack/react-table", "package")]
    names += [Name(text, "identifier") for text in IDENTIFIERS]
    return Project.of(Path("/work/shop"), names)


SAID = {
    # A file, with its ending said.
    "Open auth provider dot tsx": "Open AuthProvider.tsx",
    "Open auth provider.tsx and read it.": "Open AuthProvider.tsx and read it.",
    "Look at off provider dot tsx": "Look at AuthProvider.tsx",
    "The bug is in cash manager dot py.": "The bug is in cache_manager.py.",
    "Compare order table dot tsx with user profile dot tsx": (
        "Compare OrderTable.tsx with UserProfile.tsx"
    ),
    "Change date range picker dot tsx, then stop.": "Change date-range-picker.tsx, then stop.",
    "Edit vite config dot ts": "Edit vite.config.ts",
    "Edit vite dot config dot ts": "Edit vite.config.ts",
    "Run test order total dot py": "Run test_order_total.py",
    "Update readme dot md": "Update README.md",
    "Update Readme.md": "Update README.md",
    "Look in source, I mean src slash index dot ts": "Look in source, I mean src/index.ts",
    "Fix src slash components slash order table dot tsx": "Fix src/components/OrderTable.tsx",
    "Fix src/components/order table.tsx": "Fix src/components/OrderTable.tsx",
    # A name, with a word that says what it is.
    "The user profile component is slow": "The UserProfile component is slow",
    "Call the get user by id function": "Call the getUserById function",
    "The update user profile function throws": "The updateUserProfile function throws",
    "Rename the order total cents column": "Rename the order_total_cents column",
    "Raise the max retry count constant": "Raise the MAX_RETRY_COUNT constant",
    "The session store class leaks": "The SessionStore class leaks",
    "Add a prop to the payment form component": "Add a prop to the PaymentForm component",
    "Check the fix checkout redirect branch": "Check the fix/checkout-redirect branch",
    "Check out fix slash checkout dash redirect": "Check out fix/checkout-redirect",
    # A name whose own words are not everyday ones, or that only a name would be said like.
    "Wrap the app in auth provider": "Wrap the app in AuthProvider",
    "Wrap the app in the off provider": "Wrap the app in the off provider",
    "Call use session hook in the header": "Call useSessionHook in the header",
    "Move it into use debounced value": "Move it into useDebouncedValue",
    "Why does validate jwt token fail?": "Why does validateJwtToken fail?",
    "Test parse order total with an empty cart": "Test parse_order_total with an empty cart",
    # As Parakeet wrote it when these were read out to it.
    "It fails in test order total dot pi.": "It fails in test_order_total.py.",
    "Look in source slash component slash order table dot tsx.": (
        "Look in src/components/OrderTable.tsx."
    ),
    "Move it into use devounced value and stop": "Move it into useDebouncedValue and stop",
    "Set max retry count to 5.": "Set MAX_RETRY_COUNT to 5.",
    "Why does validate JWT token fail?": "Why does validateJwtToken fail?",
    # Half written as code by the recogniser.
    "Why is authProvider mounted twice?": "Why is AuthProvider mounted twice?",
    "Use Authprovider here": "Use AuthProvider here",
    "Add an index on the createdAt column.": "Add an index on the created_at column.",
    "Rename OrderTotalCents please": "Rename order_total_cents please",
}
LEAVE = (
    "Update user profile pages before the launch.",
    "Create order forms for the shop.",
    "Please create order in this mess.",
    "Delete account details we no longer need.",
    "Open file one and read it.",
    "It broke last week and nobody noticed.",
    "Run tests and fix bug reports as they come.",
    "The user id is missing.",
    "The cache manager is a person in this story.",
    "Is loading slow for you as well?",
    "Refresh token rotation is worth reading about.",
    "On close inspection the table was scratched.",
    "Handle submit errors with a message.",
    "The main reason is the index.",
    "We have a user profile and an order table on paper.",
    "Our session store of snacks ran out.",
    "The app is slow and the source is messy.",
    "I read the docs and the tests.",
    "Add tests for the components in the library.",
    "The payment form was signed on Tuesday.",
    "Getting started is the hard part.",
    "Pick a date range picker colour later.",
    "The checkout page needs an index.",
    "Get user by ID cards at the door.",
    "Retry with backoff when the network drops.",
    "Fetch open orders from the kitchen, please.",
    "She opened the file on her desk.",
    "My profile photo is out of date.",
    "The order total was forty pounds.",
    "Lib Dems won the seat.",
    # Brands, titles and compounds that the project happens to spell its own way.
    "Paste it into ChatGPT and see.",
    "Acmerepl does not train on your notes.",
    "Tidy my GitHub Stars tonight.",
    "TypeScript is fine by me.",
    "The Mac App Store takes a cut.",
    "Read the page called Environment Variables Reference.",
    "It sits in a read-only folder.",
    "The system audio helper crashed.",
    "Get a clipboard manager for that.",
    "The list should show table names.",
    "Look at the copy again key.",
    "Your change adds an API endpoint.",
)
# About some other project: none of these names are the shop's.
ELSEWHERE = (
    "Open render queue dot cpp and look at the loop.",
    "The audio mixer class drops frames.",
    "Call set gain in the audio callback function.",
    "Rename parse header to read header.",
    "Use session tokens rather than cookies in the gateway.",
    "The auth service lives in another repo.",
    "Look at src slash mixer slash bus dot rs.",
    "The provider component needs a key.",
    "Move the user service to its own package.",
    "The retry count variable is never read.",
)


@pytest.mark.parametrize(("said", "written"), SAID.items())
def test_a_name_is_spelled_as_the_project_has_it(shop: Project, said: str, written: str) -> None:
    assert apply_project_terms(said, shop) == written


@pytest.mark.parametrize("said", LEAVE + ELSEWHERE)
def test_ordinary_words_are_left_alone(shop: Project, said: str) -> None:
    assert apply_project_terms(said, shop) == said


def test_with_code_said_aloud(shop: Project) -> None:
    def write(said: str, **words) -> str:
        return normalize_text(said, code=True, project=shop, **words)

    assert write("Open src slash auth provider dot tsx") == "Open src/AuthProvider.tsx"
    assert write("Look at app dot tsx dash dash fix") == "Look at app.tsx --fix"
    # A case that was asked for is the user's choice, whatever the project does.
    assert write("Call it camel case created at") == "Call it createdAt"
    # Where a cased name ends is settled by a name that exists.
    assert write("Rename snake case order total cents now") == "Rename order_total_cents now"
    # The user's own dictionary wins.
    assert write("The user profile component", vocabulary=["User Profile"]) == (
        "The user profile component"
    )


@pytest.mark.parametrize("code", [False, True])
def test_a_path_said_aloud_is_the_file_there_is(code: bool) -> None:
    """Joined as code it has "_" and "-" already, and may still differ in its capitals."""

    files = ["reports/canary/Summary_Q3.json", "src/components/Date-Picker.tsx"]
    names = [Name(path.rpartition("/")[2], "file", path) for path in files]
    project = Project.of(Path("/work/reports"), names)
    for said, written in {
        "Open reports slash canary slash summary underscore q3 dot json": f"Open {files[0]}",
        "Open report slash canary slash summary underscore q3 dot json": f"Open {files[0]}",
        "Open src slash components slash date dash picker dot tsx": f"Open {files[1]}",
    }.items():
        assert normalize_text(said, code=code, project=project) == written
    assert "created_at" in normalize_text("Use snake case created at", code=True, project=project)


@pytest.mark.parametrize("code", [False, True])
def test_a_path_with_another_sign_is_another_file(code: bool) -> None:
    files = ["src/user-service.ts", "lib/user-service.ts", "src/orderTotal.ts"]
    names = [Name(path.rpartition("/")[2], "file", path) for path in files]
    project = Project.of(Path("/work/shop"), names)
    for said in (
        "Rename src/user-service.ts to src/user_service.ts",
        "Create lib/user_service.ts",
        "Create user_service.ts",
        "Create src/order_total.ts",
    ):
        assert normalize_text(said, code=code, project=project) == said
    written = normalize_text("Open src/User-Service.ts", code=code, project=project)
    assert written == "Open src/user-service.ts"
    if code:
        said = "Create src slash user underscore service dot ts"
        assert normalize_text(said, code=True, project=project) == "Create src/user_service.ts"


def test_without_a_project_nothing_changes() -> None:
    said = "Open auth provider dot tsx"
    assert apply_project_terms(said, None) == said
    assert apply_project_terms(said, Project.of(Path("/work/empty"), [])) == said
    assert apply_project_terms("", None) == ""


def test_two_spellings_as_common_as_each_other_are_left(shop: Project) -> None:
    # The project has cacheManager and CacheManager, and nothing says which.
    said = "Look at how cache manager works"
    assert apply_project_terms(said, shop) == said
    assert "CacheManager class" in apply_project_terms("Open the cache manager class", shop)
    assert "cacheManager variable" in apply_project_terms("Set the cache manager variable", shop)


def test_no_part_of_a_name_that_may_not_be_meant() -> None:
    names = [Name("showRecordingTimer", "identifier"), Name("show_recording_timer", "identifier")]
    project = Project.of(Path("/work/timer"), [*names, Name("RecordingTimer", "identifier")])
    said = "The show recording timer function is slow."
    assert apply_project_terms(said, project) == said
    assert "a RecordingTimer class" in apply_project_terms("Add a recording timer class", project)


def test_the_same_without_a_system_word_list(shop: Project, monkeypatch) -> None:
    """Many Linux machines have none: what proved itself by an unusual word is then left, and
    nothing more is changed than with one."""

    from talkies import text

    monkeypatch.setattr(text, "_COMMON", set())
    monkeypatch.setattr(text, "_LISTED_NAMES", set())
    for said in LEAVE + ELSEWHERE:
        assert apply_project_terms(said, shop) == said
    for said, written in SAID.items():
        assert apply_project_terms(said, shop) in (said, written)
    assert apply_project_terms("Open auth provider dot tsx", shop) == "Open AuthProvider.tsx"
    assert "UserProfile component" in apply_project_terms("the user profile component", shop)


class TestMentions:
    @pytest.mark.parametrize(
        ("said", "written"),
        [
            ("Read at file auth provider and stop.", "Read @src/AuthProvider.tsx and stop."),
            ("Look at file payment form.", "Look at @src/pages/checkout/PaymentForm.tsx."),
            ("Fix at file cache manager dot py", "Fix @src/lib/cache_manager.py"),
            # The test beside it is not the file that was meant.
            ("At file date range picker", "@src/components/date-range-picker.tsx"),
            # Two files are called index.ts; there is no billing form.
            ("Read at file index", "Read at file index"),
            ("Read at file billing form", "Read at file billing form"),
        ],
    )
    def test_a_file_that_exists_once(self, shop: Project, said: str, written: str) -> None:
        assert apply_project_terms(said, shop, mentions=True) == written

    def test_only_when_asked(self, shop: Project) -> None:
        assert "@" not in apply_project_terms("Read at file auth provider", shop)

    def test_the_path_is_from_the_terminals_folder(self, tmp_path: Path) -> None:
        (tmp_path / "src/lib").mkdir(parents=True)
        project = Project.of(tmp_path.resolve(), [Name("api.ts", "file", "src/lib/api.ts")])
        write = lambda folder: apply_project_terms(  # noqa: E731
            "at file api", project, mentions=True, directory=folder
        )
        assert write(tmp_path / "src") == "@lib/api.ts"
        assert write(tmp_path / "src/lib") == "@api.ts"


def test_a_long_dictation_and_a_large_project_are_quick() -> None:
    names = [
        Name(f"{one}{two.title()}{three.title()}", "identifier")
        for one in (
            "fetch",
            "order",
            "user",
            "cache",
            "auth",
            "queue",
            "date",
            "parse",
            "row",
            "ctx",
        )
        for two in (
            "total",
            "open",
            "form",
            "list",
            "page",
            "state",
            "table",
            "token",
            "view",
            "item",
        )
        for three in (f"part{n}" for n in range(50))
    ]
    project = Project.of(Path("/work/large"), names)
    assert len(names) == 5000
    said = "Look at the user form and the order table, then fetch open orders from the cache page. "
    said = " ".join((said * 10).split()[:150])
    normalize_text(said, code=True, project=project)
    times = []
    for _ in range(9):
        started = time.perf_counter()
        normalize_text(said, code=True, project=project)
        times.append(time.perf_counter() - started)
    # Under 10 ms is the aim, met several times over; the bound allows for a busy machine.
    assert sorted(times)[4] < 0.05


class TestChanged:
    def test_what_was_changed_is_said(self, shop) -> None:
        changed: list[tuple[str, str]] = []
        written = normalize_text(
            "Open auth provider dot tsx and at file order table",
            code=True,
            project=shop,
            mentions=True,
            changed=changed,
        )
        assert written == "Open AuthProvider.tsx and @src/components/OrderTable.tsx"
        assert changed == [
            ("at file order table", "@src/components/OrderTable.tsx"),
            ("auth provider.tsx", "AuthProvider.tsx"),
        ]

    def test_nothing_changed(self, shop) -> None:
        changed: list[tuple[str, str]] = []
        apply_project_terms("Thanks, see you on Monday.", shop, changed=changed)
        assert changed == []

    def test_words_the_user_wants_left_are_left(self, shop) -> None:
        said = "rename the user profile component"
        assert apply_project_terms(said, shop) == "rename the UserProfile component"
        for heard in ("user profile", "User  Profile", "user-profile"):
            assert apply_project_terms(said, shop, leave=[heard]) == said
        # Only those words: with its ending it was surely the file.
        assert apply_project_terms("open user profile.tsx", shop, leave=["user profile"]) == (
            "open UserProfile.tsx"
        )


def test_everyday_words_that_older_word_lists_lack(monkeypatch) -> None:
    from talkies import text

    monkeypatch.setattr(text, "_COMMON", {"the"})
    monkeypatch.setattr(text, "_LISTED_NAMES", set())
    assert [word for word in ("toolkit", "email", "backend") if not everyday_word(word)] == []


class TestTranscribedAgain:
    """The names of the first time, from what History noted; the project isn't there any more."""

    PAIRS = (
        ("auth provider.tsx", "AuthProvider.tsx"),
        ("order total", "order_total"),
        ("at file user profile", "@src/components/UserProfile.tsx"),
    )

    def again(self, text: str, before: str = "", **options) -> str:
        return apply_written_before(text, WrittenBefore(self.PAIRS, before), **options)

    def test_the_same_words_get_the_same_names(self) -> None:
        said = "Open Auth provider.tsx. The order total is wrong."
        assert self.again(said) == "Open AuthProvider.tsx. The order_total is wrong."

    @pytest.mark.parametrize(
        "text",
        [
            "Open other provider.tsx, it was misheard.",
            "The border total and the order totals.",
            "Look in src/auth provider.tsx and order total.py here.",
        ],
    )
    def test_other_words_and_parts_of_paths_stay(self, text: str) -> None:
        assert self.again(text) == text

    def test_what_the_user_turned_off_stays_as_said(self) -> None:
        text = "open auth provider.tsx for the order total"
        assert self.again(text, leave=["Order total"]) == (
            "open AuthProvider.tsx for the order total"
        )
        assert self.again(text, keep=["order total"]) == "open AuthProvider.tsx for the order total"

    def test_files_are_mentioned_only_while_that_is_on(self) -> None:
        said = "look at file user profile"
        assert self.again(said) == said
        assert self.again(said, mentions=True) == "look at @src/components/UserProfile.tsx"

    def test_words_that_were_left_as_said_are_left_again(self) -> None:
        """ "The order total" was a sum in one place and the function in the other."""

        before = "The order total is off, so fix order_total here."
        said = "The order total is off so fix order total here."
        assert self.again(said, before) == "The order total is off so fix order_total here."
        # Said once more than then: which is which can't be told.
        more = said + " And the order total."
        assert self.again(more, before) == more
        # Not written the last time, while it was turned off: that says nothing of now.
        assert self.again("Fix order total.", "Fix order total.") == "Fix order_total."

    def test_two_names_for_the_same_words_are_not_guessed_between(self) -> None:
        pairs = (("user profile", "UserProfile"), ("user profile", "user_profile"))
        assert apply_written_before("the user profile", WrittenBefore(pairs)) == "the user profile"

    def test_after_the_code_and_the_marks_as_the_first_time(self) -> None:
        said = "open auth provider dot tsx comma please"
        before = WrittenBefore(self.PAIRS)
        assert normalize_text(said, code=True, before=before) == "open AuthProvider.tsx, please"
