# NYC Affordable Housing Explorer

An interactive dashboard that compares where affordable housing was built in New York City (HPD, 2014–2025) with where it is needed (HUD CHAS, 2019–2023), across census tracts, Neighborhood Tabulation Areas (NTAs) and Community District Tabulation Areas (CDTAs).

**Live dashboard:** https://jy3469-glitch.github.io/nyc-affordable-housing-explorer/

Gillian Antiporda, Marco Barrientos, June Yoon. PLA6921 Urban Analytics for Social Good, Columbia GSAPP, Fall 2026.

## Repository contents

| Path | Contents |
|---|---|
| `nyc_housing_explorer_pipeline.ipynb` | Main notebook: rebuilds the dashboard step by step, with explanations |
| `build_explorer.py`, `download_sources.py`, `variable_info.py` | The same pipeline as plain Python scripts |
| `explorer_template.html` | Dashboard template (Leaflet + Plotly) |
| `inputs/` | Data extracts used to build the dashboard |
| `lib/` | Leaflet 1.9.4 and Plotly 2.35.2, inlined into the offline dashboard |
| `docs/index.html` | The finished dashboard (served by GitHub Pages; also works offline) |

## Reproduce the dashboard

```bash
pip install -r requirements.txt
jupyter notebook nyc_housing_explorer_pipeline.ipynb   # run all cells
```

Or, without Jupyter: `python build_explorer.py`.

Outputs are written to `out/`:
- `nyc_housing_explorer.html`: single file with data and libraries included (works offline)
- `explorer_data.json`: the data the page reads
- `site/`: hosted version that loads the libraries from a CDN

Built from the included `inputs/`, the output is identical to `docs/index.html`.

## Data sources

| Dataset | Publisher | Period |
|---|---|---|
| Affordable Housing Production by Building (`hg8x-zxpr`) | NYC HPD, NYC Open Data | Completed 2014–2025 |
| Housing Database (25Q4) | NYC DCP | Completed 2014–2025 |
| CHAS, Table 8 | U.S. HUD | 2019–2023 |
| ACS 5-year: B25063, B25064, B25009 and context indicators | U.S. Census Bureau | 2015–2019, 2020–2024 |
| 2020 census tracts, NTAs, CDTAs | NYC DCP | 2020 |
| 2020–2010 census tract relationship file | U.S. Census Bureau | 2010 and 2020 tracts |
| County boundaries (cartographic boundary file, 1:500k) | U.S. Census Bureau | 2023 |
| CPI-U | U.S. BLS | 2019, 2024 |

To rebuild `inputs/` from the official sources, set `RUN_DOWNLOAD = True` in Step 1 of the notebook (or run `python download_sources.py`). No API keys are needed.

## Notes

- `inputs/base_explorer_data.json` holds the boundaries and the DCP and ACS context indicators from the team's earlier notebook. The pipeline starts from this file.
- The download step was tested only on small examples, not end to end. If a source changes its file names or columns, the parsers may need updating.
- HPD buildings are assigned to the tract that contains them, or to the nearest tract within 0.0008° (about 70–90 m) for points on shorelines and boundaries. Because the dashboard uses simplified tract boundaries, about 24 tracts may differ slightly from an assignment made with full-resolution boundaries.
- Rates compare 12 years of new units (a flow) with households at one point in time (a stock). Use them to compare places, not as measured shares of need met.
