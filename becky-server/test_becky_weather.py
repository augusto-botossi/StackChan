#!/usr/bin/env python3
"""Tests for becky_weather.py and its place in the server: python3 -m unittest test_becky_weather (no network, no model)."""
import calendar
import json
import os
import re
import tempfile
import time
import unittest
import urllib.parse
from datetime import datetime, timedelta

import becky_server as bs
import becky_weather as bw

NOW = datetime(2026, 6, 10, 10, 20)       # a Wednesday morning, in a place at UTC+1
OFFSET = 3600


def forecast(wet=(), snow=(), probs=None, temps=None, cur=None, start=None, gust=20.0):
    """wet, snow: hours from today's midnight in which it falls; the service writes them at the END of the hour."""
    start = start or NOW.replace(hour=0, minute=0)
    times = [start + timedelta(hours=i) for i in range(192)]
    fell = lambda i: i - 1 in wet or i - 1 in snow
    h = {"time": [t.strftime("%Y-%m-%dT%H:%M") for t in times],
         "temperature_2m": [temps(i) if temps else 12.0 + (i % 24) / 4.0 for i in range(192)],
         "precipitation": [1.0 if fell(i) else 0.0 for i in range(192)],
         "precipitation_probability": [(probs or {}).get(i - 1, 80 if fell(i) else 5) for i in range(192)],
         "weather_code": [73 if i - 1 in snow else 63 if i - 1 in wet else 3 for i in range(192)],
         "wind_speed_10m": [10.0] * 192, "wind_gusts_10m": [gust] * 192, "relative_humidity_2m": [60] * 192}
    c = dict({"time": NOW.strftime("%Y-%m-%dT%H:15"), "temperature_2m": 15.4, "precipitation": 0.0, "weather_code": 3,
              "wind_speed_10m": 9.0, "wind_gusts_10m": 18.0, "relative_humidity_2m": 55}, **(cur or {}))
    return {"utc_offset_seconds": OFFSET, "hourly": h, "current": c}


class Net:
    """A pretended service that remembers what it was sent."""

    def __init__(self, data=None, places=None, delay=0):
        self.data, self.places, self.delay, self.urls = data or forecast(), places, delay, []

    def __call__(self, url, timeout):
        self.urls.append(url)
        time.sleep(self.delay)
        if isinstance(self.data, Exception):
            raise self.data
        return {"results": self.places} if "geocoding" in url and self.places is not None else {} if "geocoding" in url else self.data


LISBON = [{"name": "Lisbon", "latitude": 38.71667, "longitude": -9.13333, "country": "Portugal", "feature_code": "PPLC"}]


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "w.json")
        bw.write_home(self.path, 40.0, 10.0)
        self.clock = calendar.timegm(NOW.timetuple()) - OFFSET

    def tearDown(self):
        self.dir.cleanup()

    def weather(self, net=None, **kw):
        self.net = net or Net()
        return bw.Weather(self.path, fetch=self.net, now=lambda: self.clock, **kw)

    def ask(self, q, lang="en", net=None):
        req = bw.parse(q, lang)
        self.assertIsNotNone(req, q)
        return self.weather(net).answer(req, lang)


OTHER = {"pt": """Qual é a altura do Pico da Neblina?|Onde fica o Pico da Neblina?|Pico da Neblina.|do Pico da Neblina.|Qual é o pico mais alto do Brasil?|
Quem escreveu E o Vento Levou?|E o Vento Levou é um filme de que ano?|Qual é o enredo de E o Vento Levou?|E o Vento Levou?|E Rain Man?|
Quem são os atores de Rain Man?|O que é o Oklahoma City Thunder?|Em que cidade joga o Oklahoma City Thunder?|Qual é a capital da Islândia?|Quantos anos tem a Branca de Neve?|
Como termina a Branca de Neve?|Qual é a história da Branca de Neve?|Tem neve no Brasil?|Qual é a cor da neve?|O que é energia eólica?|
Como funciona um moinho de vento?|Qual é a velocidade do vento em Júpiter?|Qual é a força do vento no furacão Katrina?|Qual é a temperatura da superfície do Sol?|A que temperatura a água ferve?|
Qual é a temperatura ideal para dormir?|Qual é a temperatura do corpo humano?|Quantos graus tem um triângulo?|Qual é o animal que gosta de frio?|Sorvete é bom no calor?|
Qual foi a maior tempestade do mundo?|Tempestade é um personagem de que filme?|O que é uma tempestade de areia?|Quem canta Chuva de Prata?|O que quer dizer guarda-chuva em inglês?|
O tempo é relativo?|O tempo passa mais rápido no espaço?|Como o tempo passa rápido?|Quanto tempo vai demorar?|Qual é o tempo de cozimento do ovo?|
E quem descobriu o Brasil?|Quem foi Frida Kahlo?|Qual é o vinho para tomar no frio?|É bom correr na chuva?|O café está quente?|
Qual é a floresta mais úmida do mundo?|Tem vida em Marte?|O sol é uma estrela?|O sol é de que cor?|Qual a distância até o Sol?|
Quantas nuvens tem no logo da empresa?|A previsão da economia é boa?|Hoje é feriado?|Amanhã é feriado no Brasil?|Qual é a peça A Tempestade de Shakespeare?|
O que é o efeito estufa?|Cantando na Chuva é um filme bom?|Me conta uma piada sobre chuva.|Por que o céu é azul?|O nevoeiro de Londres é famoso?|
Frio em inglês é cold?|Você sente frio?|Você gosta de chuva?|Vento é notícia?|Ventania é uma música?|
Quantos graus tem a febre?|Quente ou frio, qual é melhor para dor?""",
         "en": """How high is Pico da Neblina?|What is the height of Pico da Neblina?|Who directed Rain Man?|Is Rain Man a good movie?|When was Rain Man released?|
What is Rain Man about?|And Rain Man?|What is the Oklahoma City Thunder?|How good is the Oklahoma City Thunder?|Is Oklahoma City Thunder a basketball team?|
When did the Oklahoma City Thunder win?|Will the Oklahoma City Thunder win tonight?|Is Gone with the Wind a long movie?|What is Gone with the Wind about?|What is Snow White about?|
Is Snow White a Disney film?|How many dwarfs has Snow White?|What is Purple Rain?|What is the Snow Queen?|Is Jon Snow alive?|
Who is Jon Snow?|What color is snow?|Is snow cold?|Is fire hot?|Is hot tea healthy?|
What is a hot spring?|How hot is lava?|How cold is space?|How cold is liquid nitrogen?|What is the ideal temperature for sleeping?|
What is normal body temperature?|What degrees do universities offer?|How many degrees has a triangle?|Is it healthy to run in the rain?|Can cats go out in the rain?|
What is acid rain?|Is acid rain dangerous?|What is a storm surge?|How strong is the wind in a hurricane?|Is wind power cheap?|
Can I grow tomatoes in cold climates?|What is cold brew coffee?|Do I have a cold?|What is a cloud server?|What is the best weather app?|
Is the weather important for farming?|What is Weather Report?|Can you tell me about the Cold War?|And who wrote it?|Is it Tuesday tomorrow?|
Will Germany win tomorrow?|What should I cook tomorrow?|What are the Chicago Fire and the Miami Heat?|Do you like rain?|Do you like snow?|
Is the pizza still warm?|What is warm in Portuguese?|What is the Cloud Nine song?|What is hot yoga?|How do I use an umbrella stand?|
What is a storm in a teacup?|What's a snow globe?|Will I need a coat of paint?"""}
STILL = {"pt": """E no domingo?|E a previsão de neve?|Mas e no resto da semana?|E sobre os outros dias da semana vai chover também?|E o vento?|
E em Lisboa?|E Lisboa?|E amanhã de manhã?|E a temperatura máxima?|Vai fazer frio no churrasco da Ana no sábado?|
E vai ter vento forte?|e na sexta|E de noite?|Vai chover em São Paulo também?|Qual é a previsão do tempo para o fim de semana?|
E neve?|Vai ter neblina amanhã cedo?|Qual vai ser a mínima amanhã?|Preciso levar guarda-chuva pra escola?|Como vai estar o tempo pra viagem de sexta?""",
         "en": """And on Sunday?|And what about snow?|But what about the rest of the week?|And the wind?|And in Lisbon?|
And tomorrow morning?|Will it be cold at the barbecue on Saturday?|Will it rain in Lisbon as well?|And at night?|and friday|
Any chance of snow this week?|What's the weather going to be for my trip on Friday?|Do I need an umbrella for school tomorrow?|And the temperature?|How warm will it get tomorrow?"""}


class Questions(unittest.TestCase):
    def test_forecast(self):
        for lang, q, kind, when, place in (
                ("en", "What's the weather like?", "general", None, None),
                ("en", "Will it rain tomorrow?", "rain", {"what": "day", "n": 1}, None),
                ("en", "Do I need an umbrella?", "umbrella", None, None),
                ("en", "Is it raining in Lisbon?", "rain", {"what": "now"}, "Lisbon"),
                ("en", "How cold is it outside?", "temperature", {"what": "now"}, None),
                ("en", "Is it going to be hot in Rio de Janeiro on Sunday?", "temperature", {"what": "weekday", "d": 6, "next": False}, "Rio de Janeiro"),
                ("en", "What's the weather in two weeks?", "general", {"what": "far"}, None),
                ("en", "Do I need a jacket tomorrow?", "temperature", {"what": "day", "n": 1}, None),
                ("pt", "Vai chover?", "rain", None, None),
                ("pt", "Vai chover amanhã de manhã?", "rain", {"what": "day", "n": 1, "part": "morning"}, None),
                ("pt", "Como está o tempo no Rio de Janeiro?", "general", None, "Rio de Janeiro"),
                ("pt", "Preciso levar guarda-chuva hoje?", "umbrella", {"what": "day", "n": 0}, None),
                ("pt", "Qual a previsão do tempo para sexta-feira?", "general", {"what": "weekday", "d": 4, "next": False}, None),
                ("pt", "Você acha que vai dar praia amanhã?", "general", {"what": "day", "n": 1}, None),
                ("pt", "Será que o tempo ajuda no domingo?", "general", {"what": "weekday", "d": 6, "next": False}, None),
                ("pt", "E sobre os outros dias da semana, vai chover?", "rain", {"what": "week", "a": 1}, None),
                ("pt", "No churrasco de domingo, será que vai chover?", "rain", {"what": "weekday", "d": 6, "next": False}, None),
                ("en", "And about the other days of the week, will it rain?", "rain", {"what": "week", "a": 1}, None),
                ("en", "On Saturday, will it rain?", "rain", {"what": "weekday", "d": 5, "next": False}, None),
                ("pt", "Vai ventar amanhã?", "wind", {"what": "day", "n": 1}, None),
                ("pt", "Vai nevar no fim de semana?", "snow", {"what": "weekend"}, None)):
            r = bw.parse(q, lang)
            self.assertIsNotNone(r, q)
            self.assertEqual((r["kind"], r["when"], r["place"]), (kind, when, place), q)

    def test_the_room_and_the_world(self):
        for q in """What is the temperature?|What is the temperature now?|What's the temperature in here?|Is it cold?|How humid is it?|
Is it hot in the living room?|Should I open the window?|Why does it rain?|How does a rainbow form?|What is weather?|What is the climate of Brazil?|
What was the Cold War?|What is the Amazon rainforest?|Who invented the umbrella?|Who sang Here Comes the Rain Again?|Is it cold on Mars?|
What is the average temperature in Berlin?|What's the weather usually like in Portugal in May?|Did it rain yesterday?|What do I have tomorrow?|
How do weather forecasts work?|What is wind energy?|When does it rain in India?|Does it snow in Brazil?|At what temperature does water freeze?|
What is the economic forecast for Germany?|It will rain tomorrow.|What is the temperature of the Sun?|Can dogs see snow?""".replace("\n", "").split("|"):
            self.assertIsNone(bw.parse(q, "en"), q)
        for q in """Qual é a temperatura?|Qual é a temperatura agora?|Está quente aqui?|Qual a temperatura aqui dentro?|Como está a umidade?|Por que chove?|
O que é chuva?|Qual é o clima do Brasil?|Neva no Brasil?|Quanto tempo dura um filme?|Há quanto tempo o Brasil é independente?|Choveu ontem?|
Quem inventou o guarda-chuva?|O que é um furacão?|Como é o clima de Portugal no verão?|Que dia é amanhã?|O que tenho amanhã?|
Qual é a temperatura do Sol?|A que temperatura a água congela?|Amanhã tenho uma reunião cedo.|Qual a temperatura no quarto?|
Previsão da bolsa para amanhã?|E o Vento Levou é um filme de quando?""".replace("\n", "").split("|"):
            self.assertIsNone(bw.parse(q, "pt"), q)

    def test_change_of_subject(self):
        """In the middle of a weather conversation; the hearing writes names with and without capitals."""
        last = {"kind": "rain", "when": {"what": "day", "n": 1}, "place": None, "which": False}
        for lang in OTHER:
            for q in OTHER[lang].replace("\n", "").split("|"):
                for v in {q, q.lower(), q.rstrip("?."), q[:1] + q[1:].lower()}:
                    self.assertIsNone(bw.parse(v, lang), v)
                    self.assertIsNone(bw.follow(v, lang, last), v)
        for lang in STILL:
            for q in STILL[lang].replace("\n", "").split("|"):
                self.assertTrue(bw.parse(q, lang) or bw.follow(q, lang, last), q)

    def test_follow(self):
        last = {"kind": "rain", "when": {"what": "day", "n": 1}, "place": None, "which": False}
        for lang, q, part in (("en", "And on Saturday?", {"when": {"what": "weekday", "d": 5, "next": False}}), ("en", "And in Lisbon?", {"place": "Lisbon"}),
                              ("en", "And the wind?", {"kind": "wind"}), ("en", "And in the afternoon?", {"when": {"what": "day", "n": 1, "part": "afternoon"}}),
                              ("pt", "E depois de amanhã?", {"when": {"what": "day", "n": 2}}), ("pt", "E em São Paulo?", {"place": "São Paulo"}),
                              ("pt", "E os outros dias?", {"when": {"what": "week", "a": 1}}), ("en", "And the other days?", {"when": {"what": "week", "a": 1}}),
                              ("pt", "E a temperatura?", {"kind": "temperature"})):
            r = bw.follow(q, lang, last)
            self.assertIsNotNone(r, q)
            self.assertEqual({k: r[k] for k in ("kind", "when", "place")}, dict({k: last[k] for k in ("kind", "when", "place")}, **part), q)
        for lang, q in (("en", "And who discovered Brazil?"), ("en", "The temperature?"), ("en", "And my meetings?"), ("en", "And in here?"), ("en", "Thanks."),
                        ("pt", "E amanhã tenho reunião?"), ("pt", "E aqui dentro?"), ("pt", "E que dia é amanhã?"), ("pt", "Que horas são?"), ("pt", "E você?")):
            self.assertIsNone(bw.follow(q, lang, last), q)
        self.assertIsNone(bw.follow("Lisbon.", "en", last))
        self.assertEqual(bw.follow("Lisbon.", "en", dict(last, which=True))["place"], "Lisbon")


class Answers(Base):
    def test_rain_belongs_to_the_hour_before(self):
        net = Net(forecast(wet=(24 + 15, 24 + 16)))             # tomorrow from 15 to 17
        self.assertEqual(self.ask("Will it rain tomorrow?", net=net)["text"],
                         "Yes. Tomorrow it will probably rain in the afternoon, the chance is 80 percent.")
        self.assertEqual(self.ask("Vai chover amanhã à tarde?", "pt", net)["text"],
                         "Sim. Amanhã à tarde provavelmente vai chover a partir das 15 horas, a chance é de 80 por cento.")
        self.assertTrue(self.ask("Will it rain tomorrow morning?", net=net)["text"].startswith("No. Tomorrow morning should stay dry"))
        self.assertTrue(self.ask("Will it rain today?", net=net)["text"].startswith("No."))
        net = Net(forecast(wet=(23,)))                          # the last hour of today is not tomorrow
        self.assertTrue(self.ask("Will it rain tomorrow?", net=net)["text"].startswith("No."))
        self.assertTrue(self.ask("Will it rain today?", net=net)["text"].startswith("Yes."))

    def test_maybe(self):
        self.assertEqual(self.ask("Will it rain tomorrow?", net=Net(forecast(probs={24 + 9: 40})))["text"],
                         "Maybe. Tomorrow it may rain, the chance is 40 percent.")

    def test_past_hours_do_not_count(self):
        self.assertTrue(self.ask("Will it rain today?", net=Net(forecast(wet=(3, 4))))["text"].startswith("No."))

    def test_raining_now(self):
        net = Net(forecast(cur={"precipitation": 0.4, "weather_code": 61}))
        self.assertEqual(self.ask("Is it raining?", net=net)["text"], "Yes, it is raining right now.")
        self.assertEqual(self.ask("Preciso de guarda-chuva?", "pt", net)["text"], "Sim, é bom levar. Está chovendo agora. Deve parar logo.")
        self.assertNotIn("dry", self.ask("What's the weather like?", net=net)["text"])
        self.assertEqual(self.ask("Está chovendo?", "pt")["text"], "Não, agora não está chovendo.")

    def test_temperature(self):
        net = Net(forecast(temps=lambda i: -4.4 if i < 36 else 1.2))
        self.assertEqual(self.ask("What will the temperature be tomorrow?", net=net)["text"],
                         "Tomorrow it will be cold, between minus 4 and 1 degree.")
        self.assertEqual(self.ask("Qual vai ser a temperatura amanhã?", "pt", net)["text"], "Amanhã vai ficar frio, entre menos 4 e 1 grau.")
        self.assertEqual(self.ask("Qual é a temperatura lá fora?", "pt")["text"], "Lá fora faz 15 graus agora.")

    def test_every_number_is_from_the_forecast(self):
        for lang, qs in (("en", ("What's the weather tomorrow?", "How windy will it be tomorrow?", "What's the weather in the next days?")),
                         ("pt", ("Como vai estar o tempo amanhã?", "Vai ventar amanhã?", "Como vai estar o tempo nos próximos dias?"))):
            for q in qs:
                text = self.ask(q, lang, Net(forecast(temps=lambda i: 21.0 if i % 24 < 12 else 27.0)))["text"]
                self.assertLessEqual({int(n) for n in re.findall(r"\d+", text)}, {21, 27, 5, 10, 20}, text)
                self.assertTrue(re.search(r"\d", text), text)

    def test_days(self):
        net = Net(forecast(wet=range(72, 96), snow=range(48, 60)))         # Friday snow, Saturday rain
        self.assertEqual(self.ask("Is it going to snow this weekend?", net=net)["text"], "On Saturday and on Sunday no snow is expected.")
        self.assertEqual(self.ask("Quando vai chover?", "pt", net)["text"], "Deve chover na sexta e no sábado.")
        self.assertEqual(self.ask("Will it rain on Wednesday?", net=net)["text"][:9], "No. Today")
        self.assertEqual(self.ask("Will it rain next Wednesday?", net=net)["status"], "ok")
        self.assertEqual(self.ask("Will it rain next month?", net=net)["status"], "too_far")
        self.assertEqual(self.ask("Vai chover daqui a 9 dias?", "pt", net)["status"], "too_far")

    def test_the_week(self):
        """Wednesday; rain on Friday and Saturday. The trial by voice asked for "os outros dias da semana" (2026-12-29)."""
        net = Net(forecast(wet=range(48, 96), probs={24 * 7: 90}))
        for lang, q, text in (("pt", "Vai chover no resto da semana?", "Deve chover na sexta e no sábado."),
                              ("pt", "Vai chover essa semana?", "Deve chover na sexta e no sábado."),
                              ("pt", "Vai chover nos outros dias da semana?", "Deve chover na sexta e no sábado."),
                              ("en", "Will it rain for the rest of the week?", "Rain is likely on Friday and on Saturday.")):
            self.assertEqual(self.ask(q, lang, net)["text"], text, q)
        self.assertEqual(self.ask("Vai chover nos outros dias da semana?", "pt")["text"], "De amanhã a domingo não deve chover.")

    def test_names(self):
        for q in ("Qual é a altura do Pico da Neblina?", "O que tem no Vale do Vento?"):
            self.assertIsNone(bw.parse(q, "pt"), q)
        self.assertIsNone(bw.parse("How high is the Storm Mountain?", "en"))

    def test_every_hour_of_the_day_has_an_answer(self):
        req = [bw.parse(q, "en") for q in ("What's the weather like?", "Will it rain tonight?", "Will it rain this morning?", "Will it rain this week?",
                                           "What's the weather this weekend?", "What's the weather on Wednesday?", "Is it raining?", "What's the weather next week?")]
        for d in range(7):
            for h in range(24):
                now = datetime(2026, 6, 8 + d, h, 40)
                self.clock = calendar.timegm(now.timetuple()) - OFFSET
                f = forecast(start=now.replace(hour=0, minute=0), cur={"time": now.strftime("%Y-%m-%dT%H:30")})
                for r in req:
                    a = self.weather(Net(f)).answer(r, "en")
                    self.assertEqual(a["status"], "ok", (now, r, a))


class Service(Base):
    def test_only_a_rounded_position_is_sent(self):
        bw.write_home(self.path, 40.04999, 10.123456)
        self.assertEqual(json.load(open(self.path)), {"lat": 40.0, "lon": 10.1})
        with open(self.path, "w") as f:
            json.dump({"lat": 40.04999, "lon": 10.123456}, f)              # written by hand
        self.ask("Will it rain tomorrow?")
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.net.urls[0]).query)
        self.assertEqual((q["latitude"], q["longitude"]), (["40.0"], ["10.1"]))
        self.assertEqual(set(q), {"latitude", "longitude", "current", "hourly", "timezone", "forecast_days"})

    def test_a_place_sends_its_name_only(self):
        net = Net(places=LISBON)
        self.assertTrue(self.ask("Will it rain in Lisbon tomorrow?", net=net)["text"].startswith("In Lisbon, Portugal: no. "))
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(net.urls[0]).query)
        self.assertEqual((q["name"], set(q)), (["Lisbon"], {"name", "count", "language", "format"}))
        self.assertIn("latitude=38.7&longitude=-9.1", net.urls[1])

    def test_the_near_one_of_two(self):
        far = {"name": "Neustadt", "latitude": 50.0, "longitude": 10.0, "country": "A"}
        near = {"name": "Neustadt", "latitude": 40.2, "longitude": 10.2, "country": "B"}
        self.assertIn("Neustadt, B", self.ask("What's the weather in Neustadt?", net=Net(places=[far, near]))["text"])

    def test_countries(self):
        a = self.ask("What's the weather like in Brazil?")
        self.assertEqual((a["status"], a["which"], self.net.urls), ("which_city", True, []))
        self.assertEqual(self.ask("Is it cold in Russia?")["status"], "which_city")
        self.assertEqual(self.ask("What's the weather in Xqzv?", net=Net(places=[]))["status"], "no_place")

    def test_kept_for_a_quarter_of_an_hour(self):
        w = self.weather()
        r = bw.parse("Will it rain tomorrow?", "en")
        w.answer(r), w.answer(r)
        self.assertEqual(len(self.net.urls), 1)
        self.clock += 16 * 60
        w.answer(r)
        self.assertEqual(len(self.net.urls), 2)

    def test_service_down(self):
        w = self.weather()
        r = bw.parse("Will it rain tomorrow?", "en")
        good = w.answer(r)["text"]
        self.net.data = OSError("no network")
        self.clock += 2 * 3600
        a = w.answer(r)
        self.assertEqual((a["status"], a["text"]), ("old", "I can't reach the weather service right now. This is from the forecast of 10:20 AM. " + good))
        self.clock += 5 * 3600                                               # too old by now
        a = w.answer(r)
        self.assertEqual(a["status"], "unavailable")
        self.assertFalse(re.search(r"\d", a["text"]))

    def test_bad_answers(self):
        old = forecast(start=NOW.replace(hour=0, minute=0) - timedelta(days=9))
        short = forecast()
        short["hourly"]["temperature_2m"] = short["hourly"]["temperature_2m"][:20]
        for d in (old, short, {}, [], {"error": True}, "x", dict(forecast(), hourly=None)):
            net = Net()
            net.data = d
            self.assertEqual(self.ask("Will it rain tomorrow?", net=net)["status"], "unavailable")

    def test_slow_service(self):
        r = bw.parse("Will it rain tomorrow?", "en")
        t = time.time()
        a = self.weather(Net(delay=1.5), deadline=0.3).answer(r)
        self.assertEqual(a["status"], "unavailable")
        self.assertLess(time.time() - t, 1.0)

    def test_no_home(self):
        os.remove(self.path)
        a = self.ask("Vai chover?", "pt")
        self.assertEqual((a["status"], self.net.urls), ("no_home", []))
        self.assertEqual(self.ask("Will it rain in Lisbon?", net=Net(places=LISBON))["status"], "ok")


class Server(Base):
    def becky(self, net=None):
        b = bs.Becky("m", "http://127.0.0.1:9", "", open_knowledge=True)
        b.asked = []
        b._post_chat = lambda messages, *a, **k: b.asked.append(messages) or {"message": {"content": "The temperature here is 23 degrees."}}
        b.weather = self.weather(net)
        return b

    def test_the_model_is_not_asked(self):
        b = self.becky()
        for q, lang in (("Will it rain tomorrow?", "en"), ("And on Saturday?", "en"), ("Vai chover amanhã?", "pt"), ("E no sábado?", "pt")):
            r = b.ask({"question": q, "lang": lang, "facts": {"temperature_c": 23}})
            self.assertEqual((r["skill"], r["model"], r["ok"]), ("weather", None, True), q)
        self.assertEqual(b.asked, [])

    def test_the_sensor_stays(self):
        b = self.becky()
        b.ask({"question": "Will it rain tomorrow?"})
        r = b.ask({"question": "What is the temperature?", "facts": {"temperature_c": 23}})
        self.assertNotEqual(r.get("skill"), "weather")
        self.assertIn("23", r["facts"])
        b.ask({"question": "Who wrote Moby-Dick?"})
        self.assertNotEqual(b.ask({"question": "And tomorrow?"}).get("skill"), "weather")       # the last answer was another one

    def test_after_the_sensor(self):
        """"And tomorrow?" after the room temperature: the model made up a forecast (2026-12-29)."""
        for first, then, lang in (("What is the temperature?", "And tomorrow?", "en"), ("Qual é a temperatura?", "E amanhã?", "pt"),
                                  ("Qual é a temperatura?", "E lá fora?", "pt"), ("What is the temperature?", "And outside?", "en")):
            b = self.becky()
            b.ask({"question": first, "lang": lang, "facts": {"temperature_c": 23}})
            r = b.ask({"question": then, "lang": lang, "facts": {"temperature_c": 23}})
            self.assertEqual(r.get("skill"), "weather", then)
        b = self.becky()
        b.ask({"question": "Qual é a temperatura?", "facts": {"temperature_c": 23, "humidity_pct": 40}})
        self.assertNotEqual(b.ask({"question": "E a umidade?", "facts": {"temperature_c": 23, "humidity_pct": 40}}).get("skill"), "weather")

    def test_the_other_days_after_tomorrow(self):
        b = self.becky(Net(forecast(wet=(24 + 9, 48 + 9))))
        self.assertTrue(b.ask({"question": "Vai chover amanhã?"})["answer"].startswith("Sim."))
        r = b.ask({"question": "E sobre os outros dias da semana, vai chover?"})
        self.assertEqual((r.get("skill"), r["answer"]), ("weather", "Deve chover na sexta."))

    def test_pico_da_neblina(self):
        b = self.becky()
        for q in ("Vai chover amanhã?", "E a previsão de neve?", "Mas e no resto da semana?"):
            self.assertEqual(b.ask({"question": q, "lang": "pt"}).get("skill"), "weather", q)
        for q in ("do pico da neblina.", "Qual é a altura do pico da neblina?"):
            self.assertNotEqual(b.ask({"question": q, "lang": "pt"}).get("skill"), "weather", q)

    def test_a_name_without_in(self):
        b = self.becky(Net(places=[{"name": "Madonna", "latitude": 44.0, "longitude": 12.0, "country": "X", "population": 500}]))
        b.ask({"question": "Will it rain tomorrow?"})
        self.assertNotEqual(b.ask({"question": "And Madonna?"}).get("skill"), "weather")
        b = self.becky(Net(places=LISBON))
        b.ask({"question": "Will it rain tomorrow?"})
        self.assertIn("Lisbon", b.ask({"question": "And Lisbon?"})["answer"])

    def test_off(self):
        b = self.becky()
        b.weather = None
        self.assertNotEqual(b.ask({"question": "Will it rain tomorrow?"}).get("skill"), "weather")


if __name__ == "__main__":
    unittest.main()
