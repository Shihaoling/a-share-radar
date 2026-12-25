(() => {
  'use strict';
  const destination = new URL('/', location.origin);
  destination.search = location.search;
  destination.hash = document.documentElement.dataset.fundsSection === 'otc' ? 'funds-otc' : 'funds';
  location.replace(destination.href);
})();
