/* Share the same product and class names between global and fund search.
   The codes, currency and share class always come from the catalogue. */
(() => {
  'use strict';
  const money={CNY:'人民币',USD:'美元',HKD:'港币',EUR:'欧元'};
  function names(name, benchmark='') {
    const label=String(name||'').normalize('NFKC').toUpperCase().replace(/\s+/g,'');
    const product=label+' '+String(benchmark||'').toUpperCase();
    let family;
    if (/中国互联网50(?!\d)|中概互联/.test(product))
      family=['中概互联','中概互联网','中概互联50','中概互联网50','中国互联网50'];
    else if (/恒生科技|恒生TECH/.test(product))
      family=['恒科','恒生科技','恒生科技指数','HSTECH'];
    else if (/中证港股通互联网|恒生互联网科技业/.test(product))
      family=['港股互联网','港股互联'];
    else if (/恒生指数|恒生ETF|沪港通恒生ETF/.test(product))
      family=['恒指','恒生指数','HSI'];
    else if (/恒生中国企业/.test(product))
      family=['国企指数','HSCEI'];
    else if (/纳斯达克100(?!\d)/.test(product))
      family=['纳指100','纳斯达克100'];
    else return [];
    const linked=label.includes('联接'),etf=label.includes('ETF');
    const suffix=/-([A-Z])(?:-(CNY|USD|HKD|EUR))?$/.exec(label);
    const terms=[];
    for (const root of family) {
      const bases=[root];
      if (etf) bases.push(root+'ETF'+(linked?'联接':''));
      if (linked) bases.push(root+'联接');
      for (const base of bases) {
        terms.push(base);
        if (!suffix) continue;
        const group=suffix[1],unit=money[suffix[2]];
        terms.push(base+group,base+group+'类');
        if (unit) terms.push(base+group+unit,base+unit+group);
      }
    }
    return terms;
  }
  names.currency=value=>{
    const suffix=String(value||"").match(/(?:[-(（\s](CNY|USD|HKD|EUR|GBP|JPY|AUD|CAD|CHF)|(人民币|美元|港元|港币|欧元|英镑|日元|澳元|加元|瑞郎))(?:现钞|现汇|份额|计价|对冲)?[）)]?(?:[-\s（(]*[A-EIY][类级]?[）)]?)?$/i);
    return suffix?.[2]||({CNY:'人民币',USD:'美元',HKD:'港元',EUR:'欧元',GBP:'英镑',JPY:'日元',AUD:'澳元',CAD:'加元',CHF:'瑞郎'})[suffix?.[1]?.toUpperCase()]||'披露币种';
  };
  window.GuanlanFundNames=names;
})();
