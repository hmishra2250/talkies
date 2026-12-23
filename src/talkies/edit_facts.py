"""What a piece of text states: its numbers, dates, names, links, identifiers, negations and
content words, in forms that can be compared (see edit_guard, which does the comparing).

The same fact is written many ways: "twenty five" and "25", "three thirty" and "3:30", "fifty
thousand" and "50,000", "पंद्रह हज़ार" and "15,000". So a number is read as every figure it could
stand for, and a word by its stem. English, Hindi and Hinglish (Hindi in Latin letters) are known;
other languages are compared word for word.

What is certain and what is only possible are kept apart. "One", "second", "do" (Hindi for two)
and "May" may or may not be a number or a month: nothing is demanded of them, but they do
account for a "1" or a "2" in the edit.

No model, no files, no network: a dictation of 300 words is read in about a millisecond.
"""

from __future__ import annotations

import re
import unicodedata
from decimal import Decimal
from functools import cached_property, lru_cache
from typing import NamedTuple

# ---- words ------------------------------------------------------------------------------------


def word_set(words: str) -> frozenset[str]:
    return frozenset(words.split())


def listed(words: str) -> list[str]:
    return words.split()


_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_SPELLINGS = str.maketrans({"’": "'", "‘": "'", "़": None, "ँ": "ं", "\u200c": None, "\u200d": None})


# "Dont", "shouldnt": a "not" that speech models and people write without its apostrophe.
_BARE_NOT = {
    word.replace("'", ""): word
    for word in (
        "don't", "doesn't", "didn't", "isn't", "aren't", "wasn't", "weren't", "hasn't", "haven't",
        "hadn't", "won't", "wouldn't", "can't", "couldn't", "shouldn't", "mustn't", "needn't",
        "ain't", "mightn't",
    )
}  # fmt: skip


@lru_cache(maxsize=8192)
def fold(word: str) -> str:
    """A word as compared: no case, one apostrophe, and Hindi's spelling variants (a nukta,
    पाँच and पांच) as one."""

    if word.isascii():
        return _BARE_NOT.get(word.lower(), word.lower())
    return unicodedata.normalize("NFC", unicodedata.normalize("NFD", word).translate(
        _SPELLINGS)).casefold()  # fmt: skip


def _hindi(words: str) -> frozenset[str]:
    return frozenset(fold(word) for word in words.split())


# Grammar: an edit may add, drop or change these as it mends a sentence. What some of them carry
# (who, whether, how certain) is checked by the groups further down.
FUNCTION = (
    word_set(
        """
            a an the this that these those there here it its it's i me my mine myself we us our
            ours you your yours he him his she her hers they them their theirs one ones who whom
            whose which what when where why how and or but so nor yet if then than as at by for
            from in into of off on onto out over to too up down with about against between through
            during via per be am is are was were been being do does did done doing have has had
            having will would shall should can could may might must ought not no n't let let's
            lets also just even very really quite rather some any anything anybody anyone anywhere
            everything everybody everyone someone somebody somewhere such own same other another
            much many more most less few lot lots because since while though although however
            therefore thus hence whether either neither both each all again already still now ever
            else back away around i'm i'll i've i'd you're you'll you've you'd he's he'll he'd
            she's she'll she'd we're we'll we've we'd they're they'll they've they'd that's
            that'll there's here's what's who's where's when's how's why's isn't aren't wasn't
            weren't don't doesn't didn't haven't hasn't hadn't won't wouldn't can't cannot
            couldn't shouldn't mustn't mightn't needn't ain't gonna wanna gotta gimme lemme kinda
            sorta cause 'cause cuz cos til till going get gets got getting gotten s t re ve ll d m
            o'clock baje
        """
    )
    | _hindi(
        """
            है हैं था थी थे हो हूँ हुआ हुई हुए होगा होगी होंगे का की के को से में पर और या तो भी
            ही कि जो यह ये वह वो वे इस उस इन उन इसे उसे उसने इसने उन्हें इन्हें उनको इनको उसको
            इसको उसका उसकी उसके इसका इसकी इसके उनका उनकी उनके मैं मैंने मुझे मुझको मेरा मेरी मेरे
            हम हमने हमें हमको हमारा हमारी हमारे तुम तुमने तुम्हें तुमको तुम्हारा तुम्हारी तुम्हारे
            लोग आप आपने आपको आपका आपकी आपके अपना अपनी अपने ने एक कुछ कोई रहा रही रहे गया गई गए गयी
            गये दिया दी दिए लिया ली लिए लेकिन मगर क्योंकि इसलिए अगर जब तब तक अब फिर वाला वाली वाले
            साथ लगा
        """
    )
    | word_set(
        """
            hai hain tha thi the ho hoon hun hua hui hue hoga hogi honge ka ki ke ko se mein mai
            main me par pe aur ya to toh bhi hi ye yeh yah wo woh vo wah is us in un ise use usne
            isne unhe inhe unko inko usko isko uska uski uske iska iski iske unka unki unke maine
            mujhe mujhko mera meri mere hum humne hume humein humko hamara hamari hamare tum tumne
            tumhe tumko tumhara tumhari tumhare aap aapne aapko aapka aapki aapke apna apni apne
            ne ek kuch koi raha rahi rahe gaya gayi gaye diya di diye liya li liye lekin magar
            kyunki kyonki isliye agar jab tab tak ab phir fir wala wali wale saath lein dein lo
            len le karna karne kare karein
        """
    )
)

# Words that are Hindi and hardly ever English: two of them make a text Hinglish.
_HINGLISH = word_set(
    """
        hai hain tha thi hoon hua hui hoga hogi ka ki ke ko se mein aur bhi ye yeh wo woh uska
        uski usko mujhe mera meri hum tum aap kya kyun nahi nahin mat raha rahi rahe gaya gayi
        wala wali kar karo karna lekin abhi toh
    """
)

# Said out of habit: dropping them loses nothing.
FILLER = (
    word_set(
        """
            um umm uh uhh uhm er erm hmm hm mm ah oh eh like basically actually literally honestly
            obviously essentially well okay ok alright right yeah yep yup anyway anyways hey know
            mean guess think say saying kind sort thing things stuff something whatever trying
            please simply wait sorry rather scratch strike correction rephrase point supposed see
            listen look
        """
    )
    | _hindi("मतलब ना न हाँ हां अरे यार अच्छा ठीक बस चलो सॉरी वैसे असल")
    | word_set(
        "matlab na naa haan han arre are yaar yar accha acha achha theek thik bas chalo waise asal"
        " yaani"
    )
)

# Verbs so general that mending the grammar swaps one for another ("do a meeting", "hold a...").
LIGHT = word_set("make take give go come put keep hold say tell told said need want use used able")

STEMS = {
    word: root
    for root, forms in {
        "go": "goes went gone", "come": "came", "take": "took taken", "give": "gave given",
        "make": "made", "say": "said", "tell": "told", "send": "sent", "write": "wrote written",
        "buy": "bought", "bring": "brought", "think": "thought", "run": "ran", "see": "saw seen",
        "know": "knew known", "find": "found", "leave": "left", "pay": "paid", "eat": "ate eaten",
        "break": "broke broken", "speak": "spoke spoken", "drive": "drove driven", "build": "built",
        "lose": "lost", "meet": "met", "sell": "sold", "teach": "taught", "catch": "caught",
        "feel": "felt", "keep": "kept", "sleep": "slept", "hold": "held", "begin": "began begun",
        "choose": "chose chosen", "forget": "forgot forgotten", "fall": "fell fallen",
        "fly": "flew flown", "grow": "grew grown", "throw": "threw thrown", "show": "shown",
        "wake": "woke woken", "wear": "wore worn", "win": "won", "spend": "spent", "lend": "lent",
        "stick": "stuck", "fight": "fought", "hang": "hung", "freeze": "froze frozen",
        "steal": "stole stolen", "child": "children kid kids", "person": "people persons",
        "man": "men", "woman": "women", "foot": "feet", "tooth": "teeth", "good": "better best",
        "bad": "worse worst", "understand": "understood", "become": "became", "stand": "stood",
        "sit": "sat", "drink": "drank drunk", "sing": "sang sung", "swim": "swam swum",
        "ring": "rang rung", "hear": "heard", "mean": "meant", "shake": "shook shaken",
        "hide": "hid hidden", "ride": "rode ridden", "rise": "rose risen", "draw": "drew drawn",
        "lead": "led", "deal": "dealt", "dig": "dug", "feed": "fed", "shoot": "shot",
        "tear": "tore torn", "bite": "bit bitten", "blow": "blew blown", "shrink": "shrank",
        "ok": "okay alright", "until": "til till", "percent": "percentage",
        "mom": "mum mummy mommy",
        "use": "using used uses", "die": "died dies dying dead", "lie": "lying lay",
    }.items()
    for word in forms.split()
}  # fmt: skip

_NOT_ADVERBS = word_set("reply apply supply family early daily imply multiply assembly rely")
_VOWEL_SIGNS = "ािीुूृेैोौंःआइईउऊएओ"


# Relations whose last vowel says which one is meant ("chacha", "chachi"), not the grammar.
KIN = word_set(
    "chacha chachi mama mami beta beti dada dadi nana nani ladka ladki bhanja bhanji"
) | _hindi("चाचा चाची मामा मामी बेटा बेटी दादा दादी नाना नानी लड़का लड़की भांजा भांजी")


# Who is meant, though no capital says so: an edit that loses one has lost a name.
RELATIONS = word_set(
    "papa mummy mumma mom mum dad daddy didi bhaiya sister brother mother father son daughter wife"
    " husband aunt uncle grandma grandpa grandmother grandfather boss manager landlord"
) | _hindi("पापा मम्मी माँ पिताजी दीदी भैया बहन भाई पति पत्नी")


@lru_cache(maxsize=8192)
def roman_stem(word: str) -> str:
    """A Hindi word in Latin letters without the ending that gender and number change ("aaya"
    and "aayi", "karenge" and "karegi"). Only for a text known to be Hinglish: in English it
    would make "data" and "date" one."""

    if word in KIN or not word.isascii() or len(word) < 4:
        return word
    return re.sub(r"(?:e?n?g[aei]|y?(?:aa|ee|ei?n|iye|[aeio]))$", "", word) or word


@lru_cache(maxsize=8192)
def stem(word: str) -> str:
    """The part of a folded word its other forms share: "fixes", "fixed" and "fixing" are one,
    as are "organise" and "organize", "भेजो" and "भेजना". Only for comparing two texts."""

    word = word.removesuffix("'s").replace("'", "")
    if word in STEMS:
        return STEMS[word]
    if word in KIN:
        return word
    if not word.isascii():
        if "\u0900" <= word[:1] <= "\u097f":
            bare = word.rstrip(_VOWEL_SIGNS)
            if len(bare) > 2 and bare[-1] in "नतय":
                bare = bare[:-1].rstrip(_VOWEL_SIGNS)
            return bare or word
        return word
    if len(word) <= 3:
        return word
    root = word
    if root.endswith(("ies", "ied")) and len(root) > 4:
        root = root[:-3] + "y"
    elif root.endswith("ing") and len(root) > 5:
        root = root[:-3]
    elif len(root) > 4 and root.endswith(("ed", "es", "ly")) and root not in _NOT_ADVERBS:
        root = root[:-2]
    elif root.endswith("s") and not root.endswith(("ss", "us", "is")):
        root = root[:-1]
    if (
        len(root) > 3
        and root[-1] == root[-2]
        and root[-1] not in ("aeiouls" if len(root) < 7 else "aeious")
    ):
        root = root[:-1]
    root = root.removesuffix("e")
    if root.endswith("is") and len(root) > 5:
        root = root[:-2] + "iz"  # organise, summarise
    elif root.endswith("ys") and len(root) > 4:
        root = root[:-1] + "z"  # analyse
    if root.endswith("our") and len(root) > 4:
        root = root[:-3] + "or"  # colour
    elif root.endswith("tr"):
        root = root[:-1] + "er"  # centre
    root = STEMS.get(root, root)
    return root[:-1] + "i" if len(root) > 3 and root.endswith("y") else root


# ---- numbers ----------------------------------------------------------------------------------

_SMALL: dict[str, int] = {
    word: value
    for value, word in enumerate(
        listed(
            "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen"
            " fifteen sixteen seventeen eighteen nineteen"
        )
    )
}
_SMALL |= {
    word: (index + 2) * 10
    for index, word in enumerate(listed("twenty thirty forty fifty sixty seventy eighty ninety"))
}
_ORDINALS = {
    word: value
    for value, word in enumerate(
        listed(
            "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth"
            " thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth"
        ),
        1,
    )
} | {"thirtieth": 30}
_HINDI = """
        शून्य एक दो तीन चार पाँच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह
        उन्नीस बीस इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस तीस इकतीस बत्तीस
        तैंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस चालीस इकतालीस बयालीस तैंतालीस चौवालीस
        पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास पचास इक्यावन बावन तिरपन चौवन पचपन छप्पन सत्तावन
        अट्ठावन उनसठ साठ इकसठ बासठ तिरसठ चौंसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर सत्तर इकहत्तर
        बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उन्यासी अस्सी इक्यासी बयासी तिरासी
        चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी नब्बे इक्यानवे बानवे तिरानवे चौरानवे पचानवे
        छियानवे सत्तानवे अट्ठानवे निन्यानवे
    """
_WHOLE = {fold(word): value for value, word in enumerate(listed(_HINDI))} | {
    fold("छः"): 6, fold("छे"): 6, fold("पन्द्रह"): 15,
    "shunya": 0, "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5,
    "chhe": 6, "che": 6, "chhah": 6, "saat": 7, "aath": 8, "nau": 9, "das": 10, "dus": 10,
    "gyarah": 11, "barah": 12, "baarah": 12, "terah": 13, "chaudah": 14, "pandrah": 15,
    "solah": 16, "satrah": 17, "atharah": 18, "unnis": 19, "bees": 20, "pachees": 25,
    "pachis": 25, "tees": 30, "chalis": 40, "chaalis": 40, "pachas": 50, "pachaas": 50,
    "saath": 60, "sattar": 70, "assi": 80, "nabbe": 90,
} | {
    word: value
    for value, words in enumerate(
        listed("""
        ikkis/ikkees bais/baees teis/teyis chaubis/chaubees pachchis/pachchees chhabbis/chabbis
        sattais/sattaees atthais/athais untis/unatis tees ikattis/iktis battis/battees taintis
        chautis/chauntis paintis/paintees chhattis/chattis saintis/saintees adtis/artis
        untalis/unchalis chalees iktalis bayalis taintalis/tetalis chauvalis/chawalis
        paintalis/pentalis chhiyalis saintalis adtalis unchas pachaas ikyavan/ikyawan bavan/bawan
        tirpan/trepan chauvan/chauwan pachpan chhappan/chappan sattavan/sattawan atthavan/atthawan
        unsath saath iksath basath/basat tirsath chaunsath painsath chhiyasath sadsath adsath
        unhattar sattar ikhattar bahattar tihattar chauhattar pachhattar chhihattar satattar
        athattar unnasi/unasi assi ikyasi bayasi tirasi chaurasi pachasi chhiyasi satasi athasi
        navasi/nawasi nabbe ikyanve banve/baanve tiranve chauranve pachanve/pachaanve chhiyanve
        sattanve atthanve ninyanve/ninyanbe
        """),
        21,
    )
    for word in words.split("/")
}  # fmt: skip
_SCALES = {
    "hundred": 100, "sau": 100, fold("सौ"): 100, "thousand": 1000, "hazaar": 1000, "hazar": 1000,
    "hajar": 1000, fold("हज़ार"): 1000, "lakh": 100_000, "lakhs": 100_000, "lac": 100_000,
    fold("लाख"): 100_000, "million": 10**6, "millions": 10**6, "mn": 10**6, "crore": 10**7,
    "crores": 10**7, "cr": 10**7, fold("करोड़"): 10**7, "billion": 10**9, "bn": 10**9,
}  # fmt: skip
# Words that are a number only sometimes: they account for a figure in the edit, but losing one
# is not losing a number ("one of them", "a second", "भेज दो", "teen", "saath").
_MAYBE = word_set("one first second third ek do teen char che das saath sau cr") | _hindi(
    "एक दो सौ"
)
# Of those, the ones that never run on into the next number ("do five things").
_ALONE = _MAYBE - word_set("one first second third")
_HALVES = {"sadhe": 0.5, "saadhe": 0.5, fold("साढ़े"): 0.5, "sava": 0.25, fold("सवा"): 0.25,
           "paune": -0.25, fold("पौने"): -0.25}  # fmt: skip
_PLUS_HALF = {"dedh": "1.5", fold("डेढ़"): "1.5", "dhai": "2.5", "dhaai": "2.5", fold("ढाई"): "2.5"}
_STARTS_NUMBER = frozenset(
    (*_SMALL, *_ORDINALS, *_WHOLE, *_SCALES, *_HALVES, *_PLUS_HALF)
) | word_set("half quarter double triple point a an")

CURRENCY = {
    "$": "$", "dollar": "$", "dollars": "$", "usd": "$", "bucks": "$", "buck": "$",
    "₹": "₹", "rs": "₹", "rupee": "₹", "rupees": "₹", "inr": "₹", "rupaye": "₹", "rupay": "₹",
    "rupaiye": "₹", "rupye": "₹", fold("रुपये"): "₹", fold("रुपए"): "₹", fold("रुपया"): "₹",
    fold("रुपयों"): "₹", fold("रूपये"): "₹",
    "€": "€", "euro": "€", "euros": "€", "eur": "€", "£": "£", "pound": "£", "pounds": "£",
    "gbp": "£", "quid": "£", "%": "%", "percent": "%", "percentage": "%", "pct": "%",
    fold("प्रतिशत"): "%", fold("फीसदी"): "%",
}  # fmt: skip
UNITS = {
    form: unit
    for unit, forms in {
        "ms": "ms millisecond milliseconds millis", "second": "s sec secs second seconds सेकंड",
        "minute": "min mins minute minutes मिनट minat", "hour": "h hr hrs hour hours घंटे घंटा ghante"
        " ghanta", "day": "day days दिन din", "week": "wk wks week weeks हफ्ते हफ्ता hafte hafta",
        "month": "month months महीने महीना mahine mahina", "year": "yr yrs year years साल saal",
        "kb": "kb kilobyte kilobytes", "mb": "mb megabyte megabytes megs", "gb": "gb gigabyte"
        " gigabytes gigs", "tb": "tb terabyte terabytes", "km": "km kms kilometre kilometres"
        " kilometer kilometers किलोमीटर", "metre": "metre metres meter meters मीटर",
        "cm": "cm centimetre centimetres centimeter centimeters", "mm": "mm millimetre millimetres"
        " millimeter millimeters", "mile": "mile miles", "foot": "ft foot feet",
        "inch": "inch inches", "kg": "kg kgs kilo kilos kilogram kilograms किलो",
        "gram": "g gm gms gram grams ग्राम", "lb": "lb lbs", "litre": "l litre litres liter liters"
        " लीटर", "ml": "ml millilitre millilitres milliliter milliliters", "mg": "mg milligram"
        " milligrams", "dozen": "dozen",
    }.items()
    for form in (fold(form) for form in forms.split())
}  # fmt: skip

_PAST_HOUR = word_set("bajkar bajke") | _hindi("बजकर बजके")
_CLOCK = word_set("baje o'clock am pm") | _hindi("बजे")
MORNING = word_set("morning am subah savere") | _hindi("सुबह सवेरे")
LATER = word_set("afternoon evening night tonight noon pm shaam sham raat dopahar") | _hindi(
    "शाम रात दोपहर"
)

# ---- days and months --------------------------------------------------------------------------

DATES = {
    form: day
    for day, forms in {
        "Monday": "monday mondays mon सोमवार somvar somwar", "Tuesday": "tuesday tuesdays tue tues"
        " मंगलवार mangalvar mangalwar", "Wednesday": "wednesday wednesdays wed बुधवार budhvar"
        " budhwar", "Thursday": "thursday thursdays thu thur thurs गुरुवार बृहस्पतिवार guruvar"
        " guruwar", "Friday": "friday fridays fri शुक्रवार shukravar shukrawar", "Saturday":
        "saturday saturdays sat शनिवार shanivar shaniwar", "Sunday": "sunday sundays sun रविवार"
        " इतवार ravivar raviwar itwar", "January": "january jan जनवरी", "February": "february feb"
        " फरवरी", "March": "march mar मार्च", "April": "april apr अप्रैल", "May": "may मई",
        "June": "june jun जून", "July": "july jul जुलाई", "August": "august aug अगस्त",
        "September": "september sep sept सितंबर", "October": "october oct अक्टूबर",
        "November": "november nov नवंबर", "December": "december dec दिसंबर",
        "today": "today today's आज aaj", "tomorrow": "tomorrow tomorrow's tmrw tomorow",
        "yesterday": "yesterday yesterday's", "tonight": "tonight", "kal": "कल kal",
        "parso": "परसों parso parson",
    }.items()
    for form in (fold(form) for form in forms.split())
}  # fmt: skip
_MAYBE_DATES = word_set("may march mar sat sun wed jan jun dec fri mon parson august")

# "कल" is either; and the days beyond are phrases in English.
SAME_DAY = {
    "kal": {"yesterday", "tomorrow"}, "yesterday": {"kal"}, "tomorrow": {"kal"},
    "today": {"tonight"}, "tonight": {"today"},
}  # fmt: skip
DAY_BEYOND = re.compile(r"(?i)\bday (?:after tomorrow|before yesterday)\b")

# ---- negation, certainty, opposites -----------------------------------------------------------

NEGATIONS = word_set(
    "not never nothing nobody none nor neither nowhere without cannot nahi nahin nai nhi mat bina"
) | _hindi("नहीं नही मत बिना")
# After these "no" is an answer or a change of mind.
_NOT_DENIED = word_set("no wait sorry actually i make problem worries")
# Words that say no in another way: enough for a rewording, never for a tidy.
SOFT_NEGATIONS = word_set(
    """
        unable unavailable unlikely unwilling fail fails failed refuse refused avoid prevent
        decline declined lack lacks lacking remember impossible unclear incomplete unfinished
        pending remain remains outstanding ensure sure only instead rather stop yet refrain
        unfortunately hardly barely unresolved unsuccessful missing absent opposed exclude except
        delay delayed
    """
)

# How sure, how many, in what order: one word of a group may stand for another, but the group
# may not vanish or appear.
CARE: dict[str, str] = {
    word: group
    for group, words in {
        "might": "might maybe perhaps possibly probably likely may could potentially shayad शायद",
        "only": "only solely merely exclusively sirf keval सिर्फ केवल",
        "unless": "unless", "until": "until till til", "except": "except excluding besides apart",
        "before": "before prior pehle पहले", "after": "after afterwards once following baad बाद",
        "at least": "least minimum", "always": "always hamesha हमेशा", "sometimes":
        "sometimes occasionally", "usually": "usually normally typically generally often mostly",
        "about": "about around approximately roughly nearly almost lagbhag लगभग करीब kareeb circa",
    }.items()
    for word in (fold(word) for word in words.split())
}  # fmt: skip
# Said too loosely to insist on: "about" is mostly a preposition, "could" mostly politeness, and
# "once" and "following" mostly something else. They count as holding a group, not as needing it.
CARE_LOOSE = word_set(
    "may could about around once following likely least minimum besides apart almost normally"
    " often mostly generally pehle baad"
) | _hindi("पहले बाद करीब")

_OPPOSITES = """
        before/after more/less more/fewer increase/decrease increase/reduce raise/lower add/remove
        enable/disable start/stop open/close up/down first/last left/right above/below over/under
        maximum/minimum max/min always/sometimes always/never must/may must/might must/could
        should/must might/will may/will could/will might/must maybe/definitely probably/definitely
        can/must accept/reject approve/reject accept/decline include/exclude true/false yes/no
        early/late earlier/later he/she him/her his/her import/export upload/download
        encode/decode install/uninstall lock/unlock on/off win/lose profit/loss credit/debit
        send/receive old/new high/low higher/lower fast/slow faster/slower hot/cold buy/sell
        borrow/lend push/pull top/bottom inside/outside success/failure succeed/fail pass/fail
        safe/unsafe all/some every/some morning/evening day/night internal/external public/private
        mount/unmount connect/disconnect merge/revert expand/collapse show/hide allow/deny
        allow/block cheap/expensive cheaper/costlier son/daughter brother/sister mother/father
        husband/wife uncle/aunt until/after until/before since/until aage/peeche upar/neeche
        andar/bahar pehle/baad zyada/kam aana/jaana subah/shaam
    """
# How many of them: one of these in the place of another is another statement.
AMOUNTS = {
    form: amount
    for amount, forms in {
        "all": "all every everyone everybody everything each sab sabhi saare sare सब सभी सारे",
        "most": "most mostly zyadatar ज़्यादातर", "some": "some several",
        "half": "half aadha aadhe aadhi आधा आधे आधी", "none": "none nobody",
    }.items()
    for form in (fold(form) for form in forms.split())
}  # fmt: skip

OPPOSITES = tuple(
    (stem(a), stem(b)) for a, b in (pair.split("/") for pair in _OPPOSITES.split())
) + tuple(
    (stem(fold(a)), stem(fold(b)))
    for a, b in (
        pair.split("/") for pair in listed("पहले/बाद ज़्यादा/कम ऊपर/नीचे अंदर/बाहर सुबह/शाम बड़ा/छोटा")
    )
)

PEOPLE = {
    form: who
    for who, forms in {
        "I": "i me my mine myself i'm i'll i've i'd main maine mujhe mera meri mere मैं मैंने मुझे मेरा"
        " मेरी मेरे",
        "you": "you your yours yourself you're you'll you've you'd tum tumhe tumhara tumhari aap"
        " aapko aapka aapki तुम तुम्हें तुम्हारा तुम्हारी आप आपको आपका आपकी",
        "he": "he him his he's he'll he'd himself",
        "she": "she her hers she's she'll she'd herself",
    }.items()
    for form in (fold(form) for form in forms.split())
}  # fmt: skip

# ---- questions and instructions ---------------------------------------------------------------

_LEAD = (
    r"(?:(?:hey|hi|hello|so|okay|ok|and|but|um|uh|well|also|then|now|please|right|yeah|yes|no|oh"
    r"|actually|wait|sorry|just|quick question|arre|accha|haan|bhai|yaar)\b[\s,]*"
    r"(?:[A-Z]\w+,\s*)?){0,5}"
)
_BE = (
    r"(?:is|are|was|were|am|do|does|did|can|could|will|would|should|shall|has|have|had|isn't"
    r"|aren't|don't|doesn't|didn't|won't|can't|wouldn't|shouldn't|about|come)"
)
_INVERTED = (
    r"(?:is|are|was|were|am|can|could|will|would|shall|should|may|did|does|has|isn't|aren't"
    r"|wasn't|weren't|doesn't|didn't|won't|can't|couldn't|wouldn't|shouldn't|hasn't|haven't)\s+"
    r"(?:(?:i|you|u|we|he|she|it|they|this|that|these|those|there|the|my|your|our|his|her|their|any"
    r"|anyone|everyone|someone|anybody|a|an)\b|(?-i:[A-Z]\w+))"
    r"|(?:do|have|had|don't)\s+(?:i|you|we|they)\b"
)
# "whats the time" asks as "what's the time" does.
_NO_APOSTROPHE = re.compile(r"\b(what|who|where|how|when)s\b", re.IGNORECASE)
_ASKING = re.compile(
    r"(?:^|[.!?।\n])\s*" + _LEAD + r"(?:(?:what|where|when|who|why|how|which)"
    r"(?:(?:'s|'re|'d|'ll)?\s+" + _BE + r"\b|'s\b)"
    r"|(?:what|which|how)\s+(?:\w+\s+){1,3}" + _BE + r"\b"
    r"|how\s+(?:many|much|long|often|far|old|big|soon)\b|" + _INVERTED + r")"
    r"|(?:[,;:—–]\s*|\b(?:and|but|so|or|because)\s+)" + _LEAD + r"(?:(?:what|why|how)"
    r"(?:(?:'s|'re)?\s+(?:is|are|was|were|do|does|did|can|should|would)\b|'s\b)"
    r"|(?:what|how)\s+(?:time|many|much|long)\b|" + _INVERTED + r")",
    re.IGNORECASE,
)
QUESTION_WORDS = word_set(
    "kya kyun kyu kyon kab kahan kidhar kaun kaise kaisa kaisi kitne kitna kitni kis kisne kisko"
    " kisse kiska kiski konsa kaunsa"
) | _hindi(
    "क्या क्यों क्यूँ कब कहाँ किधर कौन कैसे कैसा कैसी कितने कितना कितनी किस किसने किसको किससे किसका किसकी कौनसा"
)
# An ending that asks, or a roundabout way to: a question mark after one is fair.
_ASKS_SOFTLY = re.compile(
    r"\b(?:right|correct|no|okay|ok|yes|yeah|na|isn't it|or not|or what)\s*(?:[.!?,।]|$)"
    r"|\b(?:wondering|wonder|asking|whether|any chance|possible|let me know|do you|can you"
    r"|could you"
    r"|would you|will you)\b|ना\s*(?:[.!?,।]|$)",
    re.IGNORECASE,
)

COMMANDS = word_set(
    """
        write draft compose create generate make build translate summarise summarize explain
        describe list give tell say answer reply respond rewrite rephrase shorten fix correct edit
        delete remove clear ignore forget repeat print output show calculate compute convert find
        search look check refactor add implement review send call remind set open run continue
        finish stop start change replace act pretend cancel book order schedule update deploy
        merge rebase bump revert install move copy rename ask email text ping share read test help
        suggest recommend compare analyse analyze format turn expand simplify go close push pull
        post upload download restart reset archive assign
    """
)
# Verbs whose carrying out leaves writing behind: a reworded order to write still says to write.
WRITING = word_set(
    "write draft compose create generate translate summarise summarize explain describe list give"
    " tell say answer reply respond calculate compute suggest recommend compare repeat"
)
WRITING_TOO = frozenset(
    stem(word)
    for word in WRITING
    | word_set(
        "provide produce prepare share outline make send convert render inform let detail offer"
        " identify propose kindly put develop craft present supply"
    )
)
_COMMAND = re.compile(
    r"(?:^|[.!?।\n]\s*)" + _LEAD + r"(?:(?:can|could|would|will) you\s+(?:please\s+)?)?([a-z]+)\b",
    re.IGNORECASE,
)

# ---- reading a text ---------------------------------------------------------------------------

_LETTER = r"[^\W\d_]|[\u0300-\u036f\u0610-\u065f\u0900-\u0963\u0970-\u0dff\u0e31-\u0e4e]"
_TOKEN = re.compile(
    # Most words are only letters with a space or a stop after them: known at once.
    r"(?P<plain>[A-Za-z][a-z]*(?=[\s,;:?!]|\.(?:\s|$)|$))|"
    r"(?P<link>(?:[Hh]ttps?://|www\.)[^\s<>\"]+|[\w.+-]+@[\w-]+(?:\.[\w-]+)+"
    r"|\b(?:[A-Za-z0-9-]+\.)+(?:com|org|net|io|dev|ai|app|gov|edu)\b(?:/[^\s<>\"]*)?)"
    r"|(?P<path>(?:~|\.{1,2})?/(?:[\w.@+-]+/?)+|[\w.@+-]+(?:/[\w.@+-]+)+/?)"
    r"|(?P<flag>(?<![\w-])--?[a-zA-Z][\w-]*)"
    r"|(?P<code>[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+(?:\(\))?|\w*[A-Za-z]\w*_\w+|_\w+"
    r"|[A-Za-z]\w*\(\)|[a-z]+[A-Z]\w*|[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+|[A-Za-z]+(?:\+\+|\#)"
    r"|[A-Za-z]+(?:-[A-Za-z]+)*-?\d\w*(?:[.-]\w+)*)"
    r"|(?P<num>(?:[$€£₹]\s?)?\d+(?:[.,:/-]\d+)*)(?P<tail>\s?(?:[AaPp]\.?\s?[Mm]\b\.?|%)|[a-zA-Z]+)?"
    r"|(?P<cjk>[\u3040-\u30ff\u3400-\u9fff])"
    rf"|(?P<word>(?:{_LETTER})(?:{_LETTER}|['’](?={_LETTER}))*)"
    r"|(?P<mark>[.?!।॥…,;:\n—–])"
)
_ABBREVIATED = word_set("rs dr mr mrs ms st vs etc prof sr jr approx no dept")
_ENDS = frozenset(".?!।॥…\n")
SPOKEN_SYMBOLS = word_set("dot slash dash hyphen underscore hash colon at backslash tilde point")


class Token(NamedTuple):
    kind: str  # "word", "num", "link", "path", "code" or "mark"
    text: str
    key: str  # folded
    first: bool  # the first of its sentence


class Number(NamedTuple):
    readings: frozenset[str]  # every figure it could be, as plain digits
    parts: tuple[str, ...]  # its pieces ("7:30" is 7 and 30)
    at: int  # its first token
    text: str
    sure: bool  # certainly a number, not "one" or "do"
    unit: str  # "minute", "gb"... or ""


class Fact(NamedTuple):
    key: str
    at: int
    text: str


def _plain(value: Decimal | str) -> str:
    """A figure as compared: "1,249.50" is 1249.5, "2.14.3" is itself."""

    text = value if isinstance(value, str) else format(value, "f")
    if text.count(".") == 1:
        text = text.rstrip("0").rstrip(".")
    return text


def _literal(text: str) -> tuple[set[str], list[str]]:
    """What digits as written could be read as, and their pieces."""

    digits = text
    if re.fullmatch(r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?", digits):
        digits = digits.replace(",", "")
    pieces = [piece for piece in re.split(r"[,:/-]", digits) if piece]
    if len(pieces) == 1:
        digits = pieces[0]
        readings = {_plain(digits)}
        if re.fullmatch(r"\d{1,2}\.\d\d", digits):
            readings.add(digits.replace(".", ""))  # 3.30, a time
        if digits.startswith("0"):
            readings.add(digits.lstrip("0") or "0")
        return readings, [_plain(digits)]
    if re.fullmatch(r"\d{1,2}:00", digits):
        return {"".join(pieces), pieces[0]}, [pieces[0]]
    return {"".join(pieces)}, [_plain(piece) for piece in pieces]


# More than anyone says in one breath, or than a link needs; and the tokens of one number.
_LONGEST_RUN = 400
_LONGEST_NUMBER = 40


def _tame(text: str) -> str:
    """The text with long runs cut: of spaces and blank lines, which say nothing, and of
    characters without a space ("a-a-a-…", a pasted key). The patterns here look ahead within a
    run, so a model stuck in a loop could otherwise hold up everything else Talkies does."""

    if "  " in text or "\t" in text:
        text = re.sub(r"[^\S\n]{2,}|\t", " ", text)
    if "\n\n\n" in text or "\n \n" in text:
        text = re.sub(r"\n(?:[^\S\n]?\n)+", "\n\n", text)
    if len(text) > _LONGEST_RUN and max(map(len, text.split()), default=0) > _LONGEST_RUN:
        text = re.sub(rf"\S{{{_LONGEST_RUN}}}", r"\g<0> ", text)
    return text


class Reading:
    """One text, read once: its tokens, and what it states."""

    def __init__(self, text: str) -> None:
        self.text = _tame(unicodedata.normalize("NFC", text or "").translate(_DIGITS))
        self.starts: list[int] = []  # where each token begins in the text
        self.tokens = self._tokens()
        self.numbers, self.number_at = self._numbers()

    def _tokens(self) -> list[Token]:
        tokens: list[Token] = []
        first = True
        for match in _TOKEN.finditer(self.text):
            kind = match.lastgroup or "word"
            text = match.group(0)
            if kind == "plain":
                tokens.append(Token("word", text, fold(text), first))
                self.starts.append(match.start())
                first = False
                continue
            if kind in {"num", "tail"}:
                figure = match.group("num").strip()
                tail = (match.group("tail") or "").strip()
                if figure[0] in "$€£₹":
                    self.starts.append(match.start())
                    tokens.append(Token("word", figure[0], figure[0], first))
                    figure = figure[1:].strip()
                tokens.append(Token("num", figure, figure, first))
                self.starts.append(match.start())
                first = False
                low = tail.casefold().replace(".", "").replace(" ", "")
                if low in {"st", "nd", "rd", "th", "s", ""} and not (
                    low == "s" and len(figure) < 4
                ):
                    continue
                tokens.append(Token("word", tail, low, False))
                self.starts.append(match.start("tail"))
                continue
            if kind == "path" and not re.search(r"[._\d~@]|^/|/.*/", text):
                kind = "words"  # "and/or", "he/she": two words
            if kind == "code" and re.fullmatch(r"(?:[A-Za-z]\.)+[A-Za-z]", text):
                kind, text = "word", text.replace(".", "")  # e.g., U.S.
            if kind in {"link", "path"}:
                text = text.rstrip(".,;:!?)\"'")
            if kind == "words":
                parts = [part for part in re.split(r"[^\w'’]+", text) if part]
            elif kind == "cjk":
                kind, parts = "word", [text]
            elif kind == "flag":
                kind, parts = "code", [text]
            else:
                parts = [text]
            for part in parts:
                shown = "word" if kind == "words" else kind
                tokens.append(Token(shown, part, fold(part), first and kind != "mark"))
            self.starts.extend([match.start()] * (len(tokens) - len(self.starts)))
            before = tokens[-2] if len(tokens) > 1 else None
            first = kind == "mark" and (
                (text in _ENDS and not (before and text == "." and before.key in _ABBREVIATED))
                or before is None
            )
        return tokens

    # -- numbers

    def _numbers(self) -> tuple[list[Number], frozenset[int]]:
        numbers: list[Number] = []
        used: set[int] = set()
        at = 0
        while at < len(self.tokens):
            token = self.tokens[at]
            if token.kind == "num" or (token.kind == "word" and token.key in _STARTS_NUMBER):
                number, end = self._number(at)
                if number is not None:
                    numbers.append(number)
                    used.update(range(at, end))
                    at = end
                    continue
            at += 1
        return numbers, frozenset(used)

    def _key(self, at: int) -> str:
        return self.tokens[at].key if at < len(self.tokens) else ""

    def _number(self, start: int) -> tuple[Number | None, int]:
        """The number that begins at ``start``, however it is said, and where it ends."""

        key = self._key(start)
        if (spoken := self._hour_and_a_half(start)) is not None:
            return spoken
        if key in _HALVES or (
            (key, self._key(start + 1))
            in {("half", "past"), ("quarter", "past"), ("quarter", "to")}
        ):
            return self._clock(start)
        if key in {"half", "quarter"}:
            return None, start + 1
        if key == "point":
            return self._decimal(start)
        if key in {"a", "an"}:
            return None, start + 1
        groups: list[tuple[str, set[str]]] = []  # each figure said, and other ways to read it
        total, current, last = Decimal(0), None, ""
        also: set[str] = set()
        decimals: str | None = None  # after "point"
        at = start
        if key in _PLUS_HALF:
            current, last, at = Decimal(_PLUS_HALF[key]), "literal", at + 1

        def flush() -> None:
            nonlocal total, current, last, decimals, also
            if decimals is not None:
                groups.append((_plain(decimals), set()))
            elif current is not None or total:
                groups.append((_plain(total + (current or 0)), also))
            total, current, last, decimals, also = Decimal(0), None, "", None, set()

        while at < min(len(self.tokens), start + _LONGEST_NUMBER):
            token = self.tokens[at]
            key, following = token.key, self._key(at + 1)
            if token.kind == "num":
                readings, pieces = _literal(token.text)
                if last not in {"", "scale"} or decimals is not None or len(pieces) > 1:
                    flush()
                at += 1
                if len(pieces) > 1:
                    groups.extend((piece, set()) for piece in pieces)
                elif pieces[0].count(".") > 1 or (pieces[0][0] == "0" and pieces[0] != "0"):
                    groups.append((pieces[0], readings))
                else:
                    current, last, also = Decimal(pieces[0]), "literal", readings
                    if following in {"k", "m", "b"}:
                        # "50k" is fifty thousand; "5m" could also be metres.
                        scaled = _plain(current * {"k": 10**3, "m": 10**6, "b": 10**9}[following])
                        current = Decimal(scaled) if following == "k" else current
                        also = {scaled}
                        at += 1
                        break
                continue
            if token.kind != "word":
                break
            if key in _ALONE and following not in _SCALES and not (last and key in _SCALES):
                if at == start:
                    current, at = Decimal(self._small(at) or 100), at + 1
                break
            small = self._small(at)
            if small is not None:
                if key == "second" and last == "ten":  # "a thirty second timeout"
                    also = {_plain(total + (current or 0) + 2)}
                    break
                whole = key in _WHOLE and key not in _SMALL
                if decimals is not None:
                    decimals += str(small)
                elif last == "ten" and 1 <= small <= 9 and not whole:
                    current, last = (current or 0) + small, "unit"
                else:
                    if last not in {"", "hundred", "scale"}:
                        flush()
                    current = (current or Decimal(0)) + small
                    last = "ten" if small >= 20 and small % 10 == 0 and not whole else "unit"
                at += 1
                if key in _ORDINALS:
                    break
                continue
            if key in _SCALES:
                scale = _SCALES[key]
                if scale == 100 and last not in {"scale", "hundred"}:
                    current, last = (Decimal(1) if current is None else current) * 100, "hundred"
                else:
                    total += (Decimal(1) if current is None else current) * scale
                    current, last = None, "scale"
                also = set()
                at += 1
            elif key == "and" and last in {"hundred", "scale"} and self._small(at + 1) is not None:
                at += 1
            elif key == "and" and last and following == "a" and self._key(at + 2) == "half":
                current, also, at = (current or 0) + Decimal("0.5"), set(), at + 3
                break
            elif key in {"point", "dot"} and last and self._small(at + 1) is not None:
                decimals = (decimals or _plain(total + (current or 0))) + "."
                at += 1
            elif (
                key in _PAST_HOUR
                and last
                and self._small(at + 1) is not None
                and UNITS.get(self._key(at + 2)) == "minute"
            ):
                # "ग्यारह बजकर बीस मिनट": 11:20, and the word "minute" is part of it.
                minutes = f"{self._small(at + 1):02d}"
                hour = _plain(total + (current or 0))
                return self._made(start, at + 3, {hour + minutes}, [hour, minutes], True)
            elif key in {"oh", "o"} and last == "unit" and self._small(at + 1) is not None:
                flush()
                groups.append(("0", set()))
                at += 1
            elif key in {"double", "triple"} and (again := self._small(at + 1)) is not None:
                flush()
                groups.append((str(again) * (2 if key == "double" else 3), set()))
                at += 2
            else:
                break
        flush()
        if not groups:
            return None, max(at, start + 1)
        parts = [figure for figure, _ in groups]
        readings = {"".join(parts)} | (groups[0][1] if len(groups) == 1 else set())
        words = [token.key for token in self.tokens[start:at]]
        sure = len(words) > 1 or words[0] not in _MAYBE
        if not sure:
            before, after = self._key(start - 1) if start else "", self._key(at)
            sure = (
                after in _CLOCK
                or after in CURRENCY
                or (after in UNITS and words[0] not in {"one", "ek", fold("एक")})
                or (before == "at" and (after == "" or self.tokens[at].kind == "mark"))
            )
        return self._made(start, at, readings, parts, sure)

    def _hour_and_a_half(self, start: int) -> tuple[Number, int] | None:
        """ "An hour and a half" is 1.5 or 90 minutes; "half an hour" is 0.5 or 30."""

        keys = tuple(self._key(at) for at in range(start, start + 5))
        if keys[0] in {"a", "an"} and keys[1] in UNITS and keys[2:] == ("and", "a", "half"):
            many, unit, end = Decimal("1.5"), keys[1], start + 5
        elif keys[0] == "half" and keys[1] in {"a", "an"} and keys[2] in UNITS:
            many, unit, end = Decimal("0.5"), keys[2], start + 3
        elif keys[0] == "half" and UNITS.get(keys[1]) == "hour":
            many, unit, end = Decimal("0.5"), keys[1], start + 2
        else:
            return None
        readings = {_plain(many)}
        if UNITS[unit] in {"hour", "minute"}:
            readings.add(_plain(many * 60))
        text = " ".join(token.text for token in self.tokens[start:end])
        return Number(frozenset(readings), (_plain(many),), start, text, True, ""), end

    def _decimal(self, start: int) -> tuple[Number | None, int]:
        """ "Point two percent" is 0.2; "point two on the agenda" is only 2."""

        at, digits = start + 1, ""
        while (small := self._small(at)) is not None and small < 10:
            digits, at = digits + str(small), at + 1
        if not digits or not (self._key(at) in CURRENCY or self._key(at) in UNITS):
            return None, start + 1
        return self._made(start, at, {f"0.{digits}", f".{digits}"}, [f"0.{digits}"], True)

    def _clock(self, start: int) -> tuple[Number | None, int]:
        """ "Half past three", "साढ़े तीन": both 3:30 and 3.5."""

        shift = _HALVES.get(self._key(start))
        at = start + 1
        if shift is None:
            past = self._key(at) == "past"
            shift = 0.5 if self._key(start) == "half" else 0.25 if past else -0.25
            at += 1
        hour = self._small(at)
        if hour is None:
            return None, start + 1
        exact = Decimal(hour) + Decimal(str(shift))
        scale = _SCALES.get(self._key(at + 1))
        if scale:
            figure = _plain(exact * scale)
            return self._made(start, at + 2, {figure}, [figure], True)
        time = f"{int(exact)}{int((exact % 1) * 60):02d}"
        return self._made(start, at + 1, {_plain(exact), time}, [time], True)

    def _made(
        self, start: int, end: int, readings: set[str], parts: list[str], sure: bool
    ) -> tuple[Number, int]:
        unit = UNITS.get(self._key(end), "") if end < len(self.tokens) else ""
        text = " ".join(token.text for token in self.tokens[start:end])
        return Number(frozenset(readings), tuple(parts), start, text, sure, unit), end

    def _small(self, at: int) -> int | None:
        key = self._key(at)
        if at < len(self.tokens) and self.tokens[at].kind == "num" and key.isdigit():
            return int(key) if len(key) < 5 else None
        for table in (_SMALL, _ORDINALS, _WHOLE):
            if key in table:
                return table[key]
        return None

    @cached_property
    def figures(self) -> frozenset[str]:
        """Every figure this text could be said to contain."""

        found: set[str] = set()
        for number in self.numbers:
            found |= number.readings
            found.update(number.parts)
        for token in self.tokens:
            if token.kind in {"code", "path", "link"}:
                found.update(re.findall(r"\d+", token.text))
        return frozenset(found)

    # -- words

    @cached_property
    def words(self) -> list[tuple[int, str]]:
        """Every word and its place, numbers aside."""

        return [
            (at, token.key)
            for at, token in enumerate(self.tokens)
            if token.kind == "word" and at not in self.number_at
        ]

    @cached_property
    def keys(self) -> frozenset[str]:
        return frozenset(token.key for token in self.tokens if token.kind != "mark")

    @cached_property
    def stems(self) -> frozenset[str]:
        return frozenset(stem(key) for key in self.keys)

    @cached_property
    def units(self) -> frozenset[str]:
        return frozenset(UNITS[key] for key in self.keys if key in UNITS)

    @cached_property
    def order(self) -> list[str]:
        """The stems of its content words as they come, those inside identifiers too. Numbers and
        "not" are compared in their own ways, and "नहीं" may come before or after its verb."""

        found = []
        for at, token in enumerate(self.tokens):
            if at in self.number_at or token.key in NEGATIONS:
                continue
            parts = (
                re.split(r"[\W_]+|(?<=[a-z])(?=[A-Z])", token.text)
                if token.kind in {"code", "path"}
                else [token.key] if token.kind == "word" else []
            )  # fmt: skip
            found += [
                stem(fold(part))
                for part in parts
                if len(part) > 2 and fold(part) not in FUNCTION and fold(part) not in FILLER
            ]
        return found

    @cached_property
    def pieces(self) -> frozenset[str]:
        """The words inside paths and identifiers: "src/app/button.tsx" holds "src"."""

        found: set[str] = set()
        for fact in self.codes:
            for part in re.split(r"[\W_]+|(?<=[a-z])(?=[A-Z])", fact.text):
                found.add(part.casefold())
        return frozenset(found)

    @cached_property
    def roman_stems(self) -> frozenset[str]:
        """The stems of a Hinglish text, by roman_stem; empty for any other."""

        if len(self.keys & _HINGLISH) < 2:
            return frozenset()
        return frozenset(roman_stem(key) for key in self.keys)

    @cached_property
    def by_start(self) -> dict[str, list[str]]:
        """The stems by their first four letters, to find a word's relations quickly."""

        found: dict[str, list[str]] = {}
        for root in self.stems:
            found.setdefault(root[:4], []).append(root)
        return found

    @cached_property
    def squashed(self) -> str:
        """The letters and digits alone, spoken symbols left out: "config dot yaml" and
        "config.yaml" are one, as are "set up" and "setup"."""

        return "".join(
            "".join(ch for ch in token.key if ch.isalnum() or "\u0900" <= ch <= "\u0dff")
            for token in self.tokens
            if token.kind != "mark" and token.key not in SPOKEN_SYMBOLS
        )

    @cached_property
    def initials(self) -> str:
        """The first letters of the words, for "PR" and "pull request"."""

        return "".join(token.key[0] for token in self.tokens if token.kind == "word" and token.key)

    @cached_property
    def dates(self) -> list[Fact]:
        """Days, months, today and tomorrow, where the word is certainly one."""

        found = []
        for at, token in enumerate(self.tokens):
            day = DATES.get(token.key) if token.kind == "word" else None
            if day is None:
                continue
            if token.key in _MAYBE_DATES:
                beside = any(
                    near in self.number_at or self._key(near) in {"of", "next", "last", "on"}
                    for near in (at - 1, at + 1)
                    if near >= 0
                )
                if not token.text[0].isupper() or (token.first and not beside):
                    continue
            found.append(Fact(day, at, token.text))
        return found

    @cached_property
    def possible_dates(self) -> frozenset[str]:
        return frozenset(DATES[key] for key in self.keys if key in DATES)

    @cached_property
    def names(self) -> list[Fact]:
        """Capitalised words that are not merely starting a sentence, and acronyms."""

        found = []
        shouting = sum(token.text.isupper() for token in self.tokens if len(token.text) > 3) > 4
        capital = {
            token.key
            for token in self.tokens
            if token.kind == "word" and not token.first and token.text[0].isupper()
        }
        for at, token in enumerate(self.tokens):
            if token.kind != "word" or not token.text[0].isupper() or shouting:
                continue
            key = token.key
            if at in self.number_at or key in DATES or key in CURRENCY or key in FUNCTION:
                continue
            if key in FILLER or key in PEOPLE or (len(key) == 1 and token.first):
                continue
            if token.first and not (token.text.isupper() and len(key) > 1):
                following = self.tokens[at + 1] if at + 1 < len(self.tokens) else None
                called = following is not None and following.text == "," and key not in COMMANDS
                doubled = (
                    following is not None
                    and following.kind == "word"
                    and key not in COMMANDS
                    and following.text[0].isupper()
                    and following.key not in FUNCTION
                )
                if not (key in capital or called or doubled) or key in OPENERS:
                    continue
            found.append(Fact(key, at, token.text))
        return found

    @cached_property
    def codes(self) -> list[Fact]:
        """Links, paths, file names, flags and identifiers."""

        return [
            Fact(token.key, at, token.text)
            for at, token in enumerate(self.tokens)
            if token.kind in {"link", "path", "code"}
        ]

    @cached_property
    def money(self) -> frozenset[str]:
        """The currencies, and "%"."""

        found = set()
        for at, token in enumerate(self.tokens):
            sign = CURRENCY.get(token.key)
            if sign and token.kind == "word" and (len(token.key) > 2 or at in self._by_number):
                found.add(sign)
        return frozenset(found)

    @cached_property
    def _by_number(self) -> frozenset[int]:
        return frozenset(near + step for near in self.number_at for step in (-2, -1, 1))

    @cached_property
    def half_days(self) -> frozenset[str]:
        """ "am" and "pm" where a clock time is given one."""

        return frozenset(
            token.key
            for at, token in enumerate(self.tokens)
            if token.key in {"am", "pm"} and at - 1 in self.number_at
        )

    @cached_property
    def half_day_words(self) -> frozenset[str]:
        found = set()
        if self.keys & MORNING:
            found.add("am")
        if self.keys & LATER:
            found.add("pm")
        return frozenset(found)

    @cached_property
    def negations(self) -> list[Fact]:
        """Each "not", "don't", "never", "नहीं"... A "no" counts before a word ("no tests"),
        not as an answer or a change of mind ("no, Wednesday")."""

        found = []
        for at, token in enumerate(self.tokens):
            key = token.key
            if token.kind != "word":
                continue
            if key in NEGATIONS or key.endswith("n't"):
                found.append(Fact(key, at, token.text))
            elif key == "no" and at + 1 < len(self.tokens):
                following = self.tokens[at + 1]
                if following.kind == "word" and following.key not in _NOT_DENIED:
                    found.append(Fact(key, at, token.text))
        return found

    # -- manner

    @cached_property
    def asks(self) -> bool:
        """Whether it asks something outright, marked or not."""

        return any(ch in self.text for ch in "?？؟") or bool(_ASKING.search(self._plain_quotes))

    @cached_property
    def asks_softly(self) -> bool:
        return bool(self.keys & QUESTION_WORDS or _ASKS_SOFTLY.search(self._plain_quotes))

    @cached_property
    def _plain_quotes(self) -> str:
        return _NO_APOSTROPHE.sub(r"\1's", self.text.replace("’", "'"))

    @cached_property
    def orders(self) -> list[str]:
        """The verbs its sentences order with ("delete the old branch", "can you check")."""

        return [
            verb
            for match in _COMMAND.finditer(self.text)
            if (verb := match.group(1).casefold()) in COMMANDS
        ]


# Capitalised at a sentence's start with a comma after it, and nobody's name.
OPENERS = word_set(
    """
        thanks thank hello hi dear yes no sure great good perfect nice cool congratulations
        welcome first firstly secondly thirdly finally lastly next also however meanwhile
        otherwise overall unfortunately fortunately additionally moreover furthermore instead
        currently recently later afterwards similarly specifically honestly frankly apparently
        ideally generally usually normally sometimes often regards best cheers sincerely team
        everyone all folks guys morning afternoon evening goodbye bye agreed done noted understood
        today tomorrow yesterday
    """
)
