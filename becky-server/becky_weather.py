#!/usr/bin/env python3
"""
becky_weather.py - the weather forecast (2026-12-29). Standard library only.

"Vai chover amanhã?", "What's the weather like on Friday?", "How cold is it outside?", "E em Lisboa?"

Everything is done by CODE: parse() decides whether a question is about the forecast, Weather.answer() builds the sentence
from the numbers of the forecast service. The language model is never asked, so it cannot invent a number. Questions about
the room ("What is the temperature?") stay with the robot's own sensor, and general knowledge ("Why does it rain?", "What is
the climate of Brazil?") with Wikipedia: parse() returns None for both.

Source: Open-Meteo.com (free for private use, no key; data CC BY 4.0, place names from GeoNames). It receives:
  - a position rounded to 0.1 degree (several kilometres), never the exact one
  - the name of a place, only when a question names one
and, as every website does, the public IP address of this machine. It is contacted only when someone asks about the weather.

The home position is in a small file on this machine (--weather FILE), rounded already when it is written:
  python3 becky_weather.py --file weather.json --set 38.7 -9.1
  python3 becky_weather.py --file weather.json --from-location Lisbon    from the position the radio found earlier, if it is there
"""
import json
import math
import os
import re
import sys
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
PLACES_URL = "https://geocoding-api.open-meteo.com/v1/search"
USER_AGENT = "weather-client/1.0"
FIELDS = "temperature_2m,precipitation,weather_code,wind_speed_10m,wind_gusts_10m,relative_humidity_2m"
DAYS_AHEAD = 7              # today and seven more days
FRESH_SECONDS = 15 * 60     # an answer is used again for this long without asking the service
OLD_SECONDS = 6 * 3600      # when the service is down: a forecast up to this old is still told, with its time
DEADLINE = 5.0              # seconds for everything that needs the internet (the robot waits 8)
FOLLOW_SECONDS = 600        # "And tomorrow?" can mean the weather for this long
MAX_WORDS = 18


def fold(text):
    return "".join(c for c in unicodedata.normalize("NFKD", (text or "").lower()) if not unicodedata.combining(c))


def _norm(question):
    """Lower case, no accents, no punctuation."""
    q = fold((question or "").replace("\u2019", "'"))
    return re.sub(r"\s+", " ", re.sub(r"[?!.,;:\"]+", " ", q)).strip()


# ----------------------------------------------------------------------------
# 1. The question
# ----------------------------------------------------------------------------
_START = {
    "en": re.compile(r"^(?:(?:hey|hi|ok|okay|please|becky|well|so|and|but|um|uh|what about|how about|about|regarding) )*"
                     r"(?:(?:can|could|would) you (?:please )?(?:tell me|say|check) (?:if |whether )?|(?:do|would) you (?:happen to )?know (?:if |whether )?|"
                     r"tell me (?:if |whether )?|give me |check (?:if |whether )?|i (?:want|would like|'d like) to know (?:if |whether )?|i wonder (?:if |whether )?)?"),
    "pt": re.compile(r"^(?:(?:oi|ola|ei|ok|okay|becky|por favor|bom|bem|entao|e|mas|agora|sobre|quanto a|em relacao a) )*"
                     r"(?:(?:voce )?(?:sabe|pode|poderia|consegue) (?:(?:me )?(?:dizer|falar|informar|ver) )?(?:se )?|"
                     r"me (?:diga|diz|fala|fale|conta|conte|de|da) (?:se )?|(?:voce )?acha que |(?:eu )?(?:quero|queria|gostaria de) saber (?:se )?|sera que )?"),
}
# what is always true, what was, what is somewhere else than on Earth: not a forecast
_NOT = {
    "en": re.compile(r"^(?:what is|what's) weather\b|^(?:who|whom|whose|why|which (?!day)|where|when do(?:es)?|how (?:do|does|did|is \w+ (?:made|formed)|are|many)|what (?:causes?|does|do|did|was|were|makes?))\b|"
                     r"^(?:what is|what's|what are|define|explain) (?:an? |the )?(?:weather|rain|snow|wind|storm|umbrella|forecast|rainbow|weather forecast|humidity|temperature)$|"
                     r"\b(?:usual(?:ly)?|normal(?:ly)?|average|typical(?:ly)?|always|often|generally|in general|climate|record|ever|"
                     r"highest|lowest|history|was|were|did|yesterday|last (?:night|week|month|year|winter|summer)|ago|"
                     r"in (?:the )?(?:winter|summer|spring|autumn|fall)|"
                     r"(?:in|during) (?:january|february|march|april|may|june|july|august|september|october|november|december)|"
                     r"(?:on|of|in) (?:the )?(?:mars|venus|mercury|jupiter|saturn|uranus|neptune|pluto|titan|moon|sun|space|bible)|"
                     r"song|movie|film|book|mean|word|spell|translate|station|channel|joke|story|poem|company|god)\b"),
    "pt": re.compile(r"^(?:quem|por ?que|onde|quando (?:chove|neva|faz)|quant[oa]s (?!graus)|como (?:se|surge|funciona|nasce)|o que (?:e|sao|causa|faz|significa))\b|"
                     r"\b(?:normalmente|geralmente|em geral|media|costuma|sempre|tipic[oa]|recorde|historia|mais alta|mais baixa|"
                     r"ontem|anteontem|foi|foram|era|choveu|nevou|estava|esteve|fez|passad[oa]|"
                     r"(?:no|durante o) (?:inverno|verao|outono)|na primavera|"
                     r"em (?:janeiro|fevereiro|marco|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)|"
                     r"(?:em|de|do|da|na|no) (?:marte|venus|mercurio|jupiter|saturno|urano|netuno|plutao|tita|lua|sol|espaco|biblia)|"
                     r"musica|filme|livro|significa|palavra|traduz\w*|estacao|canal|piada|conto|poema|empresa|deus)\b"),
}
_INDOORS = re.compile(r"\b(?:in here|inside|indoors|(?:this|the|my|our|your) (?:\w+ )?(?:room|office|house|kitchen|bedroom|flat|apartment|fridge|oven|freezer|car)|"
                      r"at home|aqui dentro|la dentro|dentro de casa|(?:em|na minha|nessa|nesta|na) casa|"
                      r"(?:no|na|do|da|deste|desta|desse|dessa|neste|nesta|nesse|nessa|meu|minha) (?:quarto|sala|escritorio|cozinha|banheiro|comodo|ambiente|geladeira|forno|carro|apartamento))\b")
_OUT = re.compile(r"\b(?:outside|outdoors|out there|la fora|aqui fora|na rua|do lado de fora)\b")

_WET = {"en": r"rain(?:ing|y)?|drizzl\w+|shower(?:s|y)?|wet|thunderstorms?|storm(?:s|y)?|thunder",
        "pt": r"chover|chovendo|chove|chuva|chuvas|chuvisc\w+|garoa\w*|chuvos[oa]|tempestades?|trovoadas?|temporal|molhad[oa]"}
_SNOW = {"en": r"snow(?:ing|y|fall)?", "pt": r"nevar|nevando|neva|neve|nevasca"}
_KINDS = {
    "en": [("umbrella", r"\b(?:umbrella|raincoat|rain jacket)\b"),
           ("snow", r"\b(?:%s)\b" % _SNOW["en"]),
           ("rain", r"\b(?:%s)\b" % _WET["en"]),
           ("wind", r"\b(?:wind(?:y|s)?)\b"),
           ("sun", r"\b(?:sunny|sunshine|clear sky|cloudy|clouds|foggy|fog|the sun (?:shine|come out|out))\b"),
           ("humidity", r"\b(?:humid|humidity)\b"),
           ("temperature", r"\b(?:temperatures?|degrees|warm|cold|hot|cool|chilly|freez(?:e|ing)|mild|jacket|coat|sweater)\b")],
    "pt": [("umbrella", r"\b(?:guarda-? ?chuvas?|sombrinha|capa de chuva)\b"),
           ("snow", r"\b(?:%s)\b" % _SNOW["pt"]),
           ("rain", r"\b(?:%s)\b" % _WET["pt"]),
           ("wind", r"\b(?:vento|ventos|ventar|ventando|venta|ventania)\b"),
           ("sun", r"\b(?:fazer sol|faz sol|ter sol|tem sol|vai dar sol|o sol vai|de sol|ensolarad[oa]|nublad[oa]|nuvens|nevoeiro|neblina|ceu (?:limpo|aberto))\b"),
           ("humidity", r"\b(?:umidade|umid[oa])\b"),
           ("temperature", r"\b(?:temperaturas?|graus|maxima|minima|quente|frio|calor|fresco|esfriar|esquentar|congelando|casaco|agasalho|blusa)\b")],
}
_GENERAL = {
    "en": re.compile(r"\b(?:weather|forecast)\b"),
    "pt": re.compile(r"\b(?:previs(?:ao|oes) (?:do tempo|do clima|meteorologica|(?:para|pra|de|da|do) (?:hoje|amanha|depois|semana|fim|final|proxim\w+|segunda|terca|quarta|quinta|sexta|sabado|domingo))|"
                     r"como (?:e que )?(?:esta|ta|vai estar|vai ficar|vai ser|fica|ficara|estara|sera|anda) o (?:tempo|clima)|"
                     r"vai dar praia|o (?:tempo|clima) (?:vai|esta|ta|fica|estara|ajuda|colabora|la fora|(?:de |para |pra )?(?:hoje|amanha))|que tempo (?:faz|vai fazer|esta fazendo)|"
                     r"(?:tempo|clima) (?:la fora|(?:para |pra |de )?(?:hoje|amanha)))\b"),
}
_FORECAST_OF = re.compile(r"\b(?:economic|sales|budget|financial|market|stock|revenue)\b")
# how a question about rain and the like is put; "the rain in Spain stays mainly in the plain" is none
_ASKS = {
    "en": re.compile(r"^(?:will|is|are|does it look|do (?:i|we)|should|can|could|when|what|what's|how|any|which day|chances? of|"
                     r"weather|forecast|the (?:weather|forecast|chances?|temperature)|temperature|rain|snow|wind|umbrella|tomorrow|today|tonight|gonna|it)\b"),
    "pt": re.compile(r"^(?:vai|vao|va|esta|ta|tem|tera|ha|havera|tera|sera|e|faz|fara|chove|chovera|nevara|neva|preciso|precisa|precisamos|precisarei|devo|devemos|levo|e bom|"
                     r"quando|que|qual|quais|como|quanto|quantos|a (?:previsao|temperatura|chance)|o (?:tempo|clima|sol)|previsao|tempo|clima|temperatura|"
                     r"chance|chuva|neve|vento|guarda|hoje|amanha|depois|la fora|algum[a]?|pode|em|na|no|de|do|nest[ea]|ness[ea]|est[ea]|ess[ea]|daqui|segunda|terca|quarta|quinta|sexta|sabado|domingo)\b"),
}
_ASKS_LATE = {
    "en": re.compile(r"\b(?:will it|will there|is it (?:going to|gonna)|is there|should (?:i|we)|do (?:i|we) need)\b"),
    "pt": re.compile(r"\b(?:vai|vao|pode|deve|sera que|tem|preciso|precisamos|devo) (?:\w+ )?(?:chover|nevar|ventar|gear|garoar|esfriar|esquentar|"
                     r"fazer|ter|dar|estar|ficar|chance|previsao|levar|guarda-chuva|de guarda-chuva)\b"),
}
# These can only be meant as a question for the forecast, whatever else is said ("... no churrasco da Ana?"). Every other
# question must consist of weather, time, place and the small words below, or it is about something else: "Qual é a altura
# do pico da neblina?" got the forecast (heard without capitals, 2026-12-29).
_SURE = {
    "en": re.compile(r"\b(?:(?:will|would) it (?:\w+ )?(?:rain|snow|storm|drizzle|be (?:\w+ )?(?:rainy|snowy|windy|sunny|cloudy|foggy|stormy|cold|warm|hot|cool|chilly|freezing|mild))|"
                     r"is it (?:still |already |really )?(?:raining|snowing|drizzling)|(?:is it|it's|it is) (?:going to|gonna|supposed to) (?:rain|snow|storm|be (?:\w+ )?(?:rainy|snowy|windy|sunny|cloudy|foggy|stormy|cold|warm|hot|cool|chilly|freezing|mild))|"
                     r"(?:need|take|bring|carry) (?:an? |my |the )?(?:umbrella|raincoat|rain jacket)|"
                     r"(?:will the weather|the weather (?:will|is going to|going to|gonna)) (?:be|get|hold|stay|change|improve)|how(?:'s| is| will) the weather)\b"),
    "pt": re.compile(r"\b(?:(?:vai|ira|pode|deve|sera que|volta a|para de) (?:\w+ )?(?:chover|nevar|ventar|garoar|gear|trovejar|esfriar|esquentar|fazer (?:muito |mais )?(?:sol|frio|calor)|"
                     r"ter (?:muita |muito )?(?:chuva|neve|vento|tempestade|temporal|trovoada|neblina|nevoeiro|sol))|"
                     r"(?:esta|ta) (?:chovendo|nevando|ventando|garoando|chuviscando)|"
                     r"(?:preciso|precisa|precisamos|devo|levo|levar|pegar) (?:\w+ )?(?:um |o |de |meu )?guarda-? ?chuva|"
                     r"como (?:que )?(?:vai estar|vai ficar|vai ser|fica|estara|ficara|sera) o (?:tempo|clima)|o (?:tempo|clima) vai (?:estar|ficar|ser|melhorar|piorar|abrir|fechar|ajudar|virar|mudar|colaborar)|vai dar praia)\b"),
}
_SMALL = {
    "en": re.compile(r"\b(?:the|a|an|for|on|in|at|of|it's|it|will|be|is|are|was|there|about|what's|what|how's|how|then|by|to|with|any|some|like|again|and|or|but|so|"
                     r"if|when|which|day|days|do|does|should|can|could|would|i|we|you|me|us|my|our|need|take|bring|wear|put|have|get|gets|getting|going|gonna|"
                     r"expect|expected|supposed|chance|chances|much|many|very|too|really|high|highest|low|lowest|maximum|minimum|max|min|look|looks|looking|"
                     r"weather|forecast|report|update|temperatures?|degrees|celsius|outside|outdoors|out|there|air|now|good|bad|nice|better|fine|"
                     r"please|becky|hey|hi|hello|still|already|also|too|tell|say|check|know|give|think|today's|tomorrow's|tonight's|local|where|live|as|well|this|that|time|city|town|here|around|area|probability|strong|heavy|"
                     r"much|yet|all|just|maybe|probably|likely|even|more|less|stay|stays|sky|sun|shine|come|coming|up|down|conditions?|necessary|enough|warmer|colder)\b"),
    "pt": re.compile(r"\b(?:o|a|os|as|ao|um|uma|para|pra|pro|por|em|no|na|nos|nas|de|do|da|dos|das|e|ou|mas|se|que|qual|quais|como|quando|quantos|quanto|quantas|"
                     r"vai|vao|estar|esta|ta|estara|ser|sera|e|ter|tem|tera|ha|havera|haver|fazer|faz|fara|fazendo|ficar|fica|ficara|dar|da|pode|deve|poder|"
                     r"chance|chances|possibilidade|probabilidade|risco|muito|muita|mais|menos|pouco|bem|bom|boa|ruim|forte|fortes|frente|fria|"
                     r"dia|dias|tempo|clima|previsao|previsoes|temperaturas?|graus|celsius|maxima|minima|max|min|la|fora|ai|aqui|cidade|regiao|"
                     r"preciso|precisa|precisamos|precisarei|devo|devemos|levo|levar|usar|sair|pegar|vestir|colocar|por favor|tambem|ainda|ja|so|agora|"
                     r"eu|a gente|gente|nos|voce|me|diz|diga|dizer|fala|sabe|acha|informa|quero|saber|ver|estao|vem|ceu|sol|ar|rua|aberto|limpo|meteorologica|meteorologia|necessario|algum|alguma|sobre|"
                     r"semana|local|onde|mora|esse|essa|este|esta|ajuda|colabora|praia|melhorar|piorar|mudar|entao|talvez|provavelmente|cair|frio|quente)\b"),
}


def _something_else(q, lang, place):
    """Is there a word in the question that has nothing to do with the weather?"""
    rest = _OUT.sub(" ", _when(q, lang)[1])
    if place:
        rest = rest.replace(_norm(place), " ")
    for _, rx in _KINDS[lang]:
        rest = re.sub(rx, " ", rest)
    return bool(re.search(r"\w", re.sub(r"['-]", " ", _SMALL[lang].sub(" ", rest))))


_STATES = {"en": re.compile(r"^(?:it|it's|today|tomorrow|tonight)\b"), "pt": None}

_DAYS = {"en": ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"],
         "pt": ["segunda", "terca", "quarta", "quinta", "sexta", "sabado", "domingo"]}
_NUM = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())}
_NUM.update({"an": 1, "a": 1, "um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6,
             "sete": 7, "oito": 8, "nove": 9, "dez": 10, "onze": 11, "doze": 12})
_N = r"(\d{1,2}|" + "|".join(sorted(_NUM, key=len, reverse=True)) + r")"
_WD = {"en": r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday)s?",
       "pt": r"(segunda|terca|quarta|quinta|sexta|sabado|domingo)(?:[ -]feira)?"}
# (regular expression, what it means); each match is cut out of the question, the rest is searched for a place
_WHEN = {
    "en": [(r"\b(?:the )?day after tomorrow\b", ("day", 2)),
           (r"\b(?:in |for )?(?:the )?(?:next|coming|following) (?:few |couple of |three |four |five |two |\d )?days\b|\bin the days ahead\b|\blater this week\b", ("days", 1, 3)),
           (r"\b(?:(?:on|for|during) )?(?:the )?(?:other|remaining) days(?: (?:of|in) (?:the|this) week)?\b", ("week", 1)),
           (r"\b(?:for |on |at |over |during )?(?:this |the |next )?(?:coming )?weekend\b", ("weekend",)),
           (r"\b(?:in |for |during )?next week\b", ("nextweek",)),
           (r"\b(?:for |during |in )?(?:the )?(?:rest of (?:the|this) |this |whole |entire )?week\b", ("week", 0)),
           (r"\bin (?:(?:\w+ )?(?:weeks|months|years)|a (?:week|month|year))\b|\bnext (?:month|year|spring|summer|winter|autumn|fall)\b|"
            r"\bon (?:the )?\w+ (?:of )?(?:january|february|march|april|may|june|july|august|september|october|november|december)\b|"
            r"\b(?:january|february|march|april|june|july|august|september|october|november|december) (?:the )?\d+(?:st|nd|rd|th)?\b|"
            r"\b(?:on |at |for |over )(?:christmas|easter|new year's|new year)(?: (?:eve|day))?\b|\b(?:on |for )?(?:the )?\d+(?:st|nd|rd|th)\b", ("far",)),
           (r"\bin (?:about )?%s days?\b" % _N, "indays"),
           (r"\bin (?:about )?%s hours?\b" % _N, "inhours"),
           (r"\bat (?:about |around )?%s(?: ?(\d\d))?(?: ?o'clock)?(?: ?(a ?m|p ?m))?\b" % _N, "clock"),
           (r"\b(?:at )?noon\b", ("hour", 12)),
           (r"\b(?:on |for |by )?(next |this )?%s\b" % _WD["en"], "weekday"),
           (r"\b(?:for |by )?tomorrow\b", ("day", 1)),
           (r"\b(?:for )?(?:tonight|this evening|this night)\b", ("day0", "evening")),
           (r"\b(?:in the |this |during the )?morning\b", ("part", "morning")),
           (r"\b(?:in the |this |during the )?afternoon\b", ("part", "afternoon")),
           (r"\b(?:in the |during the )?evening\b|\b(?:at |during the )?night\b", ("part", "evening")),
           (r"\b(?:for |later )?today\b", ("day", 0)),
           (r"\b(?:right |just )?now\b|\bat the moment\b|\bcurrent(?:ly)?\b", ("now",)),
           (r"\blater(?: on)?\b|\bsoon\b", ("day", 0))],
    "pt": [(r"\b(?:para |pra )?depois de amanha\b", ("day", 2)),
           (r"\b(?:para |pra |n)?(?:os |as )?proxim[oa]s (?:\w+ )?dias\b|\bdias que vem\b", ("days", 1, 3)),
           (r"\b(?:para |pra |n|d)?(?:os )?(?:outros|demais|restantes) dias(?: (?:da|dessa|desta) semana)?\b", ("week", 1)),
           (r"\b(?:para |pra |n)?(?:o |este |esse |no proximo |proximo )?(?:fim|final) de semana(?: que vem)?\b|\bfinde\b", ("weekend",)),
           (r"\b(?:para |pra |n)?(?:a )?(?:semana que vem|proxima semana)\b", ("nextweek",)),
           (r"\b(?:para |pra |n|d|durante )?(?:o restante da |o resto da |o |a |esta |essa |toda a )*semana\b", ("week", 0)),
           (r"\bdaqui a (?:\w+ )?(?:semanas?|mes|meses|anos?)\b|\b(?:n)?o (?:mes|ano) que vem\b|\b(?:no )?proximo (?:mes|ano|verao|inverno)\b|"
            r"\b(?:no )?dia (?:\d+|primeiro)(?: de \w+)?\b|\b(?:no|na|para o|pro) (?:natal|ano novo|pascoa|carnaval|reveillon)\b", ("far",)),
           (r"\b(?:daqui a|em) %s dias?\b" % _N, "indays"),
           (r"\b(?:daqui a|em) %s horas?\b" % _N, "inhours"),
           (r"\b(?:as|a|pelas) %s(?: ?(?:h|horas?))?(?: e (?:meia|\w+))?(?: (da (?:manha|tarde|noite)))?(?= |$)" % _N, "clock"),
           (r"\b(?:ao |de )?meio[- ]dia\b", ("hour", 12)),
           (r"\b(?:para |pra |n[ao] |de |d[ao] )?(proxim[oa] )?%s(?: (que vem))?\b" % _WD["pt"], "weekday"),
           (r"\b(?:hoje (?:a|de) noite|(?:n)?est?sa noite|(?:n)?esta noite)\b", ("day0", "evening")),
           (r"\b(?:de|pela|da|na|(?:n)?esta|(?:n)?essa) manha\b", ("part", "morning")),
           (r"\b(?:de|pela|a|da|na|(?:n)?esta|(?:n)?essa) tarde\b", ("part", "afternoon")),
           (r"\b(?:de|pela|a|da|na|durante a) noite\b", ("part", "evening")),
           (r"\b(?:para |pra |de )?amanha\b", ("day", 1)),
           (r"\b(?:para |pra |de )?hoje\b", ("day", 0)),
           (r"\bagora(?: mesmo)?\b|\bneste momento\b|\bno momento\b|\batual(?:mente)?\b", ("now",)),
           (r"\bmais tarde\b|\blogo mais\b", ("day", 0))],
}
_PARTS = {"morning": (6, 12), "afternoon": (12, 18), "evening": (18, 30)}        # the evening goes on until 6 in the morning

_CAP = r"[A-ZÀ-ÖØ-Þ][\w'\u2019-]*"
_NAME = {"en": r"((?:the )?(?:%s)(?:[ ,]+(?:(?:am|de|do|da|of|the|la|del|der) )?(?:%s))*)" % (_CAP, _CAP),
         "pt": r"((?:%s)(?:[ ,]+(?:(?:de|do|da|dos|das|del|la|am|e) )?(?:%s))*)" % (_CAP, _CAP)}
# "in Lisbon" anywhere; "for Lisbon" / "de Lisboa" only after the weather or the forecast ("no churrasco da Ana" is no place)
_PLACE = {
    "en": [re.compile(r"\b(?:in|at|near|around) " + _NAME["en"]),
           re.compile(r"\b(?:[Ww]eather|[Ff]orecast|[Tt]emperature)(?: \w+){0,3}? (?:for|of) " + _NAME["en"])],
    "pt": [re.compile(r"\b(?:em|no|na|nos|nas) " + _NAME["pt"]),
           re.compile(r"\b(?:[Pp]revis[ãa]o|[Tt]empo|[Cc]lima)(?: \w+){0,3}? (?:para|pra|pro|de|do|da) " + _NAME["pt"])],
}
_LOWER_PLACE = {"en": re.compile(r"\bin (\w+)"), "pt": re.compile(r"\bem (\w+)")}
_NEAR_WORDS = set("""the this my our your here town city village area region a an general fact total about minutes celsius fahrenheit
kelvin degrees casa nossa nosso minha meu geral torno breve cima graus que alguma algum nossa cidade""".split())
_NO_PLACE = set("""celsius fahrenheit kelvin becky stackchan natal christmas i google wikipedia english portuguese""".split())

# countries, states and continents have no single forecast: she asks for a city
_WIDE = {fold(x) for x in """Brazil|Brasil|Germany|Alemanha|Portugal|Spain|Espanha|France|França|Italy|Itália|Austria|Áustria|Switzerland|Suíça|
Netherlands|The Netherlands|Holland|Países Baixos|Holanda|Belgium|Bélgica|Denmark|Dinamarca|Sweden|Suécia|Norway|Noruega|
Finland|Finlândia|Iceland|Islândia|Ireland|Irlanda|England|Inglaterra|Scotland|Escócia|Wales|País de Gales|
United Kingdom|The United Kingdom|Reino Unido|UK|The UK|Great Britain|Grã-Bretanha|Poland|Polônia|Czech Republic|The Czech Republic|
República Tcheca|Czechia|Tchéquia|Slovakia|Eslováquia|Hungary|Hungria|Romania|Romênia|Bulgaria|Bulgária|Greece|Grécia|Turkey|Turquia|
Croatia|Croácia|Slovenia|Eslovênia|Serbia|Sérvia|Ukraine|Ucrânia|Russia|Rússia|Estonia|Estônia|Latvia|Letônia|Lithuania|Lituânia|
United States|The United States|Estados Unidos|USA|The USA|EUA|US|The US|America|América|Canada|Canadá|Mexico|México|Argentina|Chile|Uruguay|Uruguai|
Paraguay|Paraguai|Bolivia|Bolívia|Peru|Colombia|Colômbia|Venezuela|Ecuador|Equador|Cuba|Japan|Japão|China|India|Índia|South Korea|
Coreia do Sul|North Korea|Coreia do Norte|Thailand|Tailândia|Vietnam|Vietnã|Indonesia|Indonésia|Philippines|The Philippines|Filipinas|
Australia|Austrália|New Zealand|Nova Zelândia|Egypt|Egito|Morocco|Marrocos|South Africa|África do Sul|Angola|Mozambique|Moçambique|
Nigeria|Nigéria|Kenya|Quênia|Israel|Iran|Irã|Iraq|Iraque|Saudi Arabia|Arábia Saudita|Europe|Europa|Africa|África|Asia|Ásia|
South America|América do Sul|North America|América do Norte|Antarctica|Antártida|Antártica|Alaska|Alasca|Siberia|Sibéria|Amazon|Amazônia|
the Amazon|the Alps|Alps|Alpes|Bavaria|Baviera|Saxony|Saxônia|California|Califórnia|Texas|Florida|Flórida|Bahia|Minas Gerais|Paraná|
Santa Catarina|Rio Grande do Sul|Pernambuco|Ceará|Amazonas|Nordeste|Sahara|Saara""".replace("\n", "").split("|")}
_ALIAS = {"nova york": "New York", "nova iorque": "New York", "nyc": "New York", "rio": "Rio de Janeiro"}


def _value(text):
    return int(text) if text.isdigit() else _NUM.get(text)


def _when(q, lang):
    """-> (the time asked about or None, the question without it). The time is a dict: {"what": "now"}, {"what": "day",
    "n": 1, "part": "morning"}, {"what": "days", "a": 1, "b": 3}, {"what": "weekday", "d": 4, "next": False} ..."""
    found, part, hour = None, None, None
    for rx, meaning in _WHEN[lang]:
        m = re.search(rx, q)
        if not m:
            continue
        w = None
        if meaning == "indays":
            w = {"what": "day", "n": _value(m.group(1))}
        elif meaning == "inhours":
            w = {"what": "inhours", "n": _value(m.group(1))}
        elif meaning == "clock":
            h, half = _value(m.group(1)), fold(m.group(m.lastindex) if m.lastindex and m.lastindex > 1 else "")
            if h is None or h > 24:
                continue
            if (half.startswith("p") or "tarde" in half or "noite" in half) and h < 12:
                h += 12
            hour = {"hour": h % 24, "sure": bool(half) or h > 12}
        elif meaning == "weekday":
            g = m.groups()
            name = g[1]
            w = {"what": "weekday", "d": _DAYS[lang].index(name), "next": bool((g[0] or "").strip() not in ("", "this") or (len(g) > 2 and g[2]))}
        elif meaning[0] == "part":
            part = meaning[1]
        elif meaning[0] == "day0":
            w, part = {"what": "day", "n": 0}, meaning[1]
        elif meaning[0] == "hour":
            hour = {"hour": meaning[1], "sure": True}
        elif meaning[0] == "days":
            w = {"what": "days", "a": meaning[1], "b": meaning[2]}
        elif meaning[0] == "week":
            w = {"what": "week", "a": meaning[1]}
        elif meaning[0] == "day":
            w = {"what": "day", "n": meaning[1]}
        else:
            w = {"what": meaning[0]}
        if w is not None and found is None:
            found = w
        q = re.sub(r"\s+", " ", q[:m.start()] + " " + q[m.end():]).strip()
    if part or hour:
        found = dict(found or {"what": "day", "n": None})
        if part:
            found["part"] = part
        if hour:
            found.update(hour)
    return found, q


def _find_place(question, lang):
    """-> (the place named in the question or None, does it say something else after "in" that nobody knows?)"""
    text = re.sub(r"[?!.;:\"]+", " ", (question or "").replace("\u2019", "'")).strip()
    for m in (m for rx in _PLACE[lang] for m in rx.finditer(text)):
        words = re.sub(r"\s+", " ", m.group(1)).strip(" ,").split(" ")
        # "in Lisbon Tomorrow", "em Lisboa Amanhã": a time is not part of the name
        while words and _when(_norm(words[-1]), lang)[0]:
            words.pop()
        name = " ".join(words).strip(" ,")
        if not name or _when(_norm(name), lang)[0] or _norm(name) in _NO_PLACE or len(name) > 50 or len(words) > 6:
            continue
        return name, False
    rest = _when(_norm(question), lang)[1]
    for m in _LOWER_PLACE[lang].finditer(rest):
        if m.group(1) not in _NEAR_WORDS:
            return None, True
    return None, False


def _kind(q, lang):
    for name, rx in _KINDS[lang]:
        if re.search(rx, q):
            return name
    return None


def parse(question, lang="en"):
    """{"kind", "when", "place"} for a question about the forecast; None for everything else."""
    q0 = _norm(question)
    if not q0 or len(q0.split()) > MAX_WORDS:
        return None
    q = _START[lang].sub("", q0).strip() or q0
    if _NOT[lang].search(q) or _INDOORS.search(q0):
        return None
    general = bool(_GENERAL[lang].search(q)) and not _FORECAST_OF.search(q)
    kind = _kind(q, lang)
    if not general and (not kind or _in_a_name(question, lang, kind)):
        return None
    # "E sobre os outros dias da semana, vai chover?" (2026-12-29): the question itself can come last
    asks = _ASKS[lang].match(q) or ("?" in question and _ASKS_LATE[lang].search(q))
    if not general and not asks:
        return None
    if _STATES[lang] is not None and _STATES[lang].match(q) and "?" not in question and not general:
        return None                                      # "It will rain tomorrow." is told, not asked
    when, _ = _when(q, lang)
    outside = bool(_OUT.search(q))
    place, unknown = _find_place(question, lang)
    if unknown or (not _SURE[lang].search(q) and _something_else(q, lang, place)):
        return None
    if not general:
        if kind in ("temperature", "humidity", "wind", "sun"):
            # "What is the temperature (now)?" is for the sensor in the room; outside, later or elsewhere is the forecast
            later = when is not None and when["what"] != "now"
            if kind in ("temperature", "humidity") and not (outside or later or place):
                return None
        if kind in ("rain", "snow") and lang == "en" and not re.search(
                r"\b(?:will|is it|is there|are there|going to|gonna|does it look|chances?|any|expect(?:ed)?|supposed|should i|do (?:i|we)|how much|when|which day|"
                r"rain(?:ing)? (?:today|tomorrow|tonight|outside|now)|rain in|snow in|snow (?:today|tomorrow|tonight))\b", q):
            return None
    if not general and when is None:
        if lang == "en" and kind in ("wind", "sun") and not re.search(r"\b(?:it|there|will|outside)\b", q):
            return None                                  # "What is wind energy?"
        if lang == "pt" and re.match(r"(?:neva|chove)\b" if not place else r"(?:neva|chove|tem)\b", q):
            return None                                  # "Neva no Brasil?": in general, not today
    if when is None and (outside or place) and kind in ("temperature", "humidity", "wind") and not general \
            and not re.search(r"\b(?:will|going to|gonna|vai|vao|sera)\b", q):
        when = {"what": "now"}
    if when is None and not general and _is_now(q, lang):
        when = {"what": "now"}
    if when is None and lang in ("en", "pt") and re.match(r"(?:when|which day|quando|que dia|qual dia)\b", q):
        when = {"what": "days", "a": 0, "b": 6}
    return {"kind": kind if kind and not (general and kind == "temperature" and not when) else "general",
            "when": when, "place": place, "joined": bool(_JOIN[lang].match(q0))}


def _in_a_name(question, lang, kind):
    """"Pico da Neblina", "Storm Thorgerson": the weather word is written with a capital in the middle of the question."""
    text = (question or "").strip()
    rx = re.compile(dict(_KINDS[lang])[kind])
    words = [(m.group(0), m.start()) for m in re.finditer(r"[\w'-]+", text) if rx.search(fold(m.group(0)))]
    return bool(words) and all(w[0].isupper() and i > 0 and text[i - 2:i - 1] not in ".?!" for w, i in words)


def refine(req, last):
    """"And the other days of the week?" after a question about tomorrow: from the day after."""
    w, before = req.get("when") or {}, (last or {}).get("when") or {}
    if not w and before and not (last or {}).get("room") and req.get("joined"):
        return dict(req, when=before)                    # "E a previsao de neve?" after the other days of the week
    if w.get("what") == "week" and w["a"] == 1 and before.get("what") == "day" and before.get("n"):
        return dict(req, when=dict(w, a=before["n"] + 1))
    return req


def _is_now(q, lang):
    if lang == "en":
        return bool(re.search(r"\bis it (?:still |already )?(?:raining|snowing|windy|sunny|foggy|cloudy|drizzling|storming|cold|warm|hot)\b|\bis there (?:any )?(?:wind|fog)\b|^how \w+ is it$", q))
    return bool(re.search(r"\b(?:esta|ta) (?:chovendo|nevando|ventando|garoando|sol|nublado|ensolarado|frio|quente|calor|chuviscando|fazendo)\b", q))


_JOIN = {"en": re.compile(r"^(?:(?:and|but|so|what about|how about|then|or|ok|okay|please|becky)\s+)+"),
         "pt": re.compile(r"^(?:(?:e|mas|ou|entao|ok|certo|por favor|becky|quanto)\s+)+")}
_LEFT = {"en": re.compile(r"\b(?:the|a|for|on|in|at|of|it|will|be|is|there|about|what|how|then|by|to|with|weather|look|looking|much|any|like|please|again)\b"),
         "pt": re.compile(r"\b(?:o|a|os|as|para|pra|em|no|na|de|do|da|ao|um|uma|vai|estar|ser|ter|como|que|qual|e|la|entao|muito|sobre|quanto|tempo|clima|previsao|fica|esta)\b")}


# after "What is the temperature?", answered by the sensor: "And tomorrow?", "And outside?" mean the forecast. The model
# would make one up (seen 2026-12-29).
ROOM = {"kind": "temperature", "when": {"what": "now"}, "place": None, "which": False, "room": True}


def follow(question, lang, last):
    """"And tomorrow?", "E em Lisboa?", "And the wind?": last is the request before, the new one changes a part of it.
    None when anything in the question belongs to something else."""
    q0 = _norm(question)
    if not last or not q0 or len(q0.split()) > 9 or _INDOORS.search(q0) or _NOT[lang].search(_JOIN[lang].sub("", q0)):
        return None
    joined = bool(_JOIN[lang].match(q0))
    q = _JOIN[lang].sub("", q0)
    when, rest = _when(q, lang)
    place, unknown = _find_place(question, lang)
    bare_name = False
    if not place:
        # "And Lisbon?" / "Lisbon." after "Which city?"
        bare = re.sub(r"^(?:(?:and|but|what about|how about|or|e|mas|ou|em|in)\s+)+", "", re.sub(r"[?!.;:\"]+", " ", question or "").strip(), flags=re.I).strip()
        bare = re.sub(r"^(?:o|a) ", "", bare)
        if (joined or last.get("which")) and not when and re.fullmatch(r"(?:%s)(?:[ ,]+(?:(?:de|do|da|of|am|on) )?(?:%s))*" % (_CAP, _CAP), bare) \
                and _norm(bare) not in _NO_PLACE and not _kind(q, "en") and not _kind(q, "pt") and (last.get("which") or _norm(bare) in q0) and len(bare) <= 50 \
                and (len(bare.split()) <= 4):
            place, bare_name = bare, True
    kind = _kind(rest, lang)
    if when is None and _OUT.search(q):
        when = {"what": "now"}
    elif last.get("room") and not place and (when is None or when["what"] == "now"):
        return None                                      # "And the humidity?" is still about the room
    if unknown or not (when or place or kind) or not (joined or when or last.get("which")):
        return None
    if not joined and not kind and re.search(r"\b(?:is|it|will|be|that|vai|ser|que|como|what|how|qual)\b", rest):
        return None                                      # "Is it Tuesday tomorrow?"
    if place:
        rest = rest.replace(_norm(place), " ")
    if kind:
        for _, rx in _KINDS[lang]:
            rest = re.sub(rx, " ", rest)
    if re.search(r"\w", _LEFT[lang].sub(" ", _OUT.sub(" ", rest))):
        return None
    if kind and not joined and not (when and when["what"] != "now"):
        return None                                      # "The temperature?" alone is for the sensor
    new = dict(last, which=False, bare=bare_name and not last.get("which"))
    new.pop("room", None)
    if when:
        if set(when) <= {"what", "n", "part", "hour", "sure"} and when.get("n", 0) is None and (last.get("when") or {}).get("what") in ("day", "weekday"):
            when = dict({k: v for k, v in last["when"].items() if k not in ("part", "hour", "sure")}, **{k: v for k, v in when.items() if k not in ("what", "n")})
        new["when"] = when
    elif (new.get("when") or {}).get("what") == "now" and kind is None and place is None:
        return None
    if place:
        new["place"] = place
    if kind:
        new["kind"] = kind
    return new


# ----------------------------------------------------------------------------
# 2. The service
# ----------------------------------------------------------------------------
class Unavailable(Exception):
    """No forecast: no internet, the service is down, or its answer makes no sense."""


class NoPlace(Exception):
    """The service does not know a place of this name."""


class WhichCity(Exception):
    """A country or a state: there is no one forecast for it."""


def _fetch_json(url, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read(2000000).decode("utf-8"))


def round_position(lat, lon):
    lat, lon = float(lat), float(lon)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("not a position")
    return round(lat, 1) + 0.0, round(lon, 1) + 0.0


def _km(a, b):
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2
    return 12742.0 * math.asin(math.sqrt(h))


def _number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


class Weather:
    def __init__(self, path, fetch=None, now=None, deadline=DEADLINE):
        self.path = os.path.expanduser(path)
        self.fetch = fetch or _fetch_json
        self.now = now or time.time
        self.deadline = deadline
        self.lock = threading.Lock()
        self.cache = {}          # (lat, lon) -> (time fetched, forecast)
        self.places = {}         # (name, language) -> place

    def home(self):
        """The home position from the file, or None. Read each time: it can be set while the server runs."""
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            return round_position(d["lat"], d["lon"])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _get(self, url, until):
        """One request that never takes longer than the time left, a slow name server included."""
        left = until - time.monotonic()
        if left <= 0.1:
            raise Unavailable("no time left")
        box = {}

        def run():
            try:
                box["data"] = self.fetch(url, left)
            except Exception as exc:  # noqa - no network, bad JSON, HTTP error ...
                box["error"] = exc
        t = threading.Thread(target=run, daemon=True)
        t.start()
        t.join(left)
        if "data" not in box:
            exc = box.get("error")
            raise Unavailable("%s" % (type(exc).__name__ if exc else "timeout"))
        return box["data"]

    def place(self, name, lang, until, bare=False):
        """-> {"name", "country", "lat", "lon"}; only the name is sent. bare: "And Lisbon?" without "in": it can be a person
        or a film as well, so only a well-known town counts."""
        key = (fold(name), lang, bare)
        if key[0] in _WIDE:
            raise WhichCity(name)
        with self.lock:
            if key in self.places:
                return self.places[key]
        d = self._get(PLACES_URL + "?" + urllib.parse.urlencode(
            {"name": _ALIAS.get(key[0], name), "count": 10, "language": lang, "format": "json"}), until)
        if not isinstance(d, dict) or d.get("error"):
            raise Unavailable("place search: bad answer")
        hits = [r for r in d.get("results") or [] if isinstance(r, dict) and _number(r.get("latitude")) and _number(r.get("longitude"))]
        if bare:
            hits = [r for r in hits if (fold(r.get("name")) == key[0] or key[0] in _ALIAS) and
                    ((_number(r.get("population")) and r["population"] >= 100000) or r.get("feature_code") == "PPLC")]
        if not hits:
            raise NoPlace(name)
        first = hits[0]
        if str(first.get("feature_code") or "").startswith(("PCL", "ADM1", "CONT")):
            raise WhichCity(name)
        hits = [r for r in hits if str(r.get("feature_code") or "PPL").startswith(("PPL", "ADM", "ISL"))] or [first]
        best, home = hits[0], self.home()
        if home:             # the Neustadt next door, not the bigger one far away; worked out here, nothing is sent
            near = [r for r in hits if fold(r.get("name")) == fold(name) and _km(home, (r["latitude"], r["longitude"])) < 60]
            best = near[0] if near else best
        lat, lon = round_position(best["latitude"], best["longitude"])
        country = {"EUA": "Estados Unidos"}.get(best.get("country"), best.get("country") or "")
        p = {"name": str(best.get("name") or name)[:60], "country": str(country)[:60], "lat": lat, "lon": lon}
        with self.lock:
            if len(self.places) > 200:
                self.places.clear()
            self.places[key] = p
        return p

    def forecast(self, pos, until):
        """-> (age in seconds, the forecast), from memory while it is fresh, or when the service does not answer."""
        with self.lock:
            kept = self.cache.get(pos)
        age = self.now() - kept[0] if kept else None
        if kept and 0 <= age < FRESH_SECONDS:
            return age, kept[1]
        try:
            f = self._check(self._get(FORECAST_URL + "?" + urllib.parse.urlencode(
                {"latitude": "%.1f" % pos[0], "longitude": "%.1f" % pos[1], "current": FIELDS,
                 "hourly": FIELDS + ",precipitation_probability", "timezone": "auto", "forecast_days": DAYS_AHEAD + 1},
                safe=","), until))
        except Unavailable:
            if kept and 0 <= age < OLD_SECONDS:
                return age, kept[1]
            raise
        with self.lock:
            if len(self.cache) > 50:
                self.cache.clear()
            self.cache[pos] = (self.now(), f)
        return 0, f

    def _check(self, d):
        """The service's answer in our own form; Unavailable when something is missing or the times are not today's."""
        try:
            offset, h = int(d["utc_offset_seconds"]), d["hourly"]
            hours = [datetime.strptime(t, "%Y-%m-%dT%H:%M") for t in h["time"]]
            names = FIELDS.split(",") + ["precipitation_probability"]
            rows = {}
            for i, t in enumerate(hours):
                row = {n: h[n][i] for n in names}
                if any(row[n] is not None and not _number(row[n]) for n in names):
                    raise ValueError("not a number")
                rows[t] = row
            local = datetime.fromtimestamp(self.now(), timezone(timedelta(seconds=offset))).replace(tzinfo=None)
            here = local.replace(minute=0, second=0, microsecond=0)
            if here not in rows or here + timedelta(hours=24) not in rows:
                raise ValueError("not today's forecast")
            c = d.get("current") or {}
            ok = _number(c.get("temperature_2m")) and _number(c.get("weather_code")) and \
                abs(datetime.strptime(c["time"], "%Y-%m-%dT%H:%M") - local) < timedelta(hours=1)
            return {"offset": offset, "rows": rows, "current": c if ok else None}
        except (KeyError, TypeError, ValueError, IndexError, AttributeError) as exc:
            raise Unavailable("bad answer: %s" % exc)

    # -- the answer ------------------------------------------------------------------------------------------------
    def answer(self, req, lang="en"):
        """-> {"text", "status": ok|old|unavailable|no_home|no_place|which_city|too_far|not_weather, "which", "ms_net"}"""
        t0 = time.monotonic()
        until = t0 + self.deadline
        W = _TEXT[lang]
        out = {"which": False}
        try:
            place = None
            if req.get("place"):
                place = self.place(req["place"], lang, until, bool(req.get("bare")))
                pos = (place["lat"], place["lon"])
            else:
                pos = self.home()
                if pos is None:
                    return dict(out, status="no_home", text=W["no_home"])
            age, f = self.forecast(pos, until)
            now = datetime.fromtimestamp(self.now(), timezone(timedelta(seconds=f["offset"]))).replace(tzinfo=None)
            text = describe(f, req, now, lang, fresh=age < 3600)
            status = "ok"
            if text is None:
                status, text = "too_far", W["too_far"]
            else:
                if place:
                    text = W["place"] % (", ".join(x for x in (place["name"], place["country"]) if x), _lower_first(text, lang))
                if age >= FRESH_SECONDS:
                    then = now - timedelta(seconds=age)
                    status, text = "old", W["old"] % _clock(then, lang) + " " + text
            return dict(out, status=status, text=text, age_s=int(age), ms_net=int((time.monotonic() - t0) * 1000),
                        place=place and "%s, %s" % (place["name"], place["country"]))
        except WhichCity:
            return dict(out, status="which_city", which=True, text=W["which"])
        except NoPlace:
            if req.get("bare"):
                return dict(out, status="not_weather", text="")       # "And Pele?"
            return dict(out, status="no_place", which=True, text=W["no_place"] % req["place"])
        except Unavailable as exc:
            return dict(out, status="unavailable", error=str(exc), text=W["down"], ms_net=int((time.monotonic() - t0) * 1000))


# ----------------------------------------------------------------------------
# 3. The sentences
# ----------------------------------------------------------------------------
_TEXT = {
    "en": {"no_home": "I don't know yet where home is, so I can't tell the forecast. The home position has to be set on the tower.",
           "too_far": "I can't say that. My forecast only reaches seven days ahead.",
           "which": "The weather differs a lot from place to place there. Which city do you mean?",
           "no_place": "I can't find a place called %s in the weather service. Which city do you mean?",
           "down": "I can't reach the weather service right now, so I don't know the forecast.",
           "old": "I can't reach the weather service right now. This is from the forecast of %s.", "place": "In %s: %s"},
    "pt": {"no_home": "Ainda não sei onde fica a casa, então não posso dar a previsão. A posição precisa ser definida na torre.",
           "too_far": "Isso eu não sei dizer. A minha previsão só alcança sete dias.",
           "which": "Lá o tempo muda muito de um lugar para outro. Qual cidade você quer dizer?",
           "no_place": "Não encontrei um lugar chamado %s no serviço de previsão. Qual cidade você quer dizer?",
           "down": "Não consigo acessar o serviço de previsão do tempo agora, então não sei a previsão.",
           "old": "Não consigo acessar o serviço de previsão agora. Isto é da previsão das %s.", "place": "%s: %s"},
}
_DAY_SAY = {"en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
            "pt": ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]}
_PART_SAY = {"en": {"morning": "in the morning", "afternoon": "in the afternoon", "evening": "in the evening", "night": "in the early hours"},
             "pt": {"morning": "de manhã", "afternoon": "à tarde", "evening": "à noite", "night": "de madrugada"}}
_SKY = {"en": {"clear": "mostly sunny", "clearnight": "mostly clear", "part": "partly cloudy", "cloud": "cloudy", "fog": "foggy"},
        "pt": {"clear": "sol na maior parte do tempo", "clearnight": "céu quase limpo", "part": "sol entre nuvens", "partnight": "algumas nuvens", "cloud": "céu nublado", "fog": "neblina"}}


def _lower_first(text, lang):
    return text if lang == "en" and text.split(" ")[0].strip(",") in _DAY_SAY["en"] + ["I"] else text[:1].lower() + text[1:]


def _upper_first(text):
    return text[:1].upper() + text[1:]


def _clock(dt, lang):
    if lang == "pt":
        return "%d horas" % dt.hour if not dt.minute else "%d horas e %d" % (dt.hour, dt.minute)
    return "%d%s %s" % (dt.hour % 12 or 12, ":%02d" % dt.minute if dt.minute else "", "AM" if dt.hour < 12 else "PM")


def _at(hour, lang):
    if lang == "pt":
        return {0: "da meia-noite", 1: "da 1 hora", 12: "do meio-dia"}.get(hour, "das %d horas" % hour)
    return {0: "midnight", 12: "noon"}.get(hour, "%d %s" % (hour % 12 or 12, "AM" if hour < 12 else "PM"))


def _deg(t, lang):
    n = int(math.floor(t + 0.5))
    return ("%d" % n) if n >= 0 else ("minus %d" if lang == "en" else "menos %d") % -n


def _one(n, lang):
    return {"en": "degree", "pt": "grau"}[lang] + ("" if n in ("1", "minus 1", "menos 1") else {"en": "s", "pt": "s"}[lang])


def _range(lo, hi, lang):
    a, b = _deg(lo, lang), _deg(hi, lang)
    if a == b:
        return ("about %s %s" if lang == "en" else "cerca de %s %s") % (a, _one(a, lang))
    return ("between %s and %s %s" if lang == "en" else "entre %s e %s %s") % (a, b, _one(b, lang))


def _feel(hi, lang):
    i = 0 if hi < 0 else 1 if hi < 10 else 2 if hi < 16 else 3 if hi < 25 else 4 if hi < 30 else 5
    return {"en": ["freezing cold", "cold", "cool", "mild", "warm", "hot"],
            "pt": ["muito frio", "frio", "fresco", "agradável", "quente", "muito quente"]}[lang][i]


def _wind_word(v, lang):
    i = 0 if v < 12 else 1 if v < 29 else 2 if v < 50 else 3
    return {"en": ["little wind", "a moderate wind", "a strong wind", "a storm"],
            "pt": ["pouco vento", "vento moderado", "vento forte", "vento de tempestade"]}[lang][i]


def _what_falls(codes, lang):
    """The word for what comes down: a thunderstorm and freezing rain matter most."""
    c = [x for x in codes if x is not None and x >= 51]
    snow = [x for x in c if x in (71, 73, 75, 77, 85, 86)]
    if any(x >= 95 for x in c):
        return "storm"
    if any(x in (56, 57, 66, 67) for x in c):
        return "ice"
    if snow:
        return "snow" if len(snow) * 2 > len(c) else "mix"
    return "rain"


_FALL = {"en": {"rain": "rain", "snow": "snow", "mix": "rain and snow", "ice": "freezing rain", "storm": "thunderstorms"},
         "pt": {"rain": "chuva", "snow": "neve", "mix": "chuva e neve", "ice": "chuva congelante", "storm": "trovoadas"}}


def _wet(c):
    return (c.get("precipitation") or 0) > 0 or c["weather_code"] >= 51


class Span:
    """What the forecast says between two moments. A row's rain fell in the hour BEFORE its time; its temperature is that
    moment's."""

    def __init__(self, rows, a, b):
        self.a, self.b = a, b
        self.times = [t for t in rows if a < t <= b]
        self.rain = [rows[t] for t in self.times]
        self.temps = [rows[t]["temperature_2m"] for t in rows if a <= t < b and rows[t]["temperature_2m"] is not None]
        self.ok = bool(self.temps) and len(self.rain) >= (b - a).total_seconds() / 3600 - 0.5 and \
            all(r["precipitation"] is not None and r["weather_code"] is not None for r in self.rain)
        if not self.ok:
            return
        self.lo, self.hi = min(self.temps), max(self.temps)
        self.mm = sum(r["precipitation"] for r in self.rain)
        probs = [r["precipitation_probability"] for r in self.rain if r["precipitation_probability"] is not None]
        self.prob = max(probs) if probs else None
        self.wet = [t - timedelta(hours=1) for t, r in zip(self.times, self.rain)
                    if r["precipitation"] >= 0.1 or (r["precipitation_probability"] or 0) >= 50]
        self.codes = [r["weather_code"] for r in self.rain]
        self.falls = _what_falls([r["weather_code"] for r in self.rain if r["precipitation"] > 0 or r["weather_code"] >= 51], "en")
        # 0 dry, 1 maybe, 2 probably
        p = self.prob if self.prob is not None else (80 if self.mm >= 0.5 else 0)
        self.level = 2 if p >= 60 and self.mm >= 0.1 else 1 if p >= 30 or self.mm >= 0.3 else 0
        self.wind = max([r["wind_speed_10m"] or 0 for r in self.rain])
        self.gust = max([r["wind_gusts_10m"] or 0 for r in self.rain])
        hum = [r["relative_humidity_2m"] for r in self.rain if r["relative_humidity_2m"] is not None]
        self.hum = (min(hum), max(hum)) if hum else None
        self.night = all(t.hour >= 18 or t.hour < 7 for t in self.times)

    def sky(self, lang):
        # the light hours decide, unless it is night
        c = [r["weather_code"] for t, r in zip(self.times, self.rain) if self.night or 8 <= t.hour <= 18] or self.codes
        groups = ["clear" if x <= 1 else "part" if x == 2 else "fog" if x in (45, 48) else "cloud" for x in c]
        g = max(("cloud", "part", "clear", "fog"), key=groups.count)
        if self.night and g + "night" in _SKY[lang]:
            g += "night"
        return _SKY[lang][g]


def _pct(p, lang):
    return "%d %s" % (int(round(p / 5.0) * 5) if 5 <= p <= 95 else int(p), "percent" if lang == "en" else "por cento")


def _rain_when(s, now, lang):
    """" in the afternoon", " from around 3 PM", or "" when it is most of the time."""
    if not s.wet:
        return ""
    part = lambda t: "night" if t.hour < 6 else "morning" if t.hour < 12 else "afternoon" if t.hour < 18 else "evening"
    if (s.b - s.a).total_seconds() / 3600 <= 14:
        if (s.b - s.a) <= timedelta(hours=2):
            return ""
        if s.wet[0] > s.a:
            return (" from around %s" if lang == "en" else " a partir %s") % _at(s.wet[0].hour, lang)
        return ""
    parts = list(dict.fromkeys(part(t) for t in s.wet))
    if len(parts) > 2:
        return " on and off for much of the day" if lang == "en" else " em boa parte do dia"
    return " " + (" and " if lang == "en" else " e ").join(_PART_SAY[lang][p] for p in parts)


def _rain_sentence(s, label, now, lang, chance=True):
    """The rain of one span, a full sentence."""
    fall = _FALL[lang][s.falls]
    dry_p = s.prob is not None and s.prob >= 5 and chance
    if lang == "en":
        if s.level == 0:
            return "%s should stay dry%s." % (label, ", the chance of rain is %s" % _pct(s.prob, lang) if dry_p else "")
        verb = {"rain": "rain", "snow": "snow"}.get(s.falls)
        what = ("it %s " + verb if verb else "there %s be " + fall) % ("will probably" if s.level == 2 else "may")
        return "%s %s%s%s." % (label, what, _rain_when(s, now, lang), ", the chance is %s" % _pct(s.prob, lang) if (s.prob or 0) >= 30 and chance else "")
    if s.level == 0:
        return "%s não deve chover%s." % (label, ", a chance é de %s" % _pct(s.prob, lang) if dry_p else "")
    verb = {"rain": "chover", "snow": "nevar"}.get(s.falls, "ter " + fall)
    return "%s %s%s%s." % (label, ("provavelmente vai " if s.level == 2 else "pode ") + verb, _rain_when(s, now, lang),
                           ", a chance é de %s" % _pct(s.prob, lang) if (s.prob or 0) >= 30 and chance else "")


def _wind_part(s, lang):
    if s.gust < 50:
        return ""
    g = int(round(s.gust / 5.0) * 5)
    return (" It gets windy, with gusts up to %d kilometres per hour." if lang == "en" else
            " Vai ventar, com rajadas de até %d quilômetros por hora.") % g


def _resolve(when, now, kind):
    """-> (list of (start, end, day offset, part), what) in the place's own time; None when it is beyond the forecast."""
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    hour = now.replace(minute=0, second=0, microsecond=0)
    day = lambda n: today + timedelta(days=n)
    w = dict(when or {"what": "day", "n": 0})
    what = w["what"]
    if what == "far":
        return None
    if what == "now":
        return [(hour, hour + timedelta(hours=1), 0, "now")]
    if what == "inhours":
        a = hour + timedelta(hours=w["n"])
        return [(a, a + timedelta(hours=1), (a.date() - now.date()).days, "hour")]
    if what in ("days", "week", "weekend", "nextweek"):
        if what == "week":                               # until Sunday; asked on a Sunday, the week that begins
            a, b = w["a"], 6 - now.weekday()
            if b < max(a, 1) or (b == a == 1 and now.weekday() == 5 and now.hour >= 20):
                a, b = max(a, 1), 6
        elif what == "days":
            a, b = w["a"], w["b"]
        elif what == "weekend":
            a = max(0, 5 - now.weekday())
            b = 6 - now.weekday()
            if now.weekday() == 6 and now.hour >= 20:
                a, b = 6, 7
        else:
            a = 7 - now.weekday()
            b = min(a + 6, DAYS_AHEAD)
        if b > DAYS_AHEAD:
            return None
        if a == 0 and now.hour >= 20 and b > 0:
            a = 1
        return [(max(day(n), hour), day(n + 1), n, "all") for n in range(a, b + 1)]
    if what == "weekday":
        n = (w["d"] - now.weekday()) % 7
        n = 7 if n == 0 and w.get("next") else n
    else:
        n = w["n"]
    part = w.get("part")
    if w.get("hour") is not None:
        h = w["hour"]
        if not w.get("sure") and 1 <= h <= 6 or (part in ("afternoon", "evening") and h < 12):
            h += 12                                      # "at 5" is the afternoon
        if n is None:
            n = 0 if day(0) + timedelta(hours=h) >= hour else 1
        a = day(n) + timedelta(hours=h)
        if a < hour or n > DAYS_AHEAD:
            return None
        return [(a, a + timedelta(hours=1), n, "hour")]
    if part:
        a, b = _PARTS[part]
        if part == "evening" and now.hour < 5 and n in (None, 0):
            return [(hour, day(0) + timedelta(hours=6), 0, "evening")]
        if n is None:
            n = 0 if day(0) + timedelta(hours=b) > now + timedelta(hours=1) else 1
        if n > DAYS_AHEAD:
            return None
        end = day(n) + timedelta(hours=b)
        if n == DAYS_AHEAD:
            end = min(end, day(n) + timedelta(hours=23))
        if end <= hour:
            return [(hour, day(1), 0, "all")]             # "this morning", asked in the afternoon: the rest of the day
        return [(max(day(n) + timedelta(hours=a), hour), end, n, part)]
    n = 0 if n is None else n
    if n > DAYS_AHEAD:
        return None
    if n == 0 and now.hour >= 20:
        return [(hour, day(1) + timedelta(hours=6), 0, "evening")]
    return [(max(day(n), hour), day(n + 1), n, "all")]


def _label(a, n, part, now, lang):
    """How the time is called at the start of a sentence."""
    en = lang == "en"
    name = _DAY_SAY[lang][a.weekday()]
    if part == "now":
        return "Right now" if en else "Agora"
    base = ("today" if en else "hoje") if n == 0 else ("tomorrow" if en else "amanhã") if n == 1 else \
        ("on " + name) if en else (("na " if a.weekday() < 5 else "no ") + name)
    if part == "all":
        return _upper_first(base if not en or n < 2 else base)
    if part == "hour":
        if en:
            return _upper_first(("%s at %s" if n else "at %2$s").replace("%2$s", "%s") % ((base, _at(a.hour, lang)) if n else (_at(a.hour, lang),)))
        return _upper_first("%s por volta %s" % (base, _at(a.hour, lang)))
    if en:
        if n == 0:
            return {"morning": "This morning", "afternoon": "This afternoon", "evening": "Tonight"}[part]
        return _upper_first({"morning": "%s morning", "afternoon": "%s afternoon", "evening": "%s night"}[part] % base)
    return _upper_first("%s %s" % (base, _PART_SAY[lang][part]))


def _subject(label, lang):
    """"On Friday it will ..." but "Friday should stay dry"."""
    return label[3:] if lang == "en" and label.startswith("On ") else label


def describe(f, req, now, lang, fresh=True):
    """The answer, only from the numbers of the forecast; None when the time asked about is not in it."""
    en = lang == "en"
    spans = _resolve(req.get("when"), now, req["kind"])
    if spans is None:
        return None
    rows, out = f["rows"], []
    for a, b, n, part in spans:
        last = max(rows)
        s = Span(rows, a, min(b, last))
        if s.ok:
            out.append((s, _label(a, n, part, now, lang), n, part))
    if not out:
        return None
    kind = req["kind"]
    if len(out) > 1:
        return _several(out, kind, now, lang)
    s, label, n, part = out[0]
    if part == "now":
        return _right_now(f, s, kind, now, lang, fresh)
    subj = _subject(label, lang)
    raining = n == 0 and fresh and f["current"] and _wet(f["current"]) and s.a <= now
    if kind in ("rain", "umbrella", "snow"):
        if kind == "snow" and s.falls not in ("snow", "mix"):
            text = ("No snow is expected %s." if en else "%s não deve nevar.") % (label[:1].lower() + label[1:] if en else label)
            return text + (" " + _rain_sentence(s, "But" if en else "Mas", now, lang, False).replace("But it", "But it") if s.level else "")
        yes = {2: "Yes. ", 1: "Maybe. ", 0: "No. "} if en else {2: "Sim. ", 1: "Talvez. ", 0: "Não. "}
        if kind == "umbrella":
            yes = {2: "Yes, take one with you. ", 1: "Better take one with you. ", 0: "You won't need one. "} if en else \
                {2: "Sim, é bom levar. ", 1: "É melhor levar, por garantia. ", 0: "Não precisa. "}
        if raining:
            lead = {"en": "It is raining right now. ", "pt": "Está chovendo agora. "}[lang]
            if f["current"]["weather_code"] in (71, 73, 75, 77, 85, 86):
                lead = {"en": "It is snowing right now. ", "pt": "Está nevando agora. "}[lang]
            tail = _rain_sentence(s, ("Later " if en else "Mais tarde ") .strip(), now, lang) if s.level else \
                ("It should stop soon." if en else "Deve parar logo.")
            return ((yes[2] if kind == "umbrella" else "") + lead + tail).strip()
        return yes[s.level] + _rain_sentence(s, subj if s.level == 0 else label, now, lang)
    if kind == "temperature":
        return _temp_sentence(s, label, part, lang)
    if kind == "wind":
        g = int(round(s.gust / 5.0) * 5)
        v = max(1, int(round(s.wind)))
        if en:
            return "%s there will be %s, up to %d kilometres per hour, with gusts up to %d." % (label, _wind_word(s.wind, lang), v, max(g, v))
        return "%s vai ter %s, até %d quilômetros por hora, com rajadas de até %d." % (label, _wind_word(s.wind, lang), v, max(g, v))
    if kind == "humidity" and s.hum:
        lo, hi = (int(round(x)) for x in s.hum)
        return ("%s the humidity outside will be between %d and %d percent." if en else
                "%s a umidade lá fora vai ficar entre %d e %d por cento.") % (label, lo, hi)
    # sun and general
    if en:
        text = "%s it will be %s, %s." % (label, s.sky(lang), _range(s.lo, s.hi, lang))
    else:
        text = "%s vai ter %s, %s." % (label, s.sky(lang), _range(s.lo, s.hi, lang))
    if raining:
        text = ("It is raining right now. " if en else "Está chovendo agora. ") + text
    if kind == "general" or s.level:
        text += " " + _it_rain(s, now, lang)
    if raining and not s.level:
        text = text.replace("It should stay dry.", "It should stop soon.").replace("Não deve chover.", "Deve parar logo.")
    if n == 0 and part == "all" and not (req.get("when") or {}).get("what") and kind == "general" and not raining:
        text = _right_now(f, Span(rows, s.a, s.a + timedelta(hours=1)), "general", now, lang, fresh) + " " + text
    return text + _wind_part(s, lang)


def _it_rain(s, now, lang):
    if s.level == 0:
        return "It should stay dry." if lang == "en" else "Não deve chover."
    t = _rain_sentence(s, "", now, lang).strip()
    return _upper_first(t)


def _temp_sentence(s, label, part, lang):
    en = lang == "en"
    if part == "hour":
        d = _deg(s.temps[0], lang)
        return ("%s it will be about %s %s." if en else "%s vai fazer cerca de %s %s.") % (label, d, _one(d, lang))
    return ("%s it will be %s, %s." if en else "%s vai ficar %s, %s.") % (label, _feel(s.hi, lang), _range(s.lo, s.hi, lang))


def _right_now(f, s, kind, now, lang, fresh):
    """This moment, from the current values; from the forecast for this hour when those are old."""
    en = lang == "en"
    c = f["current"] if fresh and f["current"] else dict(s.rain[0], temperature_2m=s.temps[0])
    code, t = c["weather_code"], _deg(c["temperature_2m"], lang)
    wet = _wet(c)
    fall = _what_falls([code], lang)
    ing = {"en": {"rain": "raining", "snow": "snowing", "mix": "raining", "ice": "raining, and the rain can freeze", "storm": "stormy"},
           "pt": {"rain": "chovendo", "snow": "nevando", "mix": "chovendo", "ice": "chovendo, e a chuva pode congelar", "storm": "com trovoada"}}[lang][fall]
    if kind in ("rain", "snow", "umbrella"):
        if kind == "snow" and wet and fall != "snow":
            return ("No, it is %s." if en else "Não, está %s.") % ing
        if wet:
            return ("Yes, it is %s right now." if en else "Sim, está %s agora.") % ing
        word = {"en": {"snow": "snowing"}, "pt": {"snow": "nevando"}}[lang].get(kind, "raining" if en else "chovendo")
        return ("No, it is not %s right now." if en else "Não, agora não está %s.") % word
    if kind == "wind":
        v, g = int(round(c.get("wind_speed_10m") or 0)), int(round((c.get("wind_gusts_10m") or 0) / 5.0) * 5)
        return ("Right now there is %s, %d kilometres per hour, with gusts up to %d." if en else
                "Agora tem %s, %d quilômetros por hora, com rajadas de até %d.") % (_wind_word(v, lang), v, max(g, v))
    if kind == "humidity" and c.get("relative_humidity_2m") is not None:
        return ("The humidity outside is %d percent." if en else "A umidade lá fora é de %d por cento.") % round(c["relative_humidity_2m"])
    if kind == "temperature":
        return ("Outside it is %s %s right now." if en else "Lá fora faz %s %s agora.") % (t, _one(t, lang))
    if wet:
        return ("Right now it is %s, at %s %s." if en else "Agora está %s, com %s %s.") % (ing, t, _one(t, lang))
    sky = "clear" if code <= 1 else "part" if code == 2 else "fog" if code in (45, 48) else "cloud"
    if en:
        sky = {"clear": "clear", "part": "partly cloudy", "fog": "foggy", "cloud": "cloudy"}[sky]
        return "Right now it is %s and %s %s." % (sky, t, _one(t, lang))
    sky = {"clear": "o céu está limpo", "part": "há algumas nuvens", "fog": "há neblina", "cloud": "o céu está nublado"}[sky]
    return "Agora %s e faz %s %s." % (sky, t, _one(t, lang))


def _list(names, lang):
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + (" and " if lang == "en" else " e ") + names[-1]


def _several(out, kind, now, lang):
    """A few days in two or three sentences."""
    en = lang == "en"

    def name(n, s):
        if n < 2:
            return (("today", "tomorrow") if en else ("hoje", "amanhã"))[n]
        d = _DAY_SAY[lang][s.a.weekday()]
        return d if en else d.replace("-feira", "")
    names = {n: name(n, s) for s, _, n, _ in out}
    on = lambda n: names[n] if n < 2 else ("on " if en else "na " if names[n] not in ("sábado", "domingo") else "no ") + names[n]
    first, last = out[0][2], out[-1][2]
    span = ("From %s to %s" if en else "De %s a %s") % (names[first], names[last]) if last - first > 1 else \
        _upper_first((" and " if en else " e ").join(dict.fromkeys((on(first), on(last)))))
    lo, hi = min(s.lo for s, *_ in out), max(s.hi for s, *_ in out)
    if kind in ("temperature", "humidity"):
        warm = max(out, key=lambda o: o[0].hi)
        text = ("%s it will be %s." if en else "%s vai ficar %s.") % (span, _range(lo, hi, lang))
        return text + (" The warmest day is %s." if en else " O dia mais quente é %s.") % names[warm[2]]
    if kind == "wind":
        w = max(out, key=lambda o: o[0].gust)
        return ("%s the strongest wind is expected %s, with gusts up to %d kilometres per hour." if en else
                "%s o vento mais forte deve vir %s, com rajadas de até %d quilômetros por hora.") % (
                    span, on(w[2]), int(round(w[0].gust / 5.0) * 5))
    snowy = kind == "snow"
    hit = {lv: [o for o in out if o[0].level == lv and (not snowy or o[0].falls in ("snow", "mix"))] for lv in (1, 2)}
    if (hit[1] or hit[2]) and all(o[0].falls == "snow" for o in hit[1] + hit[2]):
        snowy = True
    thing, verb = ("snow", "nevar") if snowy else ("rain", "chover")
    say = []
    for lv in (2, 1):
        if hit[lv]:
            days = _list([on(o[2]) for o in hit[lv]], lang)
            say.append("%s is %s %s." % (_upper_first(thing), "likely" if lv == 2 else "possible", days) if en else
                       "%s %s %s." % ("Deve" if lv == 2 else "Pode", verb, days))
    if not say:
        if kind in ("rain", "snow", "umbrella"):
            return ("%s no %s is expected." % (span, thing)) if en else "%s não deve %s." % (span, verb)
        say.append("No rain is expected." if en else "Não deve chover.")
    head = ("%s it will be %s." if en else "%s vai ficar %s.") % (span, _range(lo, hi, lang)) if kind not in ("rain", "snow", "umbrella") else ""
    return (head + " " + " ".join(say)).strip()


# ----------------------------------------------------------------------------
# 4. The home position (run on the tower)
# ----------------------------------------------------------------------------
def write_home(path, lat, lon):
    lat, lon = round_position(lat, lon)
    path = os.path.expanduser(path)
    tmp = path + ".new"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump({"lat": lat, "lon": lon}, f)
    os.replace(tmp, path)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Set the home position for the weather forecast (kept on this machine, rounded to 0.1 degree).")
    ap.add_argument("--file", default="~/becky/weather.json")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--set", nargs=2, type=float, metavar=("LAT", "LON"))
    g.add_argument("--from-location", metavar="TOWN", help="take the position the radio looked up earlier, if it is in this town")
    a = ap.parse_args(argv)
    if a.set:
        lat, lon = a.set
    else:
        try:
            with open(os.path.expanduser("~/.becky_location.json")) as f:
                d = json.load(f)
            lat, lon = d["lat"], d["lon"]
            if not _number(lat) or not _number(lon) or fold(d.get("city")) != fold(a.from_location):
                raise ValueError
        except (OSError, ValueError, KeyError):
            print("No position for this town is stored here. Set it with: --set LATITUDE LONGITUDE")
            return 1
    try:
        write_home(a.file, lat, lon)
    except ValueError:
        print("That is not a position: latitude -90 to 90, longitude -180 to 180.")
        return 1
    print("The home position is set (rounded to 0.1 degree).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
