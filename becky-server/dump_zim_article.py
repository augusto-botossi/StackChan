#!/usr/bin/env python3
"""Dump one article's HTML from the Kiwix ZIM file (run on the Dell, in the wikivenv) so it can be used as a real
test fixture:

    ~/wikivenv/bin/python dump_zim_article.py ~/zim/wikipedia_en_all_nopic_2026-06.zim "Crimmitschau im Erzgebirge" crimmitschau_infobox.html

Copy crimmitschau_infobox.html next to test_becky_wiki.py (C:\\becky); the test test_real_crimmitschau_article_if_dumped then runs.
It also prints the infobox lines the parser extracts, so you can see what the model would get."""
import sys

import becky_wiki as bw


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    zim, title, out = sys.argv[1:4]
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


if __name__ == "__main__":
    main()
