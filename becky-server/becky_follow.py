#!/usr/bin/env python3
"""
becky_follow.py - follow-up questions (2026-12-28).

Each question reaches the model alone, so "Em que ano foi isso?" after "Quem descobriu o Brasil?" had nothing to point to
and she said "Não sei.". The server now keeps the last knowledge question and its answer for a few minutes (in memory
only). When a new question points back (isso, ele, lá, that, he, there, "And in Germany?"), points_back() says so by CODE,
the model writes it out in full from the last few exchanges, parse_rewrite() checks the result, and the full question takes the
usual way: Wikipedia, open knowledge, thinking. Questions that do not point back cost nothing. Standard library only.
"""
import re
import unicodedata

KEEP_SECONDS = 180          # how long "that" can still mean the last answer

MAX_WORDS = 14              # a longer question brings its own facts, and a rewrite could lose one of them
KEEP_EXCHANGES = 3          # "What year was that?" and then "Where was he born?": he is one answer further back

SYSTEM = ("You rewrite the last question of a conversation so that it can be understood alone. Replace the words that point "
          "back (%s) by the thing, person, event or place they mean; look at the latest question and answer first. A person "
          "word can only mean a person, a place word only a place. Take over the facts and numbers that are needed. Write in "
          "%s and keep what is asked. Do not answer. Only if the last question does not depend on the conversation, or is "
          "about here and now, the robot or the person speaking, repeat it unchanged. Reply with the question only.")
_WORDS = {"en": ("that, it, he, she, they, there", "English"),
          "pt": ("isso, ele, ela, lá, dele, dela, a missing subject", "Brazilian Portuguese")}
EXAMPLES = {
    "en": (((("Who painted the Mona Lisa?", "Leonardo da Vinci painted the Mona Lisa."),), "When was that?",
            "When was the Mona Lisa painted?"),
           ((("Who painted the Mona Lisa?", "Leonardo da Vinci painted the Mona Lisa."),
             ("When was the Mona Lisa painted?", "It was painted between 1503 and 1519.")), "Where was he born?",
            "Where was Leonardo da Vinci born?"),
           ((("What is the capital of Japan?", "Tokyo is the capital of Japan."),), "What about Italy?",
            "What is the capital of Italy?"),
           ((("What is the capital of Japan?", "Tokyo is the capital of Japan."),), "What is that on the table?",
            "What is that on the table?"),
           ((("The film starts at 20:10 and lasts 90 minutes. When does it end?", "It ends at 21:40."),),
            "And if it starts at 20:30?", "The film starts at 20:30 and lasts 90 minutes. When does it end?")),
    "pt": (((("Quem inventou o telefone?", "Alexander Graham Bell inventou o telefone."),), "Quando foi isso?",
            "Quando o telefone foi inventado?"),
           ((("Quem inventou o telefone?", "Alexander Graham Bell inventou o telefone."),
             ("Quando o telefone foi inventado?", "O telefone foi inventado em 1876.")), "E ele nasceu onde?",
            "Onde Alexander Graham Bell nasceu?"),
           ((("Qual é a capital do Japão?", "A capital do Japão é Tóquio."),), "E da Itália?",
            "Qual é a capital da Itália?"),
           ((("Qual é a capital do Japão?", "A capital do Japão é Tóquio."),), "O que é isso na mesa?",
            "O que é isso na mesa?"),
           ((("O filme começa às 20:10 e dura 90 minutos. A que horas termina?", "O filme termina às 21:40."),),
            "E se começar às 20:30?", "O filme começa às 20:30 e dura 90 minutos. A que horas termina?")),
}

_EN = re.compile(r"\b(?:it|its|it's|that|that's|those|he|he's|him|his|she|she's|her|hers|they|them|their|theirs|there)\b")
_EN_THERE = re.compile(r"\b(?:is|are|was|were|exist) there\b|\bthere(?:'s| is| are| was| were)\b")
_PT = re.compile(r"\b(?:isso|disso|nisso|aquilo|daquilo|naquilo|ess[ea]s?|dess[ea]s?|ness[ea]s?|aquel[ea]s?|daquel[ea]s?|"
                 r"naquel[ea]s?|el[ea]s?|del[ea]s?|nel[ea]s?|lá|ali)\b")
_START = {"en": re.compile(r"^(?:and|but|or|what about|how about)\b"), "pt": re.compile(r"^(?:e|mas|ou)\b")}
_BARE = {"en": re.compile(r"^(?:why|when|where|who|how|how so|how come|why not|why is that|since when|which one)$"),
         "pt": re.compile(r"^(?:por qu[eê]|porqu[eê]|quando|onde|quem|como|como assim|desde quando|qual)$")}
# Portuguese drops the subject: "Quando morreu?", "Em que ano foi?", "Onde nasceu?"
_NO_SUBJECT = re.compile(r"^(?:quando|onde|como|por que|de que|em que (?:ano|dia|m[êe]s|s[ée]culo|pa[íi]s|cidade)|"
                         r"com quantos anos|quantos anos)\s+(?:foi|era|morreu|nasceu|viveu|aconteceu|come[çc]ou|terminou|"
                         r"acabou|fica|tinha|surgiu|estudou|trabalhou)$")
# here and now, the radio, the weather, the robot: these keep the way they have
_NOT_BACK = re.compile(r"\b(?:songs?|music|radio|station|volume|louder|quieter|weather|rain\w*|snow\w*|forecast|sunny|joke|"
                       r"m[úu]sicas?|r[áa]dio|esta[çc][ãa]o|tocando|cantando|chov\w+|chuva|neve|nevando|previs[ãa]o|"
                       r"l[áa] fora|piada|out there|in here|over there)\b")
# "What date was that?" sounds like a question for the clock, but it is about the past
_PAST = re.compile(r"\b(?:was|were|did|happened|foi|foram|era|aconteceu|nasceu|morreu)\b")


def _norm(text):
    return re.sub(r"\s+", " ", re.sub(r"[?!.,;:\"]+", " ", (text or "").lower().replace("\u2019", "'"))).strip()


def points_back(question, lang):
    """Does the question need the one before it? By code: nothing is asked of the model for the others."""
    q = _norm(question)
    if not q or len(q.split()) > MAX_WORDS or _NOT_BACK.search(q):
        return False
    if _BARE[lang].match(q) or (_START[lang].match(q) and len(q.split()) <= 7):
        return True
    if lang == "pt":
        return bool(_PT.search(q) or _NO_SUBJECT.match(q))
    return bool(_EN.search(_EN_THERE.sub(" ", q)))


def about_the_past(question):
    return bool(_PAST.search(_norm(question)))


def _form(exchanges, question):
    return "".join("Question: %s\nAnswer: %s\n" % (q, a[:600]) for q, a in exchanges) + "Last question: " + question


def messages(exchanges, question, lang):
    """exchanges: [(question, answer), ...], the oldest first."""
    out = [{"role": "system", "content": SYSTEM % _WORDS[lang]}]
    for before, new, full in EXAMPLES[lang]:
        out += [{"role": "user", "content": _form(before, new)}, {"role": "assistant", "content": full}]
    return out + [{"role": "user", "content": _form(exchanges, question)}]


def _fold(text):
    return "".join(c for c in unicodedata.normalize("NFKD", (text or "").lower()) if not unicodedata.combining(c))


def parse_rewrite(raw, question, exchanges, why=None):
    """The full question, or None (unchanged, or it fails a check: a name or number from nowhere, too long, not one line)."""
    why = why if why is not None else []
    text = re.sub(r"^(?:(?:last|new|rewritten) )?question\s*:\s*", "", (raw or "").strip(), flags=re.I).strip(" \"'")
    if not text or "\n" in text or len(text) > 300:
        why.append("form")
        return None
    if _norm(text) == _norm(question):
        why.append("unchanged")
        return None
    known = set(re.findall(r"\w+", _fold(" ".join([question] + [t for e in exchanges for t in e]))))
    for m in re.finditer(r"\w+", text):
        w = m.group(0)
        starts = not m.start() or text[:m.start()].rstrip()[-1:] in (".", "?", "!")
        if (re.search(r"\d", w) or (not starts and w[0].isupper())) and _fold(w) not in known:
            why.append("new(%s)" % w)
            return None
    return text if text[-1] in "?.!" else text + "?"


def worth_keeping(result):
    """True: a knowledge answer to point back to. False: sensors, clock, calendar, news: "that" now means those, so the
    older one is dropped. None: radio, language, no question yet, or a refusal without a source: nothing changes."""
    route, skill = result.get("route") or "", result.get("skill") or ""
    if not result.get("ok") or route == "think:no_question" or skill in ("radio", "language"):
        return None
    if {"cancelled", "timeout"} & set(result.get("guard") or []):
        return None
    if route or result.get("wiki") or skill in ("office", "population", "about"):
        return True
    return False if skill or result.get("facts") else None
