// Old bookmarks should land in the live workbench, preserving metric links.
(() => {
  if(!/^\/valuations\/(?:index\.html)?$/.test(location.pathname))return;
  const params=new URLSearchParams(location.search), clean=new URLSearchParams();
  for(const key of ['kind','metric']){
    const value=params.get(key);
    if(/^[a-z_]{1,48}$/.test(value||''))clean.set(key,value);
  }
  location.replace('/'+(clean.size?'?'+clean:'')+'#valuations');
})();
