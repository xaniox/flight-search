import assert from 'node:assert/strict';
import test from 'node:test';
import {
  destinationHint,
  fieldErrors,
  unknownChoices,
  validityText,
} from '../../src/flight_search/web_assets/form/field-errors.js';

// The form validates itself (novalidate) and words the browser's findings in
// English, per ValidityState flag, instead of the validationMessage in the
// language of the system (ADR 0012).

const valid = {};

test('a date field asks for a date that is missing or before the minimum', () => {
  assert.equal(validityText('date', { valueMissing: true }), 'Choose a date.');
  assert.equal(
    validityText('date', { rangeUnderflow: true }),
    'Choose today or a later date.',
  );
  // An incomplete date (badInput) reads like a missing one.
  assert.equal(validityText('date', { badInput: true }), 'Choose a date.');
});

test('a nights field asks for a whole number of 0 or more', () => {
  assert.equal(
    validityText('number', { valueMissing: true }),
    'Enter a number of nights.',
  );
  for (const flag of ['rangeUnderflow', 'stepMismatch', 'badInput']) {
    // A badInput (for example `e`) reads like a wrong number.
    assert.equal(
      validityText('number', { [flag]: true }),
      'Enter a whole number, 0 or more.',
      flag,
    );
  }
});

test('a time field asks to complete or clear an incomplete time', () => {
  assert.equal(
    validityText('time', { badInput: true }),
    'Complete the time or clear it.',
  );
});

test('a valid field has no text', () => {
  for (const type of ['date', 'number', 'time'])
    assert.equal(validityText(type, valid), '', type);
});

test('the answer of the server marks the field it names', () => {
  assert.deepEqual(
    fieldErrors([], {
      error: 'At least one origin airport is required.',
      field: 'origin',
    }),
    {
      byField: { origin: 'At least one origin airport is required.' },
      form: null,
    },
  );
});

test('an answer without a field is an error of the whole form', () => {
  const text =
    'No departure and return dates in the range match the weekdays and nights.';
  assert.deepEqual(fieldErrors([], { error: text }), {
    byField: {},
    form: text,
  });
});

test('without findings and without an answer the form has no errors', () => {
  assert.deepEqual(fieldErrors([], null), { byField: {}, form: null });
});

test('browser findings go before the answer of the server', () => {
  // The server has not seen the invalid value, so its answer is stale.
  // The whole answer gives way, its form error too.
  assert.deepEqual(
    fieldErrors(
      [{ name: 'start', type: 'date', validity: { valueMissing: true } }],
      {
        error: 'x',
        field: 'origin',
      },
    ),
    { byField: { start: 'Choose a date.' }, form: null },
  );
  assert.deepEqual(
    fieldErrors(
      [{ name: 'max_nights', type: 'number', validity: { badInput: true } }],
      { error: 'No departure and return dates in the range match.' },
    ),
    { byField: { max_nights: 'Enter a whole number, 0 or more.' }, form: null },
  );
});

test('each field shows its first finding', () => {
  const { byField } = fieldErrors(
    [
      { name: 'start', type: 'date', validity: { valueMissing: true } },
      { name: 'start', type: 'date', validity: { rangeUnderflow: true } },
      {
        name: 'min_nights',
        type: 'number',
        validity: { rangeUnderflow: true },
      },
    ],
    null,
  );
  assert.deepEqual(byField, {
    start: 'Choose a date.',
    min_nights: 'Enter a whole number, 0 or more.',
  });
});

// A chip of a code no catalog knows can be removed in place, so it is an
// error at the destination field that holds the search back (ADR 0016,
// decision 5); the other chips are no finding. The words are the core's
// templates per form field (ADR 0012); the browser fills in the code and
// adds only how to fix it.
test('a chosen unknown destination code is a finding of the destination field', () => {
  const messages = { countries: 'Country {code}', dest: 'Airport {code}' };
  const unknown = new Set(['countries:UK', 'dest:ZZD', 'countries:XX']);
  const findings = unknownChoices(
    'destination',
    ['region:europe', 'countries:UK', 'countries:PT', 'dest:ZZD'],
    unknown,
    messages,
  );
  const { byField, form } = fieldErrors(findings, null);
  assert.deepEqual(byField, {
    destination: 'Country UK. Airport ZZD. Remove them to search.',
  });
  assert.equal(form, null);
  assert.deepEqual(
    fieldErrors(
      unknownChoices('destination', ['dest:ZZD'], unknown, messages),
      null,
    ).byField,
    { destination: 'Airport ZZD. Remove it to search.' },
  );
  assert.deepEqual(
    unknownChoices('destination', ['countries:PT'], unknown, messages),
    [],
  );
});

// An airline chip the catalogue does not know, from the config, a link or a
// saved form, can be removed in place like a destination chip, so it is an
// error at the Airlines field that holds the search back (ADR 0016,
// decision 5). Airline values carry no field prefix; the template is the
// core's for the form field `airlines` (ADR 0012).
test('a chosen unknown airline code is a finding of the Airlines field', () => {
  const messages = { airlines: 'Unknown airline code: {code}' };
  const unknown = new Set(['XX', 'QQ']);
  const findings = unknownChoices('airlines', ['LH', 'XX'], unknown, messages);
  assert.deepEqual(fieldErrors(findings, null), {
    byField: { airlines: 'Unknown airline code: XX. Remove it to search.' },
    form: null,
  });
  assert.deepEqual(unknownChoices('airlines', ['LH'], unknown, messages), []);
});

// The warnings of the live estimate, such as an unknown country code of an
// own region, stand at the destination field before the search, as a hint
// beside the count they belong to (ADR 0016, decision 5).
test('the warnings of the estimate are the hint of the destination field', () => {
  const clean = { byField: {}, form: null };
  const estimate = {
    requests: 4,
    over_limit: false,
    warnings: ['Unknown country code: UK', 'Unknown continent code: EUR'],
  };
  assert.equal(
    destinationHint(clean, estimate),
    'Unknown country code: UK. Unknown continent code: EUR.',
  );
  assert.equal(destinationHint(clean, { ...estimate, warnings: [] }), '');
  assert.equal(destinationHint(clean, null), '');
  // A failed estimate stands in place of the count, and the warnings of the
  // last one may concern codes no longer chosen.
  assert.equal(
    destinationHint(
      clean,
      estimate,
      'The number of requests could not be estimated.',
    ),
    '',
  );
  // A form with errors has no estimate, so its last warnings go with it, and
  // an unknown chip does not show twice; the error of an empty destination
  // set carries its warnings itself.
  for (const errors of [
    {
      byField: { destination: 'No destination airports selected.' },
      form: null,
    },
    { byField: { start: 'Choose a date.' }, form: null },
    { byField: {}, form: 'No departure and return dates match.' },
  ])
    assert.equal(destinationHint(errors, estimate), '', JSON.stringify(errors));
});

// The warnings of the last estimate may concern codes no longer chosen after
// a change of the mode or the destination, until the new one answers; any
// other edit keeps them (see store.estimateStale).
test('the destination field has no hint while the shown estimate is stale', () => {
  const clean = { byField: {}, form: null };
  const estimate = { requests: 4, warnings: ['Unknown country code: UK'] };
  assert.equal(
    destinationHint(clean, estimate, '', false),
    'Unknown country code: UK.',
  );
  assert.equal(destinationHint(clean, estimate, '', true), '');
});
