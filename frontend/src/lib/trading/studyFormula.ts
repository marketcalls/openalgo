// Translate a small JavaScript formula subset into OpenScript. Imported
// studies only run in the study VM, never in the browser's JavaScript context.
export const formulaHeader = '// @study-formula'
export function formulaStarter(name: string) {
  return [
    formulaHeader,
    'study(' + JSON.stringify(name) + ', true);',
    '',
    'const length = input(20, "Length");',
    'const average = sma(close, length);',
    'plot(average, "Average", aqua);',
    '',
  ].join('\n')
}
export function isFormula(text: string) {
  return text.startsWith(formulaHeader + '\n') || text.startsWith(formulaHeader + '\r\n')
}
export function studySource(text: string) {
  if (!isFormula(text)) return text
  return text
    .split(/\r?\n/)
    .map((raw, i) => {
      const line = raw.trim().replace(/;$/, '')
      if (i === 0) return 'version 1'
      if (i === 1) {
        const declaration = /^study\(\s*("[^"\\]+")\s*,\s*(true|false)\s*\)$/.exec(line)
        if (!declaration)
          throw new Error('Line 2 must declare study("Title", true) or study("Title", false).')
        return 'study(' + declaration[1] + ', overlay = ' + declaration[2] + ')'
      }
      if (!line || line.startsWith('//')) return ''
      if (/^const\s+[A-Za-z_]\w*\s*=/.test(line)) return line.replace(/^const\s+/, '')
      if (/^plot\(.*\)$/.test(line)) return line
      throw new Error('Line ' + (i + 1) + ': use a const calculation or plot, one per line.')
    })
    .join('\n')
}
export function exportStudy(file: string, source: string) {
  const link = document.createElement('a')
  link.download = isFormula(source) ? file.replace(/\.oscript$/i, '.js') : file
  link.href = URL.createObjectURL(new Blob([source], { type: 'text/plain' }))
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}
