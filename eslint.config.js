import js from '@eslint/js';
import globals from 'globals';

export default [
  { ignores: ['src/flight_search/web_assets/vendor/'] },
  js.configs.recommended,
  {
    files: ['src/flight_search/web_assets/**/*.js'],
    languageOptions: { globals: globals.browser },
  },
  // Sibling folders of web_assets/ do not import from each other; picker/ is
  // the shared folder form/ and results/ may use (web_assets/AGENTS.md).
  ...Object.entries({
    form: ['results'],
    results: ['form'],
    picker: ['form', 'results'],
  }).map(([folder, forbidden]) => ({
    files: [`src/flight_search/web_assets/${folder}/**/*.js`],
    rules: {
      'no-restricted-imports': [
        'error',
        {
          patterns: forbidden.map((other) => ({
            regex: `(^|/)${other}/`,
            message: `${folder}/ must not import from ${other}/; move shared code to picker/ or the top of web_assets/.`,
          })),
        },
      ],
    },
  })),
  {
    files: ['tests/js/**/*.js'],
    languageOptions: { globals: globals.node },
  },
];
