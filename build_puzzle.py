"""Daily job: fetch both stores' PriceFull/PromoFull, pick today's product, write puzzle.json.
Run once a day after 07:00 Israel time (Super-Pharm publishes ~07:00). Stdlib only."""
import gzip, json, os, random, re, subprocess, sys, urllib.parse, urllib.request, xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
GP = "https://goodpharm.binaprojects.com"
GP_STORE = "51"
SP = "https://prices.super-pharm.co.il"
ROUNDS, LAUNCH = 3, date(2026, 12, 9)
SP_BRANCH = "סופר-פארם אבן גבירול"
UA = {"User-Agent": "Mozilla/5.0"}


def get(url, data=None):
    return urllib.request.urlopen(urllib.request.Request(url, data=data, headers=UA), timeout=90).read()


def gp_file(prefix):
    body = urllib.parse.urlencode({"WStore": GP_STORE, "WDate": "", "WFileType": "0"}).encode()
    files = json.loads(get(GP + "/MainIO_Hok.aspx", body))  # newest first, capped at 1000 rows
    name = next(f["FileNm"] for f in files if f["FileNm"].startswith(prefix))
    return gzip.decompress(get(f"{GP}/Download/{name}"))


def sp_file(prefix):
    page = get(SP + "/?" + urllib.parse.urlencode({"BranchName-equals": SP_BRANCH})).decode()
    m = re.search(r'href="(/Download/%s[^"]+)"' % prefix, page.replace("&amp;", "&"))  # newest first
    return gzip.decompress(get(SP + m.group(1)))


def items(xml):
    out = {}
    for it in ET.fromstring(xml).iter("Item"):
        g = lambda k: (it.findtext(k) or "").strip()
        out[g("ItemCode")] = {"name": g("ItemName"), "price": float(g("ItemPrice") or 0), "sold": g("LastSaleDateTime")[:10]}
    return out


def promo_codes(xml, today):
    codes = set()
    for p in ET.fromstring(xml).iter("Promotion"):
        if (p.findtext("PromotionStartDateTime") or "")[:10] <= today <= (p.findtext("PromotionEndDateTime") or "")[:10]:
            codes |= {(i.findtext("ItemCode") or "").strip() for i in p.iter("PromotionItem")}
    return codes


nums = lambda t: set(re.findall(r"\d+(?:\.\d+)?", t))
OFF_HOSTS = ["openfoodfacts", "openbeautyfacts", "openproductsfacts"]  # open barcode->image DBs, ~10% coverage


def image(barcode):
    for h in OFF_HOSTS:
        try:
            url = f"https://world.{h}.org/api/v2/product/{barcode}.json?fields=image_front_url"
            d = json.loads(urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "pricedle/0.1"}), timeout=20).read())
            if (d.get("product") or {}).get("image_front_url"):
                return d["product"]["image_front_url"]
        except Exception:
            pass
    return ""


def translate(names):
    """Hebrew -> English product names via the local `claude` CLI; [] on any failure (UI falls back to Hebrew)."""
    prompt = ("Translate these Israeli pharmacy product names from Hebrew to English. Keep brand names in their usual Latin spelling "
              "and keep sizes/units (ml, g, pcs). Reply with only a JSON array of strings, same order:\n" + json.dumps(names, ensure_ascii=False))
    try:
        out = subprocess.run(["claude", "-p", "--model", "haiku", prompt], capture_output=True, text=True, timeout=180).stdout
        en = json.loads(out[out.index("["): out.rindex("]") + 1])
        return en if len(en) == len(names) and all(isinstance(x, str) for x in en) else []
    except Exception as e:
        print("translate failed:", e)
        return []


def add_english(path):  # fill nameEn for rounds that lack it; also retried on later runs if translation failed
    d = json.load(open(path))
    todo = [r for r in d["rounds"] if not r.get("nameEn")]
    for r, en in zip(todo, translate([r["name"] for r in todo])):
        r["nameEn"] = en
    json.dump(d, open(path, "w"), ensure_ascii=False, indent=1)
    open(os.path.join(HERE, "puzzle.js"), "w").write("window.PUZZLE = " + open(path).read() + ";\n")


def main():
    today = date.today().isoformat()
    puzzle_path, used_path = os.path.join(HERE, "puzzle.json"), os.path.join(HERE, "used.json")
    used = json.load(open(used_path)) if os.path.exists(used_path) else []
    js_path = os.path.join(HERE, "puzzle.js")  # script tag works from file://, fetch() doesn't
    if os.path.exists(puzzle_path) and json.load(open(puzzle_path))["date"] == today:
        add_english(puzzle_path)
        return print("already built for", today)

    g, s = items(gp_file("PriceFull")), items(sp_file("PriceFull"))
    promo = promo_codes(gp_file("PromoFull"), today) | promo_codes(sp_file("PromoFull"), today)
    recent = (date.today() - timedelta(days=30)).isoformat()
    base = sorted(
        c for c in g.keys() & s.keys()
        if len(c) >= 12  # barcodes only
        and g[c]["price"] >= 5 and s[c]["price"] >= 5
        and g[c]["sold"] >= recent and s[c]["sold"] >= recent  # popular = recently sold
        and (nums(g[c]["name"]) & nums(s[c]["name"]) or not nums(g[c]["name"]) or not nums(s[c]["name"]))
    )
    cand = [c for c in base if c not in used and c not in promo]  # no promo on either side
    if not cand:
        sys.exit("no candidates left")
    # distribution of (SP - GP) / GP in %, all matched shelf prices; first/last bins are open-ended
    dev = lambda c: (s[c]["price"] - g[c]["price"]) / g[c]["price"] * 100
    lo, step, nb = -40, 10, 14
    counts = [0] * nb
    for c in base:
        counts[min(nb - 1, max(0, int((dev(c) - lo) // step)))] += 1
    dist = {"lo": lo, "step": step, "counts": counts, "total": len(base), "spPricier": sum(dev(c) > 0 for c in base)}
    order = random.Random(today).sample(cand, len(cand))
    if len(order) < ROUNDS:
        sys.exit("not enough candidates left")
    pick, imgs = [], {}
    for k in order[:60]:  # prefer products that have a picture; fill up with text-only ones
        if len(pick) < ROUNDS and (imgs.setdefault(k, image(k))):
            pick.append(k)
    pick += [k for k in order if k not in pick][:ROUNDS - len(pick)]
    rounds = [{"barcode": c, "name": g[c]["name"], "image": imgs.get(c, ""), "gpPrice": g[c]["price"], "spPrice": s[c]["price"], "dev": round(dev(c), 1)} for c in pick]
    json.dump({"date": today, "n": (date.today() - LAUNCH).days + 1, "dist": dist, "rounds": rounds}, open(puzzle_path, "w"), ensure_ascii=False, indent=1)
    json.dump(used + pick, open(used_path, "w"))
    add_english(puzzle_path)
    for r in rounds:
        print(f"{today}: {r['barcode']} {r['name']} gp={r['gpPrice']} sp={r['spPrice']} img={bool(r['image'])} (pool {len(cand)})")


if __name__ == "__main__":
    main()
