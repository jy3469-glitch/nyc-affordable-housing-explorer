"""
Download the official sources and write the extracts in inputs/ that build_explorer.py reads.

  python download_sources.py --base path/to/original_explorer.html   # notebook output with `const D = {...};`
  python download_sources.py --only hpd chas                          # rerun some steps

Sources (all public, no API key):
  hpd       NYC Open Data, HPD Affordable Housing Production by Building (hg8x-zxpr), Socrata API
  chas      HUD CHAS 2019–2023, census tracts (2019thru2023-140-csv.zip, ~220 MB)
  acs24     Census ACS 2020–2024 5-year table-based summary files: B25063, B25064, B25009 (national, ~170 MB total)
  acs19     Census ACS 2015–2019 5-year summary file, New York, sequence 0114 + geography file
  rel       Census 2020↔2010 tract relationship file, New York
  counties  Census cartographic boundary file, counties 1:500k, 2023 (~12 MB)
Large files are cached in cache/ so a rerun does not download them again.
Needs: requests, pyshp  (pip install requests pyshp)
"""
import argparse, csv, io, json, os, re, sys, zipfile
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
IN = os.path.join(HERE, "inputs"); CACHE = os.path.join(HERE, "cache")
NYC_COUNTIES = ("005", "047", "061", "081", "085")
PERIOD = ("2014-01-01T00:00:00", "2025-12-31T23:59:59")


def cached(url, name):
    """Download url to cache/name once (streamed) and return the local path."""
    os.makedirs(CACHE, exist_ok=True); path = os.path.join(CACHE, name)
    if not os.path.exists(path):
        print("downloading", url)
        with requests.get(url, stream=True, timeout=600) as r:
            r.raise_for_status()
            with open(path + ".part", "wb") as f:
                for chunk in r.iter_content(1 << 20): f.write(chunk)
        os.replace(path + ".part", path)
    return path


def write_csv(name, header, rows):
    os.makedirs(IN, exist_ok=True)
    with open(os.path.join(IN, name), "w", newline="") as f:
        w = csv.writer(f); w.writerow(header); w.writerows(rows)
    print("wrote", name, len(rows), "rows")


# ---------------------------------------------------------------------------- base explorer data
def base(html_path):
    """The original explorer embeds its data as `const D = {...};`."""
    s = open(html_path, encoding="utf-8").read()
    i = s.index("const D = ") + len("const D = ")
    D, _ = json.JSONDecoder().raw_decode(s[i:])
    json.dump(D, open(os.path.join(IN, "base_explorer_data.json"), "w"), ensure_ascii=False, separators=(",", ":"))
    print("wrote base_explorer_data.json:", len(D["vars"]), "variables")


# ---------------------------------------------------------------------------- HPD buildings
HPD_COLS = ["reporting_construction_type", "latitude", "longitude", "latitude_internal", "longitude_internal", "census_tract",
            "extremely_low_income_units", "very_low_income_units", "low_income_units", "all_counted_units",
            "studio_units", "_1_br_units", "_2_br_units", "_3_br_units", "_4_br_units", "_5_br_units", "_6_br_units", "unknown_br_units"]

def hpd_rows(records):
    g = lambda r, k: r.get(k) or 0
    out = []
    for r in records:
        out.append([r["reporting_construction_type"][0], f'{float(r["latitude"]):.5f}', f'{float(r["longitude"]):.5f}',
                    g(r, "extremely_low_income_units"), g(r, "very_low_income_units"), g(r, "low_income_units"), g(r, "all_counted_units"),
                    f'{float(r.get("latitude_internal") or 0):.6f}', f'{float(r.get("longitude_internal") or 0):.6f}', r.get("census_tract", ""),
                    g(r, "studio_units"), g(r, "_1_br_units"), g(r, "_2_br_units"), g(r, "_3_br_units"),
                    g(r, "_4_br_units"), g(r, "_5_br_units"), g(r, "_6_br_units"), g(r, "unknown_br_units")])
    return out

def hpd():
    url = "https://data.cityofnewyork.us/resource/hg8x-zxpr.json"
    where = f"building_completion_date between '{PERIOD[0]}' and '{PERIOD[1]}' AND latitude IS NOT NULL"
    recs = requests.get(url, params={"$select": ",".join(HPD_COLS), "$where": where, "$limit": 50000,
                                     "$order": "building_id"}, timeout=120).json()
    write_csv("hpd_buildings_2014_2025.csv",
              ["type", "lat", "lon", "eli", "vli", "li", "all", "lat_i", "lon_i", "ct", "studio", "br1", "br2", "br3", "br4", "br5", "br6", "brunk"],
              hpd_rows(recs))


# ---------------------------------------------------------------------------- CHAS Table 8
CHAS_EST = {"own1": 3, "own2": 16, "own3": 29, "r_all": 68, "r1": 69, "r1b30": 73, "r1b50": 76, "r2": 82, "r2b30": 86, "r2b50": 89,
            "r3": 95, "r3b30": 99, "r3b50": 102}

def chas_rows(table8_text):
    rdr = csv.DictReader(io.StringIO(table8_text)); out = []
    for r in rdr:
        if r["st"].zfill(2) != "36" or r["cnty"].zfill(3) not in NYC_COUNTIES: continue
        g = r["geoid"].split("US")[-1]
        out.append([g] + [r[f"T8_est{n}"] for n in CHAS_EST.values()] + [r[f"T8_moe{n}"] for n in (69, 82, 95)] + [r["T8_est1"], r["T8_moe1"]])
    return out

def chas():
    z = zipfile.ZipFile(cached("https://www.huduser.gov/portal/datasets/cp/2019thru2023-140-csv.zip", "chas_2019thru2023_140.zip"))
    name = next(n for n in z.namelist() if n.endswith("Table8.csv"))
    write_csv("chas_2019_2023_t8_nyc_tracts.csv", ["geoid", *CHAS_EST, "r1_moe", "r2_moe", "r3_moe", "hh", "hh_moe"],
              chas_rows(z.read(name).decode("latin1")))


# ---------------------------------------------------------------------------- ACS 2020–2024 (table-based summary files)
def acs_dat_rows(path, cols):
    """Rows of a table-based .dat file (pipe-delimited) for NYC tracts: {geoid: [values for cols]}."""
    out = {}
    with open(path, encoding="utf-8") as f:
        H = f.readline().rstrip("\n").split("|"); idx = [H.index(c) for c in cols]
        pre = tuple(f"1400000US36{c}" for c in NYC_COUNTIES)
        for line in f:
            if line.startswith(pre):
                c = line.rstrip("\n").split("|"); out[c[0][-11:]] = [c[i] for i in idx]
    return out

def acs24():
    base = "https://www2.census.gov/programs-surveys/acs/summary_file/2024/table-based-SF/data/5YRData/"
    t63 = acs_dat_rows(cached(base + "acsdt5y2024-b25063.dat", "acsdt5y2024-b25063.dat"),
                       ["B25063_E002"] + [f"B25063_E{i:03d}" for i in range(3, 27)])
    t64 = acs_dat_rows(cached(base + "acsdt5y2024-b25064.dat", "acsdt5y2024-b25064.dat"), ["B25064_E001"])
    t09 = acs_dat_rows(cached(base + "acsdt5y2024-b25009.dat", "acsdt5y2024-b25009.dat"), [f"B25009_E{i:03d}" for i in range(10, 18)])
    rows = [[g, *t63[g], t64[g][0], *t09[g]] for g in sorted(t63)]
    write_csv("acs_2020_2024_rent_hhsize_tracts.csv",
              ["geoid", "cash_rent_hh", *[f"bin{i:02d}" for i in range(24)], "median_gross_rent_official",
               "renter_hh", "renter_1p", "renter_2p", "renter_3p", "renter_4p", "renter_5p", "renter_6p", "renter_7p_plus"], rows)


# ---------------------------------------------------------------------------- ACS 2015–2019 (sequence-based summary file)
def acs19_rows(efile_text, geo_text):
    """B25063 is in sequence 0114 starting at column 33 (1-based); B25064 at column 60."""
    geo = {}
    for line in geo_text.splitlines():
        c = line.split(",")
        if len(c) > 4 and c[2] == "140":
            m = re.search(r"14000US(36(?:005|047|061|081|085)\d{6})", line)
            if m: geo[c[4]] = m.group(1)
    out = []
    for line in efile_text.splitlines():
        c = line.split(",")
        if len(c) > 59 and c[5] in geo:
            out.append([geo[c[5]], c[33], *c[34:58], c[59]])
    return out

def acs19():
    base = "https://www2.census.gov/programs-surveys/acs/summary_file/2019/data/5_year_seq_by_state/NewYork/Tracts_Block_Groups_Only/"
    z = zipfile.ZipFile(cached(base + "20195ny0114000.zip", "20195ny0114000.zip"))
    e = z.read("e20195ny0114000.txt").decode("latin1")
    g = open(cached(base + "g20195ny.csv", "g20195ny.csv"), encoding="latin1").read()
    write_csv("acs_2015_2019_rent_tracts2010.csv", ["geoid10", "cash_rent_hh", *[f"bin{i:02d}" for i in range(24)], "median_gross_rent_official"],
              acs19_rows(e, g))


# ---------------------------------------------------------------------------- 2020↔2010 tract relationship
def rel_rows(text):
    L = text.splitlines(); H = L[0].split("|")
    i20, i10, a10, ap = (H.index(k) for k in ("GEOID_TRACT_20", "GEOID_TRACT_10", "AREALAND_TRACT_10", "AREALAND_PART"))
    out = []
    for line in L[1:]:
        c = line.split("|")
        if len(c) > ap and (c[i20][2:5] in NYC_COUNTIES or c[i10][2:5] in NYC_COUNTIES) and c[i20][:2] == "36":
            out.append([c[i20], c[i10], c[a10], c[ap]])
    return out

def rel():
    url = "https://www2.census.gov/geo/docs/maps-data/data/rel2020/tract/tab20_tract20_tract10_st36.txt"
    write_csv("tract_rel_2020_2010_nyc.csv", ["geoid20", "geoid10", "arealand_tract10", "arealand_part"],
              rel_rows(open(cached(url, "tab20_tract20_tract10_st36.txt"), encoding="utf-8-sig").read()))


# ---------------------------------------------------------------------------- neighbouring counties (context basemap)
BBOX = (-74.75, 40.3, -73.2, 41.25)

def county_records(shp_path):
    import shapefile                           # pyshp
    r = shapefile.Reader(shp_path); out = []
    for sr in r.iterShapeRecords():
        x0, y0, x1, y1 = sr.shape.bbox
        if not (x1 > BBOX[0] and x0 < BBOX[2] and y1 > BBOX[1] and y0 < BBOX[3]): continue
        parts = list(sr.shape.parts) + [len(sr.shape.points)]
        rings = [[[round(x, 4), round(y, 4)] for x, y in sr.shape.points[parts[k]:parts[k + 1]]] for k in range(len(parts) - 1)]
        rec = sr.record.as_dict()
        out.append({"st": rec["STATEFP"], "co": rec["COUNTYFP"], "name": rec["NAME"], "rings": rings})
    return out

def counties():
    zpath = cached("https://www2.census.gov/geo/tiger/GENZ2023/shp/cb_2023_us_county_500k.zip", "cb_2023_us_county_500k.zip")
    d = os.path.join(CACHE, "cb_2023_us_county_500k"); zipfile.ZipFile(zpath).extractall(d)
    recs = county_records(os.path.join(d, "cb_2023_us_county_500k.shp"))
    json.dump(recs, open(os.path.join(IN, "region_counties_cb2023.json"), "w"), separators=(",", ":"))
    print("wrote region_counties_cb2023.json:", len(recs), "counties")


STEPS = {"hpd": hpd, "chas": chas, "acs24": acs24, "acs19": acs19, "rel": rel, "counties": counties}
if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", help="original explorer HTML (notebook output) to take the base data from")
    ap.add_argument("--only", nargs="*", choices=list(STEPS), help="run only these steps")
    a = ap.parse_args()
    if a.base: base(a.base)
    for k in (a.only or STEPS):
        STEPS[k]()
