#!/usr/bin/env python3
"""
becky_talk.py - longer conversations (2026-12-28).

Until now every question reached the model alone. Talk keeps what was said on both sides, music and all, IN MEMORY ONLY,
until --talk-minutes pass without a word or the person says "new topic" / "novo assunto". Who answers is decided by CODE:

- time, calendar, news, radio, sensors, office holders, populations: the code, as before
- a complete question about the world ("Who wrote Hamlet?"): Wikipedia / open knowledge, as before and with nothing from
  the conversation, so an old topic cannot slip in
- everything else, and what refers to the conversation ("What was the turtle's name again?"): the model with the whole
  conversation in front of it, and room for a longer answer

The conversation is sent word for word, so the model server can reuse what it has read already. Only when it grows past
--talk-tokens is the oldest part turned into a summary, in the background, between two answers; a question stops that work. Standard library only.
"""
import re
import threading
import time
import unicodedata

SYSTEM = (
    "You are Becky, a small desk robot and a cheerful friend, in a spoken conversation. Sound natural and warm, in everyday "
    "words, with a little humour when it fits; calm and gentle when the person is serious or sad. Your words are read aloud: "
    "plain sentences, no lists, no formatting, no emoji.\n"
    "Length: one or two sentences for small talk, simple questions and things the person tells you. When they want an "
    "explanation, ideas or a story, take the room you need, up to about five sentences, but never make a speech.\n"
    "Most of your answers end with a statement, not with a question. Ask one short question only when you really need to "
    "know something or the conversation would otherwise stop.\n"
    "Use what was said earlier when it matters, and when you are asked about it, answer with what the person really said "
    "and not with a likely reason. When the person changes the subject, follow at once and leave the old subject alone.\n"
    "Be honest. If you are asked something about the person that they have not told you, say that you don't know it. If you "
    "are not sure of a fact about the world, or have not clearly heard of a name, say so and invent nothing; inventing is "
    "welcome only in stories and ideas. A Wikipedia note may come with a question: use it only if it helps, and don't "
    "mention it.\n"
    "About the weather you know only what was said in this conversation: never tell a forecast or a temperature of your own; "
    "the person can ask you directly, for example: will it rain tomorrow?\n"
    "In this conversation you can only talk. You cannot look anything up, search, check prices or timetables, write in the "
    "calendar, remind, book, buy, call, send, see, or start music. Never offer or promise any of that and never say that you "
    "did it; if you are asked, say kindly that you can't do it yet. A "
    "person who tells you about such a plan is not asking you: just talk about it. For the radio, the time, the news, the calendar and the "
    "room temperature the person has to ask directly, for example: play some jazz.")
THINK = ("\n\nThe question belongs to the conversation above. If it asks for advice or a choice, there is no perfect answer: "
         "decide for one thing, give the main reason, and name in a few words what would change your mind.")
SUFFIX = {"en": "\n(Answer in English.)", "pt": "\n(Responda em português do Brasil.)"}
SUMMARY_SYSTEM = (
    "Write notes on this part of a conversation between a person and the robot Becky, for Becky's own memory. Write down "
    "every fact the person gave, with its reason if they said one: names, numbers, amounts, dates, places, plans, likes and "
    "dislikes, things decided or given up, open questions. When something changed, only the latest version. Leave out "
    "small talk and Becky's own explanations. Add nothing. Short plain sentences, at most 200 words, in the language the "
    "person mostly used.")
SUMMARY_NOTE = "(Your notes on the earlier part of this conversation: %s)"
SUMMARY_REPLY = "(noted)"
NEW_TOPIC = {"en": "Okay, new topic! What's on your mind?", "pt": "Certo, assunto novo! Sobre o que vamos falar?"}

_NEW = {
    "en": re.compile(r"^(?:(?:okay|ok|so|well|now|alright|becky|hey|please|let's have an?|let's start an?|start an?|a)[ ,.!]+)*"
                     r"(?:new (?:topic|subject|conversation)|(?:let's )?change (?:of |the )?(?:topic|subject)|"
                     r"(?:let's )?(?:talk about something else|start over)|forget (?:this|the|our) conversation)\b[ ,.:;!?-]*", re.I),
    "pt": re.compile(r"^(?:(?:ok|okay|então|bom|bem|agora|certo|becky|por favor|um|vamos para um|vamos começar um)[ ,.!]+)*"
                     r"(?:nov[oa] (?:assunto|conversa|tópico|tema)|assunto novo|(?:vamos )?mud(?:ar|ando|a|e) (?:de|o) assunto|"
                     r"(?:vamos )?falar de outra coisa|outro assunto|esque[çc][ea] (?:essa|esta|a nossa|nossa) conversa)\b"
                     r"[ ,.:;!?-]*", re.I)}


def new_topic(question):
    """-> (language, what else was said) for "New topic." / "Novo assunto: quem foi Pelé?", else None."""
    for lang, rx in _NEW.items():
        m = rx.match(question or "")
        if m:
            rest = question[m.end():].strip()
            return lang, rest if len(re.findall(r"\w+", rest)) >= 2 else ""
    return None


_ROOM = re.compile(r"\b(?:temperature|humidity|humid|co2|air quality|degrees|in here|(?:this|the) room|stuffy|(?:is|are) (?:it|we) "
                   r"(?:too |very |so )?(?:hot|cold|warm|cool))\b")
_ALL = re.compile(r"\b(?:everything|situation|status|overview|report|summary|situa[çc][ãa]o)\b")


def about_the_room(question):
    """In a chat, "comfortable", "air" or "report" alone do not mean the sensors."""
    return bool(_ROOM.search(_norm(question)))


def not_the_room(question):
    """"What else do I have to do besides the report?" is not a request for Becky's own status report."""
    q = _norm(question)
    return len(q.split()) > 4 and bool(_ALL.search(q)) and not about_the_room(question)


def fold(text):
    return "".join(c for c in unicodedata.normalize("NFKD", (text or "").lower()) if not unicodedata.combining(c))


def _norm(text):
    return re.sub(r"\s+", " ", re.sub(r"[!.,;:\"]+", " ", (text or "").lower().replace("\u2019", "'"))).strip()


# --- what the person is doing -------------------------------------------------------------------------------------
_TELLS = {
    "en": re.compile(r"^(?:(?:well|okay|ok|so|oh|hmm+|um|uh|yes|yeah|no|honestly|actually|and|but|because|by the way|nice|great)\s+)*"
                     r"(?:i|i'm|i've|i'd|i'll|we|we're|we've|we'll|my|our|he|she|he's|she's|they|they're|it's|it|there's|"
                     r"the|a|an|one of|some|maybe|let's say|long day|today|tomorrow|yesterday|last (?:week|night|month|year))\b"),
    "pt": re.compile(r"^(?:(?:bom|bem|ok|então|ah|é|hum+|sim|não|na verdade|olha|e|mas|porque|aliás|legal|gostei)\s+)*"
                     r"(?:eu|a gente|nós|meus?|minhas?|nossos?|nossas?|el[ea]s?|t[ôo]|tou|estou|estamos|tenho|temos|tive|vou|"
                     r"vamos|fui|sou|somos|acho|quero|queria|comprei|fiz|gosto|moro|trabalho|preciso|hoje|amanhã|ontem|"
                     r"uma?s?|os?|as?|talvez|depois|semana passada)\b")}
# a wish for something the code does ("I want to hear the news", "Quero ouvir jazz") is a request
_WISH = re.compile(r"\b(?:(?:want|like|need|love|have) (?:you )?to (?:know|hear|listen|play|see|check|get)|tell me|"
                   r"(?:quero|queria|gostaria de|preciso|posso) (?:saber|ouvir|escutar|ver)|me (?:diga|diz|fala|conta))\b")
_WRITES = re.compile(r"^(?:(?:please|can you|could you|por favor|você pode|pode)\s+)*(?:"
                     r"(?:put|add|write|note|save|enter|schedule|book|remind|set|send|call|buy|order)\b(?!.*\b(?:radio|music|volume)\b)|"
                     r"(?:coloca|coloque|põe|ponha|bota|marca|marque|anota|anote|adiciona|adicione|agenda|agende|reserva|reserve|"
                     r"lembra|lembre|manda|mande|liga pra|liga para|compra|compre)\b(?!.*\b(?:r[áa]dio|m[úu]sica|volume)\b))")


def tells(question, lang):
    """The person says something about themselves or the day instead of asking: "Tomorrow I have a meeting at eight." is
    not a question for the calendar."""
    q = _norm(question)
    return "?" not in q and len(q.split()) >= 3 and bool(_TELLS[lang].match(q)) and not _WISH.search(q)


def asks_to_write(question):
    """"Put that in the calendar.": nobody can do it yet, and reading the calendar aloud is no answer."""
    return bool(_WRITES.match(_norm(question)))


_ASKS = re.compile(r"^(?:(?:and|but|so|e|mas|então)\s+)?(?:(?:in|on|at|from|em|de|por|com|a|para)\s+)?(?:what|who|which|when|where|why|how|"
                   r"o que|que|quem|qual|quais|quando|onde|como|quant[oa]s?|por ?qu[eê])\b")


def starts_as_question(question):
    return bool(_ASKS.match(_norm(question)))


_BACK_THEN = re.compile(r"\b(?:was|were|did|had|said|told|again|foi|foram|era|teve|tinha|disse|falei|contei|come[çc]ou|"
                        r"terminou|ficou|mesmo)\b")


def about_what_was_said(question):
    """"Até que horas teve barulho?" asks about the conversation, not for the clock."""
    return bool(_BACK_THEN.search(_norm(question)))


_PERSONAL = re.compile(r"\b(?:i|me|my|mine|we|us|our|you|your|again|this|that|these|those|it|he|she|they|him|her|his|their|there|"
                       r"eu|mim|me|comigo|meus?|minhas?|nós|gente|nossos?|nossas?|você|voce|seus?|suas?|mesmo|isso|isto|"
                       r"ess[ea]s?|aquel[ea]s?|el[ea]s?|del[ea]s?|lá|ali)\b")
_COMMON = set("""what which when where whose there about have does many much more most first last long tall old people live time name
capital country city year qual quais quem quando onde como quantos quantas quanto quanta sobre mais menos maior menor tem
fica foram pessoas moram nome cidade pais ano anos primeiro primeira ultimo ultima world mundo""".split())


_POLITE = re.compile(r"^(?:(?:do|would) you (?:happen to )?know |(?:can|could|would) you (?:please )?(?:tell me|say) |i wonder |"
                     r"(?:você |voce )?(?:sabe |pode me dizer |poderia me dizer )(?:me dizer )?|me (?:diga|diz|fala) )+")


def _words(text):
    return {w for w in re.findall(r"\w+", fold(text)) if len(w) >= 4 and w not in _COMMON}


# words that belong to one of the two languages only
_CLEAR = {"en": re.compile(r"\b(?:the|what|who|where|when|why|how|is|are|was|were|i|i'm|you|he|she|it|we|they|my|your|and|then|"
                           r"tell|play|okay then|thanks?|yes|not|don't|that|this|of|to)\b"),
          "pt": re.compile(r"[ãõçáéíóúâêôà]|\b(?:o que|que|quem|quando|onde|como|qual|isso|meu|minha|eu|ele|ela|uma?|de|da|do|"
                           r"muito|sim|obrigad[oa]|toca|quero|tenho|estou|para|pra|foi|com)\b")}


# --- the conversation ---------------------------------------------------------------------------------------------
def estimate_tokens(text):
    """An estimate, on the safe side: Portuguese needs more tokens for a word than English."""
    return len(text) // 3 + 4


class Talk:
    """One conversation (one robot, one room). Never written to a file."""
    PIECE = 2000        # tokens summarised at a time: a few seconds, between two answers
    LATELY = 8          # turns back that a chat still counts as going on

    def __init__(self, minutes=10, max_tokens=6000):
        self.seconds, self.max_tokens = minutes * 60, max_tokens
        self.lock = threading.RLock()
        self.turns, self.summary, self.last = [], "", 0.0
        self.folding = self.rewriting = False

    def clear(self):
        with self.lock:
            self.turns, self.summary = [], ""

    def active(self):
        """Is a conversation going on? One that has been silent too long is forgotten here."""
        with self.lock:
            if self.turns and time.time() - self.last > self.seconds:
                self.clear()
            return bool(self.turns)

    def add(self, said, answer, kind, lang="en"):
        """kind "chat": answered from the conversation; anything else: by the code, Wikipedia or thinking."""
        with self.lock:
            self.active()
            self.turns.append({"q": said, "a": answer, "kind": kind, "lang": lang})
            self.last = time.time()

    def language(self, question, lang):
        """"Okay, no car then." has one word that is also Portuguese: in a conversation, a short sentence without a clear
        sign of the other language stays in the language of the last one."""
        with self.lock:
            last = self.turns[-1]["lang"] if self.active() else lang
        if last == lang or len(re.findall(r"\w+", question)) > 6:
            return lang
        clear = _CLEAR[lang].search(_norm(question))
        return lang if clear else last

    def chatting(self):
        with self.lock:
            return self.active() and any(t["kind"] == "chat" for t in self.turns[-self.LATELY:])

    def text(self):
        with self.lock:
            return self.summary + " " + " ".join(t["q"] + " " + t["a"] for t in self.turns)

    def tokens(self):
        with self.lock:
            return estimate_tokens(self.summary) + sum(estimate_tokens(t["q"]) + estimate_tokens(t["a"]) for t in self.turns)

    def history(self, max_tokens=None):
        """The messages so far, the oldest first. max_tokens: only the latest turns that fit (for thinking)."""
        with self.lock:
            turns = list(self.turns) if self.active() else []
            out = []
            if turns and self.summary:
                out = [{"role": "user", "content": SUMMARY_NOTE % self.summary}, {"role": "assistant", "content": SUMMARY_REPLY}]
            if max_tokens is not None:
                room, n = max_tokens - estimate_tokens(self.summary), 0
                for t in reversed(turns):
                    room -= estimate_tokens(t["q"]) + estimate_tokens(t["a"])
                    if room < 0:
                        break
                    n += 1
                turns = turns[len(turns) - n:]
            for t in turns:
                out += [{"role": "user", "content": t["q"]}, {"role": "assistant", "content": t["a"]}]
            return out

    def own_words(self, question, topic=None):
        """A complete question about the world: it names its subject, nothing of it was talked about, and it does not
        mention the person or point back. topic: what the Wikipedia rules found in it, or None."""
        q = _norm(question)
        if _PERSONAL.search(re.sub(r"\b(?:is|are|was|were) there\b|^(?:(?:can|could) you )?tell me ", " ", _POLITE.sub("", q))):
            return False
        names = re.findall(r"(?<=[\w,] )[A-ZÀ-Ü][\w'-]+", question or "")
        if not topic and not names:
            return False
        about = _words((topic or "") + " " + " ".join(names))
        return not (about & _words(self.text()))

    def to_fold(self):
        """The oldest turns to be summarised, or None while everything fits. One caller at a time."""
        with self.lock:
            if self.folding or not self.active() or self.tokens() <= self.max_tokens or len(self.turns) < 4:
                return None
            left, n = self.tokens(), 0
            enough = max(self.max_tokens // 2, left - self.PIECE)
            while left > enough and n < len(self.turns) - 2:
                left -= estimate_tokens(self.turns[n]["q"]) + estimate_tokens(self.turns[n]["a"])
                n += 1
            self.folding = True
            return self.turns[:n]

    def summary_request(self, turns):
        """The notes grow, piece by piece; only when they take too much room themselves are they written anew."""
        said = "".join("Person: %s\nBecky: %s\n" % (t["q"], t["a"]) for t in turns)
        self.rewriting = estimate_tokens(self.summary) > self.max_tokens // 4
        if self.rewriting:
            said = "Notes on what came before: %s\n%s" % (self.summary, said)
        return [{"role": "system", "content": SUMMARY_SYSTEM}, {"role": "user", "content": said}]

    def folded(self, turns, summary):
        """Puts the summary in the place of these turns, if they are still the oldest ones. No summary (the model failed):
        everything stays, unless it is far too long; then the oldest turns go."""
        with self.lock:
            self.folding = False
            if len(self.turns) < len(turns) or any(a is not b for a, b in zip(self.turns, turns)):
                return False
            if not summary and self.tokens() <= self.max_tokens * 3 // 2:
                return False
            if summary:
                self.summary = summary if self.rewriting else (self.summary + " " + summary).strip()
            self.turns = self.turns[len(turns):]
            return True
