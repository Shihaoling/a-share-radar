// Used only by the public metric dictionary.
export async function showMetrics(get,node,getJSON) {
  const list = get('catalog-entries'), filter = get('catalog-search'), status = get('catalog-status');
  try {
    let metrics, committed = filter.value, composing = false;
    function update() {
      if (committed === filter.value) return;
      committed = filter.value;
      if (!metrics) return;
      if (committed) document.body.style.minHeight = 'calc(100dvh + ' + Math.ceil(window.scrollY) + 'px)';
      renderCatalog();
      if (!committed) document.body.style.minHeight = '';
    }
    filter.addEventListener('compositionstart', () => { composing = true; });
    filter.addEventListener('compositionend', () => { composing = false; update(); });
    filter.addEventListener('input', e => { if (!composing && !e.isComposing) update(); });
    ({metrics} = await getJSON('metrics'));
    function renderCatalog() {
      const query = committed.normalize('NFKC').toLowerCase().replace(/\s+/g, '');
      const shown = metrics.filter(row => (row.label + ' ' + row.key).normalize('NFKC').toLowerCase()
        .replace(/\s+/g, '').includes(query));
      status.textContent = shown.length ? shown.length + ' 项指标' : '没有匹配的指标';
      list.replaceChildren(...shown.map(row => {
        const card = node('details');
        card.append(node('summary', '', row.label + (row.unit ? ' ' + row.unit : '')),
          node('p', '', row.formula), node('p', '', row.description));
        return card;
      }));
    }
    renderCatalog();
  } catch {
    status.textContent = '暂时无法读取指标口径';
  }
}
