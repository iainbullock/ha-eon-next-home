"""The README's copy-and-paste snippet must match scripts/get_api_key.js."""

from pathlib import Path

ROOT = Path(__file__).parent.parent


def test_readme_snippet_matches_script() -> None:
    """Fails if one is edited without the other."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    start = readme.index("```js\n") + len("```js\n")
    end = readme.index("\n```", start)
    script = (ROOT / "scripts" / "get_api_key.js").read_text(encoding="utf-8")
    assert readme[start:end] == script.rstrip("\n")
