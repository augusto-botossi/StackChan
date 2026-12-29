#!/usr/bin/env python3
"""Offline tests for becky_pt.py (Portuguese, Phase 1, 2026-12-16)."""
import unittest

import becky_pt as P


class DetectTests(unittest.TestCase):
    def test_portuguese(self):
        for q in ["Que horas são?", "Quem foi William Shakespeare?", "Qual é a capital da Austrália?", "Pare a música.",
                  "Toca uma bossa nova, por favor.", "Quantas pessoas moram em Freiberg?", "Vamos falar português"]:
            with self.subTest(q=q):
                self.assertEqual(P.detect_lang(q), "pt")

    def test_english_stays_english(self):
        for q in ["Who was Pelé?", "What is the population of São Paulo?", "Who is the mayor of Recklinghausen?",
                  "What time is it?", "Play some bossa nova.", "How is the air in here?"]:
            with self.subTest(q=q):
                self.assertEqual(P.detect_lang(q), "en")


class OfficePopulationTests(unittest.TestCase):
    def test_office_question(self):
        self.assertEqual(P.office_question("Becky, quem é a atual prefeita de Freiberg?"), ("mayor", "de", "freiberg"))
        self.assertEqual(P.office_question("Quem é o primeiro-ministro da Suécia?"), ("prime minister", "da", "suécia"))
        self.assertIsNone(P.office_question("Quem foi o primeiro presidente do Brasil?"))     # history, not a holder
        self.assertIsNone(P.office_question("Quem é o prefeito daqui?"))

    def test_population_question(self):
        self.assertEqual(P.population_question("Quantas pessoas moram em Freiberg?"), "freiberg")
        self.assertEqual(P.population_question("Quantos habitantes tem o Rio de Janeiro?"), "rio de janeiro")
        self.assertEqual(P.population_question("Qual é a população da Alemanha?"), "alemanha")

    def test_sentences(self):
        hit = {"office": "lord mayor", "place": "Torgau", "name": "Max Beispiel", "asof": "June 2026"}
        self.assertEqual(P.office_sentence(hit, ("mayor", "de", "torgau")),
                         "Segundo a Wikipédia, em junho de 2026, o cargo de prefeito de Torgau é ocupado por Max Beispiel.")
        hit = {"office": "prime minister", "place": "Suécia", "name": "Ulf Kristersson", "asof": "May 2026"}
        self.assertEqual(P.office_sentence(hit, ("prime minister", "da", "suécia")),
                         "Segundo a Wikipédia, em maio de 2026, o cargo de primeiro-ministro da Suécia é ocupado por "
                         "Ulf Kristersson.")
        self.assertEqual(P.population_sentence({"place": "Torgau", "number": "98,765", "asof": "June 2026"}, "torgau"),
                         "Segundo a Wikipédia, em junho de 2026, Torgau tem 98.765 habitantes.")

    def test_numbers(self):
        self.assertEqual(P.number_pt("98,765"), "98.765")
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
        self.assertFalse(P.is_open("Quantos habitantes tem Torgau?"))
        self.assertTrue(P.is_sensor("Como está o ar aqui dentro?"))
        self.assertEqual(P.fact_topics("Como está o ar aqui dentro?"), ["humidity", "co2"])
        self.assertEqual(P.fact_topics("Que horas são?"), ["time"])
        self.assertFalse(P.is_sensor("Qual é a altura do Pico da Neblina?"))   # a mountain, not the altitude here
        # "Where are we?" phrasings heard on the device (2026-12-19): all sensor questions about the town
        for q in ("Onde nós estamos?", "Onde estamos?", "Onde é que nós estamos?", "Onde a gente está?",
                  "Qual é a nossa localização?", "Em que lugar estamos?", "Em que cidade estamos?"):
            self.assertTrue(P.is_sensor(q), q)
            self.assertIn("town", P.fact_topics(q), q)
        self.assertFalse(P.is_sensor("Onde fica a Torre Eiffel?"))   # a place elsewhere, not where we are

    def test_facts_and_numbers(self):
        self.assertEqual(P.localize_facts("We are near Recklinghausen, Germany."), "We are near Recklinghausen, Alemanha.")
        self.assertEqual(P.fix_numbers("O Pico da Neblina tem 2 995,30 metros."), "O Pico da Neblina tem 2.995,30 metros.")
        self.assertEqual(P.fix_numbers("Em 1822 e 2026."), "Em 1822 e 2026.")

    def test_passage_units(self):
        self.assertEqual(P.localize_passage("Tem 30,12 km squared de área."), "Tem 30,12 km quadrados de área.")



class GeneralQuestionTests(unittest.TestCase):
    """2026-12-25: knowledge questions of any shape go to the model's knowledge instead of the sensor prompt."""

    def test_general(self):
        for q in ["Quando caiu o Muro de Berlim?", "Qual rio passa por Colônia?", "Em que ano começou a Revolução Francesa?",
                  "Quem ganhou a Copa do Mundo de 1970?", "Você sabe em que cidade fica o Coliseu?",
                  "Quantos lados tem um hexágono?", "Como morreu Júlio César?", "De que país é o tango?"]:
            self.assertTrue(P.is_general(q), q)
            self.assertFalse(P.is_sensor(q), q)

    def test_event_dates_go_to_wikipedia(self):
        self.assertEqual(P.extract_topic("Quando foi a Batalha de Lepanto?"), ("batalha de lepanto", "quando"))
        self.assertEqual(P.extract_topic("Quando terminou a Guerra do Paraguai?"), ("guerra do paraguai", "quando"))
        for q in ["Quando foi a última vez que choveu?", "Quando começou a chover?", "Quando começou a reunião?",
                  "Quando foi fundada a cidade de Curitiba?"]:
            self.assertIsNone(P.extract_topic(q), q)

    def test_not_general(self):
        for q in ["Que horas são?", "Que dia é hoje?", "O que tenho na agenda amanhã?", "Quais são as notícias de hoje?",
                  "Quem é o prefeito de Torgau?", "Quantos habitantes tem Torgau?", "Qual é a temperatura?",
                  "Em que cidade estamos?", "Que cidade fica aqui perto?", "Em que cidade fica a sua casa?",
                  "Qual é o seu nome?", "Quem é você?", "Qual é a senha do wifi?", "Quem vai ganhar a Copa?",
                  "Onde estão minhas chaves?", "Como se chama meu vizinho?", "Quem ganhou o jogo ontem?", "Toca uma rádio",
                  "Bom dia", "Obrigado"]:
            self.assertFalse(P.is_general(q), q)


class Step2RoutingTests(unittest.TestCase):
    """Phase 1 step 2 (2026-12-16): Portuguese task and radio questions."""

    def test_routes(self):
        cases = {"Que horas são?": ("time", 0), "Que dia é hoje?": ("date", 0), "Que dia é amanhã?": ("date", 1),
                 "O que tenho na agenda amanhã?": ("calendar", 1), "Quais são minhas reuniões hoje?": ("calendar", 0),
                 "Qual é o meu próximo compromisso?": ("next", 0), "Quais são as notícias de hoje?": ("news", 0),
                 "Notícias": ("news", 0), "Como está tudo?": ("status", 0)}
        for q, want in cases.items():
            self.assertEqual(P.task_route(q), want, q)

    def test_not_tasks(self):
        for q in ["O que são notícias falsas?", "Quem foi Pelé?", "Qual é a capital da Austrália?",
                  "Toca uma bossa nova", "Que temperatura está fazendo?"]:
            self.assertIsNone(P.task_route(q), q)

    def test_time_sentences(self):
        from datetime import datetime
        self.assertEqual(P.time_sentence(datetime(2026, 1, 1, 14, 30)), "São 14 horas e 30 minutos.")
        self.assertEqual(P.time_sentence(datetime(2026, 1, 1, 1, 5)), "É 1 hora e 5 minutos.")
        self.assertEqual(P.time_sentence(datetime(2026, 1, 1, 12, 0)), "É meio-dia.")
        self.assertEqual(P.time_sentence(datetime(2026, 1, 1, 0, 15)), "É meia-noite e 15 minutos.")
        self.assertEqual(P.time_sentence(datetime(2026, 1, 1, 9, 1)), "São 9 horas e 1 minuto.")

    def test_date_sentences(self):
        from datetime import date
        self.assertEqual(P.date_sentence(date(2026, 12, 16)), "Hoje é quarta-feira, 16 de dezembro.")
        self.assertEqual(P.date_sentence(date(2027, 1, 1), 1), "Amanhã é sexta-feira, 1º de janeiro.")

    def test_radio_queries(self):
        self.assertEqual(P.radio_query("Toca uma bossa nova, por favor."), ("play some bossa nova", "bossa nova"))
        self.assertEqual(P.radio_query("Toca música brasileira")[0], "play some brazilian music")
        self.assertEqual(P.radio_query("Quero ouvir música clássica")[0], "play some classical")
        self.assertEqual(P.radio_query("Liga o rádio")[0], "play some music")
        self.assertEqual(P.radio_query("Coloca a rádio Antena 1"), ("play the radio station antena 1", "antena 1"))
        self.assertEqual(P.radio_query("Toca a rádio de jazz")[0], "play some jazz")
        self.assertFalse(P.is_radio("Liga a luz"))
        self.assertTrue(P.is_radio("Põe uma estação de samba"))
        self.assertEqual(P.radio_query("Talky jazz.")[0], "play some jazz")
        self.assertTrue(P.is_radio("Talk Canções Brasileiras"))
        self.assertTrue(P.is_radio("Dock and bossa nova"))
        self.assertFalse(P.is_radio("Talk to me"))
        self.assertTrue(P.is_radio("Tóqui, jazz."))
        self.assertEqual(P.radio_query("Tóqui, jazz.")[0], "play some jazz")
        self.assertFalse(P.is_radio("Tóqui 10."))

    def test_radio_replies(self):
        self.assertEqual(P.radio_reply("Playing jazz.", "jazz"), "Tocando jazz.")
        self.assertEqual(P.radio_reply("Playing music.", ""), "Tocando música.")
        self.assertEqual(P.radio_reply("Playing music.", "rádio"), "Tocando música.")
        self.assertEqual(P.radio_reply("Playing jazz.", "rádio de jazz"), "Tocando jazz.")
        self.assertEqual(P.radio_reply("Playing Antena 1 S o Paulo SP ZYD823 94 7 MHz FM.", "",
                                       "Antena 1 São Paulo SP ZYD823 94,7 MHz FM"), "Tocando Antena 1 São Paulo SP.")
        self.assertEqual(P.station_name_pt("Ella Radio - Smooth Bossa Nova"), "Ella Radio")
        self.assertEqual(P.station_name_pt("Rádio Globo 98.1 FM"), "Rádio Globo")
        self.assertIsNone(P.station_name_pt("中国 50"))
        self.assertEqual(P.station_name_pt("Antena 1 São Paulo SP aac"), "Antena 1 São Paulo SP")
        self.assertEqual(P.station_name_pt("0R - MUSIC FOR SLEEP Sleep Relax Calm Me"), "Music For Sleep Relax Calm Me")
        self.assertEqual(P.station_name_pt("0R - PIANO JAZZ LOUNGE Jazz Piano Lounge"), "Piano Jazz Lounge")
        self.assertEqual(P.station_name_pt('0R - PIANO JAZZ LOUNGE || Jazz, Piano, Lounge, Smooth, Chill, Relax, Soft, Acoustic, Instrumental, Evening, Romantic, Background, Coffee, Mellow, Elegant'), "Piano Jazz Lounge")
        self.assertEqual(P.radio_reply("I could not find a station for xyz.", "xyz"), "Não encontrei uma estação para xyz.")
        self.assertEqual(P.radio_reply("I cannot reach the radio directory right now.", ""),
                         "Não consigo acessar o diretório de rádios agora.")

    def test_news(self):
        self.assertEqual(P.parse_translation("1. Um\n2. Dois\n", 2), ["Um", "Dois"])
        self.assertIsNone(P.parse_translation("Um\n", 2))
        self.assertIsNone(P.parse_translation("Chuva atinge 3 cidades", 1, ["Rain hits 4 cities"]))
        self.assertEqual(P.parse_translation("Chuva atinge 4 cidades", 1, ["Rain hits 4 cities"]), ["Chuva atinge 4 cidades"])
        t = P.news_pt(["One", "Two"], " from BBC News", 1, 12, ["Um", "Dois"])
        self.assertEqual(t, "Estas são as principais manchetes da BBC News, traduzidas do inglês. Primeira: Um. Segunda: Dois.")
        self.assertTrue(P.news_pt(["Q?"], "", 1, 12, ["O que significa?"]).endswith("Primeira: O que significa?"))
        t = P.news_pt(["One"], "", 20, 12, None)
        self.assertEqual(t, "Minhas notícias têm cerca de 20 horas. Estas são as principais manchetes, em inglês. Primeira: One.")

    def test_translation_names(self):
        common = {"rain", "police", "first", "man", "trump"}
        # the 2026-12-16 case: a name replaced with a title -> English is read, with the reason
        why = []
        self.assertIsNone(P.parse_translation("Secretário de cultura critica a BBC", 1,
                                              ["Culture Secretary Lisa Nandy criticises BBC"], why, common))
        self.assertEqual(why, ["name_missing(Lisa,Nandy)"])
        why = []
        self.assertIsNone(P.parse_translation("Secretária de cultura diz que a BBC precisa mudar", 1,
                                              ["Nandy says BBC must change"], why, common))
        self.assertEqual(why, ["name_missing(Nandy)"])
        # names kept, also with another spelling (Zelensky / Zelenski) or a possessive 's
        self.assertEqual(P.parse_translation("Nandy diz que a BBC precisa mudar", 1, ["Nandy says BBC must change"],
                                             None, common), ["Nandy diz que a BBC precisa mudar"])
        self.assertIsNotNone(P.parse_translation("Zelenski se reúne com Starmer em Londres", 1,
                                                 ["Zelensky meets Starmer in London"], None, common))
        self.assertIsNotNone(P.parse_translation("O plano de Reeves para o orçamento", 1,
                                                 ["Reeves's Budget plan"], None, common))
        # words a translation changes (countries, months, titles, acronyms) and common first words
        self.assertIsNotNone(P.parse_translation("Chuva forte atinge a Alemanha em dezembro", 1,
                                                 ["Rain hits Germany in December"], None, common))
        self.assertIsNotNone(P.parse_translation("Polícia do Reino Unido prende homem", 1,
                                                 ["Police in UK arrest man"], None, common))
        self.assertIsNotNone(P.parse_translation("Guerra na Ucrânia: o que sabemos", 1,
                                                 ["Ukraine war: What we know"], None, common | {"what"}))
        # without a word list the first word is not checked
        self.assertIsNotNone(P.parse_translation("Secretária diz que a BBC precisa mudar", 1,
                                                 ["Nandy says BBC must change"], None, set()))
        why = []
        self.assertIsNone(P.parse_translation("Um", 2, ["One", "Two"], why, common))
        self.assertEqual(why, ["line_count(1/2)"])

    def test_headline_names(self):
        common = {"rain", "flood", "i", "lost", "everything"}
        self.assertEqual(P.headline_names("'I lost everything' - Flood victims meet Prince William", common),
                         ["William"])
        self.assertEqual(P.headline_names("Jean-Paul Gaultier opens show in Paris", common),
                         ["Jean-Paul", "Gaultier", "Paris"])
        self.assertEqual(P.headline_names("NHS and US talks", common), [])

    def test_news_native_pt(self):
        t = P.news_native_pt(["'Vingadores: Doutor Destino': superprodução 'preguiçosa' agrada, diz crítica",
                              "Copo d'água custa R$ 5"], " from BBC News", 2, 12)
        self.assertEqual(t, "Estas são as principais manchetes da BBC News Brasil. Primeira: Vingadores: Doutor "
                            "Destino: superprodução preguiçosa agrada, diz crítica. Segunda: Copo d'água custa R$ 5.")
        self.assertTrue(P.news_native_pt(["Um"], "", 20, 12).startswith(
            "Minhas notícias têm cerca de 20 horas. Estas são as principais manchetes. Primeira: Um."))

    def test_news_native_pt_dw(self):
        self.assertEqual(P.news_native_pt(["Notícia"], " from DW", 1, 12),
                         "Estas são as principais manchetes da DW Brasil. Primeira: Notícia.")


class LanguageSwitchTests(unittest.TestCase):
    """Phase 2 (2026-12-17): "Let's speak Portuguese" / "Let's speak English"."""

    def test_to_portuguese(self):
        for q in ("Let's speak Portuguese.", "let's speak portuguese", "Lets speak Portuguese!", "Speak Portuguese.",
                  "Can we speak Portuguese?", "Could you speak Portuguese, please?", "Switch to Portuguese.",
                  "Hey Becky, let's talk in Portuguese.", "Portuguese please.", "In Portuguese, please.",
                  "Vamos falar português.", "Fala português comigo.", "Pode falar em português?", "Modo português",
                  "Let’s speak Brazilian Portuguese."):
            self.assertEqual(P.language_switch(q), "pt", q)

    def test_to_english(self):
        for q in ("Let's speak English.", "Speak English, please.", "Switch back to English.", "Vamos falar inglês.",
                  "Fala inglês.", "English please.", "Can you speak English again?"):
            self.assertEqual(P.language_switch(q), "en", q)

    def test_not_a_switch(self):
        for q in ("How do you say cat in Portuguese?", "Who speaks Portuguese?", "What is Portuguese?",
                  "Which countries speak Portuguese?", "Do you speak Portuguese well?", "Play some Portuguese music.",
                  "Translate hello into Portuguese.", "Qual é a língua oficial do Brasil?", "What time is it?",
                  "Is English hard to learn?", "Where is Portugal?", ""):
            self.assertIsNone(P.language_switch(q), q)


class QuestionTranslationTests(unittest.TestCase):
    def test_good(self):
        self.assertEqual(P.parse_question_translation("Qual é a capital da Austrália?", "What is the capital of Australia?"),
                         "Qual é a capital da Austrália?")
        self.assertEqual(P.parse_question_translation('"Quem é o prefeito de Recklinghausen?"',
                                                      "Who is the mayor of Recklinghausen?"),
                         "Quem é o prefeito de Recklinghausen?")

    def test_name_lost(self):
        why = []
        self.assertIsNone(P.parse_question_translation("Quem é o secretário de cultura?", "Who is Lisa Nandy?", why))
        self.assertTrue(why and why[0].startswith("name_missing"))

    def test_number_changed(self):
        why = []
        self.assertIsNone(P.parse_question_translation("Quanto é 27 vezes 15?", "What is 27 times 14?", why))
        self.assertEqual(why, ["numbers_differ"])

    def test_short_radio_command(self):
        self.assertEqual(P.parse_question_translation("Coloca bossa nova.", "Play some bossa nova."), "Coloca bossa nova.")

    def test_still_english_or_chatty(self):
        self.assertIsNone(P.parse_question_translation("What is the capital of Australia?",
                                                       "What is the capital of Australia?"))
        self.assertIsNone(P.parse_question_translation("Aqui está:\nQual é a capital da Austrália?",
                                                       "What is the capital of Australia?"))
        self.assertIsNone(P.parse_question_translation("", "What time is it?"))


class LeadingE(unittest.TestCase):
    def test_same_question_without_the_e(self):
        for q in ("qual é a teoria por trás da teoria de cordas?", "qual é a capital da França?", "por que o céu é azul?",
                  "quem é o prefeito de Leipzig?", "quantas pessoas moram em Berlim?", "em que ano caiu o Muro de Berlim?",
                  "o que é um buraco negro?", "que horas são?"):
            for lead in ("E ", "Mas ", "Becky, e "):
                for f in (P.norm, P.is_open, P.is_general, P.extract_topic, P.office_question, P.population_question,
                          P.task_route, P.is_sensor):
                    self.assertEqual(f(lead + q), f(q), (f.__name__, lead + q))

    def test_no_question_word_no_change(self):
        for q in ("e a argentina", "e da argentina", "e ele", "ou não"):
            self.assertEqual(P.norm(q), q)


if __name__ == "__main__":
    unittest.main()
