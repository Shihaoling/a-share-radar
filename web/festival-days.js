// The imagery follows civil dates in Beijing. Never infer market hours from it.
export const DAY = 86400000;
export const beijingDate = now => Math.floor((now + DAY / 3) / DAY) * DAY;

// A snow scene can be previewed outside winter. A different preview replaces it.
export const snowySearch = (fest,season) => fest
  ? fest.motion==='snow'||fest.id==='countdown'||fest.id==='newyear'
  : season==='winter';

const groups = ['传统佳节', '生活与纪念', '世界节日', '二十四节气'];
// id, name, visual, two-character seal, caption, motion. Each seal fits the same slot.
const traditional = [
  ['laba','腊八节','plum','腊八','粥香漫过窗棂，年味近了','plum'],
  ['little','小年','lantern','小年','檐前添一盏灯，把年迎进门','lamp'],
  ['eve','除夕','crimson','除夕','万家灯火，等一桌团圆','fire'],
  ['spring','春节','lantern','新春','春风入港，万家灯火迎新岁','fire'],
  ['yuanxiao','元宵节','lights','元宵','一河灯影，照亮归家的路','lamp'],
  ['dragonhead','龙抬头','kite','春龙','风筝抬头，春风越过山岗','kite'],
  ['shangsi','上巳节','willow','上巳','水边新柳，正好踏青','leaf'],
  ['boat','端午节','dragon','端午','鼓点穿过江面，粽叶飘香','bamboo'],
  ['stars','七夕节','bridge','七夕','星河两岸，今夜有桥','meteor'],
  ['river','中元节','river','中元','放一盏河灯，寄一份思念','waterlight'],
  ['autumn','中秋节','rabbit','中秋','桂花落进茶盏，天涯共此时','gold'],
  ['climb','重阳节','maple','重阳','登高望远，山路开满秋菊','maple'],
  ['coat','寒衣节','mist','寒衣','天凉添衣，遥寄深秋的牵挂','rain'],
  ['xiayuan','下元节','river','下元','山静水长，灯影随波','waterlight']
];
const civic = [
  ['newyear','元旦','fireworks','元旦','新年第一帆，迎着晨光出发','fire'],
  ['women','妇女节','rose','三八','愿每一种选择，都能自在生长','petal'],
  ['tree','植树节','willow','植树','种一株新绿，等一树浓荫','leaf'],
  ['labor','劳动节','harbour','五一','每一盏灯，都有人点亮','sail'],
  ['youth','青年节','kite','青年','把风装进帆里，向远方去','kite'],
  ['mom','母亲节','rose','母亲','把第一束花，留给妈妈','petal'],
  ['children','儿童节','balloon','六一','纸船下水，童心启航','balloon'],
  ['dad','父亲节','harbour','父亲','小时候的灯塔，是爸爸的肩膀','sail'],
  ['july','建党节','sunrise','七一','山河铺展，红帆向前','star'],
  ['army','建军节','sunrise','八一','万里海岸，灯塔长明','star'],
  ['teacher','教师节','maple','师恩','一盏灯点亮另一盏灯','maple'],
  ['national','国庆节','city','国庆','山河锦绣，万家灯火共此时','fire'],
  ['yearend','岁末','snow','岁末','雪落海港，灯火等归舟','snow'],
  ['countdown','跨年夜','fireworks','跨年','最后一班船，驶向新一年','fire']
];
const world = [
  ['love','情人节','heart','有爱','两叶小舟，在港湾相逢','heart'],
  ['easter','复活节','meadow','复活','彩蛋藏在新绿里','egg'],
  ['earth','世界地球日','willow','地球','给海岸留一片绿','leaf'],
  ['ocean','世界海洋日','harbour','海洋','潮声从很远的地方来','sail'],
  ['halloween','万圣夜','pumpkin','南瓜','小港口，今晚亮起南瓜灯','pumpkin'],
  ['thanks','感恩节','maple','感恩','收一枚秋叶，寄给想感谢的人','maple'],
  ['silent','平安夜','pine','平安','灯塔守着雪夜，愿你一路平安','snow'],
  ['christmas','圣诞节','tree','圣诞','松枝挂满星光，海港落了雪','snow']
];
const seasons = [
  ['小寒','snow','寒风过岸，灯火可亲','snow'], ['大寒','plum','雪深处，红梅开了','plum'],
  ['立春','plum','一枝梅先知道，春天来了','plum'], ['雨水','mist','檐下听雨，春水微涨','rain'],
  ['惊蛰','willow','一声春雷，柳梢醒了','leaf'], ['春分','kite','昼夜平分，纸鸢乘风','kite'],
  ['清明','mist','一江烟雨，遥寄思念','rain'], ['谷雨','willow','细雨润新茶，山色又深一层','rain'],
  ['立夏','lotus','小荷初展，风里有了夏天','firefly'], ['小满','wheat','麦穗渐满，风过田埂','grain'],
  ['芒种','wheat','风吹麦浪，远处有人播种','grain'], ['夏至','lotus','白昼悠长，荷风拂岸','firefly'],
  ['小暑','lotus','荷叶撑起一片清凉','firefly'], ['大暑','harbour','海风捎来夏夜的凉意','ripple'],
  ['立秋','wheat','风吹过金色的田野','grain'], ['处暑','kite','暑气渐远，天空高了起来','kite'],
  ['白露','mist','草木凝露，水面微凉','dew'], ['秋分','maple','一半秋光，一半夜色','maple'],
  ['寒露','maple','露水凉了，枫叶红了','dew'], ['霜降','maple','深秋的颜色，留在枝头','maple'],
  ['立冬','pine','初冬的港湾，亮起暖灯','lamp'], ['小雪','snow','第一片雪，落在船舷','snow'],
  ['大雪','snow','雪覆层峦，远山无声','snow'], ['冬至','plum','长夜有灯，白昼渐长','star']
].map(([name,art,line,motion],i)=>['term'+i,name,art,name,line,motion]);

export const categories = groups;
export const festivals = [traditional,civic,world,seasons].flatMap((list,group)=>
  list.map(([id,name,art,seal,caption,motion])=>({id,name,art,seal,caption,group,motion})));
export const byId = new Map(festivals.map(f=>[f.id,f]));

const solar = {
  newyear:[1,1,3], love:[2,14], women:[3,8], tree:[3,12], earth:[4,22],
  labor:[5,1,3], youth:[5,4], children:[6,1], ocean:[6,8], july:[7,1], army:[8,1],
  teacher:[9,10], national:[10,1,7], halloween:[10,31],
  silent:[12,24], christmas:[12,25], yearend:[12,28,3], countdown:[12,31]
};
const lunar = {
  laba:[12,8], little:[12,23,2], eve:[1,0], spring:[1,1,7], yuanxiao:[1,15],
  dragonhead:[2,2], shangsi:[3,3], boat:[5,5], stars:[7,7], river:[7,15],
  autumn:[8,15], climb:[9,9], coat:[10,1], xiayuan:[10,15]
};

// Gregorian Easter (Meeus/Jones/Butcher).
function easter(y){
  const f=Math.floor, a=y%19, b=f(y/100), c=y%100;
  const h=(19*a+b-f(b/4)-f((b-f((b+8)/25)+1)/3)+15)%30;
  const l=(32+2*(b%4)+2*f(c/4)-h-c%4)%7;
  const n=h+l-7*f((a+11*h+22*l)/451)+114;
  return Date.UTC(y,f(n/31)-1,n%31+1);
}

export function almanac(year,calendar){
  const dates=new Map(), events=new Map();
  const add=(id,start,count=1)=>{
    for(let i=0;i<count;i++){
      const day=start+i*DAY;
      if(new Date(day).getUTCFullYear()!==year)continue;
      if(!dates.has(id))dates.set(id,[]);
      dates.get(id).push(day);
      if(!events.has(day))events.set(day,[]);
      events.get(day).push(id);
    }
  };
  // Keep both entries on shared dates (e.g. Mid-Autumn and National Day).
  // Actual lunar dates take precedence over a multi-day holiday backdrop.
  for(const y of [year-1,year]){
    const starts=calendar[y]?.[0];
    if(!starts)continue;
    for(const [id,[m,d,count]] of Object.entries(lunar)){
      const i=(m-1)*4, month=+starts.slice(i,i+2), day=+starts.slice(i+2,i+4);
      add(id,Date.UTC(y+Number(m===12 && month===1),month-1,day+d-1),count);
    }
  }
  for(const [id,[m,d,count]] of Object.entries(solar))add(id,Date.UTC(year,m-1,d),count);
  for(const [id,m,weekday,n] of [['mom',5,0,2],['dad',6,0,3],['thanks',11,4,4]]){
    const first=Date.UTC(year,m-1,1);
    add(id,first+((weekday+7-new Date(first).getUTCDay())%7+7*(n-1))*DAY);
  }
  // Qingming is both a traditional festival and a solar term.
  const terms=calendar[year]?.[1];
  if(terms){
    add('term6',Date.UTC(year,3,+terms.slice(12,14)));
  }
  add('easter',easter(year));
  if(terms)for(let i=0;i<24;i++){
    if(i!==6)add('term'+i,Date.UTC(year,Math.floor(i/2),+terms.slice(i*2,i*2+2)));
  }
  return {dates,events};
}

// Extend the decorations only. Album dates and the "today" marker still
// refer to the festival itself. The two eves have their own matching scenes.
export function themeForDay({dates,events},day){
  const actual=events.get(day)?.[0];
  if(actual==='eve'||actual==='silent')return actual;
  for(const id of ['spring','christmas']){
    const anchor=dates.get(id)?.[0];
    if(anchor!==undefined&&Math.abs(day-anchor)<=2*DAY)return id;
  }
  // In particular, the usual Spring Festival theme runs through day seven.
  return actual;
}

// Colour key shared by the first frame and its optional illustrations.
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
