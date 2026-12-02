import js from '@eslint/js';
import globals from 'globals';

export default [
  { ignores: ['src/flight_search/web_assets/vendor/'] },
  js.configs.recommended,
  {
    files: ['src/flight_search/web_assets/**/*.js'],
    languageOptions: { globals: globals.browser },
  },
  {
    files: ['tests/js/**/*.js'],
    languageOptions: { globals: globals.node },
  },
];
