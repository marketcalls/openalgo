import { describe, expect, it } from 'vitest'
import { keyedRows, rowKeyMap } from './rowKeys'

const keys = (ids: string[]) => keyedRows(ids, (id) => id).map((entry) => entry.key)

describe('keyedRows', () => {
  it('keys unique rows by their ids alone', () => {
    expect(keys(['a', 'b', 'c'])).toEqual(['a', 'b', 'c'])
  })

  it('numbers only the repeats of an id', () => {
    expect(keys(['a', 'b', 'a', 'a'])).toEqual(['a', 'b', 'a#1', 'a#2'])
  })

  it('keeps a row its key when another row is added in front of it', () => {
    expect(keys(['x', 'a', 'b'])).toEqual(['x', 'a', 'b'])
  })

  it('hands back the rows themselves, in order', () => {
    const rows = [{ id: 'a' }, { id: 'b' }]
    expect(keyedRows(rows, (r) => r.id).map((entry) => entry.row)).toEqual(rows)
  })
})

describe('rowKeyMap', () => {
  it('looks up the same keys by row', () => {
    const rows = [{ id: 'a' }, { id: 'b' }, { id: 'a' }]
    const map = rowKeyMap(rows, (r) => r.id)
    expect(rows.map((row) => map.get(row))).toEqual(['a', 'b', 'a#1'])
  })
})
