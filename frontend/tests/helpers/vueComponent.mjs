import { readFile } from 'node:fs/promises'
import { compileScript, parse } from '@vue/compiler-sfc'
import { JSDOM } from 'jsdom'

export function installBrowserGlobals() {
  const dom = new JSDOM('<!doctype html><html><body></body></html>')
  const names = [
    'window',
    'document',
    'Node',
    'Element',
    'HTMLElement',
    'HTMLTableCellElement',
    'HTMLLIElement',
    'DOMParser',
  ]

  names.forEach(name => {
    globalThis[name] = name === 'window'
      ? dom.window
      : name === 'document'
        ? dom.window.document
        : dom.window[name]
  })

  return dom
}

export async function loadVueComponent(componentPath, id) {
  const source = await readFile(componentPath, 'utf8')
  const { descriptor } = parse(source)
  const compiled = compileScript(descriptor, { id }).content
  const srcUrl = new URL('../../src/', import.meta.url)
  const importableScript = compiled.replace(
    /(['"])@\/([^'"]+)\1/g,
    (_match, quote, path) => `${quote}${new URL(path, srcUrl).href}${quote}`,
  )
  const componentUrl = `data:text/javascript;base64,${Buffer.from(importableScript).toString('base64')}`
  const { default: component } = await import(componentUrl)

  return { component, descriptor, source }
}
