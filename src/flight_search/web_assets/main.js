import { createApp } from './vendor/vue.esm-browser.prod.js';
import './app.js';
import ResultsApp from './results/results-app.js';
import './theme.js';

createApp(ResultsApp).mount('#results-app');
