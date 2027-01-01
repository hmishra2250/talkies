"""Other words for what a question asks, for work talk in English, Hindi and Hinglish.

"When will we ship?" is answered by "The release goes live on Monday", which shares no word with
it. This table is what Ask knows of such pairs without downloading anything: short, hand-written,
and about work in general. A word found through it counts for less than the word itself
(retrieval.py), and a question whose words are in no list is searched as it was asked.

Each line is one idea, its ways of being said between commas; a way can be several words in a
row. ``SAME`` is one thing under several names, ``RELATED`` is what people say when they mean it.
Words are compared as terms.py does, so "ship" stands for "shipped" and "shipping" too.
"""

from __future__ import annotations

from functools import lru_cache

from .terms import words

SAME = """
    javascript, js
    typescript, ts
    kubernetes, k8s
    postgres, postgresql
    pull request, pr, merge request
    continuous integration, ci
    artificial intelligence, ai, एआई
    machine learning, ml, एमएल
    user experience, ux, यूएक्स
    user interface, ui, यूआई
    quality assurance, qa, क्यूए
    application, app, ऐप, एप
    api, एपीआई
    database, db, डेटाबेस, डाटाबेस
    authentication, auth
    single sign on, sso
    two factor authentication, two factor, 2fa
    service level agreement, sla
    command line, cli
    configuration, config
    production, prod
    repository, repo
    environment, env
    documentation, docs
    human resources, hr, एचआर
    product manager, pm
    advertising, advertisement, advert, ads, ad, विज्ञापन, vigyapan
    first quarter, q1
    second quarter, q2
    third quarter, q3
    fourth quarter, last quarter, q4
    percent, percentage, प्रतिशत, फीसदी, pratishat
    lakh, lakhs, लाख
    crore, करोड़
    design, डिज़ाइन, डिजाइन
    date, तारीख, tareekh, tarikh, taarikh
    customer, client, ग्राहक, grahak
    payment, भुगतान, bhugtan
    discount, छूट, chhoot, chhut
    holiday, vacation, छुट्टी, chhutti, chutti
    salary, वेतन, तनख्वाह, tankhwah, tankha
    office, दफ्तर, daftar, ऑफिस
    warehouse, गोदाम
    price, कीमत, दाम, keemat, kimat, daam
    money, पैसा, paisa, रुपये, rupaye
    contract, अनुबंध, anubandh
    decision, फैसला, faisla, निर्णय
    work, काम, kaam
    problem, दिक्कत, dikkat, समस्या, samasya, issue
    delay, देरी, deri, late, देर, der
    reason, वजह, wajah, कारण, kaaran
    responsibility, जिम्मेदारी, zimmedari, jimmedari
    new, नया, naya
    school, स्कूल, विद्यालय
    medicine, दवा, dawa, dawai
    doctor, डॉक्टर
    patient, मरीज, mareez
    week, हफ्ता, hafta, सप्ताह
    month, महीना, mahina
    year, साल, saal, वर्ष
    monday, सोमवार, somwar, somvar
    tuesday, मंगलवार, mangalwar
    wednesday, बुधवार, budhwar
    thursday, गुरुवार, guruwar
    friday, शुक्रवार, shukrawar, shukravar
    saturday, शनिवार, shaniwar
    sunday, रविवार, raviwar, itwar
"""

RELATED = """
    ship, release, launch, go live, live, roll out, rollout, deploy, out the door, लॉन्च, रिलीज़
    salary, pay, compensation, package, wage, asking for, offer
    cost, price, spend, spending, expense, pay, bill, fee, charge, खर्च, kharcha, kharch, लागत
    budget, spend, spending, allocated, set aside, limit, cap, बजट, खर्च, सीमा
    money, cash, funds, budget, amount, dollars, rupees
    profit, profitable, break even, losing money, make money, margin, in the black, मुनाफा, फायदा
    runway, cash, run out, money left, burn
    raise, funding, investment, investor, round, investors
    cancel, leave, leaving, churn, quit, drop off, unsubscribe
    quit, resign, leaving, notice, last day, इस्तीफा
    hire, hiring, recruit, recruitment, role, opening, vacancy, position, candidate, भर्ती
    hire, hiring, recruit, recruitment, applicant, applied, interview, भर्ती
    candidate, applicant, applied, interview, resume, portfolio
    fire, let go, lay off, layoffs, terminate
    away, holiday, leave, off, out of office, vacation, back on
    cover, in charge, stand in, fill in, handle, look after
    responsible, owner, own, in charge, take care, handle, assigned, take that, ज़िम्मेदारी, संभाल
    decide, agree, settle, choose, pick, go with, final, तय, tay
    approve, sign off, green light, agree, okay, मंजूरी, manzoori
    reject, decline, turn down, refuse, no to
    deadline, due, by when, before, last date, cut off, तक
    postpone, delay, slip, push back, push, move, later, reschedule, late, टाल
    fail, failure, outage, down, crash, break, broken, incident, went wrong, टूट, बंद
    bug, issue, problem, defect, error, broken, glitch
    fix, repair, solve, resolve, patch, sort out, ठीक
    slow, latency, speed, performance, takes long, fast, seconds, milliseconds
    cloud, upload, server, own machines, on premises, locally
    store, keep, save, kept, storage, hold
    private, privacy, confidential, sensitive, secret
    data, records, recordings, files, information
    security, secure, breach, vulnerability, password, access
    upgrade, update, migrate, migration, move to, version, end of life, out of support
    remove, delete, drop, get rid of, take out, scrap
    add, include, put in, introduce
    change, switch, replace, move, swap
    test, testing, trial, pilot, beta, try, qa
    build, write, develop, make, create
    review, look over, feedback, check, approve
    customer, user, account, subscriber, buyer
    complain, complaint, unhappy, frustrated, annoyed, ticket, शिकायत, shikayat
    support, help desk, ticket, tickets
    competitor, rival, alternative, competition
    contract, agreement, deal, terms, renew, sign
    supplier, vendor, agency, contractor, provider
    office, building, rent, lease, landlord, premises, किराया, kiraya
    travel, trip, flight, hotel, fly, यात्रा, yatra
    training, onboarding, course, workshop, learn
    marketing, campaign, promotion, advertising, ads, विज्ञापन, प्रचार
    discount, off, offer, cheaper, reduction, coupon
    refund, money back, reimburse, return, वापस
    invoice, bill, billing, बिल
    size, small, medium, large, capacity
    goal, target, objective, aim, लक्ष्य
    plan, roadmap, schedule, timeline, योजना
    meeting, call, session
    children, kids, students, बच्चे, bachche
    parents, families, mothers, fathers
    team, staff, people, employees, टीम, कर्मचारी
    increase, raise, grow, growth, up, higher, बढ़
    decrease, reduce, cut, lower, fall, drop, कम
    begin, start, kick off, commence, शुरू, shuru
    end, finish, complete, close, wrap up, done, खत्म, khatam
    buy, purchase, order, get, खरीद, kharid
    sell, sales, deal, revenue, बिक्री
    phone, mobile, iphone, android
    laptop, computer, machine, hardware, equipment
    lunch, food, dinner, catering, snacks, खाना, khana
    party, celebration, event, offsite
    speech, talk, presentation, slides, deck
"""


def _phrases(table: str) -> list[list[tuple[str, ...]]]:
    ideas = []
    for line in table.strip().splitlines():
        ways = [
            tuple(part for word in words(way) for part in word.parts)
            for way in line.split(",")
            if way.strip()
        ]
        ideas.append([way for way in dict.fromkeys(ways) if way])
    return ideas


@lru_cache(maxsize=1)
def _index() -> dict[tuple[str, ...], dict[tuple[str, ...], bool]]:
    """Each way of saying something: the others, and whether they are the same thing."""

    index: dict[tuple[str, ...], dict[tuple[str, ...], bool]] = {}
    for table, same in ((SAME, True), (RELATED, False)):
        for ways in _phrases(table):
            for way in ways:
                others = index.setdefault(way, {})
                for other in ways:
                    if other != way:
                        others.setdefault(other, same)
    return index


def others(phrase: tuple[str, ...]) -> dict[tuple[str, ...], bool]:
    """Other ways to say ``phrase`` (words as terms.py compares them), each with whether it is
    the same thing by another name."""

    return _index().get(phrase, {})
