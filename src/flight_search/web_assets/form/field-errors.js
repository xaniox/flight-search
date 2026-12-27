// The errors of the search form, without the DOM (ADR 0012). The
// form validates itself (novalidate) and words the browser's findings in
// English per ValidityState flag, because validationMessage comes in the
// language of the system.

const chooseDate = 'Choose a date.';
const wholeNumber = 'Enter a whole number, 0 or more.';

// The text of a control of `type` ('date', 'number' or 'time') with the
// flags of `validity`; '' for a valid one. `beforeStart` marks an End date
// below its `min`, the Start date, and reads like the error of the core.
function validityText({ name, type, min, max, validity }) {
  if (type === 'date') {
    if (validity.rangeUnderflow && validity.beforeStart)
      return 'End date is before the start date.';
    if (validity.rangeUnderflow) return 'Choose today or a later date.';
    if (validity.valueMissing || validity.badInput) return chooseDate;
  }
  if (type === 'number') {
    if (name === 'adults')
      return `Adults must be a whole number from ${min} to ${max}.`;
    if (validity.badInput || validity.rangeUnderflow || validity.stepMismatch)
      return wholeNumber;
    if (validity.valueMissing) return 'Enter a number of nights.';
  }
  if (type === 'time' && validity.badInput)
    return 'Complete the time or clear it.';
  if (type === 'choice' && validity.unknown?.length)
    return `${validity.unknown.join('. ')}. Remove ${
      validity.unknown.length === 1 ? 'it' : 'them'
    } to search.`;
  return '';
}

// The finding of the picker `name`: its chosen `values` that are in
// `unknown`, the values no catalog knows. Each stands as its own chip the
// user can remove in place, so it is an error at the field that holds the
// search back, not a warning (ADR 0016, decision 5). Its words are the
// core's: `messages` holds a template per form field with a `{code}`
// placeholder, from /api/catalogs (ADR 0012). A value `field:code` of the
// destination picker takes the template of its form field, a bare code the
// one of `name`.
export function unknownChoices(name, values, unknown, messages) {
  const texts = values
    .filter((value) => unknown.has(value))
    .map((value) => {
      const [field, code] = value.includes(':')
        ? value.split(':')
        : [name, value];
      return messages[field].replace('{code}', code);
    });
  return texts.length
    ? [{ name, type: 'choice', validity: { unknown: texts } }]
    : [];
}

// The errors per form field and the error of the whole form, from the
// browser's findings `invalid` ([{ name, type, validity }]) and the last
// answer of the server ({ error, field } or null). The server has not seen a
// value the browser rejects, so its answer gives way to any finding; each
// field shows its first finding.
export function fieldErrors(invalid, answer) {
  const byField = {};
  for (const finding of invalid) {
    const { name } = finding;
    const text = validityText(finding);
    if (text && !(name in byField)) byField[name] = text;
  }
  if (invalid.length || !answer) return { byField, form: null };
  if (answer.field)
    return { byField: { [answer.field]: answer.error }, form: null };
  return { byField, form: answer.error };
}

// The hint of the destination field: the warnings of the live estimate
// `estimate` about codes the form cannot fix, such as an unknown country of
// an own region, before the search (ADR 0016, decision 5). A form with
// `errors` has no estimate, and a `failure` stands in place of one, so the
// warnings of the last one go with it, as while it is `stale`, answering
// another mode or destination than the pending one; an unknown chip is an
// error and does not show twice, and the error of an empty destination set
// carries its warnings itself.
export function destinationHint(errors, estimate, failure = '', stale = false) {
  if (stale || failure || errors.form || Object.keys(errors.byField).length)
    return '';
  return (estimate?.warnings ?? []).map((warning) => `${warning}.`).join(' ');
}
