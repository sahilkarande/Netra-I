# Vendored front-end assets

Every third-party file the pages load is served from here, so Netra-I works on a
network with **no internet access**. Nothing in `frontend/templates` or
`frontend/static/js` may reference an external host —
`tests/test_offline.py` fails if one does.

| Folder | Package | Version | Source |
|---|---|---|---|
| `bootstrap/` | bootstrap | 5.3.3 | npm |
| `bootstrap-icons/` | bootstrap-icons | 1.11.3 | npm |
| `chartjs/` | chart.js | 4.4.0 | npm |
| `papaparse/` | papaparse | 5.3.2 | npm |
| `xlsx/` | xlsx (SheetJS CE) | 0.18.5 | npm |
| `socket.io/` | socket.io-client | 4.6.0 | npm (previously `static/js/`) |
| `face-api/` | face-api.js | 0.22.2 | npm |
| `pyodide/` | Pyodide (CPython 3.12 in WebAssembly: `pyodide.js`, `pyodide.asm.js`, `pyodide.asm.wasm`, `python_stdlib.zip`, `pyodide-lock.json`; 14 MB) | 0.26.4 | cdn.jsdelivr.net/pyodide/v0.26.4/full |
| `sql.js/` | sql.js (`sql-wasm.js`, `sql-wasm.wasm`: SQLite in WebAssembly) | 1.10.3 | cdnjs.cloudflare.com (sha256 `558a72c3…` js, `d7e61b82…` wasm) |
| `face-api/models/` | tiny_face_detector, face_landmark_68_tiny, face_recognition weights | 0.22.2 | github.com/justadudewhohacks/face-api.js `weights/` |
| `fonts/` | @fontsource/outfit, @fontsource/plus-jakarta-sans | 5.3.0 | npm (latin, weights 300–700) |
| `fonts/` (design system) | @fontsource/instrument-sans (500–700), @fontsource/ibm-plex-sans (400–600), @fontsource/ibm-plex-mono (400–500) | 5.3.0 | npm (latin) — loaded by `css/ds/fonts.css` |

Each folder keeps the upstream licence file. To upgrade, replace the files and
update this table; do not point templates back at a CDN.
