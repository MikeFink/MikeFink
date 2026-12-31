"""Generate dark/light SVG activity & language cards from GitHub repositories.

Privacy-first design:
- Outputs only aggregate metrics, monthly commit counts, and language shares
  (zero repository names, commit messages, or source code).
- Reads optional exclusions from environment variables (GitHub Actions Secrets)
  so private repository names never appear in public code or git history.
- Uses only Python standard library. Works with a Fine-Grained PAT granting
  Metadata: Read-only + Contents: Read-only (degrades gracefully if Contents
  is not granted).
"""

from collections import defaultdict
from datetime import datetime, timedelta, timezone
import html
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.request

MAX_AGE_DAYS = int(os.environ.get("MAX_AGE_DAYS", "365"))
RECENT_DAYS = int(os.environ.get("RECENT_DAYS", "30"))
TREND_DAYS = int(os.environ.get("TREND_DAYS", "90"))
MIN_PCT = float(os.environ.get("MIN_PCT", "0.5"))
MAX_COMMIT_PAGES = int(os.environ.get("MAX_COMMIT_PAGES", "10"))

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
EXCLUDE_LANGUAGE_REPOS = {
    x.strip()
    for x in os.environ.get("EXCLUDE_LANGUAGE_REPOS", "").split(",")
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
        "card_bg": "#161b22",
        "border": "#30363d",
        "title": "#f0f6fc",
        "subtitle": "#8b949e",
        "text": "#e6edf3",
        "meta": "#8b949e",
        "bar": "#2f81f7",
        "bar_hi": "#58a6ff",
        "bar_empty": "#21262d",
        "pill_bg": "#21262d",
    },
    "light": {
        "bg": "#ffffff",
        "card_bg": "#f6f8fa",
        "border": "#d0d7de",
        "title": "#1f2328",
        "subtitle": "#656d76",
        "text": "#1f2328",
        "meta": "#656d76",
        "bar": "#0969da",
        "bar_hi": "#218bff",
        "bar_empty": "#eaeef2",
        "pill_bg": "#eaeef2",
    },
}

MONTH_LABELS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def parse_iso(iso_str):
    if not iso_str:
        return None
    return datetime.fromisoformat(iso_str.replace("Z", "+00:00"))


def is_within_days(iso_str, now, limit_days):
    if limit_days <= 0:
        return True
    dt = parse_iso(iso_str)
    if not dt:
        return False
    return (now - dt).days <= limit_days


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


def is_bot_commit(commit_obj):
    author = commit_obj.get("author") or {}
    login = (author.get("login") or "").lower()
    if login.endswith("[bot]") or login in {"dependabot", "renovate"}:
        return True
    commit_author = (commit_obj.get("commit") or {}).get("author") or {}
    name = (commit_author.get("name") or "").lower()
    return "[bot]" in name


def fetch_commit_dates(commits_url_template, token, since_iso):
    base_url = commits_url_template.split("{", 1)[0]
    dates = []
    for page in range(1, MAX_COMMIT_PAGES + 1):
        url = f"{base_url}?since={since_iso}&per_page=100&page={page}"
        try:
            batch = gh_get_json(url, token)
        except urllib.error.HTTPError as exc:
            # 409 = empty repo, 403/404 = token lacks Contents: Read-only
            if exc.code in (403, 404, 409):
                break
            raise
        if not isinstance(batch, list) or not batch:
            break
        for c in batch:
            if is_bot_commit(c):
                continue
            c_date = ((c.get("commit") or {}).get("author") or {}).get("date")
            if c_date:
                dates.append(c_date)
        if len(batch) < 100:
            break
    return dates


def fetch_repos_from_api(token, now):
    since_dt = now - timedelta(days=MAX_AGE_DAYS)
    since_iso = since_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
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
            if not is_within_days(pushed_at, now, MAX_AGE_DAYS):
                continue
            langs_map = (
                {}
                if r["name"] in EXCLUDE_LANGUAGE_REPOS
                else gh_get_json(r["languages_url"], token)
            )
            commit_dates = fetch_commit_dates(r["commits_url"], token, since_iso)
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
                    "commitDates": commit_dates,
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


def last_12_month_keys(now):
    keys = []
    year, month = now.year, now.month
    for _ in range(12):
        keys.append((year, month))
        month -= 1
        if month == 0:
            month = 12
            year -= 1
    keys.reverse()
    return keys


def compute_all_stats(repos, now):
    lang_bytes = defaultdict(int)
    lang_repos = defaultdict(int)
    trend_weights = defaultdict(float)
    trend_bytes_fallback = defaultdict(int)
    counted_repos = 0
    lang_counted_repos = 0
    recent_30d_repos = 0

    month_keys = last_12_month_keys(now)
    month_counts = {k: 0 for k in month_keys}
    total_commits_year = 0
    total_commits_30d = 0
    total_commits_trend = 0

    for r in repos:
        if r.get("isFork") or r.get("isArchived"):
            continue
        if r["name"] in EXCLUDE_REPOS:
            continue
        pushed = r.get("pushedAt")
        if not is_within_days(pushed, now, MAX_AGE_DAYS):
            continue

        skip_langs = r["name"] in EXCLUDE_LANGUAGE_REPOS

        # Aggregate languages for this repo (unless excluded from language stats)
        repo_langs = {}
        if not skip_langs:
            for entry in r.get("languages") or []:
                lname = entry["node"]["name"]
                size = entry["size"]
                if lname in EXCLUDE_LANGUAGES:
                    continue
                repo_langs[lname] = size
                lang_bytes[lname] += size
                lang_repos[lname] += 1

        if repo_langs:
            lang_counted_repos += 1
            if is_within_days(pushed, now, TREND_DAYS):
                for lname, size in repo_langs.items():
                    trend_bytes_fallback[lname] += size

        # Aggregate commit timestamps (never reading messages or code)
        repo_commits_year = 0
        repo_commits_trend = 0
        for d_iso in r.get("commitDates") or []:
            dt = parse_iso(d_iso)
            if not dt:
                continue
            delta_days = (now - dt).days
            if delta_days < 0 or delta_days > MAX_AGE_DAYS:
                continue
            total_commits_year += 1
            repo_commits_year += 1
            ym = (dt.year, dt.month)
            if ym in month_counts:
                month_counts[ym] += 1
            if delta_days <= RECENT_DAYS:
                total_commits_30d += 1
            if delta_days <= TREND_DAYS:
                total_commits_trend += 1
                repo_commits_trend += 1

        if repo_langs or repo_commits_year > 0 or skip_langs:
            counted_repos += 1
            if is_within_days(pushed, now, RECENT_DAYS):
                recent_30d_repos += 1

        # Weight recent language focus by commits in the last TREND_DAYS
        if repo_commits_trend > 0 and repo_langs:
            repo_total = sum(repo_langs.values()) or 1
            for lname, size in repo_langs.items():
                trend_weights[lname] += repo_commits_trend * (size / repo_total)

    total_bytes = sum(lang_bytes.values()) or 1
    summary_year = [
        {
            "name": lname,
            "bytes": b,
            "pct": (b / total_bytes) * 100.0,
            "repos": lang_repos[lname],
            "color": LANG_COLORS.get(lname, "#8b949e"),
        }
        for lname, b in sorted(lang_bytes.items(), key=lambda kv: kv[1], reverse=True)
    ]

    # Prefer commit-weighted trend focus when commit data is available
    use_commit_weights = sum(trend_weights.values()) > 0
    trend_source = trend_weights if use_commit_weights else trend_bytes_fallback
    trend_total = sum(trend_source.values()) or 1
    summary_trend = [
        {
            "name": lname,
            "pct": (val / trend_total) * 100.0,
            "color": LANG_COLORS.get(lname, "#8b949e"),
        }
        for lname, val in sorted(trend_source.items(), key=lambda kv: kv[1], reverse=True)
    ]

    monthly_series = [
        {"year": y, "month": m, "label": MONTH_LABELS[m - 1], "count": month_counts[(y, m)]}
        for (y, m) in month_keys
    ]

    return {
        "summary_year": summary_year,
        "summary_trend": summary_trend,
        "trend_commit_weighted": use_commit_weights,
        "counted_repos": counted_repos,
        "lang_counted_repos": lang_counted_repos,
        "recent_30d_repos": recent_30d_repos,
        "total_commits_year": total_commits_year,
        "total_commits_30d": total_commits_30d,
        "total_commits_trend": total_commits_trend,
        "monthly_series": monthly_series,
    }


def render_languages_svg(stats, theme_name):
    t = THEMES[theme_name]
    summary = stats["summary_year"]
    counted_repos = stats["lang_counted_repos"]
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


def render_overview_svg(stats, now, theme_name):
    t = THEMES[theme_name]
    width = 640
    updated_str = now.strftime("%Y-%m-%d")
    has_commits = stats["total_commits_year"] > 0
    lang_count = len([x for x in stats["summary_year"] if x["pct"] >= MIN_PCT])

    # Top row: 4 metric tiles when commit data is available, else 3
    if has_commits:
        metrics = [
            (f'{stats["total_commits_year"]:,}', f"Commits ({MAX_AGE_DAYS}d)"),
            (f'{stats["total_commits_30d"]:,}', f"Commits ({RECENT_DAYS}d)"),
            (str(stats["counted_repos"]), "Active Repos"),
            (str(lang_count), "Languages"),
        ]
        tile_gap = 12
        tile_w = (width - 48 - tile_gap * 3) // 4  # 139
    else:
        metrics = [
            (str(stats["counted_repos"]), f"Active Repos ({MAX_AGE_DAYS}d)"),
            (str(stats["recent_30d_repos"]), f"Touched ({RECENT_DAYS}d)"),
            (str(lang_count), "Active Languages"),
        ]
        tile_gap = 14
        tile_w = (width - 48 - tile_gap * 2) // 3  # 188

    tile_h = 60
    tile_y = 52
    tiles = []
    for i, (val, label) in enumerate(metrics):
        x = 24 + i * (tile_w + tile_gap)
        tiles.append(
            f'''  <g transform="translate({x}, {tile_y})">
    <rect x="0" y="0" width="{tile_w}" height="{tile_h}" rx="8" fill="{t["card_bg"]}" stroke="{t["border"]}" stroke-width="1" />
    <text x="14" y="28" class="metric-val">{html.escape(val)}</text>
    <text x="14" y="47" class="metric-label">{html.escape(label)}</text>
  </g>'''
        )

    # Optional 12-month commit sparkline bar chart
    chart_svg = []
    next_y = tile_y + tile_h + 22
    if has_commits:
        series = stats["monthly_series"]
        max_c = max(m["count"] for m in series) or 1
        chart_svg.append(
            f'  <text x="24" y="{next_y}" class="section">MONTHLY COMMITS (LAST 12 MONTHS)</text>'
        )
        chart_svg.append(
            f'  <text x="{width - 24}" y="{next_y}" text-anchor="end" class="subtitle">Peak {max_c:,}/mo</text>'
        )
        chart_top = next_y + 10
        chart_h = 46
        bar_gap = 8
        bar_w = (width - 48 - bar_gap * 11) / 12.0
        for idx, m in enumerate(series):
            bx = 24 + idx * (bar_w + bar_gap)
            if m["count"] == 0:
                bh = 3.0
                fill = t["bar_empty"]
            else:
                bh = max(5.0, (m["count"] / max_c) * chart_h)
                fill = t["bar_hi"] if m["count"] == max_c else t["bar"]
            by = chart_top + (chart_h - bh)
            cx = bx + bar_w / 2.0
            chart_svg.append(
                f'  <rect x="{bx:.1f}" y="{by:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" rx="3" fill="{fill}" />'
            )
            chart_svg.append(
                f'  <text x="{cx:.1f}" y="{chart_top + chart_h + 15}" text-anchor="middle" class="axis-label">{m["label"]}</text>'
            )
        next_y = chart_top + chart_h + 36

    # Recent focus pills (commit-weighted when commit data exists)
    focus_title = (
        f"RECENT FOCUS (LAST {TREND_DAYS} DAYS · COMMIT-WEIGHTED)"
        if stats["trend_commit_weighted"]
        else f"RECENT FOCUS (LAST {TREND_DAYS} DAYS)"
    )
    trend_top = [item for item in stats["summary_trend"] if item["pct"] >= 1.0][:4]
    pills = []
    cur_x = 24
    pill_y = next_y + 10
    for item in trend_top:
        label = f'{item["name"]} {item["pct"]:.0f}%'
        pill_w = max(88, int(len(label) * 7.4) + 38)
        if cur_x + pill_w > width - 20:
            break
        pills.append(
            f'''  <g transform="translate({cur_x}, {pill_y})">
    <rect x="0" y="0" width="{pill_w}" height="26" rx="13" fill="{t["pill_bg"]}" stroke="{t["border"]}" stroke-width="1" />
    <circle cx="13" cy="13" r="4.5" fill="{item["color"]}" />
    <text x="24" y="17" class="pill-text">{html.escape(label)}</text>
  </g>'''
        )
        cur_x += pill_w + 10

    if not pills:
        pills.append(
            f'  <text x="24" y="{pill_y + 17}" class="subtitle">No pushes recorded in the last {TREND_DAYS} days</text>'
        )

    height = pill_y + 44
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="Private activity snapshot">
  <style>
    .bg {{ fill: {t["bg"]}; stroke: {t["border"]}; stroke-width: 1; }}
    .title {{ font: 600 16px -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; fill: {t["title"]}; }}
    .subtitle {{ font: 400 12px -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; fill: {t["subtitle"]}; }}
    .section {{ font: 600 11px -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; fill: {t["subtitle"]}; letter-spacing: 0.4px; }}
    .metric-val {{ font: 700 22px -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; fill: {t["title"]}; }}
    .metric-label {{ font: 400 11.5px -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; fill: {t["subtitle"]}; }}
    .axis-label {{ font: 500 10.5px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; fill: {t["subtitle"]}; }}
    .pill-text {{ font: 500 12px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; fill: {t["text"]}; }}
  </style>
  <rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="10" class="bg" />
  <text x="24" y="34" class="title">Activity Snapshot</text>
  <text x="{width - 24}" y="34" text-anchor="end" class="subtitle">Updated {updated_str}</text>
{chr(10).join(tiles)}
{chr(10).join(chart_svg)}
  <text x="24" y="{next_y}" class="section">{html.escape(focus_title)}</text>
{chr(10).join(pills)}
</svg>
'''


def main():
    out_dir = Path(os.environ.get("OUTPUT_DIR", "stats"))
    out_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    repos = load_repos(now)
    stats = compute_all_stats(repos, now)

    for theme in ("dark", "light"):
        (out_dir / f"languages-{theme}.svg").write_text(
            render_languages_svg(stats, theme), encoding="utf-8"
        )
        (out_dir / f"overview-{theme}.svg").write_text(
            render_overview_svg(stats, now, theme), encoding="utf-8"
        )

    print(
        f"Generated overview & language SVGs ({stats['counted_repos']} active repos, "
        f"{stats['total_commits_year']} commits in {MAX_AGE_DAYS}d, "
        f"{stats['total_commits_30d']} in {RECENT_DAYS}d)."
    )


if __name__ == "__main__":
    main()
