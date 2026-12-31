import { createApp, watch } from './vendor/vue.esm-browser.prod.js';
import SearchForm from './form/search-form.js';
import ResultsApp from './results/results-app.js';
import { createStore, openLinkedMarketComparison, storeKey } from './store.js';
import { refreshStatus } from './menu.js';
import './theme.js';

const store = createStore();
openLinkedMarketComparison(store, window.location.search);
// A job end may have changed the balances.
watch(() => store.endedJobs, refreshStatus);

createApp({
  components: { SearchForm, ResultsApp },
  template: /* HTML */ `<search-form /><results-app />`,
})
  .provide(storeKey, store)
  .mount('#app');
