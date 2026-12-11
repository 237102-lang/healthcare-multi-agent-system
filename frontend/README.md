# MedCity AI — Healthcare Command Center

React frontend, Task 1 foundation. English interface, dark/light theme, responsive navigation, hospital hero image (AI-generated, illustrative). All operational records are synthetic. Not a medical or dispatch system.

## Existing Vite project (recommended)
From the extracted frontend folder copy `src/`, `public/`, `index.html`, `vite.config.js` into your existing `healthcare_data/frontend/`, replacing matching files. Keep your existing package.json, package-lock.json, node_modules and ESLint config. Stop the old dev server before copying. From `healthcare_data/frontend`, run `npm install` if dependencies aren't installed, then `npm run dev`. Open the local URL printed by Vite. The code only imports React and ReactDOM; no additional UI packages needed.

## Fresh install
If no frontend exists, copy the complete frontend folder into healthcare_data. Node 22.20+ recommended. `cd frontend`, `npm install`, `npm run dev`. `npm run build` to create production assets. Included package.json uses Vite 7 and React 19 as a standalone fallback; if your original Vite scaffold is already installed, keep its package configuration instead.

## Backend connection (development)
The Vite proxy forwards `/api/health` to `http://127.0.0.1:8000/health` and `/api/hospitals` to `http://127.0.0.1:8000/hospitals`. Run the original FastAPI server in a separate terminal from healthcare_data, after configuring the local environment and PostgreSQL:

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --reload
```

Do not recreate an existing database. See project TEAM_SETUP.md for setup if necessary. Click the refresh icon in the UI to check API connectivity. The frontend now fetches all eleven status/data endpoints via the same proxy (health, hospitals, resources, hospital-status, hospital-history, hospital-responses, medical-waste, incidents, ambulances, agents, integration). If any request or required collection check fails, the UI switches to a fully local fixture snapshot. H3/H4/H5 example outputs remain fixtures; no live agents or Hub calls. No credentials are embedded. Production deployment requires its own reverse proxy or API configuration.

## Fixtures
`src/fixtures.json` was generated from Healthcare_Agent_Development_Pack(2).zip, using hospitals, resources, status, last 24 hourly aggregates of hospital history, emergency incidents, ambulances, road and route messages, hospital responses, waste, official-contract catalog and example H3/H4/H5 output. The 13-message replay uses phase1_expected_trace.json; it is not live execution. The coordinate visualization is schematic, not a routing map. The clock shows fixture time. H1–H5 cards are interface descriptions, not evidence of running agents. No live dispatch, approval, reservation, waste pickup or hub requests are made. Refresh fixture JSON after source data changes. The current UI displays historical/synthetic resource capacity only.

## Verification
JSX syntax was checked with the local TypeScript transpiler and fixture counts and basic relationships were checked. Full npm build/browser and local backend connection were not executed in the creation environment because npm registry access was unavailable. Run `npm run build` and test on your machine.

## Git
Commit source, fixtures, image, package metadata and lockfile; never commit node_modules, dist, .env or private keys. Keep the root project gitignore and frontend gitignore.

## Visual refresh v0.2

Updated dashboard hierarchy, facility readiness and capacity summary, navigation, and workflow cards. The schematic facility map remains on Ambulance & Routes. All fixture data and backend endpoints are unchanged. To upgrade an existing frontend, stop Vite and replace only `src/App.jsx` and `src/style.css`, then restart Vite. No new dependencies.

## Visual refresh v0.3
Short navigation labels, improved font sizing and spacing, illustrated headers for the six modules, and six clickable dashboard shortcuts. Illustrations are local SVG components and require no network or additional dependencies. The existing hospital hero asset, fixtures, Vite proxy and interactions are retained. For an upgrade replace `src/App.jsx` and `src/style.css`; for a fresh install use the full folder. This version is syntax-checked but still needs an npm build and browser verification on the target machine.

## API connection update v0.4
Replace `src/App.jsx` with this version; no additional dependencies or CSS changes. The existing design is retained. History axis uses UTC. See the root START_HERE.md.
