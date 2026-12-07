import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import { JSDOM } from 'jsdom'

const source = await readFile(new URL('../../backend/services/kb_generator.py', import.meta.url), 'utf8')
const searchCode = source.slice(source.indexOf('        let _searchIndex = null;'), source.indexOf('        function openSearch()'))

test('KB search displays untrusted title, text, and queries as text while preserving highlights', () => {
  const { document } = new JSDOM(`
    <div id="search-results"></div><div id="search-result-count"></div>
    <section class="content-section" id="section-1"><h1>&lt;img src=x onerror=alert(1)&gt; needle</h1>
    &lt;svg onload=alert(1)&gt; needle</section>
  `).window
  let selected
  const search = new Function('document', 'closeSearch', 'showSection',
    `${searchCode}\nreturn performSearch;`)(document, () => {}, id => { selected = id })
  search('needle')
  const results = document.getElementById('search-results')
  assert.equal(results.querySelectorAll('img,svg').length, 0)
  assert.equal(results.querySelectorAll('mark').length, 3)
  assert.match(results.textContent, /<img src=x onerror=alert\(1\)>/)
  results.querySelector('.search-result-item').click()
  assert.equal(selected, 'section-1')
  search('<img src=x onerror=alert(2)>')
  assert.equal(results.querySelectorAll('img,svg').length, 0)
  assert.match(results.textContent, /<img src=x onerror=alert\(2\)>/)
})
