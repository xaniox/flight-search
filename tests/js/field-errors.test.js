import assert from 'node:assert/strict';
import test from 'node:test';
import {
  fieldErrors,
  validityText,
} from '../../src/flight_search/web_assets/form/field-errors.js';

// The form validates itself (novalidate) and words the browser's findings in
// English, per ValidityState flag, instead of the validationMessage in the
// language of the system (LOG-DECISION-45, LOG-REQUIREMENT-29, design note
// P2 §5.2 and §6).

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
      error: 'At least one home airport is required.',
      field: 'home',
    }),
    {
      byField: { home: 'At least one home airport is required.' },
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
        field: 'home',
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
