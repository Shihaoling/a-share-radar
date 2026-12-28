// 观澜 · 岁时. Original cut-paper scenes on one 680 × 260 drawing board.
// The harbour, masthead and full card look through different windows onto it.
// Shapes are built exclusively from this file's paths and palette, never from
// user input or market data. No external images, per-frame JS or SVG filters.
const palettes = {
  // ink, night sky, horizon, hillside, bay, gilt, detail, daytime sky
  ice:    '102344 254d7e 8cd7da 345e83 206480 ffdfa0 f66554 7dacca',
  fir:    '082944 135065 8bd3b9 256072 1c6970 ffd477 f15648 6598ad',
  red:    '391830 762642 f4ac74 822f3c a43842 ffd889 f83d37 c35d50',
  ruby:   '461022 93283a ffc384 b15250 903144 ffde99 ef5237 d36153',
  dusk:   '16244c 513b72 ffa480 664975 514673 ffd48d ff6774 6788b3',
  orchid: '301c43 75415d f7bcb1 965865 835276 ffe1a3 ee5775 b87991',
  jade:   '082d37 1c5f63 add5a3 337270 147477 f4e39d f27953 62a49d',
  rain:   '183644 406475 b8d9cf 4c747f 466f77 dceab8 99c9bc 8db4b7',
  sea:    '0e2846 255689 f4c393 356886 1c758c ffe193 f77955 77b2cb',
  indigo: '181e4e 433579 d196b5 604d8a 514080 ffe0a1 ff89ae 7474b4',
  amber:  '35213b 874637 f5bf68 944e3b 885243 ffde89 f95031 bf8053',
  gold:   '172642 684668 f8b465 714760 5a4f6f ffe89e ffab40 818eba',
  squash: '241938 573364 ef985a 6c405e 64305b ffc469 ff872f 9b6482'
};
const family = {
  snow:'ice',pine:'fir',tree:'fir',lantern:'red',crimson:'red',lights:'dusk',
  fireworks:'ruby',city:'red',rose:'orchid',heart:'orchid',plum:'ice',
  willow:'jade',lotus:'jade',dragon:'jade',meadow:'jade',river:'rain',mist:'rain',
  kite:'sea',harbour:'sea',balloon:'sea',bridge:'indigo',rabbit:'gold',
  maple:'amber',wheat:'gold',sunrise:'red',pumpkin:'squash'
};

// The same snow scene also appears at the winter terms, in its ice colours.
export function tone(art,id){
  return id==='yearend'?'ruby':family[art];
}
export function palette(art,id){
  const [ink,sky,mist,hill,bay,gilt,accent,day]=palettes[tone(art,id)].split(' ').map(h=>'#'+h);
  return {ink,sky,mist,hill,bay,gilt,accent,day};
}

const repeat=(n,fn)=>Array.from({length:n},(_,i)=>fn(i)).join('');
const p=(fill,d,attrs='')=>`<path fill="${fill}" d="${d}" ${attrs}/>`;
const line=(color,width,d,attrs='')=>p('none',d,`stroke="${color}" stroke-width="${width}" stroke-linecap="round" stroke-linejoin="round" ${attrs}`);
const dot=(x,y,r,c)=>`<circle cx="${x}" cy="${y}" r="${r}" fill="${c}"/>`;
const g=(x,y,k,body,attrs='')=>`<g transform="translate(${x} ${y}) scale(${k})" ${attrs}>${body}</g>`;
const glint=(x,y,k,c)=>g(x,y,k,p(c,'M0-9Q1-1 7 0Q1 1 0 9Q-1 1-7 0Q-1-1 0-9Z'));
const star=(x,y,k,c)=>g(x,y,k,p(c,'M0-10 2.8-3.3 10-3 4 1.5 6 9 0 5-6 9-4 1.5-10-3-2.8-3.3Z'));
const flake=(x,y,k,c)=>g(x,y,k,repeat(6,i=>line(c,1.4,'M0 0V-10M-3-7 0-4 3-7',`transform="rotate(${i*60})"`)));
const flower=(x,y,k,c,core)=>g(x,y,k,repeat(5,i=>p(c,'M0 0C-9-2-4-14 0-9C4-14 9-2 0 0',`transform="rotate(${i*72})"`))+dot(0,0,2.5,core));
const svg=(box,body)=>`<svg xmlns="http://www.w3.org/2000/svg" viewBox="${box}" aria-hidden="true" focusable="false">${body}</svg>`;
export const imageURL=src=>'data:image/svg+xml;charset=utf-8,'+encodeURIComponent(src);

export function badge(art,id){
  const {sky,gilt,accent,ink}=palette(art,id);
  let detail=glint(19,8,.76,gilt)+dot(10,10,1,gilt);
  if(['snow','pine','plum'].includes(art))detail=flake(16,8.4,.57,'#ffefc3');
  if(['lantern','lights','crimson','city','sunrise'].includes(art))
    detail=line(gilt,1.3,'M21 0V14')+dot(21,7,5,accent)+line(gilt,1.6,'M19 2H23M19 12H23');
  if(['tree','balloon','fireworks'].includes(art))detail=star(17,8,.6,gilt);
  if(['rose','heart','lotus','maple','meadow'].includes(art))detail=flower(17,8,.62,art==='maple'?accent:'#ffc0cb',gilt);
  if(['jade','rain'].includes(family[art]))detail=p(gilt,'M10 4Q20 3 17 13Q10 12 10 4M17 13Q17 5 25 5Q24 12 17 13');
  return imageURL(svg('0 0 32 32',`<rect width="32" height="32" rx="10" fill="${ink}"/>`+
    `<rect x=".6" y=".6" width="30.8" height="30.8" rx="9.4" fill="${sky}" stroke="${gilt}" stroke-opacity=".65"/>`+
    detail+line('#fff6dc',2,'M5 18Q8 18 11 15.5Q15.5 12.2 21 16Q24 18 27 18M5 23.6Q8 23.6 11 21Q15.5 17.7 21 21.6Q24 23.6 27 23.6')));
}

function pine(x,y,k,ink,snow,lit){
  return g(x,y,k,line(ink,3,'M0 0V-45')+
    p(ink,'M0-56Q-4-42-11-35L-6-36Q-9-28-15-24L-9-25L-19-12L-12-14L-21-6Q0-2 21-6L12-14L19-12L9-25L15-24Q9-28 6-36L11-35Q4-42 0-56')+
    (snow?p('#e3f7fa','M0-56Q-4-42-11-35L-1-40L11-35Q5-41 0-56M-5-34L-15-24Q-7-25-2-29L6-26L-1-32ZM5-24L14-13L3-17L-13-13L-4-21L-5-18Z'):'')+
    (lit?line('#eaba62',1.4,'M-8-34Q4-29 10-30M-13-19Q0-19 11-25M-16-13Q0-8 15-11')+
      dot(-5,-33,2.3,'#ef594b')+dot(6,-30,1.8,'#fff8b7')+dot(2,-21,2.4,'#ff6055')+
      dot(-9,-18,1.9,'#fff9c6')+dot(10,-11,2,'#ff676a')+star(0,-56,.62,'#ffe28d'):''));
}

function home(x,y,k,c,snow){
  return g(x,y,k,p(c.hill,'M-22 0V-16L-12-25H12L21-15V0Z')+p(c.ink,'M-22 0V-15H3L12-25V0Z')+
    p(c.accent,'M-25-14L-14-25H14L4-14Z')+line(snow?'#fff9ed':c.gilt,2.4,'M-25-14L-15-25H14L23-14')+
    p('#ffce78','M-17-10h4v6h-4zM-8-10h4v6h-4zM8-12h6V0H8z')+dot(10,-7,10,'url(#halo)'));
}
function tower(c,snow){
  return g(550,164,.97,
    p(c.gilt,'M-4-89L-157-122L-157-91Z','opacity=".15"')+
    p('#fff0d5','M-8-76L-14 0H14L8-76Z')+p('#6087a8','M4-77L6 0H14L8-77Z')+
    p('#d94838','M-10-56H10L11-42H-11ZM-13-20H13L14-7H-14Z')+
    p(c.ink,'M-12-75V-79H12V-75ZM-3-63V-69H1V-63ZM-3-29V-35H1V-29ZM-3 0V-9A3 3 0 0 1 3-9V0Z')+
    line(c.ink,1.5,'M-14-77V-83H14V-77M0-92V-112')+
    p(c.accent,'M-14-93Q-2-98 0-104Q2-98 14-93Z')+
    (snow?line('#f1fcff',2,'M-12-94L0-103L12-94'):'')+
    p('#fff7b8','M-7-92H7V-81H-7Z')+line(c.ink,1.7,'M-7-92V-81M7-92V-81')+
    dot(0,-87,31,'url(#halo)')+glint(0,-87,1,'#fffed6'));
}

function pagoda(c){
  const floor=i=>g(0,-i*20,1-i*.115,
    p(c.ink,'M-19 0V-15H19V0H-19M-35-21Q-15-16 0-30Q15-16 35-21L20-13H-20Z')+
    line(c.gilt,1.5,'M-34-21Q-15-16 0-30Q15-16 34-21')+
    p('#ffbd6c','M-13-11h4v8h-4zM-5-11H5V0H-5zM9-11h4v8H9z')+
    dot(-24,-11,3,'#ff5540')+dot(24,-11,3,'#ff5540'));
  return g(552,159,1.02,repeat(3,floor)+line(c.ink,1.8,'M0-58V-78')+dot(0,-76,2,c.gilt));
}
function sail(x,y,k,c,red){
  return g(x,y,k,line('#fff0ba',1.4,'M-29 8H25 M-13 13H16 M-20 18H-5','opacity=".62"')+
    p(c.ink,'M-30-3Q-8 1 30-5L19 4H-19Z')+line(c.gilt,2,'M-30-3Q-8 1 30-5')+
    line(c.ink,2,'M1-54V-1')+p(red?'#fb5030':'#fff2ce','M-1-48Q-22-26-23-9L-1-6Z')+
    p(red?'#ffab4b':'#ffd47d','M-1-48L-10-9L-1-6Z')+p(red?'#ffdd88':'#fffbeb','M4-40Q16-22 22-10L4-7Z')+
    p('#ff6645','M1-55L-13-51L1-48Z'));
}
function dragon(c){
  return g(427,190,.91,p(c.ink,'M-84 0L-61 6H56L83-21L62-10L-71-12Z')+
    p('#f05035','M-95-28L-76-33Q-71-43-61-41L-52-47L-52-35L-43-36L-56-24Q-58-14-45-12H65L57-5H-64L-66-23L-91-19Z')+
    line(c.gilt,3,'M-89-31L-73-33L-65-38L-50-40M-66-37L-72-50L-60-43M-85-23L-89-14L-93-18M-84-18L-65-19L-57-6H55L80-20')+
    dot(-71,-31,4,'#fff4dc')+dot(-72,-31,2,c.ink)+dot(-90,-26,1.5,c.ink)+
    repeat(7,i=>g(-35+i*13,0,1,dot(0,-18,4,c.ink)+p('#ee5528','M-6-20L-2-24H4L6-20Z')+
      line(c.gilt,2,'M-3-12L10 8')+line(c.gilt,4,'M8 5L12 11')))+
    line(c.ink,2,'M50-11V-47')+p(c.accent,'M50-45L78-39L50-32Z')+
    line(c.gilt,1.4,'M-53 14H12M26 14H48M-72 10H-39'));
}

function fireworks(x,y,k,color){
  return g(x,y,k,repeat(12,i=>
    line(color,1.7,'M0-12V-34M0-39V-43M2-7L7-26',`transform="rotate(${30*i})"`))+
    dot(0,0,12,'url(#halo)')+glint(0,0,.85,'#fffcdd'));
}
function lantern(x,y,k){
  return g(x,y,k,line('#ffd881',1.8,'M0-128V-21M0 16V34')+dot(0,0,43,'url(#halo)')+
    `<ellipse rx="21" ry="18.5" fill="#fb4936"/>`+
    p('#c0222d','M-8-17Q-26 0-8 17C-25 14-25-14-8-17M8-17Q26 0 8 17C25 14 25-14 8-17')+
    line('#ffb147',1.5,'M-7-17Q-19 0-7 17M7-17Q19 0 7 17M0-17V17')+
    line('#ffda7e',4,'M-7-18H7M-7 18H7')+p('#ff6b36','M-2 24H2L3 39H-3Z')+dot(0,24,2,'#ffcd6c'));
}
function bridge(c){
  return g(440,168,1,p(c.ink,'M-142-1Q0-81 142-1L88 1Q78-28 68 1H51Q0-66-51 1H-68Q-78-28-88 1Z')+
    line(c.gilt,2.7,'M-142-2Q0-82 142-2')+line(c.ink,2,'M-142-10Q0-90 142-10')+
    repeat(15,i=>g(17*i-119,Math.round((i-7)**2*.59)-42,1,line(c.ink,2,'M0-11V4')+dot(0,-12,2,c.gilt))));
}
function hare(c){
  return g(407,98,.96,
    dot(0,0,70,'url(#halo)')+dot(0,0,53,'#ffe6a3')+
    line('#fff1cf',1.2,'M0-57A57 57 0 1 1-.01-57')+
    p('#e4ac5d','M-49 18Q-27 24 4 19T49 18A53 53 0 0 1-49 18')+
    p('#c88952','M-39 34Q-17 32-6 36T39 35A53 53 0 0 1-39 34')+
    dot(23,19,6,'#fffaf1')+
    p('#fffaf1','M-18 28Q-23 25-16 19Q-14 7-22 4Q-35-5-21-15Q-32-34-28-37Q-22-40-14-17Q-17-41-12-40Q-6-38-8-15Q2-10-3 1C21-5 26 19 17 24L24 28H9Q4 25-3 28Z')+
    line('#efb7a6',1.9,'M-24-31L-18-17M-12-35V-19')+dot(-20,-6,1.75,c.ink)+
    dot(-16,-2,2.3,'#ffcaba')+flower(30,4,.59,'#fbac43',c.ink)+flower(-32,25,.49,'#fff3ba',c.ink));
}
function blossom(c,art){
  const t=art==='plum'?'#ef5c5e':art==='rabbit'?'#ffbb43':'#ffa7a0';
  const shape=p(c.ink,'M694 7L630 25L604 45L530 58L495 49L483 51L503 54L532 64L594 54L573 82L538 91L574 86L615 52L691 30Z')+
    line(c.ink,3,'M599 49L554 26L538 11M553 25L517 23M532 61L496 78M647 30L622 79L625 93');
  return shape+[[630,30],[604,47],[584,60],[569,86],[556,27],[539,61],[516,24],[495,76],[622,81],[665,18],[532,14],[536,88],[487,51]]
    .map(([x,y],i)=>flower(x,y,[.6,.95,.8][i%3],i%4?t:'#ffead0',c.gilt)).join('');
}
function willow(c){
  return p(c.ink,'M680 0H586Q547 32 462 25Q539 44 600 18Q648 20 680 7Z')+
    repeat(8,i=>g(485+21*i,30-i*3.5,[.72,.43,.91,.56,1,.7,.83,1.28][i],
      line(c.hill,1.6,'M0 0Q3 30-22 84')+
      p(i%2?c.hill:'#7db792','M-1 10Q-16 19-19 37L-1 10Q11 13 4 43L-3 25Q-27 43-27 58L-7 39Q4 51-8 72L-12 57Q-30 66-38 87L-16 68Q-11 86-27 99L-22 79Z')));
}
function leaves(c,bamboo){
  return line(c.ink,5,'M690 0L624 21L590 50L516 66')+repeat(7,i=>g(521+25*i,66-i*10,i%2?.88:1,
    bamboo?p(i%2?'#477f49':c.ink,'M0 0Q-17 4-27 52Q-29 15 0 0Q-38 22-64 7Q-41 9 0 0Q-16-27-49-21Q-30-14 0 0Q24 6 13 60Q13 34 0 0'):
      p(['#f19242','#df502d','#ffd075'][i%3],'M0 0L-2 9L-14 1L-10 13L-24 10L-13 21L-16 26L-4 22L-2 38L5 22L17 29L16 21L29 15L10 14L14 3L2 9Z')));
}
function paperKite(c){
  return g(411,75,1,line('#fffacd',1.3,'M0 24C-10 68-55 29-49 70Q-46 93-88 96')+
    p(c.accent,'M-22-10L8-25L23 1L0 29Z')+p('#fff5dc','M-22-10L5-4L0 29ZM8-25L5-4L23 1Z')+
    line(c.gilt,1.3,'M-22-10L23 1M8-25L0 29M-22-10Q-19 10-36 13M23 1Q37 15 18 28')+
    p('#ed7442','M-10 41L-19 31L-23 43Z M-44 48L-51 34L-56 46Z'));
}
function balloons(c,heart){
  return [c.gilt,'#ff8a74','#fc5666'].slice(heart?1:0).map((color,i)=>g(380+35*i,87-21*(i%2),.88,
    line('#fff9eb',1.2,`M0 23Q7 49 ${34-i*38} ${73+25*(i%2)}`)+
    p(color,heart?'M0-8C-23-42-42-3 0 26C42-3 23-42 0-8':'M0 24C-60-43 60-43 0 24L4 28H-4Z')+
    line('#fffbe5',2.5,'M-13-4Q-13-9-9-11'))).join('');
}
function pumpkin(x,y,k){
  return g(x,y,k,line('#5f8242',5,'M2-9L-2-24L4-29')+
    p('#fa8e32','M0-17C-34-27-35 26 0 17C35 26 34-27 0-17')+dot(0,0,35,'url(#halo)')+
    p('#47243a','M-17 0L-8-9L-5 1ZM5 1L9-9L16 0ZM-13 5L-6 8V5L2 8L7 4L9 6L14 4Q1 22-13 5'));
}
function lotus(x,y,k,c){
  return g(x,y,k,p('#388570','M-3 0C-30-14-55 9-4 7C55 9 33-15 1 0L19-1Z')+
    p(c,'M0 3Q-18 2-23-12L-11-8L-15-20L-5-15Q-4-23 0-26Q4-23 5-15L15-20L11-8L23-12Q18 2 0 3')+
    p('#fff1de','M0 3Q-6-8 0-18Q6-8 0 3M0 3L-16-9Q-6-7 0 3L16-9Q6-7 0 3'));
}
function wheat(c){
  return repeat(9,i=>g(538+14*i,270,.8+.17*(i%4),
    line('#efb356',2,'M0 0Q-15-57-31-73')+p(i%2?'#e9ae46':c.gilt,'M-32-69Q-44-77-42-88Q-33-82-32-69Q-37-88-25-89Q-22-74-30-68Q-49-78-50-66Q-46-60-24-57Q-58-63-44-52L-18-43Q-8-49-15-65L-23-55Q-18-75-22-77Z')));
}

// The common waterline stays at y=168, so swapping festival cards never
// moves the boat or the silhouettes out of a narrow masthead.
function coast(c,winter,day,quiet){
  const defs=`<defs>
    <linearGradient id="sky" x2="0" y2="1">
      <stop stop-color="${day?c.day:c.ink}"/><stop offset=".5" stop-color="${day?c.mist:c.sky}"/>
      <stop offset="1" stop-color="${day?'#fff2d4':c.mist}"/>
    </linearGradient>
    <linearGradient id="sea" x2="0" y2="1">
      <stop stop-color="${c.mist}"/><stop offset=".24" stop-color="${c.bay}"/><stop offset="1" stop-color="${c.ink}"/>
    </linearGradient>
    <radialGradient id="halo"><stop stop-color="#fffcd6"/><stop offset=".19" stop-color="#ffd66c" stop-opacity=".7"/><stop offset="1" stop-color="#ffb738" stop-opacity="0"/></radialGradient>
    <radialGradient id="haze"><stop stop-color="${c.mist}" stop-opacity=".7"/><stop offset="1" stop-color="${c.mist}" stop-opacity="0"/></radialGradient>
    </defs>`;
  const ridges=p(c.hill,'M0 116L119 139L216 93L270 121L321 90L343 108L363 101L414 137L484 93L517 122L609 87L680 127V171H0Z','opacity=".56"')+
    p(winter?'#eefaff':c.mist,'M278 115L321 90L343 108L363 101L388 119L359 109L346 117L319 99L322 107L307 103ZM442 119L484 93L517 122L477 104L485 113L467 107Z',winter?'':'opacity=".56"')+
    p(c.hill,'M0 115L167 144L228 127L279 135L311 114L365 141L404 144L449 128L470 134L513 120L546 138L610 115L680 86V170H0Z')+
    p(c.ink,'M0 109L123 138L175 121L199 135L292 122L330 146L373 151L441 162L496 150L527 151L590 130L641 128L680 116V174H0Z','opacity=".52"');
  const clouds=p('#fffbeb','M177 85Q270 69 323 87L272 83L251 90ZM367 120L459 111L432 120L486 119L390 127ZM502 67L635 54L573 67L535 68Z','opacity=".17"');
  const waves=repeat(35,i=>{
    const x=251+(i*79)%428,y=171+(i*i*7+i*5)%78;
    return `M${x} ${y}h${7+i*67%48}`;
  });
  return defs+p('url(#sky)','M0-30H680V170H0Z')+
    `<ellipse cx="456" cy="136" rx="249" ry="150" fill="url(#haze)"/>`+
    (day||quiet?'':p('#fffbe1',repeat(43,i=>`M${180+i*193%490} ${7+i*43%103}h1.9v1.9h-1.9Z`),'opacity=".79"')+
      glint(342,75,.62,'#fff5d8')+glint(504,37,.56,c.gilt)+glint(472,76,.43,'#fff5e9')+glint(611,48,.8,c.gilt))+
    clouds+ridges+p('url(#sea)','M0 168H680V306H0Z')+
    line('#fffdf7',1.5,waves,'opacity=".33"')+
    p(c.gilt,'M398 168H451L432 173H414L425 175H398L412 179H430L407 182H440L432 186H402L406 193L363 195L412 196L392 202L445 206L416 210L475 211L387 214L430 217L360 221L390 214L333 210L389 207L379 197L409 191L393 181L405 175Z','opacity=".23"');
}

function town(c,art,winter){
  let skyline='';
  if(art==='city'||art==='sunrise'){
    skyline=repeat(15,i=>g(323+i*22,163,1,p(i%2?c.ink:c.hill,`M0 0v-${25+(47*i)%34}h20V0Z`)+
      p(c.gilt,repeat(3,j=>`M4 -${10+j*12}h3v4H4ZM13 -${12+j*10}h3v4h-3Z`),'opacity=".78"')))+
      g(485,157,.75,line(c.ink,4,'M0 0V-113M-13 0L0-73L13 0')+dot(0,-82,9,c.gilt)+dot(0,-40,14,c.ink)+line(c.gilt,3,'M-14-40H14'));
  }
  const shrine=['lantern','lights','crimson','maple','rabbit','city','sunrise','dragon','river'].includes(art);
  const islands=p(c.ink,'M426 169Q454 165 465 160L524 151L570 155L599 139L680 123V193L650 184L600 178L615 172L542 176L546 172Z')+
    p(winter?'#e6f7ff':c.mist,'M438 167L463 158L537 150L559 155L616 130L677 121L687 140L615 138L562 162L489 159Z',winter?'':'opacity=".22"');
  const lanternHouse=shrine?pagoda(c):tower(c,winter);
  return skyline+islands+
    pine(582,152,.89,c.ink,winter)+pine(609,145,1.29,c.ink,winter)+pine(638,138,.93,c.hill,winter)+
    pine(515,156,.84,c.ink,winter)+pine(526,152,.48,c.ink,winter)+lanternHouse+
    home(468,167,.65,c,winter)+home(498,164,.91,c,winter)+home(581,167,.8,c,winter)+
    line(c.gilt,1.7,'M474 176h42M523 179h18M488 183h30M513 187h15M568 180h21M552 193h23M495 198h32M515 205h23','opacity=".72"');
}

function snowBank(c,art,seed){
  const fir=art==='tree'||art==='pine';
  return p(c.ink,'M0 196L235 207L299 177L328 193L351 218L394 224L420 252H0ZM462 270L496 243L549 231L582 204L624 191L678 164L690 266Z')+
    p('#d5ebf4','M252 200Q300 174 324 186L344 207L375 221L325 208L279 224ZM497 244Q567 209 574 202L641 184L687 140V168L651 204L588 201L557 229Z')+
    pine(301,191,1.19,c.ink,true)+pine(331,211,.95,c.ink,true)+pine(636,208,1.94,c.ink,true,art==='tree')+
    pine(580,216,1.05,c.ink,true)+pine(608,208,1.52,c.ink,true,fir)+pine(554,228,.82,c.ink,true)+
    (art==='tree'?p(c.accent,'M576 216h18v15h-18zM598 217v-7h20v17h-20Z')+line(c.gilt,2,'M585 216v15M609 210v17'):'')+
    (art==='plum'?blossom(c,art):'')+
    (art==='tree'?star(413,59,1.4,c.gilt)+line(c.gilt,1.3,'M411 59Q385 37 312 43M411 59Q375 47 335 50','opacity=".78"'):
      flake(414,61,1.52,'#fff3c1')+flake(359,38,.67,'#d5f8ff')+flake(466,90,.56,'#eefcff'))+
    p('#fff',repeat(41,i=>`M${283+(i*61+seed*3)%391} ${9+(i*41+seed*5)%204}h${i%3+1}v${i%3+1}h-${i%3+1}Z`),'opacity=".79"');
}

function zodiacSky(c,art){
  if(art==='bridge'){
    return line(c.gilt,1,'M271 126Q380-33 657 74M323 135Q433-15 681 71','opacity=".5"')+
      p('#ffddae',repeat(54,i=>`M${287+7*i} ${Math.round(51+.00119*(i*7-241)**2+(i*47%27)-18)}l2-1l1 2l-2 1Z`))+
      glint(369,80,1.3,'#ffedd2')+glint(527,48,1.55,'#ffeac3')+
      p(c.ink,'M417 58Q438 59 443 75Q454 65 469 74Q453 72 442 85Q438 68 417 58M453 97Q465 86 476 95Q481 80 501 81Q486 86 479 103Q467 95 453 97Z');
  }
  if(art==='lights'){
    return repeat(7,i=>g(322+i*49,18+((i*57)%90),.36+((i*29)%44)/100,
      dot(0,0,35,'url(#halo)')+p('#ff7541','M-11-12Q0-19 11-12L7 12H-7Z')+p('#ffdb85','M-7 12Q-1-8 7 12Z')));
  }
  return '';
}

function scene(c,fest,day){
  const {art,id}=fest, winter=['snow','pine','tree','plum'].includes(art);
  const quiet=art==='mist'||art==='river';
  const seed=[...id].reduce((n,s)=>n+s.charCodeAt(0),0);
  const red=['lantern','lights','crimson','city','sunrise','fireworks'].includes(art);
  const arch=['mist','willow','bridge'].includes(art);
  let picture=coast(c,winter,day,quiet);
  if(['crimson','city','fireworks'].includes(art))picture+=fireworks(404,59,1.05,c.gilt)+fireworks(486,94,.55,'#fff1c2')+fireworks(587,44,.66,'#ff938a');
  if(art==='rabbit')picture+=hare(c);
  picture+=arch?bridge(c):town(c,art,winter);
  picture+=zodiacSky(c,art);
  if(art==='dragon')picture+=dragon(c);
  else if(quiet)picture+=g(394,193,.82,p(c.ink,'M-36-6Q0 0 36-6L22 4H-20ZM-18-4Q-8-28 2-4')+line(c.ink,2,'M10-5L4-21M-1-19L5-23L10-19M5-14L26 5'));
  else if(art==='bridge'||art==='heart')picture+=sail(398,203,.64,c,false)+sail(466,212,.68,c,true);
  else picture+=sail(410,197,.89,c,red);
  if(winter)return picture+snowBank(c,art,seed);
  picture+=p(c.ink,'M0 193L275 193L321 208L360 219L370 237L411 260H0ZM452 265L506 237L551 236L635 194L680 184V260Z');
  if(art==='lantern'||art==='crimson'||art==='lights'){
    picture+=blossom(c,art)+lantern(341,73,1.14)+lantern(397,39,.72)+lantern(605,72,.74);
  }else if(['rose','heart','rabbit','meadow'].includes(art))picture+=blossom(c,art);
  if(art==='rose'||art==='meadow'){
    picture+=repeat(12,i=>flower(518+i*15,235-(i*5+(i*17)%22-12),i%2?1:.65,i%3?'#ffc3ab':c.accent,c.gilt));
    if(art==='meadow')picture+=g(562,221,.85,p(c.gilt,'M-18 0C-19-47 19-47 18 0C15 20-15 20-18 0')+line(c.accent,4,'M-14-18L-6-11L0-20L8-11L14-18M-17-3H17'));
  }
  if(art==='maple'||art==='dragon')picture+=leaves(c,art==='dragon');
  if(['mist','willow','lotus'].includes(art))picture+=willow(c);
  if(art==='wheat')picture+=wheat(c);
  if(art==='lotus'||art==='dragon'||art==='river'){
    picture+=lotus(513,221,1.1,art==='river'?c.gilt:'#ff98a6')+lotus(590,210,.85,'#ffd2ca')+lotus(329,201,.49,'#ff9ca2');
    if(art==='river')picture+=dot(513,203,19,'url(#halo)')+dot(590,195,15,'url(#halo)');
  }
  if(art==='balloon'||art==='heart')picture+=balloons(c,art==='heart');
  if(art==='kite')picture+=paperKite(c);
  if(art==='pumpkin')picture+=pumpkin(536,226,.79)+pumpkin(589,205,1.2)+
    p(c.ink,'M337 69L350 62L363 67L364 62L371 62L374 66L383 52L399 52L389 60L386 70L378 69L370 79L360 73L349 77L347 71Z');
  if(art==='mist')picture+=line('#dcf2ea',1,repeat(33,i=>`M${247+i*53%418} ${i*67%183}l-9 23`),'opacity=".47"');
  if(['harbour','sunrise','willow','wheat','maple','dragon','mist'].includes(art))
    picture+=line(quiet?c.ink:'#fff6de',2.4,'M352 64Q365 60 372 69Q376 59 385 57M424 90Q433 85 440 94Q442 87 452 83M392 56Q400 55 404 61Q405 56 414 52');
  return picture;
}

// A separate transparent frieze above the workbench. A shallow space needs
// a real horizontal composition rather than a crop of the vertical harbour.
function frieze(art,c,day){
  const metal=day?'#ac702b':c.gilt, pale=day?'#43849c':'#d1f7ff';
  const green=day?'#266d60':'#67b399',light=day?'#5a9b72':'#9fd2a1';
  const frost=['snow','pine','tree','plum'].includes(art);
  const crimson=['lantern','lights','crimson','city','fireworks','sunrise'].includes(art);
  const quiet=art==='river'||art==='mist';
  const twig=line(green,1.4,'M-6 1Q35 4 86 22')+
    repeat(10,i=>g(9+i*7,i*1.74+2,.89-i*.029,
      p(i%2?green:light,'M-3-1L24 4L0 3L24 11L3 5L15 15L0 6L7 17L-7 2M-4-1L7-10L3-2L18-9L7-1L25-4L10 2Z')))+
    dot(55,18,3.5,'#ff5c4a')+dot(61,21,3,'#d63f41')+dot(62,15,2.5,'#ff8d5a');
  const blossomBranch=line(quiet?green:metal,1.4,'M-2 7Q36 18 60 9L91 14M16 11L40 27L64 25M69 11L82 2')+
    repeat(6,i=>{
      const x=[26,38,53,59,73,84][i],y=[13,26,10,24,6,16][i];
      if(quiet||['willow','dragon','lotus','meadow','harbour'].includes(art))
        return g(x,y,i%2?.9:.72,p(i%3?light:green,'M-1-2Q5 13-13 20Q-10 9-1-2Q14 3 14 17Q6 10-1-2Z'));
      return flower(x,y,i%2?.45:.71,crimson||art==='maple'?i%2?metal:'#ec634c':i%2?c.accent:'#ffb3a5',metal);
    });
  const bough=frost&&art!=='plum'?twig:blossomBranch;
  let middle=glint(119,29,1.26,metal);
  if(frost){
    middle=line(metal,1,'M120 0V23M84 20V39M156 20V34')+
      (art==='tree'?star(120,33,1.3,metal):flake(120,34,1.25,pale))+
      star(84,41,.55,metal)+glint(157,36,.69,metal)+glint(67,30,.44,pale)+glint(136,20,.38,metal);
  }else if(['lantern','lights','crimson'].includes(art))middle=lantern(110,27,.82)+lantern(139,15,.57);
  else if(crimson)middle=fireworks(110,30,.53,metal)+fireworks(153,20,.36,c.accent);
  else if(art==='rabbit')middle=g(-18,-1,.34,hare(c));
  else if(art==='dragon')middle=g(-82,-45,.48,dragon(c));
  else if(art==='lotus'||art==='river')middle=lotus(120,40,.71,quiet?metal:'#ff9bb0');
  else if(art==='kite')middle=g(-50,-6,.41,paperKite(c));
  else if(art==='heart'||art==='balloon')middle=g(-47,-11,.4,balloons(c,art==='heart'));
  else if(art==='pumpkin')middle=pumpkin(120,31,.84);
  else if(art==='maple'||art==='rose'||art==='meadow')middle=flower(120,29,1.51,art==='rose'?'#ff96ae':c.accent,metal);
  else middle=line(metal,1.5,'M92 32Q104 27 112 36Q118 27 130 27M123 19Q132 16 138 22Q143 14 151 14')+
    (art==='bridge'?glint(111,16,.69,metal)+glint(139,38,.72,metal):'');
  return `<defs><radialGradient id="halo"><stop stop-color="${metal}" stop-opacity=".5"/><stop offset="1" stop-color="${metal}" stop-opacity="0"/></radialGradient></defs>`+
    line(metal,.9,'M0 17Q51 44 120 0Q182 44 240 17','opacity=".65"')+
    bough+`<g transform="translate(240 -4) scale(-1 1)">${bough}</g>`+
    (quiet?'':glint(51,38,.38,metal)+glint(189,34,.48,metal)+dot(96,26,1.3,metal)+dot(149,46,1.5,metal))+middle;
}

// One drawing per motif, shared by the little harbour, the page and the
// album. The data URLs are rasterised at their displayed size, never redrawn
// on a timer. The darker strokes are for the pale daytime sky.
const motifs={
  snow:['fall','落一场雪',(c,light)=>flake(0,0,1,light?'#4287b3':'#dbf6ff')+dot(0,0,2,'#fff')],
  plum:['fall','赏梅花',(c,light)=>flower(0,0,1,light?'#c95471':'#ffafba','#ffe29b')],
  petal:['fall','洒落花瓣',c=>p('#ef8499','M-8-7Q-5-12 0-7Q7-11 8-4Q7 6-4 10Q-11 0-8-7')+line(c.gilt,1,'M-4 9Q0 4 1-2')],
  gold:['fall','落一场桂花雨',c=>flower(0,0,.9,'#eaa447',c.gilt)],
  maple:['fall','吹落枫叶',c=>p('#ef8744','M0-11L2-5L6-7L5-2L11-4L8 1L10 3L2 6L0 11L-1 6L-10 4L-8 1L-11-3L-5-2L-7-8L-2-5Z')+line(c.gilt,1,'M0 8V-6M-5-2L0 3L5-1')],
  leaf:['fall','拂过新绿',()=>p('#51b99a','M-9 8Q-11-6 10-10Q8 9-9 8')+line('#d0f494',1.4,'M-10 9L5-5')],
  bamboo:['fall','飘过粽叶',()=>p('#31aa8a','M-11 10Q-8 1 11-10Q3 2-11 10M-9 10Q3-2 10 0Q6 4-9 10')+line('#ffde87',1,'M-5 5L-2 7')],
  grain:['fall','吹过麦浪',c=>line('#d49030',1.3,'M-6 11L4-6')+p('#e9ac42','M-4 6Q-10 1-6-5Q-2-1-4 6M-3 6Q0-1 7 0Q4 5-3 6M0-1Q-5-4-2-10Q3-6 0-1M1-1Q5-7 10-6Q7-2 1-1')+p(c.gilt,'M2-4Q3-10 8-11Q7-6 2-4')],
  lamp:['rise','放飞花灯',()=>p('#ed6442','M-8-8Q0-12 8-8L5 6H-5Z')+p('#ffc878','M-4-9H4L2 5H-2Z')+line('#ffd679',2,'M-4 7H4M0 7V11')],
  balloon:['rise','放飞气球',c=>line(c.gilt,1.2,'M0 3Q-3 7 0 11')+p(c.accent,'M0 4C-15-8-2-15 4-10Q12-5 0 4')+dot(-3,-6,1.5,'#fff')],
  heart:['rise','放飞爱心',()=>p('#f87b93','M0-4C-8-16-19-1 0 10C19-1 8-16 0-4')+dot(-5,-4,1.6,'#ffeddf')],
  kite:['rise','放纸鸢',c=>p('#4097ce','M-6-6L3-11L10-4L1 5Z')+p(c.gilt,'M-6-6L2-4L1 5M3-11L2-4L10-4')+line('#f29156',1.25,'M1 5Q0 9-4 7T-10 11')],
  pumpkin:['rise','点亮南瓜灯',()=>pumpkin(0,2,.37)],
  egg:['rise','找彩蛋',c=>p('#bc89d1','M0-11C-8-11-14 10 0 10C14 10 8-11 0-11')+line(c.gilt,2.2,'M-7-1L-4 2L0-1L4 2L7-1M-5 6H5')],
  sail:['glide','扬帆出港',c=>g(0,6,.31,sail(0,0,1,c,true))],
  waterlight:['glide','放一盏河灯',c=>p('#f29360','M-11 0H11L7 5H-7Z')+p(c.gilt,'M0 0Q-5-2 1-10Q5-2 0 0')+line('#d89c57',1.2,'M-5 8H7M-1 11H3')],
  rain:['rain','泛起雨纹',(c,light)=>line(light?'#407a95':'#96cce1',1.6,'M3-10L-3 9')+dot(-3,9,1.7,c.gilt)],
  ripple:['ripple','泛起涟漪',(c,light)=>'<ellipse rx="10" ry="4" fill="none" stroke="'+(light?'#387b9c':'#a2d9ed')+'" stroke-width="1.4"/>'],
  meteor:['shoot','许个心愿',c=>line('#a38add',1.3,'M11-8L-6 4')+line('#ffdba1',1.5,'M1-1L-6 4')+glint(-6,4,.65,'#f5d778')],
  dew:['glow','凝一滴露',(c,light)=>p(light?'#549cb6':'#83ccdf','M0-11C1-8 14 8 0 9C-14 8-1-8 0-11')+dot(-3,3,2,'#faffff')],
  firefly:['glow','点亮萤火',(c,light)=>dot(0,0,11,'url(#halo)')+dot(0,0,3.3,light?'#ac7b17':'#fff99a')],
  star:['glow','点亮星光',(c,light)=>glint(0,0,1.2,light?'#b87520':c.gilt)]
};
const halo='<defs><radialGradient id="halo"><stop stop-color="#ffef99"/><stop offset="1" stop-color="#ffce59" stop-opacity="0"/></radialGradient></defs>';
export const motionName=fest=>fest.motion==='fire'?'放烟花':motifs[fest.motion]?.[1];

// Each burst uses three small transparent sprites. The two shells have
// different radii, staggered sparks and downward-curving trails.
function burst(day){
  const amber=day?'#bf7024':'#ffdb84',rose=day?'#ca5155':'#ff8c76';
  const shell=(count,r,ink,offset)=>repeat(count,i=>{
    const angle=(i+offset)*2*Math.PI/count, radius=r*(1-.13*(i%3));
    const x=Math.sin(angle)*radius,y=Math.cos(angle)*radius;
    const pt=(t)=>[x*t,y*t+9*t*t].map(v=>v.toFixed(1)).join(' ');
    return line(ink,1.35,'M'+pt(.51)+'Q'+pt(.69)+' '+pt(.82))+
      line(ink,2,'M'+pt(.92)+'L'+pt(.98));
  });
  const sprite=body=>imageURL(svg('-54 -49 108 108',body));
  return {flow:'fire',sprites:[
    sprite(line(amber,1.6,'M-5 46Q0 24 0 8')+dot(0,0,3,amber)),
    sprite(shell(21,43,amber,0)), sprite(shell(13,34,rose,.33)+glint(0,0,.88,amber))
  ]};
}
export function skyArt(fest,day){
  if(fest.motion==='fire')return burst(day);
  const [flow,,draw]=motifs[fest.motion];
  const c=palette(fest.art,fest.id), ink=day?'#3983ac':'#e1f9ff';
  const motif=imageURL(svg('-12 -12 24 24',halo+draw(c,day)));
  const mote=imageURL(svg('-12 -12 24 24',dot(0,0,8,ink)+dot(-2,-2,3,'#fff')));
  return {flow,sprites:fest.motion==='snow'?[motif,mote]:[motif]};
}

// Keep the fixed field outside the app shell so republishing a quote doesn't
// re-create it. The only timer is the long rest between short firework shows.
function airLayer(parent,cls,kind){
  const node=document.createElement('span');
  node.className='fest-air '+cls;
  node.dataset.motif=kind;
  node.setAttribute('aria-hidden','true');
  parent.append(node);
  return node;
}
function sprite(src,cls){
  const img=document.createElement('img');
  img.alt='';img.draggable=false;img.className=cls;img.src=src;
  return img;
}
// Read the actual gap once at launch. The volume, trading session and
// comparison buttons can all change width. No resize or scroll tracking.
function positionBurst(field,burst,phone){
  const head=document.querySelector('#overview-indices > .overview-section-head');
  const title=head?.querySelector('.overview-index-heading');
  const tools=head?.querySelector('.index-actions');
  if(!title||!tools)return;
  const sky=field.getBoundingClientRect(), actions=tools.getBoundingClientRect();
  let heading=title.getBoundingClientRect();
  if(phone&&title.querySelector('h3')){
    const range=document.createRange();
    range.selectNodeContents(title.querySelector('h3'));
    heading=range.getBoundingClientRect();
  }
  const end=actions.top>=heading.bottom?head.getBoundingClientRect().right:actions.left;
  const space=end-heading.right;
  if(heading.top<(phone?70:66)||heading.bottom>sky.bottom||space<34)return;
  burst.style.left=((heading.right+end)/2-sky.left)+'px';
  burst.style.top=(heading.top+heading.height/2-(phone?5:4))+'px';
  burst.style.width=Math.min(phone?47:98,space-4)+'px';
}
function launch(field,art,index,phone){
  const burst=document.createElement('span');
  burst.className='fest-burst '+['fest-centre','fest-east','fest-west'][index%3];
  if(index%3===0&&field.classList.contains('fest-work'))positionBurst(field,burst,phone);
  for(const [i,cls] of ['fuse','crown','embers'].entries()){
    burst.append(sprite(art.sprites[i],'fest-'+cls));
  }
  field.replaceChildren(burst);
}

// Stagger paths from the first frame. Larger motifs stay in the margins.
// The short upper paths keep a hint of movement above long, opaque tables.
const periods={fall:22,rise:24,glide:18,rain:5,ripple:12,shoot:23,glow:15};
function scatter(parent,art,fest,phone,local){
  const {flow,sprites}=art;
  const snow=fest.motion==='snow', fall=flow==='fall'||flow==='rain';
  const sparse=flow==='shoot'||flow==='glide'||flow==='ripple';
  const edges=local||sparse?0:phone?4:6;
  const wintry=snow&&fest.id!=='term21';
  const count=local?(sparse?1:phone?2:4):sparse?(phone?3:5):
    wintry?(phone?7:14):(phone?6:10);
  const seed=fest.id.charCodeAt(fest.id.length-1);
  for(let i=0;i<count;i++){
    const edge=i<edges, high=!local&&!edge&&fall&&i<edges+(phone?1:4);
    const small=snow&&i%3===2;
    const size=small?6:(snow?10:sparse?18:13)+(i*7+seed)%5;
    const cls=edge?(i%2?'fest-right':'fest-left'):high?'fest-high':'fest-far';
    const img=sprite(sprites[small?1:0],'fest-mote '+cls);
    const duration=(periods[flow]+(i*5+seed)%9)*(local||high ? .38 : 1);
    const phase=edge?(.14+.82*(i+(i*53+seed)%79/100)/edges):((i*37+seed)%97)/100;
    const width=local?size*(phone ? .5 : .8):edge&&phone?Math.min(size,10):size;
    if(!edge)img.style.left=(local?9+80*(i+.5)/count:6+((i*41+seed)%88))+'%';
    if(!fall&&flow!=='rise'){
      if(sparse&&!local&&!i){
        img.style.left='58%';
        img.style.top=phone?'190px':'94px';
      }else img.style.top=(local?18+((i*29+seed)%48):17+(i*43+seed)%75)+'%';
    }
    img.style.width=width+'px';
    img.style.animationDuration=duration.toFixed(2)+'s';
    img.style.animationDelay=(-phase*duration).toFixed(2)+'s';
    img.style.setProperty('--drift',((i%2?-1:1)*(edge?(phone?2:5):local?6:16+i%9))+'px');
    img.style.setProperty('--turn',(snow?84:flow==='rain'?0:130)*(i%2?1:-1)+'deg');
    parent.append(img);
  }
}

export function atmosphere(fest,{workbench,day,phone,scene,preview}){
  const art=skyArt(fest,day), field=airLayer(document.body,workbench?'fest-field fest-work':'fest-field',fest.motion);
  const local=scene&&airLayer(scene,'fest-local',fest.motion);
  let timer;
  if(art.flow==='fire'){
    let count=0;
    const fire=()=>{
      launch(field,art,count,phone);
      if(local)launch(local,art,count,phone);
      count++;
      timer=setTimeout(()=>{
        field.replaceChildren();
        local?.replaceChildren();
        timer=setTimeout(fire,[37000,28000,33000][count%3]);
      },3200);
    };
    timer=setTimeout(fire,preview?500:3100);
  }else{
    field.dataset.flow=art.flow;
    scatter(field,art,fest,phone,false);
    if(local){
      local.dataset.flow=art.flow;
      scatter(local,day?skyArt(fest,false):art,fest,phone,true);
    }
  }
  return ()=>{
    clearTimeout(timer);
    field.remove();
    local?.remove();
  };
}

// Keep the landscape static. A visitor can play a short animation on demand.
const frames={card:'0 0 680 260',shore:'287 -28 363 330',wide:'67 0 613 248',compact:'245 0 435 234'};
export function illustration(fest,day){
  const c=palette(fest.art,fest.id),cache=new Map();
  let landscape;
  return frame=>{
    if(!cache.has(frame)){
      const drawing=frame==='wide'?svg('0 0 240 64',frieze(fest.art,c,day)):
        svg(frames[frame],landscape??=scene(c,fest,day));
      cache.set(frame,imageURL(drawing));
    }
    return cache.get(frame);
  };
}

export function animation(fest,frame){
  const fire=fest.motion==='fire',c=palette(fest.art,fest.id);
  const [flow,,draw]=fire?['fire']:motifs[fest.motion];
  const ripple=flow==='ripple'||flow==='rain';
  const scene=repeat(fire?4:11,i=>{
    const x=315+((i*89+41)%287), y=20+(i*43+28)%150;
    let symbol;
    if(fire)symbol=fireworks(x,y,.58+(i%3)*.26,i%2?'#fff':c.gilt);
    else if(ripple)symbol=g(x,175+i*61%47,.95,motifs.ripple[2](c,false));
    else symbol=g(x,flow==='glide'?172+i*43%54:y,.53+.16*(i%4),draw(c,false));
    return '<g style="animation-delay:'+(fire?i*480:i*121)+'ms">'+symbol+'</g>';
  });
  const layer=new DOMParser().parseFromString(svg(frames[frame],halo+scene),'image/svg+xml').documentElement;
  const effect=fire||ripple?'bloom':flow==='glow'?'twinkle':flow==='fall'?'drift':flow;
  layer.setAttribute('class','festival-effect '+effect);
  return layer;
}
