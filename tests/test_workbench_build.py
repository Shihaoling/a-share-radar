from pathlib import Path
import hashlib
import tempfile
import unittest

from scripts.build_workbench import build, WEB, source_file, opening_script, reader_shell, reader_script, compact_script, compact_style


class CompactTests(unittest.TestCase):
    def test_external_introductions_leave_embedded_code_and_notices_alone(self):
        from scripts.build_workbench import external_script
        body = '"use strict";\nconst t=' + chr(96) + '/* literal */' + chr(96) + ';'
        note = '/* Optional module.\n * Local hints only. */\n'
        self.assertEqual(external_script(note + body), compact_script(body))
        self.assertEqual(compact_script(note + body), note.replace(" * Local","* Local") + body)
        for keep in ('/*! keep */', '/* Copyright holder */', '/* @license MIT */',
                     '/* SPDX-License-Identifier: MIT */', '/* (c) 2026 */',
                     '/*# sourceURL=module.js */', '/* © 2026 */'):
            self.assertEqual(external_script(keep + '\n' + body), keep + '\n' + body)
        for script in ('/* first */ x();', '/* unfinished', body + '\n/* tail */',
                       '/* a */ /* protected */\n' + body):
            self.assertEqual(external_script(script), compact_script(script))

    def test_style_only_discards_standalone_notes(self):
        css = '/* build note */\n/*! keep */\n/* Copyright 2026 */\n  p {width:calc(100% - 2px)}\n'
        css += 'q:before {content:"a  /* string */  b"}'
        small=compact_style(css)
        self.assertNotIn("build note",small)
        for part in ("/*! keep */","Copyright","calc(100% - 2px)",'"a  /* string */  b"'):
            self.assertIn(part,small)
        continued='q:after{content:"one\\\n   two"}'
        self.assertEqual(compact_style(continued),continued)

    def test_history_renderer_is_lazy_on_workbench_and_preloaded_on_details(self):
        reader = WEB / "valuations/history.js"
        path = "/valuations/history.js?v=" + hashlib.sha256(reader.read_bytes()).hexdigest()[:16]
        self.assertIn(path, (WEB / "valuations/details.js").read_text())
        self.assertNotIn(path, (WEB / "index.html").read_text())
        for page in ("asset", "sector"):
            self.assertIn('rel="preload" as="script" href="' + path + '"',
                          (WEB / page / "index.html").read_text())

    def test_clear_glass_assets_are_versioned_and_optional(self):
        glass = (WEB / "liquid-glass.js").read_text()
        for name in ("glass-controls.css", "glass-controls.js"):
            stamp = hashlib.sha256((WEB / name).read_bytes()).hexdigest()[:16]
            self.assertIn("/" + name + "?v=" + stamp, glass)
            self.assertNotIn(name, (WEB / "index.html").read_text())
        for filename in ("index.html", "research-assistant.js"):
            stamp = hashlib.sha256((WEB / "liquid-glass.js").read_bytes()).hexdigest()[:16]
            self.assertIn("/liquid-glass.js?v=" + stamp, (WEB / filename).read_text())
        self.assertNotIn("backdrop-filter", (WEB / "glass-controls.css").read_text())

    def test_cycle_reader_is_lazy_and_versioned(self):
        body=(WEB/"cycle-entry.js").read_text()
        for name in ("cycle-charts.js","cycle-charts.css"):
            checksum=hashlib.sha256((WEB/name).read_bytes()).hexdigest()[:16]
            self.assertIn('/'+name+'?v='+checksum,body)
            self.assertNotIn(name,(WEB/"index.html").read_text())
        value=hashlib.sha256((WEB/"cycle-entry.js").read_bytes()).hexdigest()[:16]
        for rel in ("index.html","asset/index.html","sector/index.html","valuations/index.html"):
            self.assertIn('/cycle-entry.js?v='+value,(WEB/rel).read_text())

    def test_assistant_guides_are_lazy_and_versioned(self):
        for script,names in (("research-assistant.js",("assistant-guide.js","assistant-views.js","assistant-progress.css","assistant-views.css")),
                             ("assistant-guide.js",("cycle-entry.js","assistant-guide.css"))):
            body=(WEB/script).read_text()
            for name in names:
                stamp=hashlib.sha256((WEB/name).read_bytes()).hexdigest()[:16]
                self.assertIn('/'+name+'?v='+stamp,body)
        self.assertNotIn('assistant-guide.js',(WEB/'index.html').read_text())
        self.assertNotIn('assistant-lens.js',(WEB/'research-assistant.js').read_text())
        self.assertNotIn('backdrop-filter:',(WEB/'research-assistant.css').read_text())
        self.assertNotIn('window.open(',(WEB/'assistant-guide.js').read_text())

    def test_preserves_templates_continuations_and_licences(self):
        body = ("  // disposable comment\n  // Copyright (c) 2026\n  const header = `first\n"
                "   // literal\n    last`;\n  const value='a\\\n   spaces';\n  return\n  1;")
        out = compact_script(body)
        self.assertEqual(out.count("\n"), body.count("\n"))
        self.assertIn("Copyright", out)
        self.assertNotIn("disposable", out)
        self.assertIn("   // literal\n    last`", out)
        self.assertIn("\n   spaces'", out)
        self.assertIn("return\n1;", out)


class WorkbenchBuild(unittest.TestCase):
    def test_research_delivery_has_no_disk_spool_dependency(self):
        config = (WEB.parent / "deploy/tencent-preview/nginx.conf").read_text(encoding="utf-8")
        # Both the loopback preview and public TLS listener inherit this setting.
        self.assertIn("proxy_max_temp_file_size 0;", config.split("server {", 1)[0])
        self.assertEqual(config.count("proxy_max_temp_file_size "), 1)
        self.assertEqual(config.count("proxy_pass http://unix:/run/ashare-asset-research/research.sock;"), 4)
        self.assertEqual(config.count('location ~ "^/data/asset-research/'),2)
        self.assertEqual(config.count('location ~ "^/data/(?:valuation-history/stock/'),2)
        self.assertEqual(config.count('|cycles/(?:stock|index|sector|market|fund)'),2)

    def test_static_servers_exclude_transfer_sidecars_and_staged_files(self):
        import re
        config = (WEB.parent / "deploy/tencent-preview/nginx.conf").read_text(encoding="utf-8")
        rules = re.findall(r"location ~\* (\S*quality-stage\S*) \{ return 404; \}",config)
        self.assertEqual(len(rules),2)
        for rule in rules:
            for path in ("/._index.html","/icons/.DS_Store","/.git/index","/a.js.quality-stage-123",
                         "/a.html.bak","/assets/x.js.br","/assets/x.js.gz"):
                self.assertRegex(path,rule)
            for path in ("/.well-known/acme-challenge/proof","/app.js","/assets/code.25cc74.js"):
                self.assertNotRegex(path,rule)

    def test_byte_stable_and_public_inputs_only(self):
        with tempfile.TemporaryDirectory() as output:
            root = Path(output)
            first = build(root)
            second = build(root, check_js=False)
            self.assertEqual(first, second)
            html = (root/"index.html").read_text()
            self.assertEqual(html.count("<script "),2)
            self.assertEqual(html.count("<script data-stream "),1)
            # Only a second, external module after the workbench mount is
            # allowed. The self-contained red opening keeps its CSP digest.
            for file in ("festivals.js","festival-days.js","festival-calendar.js",
                         "festivals.css","glass-controls.css"):
                version = hashlib.sha256((WEB/file).read_bytes()).hexdigest()[:16]
                address = f"/{file}?v={version}"
                kind = 'modulepreload"' if file.endswith(".js") else 'preload" as="style"'
                hint = f'<link rel="{kind} fetchpriority="low" href="{address}">'
                self.assertEqual(html.count(hint),1)
                self.assertLess(html.index(hint),html.index('</head>'))
                self.assertGreater(html.index(hint),html.index('data-bundle="tools"'))
                if file=="festivals.js":
                    self.assertIn(address,(WEB/"tide.js").read_text())
                    frame = f'<script async type="module" fetchpriority="low" src="{address}"></script>'
                    self.assertEqual(html.count(frame),1)
                    self.assertLess(html.index('id="app"'),html.index(frame))
                    self.assertLess(html.index(frame),html.index('</body>'))
            self.assertNotIn("festival-scenes.js",html)
            self.assertIn('data-fund-files="/funds/fund-cache.js?v=', html)
            opening=html.index('<template id="primary-preloads">')
            end=html.index('</template>',opening)
            self.assertLess(end,html.index('<script data-stream '))
            self.assertEqual(html[opening:end].count('rel="preload"'),3)
            self.assertLess(html.index('<template id="market-opening">'), html.index('<template id="market-extra">'))
            self.assertIn("page==='indices'||page==='overview'?'market-extra'",html)
            self.assertIn('id="opening-query"',html)
            self.assertIn('id="fund-pane-otc"',html)
            for script in ("otc.js","funds.js","fund-cache.js"):
                path=WEB/"funds"/script
                url="/funds/"+script+"?v="+hashlib.sha256(path.read_bytes()).hexdigest()[:16]
                self.assertIn(url,html)
                self.assertIn(url,(WEB/"app.js").read_text())
            self.assertEqual(html.count('rel="preload" as="script"'),2)
            for bundle in ("main","tools"):
                self.assertEqual(html.count('data-bundle="'+bundle+'"'),1)
                self.assertNotIn('src="./'+first["assets"][bundle]["path"],html)
            self.assertEqual(html.count('link rel="stylesheet"'),1)
            self.assertIn('id="fund-pane-listed"',html)
            self.assertEqual(html.count('<!--# include virtual="/internal/market-opening" -->'),1)
            self.assertIn('id="opening-readings"',html)
            self.assertEqual(html.count('<!--# include virtual="/internal/market-extra" -->'),1)
            self.assertLess(html.index('id="market-opening"'),html.index('id="market-extra"'))
            self.assertLess(html.index('data-bundle="main"'),html.index('id="opening-style"'))
            self.assertLess(html.index('id="market-extra"'),html.index('id="fund-pane-listed"'))
            self.assertIn('<style id="opening-style">',html)
            # The opening screen must work before any external style, including
            # with animations disabled or when the full application fails.
            opening=html.split('<style id="opening-style">',1)[1].split('</style>',1)[0]
            brand=html.split('<div class="opening-brand">',1)[1].split('</div>',1)[0]
            self.assertIn('class="opening-scene" aria-hidden="true"',brand)
            self.assertNotIn('href=',brand)
            self.assertNotIn('url(http',opening)
            self.assertNotIn('infinite',opening)
            self.assertIn('prefers-reduced-motion:no-preference',opening)
            self.assertIn('.opening-view>.opening-track{flex:none}',opening)
            self.assertIn('op-retry 0s 9s backwards',opening)
            self.assertNotIn('visibility:hidden;animation:op-retry',opening)
            self.assertIn('id="opening-reload"',html)
            self.assertLess(html.index('rel="preload" as="style"'),html.index('</head>'))
            self.assertLess(html.index('id="opening-readings"'),html.index('rel="stylesheet"'))
            self.assertLess(html.index('rel="stylesheet"'),html.index('</body>'))
            self.assertEqual(html.count(first["assets"]["style"]["path"]),2)
            # Fast answers have only one consumer. Load on assistant open,
            # leaving the initial page independent of this optional feature.
            self.assertNotIn("quick-reads.js",first["assets"]["tools"]["inputs"])
            quick=hashlib.sha256((WEB/"quick-reads.js").read_bytes()).hexdigest()[:16]
            self.assertIn("import('/quick-reads.js?v="+quick+"')",(WEB/"research-assistant.js").read_text())
            early=first["assets"]["early"]
            self.assertTrue(early["embedded"])
            self.assertEqual((root/early["path"]).read_text(),
                             "/* early-market.js */\n"+compact_script((WEB/"early-market.js").read_text().strip())+"\n")
            self.assertIn((root/early["path"]).read_text(),html)
            self.assertNotIn(' src="./'+early["path"],html)
            self.assertIn(early["integrity"],(WEB.parent/"deploy/tencent-preview/nginx.conf").read_text())
            for kind,row in first["assets"].items():
                file = root/row["path"]
                self.assertEqual(hashlib.sha256(file.read_bytes()).hexdigest(),row["sha256"])
                if kind.startswith("detail"):
                    self.assertNotIn(row["path"],html)
                else:
                    self.assertIn(row["path"],html)
                self.assertTrue(all(not src.startswith(("data/","admin/","account/")) for src in row["inputs"]))
            self.assertIn("market-theme.js", first["assets"]["main"]["inputs"])
            self.assertIn("research-assistant.js",first["assets"]["tools"]["inputs"])
            self.assertIn("market-fundamentals.js",first["assets"]["tools"]["inputs"])
            self.assertCountEqual(first["assets"]["sections"]["inputs"],["section-pages.js","report-library.js"])
            stamp = hashlib.sha256((WEB / "holdings.js").read_bytes()).hexdigest()[:16]
            self.assertIn("/holdings.js?v=" + stamp, (WEB/"section-pages.js").read_text())
            self.assertNotIn("holdings.js", html)
            sections=first["assets"]["sections"]["path"]
            self.assertEqual(html.count('data-sections="./'+sections+'?'),2)
            self.assertNotIn(' src="./'+sections,html)
            self.assertLess(first["assets"]["main"]["gzip"],96_000)
            late=first["assets"]["insights"]
            self.assertIn('data-insights="./'+late["path"],html)
            self.assertNotIn('src="./'+late["path"],html)
            self.assertCountEqual(late["inputs"],["benchmark-comparison.js","market-compass.js"])
            self.assertEqual(first["assets"]["style"]["inputs"][-1],"workbench.css")

    def test_detail_pages_reuse_bundles_and_do_not_block_data_on_styles(self):
        from scripts.build_workbench import detail_shell
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            m=build(root,check_js=False)
            script=m["assets"]["detailcore"]
            styles=m["assets"]["detailstyle"]
            scripts=script["inputs"]
            self.assertLess(scripts.index("asset/chart.js"),scripts.index("asset/research.js"))
            self.assertIn("list-scroll.js",scripts)
            self.assertNotIn("research-assistant.js",scripts)
            self.assertLess(script["gzip"]+styles["gzip"],56000)
            self.assertEqual(set(m["details"]),{"sector","asset"})
            for page,row in m["details"].items():
                html=(root/row["path"]).read_text(encoding="utf-8")
                self.assertEqual(hashlib.sha256(html.encode()).hexdigest(),row["sha256"])
                self.assertLess(html.index(page+'-opening"'),html.index(styles["path"]))
                self.assertLess(html.index(script["path"]),html.index("research-assistant.js"))
                self.assertEqual(html.count(script["path"]),1)
                self.assertEqual(html.count(styles["path"]),1)
                self.assertNotIn("src=\"../asset/research.js",html)
                self.assertIn('data-assistant-page="'+page+'"',html)
                if page=="sector":
                    self.assertLess(html.index(script["path"]),html.index("./sector.js"))
                with self.assertRaisesRegex(ValueError,"CSP digest"):
                    detail_shell(root,WEB,page,{},"/reports/ '"+row["integrity"]+"'")

    def test_precompressed_static_assets_round_trip_and_skip_html(self):
        import shutil, gzip
        from scripts.build_workbench import compress_assets
        if not shutil.which("node"):
            self.skipTest("Production sidecars require node")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            m = build(root, check_js=False)
            compress_assets(root, m, shutil.which("node"))
            for name, row in m["assets"].items():
                if name=="early":
                    self.assertNotIn("encoded",row)
                    continue
                self.assertEqual(gzip.decompress((root/row["encoded"]["gz"]["path"]).read_bytes()),(root/row["path"]).read_bytes())
                self.assertEqual(row["encoded"]["gz"]["bytes"],row["gzip"])
                self.assertLess(row["encoded"]["br"]["bytes"],row["gzip"])
                self.assertNotIn("html",row["encoded"]["br"]["path"])
            self.assertFalse((root/"index.html.br").exists())

    def test_reader_embeds_only_escaped_public_json_for_a_bounded_id(self):
        config = (WEB.parent / "deploy/tencent-preview/nginx.conf").read_text(encoding="utf-8")
        page = (WEB / "reports/index.html").read_text(encoding="utf-8")
        self.assertIn('"~^[a-f0-9]{24}$" $arg_id;', config)
        self.assertEqual(config.count("location = /reports/index.html {"), 2)
        self.assertEqual(config.count("subrequest_output_buffer_size 64k;"), 2)
        self.assertEqual(page.count('<!--# if expr="$reader_id" -->'), 2)
        self.assertNotIn("encoding=\"none\"", page)
        for collection in ("items", "guides"):
            self.assertIn(f'virtual="/data/reports/{collection}/$reader_id.json" set="reader_{collection}"', page)
            self.assertIn(f'echo var="reader_{collection}" encoding="entity" default=""', page)

    def test_reader_only_embeds_local_files_with_a_matching_hash(self):
        with tempfile.TemporaryDirectory() as output:
            root = Path(output)
            reader = build(root, check_js=False)["reader"]
            html = (root / reader["path"]).read_text(encoding="utf-8")
            self.assertTrue(reader["embedded"])
            self.assertLess(reader["gzip"], 20_000)
            self.assertEqual(reader["sha256"], hashlib.sha256(html.encode()).hexdigest())
            self.assertIn('data-assistant-page="report-reader"', html)
            self.assertNotIn('rel="stylesheet"', html)
            self.assertNotIn('src="./reader.js', html)
            self.assertEqual(html.count('<script id="reader-start">'), 1)
            self.assertIn(reader_script(WEB).decode(), html)
            hashed = reader["integrity"]
            self.assertFalse(reader_shell(root, WEB, "/index.html '" + hashed + "'")["embedded"])
            self.assertIn('src="./reader.js', (root / "reports/index.html").read_text(encoding="utf-8"))

    def test_never_writes_the_source_or_loads_an_external_asset(self):
        with self.assertRaises(ValueError):
            build(WEB)
        for src in ("../README.md","//example.com/app.js","https://example.com/app.js","./missing.css"):
            with self.assertRaises(ValueError):
                source_file(WEB,src)


    def test_external_fallback_when_policy_has_no_matching_digest(self):
        urls={"sections":"./other.js","early":"./a.js"}
        tag,key,inline=opening_script(b"init();",urls,"")
        self.assertFalse(inline)
        self.assertIn(' src="./a.js"',tag)
        policy="'"+key+"'"
        self.assertTrue(opening_script(b"init();",urls,policy)[2])
        self.assertFalse(opening_script(b"init(); ",urls,policy)[2])
        for bad in (b"</SCRIPT>",b"<!--# include",b"<head>",b"./app.js?v=1"):
            with self.assertRaises(ValueError):
                opening_script(bad,urls,policy)
