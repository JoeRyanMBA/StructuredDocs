import assert from 'node:assert/strict'
import { readdir, readFile } from 'node:fs/promises'
import test from 'node:test'

const sourceRoot = new URL('../src/', import.meta.url)

async function vueFiles(url = sourceRoot) {
  const entries = await readdir(url, { withFileTypes: true })
  const files = await Promise.all(entries.map(async (entry) => {
    const child = new URL(entry.name + (entry.isDirectory() ? '/' : ''), url)
    if (entry.isDirectory()) return vueFiles(child)
    return entry.name.endsWith('.vue') ? [child] : []
  }))
  return files.flat()
}

function template(source) {
  return source.split('<template')[1]?.split('</template>')[0] || ''
}

function buttonTokens(openingTag) {
  const tokens = new Set()
  for (const match of openingTag.matchAll(/(?<!:)\bclass\s*=\s*["']([^"']*)["']/g)) {
    match[1].split(/\s+/).filter(Boolean).forEach(token => tokens.add(token))
  }
  for (const match of openingTag.matchAll(/:class\s*=\s*["']([^"']*)["']/g)) {
    for (const literal of match[1].matchAll(/["']([^"']+)["']/g)) {
      literal[1].split(/\s+/).filter(Boolean).forEach(token => tokens.add(token))
    }
  }
  return tokens
}

const files = await vueFiles()
const [catalog, userManagement, notifications] = await Promise.all([
  readFile(new URL('../src/views/ButtonCatalog.vue', import.meta.url), 'utf8'),
  readFile(new URL('../src/components/UserManagement.vue', import.meta.url), 'utf8'),
  readFile(new URL('../src/views/NotificationManagement.vue', import.meta.url), 'utf8'),
])

const catalogClasses = new Set()
for (const match of catalog.matchAll(/classes:\s*(['"])(.*?)\1/g)) {
  match[2].match(/[A-Za-z_][\w:-]*/g)?.forEach(token => catalogClasses.add(token))
}

test('every Vue button class is represented in Button Catalog', async () => {
  const missing = []
  for (const file of files) {
    const source = await readFile(file, 'utf8')
    for (const match of template(source).matchAll(/<button\b([^>]*)>/gs)) {
      const tokens = buttonTokens(match[1])
      if (tokens.size === 0) {
        if (!catalog.includes('coversUnclassed: true')) missing.push(`${file.pathname}: unclassed button`)
        continue
      }
      for (const token of tokens) {
        if (!catalogClasses.has(token)) missing.push(`${file.pathname}: ${token}`)
      }
    }
  }
  assert.deepEqual(missing, [], `Add these button styles/usages to ButtonCatalog:\n${missing.join('\n')}`)
})

test('real deactivate actions use the cataloged non-trash button', () => {
  for (const [name, source] of [['UserManagement', userManagement], ['NotificationManagement', notifications]]) {
    const matches = template(source).match(/<button\b[^>]*(?:btn-deactivate|btn-success)[^>]*>[\s\S]*?<\/button>/g) || []
    const deactivate = matches.find(button => /:aria-label=.*Deactivate|aria-label="Deactivate/i.test(button))
    assert.ok(deactivate, `${name} should render a Deactivate action`)
    assert.match(deactivate, /btn-icon/)
    assert.match(deactivate, /bi-pause-fill/)
    assert.doesNotMatch(deactivate, /bi-trash/)
    assert.doesNotMatch(deactivate, /<span>\s*Deactivate\s*<\/span>/)
  }

  assert.match(catalog, /name: 'Deactivate'/)
  assert.match(catalog, /classes: 'btn-icon btn-deactivate'/)
})
