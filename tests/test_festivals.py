"""Calendar and rendering checks for the optional 岁时 layer (no network)."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest
import xml.etree.ElementTree as ET

from scripts.build_festival_calendar import FIRST, LAST, parse

WEB = Path(__file__).resolve().parents[1] / 'web'


def js(program):
    node = shutil.which('node')
    if not node:
        raise unittest.SkipTest('Node is needed for browser module checks')
    prefix = """
import fs from 'node:fs';
const moduleURL=source=>'data:text/javascript;base64,'+Buffer.from(source).toString('base64');
const daysURL=moduleURL(fs.readFileSync('festival-days.js'));
const load=file=>import(moduleURL(fs.readFileSync(file,'utf8').replace(
  /[.][/]festival-days[.]js[?]v=[a-f0-9]+/g,daysURL)));
const {calendar}=await load('festival-calendar.js');
const {festivals,byId,beijingDate,DAY,almanac,themeForDay,snowySearch}=await load('festival-days.js');
const {badge,illustration,skyArt,motionName,atmosphere,tone,palette}=await load('festival-scenes.js');
"""
    result = subprocess.run([node, '--input-type=module', '-'], input=prefix + program,
                            cwd=WEB, text=True, timeout=20, capture_output=True)
    if result.returncode:
        raise AssertionError(result.stderr[-1000:])
    return json.loads(result.stdout)


class FestivalCalendar(unittest.TestCase):
    def test_themed_frame_covers_holidays_terms_and_ordinary_days(self):
        values = js("""
        console.log(JSON.stringify(Object.fromEntries(festivals.map(({art,id})=>
          [id,[tone(art,id),palette(art,id).ink]]))))""")
        js_text = (WEB / 'festivals.js').read_text()
        papers = dict(re.findall(r"^\s+(\w+):\s*'([a-f\d ]+)'", js_text, re.M))
        self.assertEqual(24, sum(key.startswith('term') for key in values))
        for key in ('yearend', 'countdown', 'newyear'):
            self.assertEqual('ruby', values[key][0])
        self.assertEqual('ice', values['term21'][0])
        for color in {v[0] for v in values.values()} | {'spring', 'summer', 'autumn', 'winter'}:
            self.assertRegex(papers[color], r'^[0-9a-f]{6}(?: [0-9a-f]{6}){5}$')

    def test_snow_follows_the_selected_scene_and_respects_opt_out(self):
        shown = js("""
const preview = id => snowySearch(byId.get(id), 'winter');
console.log(JSON.stringify({
  events: festivals.filter(f=>snowySearch(f,'summer')).map(f=>f.id).sort(),
  ordinary: ['winter','spring','summer','autumn',undefined].map(key=>snowySearch(null,key)),
  preview: ['boat','spring','yearend','christmas','newyear'].map(preview)
}));
""")
        self.assertEqual(sorted(['yearend','silent','christmas','newyear','countdown',
                                 'term0','term21','term22']), shown['events'])
        self.assertEqual([True,False,False,False,False], shown['ordinary'])
        self.assertEqual([False,False,True,True,True], shown['preview'])

    def test_incomplete_date_file_rejected(self):
        with self.assertRaises(ValueError):
            parse('2027年1月1日  廿四  星期五\n', 2027)

    def test_dates_across_years_leap_months_and_overlaps(self):
        samples = {
            '2024-02-09': ['eve'], '2024-02-14': ['spring', 'love'],
            '2025-01-07': ['laba'], '2025-10-06': ['autumn', 'national'],
            '2026-04-05': ['term6', 'easter'], '2026-05-10': ['mom'],
            '2026-06-19': ['boat'], '2026-06-21': ['dad', 'term11'],
            '2026-09-25': ['autumn'], '2026-11-26': ['thanks'],
            '2026-12-22': ['term23'], '2026-12-23': [], '2026-12-24': ['silent'],
            '2026-12-25': ['christmas'], '2026-12-26': [], '2026-12-28': ['yearend'],
            '2026-12-31': ['countdown'], '2027-01-01': ['newyear'],
            '2027-01-30': ['little'], '2027-01-31': ['little'],
            '2027-02-05': ['eve'], '2027-02-06': ['spring'], '2027-02-13': [],
            '2027-02-20': ['yuanxiao'], '2027-06-09': ['boat'],
            '2027-08-08': ['stars', 'term14'], '2027-09-15': ['autumn'],
            '2028-10-03': ['autumn', 'national'], '2034-01-27': ['laba'],
            '2041-01-10': ['laba'], '2041-12-30': ['laba', 'yearend'],
            '2050-09-30': ['autumn'], '2051-01-01': ['newyear']
        }
        data = js("""
const days=DATE_LIST;
console.log(JSON.stringify(Object.fromEntries(days.map(d=>
  [d,almanac(Number(d.slice(0,4)),calendar).events.get(Date.parse(d))||[]]))));
""".replace('DATE_LIST', json.dumps(list(samples))))
        self.assertEqual(data, samples)

    def test_decorations_extend_without_moving_dates_or_replacing_eves(self):
        data = js("""
const results=[];
for(const year of Object.keys(calendar).map(Number).slice(1)){
  const book=almanac(year,calendar);
  const first=book.dates.get('spring')[0], xmas=Date.UTC(year,11,25);
  const around=(start,n)=>Array.from({length:n},(_,i)=>themeForDay(book,start+(i-2)*DAY));
  results.push([year,around(first,9),around(xmas,6),
    themeForDay(book,first-3*DAY)!=='spring'&&themeForDay(book,first+7*DAY)!=='spring',
    themeForDay(book,xmas-3*DAY)!=='christmas',book.dates.get('christmas').length,
    book.dates.get('christmas')[0]===xmas]);
}
console.log(JSON.stringify(results));
""")
        self.assertEqual(len(data), LAST-FIRST+1)
        for year, spring, winter, *bounds in data:
            with self.subTest(year=year):
                self.assertEqual(spring, ['spring', 'eve'] + ['spring']*7)
                self.assertEqual(winter, ['christmas', 'silent'] + ['christmas']*3 + ['yearend'])
                self.assertEqual(bounds, [True, True, 1, True])

    def test_all_terms_and_civil_day_boundary(self):
        info = js("""
const checked=[];
for(const year of Object.keys(calendar).map(Number).slice(1)){
  const {dates,events}=almanac(year,calendar);
  for(const [day,ids] of events){
    if(new Date(day).getUTCFullYear()!==year||ids.some(id=>!byId.has(id))||
       ids.length!==new Set(ids).size)throw new Error('bad day '+day);
  }
  for(let i=0;i<24;i++){
    const d=dates.get('term'+i);
    if(d.length!==1||new Date(d[0]).getUTCMonth()!==Math.floor(i/2))throw new Error('bad term '+i);
  }
  if(dates.get('spring')[0]-dates.get('eve')[0]!==DAY||dates.get('spring').length!==7)
    throw new Error('bad new year '+year);
  checked.push(year);
}
const t=Date.parse('2026-12-31T16:00:00Z');
console.log(JSON.stringify([checked,festivals.length,byId.size,beijingDate(t-1)===Date.UTC(2026,11,31),
  beijingDate(t)===Date.UTC(2027,0,1)]));
""")
        self.assertEqual(info[0], list(range(FIRST, LAST+1)))
        self.assertGreaterEqual(info[1], 60)
        self.assertEqual(info[1], info[2])
        self.assertEqual(info[3:], [True, True])

    def test_illustrations_are_complete_self_contained_svg(self):
        groups = js("""
const output = {};
for(const f of festivals){
  if(output[f.art])continue;
  const images=[badge(f.art)];
  for(const day of [true,false]){
    const draw=illustration(f,day);
    for(const frame of ['card','shore','wide','compact'])images.push(draw(frame));
  }
  output[f.art]=images.map(url=>decodeURIComponent(url.split(',')[1]));
}
console.log(JSON.stringify(output));
""")
        self.assertGreaterEqual(len(groups), 26)
        for tag, images in groups.items():
            self.assertNotEqual(images[1], images[5], tag)
            for img in images:
                self.assertNotRegex(img, r'href=|<script|foreignObject|NaN|undefined')
                root = ET.fromstring(img)
                self.assertEqual(root.tag, '{http://www.w3.org/2000/svg}svg')
                ids = {node.get('id') for node in root.iter()}
                self.assertTrue(set(re.findall(r'url\(#([^)]+)\)', img)) <= ids, tag)

    def test_motifs_cover_every_festival_and_term(self):
        scenes = js("""
const scenes=festivals.map(f=>{
  const versions=[true,false].map(day=>skyArt(f,day));
  return [f.id,f.motion,motionName(f),versions.map(({flow,sprites})=>
    [flow,sprites.map(url=>decodeURIComponent(url.split(',')[1]))])];
});
console.log(JSON.stringify(scenes));
""")
        self.assertEqual(sum(row[0].startswith('term') for row in scenes), 24)
        kinds = {row[0]:row[1] for row in scenes}
        self.assertGreaterEqual(len(set(kinds.values())), 20)
        for key, expected in {
            'silent':'snow', 'christmas':'snow', 'eve':'fire', 'spring':'fire',
            'yuanxiao':'lamp', 'stars':'meteor', 'autumn':'gold', 'boat':'bamboo',
            'term6':'rain', 'term7':'rain', 'term17':'maple', 'term22':'snow'
        }.items():
            self.assertEqual(kinds[key], expected, key)
        for key, kind, name, versions in scenes:
            with self.subTest(festival=key):
                self.assertTrue(name)
                for flow, images in versions:
                    self.assertIn(flow, ('fire','fall','rain','rise','glide','shoot','ripple','glow'))
                    self.assertEqual(len(images), {'fire':3,'snow':2}.get(kind,1))
                    for image in images:
                        self.assertNotRegex(image, r'href=|<script|foreignObject|NaN|undefined')
                        self.assertEqual(ET.fromstring(image).tag,'{http://www.w3.org/2000/svg}svg')

    def test_decorations_are_bounded_and_cancelled(self):
        result = js("""
const pending=new Map();
let serial=0;
globalThis.setTimeout=(fn,delay)=>{pending.set(++serial,{fn,delay});return serial};
globalThis.clearTimeout=key=>pending.delete(key);
const next=()=>{
  if(pending.size!==1)throw Error('expected one timer');
  const [[key,{fn,delay}]]=pending;pending.delete(key);fn();return delay;
};
function node(){
  return {children:[],dataset:{},style:{setProperty(){}},setAttribute(){},
    classList:{contains(){return false}},
    append(child){child.parent=this;this.children.push(child)},
    replaceChildren(...kids){this.children=[];kids.forEach(k=>this.append(k))},
    remove(){this.parent.children=this.parent.children.filter(x=>x!==this)}};
}
globalThis.document={createElement:node,body:node()};
const peaks=[],times=[];
for(const phone of [true,false]){
  let peak=0;
  for(const f of festivals){
    const scene=node(),body=document.body;
    const end=atmosphere(f,{workbench:true,day:true,phone,scene,preview:false});
    if(body.children.length!==1||scene.children.length!==1)throw Error(f.id);
    const count=()=>body.children[0].children.length+scene.children[0].children.length;
    if(f.motion==='fire'){
      if(count())throw Error('instant fire');
      const start=next();
      if(count()!==2)throw Error('missing burst');
      const duration=next();
      if(count())throw Error('fire did not end');
      times.push([start,duration,next()]);
    }else{
      if(pending.size||!count())throw Error('unexpected timer or empty scene');
      peak=Math.max(peak,count());
    }
    end();
    if(pending.size||body.children.length||scene.children.length)throw Error('leak '+f.id);
  }
  peaks.push(peak);
}
console.log(JSON.stringify({peaks,times}));
""")
        self.assertLessEqual(result['peaks'][0],9)
        self.assertLessEqual(result['peaks'][1],18)
        for first, duration, rest in result['times']:
            self.assertGreaterEqual(first,2000)
            self.assertLess(duration,4000)
            self.assertGreaterEqual(rest,25000)


    def test_shoreline_uses_only_existing_static_art(self):
        css=(WEB/'festivals.css').read_text()
        drawing=css.split('/* Fade into the page colour',1)[1].split('/* End of shoreline */',1)[0]
        self.assertIn('(min-width:981px)', drawing.split('--market-backdrop:')[0])
        for key in ('--ridge:', '--harbour-mark:', 'placeholder-shown', ':not(:focus-within)', 'pointer-events:none'):
            self.assertIn(key,drawing)
        for dependency in ('animation:', 'backdrop-filter:', 'url(http'):
            self.assertNotIn(dependency,drawing)
        svg=(WEB/'index.html').read_text().split('id="shore-art"',1)[1].split('</template>',1)[0]
        for name in ('tide-sky','tide-water','tide-light'):
            self.assertIn('id="'+name+'"',svg)
        colours=re.findall(r'\[fill="(#[0-9a-f]{6})"\]',drawing)
        self.assertGreaterEqual(len(colours),7)
        for value in colours:
            self.assertIn('fill="'+value+'"',svg)

    def test_loading_is_optional_and_revisions_match(self):
        def check(src, dep):
            digest = hashlib.sha256((WEB/dep).read_bytes()).hexdigest()[:16]
            self.assertIn(dep+'?v='+digest, (WEB/src).read_text(encoding='utf8'))
        for dep in ('festival-scenes.js','festival-days.js','festival-calendar.js','festivals.css'):
            check('festivals.js', dep)
        check('festival-scenes.js', 'festival-days.js')
        self.assertIn("export function tone(",(WEB/'festival-days.js').read_text())
        self.assertNotIn("const family = ",(WEB/'festival-scenes.js').read_text())
        check('index.html', 'tide.js')
        check('tide.js', 'festivals.js')
        self.assertNotIn('festivals.js', (WEB/'index.html').read_text())
        for path in ('account','asset','sector','reports','valuations','metrics'):
            check(path+'/index.html', 'festivals.js')
        self.assertNotIn('festivals.js', (WEB/'admin/index.html').read_text())
        self.assertIn('prefers-reduced-motion:reduce', (WEB/'festivals.css').read_text())
