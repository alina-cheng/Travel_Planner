"""M7 acceptance: someone else can start the app from the README."""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
README = (ROOT / "README.md").read_text(encoding="utf-8")


def test_readme_has_no_placeholders_left():
    assert "To be written" not in README
    assert "in progress" not in README.lower()


def test_readme_explains_setup_run_demo_and_eval():
    for needed in [
        "pip install -r requirements.txt",
        "npm install",
        "uvicorn backend.app.main:app",
        "npm run dev",
        "TRAVEL_DEMO=1",
        "TAVILY_API_KEY",
        "python -m eval.run",
        "python -m eval.summarize",
        "python -m pytest",
        "npx playwright test",
    ]:
        assert needed in README, f"README is missing: {needed}"
    assert re.search(r"(?im)^#+ .*results", README), "README needs a Results section for the measurement"


def test_env_example_lists_every_key():
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    for key in ["LITELLM_BASE_URL", "LITELLM_API_KEY", "MODEL", "TAVILY_API_KEY", "JUDGE_MODEL"]:
        assert re.search(rf"(?m)^{key}=", example), key
    assert not re.search(r"(?m)^LITELLM_API_KEY=\S", example), ".env.example must not contain a real key"


def test_eval_cli_has_help():
    out = subprocess.run([sys.executable, "-m", "eval.run", "--help"], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0 and "--scenarios" in out.stdout and "--fake" in out.stdout


def test_requirements_pin_the_backend_packages():
    reqs = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
    for name in ["fastapi", "uvicorn", "httpx", "pydantic", "beautifulsoup4", "pyyaml", "pytest"]:
        assert name in reqs, name
