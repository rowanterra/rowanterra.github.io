"""Build rowanterra.com from the files in content/.

Input:  content/site.txt         site settings, one "key: value" per line
        content/about.md         home page text (front matter: title, subtitle)
        content/people.md        people page (Markdown with HTML blocks)
        content/publications.md  text above the publication list
        content/papers.bib       publications (BibTeX)
        content/talks.txt        talks and posters, one "YYYY-MM | kind | title | event | place" per line
        content/press/*.md       press posts (front matter: date YYYY-MM-DD, title, outlet, optional subtitle, cover, page, caption, link, embed, poster)
        content/news/*.md        news items (front matter: date YYYY-MM-DD, optional "hidden: yes", "upcoming: yes", "when: <label>")
        content/tools/*.md       tool cards (front matter only)
        tools/icons.json         SVG paths for the contact icons
Output: public/*.html, public/<page>/index.html, sitemap.xml, robots.txt, .nojekyll.
        Images, the stylesheet, the CV PDF and the tool pages are kept in public/assets by hand;
        the build does not change them.
Run:    python3 tools/build_site.py            (Python 3.8 or newer, standard library only)
Preview: python3 -m http.server -d public 8000, then open http://localhost:8000

Markdown support is a small subset: paragraphs, ## and ### headings, --- rules, *italic*, **bold**,
[text](url), two trailing spaces for a line break, pipe tables, and lines of raw HTML.
"""
import datetime
import html
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONTENT, PUBLIC = ROOT / "content", ROOT / "public"
PAGE_DESC = {
    "publications": "Publications by Rowan R. Terra in environmental microbiology, geoscience education and science teaching.",
    "tools": "Free lab tools and calculators by Rowan R. Terra: corrplotpy, a lab results parser, and a stock solutions calculator.",
    "cv": "Curriculum vitae of Rowan R. Terra, computational biogeochemist and data scientist.",
    "people": "Rowan R. Terra, with the students mentored and the principal investigators worked with.",
    "press": "Press coverage and awards for Rowan R. Terra.",
    "talks": "Conference talks, invited talks, and posters by Rowan R. Terra on critical minerals, mine drainage, geochemical modeling, and machine learning.",
    "news": "News from Rowan R. Terra: papers, talks, and positions.",
}
NAV = [("about", "/"), ("publications", "/publications/"), ("talks", "/talks/"), ("press", "/press/"), ("tools", "/tools/"), ("people", "/people/")]


# ---------------------------------------------------------------- reading content
def read_settings(path: Path) -> dict:
    """Parse "key: value" lines; '#' lines are notes."""
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def read_page(path: Path) -> tuple:
    """Split a content file into (front-matter dict, body text). A '#' after a value starts a note."""
    text = path.read_text(encoding="utf-8")
    m = re.match(r"---\n(.*?)\n---\n?(.*)", text, re.S)
    if not m:
        return {}, text
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = re.sub(r"\s+#.*$", "", v).strip()
    return meta, m.group(2)


# ---------------------------------------------------------------- Markdown subset
def inline(s: str) -> str:
    """Bold, italic, links and line breaks. Raw HTML passes through unchanged."""
    s = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", r'<a href="\2">\1</a>', s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<![*\w])\*(?!\s)(.+?)(?<!\s)\*(?![*\w])", r"<em>\1</em>", s)
    s = re.sub(r" {2,}\n", "<br>\n", s)
    return s


def table(lines: list) -> str:
    """Pipe table with a header row and a --- separator row."""
    cells = [[c.strip() for c in ln.strip().strip("|").split("|")] for ln in lines]
    head, rows = cells[0], cells[2:]
    th = "".join(f"<th>{inline(c)}</th>" for c in head)
    tb = "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>\n" for r in rows)
    return f'<div class="scroll"><table>\n<thead><tr>{th}</tr></thead>\n<tbody>\n{tb}</tbody></table></div>'


def markdown(text: str) -> str:
    """Convert the Markdown subset described in the module notes."""
    out, para, lines = [], [], text.strip("\n").split("\n")

    def flush():
        if para:
            out.append("<p>" + inline("\n".join(para)).strip() + "</p>")
            para.clear()

    i = 0
    while i < len(lines):
        ln = lines[i]
        if not ln.strip():
            flush()
        elif ln.strip() == "---":
            flush(); out.append("<hr>")
        elif m := re.match(r"(#{2,3}) (.*)", ln):
            flush(); n = len(m.group(1)); out.append(f"<h{n}>{inline(m.group(2))}</h{n}>")
        elif ln.lstrip().startswith("|") and i + 1 < len(lines) and re.match(r"\s*\|[-| :]+\|\s*$", lines[i + 1]):
            flush()
            j = i
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                j += 1
            out.append(table(lines[i:j])); i = j; continue
        elif ln.lstrip().startswith("<") and not para:
            out.append(ln)
        else:
            para.append(ln)
        i += 1
    flush()
    return "\n".join(out)


# ---------------------------------------------------------------- BibTeX
def parse_bib(text: str) -> list:
    """Read @Type{key, field = {value}, ...} entries. Values may contain nested braces."""
    entries = []
    for m in re.finditer(r"@(\w+)\s*\{\s*([^,]+),", text):
        i, depth, fields = m.end(), 1, {}
        body_start = i
        while depth and i < len(text):
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            i += 1
        body = text[body_start:i - 1]
        for fm in re.finditer(r"(\w+)\s*=\s*", body):
            j = fm.end()
            if body[j] == "{":
                d, k = 1, j + 1
                while d:
                    d += {"{": 1, "}": -1}.get(body[k], 0)
                    k += 1
                val = body[j + 1:k - 1]
            else:
                val = re.match(r"[^,\n]*", body[j:]).group(0)
            fields[fm.group(1).lower()] = re.sub(r"\s+", " ", val).strip()
        entries.append({"type": m.group(1).lower(), "key": m.group(2).strip(), **fields})
    return entries


def authors(field: str) -> str:
    """'Last, First and Last, First' to 'First Last and First Last' (Oxford comma for three or more)."""
    names = []
    for a in field.split(" and "):
        last, _, first = a.partition(",")
        names.append(f"{first.strip()} {last.strip()}".strip())
    if len(names) <= 2:
        return " and ".join(names)
    return ", ".join(names[:-1]) + ", and " + names[-1]


BIB_SHOW = ["title", "author", "journal", "booktitle", "school", "volume", "number", "pages", "year", "publisher", "doi"]


def bibtex(e: dict) -> str:
    """BibTeX text for the BIB button, with the site-only fields left out."""
    rows = [f"  {k:<10} = {{{e[k]}}}" for k in BIB_SHOW if k in e]
    return f"@{e['type'].capitalize()}{{{e['key']},\n" + ",\n".join(rows) + "\n}"


def publications_html(entries: list) -> str:
    """Year headings, newest first; file order within a year."""
    out = []
    years = sorted({e.get("year", "") for e in entries}, reverse=True)
    for y in years:
        out.append(f'<h2 class="year">{y}</h2>')
        for e in [e for e in entries if e.get("year", "") == y]:
            cover = ""
            if e.get("preview"):
                cover = f'<img class="cover" src="/assets/img/publication_preview/{e["preview"]}" alt="{html.escape(e.get("journal", ""))} cover" loading="lazy">'
            abbr = f'<span class="abbr">{html.escape(e["abbr"])}</span>' if e.get("abbr") else ""
            venue = e.get("journal") or e.get("booktitle") or e.get("school", "")
            if e["type"] == "phdthesis":
                venue = "Ph.D. dissertation, " + venue
            links = '<button type="button" class="bib-btn" aria-expanded="false">Bib</button>'
            if e.get("html"):
                links += f'<a href="{html.escape(e["html"])}">HTML</a>'
            au = f'<div>{html.escape(authors(e["author"]))}</div>' if e.get("author") else ""
            out.append(
                f'<div class="pub"><div>{abbr}{cover}</div><div>'
                f'<div class="title">{html.escape(e.get("title", ""))}</div>{au}'
                f'<div><span class="venue">{html.escape(venue)}</span>, {y}</div>'
                f'<div class="links">{links}</div><pre hidden>{html.escape(bibtex(e))}</pre></div></div>')
    return "\n".join(out)


def talks_html(text: str) -> str:
    """Talks under year headings, newest first. Input lines: YYYY-MM | kind | title | event | place."""
    rows = []
    for line in text.splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            rows.append([c.strip() for c in line.split("|")] + [""] * 5)
    rows.sort(key=lambda r: r[0], reverse=True)        # stable: file order within a month
    out = []
    for y in sorted({r[0][:4] for r in rows}, reverse=True):
        out.append(f'<h2 class="year">{y}</h2>')
        for when, kind, title, event, place in (r[:5] for r in rows if r[0][:4] == y):
            month = datetime.date(int(when[:4]), int(when[5:7]), 1).strftime("%b %Y")
            tag = '<span class="tag">invited</span>' if kind.startswith("invited") else ""
            where = ", ".join(x for x in (f'<span class="venue">{html.escape(event)}</span>', html.escape(place)) if x)
            out.append(
                f'<div class="talk"><div class="when">{month}</div><div>'
                f'<div class="title">{html.escape(title)}</div><div>{where}</div>'
                f'<div class="kind">{tag}{html.escape(kind.replace("invited ", ""))}</div></div></div>')
    return "\n".join(out)


# ---------------------------------------------------------------- page frame
JS_MENU = ("<script>document.querySelector('.menu-btn').onclick=function(){var n=document.querySelector('.nav');"
           "var o=n.classList.toggle('open');this.setAttribute('aria-expanded',o)};</script>")
JS_PRESS = ("<script>document.querySelectorAll('.play').forEach(function(b){b.onclick=function(){var w=document.createElement('div'),"
            "f=document.createElement('iframe');w.className='player';f.src=b.dataset.embed;f.title='Video';"
            "f.allow='autoplay; encrypted-media; picture-in-picture';f.allowFullscreen=true;w.appendChild(f);b.replaceWith(w)}});</script>")
JS_PUBS = ("<script>(function(){var f=document.querySelector('.filter');document.querySelectorAll('.bib-btn').forEach(function(b){"
           "b.onclick=function(){var p=b.closest('.pub').querySelector('pre');p.hidden=!p.hidden;b.setAttribute('aria-expanded',!p.hidden)}});"
           "f.oninput=function(){var q=f.value.toLowerCase();document.querySelectorAll('.year').forEach(function(h){var n=h.nextElementSibling,any=false;"
           "while(n&&!n.classList.contains('year')){var s=n.textContent.toLowerCase().indexOf(q)>-1;n.hidden=!s;any=any||s;n=n.nextElementSibling}"
           "h.hidden=!any})}})();</script>")


def person_json(site: dict) -> str:
    """schema.org Person record for the home page, read by search engines."""
    data = {
        "@context": "https://schema.org", "@type": "Person", "name": site["name"], "url": site["url"] + "/",
        "image": site["url"] + "/assets/img/prof_pic.jpg", "jobTitle": "Computational Biogeochemist",
        "description": site["description"],
        "alumniOf": [{"@type": "CollegeOrUniversity", "name": "Duquesne University"},
                     {"@type": "CollegeOrUniversity", "name": "University of Pittsburgh"}],
        "knowsAbout": [k.strip() for k in site["keywords"].split(",")],
        "sameAs": [site[k] for k in ("github", "linkedin", "orcid", "scholar")],
    }
    return '<script type="application/ld+json">' + json.dumps(data, ensure_ascii=False) + "</script>\n"


def tc_band(site: dict, heading: str, text: str) -> str:
    """Forest band with the Terra Cognita lockup, a short text and a link to the consulting site."""
    return (f'<div class="tc-band">\n'
            f'<img src="/assets/img/terra_cognita_lockup.svg" alt="Terra Cognita, Earth, Known" width="180" height="96">\n'
            f'<div class="copy"><h2>{heading}</h2><p>{text}</p></div>\n'
            f'<a class="btn" href="{site["consulting_url"]}">See services</a>\n</div>')


def frame(site: dict, title: str, body: str, path: str, today: str, script: str = "", brand: bool = True) -> str:
    """Full HTML document: head, top bar, main, footer."""
    home, missing = title == "about", path == "/404.html"
    extra = person_json(site) if home else ""
    if missing:
        extra += '<meta name="robots" content="noindex">\n'
    else:
        extra += f'<link rel="canonical" href="{site["url"]}{path}">\n<meta property="og:url" content="{site["url"]}{path}">\n'
    full = site["name"] + " | data analysis and scientific software" if title == "about" else f"{site['name']} | {title}"
    desc = PAGE_DESC.get(title, site["description"])
    nav = "".join(
        f'<li><a href="{href}"' + (' aria-current="page"' if href == path else "") + f">{label}</a></li>"
        for label, href in NAV)
    nav += f'<li class="tc"><a href="{site["consulting_url"]}">Terra Cognita</a></li>'
    brand_html = f'<a class="brand" href="/">{site["name"]}</a>' if brand else '<span class="brand"></span>'
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(full)}</title>
<meta name="description" content="{html.escape(desc)}">
<meta name="keywords" content="{html.escape(site['keywords'])}">
<meta name="author" content="{html.escape(site['name'])}">
<meta property="og:title" content="{html.escape(full)}">
<meta property="og:description" content="{html.escape(desc)}">
<meta property="og:type" content="{'profile' if home else 'website'}">
<meta property="og:site_name" content="{html.escape(site['name'])}">
<meta property="og:locale" content="en_US">
<meta property="og:image" content="{site['url']}/assets/img/prof_pic.jpg">
<meta property="og:image:width" content="895">
<meta property="og:image:height" content="900">
<meta property="og:image:alt" content="Portrait of {html.escape(site['name'])}">
<meta name="twitter:card" content="summary">
<meta name="theme-color" content="#24503d">
{extra}<link rel="icon" href="/assets/img/favicon.ico">
<link rel="stylesheet" href="/assets/css/site.css">
</head>
<body>
<a class="skip" href="#main">Skip to content</a>
<header class="bar"><nav class="wrap" aria-label="Main">{brand_html}
<button class="menu-btn" type="button" aria-label="Menu" aria-expanded="false" aria-controls="nav"><span></span><span></span><span></span></button>
<ul class="nav" id="nav">{nav}</ul></nav></header>
<main id="main"><div class="wrap">
{body}
</div></main>
<footer><div class="wrap">
<p class="foot-links"><a href="{email_link(site['email'])}">Email</a><a href="{site['linkedin']}">LinkedIn</a><a href="{site['consulting_url']}">Consulting through Terra Cognita LLC</a></p>
<p>&copy; Copyright {today[:4]} {site['name']}. Last updated: {long_date(today)}.</p>
</div></footer>
{JS_MENU}{script}{counter_tag(site)}
</body>
</html>
"""


def counter_tag(site: dict) -> str:
    """Script tag of the GoatCounter counter served from this site; an empty string when site.txt has no goatcounter key."""
    code = site.get("goatcounter", "").strip()
    if not code:
        return ""
    return (f'<script data-goatcounter="https://{html.escape(code)}.goatcounter.com/count" '
            'async src="/assets/js/count.js"></script>')


def long_date(iso: str) -> str:
    """2026-10-20 to October 20, 2026 (no platform-specific strftime codes)."""
    d = datetime.date.fromisoformat(iso)
    return f"{d:%B} {d.day}, {d.year}"



def cv_pdfs() -> list:
    """Return the CV PDFs in public/assets/pdf, oldest first."""
    return sorted((PUBLIC / "assets" / "pdf").glob("terra_cv_*_web.pdf"))


def build_cv_page(site: dict, today: str, pages: list) -> None:
    """Write the CV page from the newest CV PDF and its page images."""
    cv_pdf = cv_pdfs()[-1].name
    cv_imgs = sorted((PUBLIC / "assets" / "img" / "cv").glob("*.png"), key=lambda p: int(re.search(r"_p(\d+)\.png$", p.name).group(1)))
    imgs = "\n".join(f'<img src="/assets/img/cv/{p.name}" alt="CV page {i} of {len(cv_imgs)}" width="1275" height="1650" loading="lazy">'
                     for i, p in enumerate(cv_imgs, 1))
    cv = (f'<h1>cv</h1>\n<p><a class="cv-download" href="/assets/pdf/{cv_pdf}">Download the CV (PDF)</a></p>\n'
          f'<div class="cv-pages">\n{imgs}\n</div>')
    write("cv/index.html", frame(site, "cv", cv, "/cv/", today)); pages.append("/cv/")


def write(rel: str, text: str) -> None:
    """Write a file under public/, creating folders."""
    p = PUBLIC / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def redirect(target: str) -> str:
    """Small page that sends old links to their new place."""
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Redirecting</title>'
            f'<link rel="canonical" href="{target}"><meta http-equiv="refresh" content="0; url={target}"></head>'
            f'<body><p><a href="{target}">{target}</a></p></body></html>\n')


def email_link(addr: str) -> str:
    """mailto: written as character references, as on the old site."""
    return "".join(f"&#{ord(c)};" for c in "mailto:" + addr)


# ---------------------------------------------------------------- pages
def news_items() -> list:
    """Visible news items, newest first."""
    items = []
    for f in sorted((CONTENT / "news").glob("*.md")):
        meta, body = read_page(f)
        if meta.get("hidden", "").lower() in ("yes", "true"):
            continue
        upcoming = meta.get("upcoming", "").lower() in ("yes", "true")
        items.append((meta["date"], f.name, inline(body.strip()), upcoming, meta.get("when", "")))
    return sorted(items, reverse=True)


def press_posts() -> str:
    """Short press posts, newest first. A cover image sits beside the text when given."""
    posts = []
    for f in sorted((CONTENT / "press").glob("*.md")):
        meta, body = read_page(f)
        posts.append((meta["date"], meta, body))
    out = []
    for d, meta, body in sorted(posts, key=lambda p: p[0], reverse=True):
        day = datetime.date.fromisoformat(d).strftime("%b %d, %Y")
        cover = ""
        if meta.get("cover"):
            cover = (f'<img class="cover" src="/assets/img/publication_preview/{html.escape(meta["cover"])}" '
                     f'alt="{html.escape(meta.get("outlet", ""))} cover" loading="lazy">')
        outlet = f'<span class="venue">{html.escape(meta.get("outlet", ""))}</span>'
        if meta.get("link"):
            outlet = f'<a href="{html.escape(meta["link"])}">{outlet}</a>'
        lead = html.escape(meta["subtitle"]) if meta.get("subtitle") else day
        link = ""
        head = (f'<h2>{html.escape(meta["title"])}</h2>'
                f'<p class="meta">{lead} | {outlet}</p>')
        cap = f'<figcaption>{inline(meta["caption"])}</figcaption>' if meta.get("caption") else ""
        if meta.get("embed"):                   # video: local poster, the player loads only after a click
            fig = (f'<figure class="page video"><button type="button" class="play" data-embed="{html.escape(meta["embed"])}" '
                   f'aria-label="Play video"><img src="/assets/img/publication_preview/{html.escape(meta["poster"])}" '
                   f'alt="{html.escape(meta["title"])} video" loading="lazy"><span class="play-icon"></span></button>{cap}</figure>')
            out.append(f'<article class="post wide">{head}<div class="split">{fig}<div class="prose">{markdown(body)}</div></div></article>')
        elif meta.get("page"):                  # page image, cover over its top-right corner
            fig = (f'<figure class="page"><img src="/assets/img/publication_preview/{html.escape(meta["page"])}" '
                   f'alt="{html.escape(meta.get("outlet", ""))}" loading="lazy">{cover}{cap}</figure>')
            out.append(f'<article class="post wide">{head}<div class="split">{fig}<div class="prose">{markdown(body)}</div></div>{link}</article>')
        else:
            out.append(f'<article class="post">{cover}<div>{head}<div class="prose">{markdown(body)}</div>{link}</div></article>')
    return "\n".join(out)


def news_table(today: str) -> str:
    """News as two tables: upcoming and recent. An item is upcoming when its date is after the build day
    or its front matter has "upcoming: yes". An optional "when" value replaces the date label.
    The upcoming table is left out when empty."""
    def label(i):
        return html.escape(i[4]) if i[4] else datetime.date.fromisoformat(i[0]).strftime('%b %d, %Y')
    def rows(items):
        return "".join(f"<tr><th scope=\"row\">{label(i)}</th><td>{i[2]}</td></tr>\n" for i in items)
    items = news_items()
    upcoming = sorted(i for i in items if i[3] or i[0] > today)
    recent = [i for i in items if not (i[3] or i[0] > today)]
    out = ""
    if upcoming:
        out += f'<h3 class="news-head">upcoming</h3>\n<table class="news">\n{rows(upcoming)}</table>\n'
        out += '<h3 class="news-head">recent</h3>\n'
    return out + f'<table class="news">\n{rows(recent)}</table>'


def build(today: str) -> list:
    """Write every page. Returns the list of page paths for the sitemap."""
    site = read_settings(CONTENT / "site.txt")
    icons = json.loads((ROOT / "tools" / "icons.json").read_text())
    pages = []

    # Home
    meta, body = read_page(CONTENT / "about.md")
    social = "".join(
        f'<a href="{email_link(site["email"]) if k == "email" else site[k]}" title="{label}">'
        f'<svg viewBox="{icons[k]["vb"]}" role="img" aria-label="{label}"><path d="{icons[k]["d"]}"/></svg></a>'
        for k, label in [("email", "email"), ("github", "GitHub"), ("linkedin", "LinkedIn"), ("orcid", "ORCID"), ("scholar", "Google Scholar")])
    home = f"""<h1>{site['name']}</h1>
<p class="subtitle">{meta['subtitle']}</p>
<img class="portrait" src="/assets/img/prof_pic.jpg" alt="{site['name']}" width="300" height="300">
<div class="prose">
{markdown(body)}
</div>
{tc_band(site, "Consulting and freelance work", "Terra Cognita LLC opens to new clients in early 2027 and will take on data analysis, statistics, publication figures, dashboards, and custom lab software. Clients can be research groups, schools, health studies, and environmental firms, inside and outside mining.")}
<h2>news</h2>
{news_table(today)}
<div class="social">{social}<p>{site['contact_note']}</p></div>"""
    write("index.html", frame(site, "about", home, "/", today, brand=False)); pages.append("/")

    # Publications
    meta, body = read_page(CONTENT / "publications.md")
    entries = parse_bib((CONTENT / "papers.bib").read_text(encoding="utf-8"))
    pub = (f'<h1>publications</h1>\n<div class="prose">{markdown(body)}</div>\n'
           f'<input class="filter" type="search" placeholder="Type to filter" aria-label="Filter publications">\n'
           f'{publications_html(entries)}')
    write("publications/index.html", frame(site, "publications", pub, "/publications/", today, JS_PUBS)); pages.append("/publications/")

    # Talks
    talks = (f'<h1>talks</h1>\n<p>Conference talks, invited talks, and posters are listed with the newest first.</p>\n'
             f'<input class="filter" type="search" placeholder="Type to filter" aria-label="Filter talks">\n'
             f'{talks_html((CONTENT / "talks.txt").read_text(encoding="utf-8"))}')
    write("talks/index.html", frame(site, "talks", talks, "/talks/", today, JS_PUBS)); pages.append("/talks/")

    # Tools
    tools = [(read_page(f)[0], f.stem) for f in sorted((CONTENT / "tools").glob("*.md"))]
    gh = icons["github"]
    parts = ['<h1>tools</h1>\n<p>Lab tools and calculators, free to use.</p>']
    for cat in ("software", "utilities"):
        cards = []
        for t, _ in sorted([x for x in tools if x[0]["category"] == cat], key=lambda x: int(x[0].get("order", 99))):
            ghl = (f'<span class="gh" title="GitHub repository"><svg viewBox="{gh["vb"]}" aria-hidden="true"><path d="{gh["d"]}"/></svg></span>'
                   if t.get("github") else "")
            cards.append(f'<a class="card" href="{t["page"]}"><img src="{t["thumb"]}" alt="{html.escape(t["title"])} screenshot" loading="lazy">'
                         f'<div class="body"><h3 class="name">{html.escape(t["title"])}</h3><p class="desc">{html.escape(t["description"])}</p>{ghl}</div></a>')
        parts.append(f'<h2 class="category" id="{cat}">{cat}</h2>\n<div class="cards">{"".join(cards)}</div>')
    parts.append(tc_band(site, "Custom lab software", "Terra Cognita LLC builds tools of this kind for clients, including calculators, data parsers, dashboards, and figure code. New client projects open in early 2027."))
    write("tools/index.html", frame(site, "tools", "\n".join(parts), "/tools/", today)); pages.append("/tools/")
    pages += [t["page"] for t, _ in tools if t["page"].startswith("/")]      # tool pages go in the sitemap
    for t, slug in tools:                       # old card links from the previous site
        write(f"projects/{slug}/index.html", redirect(t["page"]))

    # CV: an unlisted page, linked from the people page, built only when a CV PDF is present.
    if not cv_pdfs():
        shutil.rmtree(PUBLIC / "cv", ignore_errors=True)
    else:
        build_cv_page(site, today, pages)

    # People
    meta, body = read_page(CONTENT / "people.md")
    cv_link = '<p><a class="cv-download" href="/cv/">View CV</a></p>' if cv_pdfs() else ""
    people = markdown(body).replace("<!-- cv-link -->", cv_link)
    write("people/index.html", frame(site, "people", f'<h1>people</h1>\n<div class="prose">{people}</div>', "/people/", today))
    pages.append("/people/")

    # Press
    if (CONTENT / "press").is_dir():
        write("press/index.html", frame(site, "press", f"<h1>press</h1>\n{press_posts()}", "/press/", today, JS_PRESS)); pages.append("/press/")

    # News
    write("news/index.html", frame(site, "news", f"<h1>news</h1>\n{news_table(today)}", "/news/", today)); pages.append("/news/")

    # Not found (GitHub Pages serves 404.html for missing paths)
    nf = ('<h1>Page not found</h1>\n<p>Nothing exists at this address. Go to the <a href="/">home page</a>.</p>')
    write("404.html", frame(site, "page not found", nf, "/404.html", today))

    write("sitemap.xml", '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
          + "".join(f"<url><loc>{site['url']}{p}</loc><lastmod>{today}</lastmod></url>\n" for p in pages) + "</urlset>\n")
    write("robots.txt", f"User-agent: *\nAllow: /\nSitemap: {site['url']}/sitemap.xml\n")
    write(".nojekyll", "")
    return pages


if __name__ == "__main__":
    day = sys.argv[1] if len(sys.argv) > 1 else datetime.date.today().isoformat()
    print("built", ", ".join(build(day)))
