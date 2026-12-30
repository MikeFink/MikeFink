"""Generate dark/light SVG language breakdown cards from GitHub repositories.

Privacy-first design:
- Outputs only aggregate language percentages (no repository names or source).
- Reads optional exclusions from environment variables (GitHub Actions Secrets)
  so private repository names never appear in public code or git history.
- Uses only Python standard library (zero external dependencies).
"""

from collections import defaultdict
from datetime import datetime, timezone
import html
import json
import os
from pathlib import Path
import sys
import urllib.request

MAX_AGE_DAYS = int(os.environ.get("MAX_AGE_DAYS", "365"))
MIN_PCT = float(os.environ.get("MIN_PCT", "0.5"))
EXCLUDE_LANGUAGES = {
    x.strip()
    for x in os.environ.get(
        "EXCLUDE_LANGUAGES", "HTML,CSS,Shell,Awk,Batchfile,Go Template"
    ).split(",")
    if x.strip()
}
EXCLUDE_REPOS = {
    x.strip()
    for x in os.environ.get("EXCLUDE_REPOS", "").split(",")
    if x.strip()
}
_self_repo = os.environ.get("GITHUB_REPOSITORY", "").split("/")[-1].strip()
if _self_repo:
    EXCLUDE_REPOS.add(_self_repo)

LANG_COLORS = {
    "C#": "#178600",
    "TypeScript": "#3178c6",
    "Python": "#3572A5",
    "Svelte": "#ff3e00",
    "ShaderLab": "#222c37",
    "Go": "#00ADD8",
    "JavaScript": "#f1e05a",
    "Astro": "#ff5a03",
    "HLSL": "#aace60",
    "Lua": "#000080",
    "Rust": "#dea584",
    "C++": "#f34b7d",
    "C": "#555555",
    "Odin": "#60AFFE",
    "GDScript": "#355570",
    "Dockerfile": "#384d54",
}

THEMES = {
    "dark": {
        "bg": "#0d1117",
        "border": "#30363d",
        "title": "#f0f6fc",
        "subtitle": "#8b949e",
        "text": "#e6edf3",
        "meta": "#8b949e",
    },
    "light": {
        "bg": "#ffffff",
        "border": "#d0d7de",
        "title": "#1f2328",
        "subtitle": "#656d76",
        "text": "#1f2328",
        "meta": "#656d76",
    },
}


def is_active(pushed_iso, now):
    if MAX_AGE_DAYS <= 0:
        return True
    if not pushed_iso:
        return False
    dt = datetime.fromisoformat(pushed_iso.replace("Z", "+00:00"))
    return (now - dt).days <= MAX_AGE_DAYS


def gh_get_json(url, token):
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "profile-language-stats",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_repos_from_api(token, now):
    repos = []
    page = 1
    while True:
        url = (
            "https://api.github.com/user/repos"
            f"?affiliation=owner&per_page=100&page={page}&sort=pushed"
        )
        batch = gh_get_json(url, token)
        if not batch:
            break
        for r in batch:
            if r.get("fork") or r.get("archived"):
                continue
            if r["name"] in EXCLUDE_REPOS:
                continue
            pushed_at = r.get("pushed_at")
            if not is_active(pushed_at, now):
                continue
            langs_map = gh_get_json(r["languages_url"], token)
            repos.append(
                {
                    "name": r["name"],
                    "isFork": False,
                    "isArchived": False,
                    "pushedAt": pushed_at,
                    "languages": [
                        {"size": size, "node": {"name": lname}}
                        for lname, size in langs_map.items()
                    ],
                }
            )
        if len(batch) < 100:
            break
        page += 1
    return repos


def load_repos(now):
    local_json = os.environ.get("LOCAL_REPOS_JSON")
    if local_json:
        return json.loads(Path(local_json).read_text(encoding="utf-8-sig"))
    token = os.environ.get("STATS_TOKEN")
    if not token:
        sys.exit("Error: set STATS_TOKEN (or LOCAL_REPOS_JSON for local testing).")
    return fetch_repos_from_api(token, now)


def compute_stats(repos, now):
    lang_bytes = defaultdict(int)
    lang_repos = defaultdict(int)
    counted_repos = 0

    for r in repos:
        if r.get("isFork") or r.get("isArchived"):
            continue
        if r["name"] in EXCLUDE_REPOS:
            continue
        if not is_active(r.get("pushedAt"), now):
            continue

        langs = r.get("languages") or []
        repo_had_lang = False
        for entry in langs:
            lname = entry["node"]["name"]
            size = entry["size"]
            if lname in EXCLUDE_LANGUAGES:
                continue
            lang_bytes[lname] += size
            lang_repos[lname] += 1
            repo_had_lang = True
        if repo_had_lang:
            counted_repos += 1

    total_bytes = sum(lang_bytes.values()) or 1
    ranked = sorted(lang_bytes.items(), key=lambda kv: kv[1], reverse=True)
    summary = [
        {
            "name": lname,
            "bytes": b,
            "pct": (b / total_bytes) * 100.0,
            "repos": lang_repos[lname],
            "color": LANG_COLORS.get(lname, "#8b949e"),
        }
        for lname, b in ranked
    ]
    return summary, counted_repos


def render_svg(summary, counted_repos, theme_name):
    t = THEMES[theme_name]
    top = [item for item in summary if item["pct"] >= MIN_PCT][:10]
    other_items = [item for item in summary if item not in top]
    other_pct = sum(item["pct"] for item in other_items)
    if other_pct >= MIN_PCT:
        top.append(
            {
                "name": "Other",
                "bytes": sum(item["bytes"] for item in other_items),
                "pct": other_pct,
                "repos": 0,
                "color": "#6e7681",
            }
        )

    width = 640
    bar_x = 24
    bar_w = width - 48
    bar_y = 66
    bar_h = 12
    rows = max(1, (len(top) + 1) // 2)
    height = 104 + rows * 26 + 16

    segments = []
    cur_x = 0.0
    for item in top:
        seg_w = max(1.5, (item["pct"] / 100.0) * bar_w)
        segments.append(
            f'<rect x="{cur_x:.2f}" y="0" width="{seg_w:.2f}" height="{bar_h}" fill="{item["color"]}" />'
        )
        cur_x += seg_w

    legend_items = []
    col_w = (width - 48) // 2
    for idx, item in enumerate(top):
        col = idx % 2
        row = idx // 2
        x = 24 + col * col_w
        y = 108 + row * 26
        name_esc = html.escape(item["name"])
        if item["name"] == "Other":
            meta = f'{item["pct"]:.1f}%'
        else:
            unit = "repo" if item["repos"] == 1 else "repos"
            meta = f'{item["pct"]:.1f}% · {item["repos"]} {unit}'
        legend_items.append(
            f'''  <g transform="translate({x}, {y})">
    <circle cx="5" cy="-4" r="5" fill="{item["color"]}" />
    <text x="18" y="0" class="lang-name">{name_esc}</text>
    <text x="{col_w - 20}" y="0" text-anchor="end" class="lang-meta">{meta}</text>
  </g>'''
        )

    subtitle = f"Aggregated from {counted_repos} active repositories (last {MAX_AGE_DAYS} days)"
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="Languages across active repositories">
  <style>
    .bg {{ fill: {t["bg"]}; stroke: {t["border"]}; stroke-width: 1; }}
    .title {{ font: 600 16px -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; fill: {t["title"]}; }}
    .subtitle {{ font: 400 12px -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; fill: {t["subtitle"]}; }}
    .lang-name {{ font: 600 13px -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; fill: {t["text"]}; }}
    .lang-meta {{ font: 400 12px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; fill: {t["meta"]}; }}
  </style>
  <rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="10" class="bg" />
  <text x="24" y="32" class="title">Active Languages</text>
  <text x="24" y="50" class="subtitle">{html.escape(subtitle)}</text>
  <defs>
    <clipPath id="bar-clip">
      <rect x="0" y="0" width="{bar_w}" height="{bar_h}" rx="6" />
    </clipPath>
  </defs>
  <g transform="translate({bar_x}, {bar_y})" clip-path="url(#bar-clip)">
    {"".join(segments)}
  </g>
{chr(10).join(legend_items)}
</svg>
'''


def main():
    out_dir = Path(os.environ.get("OUTPUT_DIR", "stats"))
    out_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    repos = load_repos(now)
    summary, counted_repos = compute_stats(repos, now)

    for theme in ("dark", "light"):
        svg = render_svg(summary, counted_repos, theme)
        (out_dir / f"languages-{theme}.svg").write_text(svg, encoding="utf-8")

    print(f"Generated languages-dark.svg and languages-light.svg from {counted_repos} active repos.")


if __name__ == "__main__":
    main()
