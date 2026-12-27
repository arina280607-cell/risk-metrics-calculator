import assert from 'node:assert/strict'
import test from 'node:test'
import { currencyWarnings, formatDataDate, parseCalculation } from '../src/api.ts'

const inputs = [{ isin: 'RU000A000032', quantity: 100 }]
function success(changes = {}) {
  return {
    index: 0, status: 'SUCCESS', ...inputs[0], currency: 'USD',
    fx_to_rub: '90', fx_as_of_date: '2026-12-03',
    position_value: '8550000', result_value: '-3419.145',
    duration_used: '4', convexity_used: '20', rate_shift_bps: 1,
    ...changes,
  }
}
function response(changes = {}) {
  return {
    calculation_id: 'demo-check', metric: 'DV01', result_currency: 'RUB',
    status: 'SUCCESS', results: [success()], total_value: '-3419.145',
    snapshot: { as_of_date: '2026-12-04' }, snapshot_warning: null,
    ...changes,
  }
}

test('older FX remains successful, retains the backend total and becomes a warning', () => {
  const result = parseCalculation(response(), inputs)
  assert.equal(result.status, 'SUCCESS')
  assert.equal(result.total_value, -3419.145)
  assert.deepEqual(currencyWarnings(result.results), [
    { currency: 'USD', rate: 90, date: '2026-12-03' },
  ])
})

test('a same-date rate and ruble coefficient do not produce an FX warning', () => {
  for (const changes of [
    { fx_as_of_date: '2026-12-04' },
    { currency: 'RUB', fx_to_rub: '1' },
  ]) {
    const result = parseCalculation(response({ results: [success(changes)] }), inputs)
    assert.deepEqual(currencyWarnings(result.results), [])
  }
})

test('the backend snapshot warning is preserved without blocking the calculation', () => {
  const warning = 'Использован последний опубликованный набор.'
  const result = parseCalculation(response({ snapshot_warning: warning }), inputs)
  assert.equal(result.snapshot_warning, warning)
  assert.equal(result.status, 'SUCCESS')
  assert.equal(result.results[0].as_of_date, '2026-12-04')
})

test('a missing instrument snapshot remains an individual error in a partial total', () => {
  const request = [...inputs, { isin: 'RU000A000024', quantity: 100 }]
  const result = parseCalculation(response({
    status: 'PARTIAL_SUCCESS', results: [success(), {
      index: 1, status: 'ERROR', result_value: null,
      error: { code: 'PARAMETER_SNAPSHOT_NOT_FOUND', message: 'Нет параметров', details: [] },
    }],
  }), request)
  assert.equal(result.status, 'PARTIAL_SUCCESS')
  assert.equal(result.total_value, -3419.145)
  assert.equal(result.results[1].error.code, 'PARAMETER_SNAPSHOT_NOT_FOUND')
  assert.equal(currencyWarnings(result.results).length, 1)
})

test('a failed calculation has no numeric total or currency warnings', () => {
  const result = parseCalculation(response({
    status: 'ERROR', total_value: null,
    results: [{ index: 0, status: 'ERROR', error: {
      code: 'PARAMETER_SNAPSHOT_NOT_FOUND', message: 'Нет параметров',
    } }],
  }), inputs)
  assert.equal(result.total_value, null)
  assert.deepEqual(currencyWarnings(result.results), [])
})

test('repeated trades share one currency/date/rate notice', () => {
  const request = [...inputs, ...inputs]
  const result = parseCalculation(response({
    results: [success(), success({ index: 1 })], total_value: '-6838.29',
  }), request)
  assert.equal(result.results.length, 2)
  assert.equal(currencyWarnings(result.results).length, 1)
})

test('invalid calendar dates and future-to-snapshot FX are rejected', () => {
  for (const fx_as_of_date of ['2026-02-30', '2026-13-01', '2026-12-05']) {
    assert.throws(() => parseCalculation(response({
      results: [success({ fx_as_of_date })],
    }), inputs))
  }
})

test('malformed warnings are rejected and an absent snapshot date is not invented', () => {
  assert.throws(() => parseCalculation(response({ snapshot_warning: 42 }), inputs))
  const result = parseCalculation(response({ snapshot: null }), inputs)
  assert.equal(result.as_of_date, null)
  assert.equal(result.results[0].as_of_date, null)
  assert.deepEqual(currencyWarnings(result.results), [])
})

test('dates are shown without time-zone conversion', () => {
  assert.equal(formatDataDate('2026-12-04'), '04.12.2026')
})
