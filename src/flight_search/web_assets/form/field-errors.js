// The errors of the search form, without the DOM (design note P2, §5.2). The
// form validates itself (novalidate) and words the browser's findings in
// English per ValidityState flag, because validationMessage comes in the
// language of the system (LOG-DECISION-45, LOG-REQUIREMENT-29).

const chooseDate = 'Choose a date.';
const wholeNumber = 'Enter a whole number, 0 or more.';

// The text of a control of `type` ('date', 'number' or 'time') with the
// flags of `validity`; '' for a valid one. `beforeStart` marks an End date
// below its `min`, the Start date, and reads like the error of the core.
export function validityText(type, validity) {
  if (type === 'date') {
    if (validity.rangeUnderflow && validity.beforeStart)
      return 'End date is before the start date.';
    if (validity.rangeUnderflow) return 'Choose today or a later date.';
    if (validity.valueMissing || validity.badInput) return chooseDate;
  }
  if (type === 'number') {
    if (validity.badInput || validity.rangeUnderflow || validity.stepMismatch)
      return wholeNumber;
    if (validity.valueMissing) return 'Enter a number of nights.';
  }
  if (type === 'time' && validity.badInput)
    return 'Complete the time or clear it.';
  return '';
}

// The errors per form field and the error of the whole form, from the
// browser's findings `invalid` ([{ name, type, validity }]) and the last
// answer of the server ({ error, field } or null). The server has not seen a
// value the browser rejects, so its answer gives way to any finding; each
// field shows its first finding.
export function fieldErrors(invalid, answer) {
  const byField = {};
  for (const { name, type, validity } of invalid) {
    const text = validityText(type, validity);
    if (text && !(name in byField)) byField[name] = text;
  }
  if (invalid.length || !answer) return { byField, form: null };
  if (answer.field)
    return { byField: { [answer.field]: answer.error }, form: null };
  return { byField, form: answer.error };
}
