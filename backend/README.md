# Combined FastAPI backend

Use the root launcher for normal use. For development, run the launcher once to install Python dependencies. Stop it, then run the following from the project root in Windows Command Prompt.

```bat
cd backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

The application factory in `app/main.py` registers dashboard routes and the research service on one server. Dashboard configuration is in `app/config.py`, research configuration in `research/config.py`. Both read the same backend .env file. See [the setup guide](../README.md) for keys.

## Run the test suite

From the backend folder with the app stopped, run these commands.

```bat
..\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
..\.venv\Scripts\python.exe -m pytest -q
```

Tests use simulated AI and search providers. The optional scripts `scripts/smoke_test.py` and `scripts/check_worldbank.py` contact public services. The data refresh command in the setup guide updates the saved observations. The optional setting `USE_INDICATOR_SNAPSHOT=0` bypasses saved indicators at startup and disables snapshot-based Overview trends.

## API guide

- [Shared endpoints](docs/frontend-integration.md)
- [Country comparisons](docs/india-vs-world-api.md)
- [Situation Room](docs/situation-room-api.md)

Keep this app on localhost. It has no user authentication for general browsing and research. The development reload command and local credentials belong on your computer.
