"""Build versioned assets for the public workbench without touching data or account pages.

Run: python3 scripts/build_workbench.py --out .cache/workbench
Publish assets/ before replacing index.html and reports/index.html. Keep older bundles
available while a cached page may still refer to them. The original HTML remains
directly usable by the development server.
"""
from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
from urllib.parse import urlsplit

WEB = Path(__file__).resolve().parents[1] / "web"
TAGS = re.compile(r'<link rel="stylesheet" href="(?P<css>[^"]+)">\s*|'
                  r'<script (?P<attrs>[^<>]*?)src="(?P<js>[^"]+)"></script>\s*')
# Compressed limits are verified on every build, including CI.
LIMITS = {"style": 56_000, "early": 8_250, "main": 96_000, "sections": 46_000, "tools": 40_000, "insights": 15_000,
          "detailstyle": 26_000, "detailcore": 36_000}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def compact_style(text):
    """Drop standalone commentary only in our CSS.

    Do not rewrite selectors, custom properties, string contents or calc().
    A continued string, licence or special preservation marker is left alone.
    """
    if re.search(r'\\[ \t]*\r?\n', text):
        return text
    comments = re.compile(r'^[ \t]*/\*(?!\!)(?:(?!\*/)[\s\S])*?\*/[ \t]*$', re.M)
    def keep_license(match):
        return match[0] if re.search(r'@license|copyright|@preserve|SPDX-',match[0],re.I) else ""
    return comments.sub(keep_license, text)


def compact_script(text):
    """Trim indentation and standalone comments while preserving line breaks.

    These are classic scripts. Keep directives, licence lines, multiline
    templates and escaped newlines verbatim. Do not rewrite expressions or
    remove line terminators used by automatic semicolon insertion.
    """
    lines = []
    template = continuation = False
    for line in text.split("\n"):
        stripped = line.lstrip(" \t")
        if not (template or continuation or "`" in line):
            line = stripped
            if stripped.startswith("// ") and not re.search(r"@|license|copyright|\(c\)", stripped, re.I):
                line = ""
        if not stripped.startswith("//") or template:
            template ^= bool(len(re.findall(r"(?<!\\)(?:\\\\)*`", line)) % 2)
        continuation = line.endswith("\\")
        lines.append(line)
    return "\n".join(lines)


def external_script(text):
    """Remove ordinary file introductions only from external bundles.

    Match at byte zero only. Preserve notices, directives and all embedded
    content. Reader and opening script bytes are pinned by CSP separately.
    """
    if text.startswith("/* "):
        end = text.find("*/")
        if (end >= 0 and text[end+2:end+3] == "\n"
                and not re.search(r"@|license|copyright|SPDX-|\(c\)|©|sourceURL|sourceMappingURL",
                                  text[:end], re.I)):
            text = text[end+3:]
    return compact_script(text)


def source_file(web, url):
    location = urlsplit(url)
    file = (web / location.path.lstrip("/")).resolve()
    if location.netloc or location.scheme or not file.is_relative_to(web) or not file.is_file():
        raise ValueError(f"Missing or unsafe asset {url}")
    return file


def opening_script(raw,urls,policy):
    """Inline only an exact, explicitly approved digest. Otherwise use the external asset."""
    source=raw.decode("utf-8")
    key="sha256-"+base64.b64encode(hashlib.sha256(raw).digest()).decode("ascii")
    if re.search(r"</script|<!--|<head>|\./(?:app\.js|styles\.css)\?v=",source,re.I):
        raise ValueError("Opening script contains markup or server-side substitution")
    if "'"+key+"'" not in policy:
        return (f'<script async fetchpriority="high" data-sections="{urls["sections"]}" src="{urls["early"]}"></script>', key, False)
    return (f'<script data-sections="{urls["sections"]}" data-source="{urls["early"]}">{source}</script>', key, True)


READER_STYLES = ("market-theme.css", "reports/reader.css", "list-scroll.css", "research-assistant.css")
READER_SCRIPTS = ("list-scroll.js", "market-theme.js", "reports/reader.js")


def reader_script(web):
    """Return the exact bytes checked by the reader-only Content Security Policy."""
    return ("\n;\n".join(compact_script((web / filename).read_text(encoding="utf-8")).strip()
                        for filename in READER_SCRIPTS) + "\n").encode("utf-8")


def reader_shell(out, web, policy, node=None):
    """The public reader can request its item before the optional assistant or PDF engine arrives."""
    source = (web / "reports/index.html").read_text(encoding="utf-8")
    script = reader_script(web)
    key = "sha256-" + base64.b64encode(hashlib.sha256(script).digest()).decode("ascii")
    permitted = any("/reports/" in line and "'" + key + "'" in line for line in policy.splitlines())
    css = "\n".join((web / file).read_text(encoding="utf-8") for file in READER_STYLES)
    if re.search(r"</style|@(?:import|charset)\b|url\(\s*['\"]?(?!data:|/|#)", css, re.I):
        raise ValueError("Reader CSS contains unsafe markup or a relative URL")
    if re.search(rb"</script|<!--|<head>", script, re.I):
        raise ValueError("Reader scripts contain markup")
    if node:
        subprocess.run([node, "--check", "-"], input=script, check=True, timeout=20)
    seen = []
    def replace(match):
        path = urlsplit(match["css"] or match["js"])
        file = (web / "reports" / path.path).resolve() if not path.path.startswith("/") else (web / path.path[1:]).resolve()
        if path.scheme or path.netloc or not file.is_relative_to(web):
            raise ValueError("Unexpected reader input")
        name = file.relative_to(web).as_posix()
        if name in READER_STYLES or name in READER_SCRIPTS:
            seen.append(name)
            return ""
        return match[0]
    if permitted:
        stripped = TAGS.sub(replace, source)
        if sorted(seen) != sorted(READER_STYLES + READER_SCRIPTS):
            raise ValueError("Reader source files and bundle have diverged")
        # The same comment-only pass used by the workbench keeps the reader
        # under budget when optional page modules change their version hash.
        source = stripped.replace("</head>", '<style id="reader-style">' + compact_style(css) + '</style>\n</head>')
        source = source.replace("</body>", '<script id="reader-start">' + script.decode() + "</script>\n</body>")
    payload = source.encode("utf-8")
    packed = len(gzip.compress(payload, compresslevel=5, mtime=0))
    if packed > 20_000:
        raise ValueError(f"Reader exceeds the gzip budget: {packed} > 20,000")
    target = out / "reports/index.html"
    target.parent.mkdir(exist_ok=True, parents=True)
    target.write_bytes(payload)
    return {"path": "reports/index.html", "sha256": digest(payload), "gzip": packed,
            "integrity": key, "embedded": permitted}


# The two public instrument views share their critical dependencies and the
# exact same hashed URLs. Keep optional ownership, assistant, and holiday
# scripts outside the critical path. Individual source pages still work as-is.
DETAIL_STYLES = ("sector/sector.css", "asset/research.css", "asset/chart.css", "favorites.css",
                 "valuations/valuations.css", "market-theme.css", "research-assistant.css",
                 "list-scroll.css", "navigation.css", "reading-room.css")
DETAIL_SCRIPTS = ("navigation.js", "cycle-entry.js", "list-scroll.js", "favorites.js", "chart-gestures.js",
                  "valuations/details.js", "asset/chart.js", "asset/research.js")


def detail_shell(out, web, page, urls, policy, node=None):
    """Start one validated read ahead of CSS, and keep the issuer and quote paths separate."""
    path = page + "/index.html"
    html = (web / path).read_text(encoding="utf-8")
    stamp = re.search(r'<script id="'+page+r'-opening">([\s\S]+?)</script>', html)
    if not stamp or html.count('id="'+page+'-opening"') != 1:
        raise ValueError("Missing detail opener for "+page)
    code = stamp[1].encode()
    if node:
        subprocess.run([node, "--check", "-"], input=code, check=True, timeout=20)
    key = "sha256-"+base64.b64encode(hashlib.sha256(code).digest()).decode("ascii")
    if not any("~^/"+page+"/" in line and "'"+key+"'" in line for line in policy.splitlines()):
        raise ValueError("Check "+page+" script and update its CSP digest: "+key)
    styles, scripts = [], []
    def replace(tag):
        location = urlsplit(tag["css"] or tag["js"])
        base = web if location.path.startswith("/") else web / page
        file = (base / location.path.lstrip("/")).resolve()
        if location.netloc or location.scheme or not file.is_relative_to(web) or not file.is_file():
            raise ValueError("Unexpected detail input")
        name = file.relative_to(web).as_posix()
        if tag["css"] and name in DETAIL_STYLES:
            styles.append(name)
            return ""
        if tag["js"] and name in DETAIL_SCRIPTS:
            scripts.append(name)
            return ""
        return tag[0]
    html = TAGS.sub(replace, html)
    if tuple(styles) != DETAIL_STYLES or sorted(scripts) != sorted(DETAIL_SCRIPTS):
        raise ValueError("Review the shared detail dependencies for "+page)
    # A deferred classic script preserves order relative to the page's own
    # sector renderer and assistant. Leave the synchronous day/night setup first.
    entries = (f'<link rel="stylesheet" href="{urls["detailstyle"][1:]}">\n  '
               f'<script defer fetchpriority="high" src="{urls["detailcore"][1:]}"></script>')
    icon = '<link rel="icon"'
    if html.count(icon) != 1 or html.index(icon) < stamp.end():
        raise ValueError("Unexpected detail entry placement")
    body = html.replace(icon, entries+'\n  '+icon).encode()
    (out / page).mkdir(exist_ok=True)
    (out / path).write_bytes(body)
    return {"path":path, "sha256":digest(body), "integrity":key}


def compress_assets(out, manifest, node=None):
    """Pre-compress only public, content-addressed files. Never compress the live HTML here."""
    if not node:
        raise RuntimeError("Node is required for the production Brotli build")
    script = """const z=require('node:zlib'),fs=require('node:fs');
    const input=fs.readFileSync(0);
    const br=z.brotliCompressSync(input,{params:{[z.constants.BROTLI_PARAM_QUALITY]:10,
       [z.constants.BROTLI_PARAM_MODE]:z.constants.BROTLI_MODE_TEXT}});
    if(!input.equals(z.brotliDecompressSync(br)))throw Error('Invalid Brotli round trip');
    process.stdout.write(br)"""
    for name, item in manifest["assets"].items():
        if name == "early" and item.get("embedded"):
            continue
        path = out / item["path"]
        data = path.read_bytes()
        if digest(data) != item["sha256"]:
            raise ValueError("Staged source changed during compression")
        streams = {"gz": gzip.compress(data, compresslevel=9, mtime=0),
                   "br": subprocess.run([node,"-e",script],input=data,check=True,
                                        timeout=30,capture_output=True).stdout}
        for ext, payload in streams.items():
            sidecar = path.with_name(path.name + "." + ext)
            sidecar.write_bytes(payload)
            item.setdefault("encoded", {})[ext] = {
                "path": sidecar.relative_to(out).as_posix(), "bytes": len(payload), "sha256": digest(payload)}
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+"\n",encoding="utf-8")


def build(out, web=WEB, check_js=True):
    web, out = web.resolve(), out.resolve()
    if out == web or out.is_relative_to(web):
        raise ValueError("Output must be a separate staging directory")
    source = (web / "index.html").read_text(encoding="utf-8")
    groups = {name: [] for name in LIMITS}
    groups["detailstyle"] = [source_file(web, file) for file in DETAIL_STYLES]
    groups["detailcore"] = [source_file(web, file) for file in DETAIL_SCRIPTS]
    seen = set()
    for tag in TAGS.finditer(source):
        file = source_file(web, tag["css"] or tag["js"])
        if file in seen:
            raise ValueError(f"Duplicated asset {file.name}")
        seen.add(file)
        if tag["css"]:
            group = "style"
        elif file.name == "early-market.js":
            group = "early"
        elif file.name in {"section-pages.js","report-library.js"}:
            group = "sections"
        elif file.name in {"market-compass.js","benchmark-comparison.js"}:
            group = "insights"
        elif file.name == "market-fundamentals.js":
            group = "tools"
        elif 'fetchpriority="low"' in tag["attrs"]:
            group = "tools"
        else:
            group = "main"
        groups[group].append(file)
    if any(not files for files in groups.values()) or web / "app.js" not in groups["main"]:
        raise ValueError("Incomplete workbench entry")
    html = TAGS.sub("", source)
    if re.search(r'<(?:script\b|link\b[^>]*rel="stylesheet")',html):
        raise ValueError("An unrecognized script/style needs an explicit load order")
    bundles = {}
    assets = out / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    node = shutil.which("node") if check_js else None
    for name, files in groups.items():
        css = name in ("style", "detailstyle")
        parts = []
        for file in files:
            relative = file.relative_to(web).as_posix()
            text = file.read_text(encoding="utf-8").strip()
            if css:
                text = compact_style(text)
            elif name == "early":
                text = compact_script(text)
            else:
                text = external_script(text)
            if css and re.search(r'@(?:charset|import)\b|url\(\s*["\x27]?(?![/#]|data:)', text, re.I):
                raise ValueError(f"CSS with relative paths needs explicit rewriting: {relative}")
            parts.append(f"/* {relative} */\n{text}")
        # Keep the global scope and the source order of the classic scripts.
        raw = (("\n" if css else "\n;\n").join(parts)+"\n").encode()
        sha = digest(raw)
        # External assets are served from the level-9 files produced by compress_assets.
        # Inline opening code is compressed on the fly with the HTML instead.
        size = len(gzip.compress(raw, compresslevel=5 if name == "early" else 9, mtime=0))
        if size > LIMITS[name]:
            raise ValueError(f"{name} exceeds the gzip budget: {size} > {LIMITS[name]}")
        path = assets / f"workbench-{name}.{sha[:16]}.{'css' if css else 'js'}"
        path.write_bytes(raw)
        if node and not css:
            subprocess.run([node,"--check",str(path)],check=True,capture_output=False,timeout=20)
        bundles[name] = {"path":path.relative_to(out).as_posix(),"sha256":sha,
                         "bytes":len(raw),"gzip":size,"inputs":[p.relative_to(web).as_posix() for p in files]}
    urls = {key: "./"+row["path"]+"?v="+row["sha256"][:16] for key,row in bundles.items()}
    # Load comparison and market interpretation only on the overview.
    # No additional parser-blocking entry, and other pages never need it.
    html=html.replace("<html ",f'<html data-insights="{urls["insights"]}" ',1)
    policy=WEB.parent/"deploy/tencent-preview/nginx.conf"
    early,integrity,embedded=opening_script((out/bundles["early"]["path"]).read_bytes(),urls,
                                         policy.read_text() if policy.exists() else "")
    bundles["early"].update(integrity=integrity,embedded=embedded)
    # Only a fund landing page asks for these files. Carry the *same*
    # versioned URLs as the router so preload and activation share requests.
    router=(web/"app.js").read_text(encoding="utf-8")
    paths=[]
    for file in ("fund-cache.js","otc.js","funds.js","funds.css"):
        match=re.search(r"(/funds/"+re.escape(file)+r"\?v=[0-9A-Za-z_.-]+)['\"]",router)
        if not match or not (web/"funds"/file).is_file():
            raise ValueError("Missing fund entry: "+file)
        if file.endswith(".js") and match[1].split("?v=")[1]!=digest((web/"funds"/file).read_bytes())[:16]:
            raise ValueError("Fund script revision does not match source: "+file)
        paths.append(match[1])
    early=early.replace(' data-sections=', ' data-fund-files="'+" ".join(paths)+'" data-sections=',1)
    if embedded:
        early = early.replace("<script ", "<script data-stream ", 1)
    tags = (
        early,
        f'<link rel="preload" as="style" fetchpriority="high" href="{urls["style"]}">',
        f'<link rel="preload" as="script" fetchpriority="high" data-bundle="main" data-sections="{urls["sections"]}" href="{urls["main"]}">' if embedded else
        f'<script defer fetchpriority="high" data-bundle="main" data-sections="{urls["sections"]}" src="{urls["main"]}"></script>',
        f'<link rel="preload" as="script" fetchpriority="auto" data-bundle="tools" href="{urls["tools"]}">' if embedded else
        f'<script defer fetchpriority="auto" data-bundle="tools" src="{urls["tools"]}"></script>',
    )
    if embedded and 'primary-preloads' in early:
        # Install inert descriptors before the trusted opener. It starts
        # them immediately, except on the standalone fund landing where
        # a short head start lets the requested pane load independently.
        scripts = '<template id="primary-preloads">' + ''.join(tags[1:]) + '</template>'
        tags = (scripts, tags[0])
    # Install the listener before the first preload, including cache hits.
    marker = '<style id="opening-style">'
    if html.count(marker) != 1:
        raise ValueError("Missing the self-contained opening style")
    html = html.replace(marker, "\n  ".join(tags)+"\n  "+marker)
    # The header preload starts the request immediately. A body stylesheet
    # lets the small, self-contained opening view paint before the large CSS
    # arrives, but still blocks deferred scripts from painting an unstyled app.
    html = html.replace("</body>", f'  <link rel="stylesheet" data-bundle="style" href="{urls["style"]}">\n</body>')
    # The calendar already loads from tide.js. Fetch it at low priority in
    # parallel with the quote shell. Both entry points share the module map.
    # Delay execution until the parser has created #app. Holiday artwork is
    # selected only by the calendar and is never preloaded on ordinary days.
    def themed_url(file):
        return f"/{file}?v={digest((web / file).read_bytes())[:16]}"

    paint = [f'<link rel="modulepreload" fetchpriority="low" href="{themed_url(file)}">'
             for file in ("festivals.js", "festival-calendar.js", "festival-days.js")]
    paint.extend(f'<link rel="preload" as="style" fetchpriority="low" href="{themed_url(file)}">'
                 for file in ("festivals.css", "glass-controls.css"))
    html = html.replace("</head>", "  " + "\n  ".join(paint) + "\n</head>")
    frame = f'<script async type="module" fetchpriority="low" src="{themed_url("festivals.js")}"></script>'
    html = html.replace("</body>", f"  {frame}\n</body>")
    body = html.encode("utf-8")
    manifest = {"index_sha256":digest(body), "assets":bundles}
    if (web / "reports/index.html").is_file():
        manifest["reader"] = reader_shell(out, web, policy.read_text() if policy.exists() else "", node)
    manifest["details"] = {page:detail_shell(out, web, page, urls, policy.read_text(), node)
                           for page in ("asset", "sector")}
    (out / "index.html").write_bytes(body)
    (out / "manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compress", action="store_true", help="also emit static .gz and .br assets for Nginx")
    args = parser.parse_args()
    manifest = build(args.out)
    if args.compress:
        compress_assets(args.out, manifest, shutil.which("node"))
        print("Brotli sizes", {k: v["encoded"]["br"]["bytes"] for k,v in manifest["assets"].items() if "encoded" in v})
    if reader := manifest.get("reader"):
        if not reader["embedded"]:
            print("External reader scripts. Optional reader CSP digest:", reader["integrity"])
        print(f'  reader {reader["gzip"]:6} bytes gzip  {reader["path"]}')
    if not manifest["assets"]["early"]["embedded"]:
        print("External opening script. Optional homepage CSP digest:",manifest["assets"]["early"]["integrity"])
    for name, row in manifest["assets"].items():
        print(f"{name:>6} {row['gzip']:>7} bytes gzip  {row['path']}")


if __name__ == "__main__":
    main()
