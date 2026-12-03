import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

OUT_DIR = Path("static/assets/logos")
OUT_DIR.mkdir(parents=True, exist_ok=True)

# Seluruh 67 tim dari portal_data.py & app.py
TEAMS = {
    "AG": "All Gamers",
    "AKA": "AKA HERO",
    "AZR": "Azure GC",
    "BAR": "Barça eSports",
    "BBL": "BBL Esports",
    "BLG": "Bilibili Gaming",
    "C9": "Cloud9",
    "CGN": "CGN Esports",
    "DFM": "DetonatioN FocusMe",
    "DIV1": "Division One",
    "DNS": "DNSTY",
    "DRG": "Dragon Ranger Gaming",
    "DRX": "DRX",
    "EDG": "EDward Gaming",
    "EGA": "Evil Geniuses Academy",
    "F9": "F9 EICAR",
    "FF": "Fire Flux Esports",
    "FKS": "FOKUS",
    "FLC": "Team Falcons Vega",
    "FNC": "FNATIC",
    "FPX": "FunPlus Phoenix",
    "FS": "FULL SENSE",
    "GEN": "Gen.G Esports",
    "HGE": "HGE Esport",
    "INS": "Insomnia",
    "IVY": "IVY",
    "KRU": "KRÜ BLAZE",
    "KRÜ": "KRÜ Esports",
    "LEV": "Leviatán",
    "LPQ": "Lost Puppies Quackers",
    "M80": "M80",
    "MIBR": "MIBR GC",
    "NBG": "Nightblood Gaming",
    "NOV": "NOVO Esports",
    "NRG": "NRG",
    "NS": "Nongshim Red Force",
    "NUX": "Nuxeria Esport",
    "OLM": "Olimpo Gold",
    "OTK": "Otakar Esports",
    "PAY": "Paysandu Esports",
    "PGN": "Pigeons",
    "PRX": "Paper Rex",
    "QOR": "QoR",
    "RBN": "REBORN",
    "RBT": "Ramboot Club",
    "RDL": "RIDDLE ORDER",
    "REM": "Remo Esports",
    "RGN": "REIGNITE FOXX",
    "ROSE": "ROSE",
    "RRQ": "Rex Regum Qeon",
    "RZN": "RIZON",
    "SEN": "Sentinels",
    "SRB": "Shopify Rebellion Black",
    "SRG": "Shopify Rebellion Gold",
    "T1": "T1",
    "TE": "Trace Esports",
    "TEC": "Titan Esports Club",
    "TL": "Team Liquid",
    "TLB": "Team Liquid Brazil",
    "TRN": "TRENTITAS",
    "TYL": "TYLOO",
    "UND": "Underhounds",
    "VIT": "Team Vitality",
    "VKS": "Vivo Keyd Stars",
    "WEC": "WEC C",
    "WOL": "Wolves Esports",
    "XLG": "XLG Esports",
}

HEADERS = {
    "User-Agent": "META-PORTAL-AssetFetcher/1.0 (Student IMK Project)",
    "Accept": "application/json",
}


def find_liquipedia_logo_url(team_name: str) -> str | None:
    for suffix in ("allmode", "lightmode", "darkmode", ""):
        query = f"{team_name} {suffix}".strip()
        params = urllib.parse.urlencode({
            "action": "query",
            "generator": "search",
            "gsrsearch": f"File:{query}",
            "gsrnamespace": "6",
            "gsrlimit": "3",
            "prop": "imageinfo",
            "iiprop": "url",
            "format": "json",
        })
        api_url = f"https://liquipedia.net/valorant/api.php?{params}"
        req = urllib.request.Request(api_url, headers=HEADERS)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            pages = data.get("query", {}).get("pages", {})
            for page in pages.values():
                title = page.get("title", "").lower()
                if any(k in title for k in ("logo", "allmode", "lightmode", "darkmode")):
                    info = page.get("imageinfo", [])
                    if info and info[0].get("url"):
                        return info[0]["url"]
        except Exception:
            pass
        time.sleep(2.1)  # Jeda sesuai aturan rate-limit Liquipedia API
    return None


def write_fallback_svg(code: str, path: Path) -> None:
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128">
  <rect width="128" height="128" rx="20" fill="#1e252b"/>
  <text x="50%" y="54%" dominant-baseline="middle" text-anchor="middle"
        fill="#ffffff" font-family="Arial, sans-serif" font-weight="700" font-size="34">{code}</text>
</svg>"""
    path.write_text(svg, encoding="utf-8")


for code, name in TEAMS.items():
    png_path = OUT_DIR / f"{code}.png"
    svg_path = OUT_DIR / f"{code}.svg"
    if png_path.exists():
        print(f"[SKIP] {code} sudah ada")
        continue

    url = find_liquipedia_logo_url(name)
    if url:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": HEADERS["User-Agent"]})
            with urllib.request.urlopen(req, timeout=15) as resp:
                png_path.write_bytes(resp.read())
            print(f"[OK]   {code:5s} -> {png_path.name}")
            continue
        except Exception as e:
            print(f"[ERR]  {code:5s} gagal unduh ({e})")

    write_fallback_svg(code, svg_path)
    print(f"[SVG]  {code:5s} -> {svg_path.name} (fallback)")