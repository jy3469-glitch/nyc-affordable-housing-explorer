"""
NYC Affordable Housing Explorer: build the explorer's data and HTML from the source extracts.

Inputs (inputs/; download_sources.py recreates the extracts from the official sources):
  base_explorer_data.json          data object of the original explorer (HPD/DCP totals, ACS indicators, geometries)
  hpd_buildings_2014_2025.csv      HPD Affordable Housing Production by Building, completed 2014–2025, with coordinates
  chas_2019_2023_t8_nyc_tracts.csv HUD CHAS 2019–2023 Table 8, NYC tracts
  acs_2020_2024_rent_hhsize_tracts.csv  ACS 2020–24 B25063 gross-rent bins, B25064, B25009 renter household size
  acs_2015_2019_rent_tracts2010.csv     ACS 2015–19 B25063 bins on 2010 tracts
  tract_rel_2020_2010_nyc.csv      Census 2020↔2010 tract relationship (land-area overlap)
  region_counties_cb2023.json      Census cartographic county boundaries around NYC (context basemap)

Outputs (out/):
  explorer_data.json               data object read by the page
  nyc_housing_explorer.html        single file, libraries and data inlined (works offline)
  site/index.html + site/data.json version that loads libraries from a CDN and data.json beside it

Run:  python build_explorer.py            (needs shapely; the standalone HTML also needs the two
                                          library files, see LIB_* below or pass --cdn to skip inlining)
"""
import argparse, csv, json, os, sys, urllib.request
from collections import defaultdict
from shapely.geometry import shape, mapping, Point, Polygon, MultiPolygon, box
from shapely.ops import unary_union
from shapely.strtree import STRtree

from variable_info import INFO

HERE = os.path.dirname(os.path.abspath(__file__))
IN = os.path.join(HERE, "inputs")
OUT = os.path.join(HERE, "out")
MIN_DEN = 50                       # minimum households behind a ratio
CPI19, CPI24 = 255.657, 313.689    # CPI-U, U.S. city average, annual averages (BLS)
EDGES = [0, 100, 150, 200, 250, 300, 350, 400, 450, 500, 550, 600, 650, 700, 750, 800, 900,
         1000, 1250, 1500, 2000, 2500, 3000, 3500, None]   # ACS B25063 gross-rent bins
FAST_TRACK = [("BK10", "Bay Ridge, Dyker Heights"), ("BK12", "Borough Park, Kensington"), ("BK18", "Canarsie, Flatlands"),
              ("MN07", "Upper West Side"), ("MN08", "Upper East Side, Roosevelt Island"), ("QN04", "Corona, Elmhurst"),
              ("QN05", "Ridgewood, Maspeth, Middle Village"), ("QN10", "South Ozone Park, Howard Beach"),
              ("QN11", "Auburndale, Bayside, Douglaston"), ("QN13", "Queens Village, Bellerose, Rosedale"),
              ("SI02", "Mid-Island"), ("SI03", "South Shore")]   # announced Oct 1, 2026; in effect Jan 1, 2027
LIB_URLS = {"leaflet.js": "https://cdn.jsdelivr.net/npm/leaflet@1.9.4/dist/leaflet.js",
            "leaflet.css": "https://cdn.jsdelivr.net/npm/leaflet@1.9.4/dist/leaflet.css",
            "plotly-basic.min.js": "https://cdn.jsdelivr.net/npm/plotly.js-basic-dist-min@2.35.2/plotly-basic.min.js"}


def rnd(geom, nd=5):
    def r(c):
        if isinstance(c[0], (int, float)): return [round(c[0], nd), round(c[1], nd)]
        return [r(x) for x in c]
    m = mapping(geom); return {"type": m["type"], "coordinates": r(m["coordinates"])}


def read_csv(name):
    return list(csv.DictReader(open(os.path.join(IN, name), newline="")))


# ---------------------------------------------------------------------------- base data + geometry
D = json.load(open(os.path.join(IN, "base_explorer_data.json")))
OK = [v["key"] for v in D["vars"]]
tracts = D["scales"]["Tract"]["features"]
tid = [f["properties"]["id"] for f in tracts]
tgeom = [shape(f["geometry"]) for f in tracts]
ttree = STRtree(tgeom)

def tract_of(lon, lat):
    """Tract containing the point; nearest tract within 0.0008° (about 70–90 m) for points on shorelines and boundaries."""
    p = Point(lon, lat)
    for i in ttree.query(p):
        if tgeom[i].covers(p): return tid[i]
    i = ttree.nearest(p)
    return tid[i] if tgeom[i].distance(p) < 0.0008 else None

def tract_to(scale):
    """2020 tracts nest in NTAs and CDTAs: assign each by a point inside it."""
    feats = D["scales"][scale]["features"]; g = [shape(f["geometry"]) for f in feats]; tr = STRtree(g); out = {}
    for t, tg in zip(tid, tgeom):
        p = tg.representative_point(); hit = [i for i in tr.query(p) if g[i].covers(p)]
        out[t] = feats[hit[0]]["properties"]["id"] if hit else None
    return out
T2 = {"NTA": tract_to("NTA"), "CDTA": tract_to("CDTA")}

# ---------------------------------------------------------------------------- raw tract counts
RB24 = [f"a{i}" for i in range(24)]; RB19 = [f"o{i}" for i in range(24)]
RAW = ["nc1", "nc2", "nc3", "pr1", "pr2", "pr3", "r1", "r2", "r3", "b1", "b2", "b3", "hh",
       "st", "br1", "br2", "br3", "brunk", "hs1", "hs2", "hs34", "hs5", "rent_hh"] + RB24 + RB19
raw_t = {t: dict.fromkeys(RAW, 0) for t in tid}

# HPD buildings -> tracts (internal coordinates first, public ones as fallback)
for r in read_csv("hpd_buildings_2014_2025.csv"):
    t = (tract_of(float(r["lon_i"]), float(r["lat_i"])) if float(r["lat_i"]) else None) or tract_of(float(r["lon"]), float(r["lat"]))
    if t is None: continue
    pre = "nc" if r["type"] == "N" else "pr"
    for j, k in enumerate(["eli", "vli", "li"], 1): raw_t[t][f"{pre}{j}"] += int(r[k])
    if r["type"] == "N":
        x = raw_t[t]
        x["st"] += int(r["studio"]); x["br1"] += int(r["br1"]); x["br2"] += int(r["br2"])
        x["br3"] += int(r["br3"]) + int(r["br4"]) + int(r["br5"]) + int(r["br6"]); x["brunk"] += int(r["brunk"])

# CHAS Table 8: renter households by HAMFI band and cost burden; all occupied households
for r in read_csv("chas_2019_2023_t8_nyc_tracts.csv"):
    if r["geoid"] not in raw_t: continue
    c = {k: int(v) for k, v in r.items() if k != "geoid"}
    raw_t[r["geoid"]].update(r1=c["r1"], r2=c["r2"], r3=c["r3"], hh=c["hh"],
                             b1=c["r1b30"] + c["r1b50"], b2=c["r2b30"] + c["r2b50"], b3=c["r3b30"] + c["r3b50"])

num = lambda x: max(int(float(x)), 0) if x not in (".", "", None) else 0
OFFICIAL24 = {}
for r in read_csv("acs_2020_2024_rent_hhsize_tracts.csv"):
    g = r["geoid"]
    if g not in raw_t: continue
    x = raw_t[g]; x["rent_hh"] = num(r["cash_rent_hh"])
    for i in range(24): x[f"a{i}"] = num(r[f"bin{i:02d}"])
    med = float(r["median_gross_rent_official"]); OFFICIAL24[g] = med if med > 0 else None
    x.update(hs1=num(r["renter_1p"]), hs2=num(r["renter_2p"]), hs34=num(r["renter_3p"]) + num(r["renter_4p"]),
             hs5=num(r["renter_5p"]) + num(r["renter_6p"]) + num(r["renter_7p_plus"]))

# ACS 2015–19 bins live on 2010 tracts: allocate to 2020 tracts by share of the 2010 tract's land area
old = {r["geoid10"]: [num(r[f"bin{i:02d}"]) for i in range(24)] for r in read_csv("acs_2015_2019_rent_tracts2010.csv")}
for r in read_csv("tract_rel_2020_2010_nyc.csv"):
    t20, t10, a10, part = r["geoid20"], r["geoid10"], float(r["arealand_tract10"] or 0), float(r["arealand_part"] or 0)
    if t20 in raw_t and t10 in old and a10 > 0:
        for i, v in enumerate(old[t10]): raw_t[t20][f"o{i}"] += v * part / a10

raw = {"Tract": raw_t}
for sc in ["NTA", "CDTA"]:
    acc = defaultdict(lambda: dict.fromkeys(RAW, 0))
    for t in tid:
        if T2[sc][t]:
            for k in RAW: acc[T2[sc][t]][k] += raw_t[t][k]
    raw[sc] = acc
city_raw = dict.fromkeys(RAW, 0)
for t in tid:
    for k in RAW: city_raw[k] += raw_t[t][k]

def median_from_bins(r, pre):
    """Median by linear interpolation within ACS gross-rent bins. Returns (value, top-coded)."""
    counts = [r[f"{pre}{i}"] for i in range(24)]; n = sum(counts)
    if n <= 0: return None, False
    half, cum = n / 2, 0
    for i, c in enumerate(counts):
        if cum + c >= half and c > 0:
            lo, hi = EDGES[i], EDGES[i + 1]
            if hi is None: return 3500.0, True
            return round(lo + (half - cum) / c * (hi - lo), 0), False
        cum += c
    return None, False

# ---------------------------------------------------------------------------- variable definitions
P = "completed 2014–2025 (HPD Affordable Housing Production by Building)"
CH = "HUD CHAS 2019–2023, Table 8"
def HHN(what):
    return (f"{what} per 1,000 households",
            f"Per 1,000 occupied households ({CH}). Hidden when an area has fewer than {MIN_DEN} households or under 100 residents.")
def BANDN(what, band):
    return (f"{what} per 1,000 renter households {band} HAMFI",
            f"Divided by renter households in the matching income band ({CH}) × 1,000. Flow (12 years of units) over a stock, "
            f"so compare areas or bands; it is not a share of need met. Hidden when the band has fewer than {MIN_DEN} renter households.")

G = {"all": "Supply · All new housing", "band": "Supply · Affordable units by income band", "size": "Supply · Affordable units by size",
     "pres": "Supply · Preservation", "rent": "Need · Renters by income band", "burd": "Need · Cost burden",
     "hhs": "Need · Renters by household size", "mkt": "Market · Rents", "ctx": "Context"}
SZ = "Unit size"
# (key, label or None to keep, group, fmt or None to keep, note or None to keep, source, normalized twin)
#   source: ("old", key) | ("raw", key) | ("fn", name);  twin: (label, note, numerator source, denominator raw key)
VARS = [
 ("dcp_new_units", None, G["all"], None, None, ("old", "dcp_new_units"), HHN("All new housing units (DCP)") + (("old", "dcp_new_units"), "hh")),
 ("hpd_nc_units", "HPD affordable units — new construction", G["all"], None, None, ("old", "hpd_nc_units"),
   HHN("HPD affordable new-construction units") + (("old", "hpd_nc_units"), "hh")),
 ("afford_ratio", None, G["all"], None, None, ("old", "afford_ratio"), None),
 ("ami_nc_eli", "ELI units (0–30% AMI) — new construction", G["band"], "count", f"Extremely-low-income units in New Construction buildings {P}.",
   ("raw", "nc1"), BANDN("ELI new units", "≤30%") + (("raw", "nc1"), "r1")),
 ("ami_nc_vli", "VLI units (31–50% AMI) — new construction", G["band"], "count", f"Very-low-income units in New Construction buildings {P}.",
   ("raw", "nc2"), BANDN("VLI new units", "30–50%") + (("raw", "nc2"), "r2")),
 ("ami_nc_li", "LI units (51–80% AMI) — new construction", G["band"], "count", f"Low-income units in New Construction buildings {P}.",
   ("raw", "nc3"), BANDN("LI new units", "50–80%") + (("raw", "nc3"), "r3")),
 ("deep_afford_pct", None, G["band"], None, None, ("old", "deep_afford_pct"), None),
 ("eli_share_units", "0–30% share of new 0–80% AMI units (%)", G["band"], "pct",
   "ELI ÷ (ELI + VLI + LI) new-construction units. Hidden when fewer than 20 such units.", ("fn", "eli_share_units"), None),
 ("hpd_st", "Studio units — HPD new construction", G["size"], "count", f"Studios among HPD-counted units in New Construction buildings {P}.",
   ("raw", "st"), HHN("HPD new studio units") + (("raw", "st"), "hh")),
 ("hpd_br1", "1-bedroom units — HPD new construction", G["size"], "count", f"1-bedroom HPD-counted units, New Construction {P}.",
   ("raw", "br1"), HHN("HPD new 1-bedroom units") + (("raw", "br1"), "hh")),
 ("hpd_br2", "2-bedroom units — HPD new construction", G["size"], "count", f"2-bedroom HPD-counted units, New Construction {P}.",
   ("raw", "br2"), HHN("HPD new 2-bedroom units") + (("raw", "br2"), "hh")),
 ("hpd_br3", "3+ bedroom units — HPD new construction", G["size"], "count", f"3-, 4-, 5- and 6-bedroom HPD-counted units, New Construction {P}.",
   ("raw", "br3"), HHN("HPD new 3+ bedroom units") + (("raw", "br3"), "hh")),
 ("hpd_pres_units", "HPD affordable units — preservation", G["pres"], None, None, ("old", "hpd_pres_units"),
   HHN("HPD affordable preservation units") + (("old", "hpd_pres_units"), "hh")),
 ("ami_pr_eli", "ELI units (0–30% AMI) — preservation", G["pres"], "count", f"Preservation buildings {P}. Mostly existing, occupied units.",
   ("raw", "pr1"), BANDN("ELI preserved units", "≤30%") + (("raw", "pr1"), "r1")),
 ("ami_pr_vli", "VLI units (31–50% AMI) — preservation", G["pres"], "count", f"Preservation buildings {P}.",
   ("raw", "pr2"), BANDN("VLI preserved units", "30–50%") + (("raw", "pr2"), "r2")),
 ("ami_pr_li", "LI units (51–80% AMI) — preservation", G["pres"], "count", f"Preservation buildings {P}.",
   ("raw", "pr3"), BANDN("LI preserved units", "50–80%") + (("raw", "pr3"), "r3")),
 ("chas_r1", "Renter households ≤30% HAMFI", G["rent"], "count", f"{CH}.", ("raw", "r1"), HHN("Renter households ≤30% HAMFI") + (("raw", "r1"), "hh")),
 ("chas_r2", "Renter households 30–50% HAMFI", G["rent"], "count", f"{CH}.", ("raw", "r2"), HHN("Renter households 30–50% HAMFI") + (("raw", "r2"), "hh")),
 ("chas_r3", "Renter households 50–80% HAMFI", G["rent"], "count", f"{CH}.", ("raw", "r3"), HHN("Renter households 50–80% HAMFI") + (("raw", "r3"), "hh")),
 ("eli_share_need", "≤30% share of renter households under 80% HAMFI (%)", G["rent"], "pct",
   f"CHAS renter households ≤30% HAMFI ÷ renter households ≤80% HAMFI. Hidden when fewer than {MIN_DEN} such households.",
   ("fn", "eli_share_need"), None),
 ("chas_b1", "Cost-burdened renters ≤30% HAMFI", G["burd"], "count", f"Renter households paying more than 30% of income for housing ({CH}).",
   ("raw", "b1"), BANDN("Cost-burdened renters", "≤30%") + (("raw", "b1"), "r1")),
 ("chas_b2", "Cost-burdened renters 30–50% HAMFI", G["burd"], "count", f"Renter households paying more than 30% of income for housing ({CH}).",
   ("raw", "b2"), BANDN("Cost-burdened renters", "30–50%") + (("raw", "b2"), "r2")),
 ("chas_b3", "Cost-burdened renters 50–80% HAMFI", G["burd"], "count", f"Renter households paying more than 30% of income for housing ({CH}).",
   ("raw", "b3"), BANDN("Cost-burdened renters", "50–80%") + (("raw", "b3"), "r3")),
 ("rent_burden_pct", None, G["burd"], None, None, ("old", "rent_burden_pct"), None),
 ("severe_rent_burden_pct", None, G["burd"], None, None, ("old", "severe_rent_burden_pct"), None),
 ("hs1", "1-person renter households", G["hhs"], "count", "Renter-occupied households with 1 person (ACS 2020–2024, B25009).",
   ("raw", "hs1"), HHN("1-person renter households") + (("raw", "hs1"), "hh")),
 ("hs2", "2-person renter households", G["hhs"], "count", "Renter-occupied households with 2 people (ACS 2020–2024, B25009).",
   ("raw", "hs2"), HHN("2-person renter households") + (("raw", "hs2"), "hh")),
 ("hs34", "3–4 person renter households", G["hhs"], "count", "Renter-occupied households with 3 or 4 people (ACS 2020–2024, B25009).",
   ("raw", "hs34"), HHN("3–4 person renter households") + (("raw", "hs34"), "hh")),
 ("hs5", "5+ person renter households", G["hhs"], "count", "Renter-occupied households with 5 or more people (ACS 2020–2024, B25009).",
   ("raw", "hs5"), HHN("5+ person renter households") + (("raw", "hs5"), "hh")),
 ("med_rent", "Median gross rent, 2020–2024", G["mkt"], "rent",
   "Median monthly gross rent (contract rent plus utilities) of renter households paying cash rent, interpolated from ACS B25063 rent bins. $3,500 = $3,500 or more (top-coded).",
   ("fn", "med_rent"), None),
 ("rent_growth", "Median gross rent change, 2015–19 → 2020–24 (%)", G["mkt"], "pct",
   "Nominal % change between two non-overlapping ACS 5-year periods. Hidden when either median is top-coded or either period has fewer than 100 cash-rent households.",
   ("fn", "rent_growth"), None),
 ("rent_growth_real", "Median gross rent change after inflation (%)", G["mkt"], "pct",
   "Same change after converting 2015–19 rents to 2024 dollars with CPI-U (U.S. city average, 2019→2024 annual averages: +22.7%). Negative = rents rose less than general prices.",
   ("fn", "rent_growth_real"), None),
] + [(k, None, G["ctx"], None, None, ("old", k), None) for k in ["population", "mean_income", "poverty_pct", "renter_pct"]]

old_meta = {v["key"]: v for v in D["vars"]}
out_vars = []
for key, label, grp, fm, note, src, twin in VARS:
    o = old_meta.get(key, {})
    v = {"key": key, "label": label or o["label"], "group": grp, "fmt": fm or o["fmt"], "note": note or o["note"]}
    if twin: v["norm"] = key + "__n"
    out_vars.append(v)
    if twin:
        out_vars.append({"key": key + "__n", "label": twin[0], "group": grp, "fmt": "rate", "note": twin[1], "normOf": key})

def compute(r, oldv, pop):
    ok = pop is not None and pop >= 100
    vals = []
    for key, label, grp, fm, note, src, twin in VARS:
        if src[0] == "old":
            base = oldv[OK.index(src[1])] if oldv is not None else None
        elif src[0] == "raw":
            base = r[src[1]]
        elif src[1] == "med_rent":
            m24, _ = median_from_bins(r, "a"); base = m24 if ok and r["rent_hh"] >= MIN_DEN else None
        elif src[1] in ("rent_growth", "rent_growth_real"):
            m24, top24 = median_from_bins(r, "a"); m19, top19 = median_from_bins(r, "o")
            n19 = sum(r[f"o{i}"] for i in range(24))
            good = ok and m24 and m19 and not top24 and not top19 and r["rent_hh"] >= 100 and n19 >= 100
            f = 1 if src[1] == "rent_growth" else CPI24 / CPI19
            base = round(100 * (m24 / (m19 * f) - 1), 2) if good else None
        elif src[1] == "eli_share_units":
            u = r["nc1"] + r["nc2"] + r["nc3"]; base = round(100 * r["nc1"] / u, 2) if ok and u >= 20 else None
        else:  # eli_share_need
            h = r["r1"] + r["r2"] + r["r3"]; base = round(100 * r["r1"] / h, 2) if ok and h >= MIN_DEN else None
        vals.append(base)
        if twin:
            n = oldv[OK.index(twin[2][1])] if twin[2][0] == "old" else r[twin[2][1]]
            den = r[twin[3]]
            vals.append(round(1000 * n / den, 2) if ok and n is not None and den >= MIN_DEN else None)
    return vals

for sc in ["Tract", "NTA", "CDTA"]:
    for f in D["scales"][sc]["features"]:
        p = f["properties"]; oldv = p["v"]
        p["v"] = compute(raw[sc].get(p["id"]) or dict.fromkeys(RAW, 0), oldv, oldv[OK.index("population")])
D["city"] = compute(city_raw, D["city"], 10 ** 7)
D["vars"] = out_vars
D["info"] = {k: {"why": w, "src": s} for k, (w, s) in INFO.items() if k in {v["key"] for v in out_vars}}
D["meta"].update(chas="HUD CHAS 2019–2023 (ACS 5-year), Table 8", chas_min_den=MIN_DEN, cpi="CPI-U 2019=255.657, 2024=313.689",
                 fasttrack="NYC DCP / Mayor's Office, announced Oct 1, 2026; in effect Jan 1, 2027. Drawn with CDTA boundaries.")

# ---------------------------------------------------------------------------- basemap, Fast Track, neighbours
by = defaultdict(list)
for f in tracts: by[f["properties"]["boro"]].append(shape(f["geometry"]).buffer(0.00005))
land = []
for b, gs in by.items():
    u = unary_union(gs).buffer(-0.00005).simplify(0.00015, preserve_topology=True); c = u.representative_point()
    land.append({"type": "Feature", "properties": {"name": b, "lp": [round(c.y, 4), round(c.x, 4)]}, "geometry": rnd(u)})
D["basemap"] = {"type": "FeatureCollection", "features": land}

cd = {f["properties"]["id"]: f for f in D["scales"]["CDTA"]["features"]}
ft = [{"type": "Feature", "properties": {"id": c, "name": n}, "geometry": rnd(shape(cd[c]["geometry"]).buffer(0))} for c, n in FAST_TRACK]
D["fasttrack"] = {"type": "FeatureCollection", "features": ft}
ftg = [shape(f["geometry"]) for f in ft]; ftid = [c for c, _ in FAST_TRACK]; fttree = STRtree(ftg)
for sc in ["Tract", "NTA", "CDTA"]:
    for f in D["scales"][sc]["features"]:
        p = f["properties"]; p.pop("ft", None)
        if sc == "CDTA":
            if p["id"] in ftid: p["ft"] = p["id"]
            continue
        pt = shape(f["geometry"]).representative_point()
        hit = [ftid[i] for i in fttree.query(pt) if ftg[i].covers(pt)]
        if hit: p["ft"] = hit[0]

NYC_COUNTIES = {"36005", "36047", "36061", "36081", "36085"}
BB = box(-74.75, 40.30, -73.20, 41.25)
def county_geom(rings):   # shapefile rings: outer clockwise, holes counter-clockwise
    outers, holes = [], []
    for r in rings: (holes if Polygon(r).exterior.is_ccw else outers).append(Polygon(r).buffer(0))
    g = unary_union(outers)
    return g.difference(unary_union(holes)) if holes else g
def polys_only(g):
    if isinstance(g, (Polygon, MultiPolygon)): return g
    return unary_union([x for x in getattr(g, "geoms", []) if isinstance(x, (Polygon, MultiPolygon))])
nbr = []
for c in json.load(open(os.path.join(IN, "region_counties_cb2023.json"))):
    if c["st"] + c["co"] in NYC_COUNTIES: continue
    g = polys_only(county_geom(c["rings"]).intersection(BB)).simplify(0.0006, preserve_topology=True)
    if g.is_empty: continue
    pt = g.representative_point()
    nbr.append({"type": "Feature", "properties": {"name": c["name"], "st": c["st"], "lp": [round(pt.y, 3), round(pt.x, 3)]}, "geometry": rnd(g, 4)})
D["surround"] = {"type": "FeatureCollection", "features": nbr}

# ---------------------------------------------------------------------------- write data + HTML
def build_html(cdn_only=False):
    os.makedirs(OUT, exist_ok=True)
    data = json.dumps(D, ensure_ascii=False, separators=(",", ":"))
    open(os.path.join(OUT, "explorer_data.json"), "w").write(data)
    tpl = open(os.path.join(HERE, "explorer_template.html")).read()
    err = ('<script>window.addEventListener("error", e => { const m = document.getElementById("map");\n'
           '  if (m && !m.dataset.err) { m.dataset.err = 1; m.insertAdjacentHTML("afterbegin", `<div style="position:absolute;z-index:9999;top:8px;left:8px;right:8px;padding:10px;background:#fff3f0;border:1px solid #e0a39a;border-radius:8px;font:13px sans-serif;color:#7a1f12">Something went wrong while drawing the map: ${String(e.message).replace(/</g,"&lt;")}</div>`); } });</script>\n')
    tpl = tpl.replace("<title>NYC Housing Explorer</title>", "<title>NYC Affordable Housing Explorer</title>").replace("<body>\n", "<body>\n" + err, 1)
    cdn = {"leaflet.css": '<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/leaflet@1.9.4/dist/leaflet.css">',
           "leaflet.js": '<script src="https://cdn.jsdelivr.net/npm/leaflet@1.9.4/dist/leaflet.js"></script>',
           "plotly": '<script src="https://cdn.jsdelivr.net/npm/plotly.js-dist-min@2.35.2/plotly.min.js"></script>'}
    # 1) single offline file: libraries + data inlined
    st = tpl
    if not cdn_only:
        lib = lambda n: lib_text(n)
        st = st.replace(cdn["leaflet.css"], "<style>/* Leaflet 1.9.4 (BSD-2-Clause) */\n" + lib("leaflet.css") + "</style>")
        st = st.replace(cdn["leaflet.js"], "<script>/* Leaflet 1.9.4 (BSD-2-Clause) */\n" + lib("leaflet.js") + "</script>")
        st = st.replace(cdn["plotly"], "<script>/* plotly.js basic 2.35.2 (MIT) */\n" + lib("plotly-basic.min.js") + "</script>")
    open(os.path.join(OUT, "nyc_housing_explorer.html"), "w").write(st.replace("const D = __DATA__;", "const D = " + data + ";"))
    # 2) hosted version: CDN libraries, data.json fetched beside the page
    i = tpl.index("<script>\nconst D = __DATA__;"); j = tpl.index("</script>", i)
    body = tpl[i + len("<script>\nconst D = __DATA__;"):j]
    loader = ('<div id="loading" style="position:fixed;inset:0;display:flex;align-items:center;justify-content:center;background:rgba(234,245,252,.85);z-index:5000;font:600 15px sans-serif;color:#0b4a75">Loading data…</div>\n'
              '<script>\n(async () => {\nconst D = await fetch("data.json").then(r => r.json());\ndocument.getElementById("loading").remove();\n')
    os.makedirs(os.path.join(OUT, "site"), exist_ok=True)
    open(os.path.join(OUT, "site", "index.html"), "w").write(tpl[:i] + loader + body + "\n})();\n" + tpl[j:])
    open(os.path.join(OUT, "site", "data.json"), "w").write(data)

def lib_text(name):
    """Library file from lib/ (downloaded once from jsdelivr if missing)."""
    path = os.path.join(HERE, "lib", name)
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        print("downloading", LIB_URLS[name]); urllib.request.urlretrieve(LIB_URLS[name], path)
    return open(path, encoding="utf-8").read()

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--cdn", action="store_true", help="do not inline the libraries")
    a = ap.parse_args()
    build_html(cdn_only=a.cdn)
    K = [v["key"] for v in D["vars"]]
    print("variables:", len(K), "| NYC: HPD NC units", D["city"][K.index("hpd_nc_units")],
          "| median gross rent", D["city"][K.index("med_rent")], "| rent change %", D["city"][K.index("rent_growth")])
    print("wrote", os.path.join(OUT, "nyc_housing_explorer.html"))
