"""Check the wiki in docs/: its links, then the spec by the model-docs skill's check.py.

    python3 scripts/check_docs.py <path to check.py>

A wiki page links another by its name, with no folder and no .md. check.py wants files,
so it reads a copy whose links are rewritten.
"""

import re
import subprocess
import sys
import tempfile
from os.path import relpath
from pathlib import Path

LINK = re.compile(r"(?<!!)\]\(([^)\s:#]*)(#[^)\s]*)?\)")


def anchors(text: str) -> set[str]:
    heads = re.findall(r"^#+ (.+)$", text, re.MULTILINE)
    return {re.sub(r"[^\w\- ]", "", head.lower()).replace(" ", "-") for head in heads}


def main(checker: str) -> int:
    docs = Path(__file__).parents[1] / "docs"
    pages = {page.stem: page.relative_to(docs) for page in docs.rglob("*.md")}
    texts = {name: (docs / page).read_text() for name, page in pages.items()}
    problems = []
    if len(pages) != len(list(docs.rglob("*.md"))):
        problems.append("two pages share a name")
    with tempfile.TemporaryDirectory() as copy:
        for name, page in pages.items():

            def to_file(
                link: re.Match[str], name: str = name, page: Path = page
            ) -> str:
                target, anchor = link[1] or name, link[2] or ""
                if target not in pages:
                    problems.append(f"{page}: no page {target}")
                elif anchor and anchor[1:] not in anchors(texts[target]):
                    problems.append(f"{page}: no heading {target}{anchor}")
                else:
                    return f"]({relpath(pages[target], page.parent)}{anchor})"
                return link[0]

            out = Path(copy) / page
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(LINK.sub(to_file, texts[name]))
        drawing = docs / "diagrams" / "kumiki.drawio"
        command = [sys.executable, checker, "superpowers/specs"]
        command += ["--diagram", str(drawing)]
        command += ["--cite", "superpowers/plans", "Home.md", "What-It-Looks-Like.md"]
        spec = subprocess.run(command, cwd=copy, check=False)
    print("\n".join(problems) or "links ok")
    return 1 if problems else spec.returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
