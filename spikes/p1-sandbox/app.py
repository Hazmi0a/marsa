# Vercel entrypoint: Vercel looks for a FastAPI instance named `app` here.
# The code lives in server/marsa_spike (shared with the Docker / Nginx setup).
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "server"))

from marsa_spike.main import app  # noqa: E402,F401
