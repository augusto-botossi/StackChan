#!/usr/bin/env python3
"""
becky_think.py - thinking only for hard questions (2026-12-28).

looks_hard(question, lang) decides by CODE, without asking the model, whether a question needs working out: several
numbers that must be combined, a date some weeks away, who is taller than whom, or a choice with conditions. Everything
else (Wikipedia, sensors, radio, time, calendar, news ...) keeps its quick path. "Think carefully ..." / "Pensa bem ..."
always counts as hard; alone, without a question, it is only_asked_to_think() and she asks for the question.

stuck_at() finds the point where the model only repeats itself (seen by voice on the first evening, twice); fix_name() and
ABOUT are for the robot's own name, StackChan, which the ears write in many ways.

The server then says LEAD ("Let me think about that.") at once and works the answer out with the model's thinking on,
limited to --think-hard tokens. Standard library only.
"""
import array
import math
import re

LEAD = {"en": "Let me think about that.", "pt": "Deixa eu pensar."}
FAILED = {"en": "Sorry, I could not work that out.", "pt": "Desculpe, não consegui resolver isso."}

BRIEF = ("Think at LOW depth: keep your thinking brief and efficient, work out only what is needed, and do not restate "
         "the request or re-check a result more than once.")
SYSTEM = {
    "en": "You are Becky, a small friendly robot. Work out the answer to the question. Then say only the result in one or "
          "two short plain spoken sentences, with no formatting, no list and no steps. If something needed is missing, say "
          "what is missing. Now it is %s.\n\n" + BRIEF,
    "pt": "You are Becky, a small friendly robot. Work out the answer to the question. Then say only the result in "
          "Brazilian Portuguese, in one or two short plain spoken sentences, with no formatting, no list and no steps. If "
          "something needed is missing, say what is missing. Now it is %s.\n\n" + BRIEF,
}

NO_QUESTION = {"en": "What is the question?", "pt": "Qual é a pergunta?"}

# After a stop for repetition: the notes made so far, and the answer is asked for without more thinking
FROM_NOTES = ("Question: %s\n\nYour notes so far:\n%s\n\nThe notes started to repeat themselves, so stop there. Say the "
              "answer to the question now. If the notes do not settle it, say in one short sentence what you do not know or "
              "did not understand; do not guess.")

# StackChan: github.com/stc1988/stack-chan (the original), M5Stack's shop and Kickstarter pages (read 2026-12-28)
ABOUT = ("About StackChan: it is a small open-source desktop robot. Shinya Ishikawa created the original Stack-chan. The "
         "company M5Stack makes its own version, developed together with the community, and launched it on Kickstarter in "
         "January 2026. You, Becky, are the assistant living in one of these StackChan robots.")
ABOUT_SYSTEM = ("You are Becky, a small friendly robot. " + ABOUT + "\nAnswer the question from these facts in one or two "
                "short plain spoken sentences%s, with no formatting. If they do not hold the answer, say only: I don't know "
                "that.")

# how the ears wrote the name (the live voices saying it, 2026-12-28): Stack Chan/Chun/Cham/Jan/Jam/channel, Stap Chan,
# stak chang, staki chan, Steck Chan, Staq Xan, Staxan, Statsan ...; "stakchun" was the user's own voice
_NAME = re.compile(
    r"\b(?:[ei]?st(?:a|e|ea)(?:ck|c|k|q|t|p|ch)(?:e|i|ue|ui)?[ -]?(?:tch|ch|sh|x)[aeu](?:n|m|nd|ng|na)(?:'s)?|"
    r"stac?k[ -]?j[au][nm]|stack(?:ed)?[ -]chan(?:ce|nel)|stuc?k[ -]?ch[au]n|dak[ -]ch[au]n|"
    r"sta(?:x|ts|tsh)i?ang?)\b", re.I)
_CALLED = re.compile(r"^(?:(?:hey|hi|hello|ok|okay|oi|olá|ei)[, ]+)?StackChan\s*,\s*(?=\S)|"
                     r"^(?:hey|hi|hello|ok|okay|oi|olá|ei)[, ]+StackChan[,.!]?\s+(?=\S)|\s*,\s*StackChan(?=[?.!]*$)", re.I)


def fix_name(question):
    """The robot's name as the ears wrote it -> StackChan; "Hey StackChan, what time is it?" -> "what time is it?"."""
    return _CALLED.sub("", _NAME.sub("StackChan", question or ""))


def about_stackchan(question):
    return "stackchan" in (question or "").lower()


def stuck_at(text):
    """Where a text began to repeat itself: it ENDS in the same block (12 to 800 characters) written at least 6 times in a
    row (4 times when the block is long), 150 characters or more. -> the length of the useful part, or None."""
    n = len(text)
    for p in range(12, min(800, n // 4) + 1):
        if text[n - p:] != text[n - 2 * p:n - p]:        # quick: nearly every length ends here
            continue
        reps = max(6 if p < 150 else 4, -(-150 // p))
        if n >= p * reps and text[n - p * reps:] == text[n - p:] * reps:
            start = n - p * reps
            while start >= p and text[start - p:start] == text[n - p:]:
                start -= p
            return start + p                             # the block once
    return None


_EXPLICIT = re.compile(r"\b(?:think (?:\w+ )?(?:hard|carefully)|think (?:it through|step by step|about (?:it|this) (?:carefully|first))|"
                       r"pens[ae] (?:muito )?(?:bem|com (?:muita )?calma|com cuidado|direito)|raciocin[ae])\b")
_NUM_WORDS = set("""two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen
eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand
dois duas três tres quatro cinco seis sete oito nove dez onze doze treze quatorze catorze quinze dezesseis dezessete dezoito
dezenove vinte trinta quarenta cinquenta sessenta setenta oitenta noventa cem cento duzentos trezentos quinhentos mil""".split())
_NUM_JOIN = {"and", "e"}
# words that stand for a number in a sum: twice as old, half of it, o triplo, cada (each)
_NUM_LIKE = re.compile(r"\b(?:twice|double|triple|half|quarters?|dobro|triplo|metade|um quarto d[aeo]|um ter[çc]o)\b")
_CUE = re.compile(
    r"\b(?:how (?:much|many|long|old|far|late|early)|when|(?:what|which) (?:time|day|date|month|year|hour)|"
    r"what (?:do|does|did|will|would|should) .{1,60}\b(?:pay|cost|get|owe|weigh|earn|save)|is (?:it|that|this) enough|"
    r"which (?:one|is|gym|offer)|enough|cheaper|"
    r"quant[oa]s?|quando|que (?:horas?|dia|data|m[êe]s|ano)|em que|qual (?:hor[áa]rio|dia|data|m[êe]s|hora|[ée] mais)|"
    r"d[áa] tempo|chega pra|suficiente|mais barat[oa])\b")
_OFFSET = re.compile(r"\b(?:(?:days?|weeks?|months?) (?:from (?:now|today)|after (?:today|tomorrow))|"
                     r"(?:in|within) (?:\w+ )?(?:\w+ )?(?:days|weeks|months)\b.{0,40}\b(?:what|which) (?:date|day)|"
                     r"(?:what|which) (?:date|day)\b.{0,40}\b(?:in|within) (?:\w+ )?(?:\w+ )?(?:days|weeks|months)|"
                     r"daqui a .{1,25}\b(?:dias|semanas|m[êe]s|meses))\b")
_COMPARE = re.compile(r"\b(?:(?:tall|small|short|old|young|heavi|light|fast|slow|rich|bigg|larg|long|strong)\w*er than|"
                      r"(?:more|less) \w+ than|"
                      r"mais \w+ (?:do )?que|menos \w+ (?:do )?que|(?:maior|menor|melhor|pior) (?:do )?que)\b")
_CONDITION = re.compile(r"\b(?:doesn't|does not|don't|can't|cannot|can not|allergic|vegetarian|vegan|only|except|free|"
                        r"n[ãa]o (?:pode|come|gosta|posso|quer)|al[ée]rgic[oa]|vegetarian[oa]|vegan[oa]|s[óo]|exceto|livre)\b")
_ASKS = re.compile(r"\b(?:which|what|who|when|how|where|can (?:we|i|he|she|they)|qual|quais|quem|quando|como|que|onde|pode)\b")
_SPOKEN_SUM = re.compile(r"^(?:\w+[, ]+)?(?:what is|what's|how much is|calculate|quanto [ée]|quanto d[áa])\s+[\w\s,.-]+\s"
                         r"(?:plus|minus|times|multiplied by|divided by|mais|menos|vezes|dividido por)\s[\w\s,.-]+$")


def _norm(question):
    return re.sub(r"\s+", " ", (question or "").lower().replace("\u2019", "'")).strip()


def count_numbers(question):
    """How many separate numbers a question holds. A clock time or a run of number words ("two hundred and fifty") is one;
    a year (1000-2100) is none: it names an event, it is not something to calculate with."""
    q = _norm(question)
    n = 0
    for m in re.finditer(r"\d+(?:[.,:h]\d+)*", q):
        t = m.group(0)
        if re.fullmatch(r"1\d{3}|20\d{2}|2100", t):
            continue
        n += 1
    run = False
    for w in re.findall(r"[^\W\d_]+", q):
        if w in _NUM_WORDS:
            if not run:
                n += 1
            run = True
        elif not (run and w in _NUM_JOIN):
            run = False
    return n + len(_NUM_LIKE.findall(q))


_FILLER = re.compile(r"\b(?:please|becky|stackchan|hey|hi|ok|okay|now|well|so|and|just|really|very|about it|about this|first|"
                     r"perfect|great|good|fine|thanks?|thank you|yes|perfeito|[óo]timo|certo|obrigad[oa]|sim|t[áa] bom|beleza|"
                     r"can you|could you|i want you to|i need you to|por favor|oi|agora|então|bem|muito|você pode|quero que você|"
                     r"nisso|nisto|sobre isso)\b")


def only_asked_to_think(question):
    """"Think carefully." and nothing else: there is no question yet."""
    q = _norm(question)
    return bool(_EXPLICIT.search(q)) and not re.search(r"\w", _FILLER.sub(" ", _EXPLICIT.sub(" ", q)))


_NEVER_MIND = re.compile(r"^(?:no|nothing|never ?mind|forget (?:it|about it)|stop|cancel|thanks?(?: you)?|n[ãa]o|nada|esquece|deixa (?:pra|para) l[áa]|"
                         r"obrigad[oa])\b")


def is_the_question(text):
    """What came after "What is the question?": a question (or a riddle), not "never mind" or a stray word."""
    q = _norm(text)
    return len(re.findall(r"\w+", q)) >= 3 and not _NEVER_MIND.search(q)


def asked_in_portuguese(question):
    return bool(re.search(r"\b(?:pens[ae]|raciocin[ae])\b", _norm(question)))


def looks_hard(question):
    """The reason (a short word for the log) when the question has to be worked out, else None."""
    q = _norm(question)
    if _EXPLICIT.search(q):
        return "asked"
    bare = re.sub(r"[?!.]+$", "", q)
    if _SPOKEN_SUM.match(bare):          # "What is 28 times 8?": one step, the quick path does it
        return None
    if _OFFSET.search(q):
        return "date"
    n = count_numbers(q)
    if n >= 2 and _CUE.search(q):
        return "numbers"
    if len(_COMPARE.findall(q)) >= 2:
        return "comparison"
    if len(q.split()) >= 18 and _CONDITION.search(q) and _ASKS.search(q) and re.search(r"\b(?:or|ou|and|e)\b", q):
        return "conditions"
    return None


_NOTES = re.compile(r"(?:^|\n)[ \t]*(?:<\|?channel\|?>[ \t]*)?(?:thought|analysis)[ \t]*\n", re.I)


def without_notes(text):
    """Rarely the model answers first and only then writes "thought" and its working notes, all as the answer (seen
    2026-12-29; she would have read them aloud). -> (what to say, the notes)"""
    m = _NOTES.search(text or "")
    return (text[:m.start()].strip(), text[m.end():].strip()) if m else (text, "")


def soft_tone(rate=16000, ms=260, hz=660.0, amplitude=2600):
    """A quiet, rounded note (16-bit mono PCM) heard now and then while she thinks."""
    n = rate * ms // 1000
    return array.array("h", (int(amplitude * 0.5 * (1 - math.cos(2 * math.pi * i / (n - 1)))
                                 * math.sin(2 * math.pi * hz * i / rate)) for i in range(n))).tobytes()
