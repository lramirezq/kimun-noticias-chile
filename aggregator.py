#!/usr/bin/env python3
"""Agregador de noticias de Chile.

Lee los RSS de los medios en sources.json, agrupa la misma noticia publicada
por varios medios, la clasifica por sección y genera un portal estático y sin
publicidad en site/index.html. Solo usa la biblioteca estándar de Python.

Uso:  python3 aggregator.py
"""
import html
import json
import re
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
SOURCES = ROOT / "sources.json"
DATA = ROOT / "data" / "news.json"
SITE = ROOT / "site" / "index.html"
TEMPLATE = ROOT / "template.html"

TZ = ZoneInfo("America/Santiago")
KEEP_HOURS = 48          # cuánto tiempo se conserva una noticia en el portal
SUMMARY_CHARS = 280      # extracto breve; el texto completo queda en el medio original
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X) news-cl-reader/1.0"
NS = {
    "media": "http://search.yahoo.com/mrss/",
    "content": "http://purl.org/rss/1.0/modules/content/",
    "dc": "http://purl.org/dc/elements/1.1/",
    "atom": "http://www.w3.org/2005/Atom",
}

# ---------------------------------------------------------------- secciones
CATEGORIES = [
    ("Política", ["/politica", "/elecciones"], [
        "presidente", "presidenta", "gobierno", "ministro", "ministra", "senado", "senador",
        "diputad", "congreso", "camara", "boric", "kast", "matthei", "jara", "partido",
        "constitucion", "eleccion", "electoral", "la moneda", "seremi", "subsecretari",
        "parlamentari", "oposicion", "oficialismo", "candidat", "alcalde", "gobernador"]),
    ("Economía", ["/economia", "/negocios", "/pulso", "/mercados", "/empresas", "/df-"], [
        "dolar", "ipc", "inflacion", "banco central", "tasa", "economia", "bolsa", "ipsa",
        "cobre", "afp", "pension", "empleo", "desempleo", "sueldo", "impuesto", "sii",
        "empresa", "mercado", "inversion", "codelco", "litio", "precio", "black friday",
        "cyber", "retail", "pib", "imacec", "uf ", "credito", "bencina"]),
    ("Mundo", ["/mundo", "/internacional"], [
        "trump", "estados unidos", "ee.uu", "eeuu", "argentina", "milei", "peru", "bolivia",
        "venezuela", "maduro", "ucrania", "rusia", "putin", "israel", "gaza", "china",
        "europa", "papa ", "onu", "otan", "brasil", "lula", "mexico", "iran"]),
    ("Deportes", ["/deportes", "/futbol", "/el-deportivo", "/tenis"], [
        "colo colo", "colo-colo", "u. de chile", "universidad de chile", "la u ",
        "universidad catolica", "la roja", "seleccion chilena", "gol", "futbol", "partido de",
        "campeonato", "copa", "tenis", "jarry", "tabilo", "garin", "dt ", "entrenador",
        "anfp", "libertadores", "sudamericana", "mundial", "olimpic", "estadio"]),
    ("Policial", ["/policial", "/judicial", "/crimen"], [
        "carabiner", "pdi", "detenid", "homicidio", "asesinat", "robo", "portonazo",
        "balacera", "baleado", "fiscalia", "fiscal ", "tribunal", "prision preventiva",
        "formaliz", "delincuen", "narco", "crimen", "victima", "secuestro", "disparo",
        "incautan", "condena", "juicio"]),
    ("Espectáculos y Cultura", ["/espectaculos", "/entretencion", "/cultura", "/tendencias",
                                "/musica", "/cine", "/tv", "/famosos", "/show"], [
        "concierto", "pelicula", "serie", "netflix", "teleserie", "cantante", "actor",
        "actriz", "festival", "vina", "album", "musica", "libro", "teatro", "influencer",
        "reality", "farandula"]),
    ("Ciencia y Tecnología", ["/tecnologia", "/ciencia", "/tecno"], [
        "inteligencia artificial", " ia ", "tecnologia", "ciencia", "cientific", "app",
        "celular", "iphone", "android", "google", "meta ", "openai", "nasa", "astronom",
        "sismo", "temblor", "terremoto", "clima", "lluvia", "temperatura", "calor",
        "salud", "virus", "vacuna", "estudio"]),
]
DEFAULT_CATEGORY = "Nacional"

STOP = set("""a al ante bajo con contra de del desde durante e el en entre es esta este hacia
hasta la las le les lo los mas no o para pero por que se sin sobre su sus tras un una unos
unas y ya como cual cuando donde fue ser son tras ha han hay muy tambien asi tras sera
tras qué cómo""".split())


def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def clean_text(raw: str) -> str:
    if not raw:
        return ""
    txt = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = html.unescape(html.unescape(txt))
    return re.sub(r"\s+", " ", txt).strip()


def shorten(txt: str, n: int = SUMMARY_CHARS) -> str:
    if len(txt) <= n:
        return txt
    cut = txt[:n].rsplit(" ", 1)[0]
    return cut.rstrip(",.;:") + "…"


def tokens(title: str) -> set:
    t = strip_accents(title.lower())
    words = re.findall(r"[a-z0-9ñ]+", t)
    return {w for w in words if len(w) > 2 and w not in STOP}


def categorize(title: str, summary: str, link: str) -> str:
    path = urllib.parse.urlparse(link).path.lower()
    for name, paths, _ in CATEGORIES:
        if any(p in path for p in paths):
            return name
    text = " " + strip_accents(f"{title} {summary}".lower()) + " "
    best, score = DEFAULT_CATEGORY, 0
    for name, _, kws in CATEGORIES:
        s = sum(1 for k in kws if k in text)
        if s > score:
            best, score = name, s
    return best


def parse_date(item) -> datetime | None:
    for tag in ("pubDate", "dc:date", "atom:updated", "atom:published"):
        el = item.find(tag, NS)
        if el is not None and el.text:
            val = el.text.strip()
            try:
                d = parsedate_to_datetime(val)
            except (TypeError, ValueError):
                try:
                    d = datetime.fromisoformat(val.replace("Z", "+00:00"))
                except ValueError:
                    continue
            if d.tzinfo is None:
                d = d.replace(tzinfo=TZ)
            return d.astimezone(timezone.utc)
    return None


def find_image(item, raw_html: str) -> str:
    for tag in ("media:content", "media:thumbnail"):
        for el in item.findall(tag, NS):
            url = el.get("url", "")
            medium = el.get("medium", "image")
            if url and medium == "image" and not url.endswith((".mp4", ".mp3")):
                return url
    enc = item.find("enclosure")
    if enc is not None and enc.get("type", "").startswith("image"):
        return enc.get("url", "")
    m = re.search(r'<img[^>]+src="([^"]+)"', raw_html or "")
    return html.unescape(m.group(1)) if m else ""


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/rss+xml, application/xml, text/xml, */*"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read()


def read_source(src: dict) -> list[dict]:
    name = src["name"]
    google = "google_site" in src
    url = src.get("url") or (
        "https://news.google.com/rss/search?q=site:%s+when:1d&hl=es-419&gl=CL&ceid=CL:es-419"
        % src["google_site"])
    try:
        root = ET.fromstring(fetch(url))
    except Exception as e:  # noqa: BLE001 - un medio caído no debe botar el resto
        print(f"  ✗ {name}: {e}")
        return []
    items = root.findall(".//item") or root.findall(".//atom:entry", NS)
    out = []
    for it in items:
        title = clean_text(it.findtext("title") or it.findtext("atom:title", namespaces=NS) or "")
        link = (it.findtext("link") or "").strip()
        if not link:
            a = it.find("atom:link", NS)
            link = a.get("href", "") if a is not None else ""
        if not title or not link:
            continue
        if google:  # Google News agrega " - Medio" al final del título
            title = re.sub(r"\s+-\s+[^-]+$", "", title)
        raw = (it.findtext("content:encoded", namespaces=NS) or it.findtext("description")
               or it.findtext("descent") or it.findtext("atom:summary", namespaces=NS) or "")
        summary = "" if google else shorten(clean_text(raw))
        if summary and strip_accents(summary.lower()).startswith(strip_accents(title.lower())[:40]):
            summary = shorten(summary[len(title):].strip(" .-–")) if len(summary) > len(title) + 20 else ""
        date = parse_date(it) or datetime.now(timezone.utc)
        out.append({
            "id": link,
            "title": title,
            "link": link,
            "source": name,
            "summary": summary,
            "image": find_image(it, raw),
            "date": date.isoformat(),
            "category": categorize(title, summary, link),
        })
    print(f"  ✓ {name}: {len(out)} noticias")
    return out


def cluster(items: list[dict]) -> list[dict]:
    """Agrupa noticias sobre el mismo hecho publicadas por distintos medios."""
    items = sorted(items, key=lambda x: (bool(x["summary"]), bool(x["image"]), x["date"]), reverse=True)
    groups: list[dict] = []
    for it in items:
        tk = tokens(it["title"])
        if len(tk) < 3:
            groups.append({"lead": it, "tk": tk, "others": []})
            continue
        for g in groups:
            if len(g["tk"]) < 3:
                continue
            inter = len(tk & g["tk"])
            if inter >= 3 and inter / min(len(tk), len(g["tk"])) >= 0.6:
                if it["source"] != g["lead"]["source"] and all(o["source"] != it["source"] for o in g["others"]):
                    g["others"].append(it)
                break
        else:
            groups.append({"lead": it, "tk": tk, "others": []})

    stories = []
    for g in groups:
        lead = dict(g["lead"])
        all_items = [g["lead"], *g["others"]]
        if not lead["image"]:
            lead["image"] = next((o["image"] for o in all_items if o["image"]), "")
        lead["date"] = max(o["date"] for o in all_items)
        lead["also"] = [{"source": o["source"], "link": o["link"]} for o in g["others"]]
        stories.append(lead)
    stories.sort(key=lambda s: s["date"], reverse=True)
    return stories


def main() -> None:
    sources = json.loads(SOURCES.read_text(encoding="utf-8"))
    print(f"Leyendo {len(sources)} fuentes…")
    with ThreadPoolExecutor(max_workers=8) as pool:
        fresh = [n for lst in pool.map(read_source, sources) for n in lst]

    # Mezcla con lo ya guardado para no perder noticias que salieron del RSS
    store: dict[str, dict] = {}
    if DATA.exists():
        for n in json.loads(DATA.read_text(encoding="utf-8")):
            store[n["id"]] = n
    for n in fresh:
        store[n["id"]] = n
    cutoff = datetime.now(timezone.utc) - timedelta(hours=KEEP_HOURS)
    now = datetime.now(timezone.utc) + timedelta(minutes=10)
    items = [n for n in store.values()
             if cutoff <= datetime.fromisoformat(n["date"]) <= now]

    DATA.parent.mkdir(exist_ok=True)
    DATA.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")

    stories = cluster(items)
    updated = datetime.now(TZ).strftime("%d-%m-%Y %H:%M")
    payload = {
        "updated": updated,
        "categories": [DEFAULT_CATEGORY] + [c[0] for c in CATEGORIES],
        "sources": sorted({s["name"] for s in sources}),
        "stories": stories,
    }
    page = TEMPLATE.read_text(encoding="utf-8").replace(
        "/*__DATA__*/null", json.dumps(payload, ensure_ascii=False).replace("</", "<\\/"))
    SITE.parent.mkdir(exist_ok=True)
    SITE.write_text(page, encoding="utf-8")
    print(f"Listo: {len(stories)} noticias ({len(items)} artículos) → {SITE}  [{updated}]")


if __name__ == "__main__":
    main()
