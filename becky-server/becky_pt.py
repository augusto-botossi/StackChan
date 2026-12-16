#!/usr/bin/env python3
"""Brazilian Portuguese for Becky (Phase 1, 2026-12-16).

Pure functions, no model and no ZIM access: language detection, Portuguese question patterns (office holders,
populations, Wikipedia topics, open questions, sensor questions), the code-built Portuguese sentences and the
small text fixes for Portuguese passages. becky_server.Becky.ask_pt does the lookups and the model calls.

Design (decided with the user):
- English path unchanged; a question detected as Portuguese takes its own path in the server.
- The system prompt stays the English one (llama-server keeps its cache); a Portuguese instruction is added to the
  USER message (ANSWER_SUFFIX). The refusal is "Não sei.".
- Office holders: neutral wording "o cargo de prefeito de X é ocupado por Y" (the infobox has no gender).
- Numbers in code-built answers in Portuguese format (98.765).
- Mayors/populations read the English infobox first (small German towns are better and fresher there), then the
  Portuguese one; general knowledge reads the Portuguese Wikipedia first, then the English one (names)."""
import re
import unicodedata

REFUSAL_PT = "Não sei."
FALLBACK_ERROR_PT = "Desculpe, meu cérebro não está respondendo agora."
WARMING_MESSAGE_PT = "Ainda estou acordando. Pergunte de novo daqui a um minuto."
ANSWER_SUFFIX = ("\n(Responda em português do Brasil, em uma ou duas frases curtas e simples, sem formatação. "
                 "Se não souber, diga apenas: Não sei.)")

MONTHS_PT = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
             "novembro", "dezembro")
_MONTHS_EN = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
              "november", "december")

# ----------------------------------------------------------------------------
# Language detection
# ----------------------------------------------------------------------------
_PT_WORDS = set("""que qual quais quem quando onde como quantos quantas quanto quanta porque por é são foi era está estão
estamos o os do da dos das no na nos nas um uma uns umas não você vocês meu minha nosso nossa tem têm há pelo pela com
sem sobre isso este esta esse essa aqui agora hoje amanhã ontem toca toque pare música notícias agenda horas obrigado
obrigada sim olá oi de em e se ao aos às fica moram vivem mais menor maior""".split())
_EN_WORDS = set("""what who when where why how which is are was were the of in on at to do does did many much tell please
can could you my your it this that there here and an we they he she has have had be been from with about time""".split())


def fold(text):
    """Lower case without accents: 'Austrália' -> 'australia'."""
    return "".join(c for c in unicodedata.normalize("NFKD", (text or "").lower()) if not unicodedata.combining(c))


def detect_lang(text):
    """'pt' or 'en' (English when unsure). Words count one each; any Portuguese accent letter counts one more.
    'Who was Pelé?' stays English, 'Quem foi William Shakespeare?' is Portuguese."""
    t = (text or "").lower().replace("’", "'")
    words = re.findall(r"[a-zà-ÿ']+", t)
    pt = sum(1 for w in words if w in _PT_WORDS)
    en = sum(1 for w in words if w in _EN_WORDS)
    if re.search(r"[ãõçâêôáéíóúà]", t):
        pt += 1
    return "pt" if pt > en else "en"


# ----------------------------------------------------------------------------
# Normalising a Portuguese question
# ----------------------------------------------------------------------------
_POLITE_PT = re.compile(r"^(?:(?:becky|oi|olá|ola|ei|hey|ok|okay|então|entao|bom|por favor)\s+)*"
                        r"(?:(?:você|voce) (?:sabe|pode me dizer|poderia me dizer)\s+|sabe\s+|me (?:diga|diz|fala|conta)\s+|"
                        r"(?:pode|poderia) me dizer\s+|diga(?:-me)?\s+|(?:eu )?gostaria de saber\s+)?")
_ARTICLE = re.compile(r"^(?:o|a|os|as)\s+")
_DEICTIC_PT = re.compile(r"\b(aqui|ali|aí|lá|isso|isto|esse|essa|este|esta|meu|minha|meus|minhas|nosso|nossa|você|"
                         r"vocês|hoje|agora|amanhã|ontem|dentro|fora)\b")


def norm(question):
    q = (question or "").lower().replace("’", "'")
    q = re.sub(r"[?!.,;:¿¡\"]+", " ", q)
    q = re.sub(r"\s+", " ", q).strip()
    q = re.sub(r"\s+por favor$", "", q)
    return _POLITE_PT.sub("", q).strip()


def _place(text):
    return _ARTICLE.sub("", text.strip()).strip()


def _ok_topic(topic):
    return bool(topic) and len(topic) <= 60 and len(topic.split()) <= 6 and not _DEICTIC_PT.search(topic)


# ----------------------------------------------------------------------------
# Office holders and populations (code-built sentences)
# ----------------------------------------------------------------------------
_OFFICE_Q = re.compile(r"^quem (?:é|e|eh|são|sao) (?:o |a |os |as )?(?:atual |atuais |nov[oa] )?"
                       r"(prefeit[oa]s?|governador(?:a)?|president[ea]|primeir[oa][ -]ministr[oa]|chanceler|rei|rainha|monarca)"
                       r" (de|da|do|dos|das|em|no|na) (.+?)(?: (?:atualmente|hoje|agora|neste momento))?$")
_OFFICE_KEY = (("prefeit", "mayor"), ("governador", "governor"), ("president", "president"), ("primeir", "prime minister"),
               ("chanceler", "chancellor"), ("rainha", "queen"), ("rei", "king"), ("monarca", "monarch"))
_OFFICE_PT = {"mayor": "prefeito", "lord mayor": "prefeito", "first mayor": "prefeito", "governing mayor": "prefeito",
              "head of government": "chefe de governo", "governor": "governador", "president": "presidente",
              "prime minister": "primeiro-ministro", "premier": "primeiro-ministro", "chancellor": "chanceler",
              "monarch": "monarca", "king": "monarca", "queen": "monarca", "sovereign": "monarca",
              # labels of the Portuguese infoboxes
              "prefeito": "prefeito", "presidente": "presidente", "primeiro-ministro": "primeiro-ministro",
              "chanceler": "chanceler", "monarca": "monarca", "rei": "monarca", "rainha": "monarca",
              "governador": "governador"}


def office_question(question):
    """'Quem é o prefeito de Recklinghausen?' -> ('mayor', 'de', 'recklinghausen'); otherwise None."""
    m = _OFFICE_Q.match(norm(question))
    if not m:
        return None
    word, prep, place = m.group(1), m.group(2), _place(m.group(3))
    if not _ok_topic(place):
        return None
    key = next(k for start, k in _OFFICE_KEY if word.startswith(start))
    return key, prep, place


_POP_Q = (re.compile(r"^quant[oa]s (?:pessoas|habitantes|moradores|residentes) (?:moram|vivem|residem|há|ha|existem|tem|têm) "
                     r"(?:em|no|na|nos|nas) (.+)$"),
          re.compile(r"^quantos habitantes (?:tem|têm|possui) (.+)$"),
          re.compile(r"^qual (?:é |e )?a popula[cç][aã]o (?:de|do|da|dos|das) (.+)$"))


def population_question(question):
    """'Quantas pessoas moram em Freiberg?' -> 'freiberg'; otherwise None."""
    q = norm(question)
    for rx in _POP_Q:
        m = rx.match(q)
        if m and _ok_topic(_place(m.group(1))):
            return _place(m.group(1))
    return None


def month_pt(asof):
    """'June 2026' -> 'junho de 2026' (None stays None)."""
    if not asof:
        return None
    parts = asof.split()
    if len(parts) == 2 and parts[0].lower() in _MONTHS_EN:
        return "%s de %s" % (MONTHS_PT[_MONTHS_EN.index(parts[0].lower())], parts[1])
    return asof


def number_pt(number):
    """'98,765' / '97 956' / '97956' -> '98.765' (a head count: whole number)."""
    digits = re.sub(r"\D", "", str(number))
    return "{:,}".format(int(digits)).replace(",", ".") if digits else str(number)


def _spoken_place(hit_place, said_place):
    """The article's name when it is the place that was said (keeps 'Reichenbach, Saxony'), else the words as said."""
    if fold(hit_place).split(",")[0].strip() == fold(said_place):
        return hit_place
    return " ".join(w if w in ("de", "da", "do", "das", "dos", "e") else w.capitalize() for w in said_place.split())


def office_sentence(hit, oq):
    """-> 'Segundo a Wikipédia, em junho de 2026, o cargo de prefeito de Recklinghausen é ocupado por Erik Muster.'"""
    office = _OFFICE_PT.get(hit["office"].lower(), hit["office"])
    when = month_pt(hit.get("asof"))
    lead = "Segundo a Wikipédia, em %s," % when if when else "Segundo a Wikipédia,"
    return "%s o cargo de %s %s %s é ocupado por %s." % (lead, office, oq[1], _spoken_place(hit["place"], oq[2]),
                                                          hit["name"])


def population_sentence(hit, said_place=None):
    """-> 'Segundo a Wikipédia, em junho de 2026, Torgau tem 98.765 habitantes.'"""
    when = month_pt(hit.get("asof"))
    lead = "Segundo a Wikipédia, em %s," % when if when else "Segundo a Wikipédia,"
    place = _spoken_place(hit["place"], said_place) if said_place else hit["place"]
    return "%s %s tem %s habitantes." % (lead, place, number_pt(hit["number"]))


# ----------------------------------------------------------------------------
# Wikipedia topics, open questions, sensor questions
# ----------------------------------------------------------------------------
_FIELD_FOCUS = {"capital": "capital", "moeda": "moeda", "altura": "altura", "língua oficial": "língua",
                "lingua oficial": "língua", "idioma oficial": "língua", "língua": "língua", "idioma": "língua",
                "área": "área", "area": "área"}
_VERB_FOCUS = {"inventou": "inventou", "descobriu": "descobriu", "escreveu": "escreveu", "pintou": "pintou",
               "fundou": "fundou", "construiu": "construiu", "criou": "inventou", "compôs": "escreveu",
               "dirigiu": "dirigiu"}
_WHEN_FOCUS = {"nasceu": "nasceu", "morreu": "morreu", "faleceu": "morreu"}
_TOPIC_RX = (
    (re.compile(r"^quem (?:foi|é|e|era) (.+)$"), "who"),
    (re.compile(r"^o que (?:é|e|foi|são|sao|era) (?:o |a |os |as |um |uma )?(.+)$"), "what"),
    (re.compile(r"^(?:qual|quais) (?:é |e |era |são |sao )?(?:o |a )?(capital|moeda|altura|área|area|língua oficial|"
                r"lingua oficial|idioma oficial|língua|idioma) (?:de|da|do|dos|das) (.+)$"), "field"),
    (re.compile(r"^quem (inventou|descobriu|escreveu|pintou|fundou|construiu|criou|compôs|dirigiu) (.+)$"), "verb"),
    (re.compile(r"^quando (nasceu|morreu|faleceu) (.+)$"), "when"),
    (re.compile(r"^quando (.+?) (nasceu|morreu|faleceu)$"), "when2"),
    (re.compile(r"^onde (?:fica|está|esta|ficam) (.+)$"), "where"),
    (re.compile(r"^(?:(?:fale|conte|diga|explique|fala|conta)(?: me| -me|-me)? )?(?:algo |um pouco |mais )?sobre (.+)$"),
     "about"),
)


def extract_topic(question):
    """(topic, focus) for a Portuguese knowledge question, or None. Focus keys are Portuguese ones known to
    becky_wiki._FOCUS_WORDS ('capital', 'moeda', 'altura', 'nasceu' ...) or None."""
    q = norm(question)
    for rx, kind in _TOPIC_RX:
        m = rx.match(q)
        if not m:
            continue
        if kind in ("who", "what", "about"):
            topic, focus = m.group(1), None
        elif kind == "field":
            topic, focus = m.group(2), _FIELD_FOCUS.get(m.group(1))
        elif kind == "verb":
            topic, focus = m.group(2), _VERB_FOCUS.get(m.group(1))
        elif kind == "when":
            topic, focus = m.group(2), _WHEN_FOCUS.get(m.group(1))
        elif kind == "when2":
            topic, focus = m.group(1), _WHEN_FOCUS.get(m.group(2))
        else:
            topic, focus = m.group(1), "fica"
        topic = _place(topic)
        return (topic, focus) if _ok_topic(topic) else None
    return None


_OPEN_RX = re.compile(r"^(?:por ?que|porque|como (?:funciona|funcionam|é feit[oa]|são feit[oa]s|se forma|se formam|voa|"
                      r"voam|surge|surgiu|nasce)|qual (?:é |e )?(?:o|a) (?:maior|menor|mais|melhor|primeir)|"
                      r"quais (?:são |sao )?(?:os|as) (?:maiores|menores|mais)|em que ano|quanto (?:é|e|dá|da) |"
                      r"quant[oa]s \w+(?: \w+)? (?:existem|há|ha|tem|têm|possui|cabem)\b)")


def is_open(question):
    """Famous general-knowledge questions the model answers itself (why/how, superlatives, how many, arithmetic)."""
    q = norm(question)
    return bool(_OPEN_RX.match(q)) and not _DEICTIC_PT.search(q) and not office_question(question) \
        and not population_question(question)


_SENSOR_RX = re.compile(r"\b(temperatura|graus|quente|frio|calor|umidade|úmido|co2|carbono|o ar|ventila\w*|janelas?|"
                        r"onde estamos|em que cidade|que cidade|altitude|nível do mar|coordenadas|latitude|longitude|"
                        r"que horas|horas são|que hora)\b")
PT_TOPIC_PATTERNS = {
    "coordinates": r"\b(coordenadas?|latitude|longitude|gps)\b",
    "town": r"\b(onde estamos|que cidade|em que cidade|cidade|lugar|localização|perto)\b",
    "temperature": r"\b(temperatura|graus?|quente|frio|calor|fresco|casaco|confortável)\b",
    "humidity": r"\b(umidade|úmido|seco|abafado)\b",
    "co2": r"\b(co2|carbono|o ar|ar|abafado|ventila\w*|janelas?|respir\w*)\b",
    "altitude": r"\b(altitude|nível do mar)\b",
    "time": r"\b(horas?|relógio|tarde|cedo|minutos?)\b",
}
_FACT_ORDER = ["town", "coordinates", "temperature", "humidity", "co2", "altitude", "time"]


def is_sensor(question):
    return bool(_SENSOR_RX.search(norm(question)))


def fact_topics(question):
    """The sensor facts a Portuguese question asks about (names as in becky_server.FACT_ORDER)."""
    q = norm(question)
    topics = [t for t in _FACT_ORDER if re.search(PT_TOPIC_PATTERNS[t], q)]
    if "co2" in topics and "humidity" not in topics:
        topics.append("humidity")
    return [t for t in _FACT_ORDER if t in topics]


_COUNTRY_PT = {"Germany": "Alemanha", "Brazil": "Brasil", "Portugal": "Portugal", "Austria": "Áustria",
               "Switzerland": "Suíça", "France": "França", "Netherlands": "Países Baixos", "Belgium": "Bélgica",
               "Luxembourg": "Luxemburgo", "Italy": "Itália", "Spain": "Espanha", "United States": "Estados Unidos",
               "United Kingdom": "Reino Unido"}


def localize_facts(text):
    """Sensor facts for a Portuguese answer: 'near Recklinghausen, Germany' -> 'near Recklinghausen, Alemanha', so the
    model's Portuguese country name is not taken for an invented name."""
    for en, pt in _COUNTRY_PT.items():
        text = re.sub(r"\b%s\b" % re.escape(en), pt, text or "")
    return text


def fix_numbers(answer):
    """'2 995,30 metros' (Portuguese Wikipedia style) -> '2.995,30 metros', so the voice reads one number."""
    return re.sub(r"(?<=\d)[ \u00a0\u202f](?=\d{3}\b)", ".", answer or "")


def localize_passage(text):
    """Words Becky's English text cleaning puts into passages: '30,12 km squared' -> '30,12 km quadrados'."""
    t = re.sub(r"\bsquared\b", "quadrados", text or "")
    return re.sub(r"\bcubed\b", "cúbicos", t)
