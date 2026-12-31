"""Sube la versión del add-on y escribe su entrada en conga6090/CHANGELOG.md con los commits
desde la anterior. Home Assistant enseña ese fichero al ofrecer la actualización.

Uso: python scripts/version.py 0.4.0   (función nueva) o 0.3.1 (arreglo)
Después: repasar la entrada, commit y etiqueta vX.Y.Z.
"""
from __future__ import annotations

import datetime
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHANGELOG = ROOT / "conga6090" / "CHANGELOG.md"
CONFIG = "conga6090/config.yaml"
VERSIONED = {
    CONFIG: r'(?m)^(version: ")[^"]+(")',
    "conga6090/app/relay.py": r'(?m)^(RELAY_VERSION = ")[^"]+(")',
}
TITLE = "# Cambios"


def entry(version: str, date: str, subjects: list[str]) -> str:
    """Los commits son «[agente] texto»; los que no cambian el add-on llevan «docs:», «chore:», «test:» o «refactor:»."""
    lines = []
    for subject in subjects:
        text = re.sub(r"^\[\w+\]\s*", "", subject).strip()
        if text and not re.match(r"(?i)(docs|chore|test|refactor)(\([^)]*\))?:", text):
            lines.append(f"- {text[0].upper()}{text[1:]}")
    return f"## {version} ({date})\n\n" + ("\n".join(lines) or "- Cambios internos")


def main() -> None:
    version = sys.argv[1] if len(sys.argv) > 1 else ""
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        sys.exit("Uso: python scripts/version.py X.Y.Z")
    old = CHANGELOG.read_text(encoding="utf-8") if CHANGELOG.exists() else ""
    if f"## {version} (" in old:
        sys.exit(f"La {version} ya está en {CHANGELOG.name}")

    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True,
                              encoding="utf-8").stdout.strip()

    if git("status", "--porcelain", CONFIG, "conga6090/CHANGELOG.md"):
        sys.exit("Hay una versión a medias: haz commit o deshaz config.yaml y CHANGELOG.md")
    last = git("log", "-1", "--format=%H", "-G^version:", "--", CONFIG)
    subjects = git("log", "--reverse", "--no-merges", "--format=%s", f"{last}..HEAD").splitlines()
    for path, pattern in VERSIONED.items():
        file = ROOT / path
        text, found = re.subn(pattern, rf"\g<1>{version}\g<2>", file.read_text(encoding="utf-8"))
        if found != 1:
            sys.exit(f"No encuentro la versión en {path}")
        file.write_text(text, encoding="utf-8", newline="\n")
    new = entry(version, datetime.date.today().isoformat(), subjects)
    rest = old.replace(TITLE, "").strip()
    CHANGELOG.write_text("\n\n".join(filter(None, [TITLE, new, rest])) + "\n",
                         encoding="utf-8", newline="\n")
    print(new)


if __name__ == "__main__":
    main()
