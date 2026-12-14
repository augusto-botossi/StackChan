#!/usr/bin/env python3
"""Dump one article's HTML from the Kiwix ZIM file (run on the Dell, in the wikivenv) so it can be used as a real
test fixture:

    ~/wikivenv/bin/python dump_zim_article.py ~/zim/wikipedia_en_all_nopic_2026-06.zim "Crimmitschau im Erzgebirge" crimmitschau_infobox.html

Copy crimmitschau_infobox.html next to test_becky_wiki.py (C:\\becky); the test test_real_crimmitschau_article_if_dumped then runs.
It also prints the infobox lines the parser extracts, so you can see what the model would get.

Section outline (2026-12-14): it prints the article's sections with paragraph counts and the whole lead (the text
before the first heading). Extra arguments are words to look for; every sentence that holds all of them is printed
with its section and paragraph number, e.g.

    ~/wikivenv/bin/python dump_zim_article.py ~/zim/wikipedia_en_all_nopic_2026-06.zim "Thomas Edison" edison.html light bulb"""
import sys

import becky_wiki as bw


def main():
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    zim, title, out = sys.argv[1:4]
    find = [w.lower() for w in sys.argv[4:]]
    be = bw.ZimBackend(zim)
    got = None
    for v in bw.Wiki._variants(title) + [title]:
        got = be.exact(v)
        if got:
            break
    if not got:
        paths = be.suggest(title, 5)
        got = be.by_path(paths[0]) if paths else None
    if not got:
        sys.exit("article not found: %s" % title)
    with open(out, "w", encoding="utf-8") as f:
        f.write(got[1])
    parsed = bw._parse(got[1])
    print("article: %s  (%d bytes written to %s)" % (got[0], len(got[1]), out))
    print("paragraphs: %d, infobox lines: %d" % (len(parsed.paragraphs), len(parsed.infobox)))
    for line in parsed.infobox[:40]:
        print("  infobox: %s" % line)
    print("lead: %d paragraph(s)   (Becky's window today: first 10 paragraphs, focus search in the first 8,"
          " answer check in the first 4)" % parsed.lead_count)
    print("\nOUTLINE")
    n = 0
    for sec, paras in bw.html_sections(got[1]):
        print("  p%-3d %-50s %d paragraph(s), %d chars" % (n, sec or "(lead)", len(paras), sum(len(x) for x in paras)))
        n += len(paras)
    print("\nLEAD")
    for i, par in enumerate(parsed.paragraphs[:parsed.lead_count]):
        print("  [p%d] %s" % (i, bw.clean_text(par)))
    if find:
        print("\nSENTENCES WITH: %s" % " + ".join(find))
        hits = 0
        for i, (par, sec) in enumerate(zip(parsed.paragraphs, parsed.para_sections)):
            for sent in bw.split_sentences(bw.clean_text(par)):
                if all(w in sent.lower() for w in find):
                    hits += 1
                    print("  [p%d, %s] %s" % (i, sec or "lead", sent))
        print("  %d sentence(s)" % hits)


if __name__ == "__main__":
    main()
