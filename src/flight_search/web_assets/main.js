import { createApp } from './vendor/vue.esm-browser.prod.js';
import SearchForm from './form/search-form.js';
import ResultsApp from './results/results-app.js';
import './theme.js';

createApp({
  components: { SearchForm, ResultsApp },
  template: /* HTML */ `<search-form /><results-app />`,
}).mount('#app');
