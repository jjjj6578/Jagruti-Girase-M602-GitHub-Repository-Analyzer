"""Build the offline sample dataset from a local git clone.

The JSON written has the same shape as GitHub's REST API responses, so the
application processes it with exactly the same code path. Used for demos and
tests when there is no network access.

    git clone --depth 600 https://github.com/psf/requests /tmp/requests
    python tools/build_sample_from_git.py /tmp/requests psf/requests 600
"""

import json
import subprocess
import sys
from pathlib import Path

SEP, END = "\x1f", "\x1e"


def main(clone: str, slug: str, limit: int) -> None:
    fmt = SEP.join(["%H", "%P", "%an", "%ae", "%aI", "%B"]) + END
    out = subprocess.run(["git", "-C", clone, "log", f"-n{limit}", f"--format={fmt}"],
                         check=True, capture_output=True, text=True, encoding="utf-8").stdout
    commits = []
    for rec in out.split(END):
        rec = rec.strip("\n")
        if not rec:
            continue
        sha, parents, name, email, date, msg = rec.split(SEP, 5)
        commits.append({
            "sha": sha,
            "html_url": f"https://github.com/{slug}/commit/{sha}",
            "parents": [{"sha": p} for p in parents.split()],
            "author": None,  # GitHub account login is not available from git itself
            "commit": {"author": {"name": name, "email": "", "date": date}, "message": msg.strip()},
        })
    repo = {
        "full_name": slug,
        "description": "Offline sample built from the public git history (stars/forks need the live API).",
        "html_url": f"https://github.com/{slug}",
        "language": "Python",
        "default_branch": "main",
        "license": {"spdx_id": "Apache-2.0"},
    }
    dest = Path(__file__).resolve().parent.parent / "data" / "sample" / f"{slug.replace('/', '__')}_sample.json"
    dest.write_text(json.dumps({"repo": repo, "commits": commits, "languages": {}}, indent=1), encoding="utf-8")
    print(f"Wrote {len(commits)} commits to {dest}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 600)
