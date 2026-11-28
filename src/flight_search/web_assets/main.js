import { createApp } from './vendor/vue.esm-browser.prod.js';
import './app.js';
import ResultsApp from './results/results-app.js';

createApp(ResultsApp).mount('#results-app');
