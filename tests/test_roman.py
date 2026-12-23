"""Hindi written in Latin letters as people type it (roman.py)."""

from __future__ import annotations

import pytest

from talkies.cleanup import CleanupProfile
from talkies.config import Config
from talkies.daemon import TalkiesService
from talkies.roman import has_devanagari, romanized, romanized_word

# Written before the module was tried on any of them, with the spellings people use for each.
UNSEEN = """
    कपड़े:kapde|kapade गाड़ी:gaadi|gadi चाय:chai|chaay दोस्त:dost दोस्तों:doston
    रास्ता:rasta|raasta सड़क:sadak मौसम:mausam बारिश:baarish|barish ठंडा:thanda|thandaa
    गरम:garam पैसा:paisa पैसे:paise रुपये:rupaye|rupye हज़ार:hazaar|hazar सौ:sau
    लाख:lakh|laakh करोड़:crore|karod समय:samay घंटा:ghanta घंटे:ghante मिनट:minute|minat
    जल्दी:jaldi देर:der धीरे:dheere|dhire ऊपर:upar|oopar नीचे:neeche|niche अंदर:andar
    बाहर:bahar|baahar आगे:aage पीछे:peeche|piche दाएँ:daayen|dayen|daaye
    बाएँ:baayen|bayen|baaye सीधा:seedha|sidha खुश:khush दुखी:dukhi गुस्सा:gussa
    प्यार:pyaar|pyar शादी:shaadi|shadi परिवार:parivar|parivaar माँ:maa|maan पिताजी:pitaji
    बहन:behen|behan|bahan बेटा:beta बेटी:beti डॉक्टर:doctor|doktar दवाई:dawai|davai|dawaai
    अस्पताल:aspatal|aspataal स्कूल:school|skool किताब:kitab|kitaab पढ़ाई:padhai|padhaai
    लिखना:likhna लिखा:likha लिख:likh सुनना:sunna सुनो:suno बोलना:bolna बोला:bola बोल:bol
    रखना:rakhna रखा:rakha उठना:uthna बैठो:baitho सोना:sona खोलो:kholo बदलना:badalna
    बदल:badal निकालना:nikalna|nikaalna निकल:nikal भूलना:bhoolna|bhulna मिलेगा:milega
    होगा:hoga होगी:hogi होना:hona सोचा:socha चाहता:chahta|chaahta चाहते:chahte|chaahte
    पड़ेगा:padega समस्या:samasya|samasyaa तैयार:taiyar|taiyaar|tayyar ज़िंदगी:zindagi
    ज़बरदस्त:zabardast|zabardust मज़ा:maza|mazaa ख़राब:kharab|kharaab ख़ास:khaas|khas
    आवाज़:aawaz|awaaz|aawaaz|awaz उम्मीद:ummeed|umeed|ummid विश्वास:vishwas|vishwaas
    कंपनी:company|kampni ग्राहक:grahak|graahak योजना:yojana|yojna निर्णय:nirnay
    फ़ैसला:faisla|faisala अगला:agla अगले:agle पिछले:pichle|pichhle पिछला:pichla|pichhla
    शुक्रवार:shukrawar|shukravaar|shukrawaar मंगलवार:mangalwar|mangalwaar
    गुरुवार:guruwar|guruvaar|guruwaar सितंबर:september|sitambar दिसंबर:december|disambar
    राहुल:rahul प्रिया:priya अनिल:anil सुनीता:sunita|suneeta बैंगलोर:bangalore|bainglor
    चेन्नई:chennai कोलकाता:kolkata
"""

SENTENCES = [
    ("कल की meeting के लिए slides बनानी हैं", "Kal ki meeting ke liye slides banani hain"),
    (
        "मैं कल ऑफिस नहीं आ पाऊँगा, please Rahul को बता देना।",
        "Main kal office nahi aa paunga, please Rahul ko bata dena.",
    ),
    ("१५ January को launch है ।", "15 January ko launch hai."),
    ("Done। अब test करो", "Done. Ab test karo"),
    ("so मुझे लगता है", "so mujhe lagta hai"),
    ("पहले:\nदूसरा", "Pehle:\nDusra"),
]


def test_most_words_come_out_as_somebody_would_type_them() -> None:
    wrong = {}
    unseen = UNSEEN.split()
    for pair in unseen:
        word, spellings = pair.split(":")
        if (written := romanized_word(word)) not in spellings.split("|"):
            wrong[word] = written
    assert len(wrong) <= len(unseen) * 0.05, wrong


@pytest.mark.parametrize(("said", "typed"), SENTENCES)
def test_a_sentence_keeps_its_english_and_starts_with_a_capital(said: str, typed: str) -> None:
    assert romanized(said) == typed


def test_a_name_in_the_dictionary_is_spelled_as_it_is_there() -> None:
    said = "प्रिया और कृति Kubernetes पर काम कर रही हैं"
    assert romanized(said, names=["Priya", "Kriti", "Rahul"]) == (
        "Priya aur Kriti Kubernetes par kaam kar rahi hain"
    )
    # A common word stays itself, whatever name sounds like it.
    assert romanized("वह कल गया", names=["Gaya", "Kal"]) == "Woh kal gaya"


@pytest.mark.parametrize(
    ("switch", "style", "pasted"),
    [
        (False, "formal", "कल मिलते हैं, Priya."),
        (True, "formal", "Kal milte hain, Priya."),
        (True, "lowercase", "kal milte hain, Priya"),
    ],
)
def test_a_dictation_is_written_so_where_it_is_switched_on(
    switch: bool, style: str, pasted: str
) -> None:
    service = TalkiesService(Config())
    service.config.behavior.latin_hindi = switch
    service.config.styles = {"Slack": style}
    profile = CleanupProfile.from_config(service.config, "dictation")
    text = service._normalised("कल मिलते हैं, Priya.", profile, app_name="Slack")
    assert text == pasted
    # A meeting is written as it was heard.
    assert not CleanupProfile.from_config(service.config, "meeting").latin_hindi


def test_what_is_not_devanagari_is_left_alone() -> None:
    for text in ("Nothing here.", "", "東京 café 5।", "আমি বাংলা"):
        assert romanized(text) == text


def test_no_devanagari_is_ever_left() -> None:
    letters = [chr(code) for code in range(0x0900, 0x0980)]
    for first in letters:
        assert not has_devanagari(romanized("क" + first + "म")), first
    assert romanized("कि\u200dताब").isascii() or "\u200d" in romanized("कि\u200dताब")
