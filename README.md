# EVE Intel

A small Python/Streamlit app for pasting pilot names and reviewing their recent zKillboard activity.

## Run locally

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
python -m pip install -r requirements.txt
streamlit run app.py
```

The app opens in your browser. Paste one exact character name per line (up to 10) and click **Scan pilots**. If an exact name matches more than one character, choose the correct character first.

## What it reports

- Recent attacker killmails and the share marked solo by zKillboard
- Kill and loss counts plus a count-based kill-share rating from Mostly Harmless to Deadly for the selected time window
- A selectable 30, 90, 180, or 365 day history window (90 days by default)
- Top five ships seen in kill and loss records from zKillboard Related engagements with 20 or fewer unique pilots (larger fleet fights excluded as a proxy for doctrine use)
- The red possible-BLOPS badge requires the pilot's own Black Ops battleship kill/loss or a lossmail with a standard, covert, or industrial cyno module fitted in a high slot; bomber + Force Recon presence is shown only as secondary context
- Repeat co-attackers from killmails in zKillboard Related engagements with 20 or fewer unique pilots; larger or incomplete engagements are excluded
- A short recent-kills list with links
- A simple solo-threat estimate based on the recent killmail sample

This is historical intel, not live fleet detection. Killboard coverage can be incomplete, and the app should be treated as a decision aid rather than a guarantee of safety. The app queries EVE ESI and the documented zKillboard API, caches responses, and does not read the EVE client or local chat logs.

## Deploy and share

This project is structured for [Streamlit Community Cloud](https://share.streamlit.io/). It needs a GitHub repository; the app entry point is `app.py`, and `requirements.txt` contains its Python dependency. No Streamlit secrets are required.

1. Create a GitHub repository for the app. Choose **private** if you want to keep the source code private; choose **public** if you're happy for anyone to view it.
2. Upload or push `app.py`, `requirements.txt`, `README.md`, and `.gitignore` to the repository root. Do not upload `.venv`, `.streamlit/secrets.toml`, or local screenshots.
3. Sign in at [Streamlit Community Cloud](https://share.streamlit.io/) with GitHub and authorize access to the repository.
4. Choose **Create app**, then select your repository, the `main` branch, and `app.py` as the app file. Leave secrets blank. Select a supported Python version in **Advanced settings** if you want to set one explicitly; the app uses only Python's standard library plus Streamlit.
5. Deploy, wait for the build to finish, then open and test the generated `*.streamlit.app` URL.
6. Share the URL with friends. For a public app, anyone with the URL can use it. A private app can be restricted to invited viewers, who need to sign in.

To publish a later update, push the changed files to the connected GitHub branch. Community Cloud will rebuild the app from that repository. Build and runtime logs are available in the app workspace if deployment fails.
