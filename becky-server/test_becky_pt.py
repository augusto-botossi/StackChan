#!/usr/bin/env python3
"""Offline tests for becky_pt.py (Portuguese, Phase 1, 2026-12-16)."""
import unittest

import becky_pt as P


class DetectTests(unittest.TestCase):
    def test_portuguese(self):
        for q in ["Que horas são?", "Quem foi William Shakespeare?", "Qual é a capital da Austrália?", "Pare a música.",
                  "Toca uma bossa nova, por favor.", "Quantas pessoas moram em Oberursel?", "Vamos falar português"]:
            with self.subTest(q=q):
                self.assertEqual(P.detect_lang(q), "pt")

    def test_english_stays_english(self):
        for q in ["Who was Pelé?", "What is the population of São Paulo?", "Who is the mayor of Friedrichsdorf?",
                  "What time is it?", "Play some bossa nova.", "How is the air in here?"]:
            with self.subTest(q=q):
                self.assertEqual(P.detect_lang(q), "en")


class OfficePopulationTests(unittest.TestCase):
    def test_office_question(self):
        self.assertEqual(P.office_question("Becky, quem é a atual prefeita de Oberursel?"), ("mayor", "de", "oberursel"))
        self.assertEqual(P.office_question("Quem é o primeiro-ministro da Suécia?"), ("prime minister", "da", "suécia"))
        self.assertIsNone(P.office_question("Quem foi o primeiro presidente do Brasil?"))     # history, not a holder
        self.assertIsNone(P.office_question("Quem é o prefeito daqui?"))

    def test_population_question(self):
        self.assertEqual(P.population_question("Quantas pessoas moram em Oberursel?"), "oberursel")
        self.assertEqual(P.population_question("Quantos habitantes tem o Rio de Janeiro?"), "rio de janeiro")
        self.assertEqual(P.population_question("Qual é a população da Alemanha?"), "alemanha")

    def test_sentences(self):
        hit = {"office": "lord mayor", "place": "Hanau", "name": "Claus Kaminsky", "asof": "June 2026"}
        self.assertEqual(P.office_sentence(hit, ("mayor", "de", "hanau")),
                         "Segundo a Wikipédia, em junho de 2026, o cargo de prefeito de Hanau é ocupado por Claus Kaminsky.")
        hit = {"office": "prime minister", "place": "Suécia", "name": "Ulf Kristersson", "asof": "May 2026"}
        self.assertEqual(P.office_sentence(hit, ("prime minister", "da", "suécia")),
                         "Segundo a Wikipédia, em maio de 2026, o cargo de primeiro-ministro da Suécia é ocupado por "
                         "Ulf Kristersson.")
        self.assertEqual(P.population_sentence({"place": "Hanau", "number": "97,956", "asof": "June 2026"}, "hanau"),
                         "Segundo a Wikipédia, em junho de 2026, Hanau tem 97.956 habitantes.")

    def test_numbers(self):
        self.assertEqual(P.number_pt("97,956"), "97.956")
        self.assertEqual(P.number_pt("25 234"), "25.234")
        self.assertEqual(P.number_pt("10610485"), "10.610.485")


class TopicTests(unittest.TestCase):
    def test_topics(self):
        cases = [("Qual é a capital da Austrália?", ("austrália", "capital")),
                 ("Qual é a moeda do Japão?", ("japão", "moeda")),
                 ("Quem foi Machado de Assis?", ("machado de assis", None)),
                 ("Quem inventou a lâmpada?", ("lâmpada", "inventou")),
                 ("Qual é a altura do Pico da Neblina?", ("pico da neblina", "altura")),
                 ("Quando Albert Einstein nasceu?", ("albert einstein", "nasceu")),
                 ("Me fala sobre o Brasil", ("brasil", None)),
                 ("Onde fica o Monte Everest?", ("monte everest", "fica"))]
        for q, want in cases:
            with self.subTest(q=q):
                self.assertEqual(P.extract_topic(q), want)

    def test_open_and_sensor(self):
        for q in ["Por que o céu é azul?", "Em que ano o Brasil ficou independente?", "Qual é o maior rio do mundo?",
                  "Quantos estados tem o Brasil?", "Quanto é mil e quatrocentos mais trezentos e vinte?"]:
            with self.subTest(q=q):
                self.assertTrue(P.is_open(q))
        self.assertFalse(P.is_open("Quantos habitantes tem Hanau?"))
        self.assertTrue(P.is_sensor("Como está o ar aqui dentro?"))
        self.assertEqual(P.fact_topics("Como está o ar aqui dentro?"), ["humidity", "co2"])
        self.assertEqual(P.fact_topics("Que horas são?"), ["time"])
        self.assertFalse(P.is_sensor("Qual é a altura do Pico da Neblina?"))   # a mountain, not the altitude here

    def test_facts_and_numbers(self):
        self.assertEqual(P.localize_facts("We are near Friedrichsdorf, Germany."), "We are near Friedrichsdorf, Alemanha.")
        self.assertEqual(P.fix_numbers("O Pico da Neblina tem 2 995,30 metros."), "O Pico da Neblina tem 2.995,30 metros.")
        self.assertEqual(P.fix_numbers("Em 1822 e 2026."), "Em 1822 e 2026.")

    def test_passage_units(self):
        self.assertEqual(P.localize_passage("Tem 30,12 km squared de área."), "Tem 30,12 km quadrados de área.")


if __name__ == "__main__":
    unittest.main()
