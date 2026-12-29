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
try:
    from becky_radio import drop_repeats          # 'Piano Jazz Lounge Jazz Piano Lounge' -> 'Piano Jazz Lounge'
except ImportError:
    def drop_repeats(text):
        return text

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
# "E qual é a capital da França?" is the same question without its "E"; "E a Argentina?" is left as it is (2026-12-28)
_JOIN_PT = re.compile(r"^(?:e|mas|ou)\s+(?=(?:(?:de|em|com|por|para|a|desde|até)\s+)?(?:o que|que|quem|qual|quais|quando|onde|"
                      r"como|quant[oa]s?|por ?qu[eê]|porqu[eê])\b)")
_ARTICLE = re.compile(r"^(?:o|a|os|as)\s+")
_DEICTIC_PT = re.compile(r"\b(aqui|ali|aí|lá|isso|isto|esse|essa|este|esta|meu|minha|meus|minhas|nosso|nossa|você|"
                         r"vocês|hoje|agora|amanhã|ontem|dentro|fora)\b")


def norm(question):
    q = (question or "").lower().replace("’", "'")
    q = re.sub(r"[?!.,;:¿¡\"]+", " ", q)
    q = re.sub(r"\s+", " ", q).strip()
    q = re.sub(r"\s+por favor$", "", q)
    return _JOIN_PT.sub("", _POLITE_PT.sub("", _JOIN_PT.sub("", q)).strip()).strip()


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
    (re.compile(r"^(?:quando|em que (?:dia|data|século)) (?:foi|foram|aconteceu|ocorreu|começou|terminou|acabou) "
                r"((?:o|a|os|as) (?!últim|primeir|chover)(?!.*\b(?:que|quando)\b).+)$"), "event"),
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
        elif kind == "event":
            if _NOT_GENERAL_PT.search(q):
                return None
            topic, focus = m.group(1), "quando"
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


# Knowledge questions of any other shape ("Quando caiu o Muro de Berlim?", "Qual rio passa por Colônia?"): the
# Portuguese is_general_question (2026-12-25). Never about the user, the home, the robot, yesterday/today or the future:
# those keep the sensor prompt, which refuses.
_WH_PT = re.compile(r"^(?:(?:de|em|com|por|para|a|desde|até) )?(?:quem|qual|quais|quando|onde|como|que|o que|"
                    r"quant[oa]s?)\b")
_NOT_GENERAL_PT = re.compile(r"\b(?:eu|mim|me|comigo|gente|nós|te|ti|contigo|seus?|suas?|tenho|tem que|estou|estamos|"
                             r"vou|vai|vão|vamos|será|serão|que vem|"
                             r"daqui|perto|vizinh[oa]s?|senhas?|wi-?fi|chefe|piada|história pra|música|rádio|notícias?|agenda|"
                             r"compromissos?|reuni(?:ão|ões)|tempo (?:lá )?fora|previsão|volume)\b")


def is_general(question):
    """A who/what/which/when/where/how question about the world that no other Portuguese rule knows."""
    q = norm(question)
    return bool(_WH_PT.match(q)) and len(q.split()) >= 3 and not _DEICTIC_PT.search(q) \
        and not _NOT_GENERAL_PT.search(q) and not is_sensor(question) and not task_route(question) \
        and not office_question(question) and not population_question(question)


_SENSOR_RX = re.compile(r"\b(temperatura|graus|quente|frio|calor|umidade|úmido|co2|carbono|o ar|ventila\w*|janelas?|"
                        r"onde (?:é que )?(?:nós )?estamos|onde (?:é que )?a gente (?:está|esta|tá|ta)|onde (?:eu )?estou|em que lugar|que lugar|localização|localizacao|(?:em )?que cidade(?! (?:fica (?:o|a|os|as) |nasceu |morreu ))|altitude|nível do mar|coordenadas|latitude|longitude|"
                        r"horas são)\b")
PT_TOPIC_PATTERNS = {
    "coordinates": r"\b(coordenadas?|latitude|longitude|gps)\b",
    "town": r"\b(onde (?:é que )?(?:nós )?estamos|onde (?:é que )?a gente (?:está|esta|tá|ta)|onde (?:eu )?estou|em que lugar|que lugar|localização|localizacao|que cidade|em que cidade|cidade|lugar|perto)\b",
    "temperature": r"\b(temperatura|graus?|quente|frio|calor|fresco|casaco|confortável)\b",
    "humidity": r"\b(umidade|úmido|seco|abafado)\b",
    "co2": r"\b(co2|carbono|o ar|ar|abafado|ventila\w*|janelas?|respir\w*)\b",
    "altitude": r"\b(altitude|nível do mar)\b",
    "time": r"\b(horas?|relógio|tarde|cedo|minutos?)\b",
}
_FACT_ORDER = ["town", "coordinates", "temperature", "humidity", "co2", "altitude", "time"]


def is_sensor(question):
    return bool(_SENSOR_RX.search(norm(question))) or is_clock(question)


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


# ----------------------------------------------------------------------------
# Phase 1 step 2: time, date, calendar, news, status and radio in Portuguese (code, no model except the news
# translation, which becky_server does). The routing mirrors becky_tasks.Tasks.try_answer; the sentences are built here.
# ----------------------------------------------------------------------------
DAYS_PT = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo")
ORDINALS_PT = ("Primeira", "Segunda", "Terceira", "Quarta", "Quinta", "Sexta", "Sétima", "Oitava")

_TOMORROW_PT = re.compile(r"\bamanh[ãa]\b")
_NEXT_PT = re.compile(r"\b(?:pr[óo]xim[oa]s? (?:compromissos?|reuni[ãa]o|reuni[õo]es|eventos?|encontros?)|"
                      r"qual (?:é |e )?(?:o|a) pr[óo]xim[oa]|o que vem (?:agora|depois|a seguir))\b")
_CAL_PT = re.compile(r"\b(?:agenda|compromissos?|reuni[ãa]o|reuni[õo]es|calend[áa]rio|meu dia|"
                     r"o que (?:eu )?tenho (?:hoje|amanh[ãa]|pra|para|marcado))\b")
_NEWS_PT = re.compile(r"\b(?:not[íi]cias?|manchetes?)\b")
_NEWS_CUE_PT = re.compile(r"\b(?:quais|qual|me (?:conta|conte|diz|diga|d[áa]|fala|fale|l[êe])|[úu]ltimas|principais|"
                          r"hoje|de hoje|tem|h[áa]|alguma|algumas|l[êe]|leia|ler|ouvir|novas|resumo|toca|toque)\b")
_NEWS_META_PT = re.compile(r"\b(?:falsas?|fake|o que (?:é|são|e|sao) (?:uma )?not[íi]cias?)\b")
_TIME_PT = re.compile(r"\b(?:que horas?|horas s[ãa]o|qual (?:é |e )?a hora|me (?:diz|diga|fala) as horas|^(?:(?:pode |poderia )?(?:me )?(?:falar|dizer) )?as horas$|hora certa|"
                      r"horas agora|hora agora)\b")
# "A que horas abre o museu?", "Que horas são em Tóquio?" are not for the clock (2026-12-29)
_CLOCK_SURE_PT = re.compile(r"\b(?:horas? s[ãa]o|hora (?:é|e|eh) (?:essa|agora|esta)|horas? (?:é|e|eh)(?: agora)?$|as horas|hora certa)\b")
_CLOCK_ELSE_PT = re.compile(r"\bhoras?(?: s[ãa]o| é| certa)?(?: agora| neste momento)? (?:em|no|na|nos|nas|quando|de|do|da|para|pra) (?!casa\b|aqui\b|alemanha\b|momento\b|mim\b)|\bhoras?(?: s[ãa]o| é)?(?: agora)? (?:l[áa]|a[íi])$")
_CLOCK_FILL_PT = re.compile(r"\b(?:oi|ol[áa]|ei|ok|okay|e|é|eh|mas|ent[ãa]o|bom|bem|por favor|becky|stackchan|obrigad[oa]|agora|mesmo|certinho|exatamente|exata|certa|"
                            r"atual|hoje|aqui|neste momento|no momento|de novo|voc[êe]|sabe|pode|me|diz|diga|dizer|fala|fale|falar|quero|queria|saber|"
                            r"que|qual|a|as|o|horas?|s[ãa]o|tem|temos|ser[áa]|em casa|na alemanha|se)\b")


def is_clock(question):
    """Is it the time of day that is asked for? Not the time at which something happens, nor the time elsewhere."""
    q = norm(question)
    if not _TIME_PT.search(q) or _CLOCK_ELSE_PT.search(q) or re.match(r"(?:e )?(?:a|at[ée]|desde|para|por volta de|l[áa] pelas) que horas?\b", q):
        return False
    return bool(_CLOCK_SURE_PT.search(q)) or not re.search(r"\w", _CLOCK_FILL_PT.sub(" ", q))


_DATE_PT = re.compile(r"\b(?:que dia (?:é|e|eh|cai|ser[áa])|qual (?:é |e )?a data|data de hoje|dia de hoje|"
                      r"em que dia (?:estamos|n[óo]s estamos)|que dia da semana|dia do m[êe]s)\b")
_STATUS_PT = re.compile(r"\b(?:como (?:est[áa]|est[ãa]o|anda) (?:tudo|as coisas)|situa[çc][ãa]o|vis[ãa]o geral|"
                        r"resumo geral|status|me (?:conta|conte|fala|fale|diz|diga) tudo)\b")


def task_route(question):
    """(skill, offset) for a Portuguese task question, or None. Skills: next, calendar, news, time, date, status."""
    q = norm(question)
    tomorrow = 1 if _TOMORROW_PT.search(q) else 0
    if _NEXT_PT.search(q):
        return "next", 0
    if _CAL_PT.search(q):
        return "calendar", tomorrow
    if _NEWS_PT.search(q) and not _NEWS_META_PT.search(q) and not re.search(r"\br[áa]dio\b", q) and \
            (_NEWS_CUE_PT.search(q) or len(q.split()) <= 3):
        return "news", 0
    if is_clock(question):
        return "time", 0
    if _DATE_PT.search(q):
        return "date", tomorrow
    if _STATUS_PT.search(q):
        return "status", 0
    return None


def _num_pt(x):
    """21.5 -> '21,5'; 21.0 -> '21'."""
    f = float(x)
    if f == int(f):
        return str(int(f))
    return ("%.1f" % f).rstrip("0").rstrip(".").replace(".", ",")


def clock_pt(hh, mm):
    """Spoken 24-hour time without the verb: '14 horas e 30 minutos', '1 hora', 'meio-dia e 15 minutos'."""
    if hh == 0:
        head = "meia-noite"
    elif hh == 12:
        head = "meio-dia"
    else:
        head = "%d hora%s" % (hh, "" if hh == 1 else "s")
    if mm:
        head += " e %d minuto%s" % (mm, "" if mm == 1 else "s")
    return head


def time_sentence(dt):
    """'São 14 horas e 30 minutos.' / 'É 1 hora e 5 minutos.' / 'É meio-dia.'"""
    verb = "São" if dt.hour not in (0, 1, 12) else "É"
    return "%s %s." % (verb, clock_pt(dt.hour, dt.minute))


def date_sentence(day, offset=0):
    """'Hoje é quarta-feira, 16 de dezembro.' / 'Amanhã é quinta-feira, 17 de dezembro.'"""
    d = "1º" if day.day == 1 else str(day.day)
    return "%s é %s, %s de %s." % ("Amanhã" if offset else "Hoje", DAYS_PT[day.weekday()], d, MONTHS_PT[day.month - 1])


def _at_pt(hh, mm):
    """'Às 9 horas e 30 minutos' / 'À 1 hora' / 'Ao meio-dia' / 'À meia-noite'."""
    c = clock_pt(hh, mm)
    if hh == 12:
        return "Ao " + c
    if hh in (0, 1):
        return "À " + c
    return "Às " + c


def _event_pt(hh, mm, title):
    return "%s, %s." % (_at_pt(hh, mm), title.rstrip(". "))


def agenda_pt(tasks, offset=0):
    """The day's calendar in Portuguese. The event titles are read as written in the calendar file."""
    from datetime import timedelta
    day = tasks.now().date() + timedelta(days=offset)
    word = "hoje" if offset == 0 else "amanhã"
    events, status = tasks._read_calendar(day)
    if status == "missing":
        return "Ainda não tenho um arquivo de agenda."
    if status == "stale":
        return "Minha agenda está desatualizada, então não sei o que você tem %s." % word
    if not events:
        return "Você não tem compromissos %s." % word
    n = len(events)
    parts = ["Você tem %s %s." % ("um compromisso" if n == 1 else "%d compromissos" % n, word)]
    for hh, mm, title in events[:tasks.max_events]:
        parts.append(_event_pt(hh, mm, title))
    if n > tasks.max_events:
        parts.append("E mais %d." % (n - tasks.max_events))
    return " ".join(parts)


def next_pt(tasks):
    now = tasks.now()
    events, status = tasks._read_calendar(now.date())
    if status == "missing":
        return "Ainda não tenho um arquivo de agenda."
    if status == "stale":
        return "Minha agenda está desatualizada, então não sei."
    upcoming = [e for e in events if (e[0], e[1]) > (now.hour, now.minute)]
    if not upcoming:
        return "Você não tem mais nada hoje."
    hh, mm, title = upcoming[0]
    return "Seu próximo compromisso é %s, %s." % (_at_pt(hh, mm).lower(), title.rstrip(". "))


def status_pt(tasks, facts):
    """'Tell me everything' in Portuguese, from the device facts and the SERVER clock (labels are not translated,
    so they are left out)."""
    facts = facts or {}
    parts = [time_sentence(tasks.now())]
    if facts.get("town"):
        where = facts["town"] + (", " + facts["country"] if facts.get("country") else "")
        parts.append(("Estamos em casa, em %s." if facts.get("at_home") else "Estamos perto de %s.")
                     % localize_facts(where))
    if facts.get("temperature_c") is not None:
        parts.append("A temperatura é de %s graus." % _num_pt(facts["temperature_c"]))
    if facts.get("humidity_pct") is not None:
        parts.append("A umidade é de %s por cento." % _num_pt(facts["humidity_pct"]))
    if facts.get("co2_ppm") is not None:
        parts.append("O nível de CO2 é de %d ppm." % int(float(facts["co2_ppm"])))
    if facts.get("altitude_m") is not None:
        parts.append("A altitude é de %s metros." % _num_pt(facts["altitude_m"]))
    return " ".join(parts)


# ---- Language switch (Phase 2, 2026-12-17) ----------------------------------------------------------------------
# "Let's speak Portuguese" / "Vamos falar português" puts Becky in Portuguese mode, "Let's speak English" / "Vamos
# falar inglês" back. The module's Whisper is forced to English, so for now the spoken switch arrives in English (it
# may also turn "Vamos falar inglês" into "Let's speak English"); the Portuguese forms are for typed questions and the
# Portuguese ASR later. Only a whole request switches: "How do you say cat in Portuguese?" does not.
SWITCHED_PT = "Tudo bem! Agora eu falo português."
SWITCHED_EN = "Okay! I'll speak English now."
_LANG_WORDS = {"pt": r"(?:portuguese|portugues|português|brazilian portuguese|brazilian|portugu[eê]s do brasil)",
               "en": r"(?:english|ingl[eê]s)"}
_SWITCH_LEAD = (r"(?:(?:hey |hi |ok |okay |becky |please |so |now |and )*)"
                r"(?:(?:can|could|shall|will) (?:we|you) (?:please )?|let'?s |let us |i want to |i'd like to |"
                r"vamos |vamos l[aá] |pode |podemos |quero |você pode |voce pode )?")
_SWITCH_VERB = (r"(?:speak|talk|switch|change|go|use|answer|reply|falar|fala|fale|conversar|mudar|muda|trocar|troca|"
                r"responder|responde)")


def _switch_rx(lang):
    w = _LANG_WORDS[lang]
    return re.compile(r"^" + _SWITCH_LEAD + _SWITCH_VERB + r"(?: back)?(?: (?:to|in|into|para|pro|em))?(?: (?:o|me|with me|comigo))?"
                      r" " + w + r"(?: (?:now|please|again|agora|por favor|de novo|comigo|with me))*$"
                      r"|^(?:(?:in|em) )?" + w + r"(?: (?:mode|please|now|agora|por favor))+$"
                      r"|^(?:modo) " + w + r"$")


_SWITCH = {"pt": _switch_rx("pt"), "en": _switch_rx("en")}


def language_switch(question):
    """'pt' or 'en' if the whole question asks Becky to change her language, else None."""
    q = (question or "").lower().replace("’", "'")
    q = re.sub(r"[.!?,;:¿¡]+", " ", q)
    q = " ".join(q.split())
    for lang in ("pt", "en"):
        if _SWITCH[lang].match(q):
            return lang
    return None


# In Portuguese mode an English question (all the module's Whisper can give today) is first translated, then answered
# on the Portuguese path (ask_pt), so time, calendar, offices, news and radio keep their Portuguese sentences.
QUESTION_TRANSLATE_SYSTEM = ("You translate one spoken question or request from English into Brazilian Portuguese, "
                             "as a Brazilian would say it to a voice assistant. Keep the names of people, places, "
                             "radio stations, songs and bands exactly as they are, and keep every number. Reply with "
                             "the translation only: one line, no quotes, nothing else.")


def parse_question_translation(content, english, why=None, common=None):
    """The model's Portuguese question, or None: empty, more than one line, a number changed, a name lost, or still
    English (detect_lang). why: an optional list that gets the reason."""
    lines = [l.strip().strip('"“”').strip() for l in (content or "").splitlines() if l.strip()]
    if len(lines) != 1:
        if why is not None:
            why.append("lines(%d)" % len(lines))
        return None
    pt = lines[0]
    digits = lambda t: sorted(re.findall(r"\d+", t.replace(".", "").replace(",", "")))
    if digits(english) != digits(pt):
        if why is not None:
            why.append("numbers_differ")
        return None
    lost = missing_names(english, pt, common)
    if lost:
        if why is not None:
            why.append("name_missing(%s)" % ",".join(lost))
        return None
    # short commands have few known words ("Coloca bossa nova." looks English to detect_lang): a translation the
    # Portuguese radio or task rules recognise counts as Portuguese too (unless it is the English text unchanged)
    recognised = fold(pt) != fold(english) and (is_radio(pt) or task_route(pt) is not None)
    if detect_lang(pt) != "pt" and not recognised:
        if why is not None:
            why.append("not_portuguese(%s)" % pt)
        return None
    return pt


NO_NEWS_PT = "Ainda não tenho notícias."
NEWS_TRANSLATE_SYSTEM = ("You translate English news headlines into Brazilian Portuguese. Keep names as they are. "
                         "Reply with exactly one translated headline per line, in the same order, with no numbers, "
                         "no quotes and nothing else.")


def news_prompt(lines):
    return "\n".join(lines)


# Capitalized English words that a correct translation changes (countries, nationalities, months, titles, parties,
# institutions): not checked as names. Lower case, no accents.
_TRANSLATED_EN = set("""
january february march april may june july august september october november december
monday tuesday wednesday thursday friday saturday sunday
england english scotland scottish wales welsh ireland irish northern britain british briton britons uk europe european
europeans germany german germans spain spanish ukraine ukrainian ukrainians brazil brazilian brazilians japan japanese
iran iranian syria syrian egypt egyptian lebanon lebanese turkey turkish greece greek poland polish sweden swedish
norway norwegian denmark danish finland finnish netherlands dutch belgium belgian switzerland swiss austria austrian
mexico mexican canada canadian australia australian india indian pakistan pakistani africa african south north east
west america american americans united states kingdom korea korean saudi arabia palestinian palestinians israeli
israelis russian russians chinese french italian afghan afghanistan london moscow beijing brussels geneva hungary
hungarian romania romanian czech slovakia croatia serbia serbian sudan ethiopia nigeria nigerian kenya kenyan
algeria morocco libya yemen iraq iraqi jordan qatar emirates arab arabs gulf middle western eastern southern
king queen prince princess royal royals pope president presidential prime minister ministers chancellor secretary
parliament parliamentary congress senate senator supreme court government labour tory tories conservative
conservatives democrat democrats democratic republican republicans liberal liberals green greens party christmas
easter new year day world cup olympics olympic premier league champions church catholic christian muslim muslims
jewish god army navy police home office foreign treasury budget bank royal mail commons lords house white
""".split())
_CAP_WORD = re.compile(r"[^\W\d_][^\W_]*(?:-[^\W\d_][^\W_]*)*")
COMMON_WORDS_PATH = "/usr/share/dict/words"
_common_words = None


def common_words(path=None):
    """Lower-case English words from the system word list (Ubuntu package wamerican), used to tell a headline's first
    word ('Rain', 'Police') from a name ('Nandy'). Empty set when the file is missing: first words are then not
    checked."""
    global _common_words
    if path is not None:
        return _load_words(path)
    if _common_words is None:
        _common_words = _load_words(COMMON_WORDS_PATH)
    return _common_words


def _load_words(path):
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            return {w.strip() for w in f if w.strip() and w.strip().islower()}
    except OSError:
        return set()


def headline_names(line, common=None):
    """Capitalized words of an English headline that look like names: not acronyms (UK, NHS), not words a translation
    changes (_TRANSLATED_EN), and, at the start of the line or of a part after ':', ' - ' or a quote, only words
    that are not in the common English word list."""
    common = common_words() if common is None else common
    names = []
    for m in _CAP_WORD.finditer(line or ""):
        w = m.group(0)
        if not w[0].isupper() or len(w) < 3 or w.isupper():
            continue
        if fold(w) in _TRANSLATED_EN:
            continue
        before = line[:m.start()].rstrip()
        initial = before == "" or before.endswith((":", " -", "\u2013", "\u2014", "'", '"', "\u2018", "\u201c", "?", "!", "."))
        if initial and (not common or w.lower() in common):
            continue
        names.append(w)
    return names


def missing_names(english, portuguese, common=None):
    """Names of the English headline that the translation lost (the model once turned 'Nandy' into 'secretário de
    cultura'). A name counts as kept when its accent-free form, or its first 4 letters, start a word of the
    translation (Zelensky / Zelenski)."""
    words = re.findall(r"[a-z0-9]+", fold(portuguese))
    text = " ".join(words)
    lost = []
    for name in headline_names(english, common):
        f = fold(name)
        parts = re.findall(r"[a-z0-9]+", f)
        if parts and " ".join(parts) in text:
            continue
        if len(f) >= 4 and any(w.startswith(f[:4]) for w in words):
            continue
        lost.append(name)
    return lost


def parse_translation(content, n, source=None, why=None, common=None):
    """The model's translated lines, or None when the count does not match, a line's numbers differ from its
    English line, or a name of the English line is missing from its translation (then the English lines are read;
    the numbers check is the same guard as fetch_news.py). why: an optional list that gets the reason."""
    out = []
    for raw in (content or "").splitlines():
        line = re.sub(r"^\s*(?:\d+[.)]|[-*•])\s*", "", raw).strip().strip('"“”')
        if line:
            out.append(line)
    if len(out) != n:
        if why is not None:
            why.append("line_count(%d/%d)" % (len(out), n))
        return None
    if source:
        digits = lambda t: sorted(re.findall(r"\d+", t.replace(".", "").replace(",", "")))
        for a, b in zip(source, out):
            if digits(a) != digits(b):
                if why is not None:
                    why.append("numbers_differ")
                return None
        for a, b in zip(source, out):
            lost = missing_names(a, b, common)
            if lost:
                if why is not None:
                    why.append("name_missing(%s)" % ",".join(lost))
                return None
    return out


def news_pt(lines, credit, age_h, max_age_h, translated=None):
    """The headlines answer in Portuguese. translated = the Portuguese lines (None: the English lines are read, with
    a note)."""
    parts = []
    if age_h > max_age_h:
        parts.append("Minhas notícias têm cerca de %d horas." % int(age_h))
    src = " da BBC News" if credit else ""
    if translated:
        parts.append("Estas são as principais manchetes%s, traduzidas do inglês." % src)
        heads = translated
    else:
        parts.append("Estas são as principais manchetes%s, em inglês." % src)
        heads = lines
    for i, title in enumerate(heads):
        title = " ".join(title.rstrip(". ").split()[:25])
        end = "" if title.endswith(("?", "!")) else "."
        parts.append("%s: %s%s" % (ORDINALS_PT[i] if i < len(ORDINALS_PT) else "Próxima", title, end))
    return " ".join(parts)


def _speech_title(title):
    """A BBC Brasil title for the voice: quotation marks removed (not apostrophes inside words), at most 25 words."""
    t = re.sub(r"(?<![^\W\d_])['\u2018\u2019\u201c\u201d\"]|['\u2018\u2019\u201c\u201d\"](?![^\W\d_])", "", title)
    t = re.sub(r"\s+", " ", t).strip()
    return " ".join(t.rstrip(". ").split()[:25])


def news_native_pt(lines, credit, age_h, max_age_h):
    """The headlines answer from the Portuguese news file (BBC News Brasil, read as written)."""
    parts = []
    if age_h > max_age_h:
        parts.append("Minhas notícias têm cerca de %d horas." % int(age_h))
    src = " da DW Brasil" if "DW" in (credit or "") else (" da BBC News Brasil" if credit else "")
    parts.append("Estas são as principais manchetes%s." % src)
    for i, title in enumerate(lines):
        title = _speech_title(title)
        end = "" if title.endswith(("?", "!")) else "."
        parts.append("%s: %s%s" % (ORDINALS_PT[i] if i < len(ORDINALS_PT) else "Próxima", title, end))
    return " ".join(parts)


# -- radio ------------------------------------------------------------------------
_PLAY_PT = re.compile(r"\b(?:toca|toque|tocar|tocando|coloca|coloque|colocar|p[õo]e|ponha|bota|bote|botar|"
                      r"quero ouvir|queria ouvir|gostaria de ouvir|vamos ouvir|liga|ligue|ligar)\b")
_MUSIC_PT = re.compile(r"\b(?:m[úu]sicas?|r[áa]dio|r[áa]dios|esta[çc][ãa]o|can[çc][õo]es|can[çc][ãa]o|samba|bossa nova|mpb|"
                       r"sertanejo|forr[óo]|pagode|ax[ée]|choro|funk|jazz|rock|pop|cl[áa]ssica|blues|reggae|country|"
                       r"metal|eletr[ôo]nica|techno|house|hip hop|rap|folk|soul|lounge|[óo]pera|schlager|ambiente|"
                       r"relaxante|calma|antigas|anos (?:60|70|80|90))\b")
# Portuguese words -> the English terms becky_radio searches with (genres and countries of becky_radio)
_RADIO_MAP = (
    (r"m[úu]sica cl[áa]ssica|cl[áa]ssica", "classical"), (r"m[úu]sica eletr[ôo]nica|eletr[ôo]nica", "electronic"),
    (r"m[úu]sicas? antigas|antigas|anos (?:60|70|80|90)", "oldies"), (r"relaxante|calma|ambiente", "chill"),
    (r"[óo]pera", "opera"), (r"forr[óo]", "forro"), (r"ax[ée]", "axe"),
    (r"brasileir[ao]s?|do brasil", "brazilian"), (r"alem[ãa]s?|da alemanha", "german"),
    (r"portugues[ae]s?|de portugal", "portuguese"), (r"francesas?|franceses|da fran[çc]a", "french"),
    (r"italian[ao]s?|da it[áa]lia", "italian"), (r"espanhol[ae]?s?|da espanha", "spanish"),
    (r"americanas?|americanos|dos estados unidos", "american"), (r"brit[âa]nic[ao]s?|ingles[ae]s?", "british"),
    (r"japones[ae]s?|do jap[ãa]o", "japanese"), (r"argentin[ao]s?", "argentinian"), (r"mexican[ao]s?", "mexican"),
    (r"not[íi]cias", "news"),
)
_RADIO_FILLER = re.compile(r"\b(?:por favor|pra mim|para mim|voc[êe]|pode|poderia|consegue|quero|queria|gostaria|vamos|"
                           r"de ouvir|ouvir|toca|toque|tocar|coloca|coloque|colocar|p[õo]e|ponha|bota|bote|botar|liga|"
                           r"ligue|ligar|um pouco|uma|um|uns|umas|algumas?|alguns?|o|a|os|as|de|da|do|das|dos|me|"
                           r"m[úu]sicas?|r[áa]dios?|esta[çc][ãa]o|can[çc][õo]es|can[çc][ãa]o|tipo)\b")


# misheard "toque" at the start (the ears write "talky", "talkie", "tock", "dock and" ...), 2026-12-20
_MISHEARD_PT = re.compile(r"^(?:talky|talkie|talki|toki|toqui|toky|toke|tock|tok|toc|talk|dock|doc)\s+(?:(?:and|e)\s+)?")


def _fix_play(q):
    # fold: Parakeet also writes "Tóqui, jazz." (accents); the misheard verb is one word, cut it from q itself
    m = _MISHEARD_PT.match(fold(q)) and re.match(r"^\S+\s+(?:(?:and|e)\s+)?", q)
    if not m:
        return q
    rest = re.sub(r"^(?:jess|jes|jas|jaz)\b", "jazz", q[m.end():])
    return "toque " + rest if _MUSIC_PT.search(rest) else q


def is_radio(question):
    q = _fix_play(norm(question))
    return bool(_PLAY_PT.search(q) and _MUSIC_PT.search(q))


def radio_query(question):
    """(english_command, said_text): 'Toca uma bossa nova' -> ('play some bossa nova', 'bossa nova');
    'Toca música brasileira' -> ('play some brazilian music', 'música brasileira'); 'Liga o rádio' -> ('play some
    music', '')."""
    q = _fix_play(norm(question))
    said = re.sub(r"\s+", " ", _RADIO_FILLER.sub(" ", q)).strip()
    said_full = re.sub(r"\s+", " ", re.sub(r"\b(?:por favor|pra mim|para mim|voc[êe]|pode|poderia|consegue|quero|"
                                           r"queria|gostaria|vamos|de ouvir|ouvir|toca|toque|tocar|coloca|coloque|"
                                           r"colocar|p[õo]e|ponha|bota|bote|botar|liga|ligue|ligar|um pouco|uma|um|"
                                           r"uns|umas|algumas?|alguns?)\b", " ", q)).strip()
    said_full = re.sub(r"^(?:(?:o|a|os|as|na|no)\s+)+", "", said_full)
    named = re.search(r"\b(?:r[áa]dio|esta[çc][ãa]o)\s+(?!de\b|do\b|da\b|dos\b|das\b|com\b)(.+)$", q)
    if named and not any(re.search(r"\b(?:%s)\b" % rx, named.group(1)) for rx, _ in _RADIO_MAP) \
            and not _MUSIC_PT.search(named.group(1)):
        name = re.sub(r"\s+por favor$", "", named.group(1)).strip()
        return "play the radio station %s" % name, name
    en = said
    for rx, term in _RADIO_MAP:
        en = re.sub(r"\b(?:%s)\b" % rx, term, en)
    en = re.sub(r"\s+", " ", en).strip()
    country = en.split() and any(w in ("brazilian", "german", "portuguese", "french", "italian", "spanish", "american",
                                       "british", "japanese", "argentinian", "mexican") for w in en.split())
    if not en:
        cmd = "play some music"
    elif country and len(en.split()) == 1:
        cmd = "play some %s music" % en
    else:
        cmd = "play some %s" % en
    return cmd, said_full or said


def station_name_pt(raw, limit=40):
    """A station name for the Portuguese voice: accents kept, call signs and frequencies dropped, the part after
    ' - ' or ' | ' dropped. 'Antena 1 São Paulo SP ZYD823 94,7 MHz FM' -> 'Antena 1 São Paulo SP'. None = unusable."""
    parts = [p for p in re.split(r"\s+(?:[-–—]|\|+)\s+|\s*\|\|\s*", raw or "") if p.strip()]
    parts = [p for p in parts if p.count(",") < 2] or parts       # a tag list at the end ('Jazz, Piano, Lounge, ...')
    first = parts[0] if parts else ""
    if len(re.findall(r"[A-Za-zÀ-ÿ]", first)) < 3 and len(parts) > 1:
        first = parts[1]                                                   # '0R - MUSIC FOR SLEEP' -> the second part
    n = re.sub(r"\b(?:aac\+?|mp3|ogg|opus|flac|hls|hd|hq|\d+\s*k(?:bps)?|kbps|stream|webradio)\b", " ", first, flags=re.I)
    n = re.sub(r"\b[A-Z]{2,4}\d{3}\b", " ", n)
    if sum(1 for w in n.split() if len(w) >= 3 and w.isupper()) >= 2:   # shouted words: 'MUSIC FOR SLEEP' -> 'Music For Sleep'
        n = " ".join(w.capitalize() if len(w) >= 3 and w.isupper() else w for w in n.split())                          # call signs (ZYD823)
    n = re.sub(r"\b\d+(?:[.,]\d+)?\s*(?:MHz|mhz|kHz|AM|FM)\b", " ", n)   # 94,7 MHz / 98.1 FM
    n = re.sub(r"\b(?:MHz|kHz|FM)\b", " ", n)
    n = re.sub(r"[^A-Za-zÀ-ÿ0-9 .&'+]", " ", n)
    n = re.sub(r"\s+", " ", n).strip(" -.")
    if len(n) > limit:
        n = n[:limit].rsplit(" ", 1)[0]
    n = drop_repeats(n)
    return n if len(re.findall(r"[A-Za-zÀ-ÿ]", n)) >= 3 else None


def radio_reply(english, said, raw_name=None):
    """becky_radio's English reply -> Portuguese. Becky says what was asked for ("Tocando bossa nova."); raw_name
    (the directory's name) is passed only when a station was asked for by name."""
    m = re.match(r"Playing (.+)\.$", english or "")
    if m:
        if raw_name:
            return "Tocando %s." % (station_name_pt(raw_name) or said or m.group(1))
        what = re.sub(r"^(?:r[áa]dios?|esta[çc][ãa]o|esta[çc][õo]es)(?:\s+(?:de|do|da|com))?\s*", "", said or "")
        return "Tocando %s." % (what or "música")          # 'rádio de jazz' -> 'jazz', 'rádio' -> 'música'
    if (english or "").startswith("I could not find a station"):
        return "Não encontrei uma estação para %s." % (said or "isso")
    if (english or "").startswith("I cannot reach the radio directory"):
        return "Não consigo acessar o diretório de rádios agora."
    return "Desculpe, não consegui fazer isso."
