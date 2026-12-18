"""Check JavaScript syntax in the delivered HTML pages using Node.js."""
import re
import subprocess
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
for html in sorted((root / "app" / "static").glob("*.html")):
    scripts = re.findall(r"<script>(.*?)</script>", html.read_text(encoding="utf-8"), re.S)
    with tempfile.TemporaryDirectory() as directory:
        for index, script in enumerate(scripts):
            path = Path(directory) / f"script-{index}.js"
            path.write_text(script, encoding="utf-8")
            subprocess.run(["node", "--check", str(path)], check=True)
    print(f"{html.name}: {len(scripts)} inline scripts checked")
