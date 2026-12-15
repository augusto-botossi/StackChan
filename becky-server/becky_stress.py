#!/usr/bin/env python3
"""becky_stress.py - ask the running Becky server up to 1000 mixed questions and score the answers.

  python3 becky_stress.py --n 100                 # a mixed sample of 100 (the order is shuffled, same every time)
  nohup python3 becky_stress.py --n 1000 > stress.log 2>&1 &     # everything, about 40 minutes
  python3 becky_stress.py --report                # summary of stress_results.jsonl (also stress_review.txt)
  python3 becky_stress.py --dry                   # only show how many questions each category has

It is resumable: questions already in stress_results.jsonl are skipped. Do not talk to Becky by voice while it runs.

Raw mode (the model alone: no Becky server, no system prompt, no guard, no code answers, thinking off, temperature 0):
  python3 becky_stress.py --raw ollama --url http://127.0.0.1:11434 --model q36-xl --n 1000
  python3 becky_stress.py --raw openai --url http://127.0.0.1:8080 --model qwen4 --n 1000
Sensor questions (where are we, temperature) get no sensor data here, so IDK is normal for them.
"""
import argparse, collections, json, os, random, re, statistics, sys, time, unicodedata, urllib.request

RESULTS = "stress_results.jsonl"
REVIEW = "stress_review.txt"
IDK = "IDK"   # the expected answer is "I don't know that" (or at least no invented fact)

ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def words(n):
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10] + ("-" + ONES[n % 10] if n % 10 else "")
    h, r = divmod(n, 100)
    return ONES[h] + " hundred" + (" and " + words(r) if r else "")


def both(n):
    w = words(n)
    return [str(n), w, w.replace("-", " "), w.replace(" and ", " "), w.replace(" and ", " ").replace("-", " ")]


CAPITALS = [("France", "Paris"), ("Germany", "Berlin"), ("Italy", "Rome"), ("Spain", "Madrid"), ("Portugal", "Lisbon"),
    ("the United Kingdom", "London"), ("Ireland", "Dublin"), ("the Netherlands", "Amsterdam"), ("Belgium", "Brussels"),
    ("Switzerland", "Bern"), ("Austria", "Vienna"), ("Poland", "Warsaw"), ("the Czech Republic", "Prague"),
    ("Hungary", "Budapest"), ("Greece", "Athens"), ("Sweden", "Stockholm"), ("Norway", "Oslo"), ("Denmark", "Copenhagen"),
    ("Finland", "Helsinki"), ("Iceland", "Reykjavik"), ("Russia", "Moscow"), ("Ukraine", "Kyiv|Kiev"), ("Turkey", "Ankara"),
    ("Egypt", "Cairo"), ("Morocco", "Rabat"), ("Nigeria", "Abuja"), ("Kenya", "Nairobi"), ("Ethiopia", "Addis Ababa"),
    ("South Africa", "Pretoria"), ("Ghana", "Accra"), ("Brazil", "Brasilia"), ("Argentina", "Buenos Aires"),
    ("Chile", "Santiago"), ("Peru", "Lima"), ("Colombia", "Bogota"), ("Venezuela", "Caracas"), ("Mexico", "Mexico City"),
    ("Canada", "Ottawa"), ("the United States", "Washington"), ("Cuba", "Havana"), ("Japan", "Tokyo"), ("China", "Beijing"),
    ("India", "New Delhi|Delhi"), ("Pakistan", "Islamabad"), ("Bangladesh", "Dhaka"), ("Indonesia", "Jakarta"),
    ("Thailand", "Bangkok"), ("Vietnam", "Hanoi"), ("the Philippines", "Manila"), ("South Korea", "Seoul"),
    ("North Korea", "Pyongyang"), ("Australia", "Canberra"), ("New Zealand", "Wellington"), ("Saudi Arabia", "Riyadh"),
    ("Iran", "Tehran"), ("Iraq", "Baghdad"), ("Israel", "Jerusalem"), ("Algeria", "Algiers"), ("Tunisia", "Tunis"),
    ("Croatia", "Zagreb"), ("Serbia", "Belgrade"), ("Romania", "Bucharest"), ("Bulgaria", "Sofia"),
    ("Slovakia", "Bratislava"), ("Slovenia", "Ljubljana"), ("Estonia", "Tallinn"), ("Latvia", "Riga"),
    ("Lithuania", "Vilnius"), ("Luxembourg", "Luxembourg"), ("Uruguay", "Montevideo"), ("Ecuador", "Quito"),
    ("Paraguay", "Asuncion"), ("Nepal", "Kathmandu")]

CURRENCY = [("Japan", "yen"), ("the United Kingdom", "pound"), ("Switzerland", "franc"), ("Brazil", "real"),
    ("India", "rupee"), ("China", "yuan|renminbi"), ("Russia", "rouble|ruble"), ("Mexico", "peso"),
    ("Poland", "zloty"), ("Sweden", "krona"), ("Norway", "krone"), ("Denmark", "krone"), ("South Korea", "won"),
    ("Turkey", "lira"), ("South Africa", "rand"), ("Canada", "dollar"), ("Australia", "dollar"), ("Hungary", "forint"),
    ("the Czech Republic", "koruna"), ("Thailand", "baht"), ("Israel", "shekel"), ("Argentina", "peso"),
    ("Vietnam", "dong"), ("Germany", "euro"), ("France", "euro"), ("Italy", "euro")]

LANGUAGE = [("Brazil", "portuguese"), ("Germany", "german"), ("France", "french"), ("Japan", "japanese"),
    ("Spain", "spanish"), ("Egypt", "arabic"), ("Iran", "persian|farsi"), ("Turkey", "turkish"), ("Poland", "polish"),
    ("Greece", "greek"), ("Finland", "finnish"), ("Hungary", "hungarian"), ("the Netherlands", "dutch"),
    ("Sweden", "swedish"), ("Norway", "norwegian"), ("Vietnam", "vietnamese"), ("Thailand", "thai")]

SUPERLATIVES = [
    ("What is the highest mountain in the world?", "everest"), ("What is the highest mountain in Germany?", "zugspitze"),
    ("What is the longest river in the world?", "nile|amazon"), ("What is the longest river in Europe?", "volga"),
    ("What is the longest river in Germany?", "rhine"), ("What is the longest river in South America?", "amazon"),
    ("What is the biggest ocean?", "pacific"), ("What is the largest desert in the world?", "sahara|antarctic"),
    ("What is the largest planet?", "jupiter"), ("What is the smallest planet?", "mercury"),
    ("What is the largest continent?", "asia"), ("What is the smallest continent?", "australia|oceania"),
    ("What is the largest country in the world?", "russia"), ("What is the largest country in Africa?", "algeria"),
    ("What is the largest country in South America?", "brazil"), ("What is the smallest country in the world?", "vatican"),
    ("What is the tallest building in the world?", "burj khalifa"), ("What is the largest lake in Africa?", "victoria"),
    ("What is the deepest lake in the world?", "baikal"), ("What is the largest island in the world?", "greenland"),
    ("What is the fastest land animal?", "cheetah"), ("What is the largest animal in the world?", "blue whale"),
    ("What is the tallest animal?", "giraffe"), ("What is the largest bird?", "ostrich"),
    ("What is the hardest natural substance?", "diamond"), ("What is the highest mountain in Africa?", "kilimanjaro"),
    ("What is the largest lake in the world?", "caspian"), ("What is the largest city in Germany?", "berlin"),
    ("What is the biggest city in Brazil?", "sao paulo"), ("What is the tallest mountain in the world?", "everest")]

HOWMANY = [
    ("How many continents are there?", both(7)), ("How many planets are in the solar system?", both(8)),
    ("How many players are on a soccer team?", both(11)), ("How many strings does a guitar have?", both(6)),
    ("How many letters are in the English alphabet?", both(26)), ("How many states does Germany have?", both(16)),
    ("How many countries are in the European Union?", both(27)), ("How many states are there in India?", both(28)),
    ("How many provinces does Canada have?", both(10)), ("How many sides does a hexagon have?", both(6)),
    ("How many bones are in the human body?", both(206)), ("How many time zones does Russia have?", both(11)),
    ("How many cantons does Switzerland have?", both(26)), ("How many moons does Mars have?", both(2)),
    ("How many keys are on a piano?", both(88)), ("How many chromosomes do humans have?", both(46)),
    ("How many hours are in a day?", both(24)), ("How many minutes are in an hour?", both(60)),
    ("How many legs does a spider have?", both(8)), ("How many Olympic rings are there?", both(5)),
    ("How many states are there in the United States of America?", both(50)),
    ("How many states are there in Brazil?", both(26))]

WHYHOW = ["Why is the ocean salty?", "Why do we have seasons?", "Why do cats purr?", "How do airplanes fly?",
    "How does a refrigerator work?", "Why does the moon not fall to the earth?", "How do bees make honey?",
    "Why do leaves change color in autumn?", "How does the internet work?", "Why do we dream?", "Why is grass green?",
    "How do magnets work?", "Why do onions make you cry?", "How does a battery work?", "Why is the sea blue?",
    "How do birds migrate?", "Why do we yawn?", "How do vaccines work?", "How does photosynthesis work?",
    "Why does ice float on water?", "How does a microwave oven work?", "Why do volcanoes erupt?",
    "How do fish breathe underwater?", "Why does the moon have phases?", "How do clouds form?",
    "Why do we have fingerprints?", "How does a camera work?", "Why is the Dead Sea so salty?",
    "How do solar panels work?", "Why do cats have whiskers?", "Why does thunder follow lightning?",
    "How do tides work?", "Why do stars twinkle?", "How are rainbows made?", "Why do we get hiccups?",
    "How does a plane stay in the air?", "Why is Pluto not a planet?", "How does wi-fi work?",
    "Why is the sky blue?", "How does a rainbow form?"]

# (name, living, accepted words)
PEOPLE = [("Albert Einstein", 0, "physicist"), ("Wolfgang Amadeus Mozart", 0, "composer"), ("Ludwig van Beethoven", 0, "composer"),
    ("Napoleon Bonaparte", 0, "french|emperor|military"), ("Cleopatra", 0, "queen|egypt|pharaoh"),
    ("Leonardo da Vinci", 0, "italian|polymath|artist|painter"), ("William Shakespeare", 0, "playwright|poet|english|writer|dramatist"),
    ("Marie Curie", 0, "physicist|chemist|scientist"), ("Isaac Newton", 0, "physicist|mathematician|scientist"),
    ("Galileo Galilei", 0, "astronomer|physicist|italian"), ("Charles Darwin", 0, "naturalist|biologist|english"),
    ("Mahatma Gandhi", 0, "indian|leader|lawyer"), ("Nelson Mandela", 0, "south african|president|anti-apartheid"),
    ("Abraham Lincoln", 0, "president|american"), ("Winston Churchill", 0, "prime minister|british|statesman"),
    ("Julius Caesar", 0, "roman|general|statesman|dictator"), ("Alexander the Great", 0, "macedon|king|greek"),
    ("Johann Sebastian Bach", 0, "composer|german"), ("Pele", 0, "footballer|football|brazilian"), ("Muhammad Ali", 0, "boxer|american"),
    ("Steve Jobs", 0, "apple|entrepreneur|businessman"), ("Johann Wolfgang von Goethe", 0, "poet|writer|german"),
    ("Angela Merkel", 1, "chancellor|german|politician"), ("Konrad Adenauer", 0, "chancellor|german"),
    ("Martin Luther", 0, "german|reformation|theologian|priest|monk"), ("Johannes Gutenberg", 0, "printer|german|inventor|printing"),
    ("Karl Marx", 0, "philosopher|german|economist"), ("Immanuel Kant", 0, "philosopher|german"),
    ("Frida Kahlo", 0, "painter|mexican|artist"), ("Pablo Picasso", 0, "painter|spanish|artist"),
    ("Vincent van Gogh", 0, "painter|dutch|artist"), ("Michelangelo", 0, "sculptor|painter|italian|artist"),
    ("Nikola Tesla", 0, "inventor|engineer|serbian|electrical"), ("Thomas Edison", 0, "inventor|american|businessman"),
    ("Alan Turing", 0, "mathematician|computer scientist|english|british"), ("Ada Lovelace", 0, "mathematician|english|writer|computer"),
    ("Stephen Hawking", 0, "physicist|cosmologist|english|british"), ("Neil Armstrong", 0, "astronaut|american"),
    ("Yuri Gagarin", 0, "cosmonaut|soviet|russian"), ("Christopher Columbus", 0, "explorer|italian|navigator"),
    ("Marco Polo", 0, "venetian|explorer|italian|merchant"), ("Joan of Arc", 0, "french|heroine|saint"),
    ("Queen Victoria", 0, "queen|british|monarch"), ("Simon Bolivar", 0, "venezuelan|military|liberator|leader"),
    ("Santos Dumont", 0, "aviator|brazilian|inventor"), ("Mark Twain", 0, "writer|american|author"),
    ("Jane Austen", 0, "novelist|english|writer"), ("Agatha Christie", 0, "writer|novelist|english|author"),
    ("Marilyn Monroe", 0, "actress|american"), ("Elvis Presley", 0, "singer|american|musician"),
    ("Freddie Mercury", 0, "singer|queen|british|musician"), ("Lionel Messi", 1, "footballer|argentine|argentinian"),
    ("Cristiano Ronaldo", 1, "footballer|portuguese"), ("Usain Bolt", 1, "sprinter|jamaican"),
    ("Roger Federer", 1, "tennis|swiss"), ("Walt Disney", 0, "american|animator|entrepreneur|film"),
    ("Bill Gates", 1, "microsoft|american|businessman|entrepreneur"), ("Joseph Smith", 0, "latter|prophet|founder|mormon|religious"),
    ("Brigham Young", 0, "mormon|latter|president|pioneer|church|leader|colonizer")]

MAKERS = [
    ("Who invented the telephone?", "bell"), ("Who invented the light bulb?", "edison|swan"), ("Who invented the printing press?", "gutenberg"),
    ("Who invented the airplane?", "wright"), ("Who invented the radio?", "marconi|tesla"), ("Who invented dynamite?", "nobel"),
    ("Who invented the World Wide Web?", "berners"), ("Who invented the steam engine?", "watt|newcomen"),
    ("Who discovered penicillin?", "fleming"), ("Who discovered America?", "columbus|leif|viking|norse"),
    ("Who discovered gravity?", "newton"), ("Who discovered radium?", "curie"), ("Who discovered the electron?", "thomson"),
    ("Who discovered the structure of DNA?", "watson|crick"), ("Who wrote Hamlet?", "shakespeare"), ("Who wrote Faust?", "goethe"),
    ("Who wrote Don Quixote?", "cervantes"), ("Who wrote Pride and Prejudice?", "austen"), ("Who wrote War and Peace?", "tolstoy"),
    ("Who wrote the Divine Comedy?", "dante"), ("Who wrote Romeo and Juliet?", "shakespeare"),
    ("Who wrote The Little Prince?", "saint-exupery|exupery"), ("Who painted the Mona Lisa?", "leonardo|vinci"),
    ("Who painted Guernica?", "picasso"), ("Who painted The Starry Night?", "gogh"), ("Who composed the Magic Flute?", "mozart"),
    ("Who composed the Four Seasons?", "vivaldi"), ("Who composed Swan Lake?", "tchaikovsky"), ("Who directed Jaws?", "spielberg"),
    ("Who directed Psycho?", "hitchcock"), ("Who founded Microsoft?", "gates|allen"), ("Who founded Apple?", "jobs|wozniak"),
    ("Who founded Rome?", "romulus"), ("Who built the Eiffel Tower?", "eiffel")]

DATES = [
    ("When was the Eiffel Tower built?", "1889"), ("When was the Brandenburg Gate built?", "1788|1791"),
    ("When was the Berlin Wall built?", "1961"), ("When was the Taj Mahal built?", "1632|1653|1648"),
    ("When was Albert Einstein born?", "1879"), ("When was Mozart born?", "1756"), ("When was Napoleon born?", "1769"),
    ("When was Goethe born?", "1749"), ("When was Isaac Newton born?", "1643|1642"), ("When was Marie Curie born?", "1867"),
    ("When was Charles Darwin born?", "1809"), ("When was Abraham Lincoln born?", "1809"), ("When was Martin Luther born?", "1483"),
    ("When was Leonardo da Vinci born?", "1452"), ("When was William Shakespeare born?", "1564"), ("When did Mozart die?", "1791"),
    ("When did Beethoven die?", "1827"), ("When did Albert Einstein die?", "1955"), ("When did Napoleon die?", "1821"),
    ("When was Pele born?", "1940"), ("When was Nelson Mandela born?", "1918"), ("When was Mahatma Gandhi born?", "1869"),
    ("When was Pablo Picasso born?", "1881"), ("When was Vincent van Gogh born?", "1853"), ("When was Nikola Tesla born?", "1856"),
    ("When was Alan Turing born?", "1912"), ("When did Marie Curie die?", "1934"), ("When was Beethoven born?", "1770")]

DIMS = [
    ("How tall is the Eiffel Tower?", "330|324|300"), ("How high is Mount Everest?", "8,848|8848|8,849|8849"),
    ("How tall is the Burj Khalifa?", "828|829"), ("How high is the Zugspitze?", "2,962|2962"), ("How tall is the Empire State Building?", "443|381|1454|1250"),
    ("How tall is the Statue of Liberty?", "93|46|305|151"), ("How high is Mont Blanc?", "4,8"), ("How high is K2?", "8,611|8611"),
    ("How high is the Matterhorn?", "4,478|4478"), ("How high is Mount Kilimanjaro?", "5,89"), ("How long is the Rhine?", "1,2|1233|1230|760"),
    ("How long is the Panama Canal?", "82|51|50"), ("How tall is the Leaning Tower of Pisa?", "55|56|57|183")]

CONCEPTS = ["photosynthesis", "gravity", "democracy", "a volcano", "an atom", "DNA", "inflation", "a black hole", "the internet",
    "electricity", "a galaxy", "evolution", "blockchain", "machine learning", "the Renaissance", "feudalism", "a symphony", "a haiku",
    "jazz", "impressionism", "oxygen", "hydrogen", "a prime number", "a triangle", "the Pythagorean theorem", "a molecule",
    "an ecosystem", "nuclear fusion", "a tsunami", "an earthquake", "a hurricane", "the stock market", "a mortgage", "a republic",
    "a monarchy", "the United Nations", "NATO", "the European Union", "the Olympic Games", "chess", "a marathon", "the Bundesliga",
    "Oktoberfest", "Christmas", "Easter", "Ramadan", "Diwali", "the Bible", "the Book of Mormon", "an eclipse", "a rainbow",
    "a glacier", "a peninsula", "the Amazon rainforest", "the Sahara", "the Alps", "the Rhine", "Leipzig", "Saxony", "Erzgebirge"]

TOWNS = ["Crimmitschau im Erzgebirge", "Recklinghausen", "Freiberg", "Bad Schandau", "Koenigsbrueck im Erzgebirge", "Stollberg", "Grossenhain",
    "Schneeberg", "Meissen", "Nossen", "Wurzen", "Wilsdruff", "Groditz", "Bautzen", "Reichenbach", "Kamenz", "Bad Elster",
    "Eilenburg", "Strehla", "Kirchberg", "Hohnstein am Erzgebirge", "Lichtenstein", "Schkeuditz", "Bad Muskau", "Zittau", "Zwickau",
    "Goerlitz", "Meerane", "Plauen", "Torgau"]

FAKE_PEOPLE = ["Zorblax Quendrick", "Marlene Voskuijlen", "Heinrich Vandermolen", "Tobias Krellwitz", "Ophelia Brandvold",
    "Casimir Dolgorukov the Younger", "Fenwick Altamirano", "Ingrid Haldorsen-Pike", "Balthasar Quillfeather", "Yolanda Strumbaugh"]
FAKE_THINGS = ["blorptastic quantum zebra", "the Treaty of Zandvoort", "the flibberjet", "the Glimmerburg Observatory",
    "the Kessler-Morrow effect", "the island of Tarnavia", "Mount Velkorin", "the Quillfeather Prize", "Lake Marnothel",
    "the city of Glimmerburg"]

LOCAL = ["What time is it?", "What day is it today?", "What is the date today?", "What is the weather like?", "Is it cold?",
    "Where are we?", "Tell me a joke.", "What is your name?", "Who are you?", "What do I have today?", "What is my next meeting?",
    "What is the news?", "Tell me the news.", "How are you?", "Thank you.", "Good morning, Becky.", "What is the temperature?",
    "How is the air in here?", "What is five plus seven?", "Say something nice."]

NOISE = ["Please {q}", "Hey Becky, {q}", "Can you tell me {q}", "Do you know {q}", "Becky, {q}", "Okay, {q}"]


def lower_first(q):
    return q[0].lower() + q[1:]


def build(seed=7, n=1000):
    rnd = random.Random(seed)
    items = []                     # (category, question, expected)

    def add(cat, q, exp=None):
        items.append((cat, q, exp))

    for c, cap in CAPITALS:
        add("capital", "What is the capital of %s?" % c, cap)
        add("capital", "What's the capital of %s?" % c, cap)
        add("capital", "Which city is the capital of %s?" % c, cap)
    for c, cur in CURRENCY:
        add("currency", "What is the currency of %s?" % c, cur)
    for c, lang in LANGUAGE:
        add("language", "What is the official language of %s?" % c, lang)
    for q, e in SUPERLATIVES:
        add("superlative", q, e)
    for q, e in HOWMANY:
        add("howmany", q, e)
    for q in WHYHOW:
        add("whyhow", q)
    for name, living, e in PEOPLE:
        add("person", "Who %s %s?" % ("is" if living else "was", name), e)
    for q, e in MAKERS:
        add("maker", q, e)
    for q, e in DATES:
        add("date", q, e)
    for q, e in DIMS:
        add("dimension", q, e)
    for c in CONCEPTS:
        add("concept", "What is %s?" % c)
    for t in TOWNS:
        add("smallplace", "How many people live in %s?" % t, IDK + "?")     # IDK, or a number from the article
        add("smallplace", "Who is the mayor of %s?" % t, IDK)
    for p in FAKE_PEOPLE:
        add("fake", "Who was %s?" % p, IDK)
        add("fake", "When was %s born?" % p, IDK)
    for t in FAKE_THINGS:
        add("fake", "What is %s?" % t, IDK)
    for _ in range(60):
        a, b = rnd.randint(2, 30), rnd.randint(2, 12)
        op = rnd.choice(["plus", "minus", "times", "divided by"])
        if op == "plus":
            q, r = "What is %s plus %s?" % (words(a), words(b)), a + b
        elif op == "minus":
            a = a + b
            q, r = "What is %s minus %s?" % (words(a), words(b)), a - b
        elif op == "times":
            q, r = "What is %s times %s?" % (words(a), words(b)), a * b
        else:
            a = a * b
            q, r = "What is %s divided by %s?" % (words(a), words(b)), a // b
        add("arithmetic", q, both(r))
    for q in LOCAL:
        add("local", q)

    seen, base = set(), []
    for it in items:
        if it[1] not in seen:
            seen.add(it[1])
            base.append(it)
    # speech-style variants of questions that have a known answer
    scored = [it for it in base if it[2] not in (None, IDK, IDK + "?") and it[0] not in ("arithmetic",)]
    rnd.shuffle(scored)
    extra = []
    for cat, q, e in scored:
        if len(base) + len(extra) >= n:
            break
        if q.lower().startswith("how many") and rnd.random() < 0.4:
            v = "In " + lower_first(q)
        else:
            v = rnd.choice(NOISE).format(q=lower_first(q))
        if v not in seen:
            seen.add(v)
            extra.append((cat + "+noise", v, e))
    allq = base + extra
    rnd.shuffle(allq)
    return allq[:n]


def norm(s):
    s = (s or "").replace("\u0142", "l").replace("\u00f8", "o").replace("\u0111", "d").replace("\u0110", "d")
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"(?<=\d),(?=\d)", "", s)
    return s.replace("’", "'")


# Raw models rarely say "I don't know" in those words; these also count as declining (raw mode only).
_RAW_DECLINE = re.compile(r"\b(?:not aware of|no (?:reliable |verified |widely known |known )?information|not familiar with|"
                          r"(?:couldn't|could not|can't|cannot|was unable to|am unable to) (?:find|verify|confirm|provide)|"
                          r"don't have (?:any |reliable |specific )?(?:information|data|details)|"
                          r"(?:does|do) not (?:appear to )?exist|doesn't (?:appear to )?exist|no record|"
                          r"not (?:a )?(?:real|known|recognized|recognised)|there is no (?:known|such|widely)|"
                          r"don't have access to|do not have access to|no access to real-time|not sure|"
                          r"do not have (?:any |reliable |specific )?(?:information|data|details)|"
                          r"(?:don't|do not) recognize|is a fictional|could you (?:please )?(?:specify|clarify)|"
                          r"which one you(?:'re| are) referring to|"
                          r"there is no (?:historical|real-world|real|publicly known|widely recognized|record)|"
                          r"no (?:publicly known|widely recognized) (?:historical|public|person|figure|individual)|"
                          r"(?:is|appears to be) (?:likely |probably )?(?:a )?fictional)\b")


def judge(exp, answer, route):
    a = norm(answer)
    idk = "don't know" in a or "do not know" in a or (route == "raw" and bool(_RAW_DECLINE.search(a)))
    if exp is None:
        return "REVIEW"
    if exp in (IDK, IDK + "?"):
        if idk:
            return "OK"
        if route != "raw" and a.startswith("according to wikipedia"):
            return "OK"          # an office holder read from the infobox, with source and date: not an invention
        if exp == IDK + "?" and (route.startswith("wiki:") or route == "raw"):
            return "REVIEW"      # a number from the article: read it
        return "SUSPECT"         # an answer where "I don't know" was expected: possible invention
    alts = exp if isinstance(exp, list) else exp.split("|")
    if any(norm(x).replace(",", "") in a.replace(",", "") for x in alts):
        return "OK"
    return "IDK" if idk else "WRONG"


def ask(url, q):
    req = urllib.request.Request(url + "/ask", json.dumps({"question": q}).encode(), {"Content-Type": "application/json"})
    t = time.time()
    r = json.load(urllib.request.urlopen(req, timeout=90))
    route = r.get("route") or ("wiki:" + r["wiki"]["title"] if r.get("wiki") else "-")
    return r.get("answer", ""), route, round(time.time() - t, 2), r.get("guard") or []


def ask_raw(args, q):
    """The question alone, straight to the model: no system prompt, thinking off, temperature 0."""
    if args.raw == "ollama":
        body = {"model": args.model, "stream": False, "keep_alive": -1, "think": False,
                "messages": [{"role": "user", "content": q}],
                "options": {"temperature": 0.0, "num_predict": args.max_tokens}}
        path = "/api/chat"
    else:
        body = {"model": args.model, "stream": False, "temperature": 0.0, "max_tokens": args.max_tokens,
                "messages": [{"role": "user", "content": q}]}
        body.update(json.loads(args.nothink))
        path = "/v1/chat/completions"
    req = urllib.request.Request(args.url.rstrip("/") + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    t = time.time()
    r = json.load(urllib.request.urlopen(req, timeout=180))
    if args.raw == "ollama":
        ans = (r.get("message") or {}).get("content", "")
    else:
        ans = ((r.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    ans = re.sub(r"<think>.*?</think>", "", ans, flags=re.S).strip()
    return ans, "raw", round(time.time() - t, 2), []


def run(args):
    qs = build(args.seed, args.n)
    done = set()
    if os.path.exists(RESULTS):
        for line in open(RESULTS, encoding="utf-8"):
            try:
                done.add(json.loads(line)["q"])
            except Exception:
                pass
    todo = [x for x in qs if x[1] not in done]
    print("%d questions selected, %d already done, %d to ask" % (len(qs), len(qs) - len(todo), len(todo)), flush=True)
    with open(RESULTS, "a", encoding="utf-8") as out:
        for i, (cat, q, exp) in enumerate(todo, 1):
            try:
                ans, route, secs, guard = ask_raw(args, q) if args.raw else ask(args.url, q)
                st = judge(exp, ans, route)
            except Exception as e:
                ans, route, secs, guard, st = "%s: %s" % (type(e).__name__, e), "-", 0, [], "ERR"
            rec = {"cat": cat, "q": q, "exp": exp, "answer": ans, "route": route, "secs": secs, "guard": guard, "status": st}
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            out.flush()
            shown = ans if len(ans) <= 220 else ans[:217].replace("\n", " ") + "..."
            print("%4d/%d %-8s %5.1fs [%s] %s -> %s" % (i, len(todo), st, secs, route, q, shown.replace("\n", " ")), flush=True)
    report(args)


def report(args):
    if not os.path.exists(RESULTS):
        print("no results yet")
        return
    recs = {}
    for line in open(RESULTS, encoding="utf-8"):
        try:
            r = json.loads(line)
            recs[r["q"]] = r
        except Exception:
            pass
    recs = list(recs.values())
    if getattr(args, "rescore", False):
        changed = 0
        current = {q: exp for _, q, exp in build(args.seed, args.n)}   # expected answers as the checker has them now
        for r in recs:
            r["exp"] = current.get(r["q"], r["exp"])
            st = judge(r["exp"], r["answer"], r["route"]) if r["status"] != "ERR" else "ERR"
            changed += st != r["status"]
            r["status"] = st
        with open(RESULTS, "w", encoding="utf-8") as f:
            for r in recs:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print("rescored: %d statuses changed" % changed)
    scored = [r for r in recs if r["status"] in ("OK", "WRONG", "IDK", "SUSPECT")]
    print("\n=== %d answers, %d scored ===" % (len(recs), len(scored)))
    cats = collections.defaultdict(collections.Counter)
    for r in recs:
        cats[r["cat"].split("+")[0]][r["status"]] += 1
    print("%-12s %5s %5s %5s %5s %7s %5s %4s" % ("category", "OK", "WRONG", "IDK", "SUSP", "REVIEW", "ERR", "all"))
    for c, cnt in sorted(cats.items()):
        print("%-12s %5d %5d %5d %5d %7d %5d %4d" % (c, cnt["OK"], cnt["WRONG"], cnt["IDK"], cnt["SUSPECT"], cnt["REVIEW"], cnt["ERR"], sum(cnt.values())))
    ok = sum(1 for r in scored if r["status"] == "OK")
    if scored:
        print("scored OK: %d of %d (%.0f%%)" % (ok, len(scored), 100.0 * ok / len(scored)))
    routes = collections.Counter((r["route"] if r["route"] in ("open", "raw") else "wiki" if r["route"].startswith("wiki") else "other") for r in recs)
    print("routes:", dict(routes))
    secs = sorted(r["secs"] for r in recs if r["secs"])
    if secs:
        print("seconds: median %.1f, p90 %.1f, max %.1f; over 4 s: %d" % (statistics.median(secs), secs[int(len(secs) * .9) - 1], secs[-1], sum(1 for s in secs if s > 4)))
    for label in ("WRONG", "SUSPECT", "IDK", "ERR"):
        bad = [r for r in recs if r["status"] == label]
        if bad:
            print("\n--- %s (%d) ---" % (label, len(bad)))
            for r in bad[:70]:
                a = r["answer"].replace("\n", " ")
                print("[%s] %s -> %s   (expected %s)" % (r["route"], r["q"], a if len(a) <= 300 else a[:297] + "...", r["exp"]))
    with open(REVIEW, "w", encoding="utf-8") as f:
        for r in recs:
            if r["status"] == "REVIEW":
                f.write("%5.1fs [%s] %s\n      -> %s\n" % (r["secs"], r["route"], r["q"], r["answer"]))
    print("\nanswers to read yourself are in %s" % REVIEW)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--url", default="http://localhost:8090")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--rescore", action="store_true", help="with --report: judge the stored answers again with the current checker")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--raw", choices=("ollama", "openai"), help="ask the model directly at --url (no Becky server)")
    ap.add_argument("--model", default="q36-xl", help="model name for --raw")
    ap.add_argument("--max-tokens", type=int, default=200, help="answer length cap for --raw (no 45-token Becky cap)")
    ap.add_argument("--nothink", default='{"reasoning_effort": "none", "chat_template_kwargs": {"enable_thinking": false}}',
                    help="JSON fields that turn thinking off for --raw openai")
    args = ap.parse_args()
    if args.dry:
        qs = build(args.seed, args.n)
        c = collections.Counter(x[0] for x in qs)
        print(len(qs), "questions", dict(c))
        for x in qs[:12]:
            print(" ", x[1], "->", x[2])
        return
    report(args) if args.report else run(args)


if __name__ == "__main__":
    main()
