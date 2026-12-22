import uvicorn
from research.config import get_settings

if __name__ == "__main__":
    options = get_settings()
    uvicorn.run("app.main:app", host=options.backend_host, port=options.backend_port)
