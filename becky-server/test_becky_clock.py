#!/usr/bin/env python3
"""The clock answers only when the time of day is asked for: python3 -m unittest test_becky_clock (no network, no model)."""
import unittest

import becky_pt as P
import becky_server as bs
import becky_tasks as T

CLOCK = {"en": """What time is it?|What time is it now?|And what time is it now, please?|What's the time?|What is the time?|Tell me the time.|Can you tell me the time please?|
Do you know what time it is?|What time is it here?|Hey Becky, what time is it?|What is the current time?|What time do you have?|What time?|Time is it?|The time now?|
What time is it right now?|What time is it at the moment?|What time is it in Germany?|What's the time now?|Okay, so what time is it?|What time is it at home?|It's what time?""",
         "pt": """Que horas são?|Que horas são, por favor?|Que horas são agora?|Que hora é?|Que horas é agora?|Que horas?|E que horas são?|Você sabe que horas são?|
Me diz as horas.|Me diga as horas, por favor.|Qual é a hora?|Qual a hora certa?|Você pode me dizer que horas são?|Que hora é essa?|Horas são?|
Que horas são aqui?|Que horas tem agora?|Oi Becky, que horas são?|Que horas são em casa?|Que horas são na Alemanha?|Que horas são agora mesmo?|Pode me falar as horas?|Hora certa?"""}
OTHER = {"en": """What time does the museum open?|What time does the film end?|What time is the game tonight?|What time is it in Tokyo?|What time is it now in Brazil?|What time should I leave?|
What time is it going to end?|What time did the Titanic sink?|At what time does the sun set?|What's the time difference between Germany and Brazil?|What time is dinner?|What is the time in New York?|
What time zone is Brazil in?|What time do you wake up?|What time of day is best for running?|What time is it there?""",
         "pt": """A que horas abre o museu?|A que horas termina o filme?|Que horas abre o supermercado?|Que horas começa o jogo?|Que horas são em Tóquio?|Que horas são agora no Brasil?|
A que horas o sol nasce amanhã?|Até que horas o banco fica aberto?|Que horas eu tenho que sair?|A que horas o Titanic afundou?|Que horas você acorda?|Que horas são lá?|
Que horas é o jantar?|Desde que horas está aberto?|Que horas vai chegar o trem?|Qual é a hora de dormir das crianças?"""}


def split(s):
    return s.replace("\n", "").split("|")


class Rule(unittest.TestCase):
    def test_clock(self):
        for q in split(CLOCK["en"]):
            self.assertTrue(T.is_time_request(q), q)
        for q in split(CLOCK["pt"]):
            self.assertEqual(P.task_route(q), ("time", 0), q)
            self.assertTrue(P.is_sensor(q), q)

    def test_something_else(self):
        for q in split(OTHER["en"]):
            self.assertFalse(T.is_time_request(q), q)
        for q in split(OTHER["pt"]):
            self.assertNotEqual(P.task_route(q), ("time", 0), q)

    def test_the_calendar_keeps_its_questions(self):
        self.assertEqual(P.task_route("A que horas é minha reunião?")[0], "calendar")
        self.assertTrue(T.CAL_RE.search("What time is my meeting?"))


class Warming(unittest.TestCase):
    def test_hard_question_before_she_is_awake(self):
        b = bs.Becky("m", "http://127.0.0.1:9", "", backend="openai", tasks=T.Tasks())
        b.think_hard, b.warming = -1, True
        for q, lang, a in (("O filme começa às 20:45 e dura 1 hora e 50 minutos. A que horas termina?", "pt", P.WARMING_MESSAGE_PT),
                           ("The film starts at 20:45 and lasts 110 minutes. What time does it end?", "en", bs.WARMING_MESSAGE)):
            r = b.ask({"question": q, "lang": lang})
            self.assertEqual((r["ok"], r["answer"]), (False, a))
        self.assertEqual(b.ask({"question": "What time is it?"})["skill"], "time")
        self.assertEqual(b.ask({"question": "Que horas são?", "lang": "pt"})["skill"], "time")


if __name__ == "__main__":
    unittest.main()
