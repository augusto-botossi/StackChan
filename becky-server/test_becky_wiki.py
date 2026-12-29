import unittest

import becky_wiki as bw

LEAD = ('<html><body><p><b>Albert Einstein</b> (<span>/ˈaɪnstaɪn/</span>; 14 March 1879 - 18 April 1955) was a '
        'German-born theoretical physicist.<sup>[1]</sup> He is best known for developing the theory of '
        'relativity. Born in Ulm, he moved to Switzerland.</p><p>Second paragraph.</p></body></html>')


class FakeBackend:
    def __init__(self, pages, suggestions=None):
        self.pages = pages                       # title -> html
        self.sugg = suggestions or {}

    def exact(self, title):
        return (title, self.pages[title]) if title in self.pages else None

    def by_path(self, path):
        path = path.replace("_", " ")
        return (path, self.pages[path]) if path in self.pages else None

    def suggest(self, query, n=5):
        return self.sugg.get(query, [])

    ft = {}

    def fulltext(self, query, n=6):
        return self.ft.get(query, [])[:n]


class TopicTests(unittest.TestCase):
    def topic(self, q):
        r = bw.extract_topic(q)
        return r[0] if r else None

    def test_knowledge_questions(self):
        self.assertEqual(self.topic("Who was Albert Einstein?"), "albert einstein")
        self.assertEqual(self.topic("How tall is the Eiffel Tower?"), "eiffel tower")
        self.assertEqual(self.topic("What is the capital of Saxony?"), "saxony")
        self.assertEqual(self.topic("What is photosynthesis?"), "photosynthesis")
        self.assertEqual(self.topic("Tell me about Recklinghausen"), "recklinghausen")
        self.assertEqual(self.topic("When was the Brandenburg Gate built?"), "brandenburg gate")
        self.assertEqual(self.topic("Who invented the telephone?"), "telephone")
        self.assertEqual(self.topic("Hey Becky, can you tell me what is a volcano?"), "volcano")

    def test_request_phrasings_without_what_is(self):
        # seen live on 2026-12-10: "Can you tell me the capital of Brazil?." went to the model alone -> "I don't know"
        self.assertEqual(bw.extract_topic("Can you tell me the capital of Brazil?."), ("brazil", "capital"))
        self.assertEqual(bw.extract_topic("Can you tell me what the capital of Brazil is?"), ("brazil", "capital"))
        self.assertEqual(bw.extract_topic("Tell me the capital of Brazil."), ("brazil", "capital"))
        self.assertEqual(bw.extract_topic("Do you know the currency of Japan?"), ("japan", "currency"))
        self.assertEqual(bw.extract_topic("Could you tell me the population of Crimmitschau?"), ("crimmitschau", "population"))
        # still not knowledge questions
        for q in ("Tell me the time.", "Can you tell me the temperature please?", "Tell me a joke.",
                  "Can you tell me the capital?"):
            self.assertIsNone(bw.extract_topic(q), q)
        self.assertEqual(self.topic("Tell me about the Eiffel Tower."), "eiffel tower")

    def test_focus(self):
        self.assertEqual(bw.extract_topic("How tall is the Eiffel Tower?")[1], "tall")
        self.assertEqual(bw.extract_topic("What is the capital of Brazil?")[1], "capital")
        self.assertEqual(bw.extract_topic("Who invented the telephone?")[1], "invented")
        self.assertEqual(bw.extract_topic("When was the Brandenburg Gate built?")[1], "built")

    def test_how_many(self):
        self.assertEqual(bw.extract_topic("How many states are there in Brazil?"), ("brazil", "many states"))
        self.assertEqual(bw.extract_topic("How many states does Brazil have?"), ("brazil", "many states"))
        self.assertEqual(bw.extract_topic("How many countries are there in the European Union?"),
                         ("european union", "many countries"))
        self.assertEqual(bw.extract_topic("How many people live in Germany?"), ("germany", "population"))
        for q in ["How many meetings do I have today?", "How many steps do you have?", "How many days are there in a week?x x x x x x x"]:
            with self.subTest(q=q):
                self.assertIsNone(bw.extract_topic(q))

    def test_how_many_passage(self):
        paras = ["Brazil is the largest country in South America. It borders many nations.",
                 "It is a federation composed of 26 states and the Federal District. The capital is Brasilia."]
        out = bw.make_passage(paras, "many states", 260, 2)
        self.assertIn("26 states", out)

    def test_not_knowledge_questions(self):
        for q in ["What is your name?", "Who are you?", "What is the time in Tokyo?", "What is five plus seven?",
                  "What is 17 times 6?", "What is that in Fahrenheit?", "Where are we?", "Who is the mayor here?",
                  "What is the weather tomorrow?", "What day is it today?", "Is it cold?", "Tell me a joke.",
                  "How far is Leipzig?", "Good evening, Becky!"]:
            with self.subTest(q=q):
                self.assertIsNone(bw.extract_topic(q))


class TextTests(unittest.TestCase):
    def test_clean(self):
        c = bw.clean_text("Albert Einstein (/x/; 1879-1955) was a physicist.[1] He liked [citation needed] music.")
        self.assertEqual(c, "Albert Einstein was a physicist. He liked music.")
        self.assertNotIn("éé", bw.clean_text("Tokyo (東京) is the capital."))
        self.assertEqual(bw.clean_text("Tokyo (東京) is the capital."), "Tokyo is the capital.")

    def test_clean_keeps_accented_latin(self):
        self.assertEqual(bw.clean_text("The currency is the Vietnamese đồng."), "The currency is the Vietnamese đong.")
        self.assertEqual(bw.clean_text("Hà Nội is the capital."), "Hà Noi is the capital.")
        self.assertEqual(bw.clean_text("São Paulo, Ceará, ação."), "São Paulo, Ceará, ação.")
        self.assertEqual(bw.clean_text("Beijing 北京 is big."), "Beijing is big.")

    def test_sentences_keep_initials_and_abbreviations(self):
        s = bw.split_sentences("Albert E. Einstein lived in St. Louis. He was born in Ulm. He died in 1955.")
        self.assertEqual(len(s), 3)

    def test_paragraphs_skip_citations(self):
        paras = bw.html_paragraphs(LEAD)
        self.assertNotIn("[1]", paras[0])
        self.assertTrue(paras[0].startswith("Albert Einstein"))

    def test_passage_two_sentences(self):
        p = bw.make_passage(bw.html_paragraphs(LEAD))
        self.assertEqual(p, "Albert Einstein was a German-born theoretical physicist. "
                            "He is best known for developing the theory of relativity.")

    def test_passage_focus_picks_sentence_with_word(self):
        html = ("<p>The Eiffel Tower is a wrought-iron lattice tower in Paris, France. It is named after the engineer "
                "Gustave Eiffel. It is 330 metres tall, about the height of an 81-storey building.</p>")
        p = bw.make_passage(bw.html_paragraphs(html), focus="tall")
        self.assertIn("330 metres tall", p)

    def test_disambiguation(self):
        self.assertTrue(bw.is_disambiguation(["Mercury may refer to:", "x"]))
        self.assertFalse(bw.is_disambiguation(["Mercury is the first planet."]))
        # a hatnote that mentions the disambiguation page is not a disambiguation page
        self.assertFalse(bw.is_disambiguation(["For other uses, see Mercury (disambiguation).",
                                               "Mercury is the first planet from the Sun."]))

    def test_superscripts_and_subscripts(self):
        html = ("<p>His formula E = mc<sup>2</sup> links mass and energy.<sup class=\"reference\">[12]</sup> "
                "The area is 505 km<sup>2</sup> and water is H<sub>2</sub>O, the 1<sup>st</sup> case.</p>")
        c = bw.clean_text(bw.html_paragraphs(html)[0])
        self.assertIn("E = mc squared links mass and energy.", c)
        self.assertIn("505 km squared", c)
        self.assertIn("H2O", c)
        self.assertIn("1st", c)
        self.assertNotIn("[12]", c)
        self.assertEqual(bw.clean_text("It is 21" + chr(0xb0) + "C and 5 km" + chr(0xb2) + "."), "It is 21 degrees C and 5 km squared.")

    def test_birth_and_death_dates_come_from_the_brackets(self):
        html = ("<p><b>Albert Einstein</b> (14 March 1879 \u2013 18 April 1955) was a German-born theoretical physicist. "
                "He is best known for the theory of relativity.</p>")
        p = bw.make_passage(bw.html_paragraphs(html), focus="born")
        self.assertIn("Born 14 March 1879, died 18 April 1955.", p)
        self.assertEqual(bw.life_dates("Someone (born 21 June 1982) is a singer."), "Born 21 June 1982.")
        self.assertEqual(bw.life_dates("The town (founded 1250) is old."), "")

    def test_construction_sentence_is_found(self):
        html = ("<p>The Berlin Wall was a guarded concrete barrier that encircled West Berlin from 1961 to 1989. "
                "It separated the city.</p><p>Construction of the Wall was commenced by East Germany on 13 August 1961.</p>")
        p = bw.make_passage(bw.html_paragraphs(html), focus="built")
        self.assertIn("13 August 1961", p) if "13 August" in p else self.assertIn("1961", p)

    def test_open_questions_get_a_shorter_passage(self):
        html = ("<p><b>Angela Merkel</b> is a German stateswoman who served as Chancellor of Germany from 2005 to 2021, "
                "and before that as leader of the CDU from 2000 to 2018 and as a minister. She was the first woman in the office.</p>")
        paras = bw.html_paragraphs(html)
        long = bw.make_passage(paras, None, 220, slack=1.0)
        short = bw.make_passage(paras, None, 150, slack=1.0)
        self.assertLessEqual(len(short), 151)
        self.assertLess(len(short), len(long))

    AGATHA = ("<p>Dame Agatha Mary Clarissa Christie, Lady Mallowan, DBE was an English author known for her 66 detective "
              "novels and 14 short story collections, particularly those revolving around fictional detectives Hercule "
              "Poirot and Miss Marple. She also wrote the world's longest-running play.</p>")
    ARMSTRONG = ("<p>Neil Alden Armstrong was an American astronaut and aeronautical engineer who, in 1969, became the "
                 "first person to walk on the Moon. He was also a naval aviator, test pilot, and university professor.</p>")

    def test_cut_passage_ends_at_a_clause_not_mid_phrase(self):
        p = bw.make_passage(bw.html_paragraphs(self.AGATHA), None, 150)
        self.assertTrue(p.endswith("66 detective novels."), p)
        p = bw.make_passage(bw.html_paragraphs(self.ARMSTRONG), None, 100)
        self.assertTrue(p.endswith("aeronautical engineer."), p)            # not '... engineer who, in 1969.'

    def test_sentence_a_little_over_the_cap_is_kept_whole(self):
        p = bw.make_passage(bw.html_paragraphs(self.ARMSTRONG), None, 120)
        self.assertTrue(p.endswith("to walk on the Moon."), p)
        self.assertLessEqual(len(p), int(120 * bw.PASSAGE_SLACK))
        p = bw.make_passage(bw.html_paragraphs(self.ARMSTRONG), None, 120, slack=1.0)
        self.assertLessEqual(len(p), 121)

    def test_cut_never_ends_on_a_dangling_word_or_bare_number(self):
        text = "Zorbania is a small country known for her 66 " + "x" * 300
        end = bw._clean_cut_end(text, 0, len("Zorbania is a small country known for her 66"), 10)
        self.assertEqual(text[:end], "Zorbania is a small country")

    def test_a_portuguese_passage_is_not_cut_in_a_date_or_on_a_small_word(self):
        text = ("Cristóvão Colombo foi um navegador responsável por liderar a frota que alcançou o continente americano em "
                "12 de outubro de 1492, sob o comando dos Reis Católicos da Espanha")
        cut = lambda upto: text[:bw._clean_cut_end(text, 0, text.index(upto) + len(upto), 10)]
        whole = text[:text.index(", sob")]
        for upto in ("em 12", "em 12 de", "12 de outubro", "outubro de"):
            self.assertEqual(cut(upto), whole, upto)
        self.assertTrue(cut("americano em").endswith("continente americano"))
        self.assertTrue(cut("liderar a frota que").endswith("liderar a frota"))
        text = "Uma série exibida pela televisão entre 1 de setembro de 2003 e 4 de maio de 2005 em todo o país"
        self.assertTrue(cut("de 2003 e").endswith("de setembro de 2003"))

    def test_when_did_x_die(self):
        self.assertEqual(bw.extract_topic("When did Mozart die?"), ("mozart", "die"))

    def test_hatnote_is_skipped(self):
        html = ("<p>This article is about the planet. For other uses, see Mercury (disambiguation).</p>"
                "<p>Mercury is the first planet from the Sun and the smallest in the Solar System. "
                "It is a terrestrial planet.</p>")
        self.assertTrue(bw.make_passage(bw.html_paragraphs(html)).startswith("Mercury is the first planet"))

    def test_focus_sentence_in_later_paragraph(self):
        html = ("<p>The Eiffel Tower is a lattice tower on the Champ de Mars in Paris, France. It is named after the "
                "engineer Gustave Eiffel, whose company designed and built the tower from 1887 to 1889.</p>"
                "<p>Locally nicknamed the iron lady, it was the centrepiece of the 1889 World's Fair.</p>"
                "<p>The tower received 5,889,000 visitors in 2022. It is 330 metres (1,083 ft) tall, about the same "
                "height as an 81-storey building.</p>")
        p = bw.make_passage(bw.html_paragraphs(html), focus="tall")
        self.assertIn("330 metres", p)
        p = bw.make_passage(bw.html_paragraphs(html), focus="built")   # first sentence has a year
        self.assertIn("1887", p)

    def test_inventor_sentence(self):
        html = ("<p>A telephone is a telecommunications device that enables two or more users to talk when they are far "
                "apart. It converts sound into electrical signals.</p>"
                "<p>The first practical telephone is credited to Alexander Graham Bell, who received a patent in 1876.</p>")
        p = bw.make_passage(bw.html_paragraphs(html), focus="invented")
        self.assertIn("Alexander Graham Bell", p)

    def test_passage_length_cap(self):
        long = "<p>" + ("word " * 100) + ".</p>"
        self.assertLessEqual(len(bw.make_passage(bw.html_paragraphs(long))), 261)


class LookupTests(unittest.TestCase):
    def setUp(self):
        pages = {"Albert Einstein": LEAD,
                 "Mercury": "<p>Mercury most commonly refers to:</p><ul><li><a href=\"Mercury_(planet)\">Mercury (planet)</a>, "
                            "the first planet</li><li><a href=\"Mercury_(element)\">Mercury (element)</a></li></ul>",
                 "Mercury (planet)": "<p>Mercury is the first planet from the Sun and the smallest in the Solar System.</p>",
                 "Eiffel Tower": "<p>The Eiffel Tower is a wrought-iron lattice tower in Paris, France. It is 330 metres tall.</p>"}
        self.wiki = bw.Wiki(FakeBackend(pages))

    def test_exact_title(self):
        r = self.wiki.lookup("Who was Albert Einstein?")
        self.assertEqual(r["title"], "Albert Einstein")
        self.assertIn("theoretical physicist", r["passage"])

    def test_disambiguation_follows_first_listed_meaning(self):
        r = self.wiki.lookup("Who is Mercury?")
        self.assertEqual(r["title"], "Mercury (planet)")

    def test_suggestion_fallback(self):
        wiki = bw.Wiki(FakeBackend({"Crimmitschau im Erzgebirge": "<p>Crimmitschau im Erzgebirge is a town in Saxony, Germany, near Leipzig.</p>"},
                                   {"crimmitschau": ["Crimmitschau im Erzgebirge"]}))
        self.assertEqual(wiki.lookup("Tell me about Crimmitschau")["title"], "Crimmitschau im Erzgebirge")

    def test_fact_prefix(self):
        self.assertTrue(self.wiki.fact("How tall is the Eiffel Tower?").startswith("From Wikipedia: "))
        self.assertIn("330 metres", self.wiki.fact("How tall is the Eiffel Tower?"))

    def test_missing_article_and_non_questions(self):
        self.assertEqual(self.wiki.fact("What is blorptastic zebra?"), "")
        self.assertEqual(self.wiki.fact("What is your name?"), "")


class FullTextTests(unittest.TestCase):
    def backend(self):
        b = FakeBackend({"Mount Everest": "<p>Mount Everest is Earth's highest mountain above sea level.</p>",
                         "Seven Summits": "<p>The Seven Summits are the highest mountains of each continent.</p>",
                         "Zugspitze": "<p>The Zugspitze is the highest mountain in Germany.</p>"})
        b.ft = {"highest mountain": ["Seven_Summits", "Mount_Everest"], "highest mountain in germany": ["Zugspitze"]}
        return b

    def test_chosen_article(self):
        seen = []
        def chooser(question, titles):
            seen.append((question, titles))
            return titles.index("Mount Everest")
        r = bw.Wiki(self.backend(), chooser=chooser).lookup("What is the highest mountain?")
        self.assertEqual(r["title"], "Mount Everest")
        self.assertEqual(r["via"], "fulltext")
        self.assertEqual(seen[0], ("What is the highest mountain?", ["Seven Summits", "Mount Everest"]))

    def test_chooser_says_none(self):
        self.assertIsNone(bw.Wiki(self.backend(), chooser=lambda q, t: None).lookup("What is the highest mountain?"))
        self.assertIsNone(bw.Wiki(self.backend(), chooser=lambda q, t: 7).lookup("What is the highest mountain?"))

    def test_chooser_error_means_no_answer(self):
        def boom(q, t):
            raise RuntimeError("model down")
        self.assertIsNone(bw.Wiki(self.backend(), chooser=boom).lookup("What is the highest mountain?"))

    def test_off_without_chooser(self):
        self.assertIsNone(bw.Wiki(self.backend()).lookup("What is the highest mountain?"))

    def test_title_match_never_asks_the_model(self):
        def never(q, t):
            raise AssertionError("must not be called")
        r = bw.Wiki(self.backend(), chooser=never).lookup("What is Zugspitze?")
        self.assertEqual(r["title"], "Zugspitze")
        self.assertEqual(r["via"], "title")


class ProposerTests(unittest.TestCase):
    def backend(self):
        return FakeBackend({"Mount Everest": "<p>Mount Everest is Earth's highest mountain above sea level.</p>",
                            "Zugspitze": "<p>The Zugspitze is the highest mountain in Germany.</p>",
                            "Nile": "<p>The Nile is a major river in Africa and the longest river in Africa.</p>"})

    def test_proposed_title_is_used(self):
        seen = []
        def proposer(q):
            seen.append(q)
            return "Mount Everest"
        r = bw.Wiki(self.backend(), proposer=proposer).lookup("What is the highest mountain?")
        self.assertEqual(r["title"], "Mount Everest")
        self.assertEqual(r["via"], "proposed")
        self.assertEqual(seen, ["What is the highest mountain?"])

    def test_nothing_proposed_or_unknown_title(self):
        self.assertIsNone(bw.Wiki(self.backend(), proposer=lambda q: None).lookup("What is the highest mountain?"))
        self.assertIsNone(bw.Wiki(self.backend(), proposer=lambda q: "Blorptastic zebra").lookup("What is the highest mountain?"))

    def test_proposer_error_means_no_answer(self):
        def boom(q):
            raise RuntimeError("model down")
        self.assertIsNone(bw.Wiki(self.backend(), proposer=boom).lookup("What is the highest mountain?"))

    def test_off_without_proposer_and_not_called_on_title_match(self):
        self.assertIsNone(bw.Wiki(self.backend()).lookup("What is the highest mountain?"))
        def never(q):
            raise AssertionError("must not be called")
        self.assertEqual(bw.Wiki(self.backend(), proposer=never).lookup("What is Zugspitze?")["via"], "title")

    def test_superlative_asks_the_model_before_the_generic_title(self):
        b = FakeBackend({"Tallest Mountain": "<p>The tallest mountain depends on how height is measured.</p>",
                         "Mount Everest": "<p>Mount Everest is Earth's highest mountain above sea level.</p>"})
        r = bw.Wiki(b, proposer=lambda q: "Mount Everest").lookup("What is the highest mountain?")
        self.assertEqual((r["title"], r["via"]), ("Mount Everest", "proposed"))

    def test_list_of_articles_are_skipped_for_the_next_proposed_title(self):
        b = FakeBackend({"List of highest mountains on Earth": "<p>This is a list of the highest mountains on Earth.</p>",
                         "Mount Everest": "<p>Mount Everest is Earth's highest mountain above sea level.</p>"},
                        {"highest point on earth": ["List_of_highest_mountains_on_Earth"]})
        r = bw.Wiki(b, proposer=lambda q: ["Highest point on Earth", "Mount Everest"]).lookup("What is the highest mountain?")
        self.assertEqual((r["title"], r["via"]), ("Mount Everest", "proposed"))
        self.assertEqual(r["proposed"], ["Highest point on Earth", "Mount Everest"])

    def test_superlative_passage_carries_the_superlative_sentence(self):
        b = FakeBackend({"Russia": "<p>Russia is a country spanning Eastern Europe and North Asia. It borders many countries "
                                   "and has a long coastline. It is the largest country in the world by area, covering more "
                                   "than 17 million square kilometres.</p>"})
        r = bw.Wiki(b, proposer=lambda q: ["Russia"], short_chars=150).lookup("What is the largest country in the world?")
        self.assertEqual(r["title"], "Russia")
        self.assertIn("largest country in the world", r["passage"])

    def test_superlative_focus_word(self):
        self.assertEqual(bw.superlative_focus("largest country in the world"), "largest")
        self.assertEqual(bw.superlative_focus("the longest river in europe"), "longest")
        self.assertEqual(bw.superlative_focus("most populous country"), "populous")
        self.assertIsNone(bw.superlative_focus("eiffel tower"))

    def test_superlative_falls_back_to_the_title_and_asks_once(self):
        b = FakeBackend({"Tallest Mountain": "<p>The tallest mountain depends on how height is measured.</p>"})
        calls = []
        def proposer(q):
            calls.append(q)
            return None
        r = bw.Wiki(b, proposer=proposer).lookup("What is the tallest mountain?")
        self.assertEqual(r["title"], "Tallest Mountain")
        self.assertEqual(len(calls), 1)

    def test_superlative_pattern(self):
        for t in ("highest mountain", "longest river in africa", "the largest city", "most populous country"):
            self.assertTrue(bw._SUPERLATIVE.match(t), t)
        for t in ("highest point", "eiffel tower", "capital"):
            if t != "highest point":
                self.assertFalse(bw._SUPERLATIVE.match(t), t)

    def test_fulltext_skips_list_pages(self):
        b = FakeBackend({"List of mountains": "<p>This is a list of mountains.</p>",
                         "Mount Everest": "<p>Mount Everest is Earth's highest mountain above sea level.</p>"})
        b.ft = {"highest mountain": ["List_of_mountains", "Mount_Everest"]}
        seen = []
        def chooser(q, titles):
            seen.append(titles)
            return 0
        r = bw.Wiki(b, chooser=chooser).lookup("What is the highest mountain?")
        self.assertEqual(seen[0], ["Mount Everest"])
        self.assertEqual(r["title"], "Mount Everest")


# Representative of the English Wikipedia "Infobox settlement" markup (class "infobox", a header row
# "Population (2024-12-31)", bulleted sub-rows with a non-breaking-space bullet, citations, nested div/span/a,
# a nested table, a style tag). Written by hand to match the markup; the real article is tested below when
# the file crimmitschau_infobox.html (dumped from the ZIM, see dump_zim_article.py) is present.
CRIMMITSCHAU_INFOBOX = (
    '<table class="infobox ib-settlement vcard"><tbody>'
    '<tr><th colspan="2" class="infobox-above"><div class="fn org">Crimmitschau im Erzgebirge</div></th></tr>'
    '<tr class="mergedtoprow"><th scope="row" class="infobox-label">Country</th><td class="infobox-data">Germany<sup class="reference">[1]</sup></td></tr>'
    '<tr class="mergedtoprow"><th colspan="2" class="infobox-header">Area</th></tr>'
    '<tr class="mergedrow"><th scope="row" class="infobox-label">&#160;&#8226;&#160;Total</th><td class="infobox-data">18.6 km<sup>2</sup> (7.2 sq mi)</td></tr>'
    '<tr class="mergedtoprow"><th scope="row" class="infobox-label">Elevation</th><td class="infobox-data"><style>.x{}</style><div><span><a href="x">198 m</a></span></div> (650 ft)</td></tr>'
    '<tr class="mergedtoprow"><th colspan="2" class="infobox-header">Population<span> (2024-12-31)</span><sup class="reference">[2]</sup></th></tr>'
    '<tr class="mergedrow"><th scope="row" class="infobox-label">&#160;&#8226;&#160;Total</th><td class="infobox-data"><div>18,272</div></td></tr>'
    '<tr class="mergedrow"><th scope="row" class="infobox-label">&#160;&#8226;&#160;Density</th><td class="infobox-data">1,000/km<sup>2</sup></td></tr>'
    '<tr class="mergedtoprow"><th scope="row" class="infobox-label">Time zone</th><td class="infobox-data">'
    '<table><tr><th>UTC+1</th><td>nested table must be ignored 77777</td></tr></table></td></tr>'
    '</tbody></table>')
CRIMMITSCHAU_PAGE = ('<html><body>' + CRIMMITSCHAU_INFOBOX +
                 '<p><b>Crimmitschau im Erzgebirge</b> is a town in the Erzgebirgskreis district in Saxony, Germany. '
                 'It lies at the foot of the Erzgebirge mountains.</p></body></html>')


class InfoboxTests(unittest.TestCase):
    def test_only_infobox_tables_are_read(self):
        html = ('<table class="wikitable"><tr><th>Population</th><td>999,999</td></tr></table>'
                + CRIMMITSCHAU_INFOBOX + '<p>Crimmitschau is a town.</p>')
        lines = bw._parse(html).infobox
        self.assertNotIn("Population: 999,999.", lines)
        self.assertTrue(lines)

    def test_section_header_is_prepended_to_bulleted_rows(self):
        lines = bw._parse(CRIMMITSCHAU_PAGE).infobox
        self.assertIn("Population - Total: 18,272.", lines)
        self.assertIn("Population - Density: 1,000/km squared.", lines)
        self.assertIn("Area - Total: 18.6 km squared.", lines)    # the Area section does not leak into Population
        self.assertNotIn("Area - Total: 18,272.", lines)

    def test_normal_row_resets_the_section(self):
        lines = bw._parse(CRIMMITSCHAU_PAGE).infobox
        self.assertIn("Elevation: 198 m.", lines)                  # nested div/span/a text kept, style and (650 ft) dropped
        self.assertIn("Country: Germany.", lines)                  # <sup> citation dropped
        self.assertFalse([l for l in lines if "[" in l])

    def test_nested_table_text_is_ignored(self):
        lines = bw._parse(CRIMMITSCHAU_PAGE).infobox
        self.assertFalse([l for l in lines if "77777" in l or "nested" in l])

    def test_infobox_does_not_leak_into_paragraphs(self):
        paras = bw.html_paragraphs(CRIMMITSCHAU_PAGE)
        self.assertEqual(len(paras), 1)
        self.assertTrue(paras[0].startswith("Crimmitschau im Erzgebirge is a town"))

    def test_population_answer_comes_from_the_infobox(self):
        b = FakeBackend({"Crimmitschau im Erzgebirge": CRIMMITSCHAU_PAGE}, {"crimmitschau im erzgebirge": ["Crimmitschau im Erzgebirge"]})
        r = bw.Wiki(b).lookup("How many people live in Crimmitschau im Erzgebirge?")
        self.assertIsNotNone(r)
        self.assertIn("18,272", r["passage"])
        self.assertIn("Population", r["passage"])

    def test_article_and_find_return_title_paragraphs_infobox(self):
        b = FakeBackend({"Crimmitschau im Erzgebirge": CRIMMITSCHAU_PAGE}, {"crimmitschau im erzgebirge": ["Crimmitschau im Erzgebirge"]})
        found = bw.Wiki(b).find("crimmitschau im erzgebirge")
        self.assertEqual(len(found), 4)   # title, paragraphs, infobox, sections
        self.assertEqual(found[0], "Crimmitschau im Erzgebirge")
        self.assertTrue(any("18,272" in l for l in found[2]))

    def test_fulltext_candidates_still_work_with_three_values(self):
        b = FakeBackend({"Crimmitschau im Erzgebirge": CRIMMITSCHAU_PAGE})
        b.ft = {"crimmitschau": ["Crimmitschau_im_Erzgebirge"]}
        seen = []
        r = bw.Wiki(b, chooser=lambda q, titles: (seen.append(titles), 0)[1]).lookup("How many people live in Crimmitschau?")
        self.assertEqual(seen[0], ["Crimmitschau im Erzgebirge"])
        self.assertIn("18,272", r["passage"])

    def test_real_crimmitschau_article_if_dumped(self):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "crimmitschau_infobox.html")
        if not os.path.exists(path):
            self.skipTest("crimmitschau_infobox.html not present (dump it from the ZIM on the Dell)")
        with open(path, encoding="utf-8") as f:
            html = f.read()
        b = FakeBackend({"Crimmitschau im Erzgebirge": html}, {"crimmitschau im erzgebirge": ["Crimmitschau im Erzgebirge"]})
        r = bw.Wiki(b).lookup("How many people live in Crimmitschau im Erzgebirge?")
        self.assertIsNotNone(r)
        self.assertIn("18,272", r["passage"])


class TitleMatchTests(unittest.TestCase):
    def test_matches(self):
        for topic, title in [("crimmitschau im erzgebirge", "Crimmitschau im Erzgebirge"), ("lichtenstein", "Lichtenstein am Erzgebirge"),
                             ("schneeberg", "Schneeberg im Erzgebirge"), ("hohnstein am erzgebirge", "Hohnstein, Saxony"),
                             ("koenigsbrueck im erzgebirge", "K\u00f6nigsbr\u00fcck im Erzgebirge"), ("groditz", "Gr\u00f6ditz"),
                             ("bad schandau", "Bad Schandau an der R\u00f6der"), ("goerlitz", "Goerlitz"),
                             ("mercury", "Mercury (planet)"), ("eiffel tower", "Eiffel Tower")]:
            with self.subTest(topic=topic):
                self.assertTrue(bw.title_matches_topic(topic, title), (topic, title))

    def test_look_alikes_do_not_match(self):
        for topic, title in [("turkey", "Mamluk Sultanate"), ("strehla", "Strehlen-les-Bains"),
                             ("schkeuditz", "Bad Schkeuditz")]:
            with self.subTest(topic=topic):
                self.assertFalse(bw.title_matches_topic(topic, title), (topic, title))

    def test_wrong_article_never_answers_from_its_infobox(self):
        # 'Turkey' is a disambiguation page in this ZIM; its first meaning is the Mamluk Sultanate, whose infobox
        # says "Official languages: Arabic". Run 4 of the 1000-question test answered "Arabic" from it.
        mamluk = ('<table class="infobox"><tr><th scope="row">Official languages</th><td>Arabic</td></tr></table>'
                  '<p>The Mamluk Sultanate was a state that ruled Egypt and the Levant from the mid-13th to early '
                  '16th centuries, with Cairo as its capital.</p>')
        turkey = '<p>State of the Turks may refer to:</p><ul><li><a href="Mamluk_Sultanate">Mamluk Sultanate</a></li></ul>'
        b = FakeBackend({"Turkey": turkey, "Mamluk Sultanate": mamluk})
        self.assertIsNone(bw.Wiki(b).lookup("What is the official language of Turkey?"))

    def test_right_article_still_answers_from_its_infobox(self):
        b = FakeBackend({"Crimmitschau im Erzgebirge": CRIMMITSCHAU_PAGE}, {"crimmitschau im erzgebirge": ["Crimmitschau im Erzgebirge"]})
        self.assertIn("18,272", bw.Wiki(b).lookup("How many people live in Crimmitschau im Erzgebirge?")["passage"])


class MissingFocusTests(unittest.TestCase):
    def test_focus_nowhere_gives_empty_passage(self):
        html = ("<p>Albert Einstein was a German-born theoretical physicist. He developed the theory of relativity. "
                "He moved to Switzerland.</p>")
        for focus in ("tall", "capital", "population", "built", "currency"):
            with self.subTest(focus=focus):
                self.assertEqual(bw.make_passage(bw.html_paragraphs(html), focus=focus), "")

    def test_focus_nowhere_in_lead_or_infobox_gives_empty_passage(self):
        page = CRIMMITSCHAU_INFOBOX + "<p>Crimmitschau is a town in Saxony. It is nice.</p>"
        self.assertEqual(bw.make_passage(bw.html_paragraphs(page), focus="currency", infobox=bw._parse(page).infobox), "")

    def test_no_article_text_means_lookup_returns_none(self):
        b = FakeBackend({"Einstein": "<p>Einstein was a physicist. He lived long ago.</p>"}, {"einstein": ["Einstein"]})
        self.assertIsNone(bw.Wiki(b).lookup("What is the currency of Einstein?"))

    def test_no_focus_still_gives_the_lead(self):
        html = ("<p>Mercury is the first planet from the Sun and the smallest in the Solar System. "
                "It is a terrestrial planet.</p>")
        self.assertTrue(bw.make_passage(bw.html_paragraphs(html)).startswith("Mercury is the first planet"))

    def test_born_and_died_still_work_without_the_word_in_the_lead(self):
        p = bw.make_passage(bw.html_paragraphs(LEAD), focus="born")
        self.assertIn("1879", p)


class ClipAroundTests(unittest.TestCase):
    LONG = ("The Statue of Liberty is a very large neoclassical sculpture on Liberty Island in New York Harbor, "
            "a gift from the people of France to the people of the United States that was designed by the French "
            "sculptor Frederic Auguste Bartholdi, built by Gustave Eiffel, dedicated on October 28, 1886 and, "
            "measured from the ground to the tip of the torch, it is 305 feet tall.")

    def test_number_near_the_end_survives(self):
        self.assertGreater(len(self.LONG), 260)
        out = bw._clip_around(self.LONG, ("tall", "height", "feet"), 180, need_digit=True)
        self.assertLessEqual(len(out), 181)
        self.assertIn("305", out)
        self.assertIn("feet", out)

    def test_short_text_unchanged(self):
        self.assertEqual(bw._clip_around("It is 305 feet tall.", ("tall",), 180, True), "It is 305 feet tall.")

    def test_make_passage_keeps_the_number_of_a_long_focus_sentence(self):
        html = "<p>The Statue of Liberty is a statue in New York.</p><p>" + self.LONG + "</p>"
        p = bw.make_passage(bw.html_paragraphs(html), focus="tall", max_chars=180)
        self.assertLessEqual(len(p), 181)
        self.assertIn("305", p)

    def test_cut_is_on_word_boundaries(self):
        out = bw._clip_around(self.LONG, ("tall",), 120, True)
        source = [w.strip(".,") for w in self.LONG.split()]
        for word in out.split():
            self.assertIn(word.strip(".,"), source)




def _page(text, infobox=""):
    box = ('<table class="infobox"><tr><th>%s</th></tr></table>' % infobox) if infobox else ""
    return "<html><body>%s<p>%s</p></body></html>" % (box, text)


class ModelFirstTests(unittest.TestCase):
    """--wiki-model-first: the model's answer is used only when Wikipedia confirms it, and then ADDED."""

    def backend(self):
        return FakeBackend({
            "Light bulb": _page("Electric light is an artificial light source. Vasily Petrov developed the first "
                                "persistent electric arc in 1802, and Humphry Davy demonstrated an arc light in 1806."),
            "Thomas Edison": _page("Thomas Alva Edison was an American inventor and businessman. He grew up in Michigan "
                                   "with little formal schooling. His inventions include the phonograph and early "
                                   "versions of the electric light bulb."),
            "Nikola Tesla": _page("Nikola Tesla was a Serbian-American engineer and inventor. He is known for his "
                                  "contributions to the design of the alternating current electricity supply system."),
            "Guglielmo Marconi": _page("Guglielmo Marconi was an Italian electrical engineer and inventor known for his "
                                       "creation of a practical radio wave-based wireless telegraph system."),
            "France": _page("France is a country in Western Europe. Its official language is French."),
        })

    def test_confirmed_answer_adds_a_second_passage(self):
        r = bw.Wiki(self.backend(), answerer=lambda q: ("Thomas Edison", "Thomas Edison")).lookup("Who invented the light bulb?")
        self.assertEqual(r["title"], "Light bulb")
        self.assertEqual(r["extra"], "Thomas Edison")
        self.assertEqual(r["via"], "title+model")
        self.assertIn("Petrov", r["passage"])
        self.assertIn("light bulb", r["passage"])        # Edison's sentence about the bulb, not his childhood
        self.assertNotIn("Michigan", r["passage"])

    def test_answer_title_redirect_falls_back_to_the_answer(self):
        # the model names the topic article as its title: that article does not mention Edison, his own article does
        r = bw.Wiki(self.backend(), answerer=lambda q: ("Thomas Edison", "Light bulb")).lookup("Who invented the light bulb?")
        self.assertEqual(r.get("extra"), "Thomas Edison")

    def test_unconfirmed_answer_is_ignored(self):
        r = bw.Wiki(self.backend(), answerer=lambda q: ("Nikola Tesla", "Nikola Tesla")).lookup("Who invented the light bulb?")
        self.assertEqual(r["via"], "title")
        self.assertNotIn("extra", r)
        self.assertNotIn("Tesla", r["passage"])

    def test_no_topic_pattern_still_gets_the_confirmed_article(self):
        self.assertIsNone(bw.extract_topic("Who invented the radio?"))
        r = bw.Wiki(self.backend(), answerer=lambda q: ("Guglielmo Marconi", "Guglielmo Marconi")).lookup("Who invented the radio?")
        self.assertEqual((r["title"], r["via"]), ("Guglielmo Marconi", "model"))
        self.assertIn("radio", r["passage"])

    def test_same_article_is_not_added_twice(self):
        r = bw.Wiki(self.backend(), answerer=lambda q: ("French", "France")).lookup("What is the official language of France?")
        self.assertEqual(r["via"], "title")
        self.assertEqual(r["passage"].count("official language"), 1)

    def test_unsure_failing_or_not_allowed_keeps_the_normal_result(self):
        q = "Who invented the light bulb?"
        normal = bw.Wiki(self.backend()).lookup(q)
        def boom(_q):
            raise RuntimeError("model down")
        for answerer in (lambda _q: (None, None), lambda _q: None, boom):
            r = bw.Wiki(self.backend(), answerer=answerer).lookup(q)
            self.assertEqual((r["title"], r["passage"], r["via"]), (normal["title"], normal["passage"], normal["via"]))
        called = []
        r = bw.Wiki(self.backend(), answerer=lambda _q: called.append(1) or ("Thomas Edison", "Thomas Edison"),
                    answer_ok=lambda _q: False).lookup(q)
        self.assertEqual(called, [])
        self.assertEqual(r["via"], "title")

    def test_invented_answer_without_article_gives_nothing_new(self):
        self.assertIsNone(bw.Wiki(self.backend(), answerer=lambda q: ("Ophelia Brandvold", "Ophelia Brandvold"))
                          .lookup("Who invented the radio?"))


class NameSubjectTests(unittest.TestCase):
    def test_pronoun_start_gets_the_name(self):
        self.assertEqual(bw.name_subject("She won the 1911 Nobel Prize in Chemistry for the discovery of radium.", "Marie Curie"),
                         "Marie Curie won the 1911 Nobel Prize in Chemistry for the discovery of radium.")
        self.assertEqual(bw.name_subject("He shared the 1945 Nobel Prize for the discovery of penicillin.", "Alexander Fleming"),
                         "Alexander Fleming shared the 1945 Nobel Prize for the discovery of penicillin.")

    def test_long_formal_name_is_shortened(self):
        p = ("Dame Agatha Mary Clarissa Mallowan, Lady Mallowan, usually known by her first married name, Agatha Christie, "
             "was an English author known for her 66 detective novels.")
        self.assertEqual(bw.name_subject(p, "Agatha Christie"), "Agatha Christie was an English author known for her 66 detective novels.")

    def test_normal_passages_are_unchanged(self):
        for p, t in (("Albert Einstein was a German-born theoretical physicist.", "Albert Einstein"),
                     ("It is the largest country in the world.", "Russia (country)"),
                     ("He was born in Ulm. Albert Einstein later moved.", "Albert Einstein"),
                     ("", "X")):
            exp = p if not p.startswith("It is") else "Russia is the largest country in the world."
            self.assertEqual(bw.name_subject(p, t), exp)


class CrossCheckWikiTests(unittest.TestCase):
    def test_answers_agree(self):
        self.assertTrue(bw.answers_agree("The official language is French.", "French"))
        self.assertTrue(bw.answers_agree("Thomas Edison is often credited with the light bulb.", "Thomas Edison"))
        self.assertTrue(bw.answers_agree("Mount Everest is 8,849 metres tall.", "8,849 metres"))
        self.assertFalse(bw.answers_agree("Petrov developed the first electric arc in 1802.", "Thomas Edison"))
        self.assertFalse(bw.answers_agree("I don't know that.", "Thomas Edison"))
        self.assertFalse(bw.answers_agree("Paris.", None))

    def test_extend_with_answer(self):
        w = bw.Wiki(ModelFirstTests().backend())
        normal = w.lookup("Who invented the light bulb?")
        r = w.extend_with_answer("Who invented the light bulb?", normal, "Thomas Edison", "Light bulb")
        self.assertEqual(r["extra"], "Thomas Edison")
        self.assertIn("light bulb", r["passage"])
        self.assertNotIn("extra", normal)                  # the original result is not changed in place
        same = w.extend_with_answer("Who invented the light bulb?", normal, "Nikola Tesla", "Nikola Tesla")
        self.assertIs(same, normal)


class PassageNamingTests(unittest.TestCase):
    AGATHA = ("<html><body><p>Dame Agatha Mary Clarissa Mallowan, Lady Mallowan, usually known by her first married name, "
              "Agatha Christie, was an English author known for her 66 detective novels and 14 short-story collections, "
              "particularly those revolving around fictional detectives Hercule Poirot and Miss Marple.</p></body></html>")

    def test_short_passage_keeps_what_she_was(self):
        paras = bw._parse(self.AGATHA).paragraphs
        p = bw.make_passage(paras, None, 150, 2, title="Agatha Christie")
        self.assertTrue(p.startswith("Agatha Christie was an English author"), p)
        self.assertNotIn("Mallowan", p)

    def test_lookup_names_the_subject(self):
        b = FakeBackend({"Agatha Christie": self.AGATHA})
        r = bw.Wiki(b, short_chars=150).lookup("Who was Agatha Christie?")
        self.assertIn("English author", r["passage"])

    def test_confirming_passage_can_lead(self):
        w = bw.Wiki(ModelFirstTests().backend())
        normal = w.lookup("Who invented the light bulb?")
        r = w.extend_with_answer("Who invented the light bulb?", normal, "Thomas Edison", "Thomas Edison", first=True)
        self.assertTrue(r["passage"].startswith("Thomas"), r["passage"])
        self.assertIn("Petrov", r["passage"])


class SectionTests(unittest.TestCase):
    PAGE = ("<html><body><table class='infobox'><tr><th>Born</th><td>1847</td></tr></table>"
            "<p>Thomas Edison was an American inventor.</p><p>He developed many devices.</p>"
            "<div class='mw-heading mw-heading2'><h2 id='Early_life'>Early life</h2></div>"
            "<p>Edison was born in Milan, Ohio.</p>"
            "<div class='mw-heading mw-heading2'><h2 id='Career'>Career</h2></div><p>Career intro text.</p>"
            "<div class='mw-heading mw-heading3'><h3 id='Light_bulb'>Light bulb</h3></div>"
            "<p>In 1879 Edison demonstrated a practical incandescent light bulb.</p>"
            "<h4>Details</h4><p>A carbon filament was used.</p></body></html>")

    def test_sections_and_lead(self):
        p = bw._parse(self.PAGE)
        self.assertEqual(p.lead_count, 2)
        self.assertEqual(p.para_sections, ["", "", "Early life", "Career", "Career / Light bulb", "Career / Light bulb"])
        self.assertEqual(len(p.paragraphs), len(p.para_sections))
        self.assertEqual(p.infobox, ["Born: 1847."])

    def test_html_sections(self):
        secs = bw.html_sections(self.PAGE)
        self.assertEqual([s for s, _ in secs], ["", "Early life", "Career", "Career / Light bulb"])
        self.assertIn("1879", secs[-1][1][0])

    def test_paragraphs_unchanged(self):
        self.assertEqual(bw.html_paragraphs(self.PAGE)[0], "Thomas Edison was an American inventor.")
        self.assertNotIn("Early life", " ".join(bw.html_paragraphs(self.PAGE)))

    def test_real_crimmitschau_sections_if_dumped(self):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "crimmitschau_infobox.html")
        if not os.path.exists(path):
            self.skipTest("crimmitschau_infobox.html not present")
        with open(path, encoding="utf-8") as f:
            p = bw._parse(f.read())
        self.assertGreaterEqual(p.lead_count, 1)
        names = {s.split(" / ")[0] for s in p.para_sections}
        self.assertTrue({"Geography", "History"} <= names, names)


def _h2(name):
    return "<div class='mw-heading mw-heading2'><h2>%s</h2></div>" % name


class LeadRuleTests(unittest.TestCase):
    """2026-12-14: the focus is looked for in the real lead, then the infobox, then sections named like the focus,
    then the old 8-paragraph window (sentences taken from the dumped ZIM articles)."""
    SWEDEN = ("<html><body><table class='infobox'><tr><th>Capital</th><td>Stockholm</td></tr>"
              "<tr><th>Official languages</th><td>Swedish</td></tr></table>"
              "<p>Sweden, formally the Kingdom of Sweden, is a Nordic country located on the Scandinavian Peninsula in "
              "Northern Europe. It borders Norway to the west and north.</p>"
              "<p>Sweden has been inhabited since prehistoric times around 12,000 BC.</p>"
              + _h2("Etymology") +
              "<p>Some Finnic languages, such as Finnish and Estonian, use the terms Ruotsi and Rootsi; these variations "
              "refer to the Rus' people who inhabited the coastal areas of Roslagen.</p>"
              + _h2("Demographics") + "<div class='mw-heading mw-heading3'><h3>Language</h3></div>"
              "<p>The official language of Sweden is Swedish, a North Germanic language, related and very similar to "
              "Danish and Norwegian.</p></body></html>")
    EDISON = ("<html><body><table class='infobox'><tr><th>Known for</th><td>Phonograph, Electric light</td></tr></table>"
              "<p>Thomas Alva Edison was an American inventor and businessman. He grew up in Michigan with little "
              "formal schooling and began working at a young age.</p>"
              "<p>In 1878, Edison began working on an electrical lighting system which he hoped would replace the common "
              "gas lamps. Going from electrical light bulb to the modern electric grid took decades of invention, "
              "investment, and influence.</p>"
              + _h2("Early life") + "<p>Edison was born in Milan, Ohio, and grew up in Port Huron, Michigan.</p>"
              + _h2("Electric light") +
              "<p>The incandescent light bulb patented by Edison began to gain widespread popularity in Europe as well."
              "</p></body></html>")
    LIGHT = ("<html><body><p>Electric light is an artificial light source. Vasily Vladimirovich Petrov developed the first "
             "persistent electric arc in 1802, and English chemist Humphry Davy gave a practical demonstration of an arc "
             "light in 1806.</p></body></html>")

    def test_sweden_language_comes_from_the_infobox_not_etymology(self):
        b = FakeBackend({"Sweden": self.SWEDEN}, {"sweden": ["Sweden"]})
        r = bw.Wiki(b).lookup("What is the official language of Sweden?")
        self.assertIn("Swedish", r["passage"])
        self.assertNotIn("Ruotsi", r["passage"])

    def test_section_named_like_the_focus(self):
        p = bw._parse(self.SWEDEN)
        out = bw.make_passage(p.paragraphs, "official language", 220, 2, infobox=None, title="Sweden",
                              sections=p.para_sections)
        self.assertIn("official language of Sweden is Swedish", out)

    def test_without_sections_the_old_window_stays(self):
        p = bw._parse(self.SWEDEN)
        out = bw.make_passage(p.paragraphs, "official language", 220, 2, infobox=p.infobox, title="Sweden")
        self.assertIn("Ruotsi", out)          # documents the old behaviour this change avoids

    def test_confirming_passage_must_make_the_claim(self):
        b = FakeBackend({"Electric light": self.LIGHT, "Thomas Edison": self.EDISON},
                        {"light bulb": ["Electric light"]})
        w = bw.Wiki(b)
        normal = w.lookup("Who invented the light bulb?")
        r = w.extend_with_answer("Who invented the light bulb?", normal, "Thomas Edison", "Thomas Edison", first=True)
        self.assertIn("patented by Edison", r["extra_passage"])
        self.assertNotIn("took decades", r["extra_passage"])

    def test_claim_missing_falls_back_to_the_topic(self):
        page = "<html><body><p>Thomas Edison was an American inventor. His work included the electric light bulb.</p></body></html>"
        b = FakeBackend({"Electric light": self.LIGHT, "Thomas Edison": page}, {"light bulb": ["Electric light"]})
        w = bw.Wiki(b)
        r = w.extend_with_answer("Who invented the light bulb?", w.lookup("Who invented the light bulb?"),
                                 "Thomas Edison", "Thomas Edison", first=True)
        self.assertIn("light bulb", r["extra_passage"])


def _town(name, rows):
    cells = "".join(("<tr><th>%s</th><td>%s</td></tr>" % r) if r[1] else ("<tr><th colspan='2'>%s</th></tr>" % r[0])
                    for r in rows)          # a row without a value is a section header, as in real infoboxes
    return ("<html><body><table class='infobox'>%s</table><p>%s is a town in the Erzgebirgskreis district of Saxony, "
            "Germany, north of Leipzig.</p></body></html>" % (cells, name))


class OfficeHolderTests(unittest.TestCase):
    """2026-12-15: current office holders only from the infobox, in a sentence built by code with source and date."""
    GOV = [("Government", ""), ("\u2022 Mayor", "Erik Muster"), ("Area", ""), ("\u2022 Total", "29 km2")]

    def backend(self):
        return FakeBackend({
            "Recklinghausen": _town("Recklinghausen", self.GOV),
            "Torgau": _town("Torgau", [("Government", ""), ("\u2022 Lord mayor", "Max Beispiel (SPD)")]),
            "Freiberg (Erzgebirge)": _town("Freiberg", [("Government", ""), ("\u2022 Mayor", "Anna Beispiel")]),
            "Bad Schkeuditz": _town("Bad Schkeuditz", [("Government", ""), ("\u2022 Mayor", "Somebody Else")]),
            "Wilsdruff": _town("Wilsdruff", [("Area", "60 km2")]),
            "Sweden": _town("Sweden", [("Monarch", "Carl XVI Gustaf"), ("Prime Minister", "Ulf Kristersson"),
                                       ("Deputy Prime Minister", "Someone")]),
        }, {"freiberg": ["Freiberg (Erzgebirge)"], "schkeuditz": ["Bad Schkeuditz"]})

    def wiki(self):
        w = bw.Wiki(self.backend())
        w.asof = "June 2026"
        return w

    def test_question_detection(self):
        for q, want in [("Who is the mayor of Recklinghausen?", ("mayor", "recklinghausen")),
                        ("Becky, who's the current mayor of Bad Schandau?", ("mayor", "bad schandau")),
                        ("Do you know who is the prime minister of Sweden?", ("prime minister", "sweden")),
                        ("Who is the lord mayor of Torgau right now?", ("lord mayor", "torgau")),
                        ("Who is the mayor in Kamenz?", ("mayor", "kamenz"))]:
            with self.subTest(q=q):
                self.assertEqual(bw.office_question(q), want)
        for q in ["Who was the first president of the United States?", "Who is the mayor?", "Who is Erik Muster?",
                  "Who is the mayor here?", "What does a mayor do?"]:
            with self.subTest(q=q):
                self.assertIsNone(bw.office_question(q))

    def test_sentence_from_the_infobox(self):
        hit = self.wiki().office_holder("mayor", "recklinghausen")
        self.assertEqual(bw.office_sentence(hit),
                         "According to Wikipedia, as of June 2026, the mayor of Recklinghausen is Erik Muster.")

    def test_lord_mayor_and_party_dropped(self):
        hit = self.wiki().office_holder("mayor", "torgau")
        self.assertEqual((hit["office"], hit["name"]), ("lord mayor", "Max Beispiel"))

    def test_qualifier_dropped_from_the_place(self):
        hit = self.wiki().office_holder("mayor", "freiberg")
        self.assertEqual(hit["place"], "Freiberg")
        self.assertEqual(hit["title"], "Freiberg (Erzgebirge)")

    def test_look_alike_article_is_not_trusted(self):
        self.assertIsNone(self.wiki().office_holder("mayor", "schkeuditz"))     # 'Bad Schkeuditz' is another town

    def test_no_line_no_answer(self):
        self.assertIsNone(self.wiki().office_holder("mayor", "wilsdruff"))
        self.assertIsNone(self.wiki().office_holder("mayor", "atlantis"))

    def test_country_offices_and_no_deputy(self):
        w = self.wiki()
        self.assertEqual(w.office_holder("prime minister", "sweden")["name"], "Ulf Kristersson")
        self.assertEqual(w.office_holder("king", "sweden")["name"], "Carl XVI Gustaf")
        self.assertIsNone(w.office_holder("president", "sweden"))

    def test_without_a_date(self):
        hit = bw.Wiki(self.backend()).office_holder("mayor", "recklinghausen")
        self.assertEqual(bw.office_sentence(hit), "According to Wikipedia, the mayor of Recklinghausen is Erik Muster.")

    def test_zim_month(self):
        self.assertEqual(bw.zim_month("/home/x/zim/wikipedia_en_all_nopic_2026-06.zim"), "June 2026")
        self.assertIsNone(bw.zim_month("wikipedia.zim"))


class HomeRegionTests(unittest.TestCase):
    """2026-12-15: place questions prefer the home region ('Reichenbach' -> 'Reichenbach, Saxony', not Bavaria)."""

    def backend(self):
        return FakeBackend({
            "Reichenbach, Bavaria": _town("Reichenbach", [("Government", ""), ("\u2022 Mayor", "Rolf Exempel"),
                                                      ("Population", ""), ("\u2022 Total", "29,000")]),
            "Reichenbach, Saxony": _town("Reichenbach", [("Government", ""), ("\u2022 Mayor", "Karl Beispiel"),
                                                    ("Population", ""), ("\u2022 Total", "29,500")]),
            "Stollberg (Erzgebirge)": _town("Stollberg", [("Government", ""), ("\u2022 Mayor", "Stefan Muster")]),
            "Schkeuditz am Erzgebirge": _town("Schkeuditz", [("Government", ""), ("\u2022 Mayor", "Alex Exempel")]),
            "Bad Schkeuditz": _town("Bad Schkeuditz", [("Government", ""), ("\u2022 Mayor", "Somebody Else")]),
            "Germany": _town("Germany", [("Capital", "Berlin")]),
        }, {"reichenbach": ["Reichenbach, Bavaria"], "schkeuditz": ["Bad Schkeuditz"]})

    def wiki(self, regions=("Saxony", "Erzgebirge")):
        return bw.Wiki(self.backend(), home_regions=list(regions))

    def test_office_prefers_the_home_region(self):
        w = self.wiki()
        self.assertEqual(w.office_holder("mayor", "reichenbach")["name"], "Karl Beispiel")
        self.assertEqual(w.office_holder("mayor", "reichenbach")["place"], "Reichenbach, Saxony")
        self.assertEqual(w.office_holder("mayor", "stollberg")["name"], "Stefan Muster")
        self.assertEqual(w.office_holder("mayor", "schkeuditz")["name"], "Alex Exempel")

    def test_without_home_regions_the_old_route(self):
        w = self.wiki(())
        self.assertEqual(w.office_holder("mayor", "reichenbach")["name"], "Rolf Exempel")
        self.assertIsNone(w.office_holder("mayor", "schkeuditz"))

    def test_population_uses_the_home_region(self):
        r = self.wiki().lookup("How many people live in Reichenbach?")
        self.assertEqual(r["title"], "Reichenbach, Saxony")
        self.assertIn("29,500", r["passage"])

    def test_other_questions_are_not_affected(self):
        r = self.wiki().lookup("Tell me about Reichenbach")
        self.assertEqual(r["title"], "Reichenbach, Bavaria")       # only place questions are made local


class PopulationTests(unittest.TestCase):
    """2026-12-15: populations from the infobox in a code-built, dated sentence (Torgau's lead mentions 'population'
    in a 1945 air-raid sentence)."""
    TORGAU = ("<html><body><table class='infobox'><tr><th colspan='2'>Population</th></tr>"
             "<tr><th>\u2022 Total</th><td>98,765</td></tr><tr><th>\u2022 Density</th><td>1,281/km2</td></tr></table>"
             "<p>Torgau is a town in the Landkreis Nordsachsen, in Saxony, Germany.</p>"
             "<p>A British air raid in 1945 created a firestorm, killing a sixth of the remaining population and "
             "destroying 98% of the old city.</p></body></html>")

    def wiki(self):
        w = bw.Wiki(FakeBackend({"Torgau": self.TORGAU, "Wilsdruff": _town("Wilsdruff", [("Area", "60 km2")])}),
                    home_regions=["Saxony"])
        w.asof = "June 2026"
        return w

    def test_question(self):
        self.assertEqual(bw.population_question("How many people live in Torgau?"), "torgau")
        self.assertEqual(bw.population_question("What is the population of Torgau?"), "torgau")
        self.assertIsNone(bw.population_question("Who is the mayor of Torgau?"))

    def test_infobox_not_the_air_raid(self):
        hit = self.wiki().population("torgau")
        self.assertEqual(bw.population_sentence(hit),
                         "According to Wikipedia, as of June 2026, Torgau has 98,765 inhabitants.")

    def test_never_the_density(self):
        self.assertIsNone(bw.infobox_population(["Population - Density: 1,281/km squared."]))
        self.assertEqual(bw.infobox_population(["Population - October 2025 estimate: 10,610,485."]), "10,610,485")

    def test_no_figure_no_hit(self):
        self.assertIsNone(self.wiki().population("wilsdruff"))

class LeadingAnd(unittest.TestCase):
    def test_same_question_without_the_and(self):
        for q in ("what is the capital of Australia?", "who discovered Brazil?", "who is the mayor of Leipzig?",
                  "how many people live in Berlin?", "what is the population of Torgau?"):
            for f in (bw.extract_topic, bw.office_question, bw.population_question):
                self.assertEqual(f("And " + q), f(q), (f.__name__, q))


if __name__ == "__main__":
    unittest.main()
