"""Do the website's tests notice when the site is wrong? Break one line at a time and see.

Like mutate.py, for the browser code and the stylesheet. Each mistake is made in a copy of the site, and
the named browser test, or the unit tests, must then fail. It needs what `npm run e2e` needs.

    uv run python scripts/mutate_web.py              # all of them, in two or three minutes
    uv run python scripts/mutate_web.py Board.tsx    # only mistakes in this file
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from queue import Queue

WEB = Path(__file__).parents[1] / "web"
UNIT = "unit"
MUTATIONS = [
    # file, original, broken, title of the browser test that should object (or a part of it)
    ("lib/motion.ts", "1000000px 0px -", "0px 0px -", "titles and charts"),
    ("lib/motion.ts", 'el.dataset.enter = "go";', "", "titles and charts"),
    ("styles.css", '.cal[data-enter="wait"] canvas {\n    clip-path: inset(0 100% 0 0 round 4px);', ".cal[data-enter] canvas {\n    clip-path: inset(0 100% 0 0 round 4px);", "titles and charts"),
    ("styles.css", "@media screen and (prefers-reduced-motion: no-preference) {", "@media (prefers-reduced-motion: no-preference) {", "with reduced motion"),
    ("styles.css", "@media screen and (prefers-reduced-motion: no-preference) {", "@media screen {", "with reduced motion"),
    ("styles.css", ".chevron {\n  width: 0.75rem;", ".chevron {\n  transition: rotate 200ms;\n  width: 0.75rem;", "with reduced motion"),
    ("lib/motion.ts", 'matchMedia("(prefers-reduced-motion: reduce)").matches', "false", "with reduced motion"),
    ("components/Board.tsx", 'e.pointerType === "touch" || ', "", "pointing at an hour"),
    ("components/Board.tsx", "onPointerLeave={() => setLit(false)}", "", "pointing at an hour"),
    ("components/Board.tsx", "Math.floor((24 * (e.clientX", "Math.ceil((24 * (e.clientX", "pointing at an hour"),
    ("components/Board.tsx", "call.hours.findIndex((h) => localHour(h, meta.tz) === hour)", "hour", "clocks go forward"),
    ("styles.css", ".tip:empty {\n  display: none;\n}", "", "clocks go forward"),
    ("components/Fold.tsx", "if (!open) setKept(false);", "", "the board opens"),
    ("components/Board.tsx", "[...was, code]", "[code]", "the board opens"),
    ("components/Calendar.tsx", "const SLOTS = 366;", "const SLOTS = 360;", "charts name"),
    ("components/Findings.tsx", "Math.abs(x(b) - px) < Math.abs(x(a) - px) ? b : a", "Math.abs(x(b) - px) > Math.abs(x(a) - px) ? b : a", "charts name"),
    ("components/Findings.tsx", "Math.round((y - middle(0)) / ROW)", "Math.ceil((y - middle(0)) / ROW) + 1", "charts name"),
    ("components/Findings.tsx", "on === id && share(id) < 1", "on !== id && share(id) < 1", "charts name"),
    ("components/Steps.tsx", "low ? last : ", "", "the picture keeps up"),
    ("components/Steps.tsx", "low ? 0 : line", "line", "the picture keeps up"),
    ("components/Steps.tsx", "useMedia(BESIDE) ? 0.4 : 0.66", "0.66", "the picture keeps up"),
    ("lib/motion.ts", "footer && passed.has(footer) ? items.length : passed.size", "passed.size", "the picture keeps up"),
    ("lib/motion.ts", "if (footer) end.observe(footer);", "", "the picture keeps up"),
    ("components/Steps.tsx", "Math.max(0, n - 1)", "Math.max(0, n)", "the picture keeps up"),
    ("styles.css", ".picture {\n  position: sticky;", ".picture {\n  position: static;", "the picture keeps up"),
    ("components/Steps.tsx", "onClick={() => setStep(i)}", "", "the picture keeps up"),
    ("styles.css", "--soft: #48605f;", "--soft: #9fb0ac;", "no accessibility"),
    ("lib/cuts.ts", "if (!(cuts[d] >= cut)) cuts[d] = cut;", "cuts[d] = cut;", UNIT),
    ("lib/cuts.ts", "Math.max(called[i], 0)", "called[i]", UNIT),
    ("lib/cuts.ts", ".fill(Number.NaN)", "", UNIT),
    ("lib/cuts.ts", "b.cut - a.cut", "a.cut - b.cut", UNIT),
    ("lib/cuts.ts", "x.cut > 0", "x.cut >= 0", UNIT),
    ("lib/example.ts", "partly.length > 0 ? partly : all", "all", UNIT),
    ("lib/example.ts", "moved(next.call) > moved(best.call)", "moved(next.call) < moved(best.call)", UNIT),
    ("lib/example.ts", "by > 0 ?", "by < 0 ?", UNIT),
    ("lib/format.ts", "(?!\\d)", "", UNIT),
    ("lib/format.ts", 'n === 1 ? "" : "s"', 'n < 2 ? "" : "s"', UNIT),
]  # fmt: skip


@contextmanager
def scratch() -> Iterator[Path]:
    """A folder inside `web`, because there Node finds the installed packages."""
    folder = Path(tempfile.mkdtemp(dir=WEB, prefix=".mutant-"))
    try:
        yield folder
    finally:
        # Windows only deletes paths of more than 260 characters when they start like this.
        shutil.rmtree(f"\\\\?\\{folder}" if os.name == "nt" else folder)


def passes(home: Path, port: int, test: str) -> bool:
    """Whether a browser test, or all unit tests, pass in this copy of the site."""
    steps = [["vitest/vitest.mjs", "run"]]
    if test != UNIT:
        only = ["--reporter=dot", "--workers=2", "-g", test]
        steps = [["vite/bin/vite.js", "build"], ["@playwright/test/cli.js", "test", *only]]
    env = os.environ | {"PORT": str(port), "NO_COLOR": "1"}
    for tool, *args in steps:
        cmd = [shutil.which("node") or "node", str(WEB / "node_modules" / tool), *args]
        r = subprocess.run(
            cmd, cwd=home, env=env, capture_output=True, encoding="utf-8", check=False
        )
        if r.returncode:
            break
    results = re.findall(r"\d+ (failed|passed)\b", r.stdout)
    if not results:  # the site was not built, or no test ran
        raise RuntimeError(r.stdout + r.stderr)
    return "failed" not in results


def main(files: list[str]) -> int:
    chosen = [m for m in MUTATIONS if not files or Path(m[0]).name in files]
    for file, old, *_ in chosen:
        found = (WEB / "src" / file).read_text(encoding="utf-8").count(old)
        if found != 1:
            raise SystemExit(f"{file}: expected exactly one {old!r}, found {found}")
    jobs = int(os.environ.get("JOBS", "4"))
    copies: Queue[tuple[Path, int]] = Queue()

    def survives(m: tuple[str, str, str, str]) -> bool:
        file, old, new, test = m
        home, port = copies.get()
        path = home / "src" / file
        right = path.read_text(encoding="utf-8")
        path.write_text(right.replace(old, new), encoding="utf-8")
        try:
            return passes(home, port, test)
        finally:
            path.write_text(right, encoding="utf-8")
            copies.put((home, port))

    with scratch() as folder, ThreadPoolExecutor(jobs) as pool:
        skip = shutil.ignore_patterns("node_modules", "dist", "test-results", ".mutant-*")
        for n in range(jobs):
            copies.put((shutil.copytree(WEB, folder / str(n), ignore=skip), 4180 + n))
        # Control: with nothing broken, every one of these tests has to pass in the copy.
        browser = "|".join(sorted({m[3] for m in chosen} - {UNIT}))
        for test in filter(None, (UNIT, browser)):
            if not survives(("styles.css", "", "", test)):
                raise SystemExit("the tests fail in the copy even without a mutation")
        alive = list(pool.map(survives, chosen))
    for m, s in zip(chosen, alive, strict=True):
        print("SURVIVED" if s else "caught  ", m[0], "|", repr(m[1])[:50], "->", repr(m[2])[:50])
    print(f"{alive.count(False)} of {len(alive)} caught")
    return int(any(alive))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
