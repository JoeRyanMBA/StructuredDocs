import assert from 'node:assert/strict'
import test from 'node:test'
import { installBrowserGlobals, loadVueComponent } from './helpers/vueComponent.mjs'

installBrowserGlobals()

const { htmlToMarkdown } = await import('../src/utils/htmlToMarkdown.js')
const { marked } = await import('marked')

const { component: richTextEditor, source } = await loadVueComponent(
  new URL('../src/components/RichTextEditor.vue', import.meta.url),
  'rich-text-editor-keyboard-test',
)

function createEditorHarness() {
  const editor = document.createElement('div')
  editor.contentEditable = 'true'
  editor.innerHTML = '<p>Topic text</p>'
  document.body.append(editor)

  const updates = []
  const emitted = []
  const instance = {
    ...richTextEditor.data(),
    $refs: { editorEl: editor },
    $emit: (event, value) => {
      if (event === 'update:modelValue') updates.push(value)
      else emitted.push({ event, value })
    },
  }
  for (const [name, method] of Object.entries(richTextEditor.methods)) {
    instance[name] = method.bind(instance)
  }
  instance.handleTableShortcut = () => false
  instance.handleTableTab = () => false

  return { editor, instance, updates, emitted }
}

test('Tab inserts a tab in the WYSIWYG topic editor without leaving it', () => {
  const { editor, instance, updates } = createEditorHarness()
  const text = editor.querySelector('p').firstChild
  const range = document.createRange()
  range.setStart(text, 5)
  range.collapse(true)
  const selection = window.getSelection()
  selection.removeAllRanges()
  selection.addRange(range)

  let prevented = false
  instance.onKeydown({
    key: 'Tab',
    shiftKey: false,
    preventDefault() {
      prevented = true
    },
  })

  assert.equal(prevented, true)
  assert.equal(editor.textContent, 'Topic\t text')
  assert.match(updates.at(-1), /Topic\t text/)
})

test('restoring the saved selection does not scroll the editor into view', () => {
  const { editor, instance } = createEditorHarness()
  const text = editor.querySelector('p').firstChild
  const range = document.createRange()
  range.setStart(text, 5)
  range.collapse(true)
  window.getSelection().removeAllRanges()
  window.getSelection().addRange(range)
  instance.saveSelection()

  let focusOptions
  editor.focus = options => {
    focusOptions = options
  }
  window.getSelection().removeAllRanges()

  assert.equal(instance.restoreSelection(), true)
  assert.deepEqual(focusOptions, { preventScroll: true })
  assert.equal(window.getSelection().anchorNode, text)
  assert.equal(window.getSelection().anchorOffset, 5)
})

test('toolbar underlines the selected text', () => {
  const { editor, instance } = createEditorHarness()
  const text = editor.querySelector('p').firstChild
  const range = document.createRange()
  range.selectNodeContents(text)
  window.getSelection().removeAllRanges()
  window.getSelection().addRange(range)
  instance.saveSelection()

  const originalExecCommand = document.execCommand
  let commandArguments
  document.execCommand = (...args) => {
    commandArguments = args
  }
  try {
    assert.match(source, /@click="exec\('underline'\)"[^>]*title="Underline"[^>]*aria-label="Underline"/)
    instance.exec('underline')
  } finally {
    document.execCommand = originalExecCommand
  }

  assert.deepEqual(commandArguments, ['underline', false, null])
})

test('dropping files over the editor emits the drop event and allows image insertion at the caret', () => {
  const { editor, instance, updates, emitted } = createEditorHarness()
  const file = new window.File(['image'], 'diagram.png', { type: 'image/png' })
  let prevented = false
  let caretPosition
  instance.setCaretAtPoint = (x, y) => {
    caretPosition = [x, y]
    return true
  }
  instance.saveSelection = () => true

  instance.onDrop({
    dataTransfer: { files: [file], types: ['Files'] },
    clientX: 24,
    clientY: 42,
    preventDefault() {
      prevented = true
    },
  })

  assert.equal(prevented, true)
  assert.deepEqual(caretPosition, [24, 42])
  assert.equal(emitted.at(-1).event, 'drop')

  const text = editor.querySelector('p').firstChild
  const range = document.createRange()
  range.setStart(text, 5)
  range.collapse(true)
  window.getSelection().removeAllRanges()
  window.getSelection().addRange(range)
  instance.saveSelection = richTextEditor.methods.saveSelection.bind(instance)
  instance.saveSelection()
  instance.insertImageAtSelection('/images/diagram.png', 'Diagram')

  assert.equal(editor.querySelector('img')?.getAttribute('src'), '/images/diagram.png')
  assert.equal(editor.querySelector('img')?.getAttribute('alt'), 'Diagram')
  assert.match(updates.at(-1), /<img src="\/images\/diagram\.png" alt="Diagram">/)
})

test('indent controls adjust every selected paragraph and can restore the left margin', () => {
  const { editor, instance, updates } = createEditorHarness()
  editor.innerHTML = '<p>First paragraph</p><p>Second paragraph</p><p>Unselected paragraph</p>'
  const paragraphs = editor.querySelectorAll('p')
  const range = document.createRange()
  range.setStart(paragraphs[0].firstChild, 0)
  range.setEnd(paragraphs[1].firstChild, paragraphs[1].textContent.length)
  window.getSelection().removeAllRanges()
  window.getSelection().addRange(range)
  instance.saveSelection()

  assert.match(source, /@click="adjustParagraphIndent\(1\)"[^>]*title="Increase paragraph indent"/)
  assert.match(source, /@click="adjustParagraphIndent\(-1\)"[^>]*title="Decrease paragraph indent"/)
  instance.adjustParagraphIndent(1)

  assert.deepEqual(Array.from(paragraphs, paragraph => paragraph.style.marginLeft), ['24px', '24px', ''])
  assert.match(updates.at(-1), /style="margin-left: 24px;?"/)
  assert.match(marked.parse(htmlToMarkdown(updates.at(-1))), /<p style="margin-left: 24px">First paragraph<\/p>/)

  instance.adjustParagraphIndent(1)
  assert.deepEqual(Array.from(paragraphs, paragraph => paragraph.style.marginLeft), ['48px', '48px', ''])

  instance.adjustParagraphIndent(-1)
  assert.deepEqual(Array.from(paragraphs, paragraph => paragraph.style.marginLeft), ['24px', '24px', ''])
  instance.adjustParagraphIndent(-1)
  assert.deepEqual(Array.from(paragraphs, paragraph => paragraph.style.marginLeft), ['', '', ''])
})

test('outdent adjusts existing 40px margins without going below zero', () => {
  const { editor, instance } = createEditorHarness()
  editor.innerHTML = '<p style="margin-left: 40px">Existing paragraph</p>'
  const paragraph = editor.querySelector('p')
  const range = document.createRange()
  range.setStart(paragraph.firstChild, 0)
  range.collapse(true)
  window.getSelection().removeAllRanges()
  window.getSelection().addRange(range)
  instance.saveSelection()

  instance.adjustParagraphIndent(-1)
  assert.equal(paragraph.style.marginLeft, '16px')
  instance.adjustParagraphIndent(-1)
  assert.equal(paragraph.style.marginLeft, '')
})

test('closes the list dropdown before applying a selected list level', () => {
  const { instance } = createEditorHarness()
  instance.activeListMenu = 'ordered'
  let appliedLevel
  instance.insertList = (type, level) => {
    assert.equal(instance.activeListMenu, null)
    appliedLevel = [type, level]
  }

  instance.applyListLevel('ordered', 2)

  assert.deepEqual(appliedLevel, ['ordered', 2])
  assert.equal(instance.activeListMenu, null)
})

test('clears formatting from a selected list item without changing neighboring items', () => {
  const { editor, instance, updates } = createEditorHarness()
  editor.innerHTML = '<ul><li>Keep this</li><li><strong>Remove formatting</strong></li><li>Keep that</li></ul>'
  const selectedText = editor.querySelector('strong').firstChild
  const range = document.createRange()
  range.selectNodeContents(selectedText)
  window.getSelection().removeAllRanges()
  window.getSelection().addRange(range)
  instance.saveSelection()

  instance.clearFormatting()

  assert.deepEqual(Array.from(editor.querySelectorAll('ul > li'), item => item.textContent), ['Keep this', 'Keep that'])
  assert.equal(editor.querySelector('p')?.textContent, 'Remove formatting')
  assert.equal(editor.querySelector('p strong'), null)
  assert.match(updates.at(-1), /<p>Remove formatting<\/p>/)
})

test('continues ordered-list numbering across standalone images', () => {
  const { editor, instance } = createEditorHarness()
  editor.innerHTML = [
    '<ol><li>Step one</li></ol>',
    '<p><img src="/step-one.png" alt="Step one"></p>',
    '<ol><li>Step two</li></ol>',
    '<p><img src="/step-two.png" alt="Step two"></p>',
    '<ol><li>Step three</li></ol>',
  ].join('')

  instance.continueOrderedListsAfterImages()

  const lists = editor.querySelectorAll('ol')
  assert.equal(lists[0].getAttribute('start'), null)
  assert.equal(lists[1].getAttribute('start'), '2')
  assert.equal(lists[2].getAttribute('start'), '3')
})

test('does not change explicit list starts or lists separated by text', () => {
  const { editor, instance } = createEditorHarness()
  editor.innerHTML = [
    '<ol><li>Step one</li></ol>',
    '<p><img src="/step-one.png" alt="Step one"></p>',
    '<ol start="5"><li>Step five</li></ol>',
    '<p>Separate instructions</p>',
    '<ol><li>New sequence</li></ol>',
  ].join('')

  instance.continueOrderedListsAfterImages()

  const lists = editor.querySelectorAll('ol')
  assert.equal(lists[1].getAttribute('start'), '5')
  assert.equal(lists[2].getAttribute('start'), null)
})

test('ordered-list controls can continue a prior list or explicitly restart at one', () => {
  const { editor, instance, updates } = createEditorHarness()
  editor.innerHTML = '<ol start="4"><li value="6">Six</li><li>Seven</li></ol><p>Section break</p><ol start="1"><li>Next step</li></ol>'
  const nextStep = editor.querySelectorAll('ol')[1]
  const range = document.createRange()
  range.selectNodeContents(nextStep.querySelector('li'))
  window.getSelection().removeAllRanges()
  window.getSelection().addRange(range)
  instance.saveSelection()
  instance.activeListMenu = 'ordered'

  assert.match(source, /applyOrderedListNumbering\('continue'\).*Continue previous numbering/)
  assert.match(source, /applyOrderedListNumbering\('restart'\).*Restart numbering at 1/)
  instance.applyOrderedListNumbering('continue')

  assert.equal(nextStep.getAttribute('start'), '8')
  assert.equal(nextStep.dataset.sdListNumbering, undefined)

  instance.applyOrderedListNumbering('restart')
  assert.equal(nextStep.getAttribute('start'), '1')
  assert.equal(nextStep.dataset.sdListNumbering, 'restart')
  assert.match(updates.at(-1), /data-sd-list-numbering="restart"/)
})

for (const [type, tag, marker] of [['bullet', 'ul', '-'], ['ordered', 'ol', '1.']]) {
  test(`${type} level 2 after an image nests under the previous list item`, () => {
    const { editor, instance } = createEditorHarness()
    editor.innerHTML = [
      `<${tag}><li>Level 1</li></${tag}>`,
      '<p><img src="/between-levels.png" alt="Example"></p>',
      `<${tag}><li>Level 2</li></${tag}>`,
    ].join('')
    const item = editor.querySelectorAll('li')[1]
    const range = document.createRange()
    range.selectNodeContents(item)
    range.collapse(true)
    window.getSelection().removeAllRanges()
    window.getSelection().addRange(range)
    instance.saveSelection()

    instance.applyListLevel(type, 2)

    const parentItem = editor.querySelector(`${tag} > li`)
    const nestedList = parentItem.querySelector(`:scope > ${tag}`)
    const imageBlock = parentItem.querySelector(':scope > p')
    assert.ok(nestedList)
    assert.equal(nestedList.querySelector(':scope > li')?.textContent, 'Level 2')
    assert.equal(imageBlock.querySelector('img')?.getAttribute('alt'), 'Example')
    assert.equal(imageBlock.compareDocumentPosition(nestedList) & Node.DOCUMENT_POSITION_FOLLOWING, Node.DOCUMENT_POSITION_FOLLOWING)
    assert.equal(Array.from(editor.querySelector(tag).children).filter(child => child.tagName === 'LI').length, 1)
    editor.remove()
  })

  test(`${type} levels preserve ancestors and round-trip as nested lists`, () => {
    const { editor, instance } = createEditorHarness()
    editor.innerHTML = `<${tag}><li>Level 1<${tag}><li>Level 2</li><li>Level 3</li></${tag}></li></${tag}>`
    const item = editor.querySelectorAll('li')[2]
    const range = document.createRange()
    range.selectNodeContents(item)
    range.collapse(true)
    window.getSelection().removeAllRanges()
    window.getSelection().addRange(range)
    instance.saveSelection()

    assert.deepEqual(instance.getIntersectingListItems(range), [item])
    instance.applyListLevel(type, 3)

    assert.equal(editor.querySelectorAll(`${tag} > li > ${tag} > li > ${tag} > li`).length, 1)
    assert.equal(editor.querySelectorAll('li').length, 3)
    const markdown = htmlToMarkdown(editor.innerHTML)
    assert.equal(markdown.trimEnd(), `${marker} Level 1\n    ${marker} Level 2\n        ${marker} Level 3`)
    const preview = document.createElement('div')
    preview.innerHTML = marked.parse(markdown)
    assert.equal(preview.querySelectorAll(`${tag} > li > ${tag} > li > ${tag} > li`).length, 1)
    editor.remove()
  })
}
