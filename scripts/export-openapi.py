"""Write the API contract (02 NFR-22, 03 HD-05) to docs/api/openapi.json.  Run: python scripts/export-openapi.py"""
import json
import os
import pathlib

os.environ.setdefault("MARSA_ROLE", "all")
from marsa.main import app  # noqa: E402

spec = app.openapi()
spec["components"].setdefault("securitySchemes", {})["bearer"] = {
    "type": "http", "scheme": "bearer", "bearerFormat": "JWT",
    "description": "Keycloak access token issued to marsa-portal"}
out = pathlib.Path(__file__).resolve().parents[1] / "docs/api/openapi.json"
out.write_text(json.dumps(spec, indent=1) + "\n")
print(f"{len(spec['paths'])} paths -> {out}")
