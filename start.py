"""Install isolated dependencies on first run, import optional local configuration and launch."""
from __future__ import annotations

import hashlib
import io
import os
import socket
import subprocess
import sys
import threading
import webbrowser
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
API = ROOT / "backend"
CONF = API / ".env"
ENV = ROOT / ".venv"
PYTHON = ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
ORIGINALS = ("UN-NEXUS-AI (4).zip", "UN-NEXUS-AI folder (5).zip", "backend.zip")
AI_FIELDS = ("AI_PROVIDER", "GROQ_API_KEY", "GROQ_MODEL", "ANTHROPIC_API_KEY", "ANTHROPIC_MODEL",
             "SEARCH_PROVIDER", "SEARCH_API_KEY")
DASHBOARD_FIELDS = ("LLM_PROVIDER", "LLM_MODEL", "LLM_API_KEY", "REST_COUNTRIES_API_KEY")


def bootstrap():
    if sys.version_info < (3, 10):
        raise RuntimeError("Please install Python 3.10 or newer.")
    if not PYTHON.is_file():
        print("Creating an isolated Python environment...", flush=True)
        subprocess.check_call([sys.executable, "-m", "venv", str(ENV)])
    req = API / "requirements.txt"
    stamp = ENV / "nexus-version"
    version = hashlib.sha256(req.read_bytes()).hexdigest()
    if not stamp.exists() or stamp.read_text().strip() != version:
        print("Installing backend dependencies. Internet is required for this step.", flush=True)
        subprocess.check_call([str(PYTHON), "-m", "pip", "install", "--disable-pip-version-check", "-r", str(req)])
        stamp.write_text(version)
    return subprocess.call([str(PYTHON), str(ROOT / "start.py"), "--installed", *sys.argv[1:]], cwd=ROOT)


def originals():
    # Only look for the named source archives in the two locations described in the README.
    found = []
    for name in ORIGINALS:
        for parent in (ROOT, ROOT.parent):
            f = parent / name
            if f.is_file():
                found.append(f)
                break
    return found


def from_archive(path: Path):
    """Read only backend/.env, in memory. No paths or programs are extracted from the ZIP."""
    from dotenv import dotenv_values
    with zipfile.ZipFile(path) as z:
        candidates = [item for item in z.infolist()
                      if item.filename.replace(chr(92), "/").split("/")[-2:] == ["backend", ".env"]]
        if len(candidates) != 1 or candidates[0].file_size > 64 * 1024:
            raise ValueError("No unique configuration in this archive")
        data = z.read(candidates[0]).decode("utf-8-sig")
    values = dotenv_values(stream=io.StringIO(data), interpolate=False)
    def safe(key):
        val = (values.get(key) or "").strip()
        return val if 0 < len(val) <= 1024 and all(32 < ord(c) < 127 for c in val) else ""
    if "SEARCH_API_KEY" in values or "AI_PROVIDER" in values:
        return {k:safe(k) for k in AI_FIELDS if safe(k)}
    if "LLM_PROVIDER" in values:
        result = {k:safe(k) for k in DASHBOARD_FIELDS if safe(k)}
        for k in ("GROQ_MODEL", "GROQ_API_KEY"):
            if safe(k):
                result["DASHBOARD_" + k] = safe(k)
        return result
    return {}


def setup(paths):
    from dotenv import dotenv_values, set_key
    if not CONF.exists():
        with CONF.open("x", encoding="utf-8") as out:
            out.write((API / ".env.example").read_text(encoding="utf-8"))
        if os.name != "nt":
            CONF.chmod(0o600)
    current = dotenv_values(CONF, encoding="utf-8-sig", interpolate=False)
    imported = {}
    for path in paths:
        try:
            fields = from_archive(path)
            if not fields:
                print("No supported backend settings in", path.name)
            for key,value in fields.items():
                imported.setdefault(key,value)
        except (OSError, RuntimeError, ValueError, zipfile.BadZipFile):
            print("Could not read configuration from", path.name)
    # Keep credentials the user has already set. Provider names and models are
    # changed only when importing the corresponding credentials for the first time.
    names = []
    for key,value in imported.items():
        if key.endswith("_KEY") and current.get(key):
            continue
        if key in {"AI_PROVIDER", "GROQ_MODEL", "ANTHROPIC_MODEL"} and (current.get("GROQ_API_KEY") or current.get("ANTHROPIC_API_KEY")):
            continue
        if key in {"LLM_PROVIDER","LLM_MODEL"} and current.get("LLM_API_KEY"):
            continue
        if key == "DASHBOARD_GROQ_MODEL" and current.get("DASHBOARD_GROQ_API_KEY"):
            continue
        set_key(str(CONF), key, value, quote_mode="always")
        names.append(key)
    if names:
        print("Imported settings into backend/.env:", ", ".join(names))
    print("Private settings stay on this computer. Never share backend/.env.")


def configure():
    explicit = [Path(p).resolve() for p in sys.argv[1:] if p.lower().endswith(".zip")]
    if CONF.exists() and not explicit and "--import" not in sys.argv:
        return
    paths = explicit or originals()
    if paths and not explicit:
        print("Original project archives found:")
        for item in paths:
            print("  ", item)
        try:
            choice = input("Import their API settings into this local copy? [Y/n] ").strip().lower()
        except EOFError:
            choice = "n"
        if choice not in {"y","yes",""}:
            paths = []
    setup(paths)


def choose_port(port):
    if not 1 <= port <= 65535:
        raise ValueError("Invalid BACKEND_PORT")
    for candidate in range(port,min(65536,port+20)):
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", candidate))
                return candidate
            except OSError:
                continue
    raise RuntimeError("Ports in use. Stop the other server or change BACKEND_PORT.")


def open_when_ready(port):
    import time
    import http.client
    for _ in range(75):
        conn = http.client.HTTPConnection("127.0.0.1",port,timeout=1)
        try:
            conn.request("GET", "/api/health")
            if conn.getresponse().status == 200:
                webbrowser.open(f"http://127.0.0.1:{port}/?build=1.4")
                return
        except (OSError, http.client.HTTPException):
            pass
        finally:
            conn.close()
        time.sleep(.25)


def run():
    if not (ROOT / "frontend/dist/index.html").is_file():
        raise RuntimeError("Extract the entire project. Missing frontend/dist/index.html.")
    if "--check" not in sys.argv:
        configure()
    sys.path.insert(0, str(API))
    from app.main import app
    if "--check" in sys.argv:
        from fastapi.testclient import TestClient
        with TestClient(app) as c:
            site = c.get("/", headers={"Accept":"text/html"})
            greeting = c.post("/api/research/ask",json={"question":"hello"})
            status = c.get("/api/research/status").json()
            if site.status_code != 200 or 'id="root"' not in site.text or greeting.json().get("mode")!="local":
                raise RuntimeError("Local application check failed.")
            print("Website and local answers passed. Web research configured:", status["ready"])
        return 0
    if "--update-data" in sys.argv:
        from scripts.update_indicators import main
        return main()
    import uvicorn
    settings = app.state.settings
    port = choose_port(settings.backend_port)
    print(f"\nUN NEXUS AI v1.4  http://127.0.0.1:{port}/?build=1.4")
    print("Leave this window open. Press Ctrl+C to stop.")
    if settings.missing_env_vars():
        print("Live research needs:", ", ".join(settings.missing_env_vars()), "in backend/.env")
    if "--no-browser" not in sys.argv:
        threading.Thread(target=open_when_ready,args=(port,),daemon=True).start()
    uvicorn.run(app,host="127.0.0.1",port=port,log_level="info")
    return 0


if __name__ == "__main__":
    os.chdir(ROOT)
    try:
        sys.exit(run() if "--installed" in sys.argv else bootstrap())
    except KeyboardInterrupt:
        pass
    except subprocess.CalledProcessError:
        sys.exit("Installation failed. Check Python and internet access, then run START.cmd again.")
    except (OSError, RuntimeError, ValueError) as exc:
        # Avoid printing raw configuration values in startup errors.
        if type(exc).__name__ in ("ValidationError", "SettingsError"):
            sys.exit("Check backend/.env for invalid settings. No credentials were displayed.")
        sys.exit(f"Startup failed: {exc}")
