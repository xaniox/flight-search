import js from '@eslint/js';
import globals from 'globals';

// No build step (ADR 0011): no Pinia store and no router.
const noBuildStep = ['pinia', 'vue-router'].map((name) => ({
  regex: `(^|/)${name}([./@-]|$)`,
  message: `${name} needs a build step or adds a framework the browser code does without (ADR 0011).`,
}));

export default [
  { ignores: ['src/flight_search/web_assets/vendor/'] },
  js.configs.recommended,
  {
    files: ['src/flight_search/web_assets/**/*.js'],
    languageOptions: { globals: globals.browser },
    rules: {
      'no-restricted-imports': ['error', { patterns: noBuildStep }],
    },
  },
  // Sibling folders of web_assets/ do not import from each other; picker/ is
  // the shared folder form/ and results/ may use. A
  // later entry replaces the rule, so each one repeats the no-build-step list.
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
          patterns: [
            ...noBuildStep,
            ...forbidden.map((other) => ({
              regex: `(^|/)${other}/`,
              message: `${folder}/ must not import from ${other}/; move shared code to picker/ or the top of web_assets/.`,
            })),
          ],
        },
      ],
    },
  })),
  {
    files: ['tests/js/**/*.js'],
    languageOptions: { globals: globals.node },
  },
];
